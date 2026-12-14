"""Heavy-A launch carrying biopharma ingredients, return capsules and optionally a lab, to leo_freeflyer.
Usage: python tools/pharma.py N capsules [--lab]"""
import sys, time, math
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.mission import ok, pulse, debris
CAP, LAB_T, CAPSULE_T = 52.6, 14.1, 5.52

def main(n, caps, lab, node="leo_freeflyer"):
    home, ship = "earth_uchinoura", f"heavy-{n}"
    prop = {"lox": 0.79 * caps, "lch4": 0.225 * caps}
    runs = (CAP - (LAB_T if lab else 0) - caps * CAPSULE_T - sum(prop.values())) / 1.25
    need = {"refined_rare": .25 * runs, "silicon": .2 * runs, "water_ice": .8 * runs}
    print(f"runs {runs:.1f}, output {runs*.45:.2f} t")
    kits = ([("lab-kit-%d" % n, f"lab-{n}", "Pharma-Lab-1")] if lab else []) + [(f"cap-kit-{n}{c}", f"capsule-{n}{c}", "Return-Capsule-A") for c in "abcd"[:caps]]
    acts = [{"kind": "build_assembly", "blueprint_id": "Banjo-Heavy-A", "node_id": home, "label": ship}]
    acts += [{"kind": "build_assembly", "blueprint_id": b, "node_id": home, "packed": True, "label": k} for k, _, b in kits]
    acts += [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": round(q, 3)} for c, q in
             [("lox", 500.0), ("lox", 195.6 + prop["lox"]), ("lch4", 143.0 + prop["lch4"]), ("lh2", 31.5), *need.items()]]
    if lab: acts.append({"kind": "upload_flight_software", "name": "ken_reentry_v1", "phase": "atmospheric_reentry", "source": (ROOT / "flight_sw/reentry_v1.py").read_text()})
    ok(act(f"ken-p{n}-build", acts), len(acts), "build")
    ok(act(f"ken-p{n}-prep", [
        {"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": 695.53, "lch4_tonnes": 143.0, "lh2_tonnes": 31.45},
        {"kind": "bind_flight_software", "assembly_id": ship, "phase": "ascent", "program_id": "ken_ascent_heavy_v2"}]), 2, "prep")
    while pulse()[1]["home_weather"]["clearance"] != "clear": time.sleep(2)
    d = debris(node); print("debris", node, d)
    if d[0] > 20: raise SystemExit("orbit too dirty, holding launch")
    cargo = {k: math.floor(v * 1000) / 1000 for k, v in {**need, **prop}.items()}
    ok(act(f"ken-p{n}-launch-{pulse()[0]}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": node,
        "launch_azimuth_deg": 90.0, "kits": [k for k, _, _ in kits], "cargo": cargo}]), 1, "launch")
    for _ in range(80):
        a = [x for x in pulse()[1]["assemblies"] if x["label"] == ship]
        if a and a[0]["node_id"] == node and not a[0]["in_transit"]: break
        time.sleep(.5)
    # Wait for a pass so labels exist before later actions in the batch refer to them.
    for _ in range(80):
        a = [x for x in pulse()[1]["assemblies"] if x["label"] == ship]
        if a and a[0]["link_tier"] == "high_gain_pass": break
        time.sleep(.5)
    act(f"ken-p{n}-deploy", [{"kind": "deploy_kit", "kit_id": k, "label": l} for k, l, _ in kits], 40)
    acts = []
    for _, l, b in kits:
        acts.append({"kind": "bind_site_autonomy", "assembly_id": l, "program_id": "ken_compute_v3"})
        if b == "Pharma-Lab-1":
            acts.append({"kind": "set_policy", "assembly_id": l, "enabled": True, "duty_cycle": 1.0, "priority": 1, "recipe": "zero_g_biopharma"})
        else:
            acts.append({"kind": "bind_flight_software", "assembly_id": l, "phase": "atmospheric_reentry", "program_id": "ken_reentry_v1"})
    act(f"ken-p{n}-setup", acts + [{"kind": "scrap_assembly", "assembly_id": ship}], 40)

if __name__ == "__main__": main(int(sys.argv[1]), int(sys.argv[2]), "--lab" in sys.argv)
