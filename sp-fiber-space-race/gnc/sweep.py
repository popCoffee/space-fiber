"""Monte Carlo dispersion sweep on the local twin. Gate HITL spend on 100% pass.

    uv run python -m gnc.sweep gnc/flight_sw/ascent_v1.py --seeds 100 --shear 0:30
"""
from __future__ import annotations

import argparse
import random
import sys
from collections import Counter

from .lint_vm import load_controller
from .twin import simulate


def sweep(script: str, seeds: int, az: float, spaceport: str, shear_lo: float, shear_hi: float):
    out = Counter()
    worst = []
    for s in range(seeds):
        step, _ = load_controller(script)  # fresh globals each run
        shear = random.Random(10_000 + s).uniform(shear_lo, shear_hi)
        r = simulate(step, spaceport_id=spaceport, az=az, seed=s, live_shear=shear)
        out[r.outcome] += 1
        if r.outcome != "success":
            worst.append((s, round(shear, 1), r.outcome, r.diagnostic))
        else:
            worst.append((s, round(shear, 1), "ok", f"peri {r.peri_m/1e3:.0f} km, Q {r.peak_q/1e3:.1f} kPa, left {r.prop_left_t:.1f} t"))
    return out, worst


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("script")
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--az", type=float, default=46.55)
    ap.add_argument("--spaceport", default="earth_uchinoura")
    ap.add_argument("--shear", default="0:30", help="live wind shear range m/s")
    a = ap.parse_args()
    lo, hi = (float(x) for x in a.shear.split(":"))
    counts, rows = sweep(a.script, a.seeds, a.az, a.spaceport, lo, hi)
    fails = [r for r in rows if r[2] != "ok"]
    for r in fails[:20]:
        print("FAIL", *r)
    print(f"{counts['success']}/{a.seeds} success  {dict(counts)}")
    sys.exit(0 if counts["success"] == a.seeds else 1)
