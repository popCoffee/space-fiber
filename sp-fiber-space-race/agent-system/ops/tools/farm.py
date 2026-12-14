"""Build solar stations in orbit from stored parts ($0 cash): python ops/tools/farm.py NODE FIRST_NUMBER COUNT
Each uses about 11.2 t of parts and 1.65 t of avionics. Stops at the first refusal, so repair stock is protected by the COUNT you pass."""
import os, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.clean_orbit import craft
BP = "Solar-Static-11R"

def main(node, first, count):
    for n in range(first, first + count):
        label = f"solar-{n}"
        r = act(f"farm-{label}", [{"kind": "build_assembly", "blueprint_id": BP, "node_id": node, "use_local_fabrication": True, "label": label}], 15)
        end = time.time() + 12
        while time.time() < end and not craft(label): time.sleep(.5)
        if not craft(label): raise SystemExit(f"{label} was not built")
        act(f"farm-{label}-start", [{"kind": "bind_site_autonomy", "assembly_id": label, "program_id": "ken_probe_v1"},
            {"kind": "set_policy", "assembly_id": label, "enabled": True, "duty_cycle": 1.0, "priority": 1}], 15)
    print("BUILT", count, "at", node, flush=True)

if __name__ == "__main__":
    if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: live orders. Set SP_LIVE=1.")
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
