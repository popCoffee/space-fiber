"""One supply rocket for the orbital factories: python ops/tools/factory_run.py N SILICON_T AVIONICS_T
Silicon lets our fabricators at leo_return turn scrap metal into parts; avionics finish those parts into stations (farm.py)."""
import os, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.clean_orbit import check, up
from tools.mission import ok, pulse
MAX_PRICE = 38_000      # per tonne of avionics; above this a station no longer pays

def main(n, si, av):
    check(1_700_000); ok(act(f"fac-{n}-si", [{"kind": "spot_trade", "node_id": "earth", "commodity": "silicon", "delta_tonnes": si + .02}], 12), 1, "silicon")
    got, i = 0.0, 0
    while got < av:
        q = min(5.5, av - got); r = act(f"fac-{n}-av-{i}", [{"kind": "spot_trade", "node_id": "earth", "commodity": "avionics", "delta_tonnes": round(q, 3)}], 12); i += 1
        if not r or not all(d.get("ok", True) for _, d in r): break
        got += q; m = re.search(r"\(\$([0-9,]+)/t", str(r[-1][1].get("summary", "")))
        if m and float(m[1].replace(",", "")) > MAX_PRICE: break
    up(n, [], {"silicon": si, "avionics": round(got - .01, 2)})
    act(f"fac-{n}-scrap", [{"kind": "scrap_assembly", "assembly_id": f"heavy-{n}"}], 12)
    print("SUPPLIED", si, "t silicon and", round(got, 1), "t avionics at tick", pulse()[0], flush=True)

if __name__ == "__main__":
    if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: live orders. Set SP_LIVE=1.")
    main(sys.argv[1], float(sys.argv[2]), float(sys.argv[3]))
