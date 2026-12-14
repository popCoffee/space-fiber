"""Launch an already built and fuelled rocket with the given kits to a low orbit, then deploy and start them.
Usage: python tools/haul.py TAG SHIP kit=label=blueprint[:stock] ...   (:stock = kit already built)"""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.mission import ok, pulse, debris

def wait(ship, test):
    for _ in range(150):
        a = [x for x in pulse()[1]["assemblies"] if x["label"] == ship]
        if a and test(a[0]): return a[0]
        time.sleep(.5)
    raise SystemExit(f"timed out waiting for {ship}")

def main(tag, ship, specs, node="leo_freeflyer", az=90.0, pre=()):
    kits = [s.split("=") for s in specs]
    b = list(pre) + [{"kind": "build_assembly", "blueprint_id": bp, "node_id": "earth_uchinoura", "packed": True, "label": k}
         for k, _, bp in kits if not bp.endswith(":stock")]
    if b: ok(act(f"ken-{tag}-build", b), len(b), "build")
    while pulse()[1]["home_weather"]["clearance"] != "clear": time.sleep(2)
    d = debris(node); print("debris", node, d)
    if d[0] > 20: raise SystemExit("orbit too dirty, holding launch")
    ok(act(f"ken-{tag}-launch-{pulse()[0]}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": node,
        "launch_azimuth_deg": az, "kits": [k for k, _, _ in kits]}]), 1, "launch")
    wait(ship, lambda a: a["node_id"] == node and not a["in_transit"] and a["link_tier"] == "high_gain_pass")
    act(f"ken-{tag}-deploy", [{"kind": "deploy_kit", "kit_id": k, "label": l} for k, l, _ in kits], 40)
    for _, l, _ in kits: wait(l, lambda a: True)
    wait(kits[0][1], lambda a: a["link_tier"] == "high_gain_pass")
    s = []
    for _, l, _ in kits:
        s += [{"kind": "bind_site_autonomy", "assembly_id": l, "program_id": "ken_compute_v3"},
              {"kind": "set_policy", "assembly_id": l, "enabled": True, "duty_cycle": 1.0, "priority": 1}]
    act(f"ken-{tag}-setup", s + [{"kind": "scrap_assembly", "assembly_id": ship}], 40)

if __name__ == "__main__":
    pre = [{"kind": "register_blueprint", "name": "Beam-LEO-1", "frame": "frame_orbital", "modules": ["solar_power_transmitter"] * 5 + ["radiator"] * 2}] if "--beam" in sys.argv else []
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    main(a[0], a[1], a[2:], pre=pre)
