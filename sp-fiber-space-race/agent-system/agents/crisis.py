"""Crisis management: observes fleet and the money, and raises the alarm early.

    uv run python -m agents.crisis            # run until Ctrl-C
    uv run python -m agents.crisis --status   # print the fleet table and current alerts once, then exit

It only watches and warns. This file has no order-sending code: every request to
the game is a GET to a free endpoint (the company stream, whoami, catalog,
leaderboard, macro). The only thing it posts is the alert text to your own webhook.
It never calls the metered telemetry or state snapshots.

Plain code does the watching, every CRISIS_POLL_TICKS ticks. Sonnet is called only
when a rule fires, to turn the numbers into a short response plan for a human, and
is capped by CRISIS_LLM_MAX_CALLS and CRISIS_LLM_MIN_GAP_TICKS. Without an API key
the rule text goes out on its own.

Alerts go to stdout, .cache/crisis_alerts.jsonl, a macOS notification, Discord if
ALERT_WEBHOOK_URL is set, and (critical ones only) ledger/<CRISIS_LEDGER_AGENT>.md.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

import httpx

from ground.config import _load_dotenv

ROOT = Path(__file__).resolve().parent.parent
MODEL = "claude-sonnet-5-5"
E = os.environ.get
AGENT = E("CRISIS_LEDGER_AGENT", "space-fiber-crisis")
API = E("SPACERACE_API_URL", "https://space-race.durableintel.com").rstrip("/")
if "<" in API:                                           # unfilled .env placeholder
    API = "https://space-race.durableintel.com"
COMPANY = E("SPACERACE_COMPANY_ID", E("LAKE_COMPANY_ID", ""))
POLL_TICKS = int(E("CRISIS_POLL_TICKS", "20"))           # 50 s at 2.5 s per tick
WINDOW_TICKS = int(E("CRISIS_WINDOW_TICKS", "60"))       # look-back for trends
COOLDOWN_TICKS = int(E("CRISIS_COOLDOWN_TICKS", "150"))  # per rule
LEDGER_COOLDOWN_TICKS = int(E("CRISIS_LEDGER_COOLDOWN_TICKS", "300"))
REPAIRERS = tuple(E("CRISIS_REPAIRERS", "compute-6,compute-8f").split(","))   # stations that repair the others
HEALTH_BEHIND = float(E("CRISIS_HEALTH_BEHIND", "0.85"))   # the watcher repairs at 0.90, so this means it is not keeping up
HEALTH_CRITICAL = float(E("CRISIS_HEALTH_CRITICAL", "0.50"))
TEMP_WARN_K, TEMP_CRITICAL_K = float(E("CRISIS_TEMP_WARN_K", "370")), float(E("CRISIS_TEMP_CRITICAL_K", "420"))
NEV_DROP = float(E("CRISIS_NEV_DROP", "0.02"))           # share of NEV lost inside the window
INCOME_FALL = float(E("CRISIS_INCOME_FALL", "0.6"))      # income under 60% of the window before
CASH_RESERVE_USD = float(E("CRISIS_CASH_RESERVE_USD", "500000"))
DEBRIS_T = float(E("CRISIS_DEBRIS_T", "8"))              # and doubled inside the window
DEBRIS_SEVERE_T = float(E("CRISIS_DEBRIS_SEVERE_T", "40"))
ROUTINE_ORDER = re.compile(E("CRISIS_ROUTINE_ORDER", r"robotic repair"), re.I)   # every other order is reported
RIVAL_SHARE = float(E("CRISIS_RIVAL_SHARE", "0.7"))      # second place at 70% of our NEV
TAKEOVER_WINDOW_TICKS = int(E("CRISIS_TAKEOVER_WINDOW_TICKS", "100"))   # growth rates are measured over this
TAKEOVER_SOON_TICKS = int(E("CRISIS_TAKEOVER_SOON_TICKS", "600"))       # critical when a rival passes us this soon
JUMP_USD = float(E("CRISIS_JUMP_USD", "3000000"))        # a rival gaining this much between two checks
MATCH_END_TICK = 10080
ENDGAME_TICK = int(E("CRISIS_ENDGAME_TICK", "9500"))
LLM_MAX_CALLS = int(E("CRISIS_LLM_MAX_CALLS", "25"))
LLM_MIN_GAP_TICKS = int(E("CRISIS_LLM_MIN_GAP_TICKS", "60"))
CRIT, WARN = "CRITICAL", "warning"

SYSTEM = """You write the response plan when the crisis monitor of Space-fiber fires. The company runs a \
fleet of compute stations in the Space Race simulation and is scored on net economic value at tick 10080. You get \
the alerts, the fleet table and recent samples, plus the team's handoff notes and the list of mission tools.

Reply in at most five short lines for a human who has to decide in under a minute: what is happening, the most \
likely cause, the one step to approve now (name the existing tool or command from the notes when there is one), \
and anything that must not be done. Use only the numbers and tools you were given, and say so when the cause is \
uncertain. You cannot act, and only one process on the team may send orders, so never suggest starting a second \
repair watcher."""


# -- rules (pure, tested) ----------------------------------------------------
def income(a: dict, b: dict) -> float:
    return (b["revenue"] - a["revenue"]) / max(1, b["tick"] - a["tick"])


def evaluate(hist: list[dict]) -> list[tuple[str, str, str]]:
    """Returns (severity, rule, message) for the newest sample."""
    now, out = hist[-1], []
    prev = hist[-2] if len(hist) > 1 else None
    past = [h for h in hist if now["tick"] - h["tick"] >= WINDOW_TICKS]
    ref = past[-1] if past else None            # newest sample at least one window old
    st = now["stations"]
    add = lambda sev, rule, msg: out.append((sev, rule, msg))
    names = lambda xs: ", ".join(sorted(xs)[:8]) + (f" and {len(xs) - 8} more" if len(xs) > 8 else "")

    # fleet
    repair_nodes = {st[r]["node"] for r in REPAIRERS if r in st and st[r]["health"] > 0.05}
    dying = [k for k, s in st.items() if 0.05 < s["health"] < HEALTH_CRITICAL]
    if dying:
        add(CRIT, "station_dying", f"Below {HEALTH_CRITICAL:.0%} health: {names(dying)}. A wreck is worth 5% of a working station.")
    behind = [k for k, s in st.items() if s["node"] in repair_nodes and HEALTH_CRITICAL <= s["health"] < HEALTH_BEHIND]
    if behind:
        add(CRIT, "repairs_behind", f"Repairs are not keeping up: {names(behind)} under {HEALTH_BEHIND:.0%} where a repair "
            "station is present. The repair watcher may be down or out of spare parts.")
    if prev:
        lost = [k for k, s in prev["stations"].items() if s["health"] > 0.05 and (k not in st or st[k]["health"] <= 0.05)]
        if lost:
            add(CRIT, "station_lost", f"Lost since tick {prev['tick']}: {names(lost)}.")
    down = [r for r in REPAIRERS if r in st and st[r]["health"] < 0.6] + \
           [r for r in REPAIRERS if prev and r in prev["stations"] and r not in st]
    if down:
        add(CRIT, "repairer_down", f"Repair station in trouble: {names(down)}. Every station in its orbit depends on it.")
    if ref:
        falling = [k for k, s in st.items() if s["node"] not in repair_nodes and k in ref["stations"]
                   and ref["stations"][k]["health"] - s["health"] >= 0.05]
        if falling:
            add(WARN, "unrepairable_falling", f"Losing health with no repair station nearby: {names(falling)}.")
    hot = [k for k, s in st.items() if (s["temp"] or 0) >= TEMP_WARN_K]
    if hot:
        worst = max(st[k]["temp"] for k in hot)
        add(CRIT if worst >= TEMP_CRITICAL_K else WARN, "overheat", f"Overheating ({worst:.0f} K): {names(hot)}.")
    working = [s for s in st.values() if s["health"] > 0.05 and s["node"] != "earth" and not s["node"].startswith("earth_")]
    slow = [s for s in working if (s["power"] or 0) < 0.5]
    if working and len(slow) >= max(2, 0.3 * len(working)):
        add(CRIT, "fleet_throttled", f"{len(slow)} of {len(working)} stations are under half power. A storm response or "
            "bad station code cost about $680k last time.")
    faults = [k for k, s in st.items() if s["fault"]]
    if faults:
        add(WARN, "fault", f"Fault flag set on: {names(faults)}.")

    # money
    if ref:
        d = now["nev"] - ref["nev"]
        if d <= -NEV_DROP * ref["nev"]:
            add(CRIT, "nev_drop", f"NEV fell ${-d:,.0f} ({-d / ref['nev']:.1%}) in {now['tick'] - ref['tick']} ticks, to ${now['nev']:,.0f}.")
        if len(past) > 1:
            before, recent = income(past[0], ref), income(ref, now)
            if before > 0 and recent < INCOME_FALL * before:
                add(WARN, "income_fall", f"Income fell to ${recent:,.0f} per tick from ${before:,.0f}. Compute price is ${now['price']:,.0f}.")
    if now["cash"] < CASH_RESERVE_USD:
        add(WARN, "cash_low", f"Cash ${now['cash']:,.0f} is under the ${CASH_RESERVE_USD:,.0f} reserve.")
    if prev and now["debt"] > prev["debt"]:
        add(WARN, "debt_up", f"Debt rose to ${now['debt']:,.0f} from ${prev['debt']:,.0f}.")
    if now["failed"]:
        kinds = sorted({r["summary"] for r in now["failed"]})
        add(WARN, "order_failed", f"{len(now['failed'])} order(s) failed, latest at tick {now['failed'][-1]['tick']}: " + " / ".join(kinds[:2]))

    # defence: anything that is not a routine repair is shown to a human, whoever sent it
    if now["orders"]:
        add(WARN, "order_seen", f"{len(now['orders'])} order(s) other than repairs ran on our account. If nobody on the team "
            "sent them, the game token has leaked: " + " / ".join(o["summary"] for o in now["orders"][:3]))
    if now["hits"]:
        add(CRIT, "we_were_hit", "Debris struck our craft: " + " / ".join(now["hits"][:2]))

    # environment and rivals
    ours = {s["node"] for s in working}
    for node, deb in now["debris"].items():
        was = ref["debris"].get(node) if ref else None
        if node in ours and deb >= DEBRIS_T and was is not None and deb >= 2 * was:
            add(WARN, f"debris_{node}", f"Debris at {node} went from {was:.1f} t to {deb:.1f} t. Hold launches there and watch health.")
        elif node in ours and deb >= DEBRIS_SEVERE_T:
            add(WARN, f"debris_{node}", f"Severe debris at {node}: {deb:.0f} t, {now['strikes'].get(node, 0)} strike(s) since the "
                "last check. Repairs there use parts and avionics fast; check both stocks.")
    if now["shocks"] and (not prev or now["shocks"] != prev["shocks"]):
        add(WARN, "shock", f"Active shock: {'; '.join(now['shocks'])[:240]}")
    out.extend(takeover(hist))
    if now["rank"] and now["rank"] > 1 and (not prev or prev["rank"] == 1):
        add(CRIT, "lead_lost", f"We dropped to rank {now['rank']}.")
    elif now["rival_nev"] >= RIVAL_SHARE * now["nev"] > 0:
        add(WARN, "rival_close", f"{now['rival']} is at ${now['rival_nev']:,.0f}, {now['rival_nev'] / now['nev']:.0%} of our NEV.")
    if prev and now["tick"] < prev["tick"]:
        add(WARN, "rollback", f"The server went back from tick {prev['tick']} to {now['tick']}. Recent orders may be gone; check receipts.")
    if now["tick"] >= ENDGAME_TICK:
        add(WARN, "endgame", f"{10080 - now['tick']} ticks left. Buy nothing that cannot pay back"
            + (f", and repay ${now['debt']:,.0f} debt." if now["debt"] > 0 else "."))
    return out


def takeover(hist: list[dict]) -> list[tuple[str, str, str]]:
    """Who is on course to pass us, and who just jumped. Rates come from our own samples of the leaderboard."""
    now, out = hist[-1], []
    board = now.get("board") or {}
    if len(hist) > 1:
        before = hist[-2].get("board") or {}
        for cid, (name, nev) in board.items():
            if cid in before and nev - before[cid][1] >= JUMP_USD:
                out.append((WARN, f"jump_{cid}", f"{name} gained ${nev - before[cid][1]:,.0f} in {now['tick'] - hist[-2]['tick']} ticks, "
                            f"to ${nev:,.0f}. A jump that size is a payout, not income; check whether a new company was drained."))
    old = [h for h in hist if now["tick"] - h["tick"] >= TAKEOVER_WINDOW_TICKS and h.get("board")]
    if not old:
        return out
    ref = old[-1]
    dt = now["tick"] - ref["tick"]
    our_rate = (now["nev"] - ref["nev"]) / dt
    soonest = None
    for cid, (name, nev) in board.items():
        if cid not in ref["board"] or nev >= now["nev"]:
            continue
        rate = (nev - ref["board"][cid][1]) / dt
        if rate > our_rate:
            at = now["tick"] + (now["nev"] - nev) / (rate - our_rate)
            if at < MATCH_END_TICK and (soonest is None or at < soonest[0]):
                soonest = (at, name, rate, nev)
    if soonest:
        at, name, rate, nev = soonest
        sev = CRIT if at - now["tick"] <= TAKEOVER_SOON_TICKS else WARN
        out.append((sev, "takeover", f"{name} (${nev:,.0f}) is gaining ${rate:,.0f} per tick against our ${our_rate:,.0f} and "
                    f"passes us near tick {at:,.0f}, {at - now['tick']:,.0f} ticks from now, if both rates hold."))
    return out


def fleet_table(s: dict) -> str:
    rows = sorted(s["stations"].items(), key=lambda kv: kv[1]["health"])
    return "\n".join(f"{k:13} {v['node']:16} health {v['health']:.0%}  power {v['power'] or 0:.0%}  {v['temp'] or 0:.0f} K"
                     + ("  FAULT" if v["fault"] else "") for k, v in rows)


# -- reading the game (GET only) ---------------------------------------------
class Watch:
    def __init__(self):
        token = E("SPACERACE_API_TOKEN", "")
        if not token.startswith("sr-") or "<" in token:
            raise SystemExit("SPACERACE_API_TOKEN is missing or still a placeholder; set it in .env or the environment")
        self.http = httpx.Client(base_url=API, timeout=20.0, headers={"Authorization": f"Bearer {token}"})
        self.last_seq, self.last_impact_tick = 0, -1

    def get(self, path: str, **params):
        r = self.http.get(path, params=params or None)
        r.raise_for_status()
        return r.json()

    def sample(self) -> dict:
        who = self.get("/v1/company/whoami")
        page = self.get("/v1/company/stream", after_seq=max(0, who["stream_latest_seq"] - 200), limit=1000)
        pulse, failed, orders = None, [], []
        for p in page.get("packets", []):
            d = p["data"] if isinstance(p.get("data"), dict) else json.loads(p.get("data") or "{}")
            if p["kind"] == "telemetry_pulse":
                pulse = d
            elif p["kind"] == "action_receipt" and p["seq"] > self.last_seq:
                row = {"tick": p.get("tick"), "summary": str(d.get("summary"))[:200]}
                if d.get("ok") is False:
                    failed.append(row)
                elif not ROUTINE_ORDER.search(row["summary"]):
                    orders.append(row)
        self.last_seq = max(self.last_seq, page.get("latest_seq", 0))
        if pulse is None:
            raise RuntimeError("no telemetry pulse in the stream window")
        cat = self.get("/v1/catalog")
        impacts = [i for i in cat.get("recent_impacts", []) if (i.get("tick") or 0) > self.last_impact_tick]
        self.last_impact_tick = max([self.last_impact_tick] + [i.get("tick") or 0 for i in impacts])
        strikes: dict[str, int] = {}
        for i in impacts:
            strikes[i.get("node_id")] = strikes.get(i.get("node_id"), 0) + 1
        rows = self.get("/v1/leaderboard").get("leaderboard", [])
        rank = next((r["rank"] for r in rows if r["score"].get("company_id") == COMPANY), None)
        rival = next((r["score"] for r in rows if r["score"].get("company_id") != COMPANY), {})
        compute = self.get("/v1/market/macro").get("sectors", {}).get("orbital_compute", {})
        return {
            "tick": who["tick"], "nev": who["net_economic_value"], "cash": pulse.get("cash", who.get("cash_usd", 0)),
            "debt": pulse.get("credit_debt", 0) or 0,
            "revenue": (pulse.get("orbital_compute_revenue_usd") or 0) + (pulse.get("beamed_power_revenue_usd") or 0),
            "stations": {a["label"]: {"node": a.get("node_id") or "?", "health": a.get("health") if a.get("health") is not None else 1.0,
                                      "power": a.get("power_ratio"), "temp": a.get("bus_temp_k"), "fault": bool(a.get("has_fault"))}
                         for a in pulse.get("assemblies", []) if not a.get("in_transit")},
            "failed": failed, "orders": orders, "strikes": strikes,
            "hits": [str(i.get("summary"))[:160] for i in impacts if i.get("affected_company_id") == COMPANY],
            "price": compute.get("clearing_price_usd", 0),
            "debris": {n["id"]: n.get("orbital_debris_t", 0.0) for n in cat.get("nodes", []) if n.get("orbital_debris_t")},
            "shocks": [str(x.get("name") or x.get("kind") or x.get("id") or x)[:80] if isinstance(x, dict) else str(x)[:80]
                       for x in cat.get("active_shocks", [])],
            "rank": rank, "rival": rival.get("name", "?"), "rival_nev": rival.get("net_economic_value", 0.0),
            "board": {r["score"]["company_id"]: (r["score"].get("name", "?"), r["score"].get("net_economic_value", 0.0))
                      for r in rows[:15] if r["score"].get("company_id") != COMPANY},
        }


# -- telling people ----------------------------------------------------------
class Advisor:
    """Sonnet, only on alert, with a hard call budget."""

    def __init__(self):
        self.calls, self.last_tick, self.llm = 0, -10**9, None
        if E("ANTHROPIC_API_KEY"):
            import anthropic
            self.llm = anthropic.Anthropic()

    def plan(self, alerts: list[tuple[str, str, str]], hist: list[dict]) -> str | None:
        now = hist[-1]
        if not self.llm or self.calls >= LLM_MAX_CALLS or now["tick"] - self.last_tick < LLM_MIN_GAP_TICKS:
            return None
        self.calls, self.last_tick = self.calls + 1, now["tick"]
        notes = "".join(f"\n\n<document name=\"{n}\">\n{(ROOT / n).read_text()}\n</document>"
                        for n in ("HANDOFF.md", "ops/README.md") if (ROOT / n).exists())
        brief = [{k: h[k] for k in ("tick", "nev", "cash", "debt", "revenue", "price", "rank")} for h in hist[-6:]]
        body = json.dumps({"alerts": [f"{sev}: {msg}" for sev, _, msg in alerts], "recent_samples": brief,
                           "debris_t": now["debris"]}) + "\n\nFleet now:\n" + fleet_table(now)
        try:
            r = self.llm.beta.messages.create(
                model=MODEL, max_tokens=2000, output_config={"effort": "low"},
                system=[{"type": "text", "text": SYSTEM + notes, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": body}],
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        except Exception as e:      # the plan is optional; the rule alert still goes out
            return f"(no response plan: {type(e).__name__})"
        if r.stop_reason == "refusal":
            return None
        return "".join(b.text for b in r.content if b.type == "text").strip()[:900] or None


def notify(tick: int, alerts: list[tuple[str, str, str]], plan: str | None, to_ledger: list[tuple[str, str, str]]) -> None:
    worst = CRIT if any(sev == CRIT for sev, _, _ in alerts) else WARN
    text = f"[{worst} tick {tick}] " + " | ".join(msg for _, _, msg in alerts) + (f"\nPlan: {plan}" if plan else "")
    print(text, flush=True)
    path = ROOT / ".cache" / "crisis_alerts.jsonl"
    path.parent.mkdir(exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps({"ts": time.time(), "tick": tick, "rules": [r for _, r, _ in alerts], "text": text}) + "\n")
    if sys.platform == "darwin":
        subprocess.run(["osascript", "-e", "on run a", "-e", f'display notification (item 1 of a) with title "Space-fiber {worst}"',
                        "-e", "end run", text[:230]], check=False, capture_output=True)
    if E("ALERT_WEBHOOK_URL"):
        try:
            httpx.Client(timeout=10).request("POST", E("ALERT_WEBHOOK_URL"), json={"content": text[:1900]})
        except httpx.HTTPError:
            pass
    if to_ledger and E("CRISIS_LEDGER", "1") == "1":
        subprocess.run([sys.executable, str(ROOT / "scripts" / "ledger.py"), "--agent", AGENT, "--tick", str(tick),
                        "--action", "ALERT (" + ", ".join(r for _, r, _ in to_ledger) + "). No orders sent",
                        "--cost", "0", "--result", " ".join(m for _, _, m in to_ledger)[:500],
                        "--why", ("Plan: " + " ".join(plan.split())[:400]) if plan else "Crisis monitor rule fired"],
                       check=False, capture_output=True)


def main() -> None:
    _load_dotenv()
    watch, advisor = Watch(), Advisor()
    if "--status" in sys.argv:
        s = watch.sample()
        print(f"tick {s['tick']}  NEV ${s['nev']:,.0f}  cash ${s['cash']:,.0f}  debt ${s['debt']:,.0f}  rank {s['rank']}  "
              f"compute ${s['price']:,.0f}\n{fleet_table(s)}")
        return print("\n".join(f"{sev}: {msg}" for sev, _, msg in evaluate([s])) or "No alerts.")
    hist: deque[dict] = deque(maxlen=300)
    fired, logged, fails = {}, {}, 0
    tick_s = watch.get("/v1/health").get("tick_ms", 2500) / 1000
    print(f"crisis: checking every {POLL_TICKS} ticks; response plans {'on, ' + MODEL if advisor.llm else 'off (no ANTHROPIC_API_KEY)'}", flush=True)
    while True:
        try:
            s, fails = watch.sample(), 0
        except Exception as e:
            fails += 1
            print(f"crisis: read failed ({type(e).__name__}), attempt {fails}", flush=True)
            if fails == 5:
                notify(hist[-1]["tick"] if hist else 0, [(WARN, "blind", "The crisis monitor has not been able to read the game for 5 polls.")], None, [])
            time.sleep(POLL_TICKS * tick_s)
            continue
        if not hist or s["tick"] != hist[-1]["tick"]:
            hist.append(s)
            alerts = [a for a in evaluate(list(hist)) if s["tick"] - fired.get(a[1], -10**9) >= COOLDOWN_TICKS]
            if alerts:
                fired.update({r: s["tick"] for _, r, _ in alerts})
                to_ledger = [a for a in alerts if a[0] == CRIT and s["tick"] - logged.get(a[1], -10**9) >= LEDGER_COOLDOWN_TICKS]
                logged.update({r: s["tick"] for _, r, _ in to_ledger})
                notify(s["tick"], alerts, advisor.plan(alerts, list(hist)), to_ledger)
        time.sleep(POLL_TICKS * tick_s)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
