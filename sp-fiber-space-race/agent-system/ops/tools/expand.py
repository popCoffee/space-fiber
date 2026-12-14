"""Build, fuel and launch a Banjo-Heavy-A with four stations to the cleaner of the two low orbits.
Usage: python tools/expand.py N     Keeps $500k in reserve and holds above 10 t of debris."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.mission import ok, pulse, debris
from tools import haul
AZ = {"leo_return": 46.55, "leo_freeflyer": 90.0}
COST = 1_550_000

def main(n):
    cash = pulse()[1]["cash"]
    if cash - COST < 500_000: raise SystemExit(f"cash {cash:.0f} would break the $500k reserve")
    node = min(AZ, key=lambda x: debris(x)[0]); d = debris(node); print("target", node, d)
    if d[0] > 10: raise SystemExit("both orbits too dirty, nothing bought")
    home, ship = "earth_uchinoura", f"heavy-{n}"
    kits = [(f"kit-{n}h", f"compute-{n}h", "Compute-High-1")] + [(f"kit-{n}{c}", f"compute-{n}{c}", "Compute-LEO-1") for c in "abc"]
    acts = [{"kind": "build_assembly", "blueprint_id": "Banjo-Heavy-A", "node_id": home, "label": ship}]
    acts += [{"kind": "build_assembly", "blueprint_id": b, "node_id": home, "packed": True, "label": k} for k, _, b in kits]
    acts += [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": q}
             for c, q in (("lox", 500.0), ("lox", 195.6), ("lch4", 143.0), ("lh2", 31.5))]
    ok(act(f"ken-x{n}-build", acts), len(acts), "build")
    ok(act(f"ken-x{n}-prep", [
        {"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": 695.53, "lch4_tonnes": 143.0, "lh2_tonnes": 31.45},
        {"kind": "bind_flight_software", "assembly_id": ship, "phase": "ascent", "program_id": "ken_ascent_heavy_v2"}]), 2, "prep")
    haul.main(f"x{n}", ship, [f"{k}={l}={b}:stock" for k, l, b in kits], node=node, az=AZ[node])

if __name__ == "__main__": main(int(sys.argv[1]))
