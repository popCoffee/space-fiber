"""Grid-search the ascent constants, scoring each by its worst case and by how many cases fail."""
import itertools, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.lint_vm import load
from ground_segment.ascent_sim import simulate
CASES = [(p, sh, s) for p in (0.0, 13.5) for sh, s in ((7.0, None), (7.0, 1), (18.0, 2), (30.0, 3), (30.0, 4))]
NAMES = ("TURN_POW", "END_PITCH", "TURN_ALT", "HOLD_ALT")

def score(c):
    out = []
    for p, sh, s in CASES:
        r = simulate(load(str(ROOT / "flight_sw/ascent_v1.py"), **dict(zip(NAMES, c))), payload_t=p, shear=sh, seed=s)
        out.append(r.prop_left_t if r.ok else None)
    good = [x for x in out if x is not None]; n = len(CASES) // 2
    return len(good), round(min(good, default=0), 2), c, [x and round(x, 1) for x in out]

if __name__ == "__main__":
    grid = list(itertools.product((.4, .45, .5, .55, .6, .7), (10., 15., 20., 25., 30.), (50000., 60000., 75000.), (165000., 175000., 190000.)))
    with ProcessPoolExecutor() as ex: res = sorted(ex.map(score, grid), key=lambda x: x[:2], reverse=True)
    print(sum(x[0] == len(CASES) for x in res), "of", len(res), "settings pass every case")
    for x in res[:14]: print(x)
