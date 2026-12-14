"""Two relief rockets at once, one per low orbit, carrying avionics (needed to repair damage above about 25%).
Usage: python ops/tools/relief.py N_FREEFLYER:avionics_t N_RETURN:avionics_t"""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.mission import ok, pulse
AZ = {"leo_freeflyer": 90.0, "leo_return": 46.55}

def main(specs):
    home = "earth_uchinoura"
    jobs = [(f"heavy-{s.split(':')[0]}", node, float(s.split(":")[1])) for s, node in zip(specs, AZ)]
    key = "rel-" + "-".join(j[0] for j in jobs)
    b = [{"kind": "spot_trade", "node_id": "earth", "commodity": "avionics", "delta_tonnes": round(sum(q for _, _, q in jobs) + .01, 3)}]
    for ship, _, _ in jobs:
        b.append({"kind": "build_assembly", "blueprint_id": "Banjo-Heavy-A", "node_id": home, "label": ship})
        b += [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": q}
              for c, q in (("lox", 500.0), ("lox", 195.6), ("lch4", 143.0), ("lh2", 31.5))]
    ok(act(f"{key}-build", b, 30), len(b), "build")
    p = []
    for ship, _, _ in jobs:
        p += [{"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": 695.53, "lch4_tonnes": 143.0, "lh2_tonnes": 31.45},
              {"kind": "bind_flight_software", "assembly_id": ship, "phase": "ascent", "program_id": "ken_ascent_heavy_v2"}]
    ok(act(f"{key}-prep", p, 30), len(p), "prep")
    ok(act(f"{key}-launch-{pulse()[0]}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": node,
        "launch_azimuth_deg": AZ[node], "kits": [], "cargo": {"avionics": q}} for ship, node, q in jobs], 30), len(jobs), "launch")
    for _ in range(120):
        c = {x["label"]: x for x in pulse()[1]["assemblies"]}
        if all(s in c and c[s]["node_id"] == n and not c[s]["in_transit"] for s, n, _ in jobs): break
        time.sleep(.5)
    else: raise SystemExit("timed out waiting for arrival")
    act(f"{key}-scrap", [{"kind": "scrap_assembly", "assembly_id": s} for s, _, _ in jobs], 20)

if __name__ == "__main__": main(sys.argv[1:])
