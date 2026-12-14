"""Bring one capsule home from leo_return: python ops/tools/capsule.py KIT LABEL CARRIER_DESTINATION [metals_t]
Waits for the receipt that the carrier has left leo_return, so it can never delay that burn. Then: set up, fuel, bind landing code, come home."""
import os, sqlite3, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from ground_segment.config import DB_PATH
from tools.act import act
from tools.mission import ok, pulse
from tools.clean_orbit import craft, wait
from tools.probe import last_receipts

def gone(dest, since):
    """True once the server's receipt says a craft has left leo_return for dest."""
    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as d:
        return d.execute("select count(*) from packets where kind='action_receipt' and tick>=? and json_extract(data,'$.ok')=1 and json_extract(data,'$.summary') like ?", (since, f"Lambert departure%leo_return -> {dest} %")).fetchone()[0] > 0

def main(kit, label, carrier_dest, metals=0.0):
    start = pulse()[0]
    while not gone(carrier_dest, start): time.sleep(1)
    ok(act(f"cap-{label}-deploy", [{"kind": "deploy_kit", "kit_id": kit, "label": label}], 60), 1, "deploy")
    wait(label, "leo_return", 120)
    ok(act(f"cap-{label}-prep", [{"kind": "refuel_assembly", "assembly_id": label, "lox_tonnes": .77, "lch4_tonnes": .21},
        {"kind": "bind_flight_software", "assembly_id": label, "phase": "atmospheric_reentry", "program_id": "ken_reentry_v1"}], 40), 2, "prep")
    t = pulse()[0]
    act(f"cap-{label}-home", [{"kind": "launch_transit", "assembly_id": label, "destination_node": "earth_uchinoura", "tof_hours": 2.0, "transfer_mode": "lambert",
        "entry_fpa_deg": -3.5, **({"cargo": {"metals": metals}} if metals else {})}], 30)
    time.sleep(20)
    print("CAPSULE", *last_receipts(t), sep="\n", flush=True); print(craft(label), flush=True)

if __name__ == "__main__":
    if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: live orders. Set SP_LIVE=1.")
    a = sys.argv[1:]; main(a[0], a[1], a[2], float(a[3]) if len(a) > 3 else 0.0)
