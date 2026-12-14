"""Run the ascent script over seeded dispersions at several payloads. Exit 1 if anything fails."""
import copy, random, statistics as st, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.lint_vm import load
from ground_segment.ascent_sim import simulate, STARTER
SRC = str(ROOT / "flight_sw/ascent_v1.py")

def one(a):
    name, payload, seed = a
    v = copy.deepcopy(STARTER)
    if name == "pessimistic":   # model error on top of dispersions: 2 t heavier, 2% less thrust
        v.other_dry_t += 2.0
        for s in v.stages: s.thrust_kn *= 0.98
    shear = random.Random(seed * 7919).uniform(2, 40)
    r = simulate(load(SRC), payload_t=payload, shear=shear, seed=seed, vehicle=v)
    return name, payload, seed, round(shear), r.ok, r.outcome, r.prop_left_t, r.peri_km, r.apo_km, r.peak_q / 1e3, r.peak_g

if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    jobs = [(m, p, s) for m in ("nominal", "pessimistic") for p in (0.0, 5.0, 10.0, 13.5) for s in range(1000, 1000 + n)]
    with ProcessPoolExecutor() as ex: res = list(ex.map(one, jobs, chunksize=8))
    for m in ("nominal", "pessimistic"):
        for p in (0.0, 5.0, 10.0, 13.5):
            x = [r for r in res if r[0] == m and r[1] == p]; g = [r for r in x if r[4]]
            print(f"{m:11} payload {p:4}t  pass {len(g)}/{len(x)}  fuel left min {min(r[6] for r in g):.1f} avg {st.mean(r[6] for r in g):.1f} t"
                  f"  peri {min(r[7] for r in g):.0f}+ km  apo <={max(r[8] for r in g):.0f} km  maxQ {max(r[9] for r in g):.1f} kPa  {max(r[10] for r in g):.1f} g")
    bad = [r for r in res if not r[4]]
    for r in bad[:10]: print("FAIL", r)
    sys.exit(bool(bad))
