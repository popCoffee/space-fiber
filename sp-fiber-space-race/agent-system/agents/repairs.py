"""Standby repair agent: runs the repairs only when the team's repair watcher goes quiet.

    uv run python -m agents.repairs                 # standby, dry run: prints what it would repair
    SP_LIVE=1 uv run python -m agents.repairs    # standby, live: may send repair orders (HUMAN DECISION)

No model calls at all; this is plain code and free reads of the company stream.

Why standby and not a second watcher: only one process may send repair orders, and
receipts do not say who sent them, so two repairers double-order and burn spare parts.
This agent therefore watches for somebody else's repair receipts. While it sees them
it sends nothing. It acts only when all of these hold:
  1. stations need repair (the same test as the crisis monitor's CRITICAL
     "repairs_behind" alarm, or a new CRITICAL line in .cache/crisis_alerts.jsonl),
  2. nobody else's repair receipt has appeared for REPAIRS_GRACE_TICKS,
  3. SP_LIVE=1 was set by a human when it was started.
It stands down the moment another repairer's receipts come back.

The only order it can send is `repair_assembly`. Repairs cost no cash but use spare
parts, and below about 66% health they also need avionics, so it repairs the stations
nearest that line first and stops retrying ones the server refuses.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx

from ground.config import _load_dotenv

ROOT = Path(__file__).resolve().parent.parent
E = os.environ.get
AGENT = E("REPAIRS_LEDGER_AGENT", "space-fiber-repairs")
API = E("SPACERACE_API_URL", "https://space-race.durableintel.com").rstrip("/")
if "<" in API:
    API = "https://space-race.durableintel.com"
REPAIRER = re.compile(E("REPAIRS_REPAIRER", r"^(compute-\d+f|yard-\d+)$"))   # craft with a fabricator or shipyard, as in the team's watcher
REPAIR_BELOW = float(E("REPAIRS_BELOW", "0.92"))            # same trigger as the team's watcher
ALARM_BELOW = float(E("REPAIRS_ALARM_BELOW", "0.85"))       # repairs are behind: the crisis monitor's line
AVIONICS_BELOW = float(E("REPAIRS_AVIONICS_BELOW", "0.66")) # under this a repair also needs 0.31 t avionics
AVIONICS_PER_REPAIR_T = 0.31
GRACE_TICKS = int(E("REPAIRS_GRACE_TICKS", "25"))           # how long the primary may be quiet before we step in
COOLDOWN_TICKS = int(E("REPAIRS_COOLDOWN_TICKS", "12"))     # per station
REFUSED_WAIT_TICKS = int(E("REPAIRS_REFUSED_WAIT_TICKS", "60"))
BATCH = int(E("REPAIRS_BATCH", "12"))                       # orders per poll
OURS_TICKS = 8                                              # a receipt this soon after our order for the same craft is ours
IDLE_POLL_TICKS, ARMED_POLL_TICKS = int(E("REPAIRS_IDLE_POLL_TICKS", "10")), int(E("REPAIRS_ARMED_POLL_TICKS", "3"))
ALERTS = ROOT / ".cache" / "crisis_alerts.jsonl"
REPAIR_RECEIPT = re.compile(r"robotic repair", re.I)
STOCK = re.compile(r"at '(\w+)'.*?avionics \(have ([\d.]+)t\)")
TARGET = re.compile(r"asm-\d+")


# -- pure logic (tested) -----------------------------------------------------
def needs(stations: dict, below: float) -> list[str]:
    nodes = {s["node"] for k, s in stations.items() if REPAIRER.match(k) and s["health"] > 0.05}
    return [k for k, s in stations.items() if s["node"] in nodes and 0.05 < s["health"] < below and s["link"] == "high_gain_pass"]


def plan(stations: dict, avionics: dict, wait_until: dict, tick: int) -> list[str]:
    """Which stations to repair now, in order. Cheap repairs first, nearest the avionics line first."""
    ready = [k for k in needs(stations, REPAIR_BELOW) if tick >= wait_until.get(k, 0)]
    cheap = sorted((k for k in ready if stations[k]["health"] >= AVIONICS_BELOW), key=lambda k: stations[k]["health"])
    costly, left = [], dict(avionics)
    for k in sorted((k for k in ready if stations[k]["health"] < AVIONICS_BELOW), key=lambda k: -stations[k]["health"]):
        have = left.get(stations[k]["node"])            # None means unknown: try, and learn from the refusal
        if have is None or have >= AVIONICS_PER_REPAIR_T:
            costly.append(k)
            if have is not None:
                left[stations[k]["node"]] = have - AVIONICS_PER_REPAIR_T
    return (cheap + costly)[:BATCH]


def read_receipts(receipts: list[dict], ours: dict, avionics: dict, tick: int = 0) -> int:
    """Updates the avionics stock from refusals. Returns how many repair receipts were someone else's."""
    foreign = 0
    for r in receipts:
        text = str(r.get("summary", ""))
        if not REPAIR_RECEIPT.search(text):
            continue
        m = STOCK.search(text)
        if m:
            avionics[m.group(1)] = float(m.group(2))
        target = TARGET.search(text)
        if not (target and tick - ours.get(target.group(0), -10**9) <= OURS_TICKS):
            foreign += 1
    return foreign


# -- talking to the game -----------------------------------------------------
class Game:
    def __init__(self):
        token = E("SPACERACE_API_TOKEN", "")
        if not token.startswith("sr-") or "<" in token:
            raise SystemExit("SPACERACE_API_TOKEN is missing or still a placeholder")
        self.http = httpx.Client(base_url=API, timeout=20.0, headers={"Authorization": f"Bearer {token}"})
        self.last_seq = None

    def look(self) -> tuple[int, dict, dict, list[dict]]:
        who = self.http.get("/v1/company/whoami").json()
        page = self.http.get("/v1/company/stream", params={"after_seq": max(0, who["stream_latest_seq"] - 200), "limit": 1000}).json()
        pulse, receipts = None, []
        first = self.last_seq is None
        for p in page.get("packets", []):
            d = p["data"] if isinstance(p.get("data"), dict) else json.loads(p.get("data") or "{}")
            if p["kind"] == "telemetry_pulse":
                pulse = d
            elif p["kind"] == "action_receipt" and (first or p["seq"] > self.last_seq):
                receipts.append(d)
        self.last_seq = page.get("latest_seq", self.last_seq or 0)
        if pulse is None:
            raise RuntimeError("no telemetry pulse in the stream window")
        st = {a["label"]: {"id": a.get("assembly_id"), "node": a.get("node_id") or "?", "link": a.get("link_tier"),
                           "health": a.get("health") if a.get("health") is not None else 1.0}
              for a in pulse.get("assemblies", []) if not a.get("in_transit")}
        return who["tick"], st, pulse, receipts

    def repair(self, labels: list[str], tick: int) -> bool:
        """The only order this file can send. Refuses unless a human set SP_LIVE=1."""
        if E("SP_LIVE") != "1":
            raise SystemExit("Refusing to send repair orders: get a human's OK, then set SP_LIVE=1.")
        actions = [{"kind": "repair_assembly", "assembly_id": k} for k in labels]
        r = self.http.post("/v1/company/actions", json={"idempotency_key": f"space-fiber-repair-{tick}-{'-'.join(labels)}"[:120],
                                                        "actions": actions})
        return r.status_code == 200


def crisis_alarm(since: float) -> bool:
    """True when the crisis monitor has logged a new CRITICAL repair alarm."""
    if not ALERTS.exists() or ALERTS.stat().st_mtime <= since:
        return False
    for line in ALERTS.read_text().splitlines()[-5:]:
        a = json.loads(line)
        if a.get("ts", 0) > since and {"repairs_behind", "station_dying", "repairer_down"} & set(a.get("rules", [])):
            return True
    return False


def say(tick: int, action: str, result: str, why: str, log: bool = True) -> None:
    print(f"[repairs tick {tick}] {action}. {result}", flush=True)
    if log and E("REPAIRS_LEDGER", "1") == "1":
        subprocess.run([sys.executable, str(ROOT / "scripts" / "ledger.py"), "--agent", AGENT, "--tick", str(tick),
                        "--action", action, "--cost", "0", "--result", result[:500], "--why", why], check=False, capture_output=True)


def main() -> None:
    _load_dotenv()
    game, live = Game(), E("SP_LIVE") == "1"
    avionics, wait_until, ours = {}, {}, {}
    primary_tick, active, armed_at, sent, started = None, False, 0.0, 0, time.time()
    tick_s = game.http.get("/v1/health").json().get("tick_ms", 2500) / 1000
    print(f"repairs: standby, {'LIVE (may send repair orders)' if live else 'dry run (sends nothing)'}; "
          f"steps in after {GRACE_TICKS} quiet ticks", flush=True)
    while True:
        try:
            tick, st, _, receipts = game.look()
        except Exception as e:
            print(f"repairs: read failed ({type(e).__name__})", flush=True)
            time.sleep(IDLE_POLL_TICKS * tick_s)
            continue
        if primary_tick is None:
            primary_tick = tick                       # assume a primary exists until it has been quiet for the grace period
        if read_receipts(receipts, ours, avionics, tick):
            primary_tick = tick
            if active:
                active = False
                say(tick, "STOOD DOWN: another repairer is sending orders again", f"Sent {sent} repair order(s) while it was quiet", "Only one repairer may run")
        behind = needs(st, ALARM_BELOW)
        alarm = bool(behind) or crisis_alarm(max(armed_at, started))
        if alarm:
            armed_at = time.time()
        quiet = tick - primary_tick
        if alarm and quiet > GRACE_TICKS:
            todo = plan(st, avionics, wait_until, tick)
            if not active:
                active, sent = True, 0
                say(tick, f"{'TOOK OVER repairs' if live else 'WOULD TAKE OVER repairs (dry run, nothing sent)'}: no repair "
                    f"receipts from anyone for {quiet} ticks", f"{len(behind)} station(s) under {ALARM_BELOW:.0%}: "
                    + ", ".join(f"{k} {st[k]['health']:.0%}" for k in sorted(behind, key=lambda k: st[k]["health"])[:8]),
                    "The team's repair watcher looks down")
            if todo:
                if live and game.repair(todo, tick):
                    sent += len(todo)
                    ours.update({st[k]["id"]: tick for k in todo if st[k]["id"]})
                wait_until.update({k: tick + (COOLDOWN_TICKS if st[k]["health"] >= AVIONICS_BELOW else REFUSED_WAIT_TICKS) for k in todo})
                print(f"[repairs tick {tick}] {'ordered' if live else 'would order'}: "
                      + ", ".join(f"{k} {st[k]['health']:.0%}" for k in todo), flush=True)
        time.sleep((ARMED_POLL_TICKS if alarm or active else IDLE_POLL_TICKS) * tick_s)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
