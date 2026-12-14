"""Launch a rocket that is already fuelled with silicon and parts, then scrap it on arrival for more parts.
Usage: python ops/tools/rescue.py N node silicon_tonnes parts_tonnes"""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.mission import ok, pulse
AZ = {"leo_return": 46.55, "leo_freeflyer": 90.0}

def main(n, node, si, parts):
    ship = f"heavy-{n}"
    ok(act(f"res-{n}-launch-{pulse()[0]}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": node,
        "launch_azimuth_deg": AZ[node], "kits": [], "cargo": {"silicon": si, "structural_parts": parts}}]), 1, "launch")
    for _ in range(120):
        a = next((x for x in pulse()[1]["assemblies"] if x["label"] == ship), None)
        if a and a["node_id"] == node and not a["in_transit"] and a["link_tier"] == "high_gain_pass": break
        time.sleep(.5)
    else: raise SystemExit("timed out waiting for arrival")
    print("arrived at tick", pulse()[0], "health", a.get("health"))
    ok(act(f"res-{n}-scrap", [{"kind": "scrap_assembly", "assembly_id": ship}], 30), 1, "scrap")

if __name__ == "__main__": main(sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4]))
