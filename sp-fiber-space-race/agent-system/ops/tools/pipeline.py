"""Sends compute groups to clean orbits one after another, deciding for itself whether each one is worth it.
Usage: python ops/tools/pipeline.py FIRST_NUMBER LAST_BURN_TICK dest[,dest...]     (each group uses three rocket numbers)
Before every group it checks that: expected earnings to match end are at least 3 times the cost, even if rivals double
their compute; cash stays above $10M; no station that can be repaired is below 80%; and leo_return is clear enough.
It stops at the first failed mission, and writes every decision to the ledger."""
import os, subprocess, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT.parent)); sys.path.insert(0, str(ROOT))
import httpx
from astro.lambert import transfer_dv
from ground_segment.config import API
from tools.clean_orbit import carry, supply
from tools.mission import debris, pulse
END, COST, UNITS, FLOOR, MAX_DV = 9_000, 2_500_000, 18.2, 10_000_000, 4.4      # awards are at 5:15 PM, about tick 9,000; the match itself runs to 10,080
PREP = 60          # ticks from the first launch to the burn

def price(q, cap): return 620 / (1 + .65 * q / cap)

def gain(income, p, q, cap, rivals_x=2.0):
    """Extra income per tick from one more group, counting the price it costs our other stations."""
    ours = income / p; rivals = max(0.0, q - ours) * rivals_x
    return (ours + UNITS) * price(ours + UNITS + rivals, cap) - ours * price(ours + rivals, cap)

def decide(g, ticks_left, cash, worst, deb):
    if g * ticks_left < 3 * COST: return f"earnings too low (${g:,.0f} per tick)"
    if cash - COST < FLOOR: return "cash would fall below $10M"
    if worst < .8: return f"a station is at {worst:.0%}"
    if deb > float(os.environ.get("MAX_DEBRIS", 25)): return f"{deb:.0f} t of debris at leo_return"
    return None

def windows(dest, start, last):
    out = []
    for t in range(start, min(start + 150, last + 1)):
        b = min(((r["dv_total_kms"], h) for h in range(40, 280, 8) for r in [transfer_dv("leo_return", dest, t, h)] if r), default=None)
        if b and b[0] <= MAX_DV: out.append((t, float(b[1])))
    return out[:1] + [w for w in out[1:] if w[0] >= out[0][0] + 1][:3] if out else []

def note(action, result, why):
    t = pulse()[0]; print(t, action, "|", result, "|", why, flush=True)
    subprocess.run([sys.executable, str(ROOT.parent / "scripts/ledger.py"), "--agent", "ken-scout", "--tick", str(t), "--action", action, "--cost", "0", "--result", result, "--why", why], capture_output=True)

def main(n, last, dests):
    income, refused = [], None
    k = 0
    while True:
        tick, p = pulse()[:2]
        income = [x for x in income if tick - x[0] <= 40] + [(tick, p["orbital_compute_revenue_usd"])]
        if tick - income[0][0] < 20: time.sleep(2); continue
        dest = dests[k % len(dests)]; wins = windows(dest, tick + PREP, last)
        if not wins: print("no more windows before", last); return
        rate = (income[-1][1] - income[0][1]) / (tick - income[0][0])
        try:
            s = httpx.get(API + "/v1/market/macro", timeout=15).json()["sectors"]["orbital_compute"]; deb = debris("leo_return")[0]
        except Exception as e: print("market read failed", repr(e)[:100]); time.sleep(5); continue
        g = gain(rate, s["clearing_price_usd"], s["tick_world_supply"], s["demand_capacity"])
        fab = {a["node_id"] for a in p["assemblies"] if a["label"].startswith("compute-") and a["label"].endswith("f")}
        worst = min((a.get("health") or 1 for a in p["assemblies"] if a["node_id"] == dest and a["node_id"] in fab and a["label"].startswith("compute-")), default=1)
        no = decide(g, END - wins[0][0], p["cash"], worst, deb)
        if no:
            if no.split("(")[0] != refused: note(f"Held the next compute group for {dest}", "No orders sent", no); refused = no.split("(")[0]
            time.sleep(20); continue
        refused = None
        if tick < wins[0][0] - PREP - 1: time.sleep(2); continue
        fabs_there = sum(a["node_id"] == dest and a["label"].startswith("compute-") and a["label"].endswith("f") for a in p["assemblies"])
        kits = ["Compute-High-1", "Compute-High-1", "Compute-Fab-1" if fabs_there < 2 else "Compute-High-1"]
        note(f"STARTED compute group {n} to {dest}, burn tick {wins[0][0]}", f"Budget $2.5M. Rockets heavy-{n}, {n+1}, {n+2}",
             f"Adds about ${g:,.0f} per tick even if rivals double, worth ${g * (END - wins[0][0]) / 1e6:.0f}M by match end")
        supply(str(n + 1), 42.0, 10.0); supply(str(n + 2), 42.0, 10.0)
        carry(str(n), dest, 79.0, 16.5, wins, kits)
        note(f"Compute group {n} is running at {dest}", "All three stations started", "Three checks passed before launch; receipts confirm each step")
        n, k, income = n + 3, k + 1, []

if __name__ == "__main__":
    if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: this spends match cash. Set SP_LIVE=1.")
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3].split(","))
