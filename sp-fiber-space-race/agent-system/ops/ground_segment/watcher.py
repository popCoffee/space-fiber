"""Keeps stations alive: orders repairs from local parts, rebinds lost programs, logs to the team ledger."""
import logging, os, subprocess, sys, time
from .config import REPO, ROOT
from . import store
sys.path.insert(0, str(ROOT))
from tools.act import act
log = logging.getLogger("watcher")
REPAIR_BELOW, COOLDOWN = 0.92, 3
CARED_FOR = ("compute-", "beam-", "solar-", "yard-", "farm-", "mine-", "heavy-", "tug-")
EARNERS = ("compute-", "beam-")                    # repaired first; they can also lend battery power
REPAIRER = lambda label: label.startswith("compute-") and label.endswith("f")   # stations with a fabricator, e.g. compute-8f

def ledger(tick, action, result, why, cost=0):
    r = subprocess.run([sys.executable, str(REPO / "scripts/ledger.py"), "--agent", os.environ["LEDGER_AGENT"], "--tick", str(tick),
        "--action", action, "--cost", str(cost), "--result", result, "--why", why], capture_output=True, text=True)
    log.info("ledger: %s", (r.stdout or r.stderr).strip()[:200])

def main():
    db, hold, seen, tally = store.connect(), {}, 0, {"good": 0, "bad": 0, "worst": 1.0, "since": 0}
    while True:
        rows = store.latest(db, "telemetry_pulse")
        if rows and rows[0][0] != seen:
            seen, p = rows[0]
            st = [a for a in p["assemblies"] if a["label"].startswith(CARED_FOR) and not a.get("in_transit")]
            if seen % 10 == 0:
                log.info("t=%s cash=%.0f rev=%.0f %s", seen, p["cash"], p["orbital_compute_revenue_usd"],
                         [(a["label"], a.get("health", a.get("health_bucket")), a.get("power_ratio"), a.get("bus_temp_k")) for a in st])
            # Orbital repair needs a fabricator or shipyard at the same node; their labels end in "f".
            robots = {a["node_id"] for a in p["assemblies"] if REPAIRER(a["label"]) and (a.get("health") or 0) > 0.05}
            # Damage above about 25% also needs avionics, so repair early and in one batch per pass.
            due = []
            triage = os.path.exists(os.path.join(os.path.dirname(os.environ["DB_PATH"]), "triage"))      # touch data/triage to turn on
            for a in sorted(st, key=lambda x: -(x.get("health") or 0)):   # nearest to the avionics limit, but still cheap, first
                h = a.get("health")
                if a["node_id"] not in robots or a["link_tier"] != "high_gain_pass" or h is None or h <= 0.055: continue
                if triage and a["label"].startswith("solar-"): continue      # parts are short: keep them for stations that earn
                if h < REPAIR_BELOW and seen >= hold.get(a["label"], 0): due.append((a["label"], a["node_id"], h))
            due.sort(key=lambda d: (0, d[2]) if d[2] < 0.35 else (1 if d[0].startswith(EARNERS) else 2, -d[2]))   # dying stations first, then the cheap repairs
            if due:
                batch, power, donors = [], {}, {}
                for a in p["assemblies"]:
                    if REPAIRER(a["label"]):   # with two repair stations in an orbit, plan on the emptier one, whichever the server uses
                        if (a.get("health") or 0) > 0.05 and (a.get("battery_kwh") or 0) < power.get(a["node_id"], [None, 1e9])[1]:
                            power[a["node_id"]] = [a["label"], a.get("battery_kwh") or 0]
                    elif a["label"].startswith(EARNERS) and (a.get("battery_kwh") or 0) >= 70 and (a.get("health") or 0) > 0.055:
                        donors.setdefault(a["node_id"], []).append(a["label"])
                picked = []
                for l, node, h in due[:48]:
                    need = min(0.25, 1 - h) * 62 + 1        # kWh the repair station spends; its battery holds 90
                    if power[node][1] < need:
                        if not donors.get(node): continue
                        batch.append({"kind": "transfer_power", "from_assembly_id": donors[node].pop(), "to_assembly_id": power[node][0], "kwh": 60.0})
                        power[node][1] += 54
                    batch.append({"kind": "repair_assembly", "assembly_id": l}); power[node][1] -= need; picked.append((l, node, h))
                due = picked
                if not batch: time.sleep(1); continue
                for l, _, _ in due: hold[l] = seen + COOLDOWN
                got = act(f"ken-repair-batch-{seen}", batch, 8)
                good = sum(bool(r.get("ok", False)) for _, r in got or [])
                bad = [r.get("summary", "") for _, r in got or [] if not r.get("ok", False)]
                tally["good"] += good; tally["bad"] += len(bad); tally["worst"] = min(tally["worst"], min(h for _, _, h in due))
                if bad: log.warning("repairs refused: %s", bad[:2])
            if tally["good"] + tally["bad"] and seen - tally["since"] >= 60:   # one ledger row per 60 ticks, so logging never slows repairs
                ledger(seen, f"Repaired stations {tally['good']} times since tick {tally['since']}", f"{tally['bad']} refused. Worst health {tally['worst']:.0%}", "Debris wear")
                tally = {"good": 0, "bad": 0, "worst": 1.0, "since": seen}
        time.sleep(1)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    while True:
        try: main()
        except Exception: log.exception("watcher error, restarting"); time.sleep(3)
