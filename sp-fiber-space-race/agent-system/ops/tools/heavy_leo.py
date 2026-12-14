"""Heavy-A rocket with three stations (and optionally a repair rover) to a low orbit.
Usage: python tools/heavy_leo.py N [node] [azimuth] [--rover]"""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.mission import ok, pulse, debris

def main(n, node, az, rover):
    home, ship = "earth_uchinoura", f"heavy-{n}"
    kits = [(f"kit-{n}{c}", f"compute-{n}{c}", "Compute-LEO-1") for c in "abc"]
    acts = []
    if rover:
        acts.append({"kind": "register_blueprint", "name": "Repair-Rover-1", "frame": "frame_mobile", "modules": ["solar_array", "radiator"]})
        kits.append((f"kit-{n}r", f"rover-{n}", "Repair-Rover-1"))
    acts += [{"kind": "build_assembly", "blueprint_id": "Banjo-Heavy-A", "node_id": home, "label": ship}]
    acts += [{"kind": "build_assembly", "blueprint_id": b, "node_id": home, "packed": True, "label": k} for k, _, b in kits]
    acts += [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": q}
             for c, q in (("lox", 500.0), ("lox", 195.6), ("lch4", 143.0), ("lh2", 31.5))]
    ok(act(f"ken-l{n}-build", acts), len(acts), "build")
    ok(act(f"ken-l{n}-prep", [
        {"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": 695.53, "lch4_tonnes": 143.0, "lh2_tonnes": 31.45},
        {"kind": "bind_flight_software", "assembly_id": ship, "phase": "ascent", "program_id": "ken_ascent_heavy_v2"}]), 2, "prep")
    while pulse()[1]["home_weather"]["clearance"] != "clear": time.sleep(2)
    d = debris(node); print("debris", node, d)
    if d[0] > 20: raise SystemExit("orbit too dirty, holding launch")
    ok(act(f"ken-l{n}-launch-{pulse()[0]}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": node,
        "launch_azimuth_deg": az, "kits": [k for k, _, _ in kits]}]), 1, "launch")
    for _ in range(80):
        a = [x for x in pulse()[1]["assemblies"] if x["label"] == ship]
        if a and a[0]["node_id"] == node and not a[0]["in_transit"]: break
        time.sleep(.5)
    acts = []
    for k, l, _ in kits:
        acts += [{"kind": "deploy_kit", "kit_id": k, "label": l},
                 {"kind": "bind_site_autonomy", "assembly_id": l, "program_id": "ken_compute_v3"},
                 {"kind": "set_policy", "assembly_id": l, "enabled": True, "duty_cycle": 1.0, "priority": 1}]
    act(f"ken-l{n}-deploy", acts, 40)
    act(f"ken-l{n}-scrap", [{"kind": "scrap_assembly", "assembly_id": ship}], 40)

if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    main(int(a[0]), a[1] if len(a) > 1 else "leo_freeflyer", float(a[2]) if len(a) > 2 else 90.0, "--rover" in sys.argv)
