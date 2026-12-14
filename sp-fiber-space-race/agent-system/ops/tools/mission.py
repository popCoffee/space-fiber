"""Build a Starter Lifter plus a compute station, launch to an Earth shell, deploy and start it.
Usage: python tools/mission.py N [node] [azimuth]   (N makes labels and idempotency keys unique)"""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from ground_segment import store
from ground_segment.config import API, HEADERS
import httpx

def ok(got, n, what):
    bad = [d.get("summary") for _, d in got if not d.get("ok", True)]
    if len(got) < n or bad: raise SystemExit(f"STOP at {what}: {bad or 'missing receipts'}")

def pulse(): return store.latest(store.connect(), "telemetry_pulse")[0]

def debris(node):
    with httpx.Client(base_url=API, headers=HEADERS, timeout=20) as c:
        return [(x["orbital_debris_t"], x["collision_risk_pct"]) for x in c.get("/v1/catalog").json()["nodes"] if x["id"] == node][0]

def run(n, node, az, site="ken_compute_v3", bp="Compute-LEO-1", built=False, fueled=False):
    ship, kit, st = f"lifter-{n}", f"compute-kit-{n}", f"compute-{n}"
    home = "earth_uchinoura"
    if not built: ok(act(f"ken-m{n}-build", [
        {"kind": "build_assembly", "blueprint_id": "bp_starter_lifter_mk1", "node_id": home, "label": ship},
        {"kind": "build_assembly", "blueprint_id": bp, "node_id": home, "packed": True, "label": kit},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 415.0},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lch4", "delta_tonnes": 91.0},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lh2", "delta_tonnes": 16.0}]), 5, "build")
    if not fueled: ok(act(f"ken-m{n}-prep", [
        {"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": 414.06, "lch4_tonnes": 90.2, "lh2_tonnes": 15.73},
        {"kind": "bind_flight_software", "assembly_id": ship, "phase": "ascent", "program_id": "ken_ascent_v1"}]), 2, "prep")
    for _ in range(400):
        t, p = pulse()
        if p["home_weather"]["clearance"] == "clear": break
        time.sleep(2)
    else: raise SystemExit("weather never cleared")
    d = debris(node); print("debris", node, d)
    if d[0] > 20: raise SystemExit("orbit too dirty, holding launch")
    got = act(f"ken-m{n}-launch-{t}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": node,
                                   "launch_azimuth_deg": az, "kits": [kit]}])
    ok(got, 1, "launch")
    for _ in range(60):
        t, p = pulse()
        a = [x for x in p["assemblies"] if x["label"] == ship]
        if a and a[0]["node_id"] == node and not a[0]["in_transit"]: break
        time.sleep(1)
    else: raise SystemExit("ship did not arrive")
    print("arrived", t, a[0])
    ok(act(f"ken-m{n}-deploy", [
        {"kind": "deploy_kit", "kit_id": kit, "label": st},
        {"kind": "bind_site_autonomy", "assembly_id": st, "program_id": site},
        {"kind": "set_policy", "assembly_id": st, "enabled": True, "duty_cycle": 1.0, "priority": 1}], 90), 3, "deploy")
    # A spent rocket cannot dodge debris. Scrapping it keeps the orbit clean and leaves repair parts.
    act(f"ken-m{n}-scrap", [{"kind": "scrap_assembly", "assembly_id": ship}], 60)

if __name__ == "__main__":
    run(int(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "leo_freeflyer", float(sys.argv[3]) if len(sys.argv) > 3 else 90.0,
        built="built" in sys.argv)
