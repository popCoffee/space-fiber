"""Three more fabricator stations for leo_return, plus silicon. They turn scrap metal into repair parts and help with repairs.
python ops/tools/fabs.py ROCKET LABEL1 LABEL2 LABEL3   (labels must look like compute-83f so the repair bot uses them)"""
import os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools import clean_orbit as c
from tools.act import act
from tools.mission import ok, pulse
c.MAX_DEBRIS = 80

def main(n, labels):
    if not all(l.startswith("compute-") and l.endswith("f") for l in labels): raise SystemExit("labels must look like compute-83f")
    c.check(1_300_000); kits = [f"fab-kit-{l[8:]}" for l in labels]
    ok(act(f"fabs-{n}-buy", [{"kind": "build_assembly", "blueprint_id": "Compute-Fab-1", "node_id": "earth_uchinoura", "packed": True, "label": k} for k in kits]
        + [{"kind": "spot_trade", "node_id": "earth", "commodity": "silicon", "delta_tonnes": 11.02}], 25), len(kits) + 1, "buy")
    c.up(n, kits, {"silicon": 11.0})
    ok(act(f"fabs-{n}-deploy", [{"kind": "deploy_kit", "kit_id": k, "label": l} for k, l in zip(kits, labels)], 25), len(kits), "deploy")
    for l in labels: c.wait(l, "leo_return", 60)
    ok(act(f"fabs-{n}-start", [x for l in labels for x in ({"kind": "bind_site_autonomy", "assembly_id": l, "program_id": "ken_compute_v3"},
        {"kind": "set_policy", "assembly_id": l, "enabled": True, "duty_cycle": 1.0, "priority": 1, "recipe": "fabricate_parts"})]
        + [{"kind": "scrap_assembly", "assembly_id": f"heavy-{n}"}], 25), 2 * len(labels) + 1, "start")
    print("FABRICATORS RUNNING at", pulse()[0], flush=True)

if __name__ == "__main__":
    if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: live orders. Set SP_LIVE=1.")
    main(sys.argv[1], sys.argv[2:])
