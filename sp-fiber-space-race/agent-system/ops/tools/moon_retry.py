"""Second try at the Moon burn for a rocket already in low orbit. Fuel must be in that orbit's storage.
Usage: python ops/tools/moon_retry.py N DEPART_TICK TOF_HOURS LOX_T LH2_T"""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act, send_now
from tools.mission import ok, pulse

def craft(label): return next((a for a in pulse()[1]["assemblies"] if a["label"] == label), None)
def wait(label, node, secs):
    end = time.time() + secs
    while time.time() < end:
        a = craft(label)
        if a and a["node_id"] == node and not a["in_transit"] and a["link_tier"] == "high_gain_pass": return
        time.sleep(.5)
    raise SystemExit(f"timed out waiting for {label} at {node}")
START = lambda l: [{"kind": "bind_site_autonomy", "assembly_id": l, "program_id": "ken_probe_v1"},
                   {"kind": "set_policy", "assembly_id": l, "enabled": True, "duty_cycle": 1.0, "priority": 1}]

def main(n, depart, tof, lox, lh2):
    ship, probe, tug = f"heavy-{n}", f"probe-{n}", f"tug-{n}"
    while pulse()[0] < depart - 14: time.sleep(1)   # keep fuel in storage until close to the burn
    # Drop the second probe first: less mass for the burn.
    if not craft(tug):
        ok(act(f"mr-{n}-tug", [{"kind": "deploy_kit", "kit_id": f"tug-kit-{n}", "label": tug}], 20), 1, "deploy tug")
        act(f"mr-{n}-tugstart", START(tug), 20)
    ok(act(f"mr-{n}-fuel-{pulse()[0]}", [{"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": lox, "lh2_tonnes": lh2}], 15), 1, "refuel")
    print("fuel on board", craft(ship)["fuel_t"])
    while pulse()[0] < depart - 1: time.sleep(.1)
    if pulse()[0] != depart - 1: raise SystemExit("missed the burn tick")
    send_now(f"mr-{n}-depart-{depart}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": "llo_depot",
        "tof_hours": tof, "transfer_mode": "lambert", "kits": [f"probe-kit-{n}"]}])
    end = time.time() + 20
    while time.time() < end and not (craft(ship) or {}).get("in_transit"): time.sleep(.5)
    if not (craft(ship) or {}).get("in_transit"): raise SystemExit("rocket did not leave; read the receipts")
    print("Moon departure confirmed at tick", pulse()[0])
    wait(ship, "llo_depot", 240)
    ok(act(f"mr-{n}-deploy", [{"kind": "deploy_kit", "kit_id": f"probe-kit-{n}", "label": probe}], 60), 1, "deploy")
    wait(probe, "llo_depot", 60)
    ok(act(f"mr-{n}-start", START(probe) + [{"kind": "scrap_assembly", "assembly_id": ship}], 60), 3, "start")

if __name__ == "__main__": main(sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4]), float(sys.argv[5]))
