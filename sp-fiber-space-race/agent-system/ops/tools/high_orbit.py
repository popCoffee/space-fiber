"""Heavy-A rocket plus one station: Earth -> leo_return -> high orbit. Usage: python tools/high_orbit.py N dest"""
import sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent)); sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.mission import ok, pulse
from astro.lambert import transfer_dv

def best(src, dst, t, tofs):
    c = [(r["dv_total_kms"], tof) for tof in tofs for r in [transfer_dv(src, dst, t, tof)] if r]
    return sorted(c)

def main(n, dst):
    home, ship, kit, st = "earth_uchinoura", f"heavy-{n}", f"high-kit-{n}", f"compute-{n}"
    ok(act(f"ken-h{n}-build", [
        {"kind": "build_assembly", "blueprint_id": "Banjo-Heavy-A", "node_id": home, "label": ship},
        {"kind": "build_assembly", "blueprint_id": "Compute-High-1", "node_id": home, "packed": True, "label": kit},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 500.0},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 195.6},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lch4", "delta_tonnes": 143.0},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lh2", "delta_tonnes": 31.5}]), 6, "build")
    ok(act(f"ken-h{n}-prep", [
        {"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": 695.53, "lch4_tonnes": 143.0, "lh2_tonnes": 31.45},
        {"kind": "bind_flight_software", "assembly_id": ship, "phase": "ascent", "program_id": "ken_ascent_heavy_v2"}]), 2, "prep")
    # Only go up when a departure a few ticks later is affordable.
    tofs = list(range(400, 4000, 50)) if dst == "sel1_sentinel" else list(range(40, 500, 6))
    while True:
        t, p = pulse()
        w = min((best("leo_return", dst, t + k, tofs)[0], k) for k in range(5, 9))
        print(t, p["home_weather"]["clearance"], "best departure", w)
        if p["home_weather"]["clearance"] == "clear" and w[0][0] < 3.72: break
        time.sleep(2)
    ok(act(f"ken-h{n}-launch-{t}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": "leo_return",
                                     "launch_azimuth_deg": 46.55, "kits": [kit]}]), 1, "launch")
    for _ in range(60):
        t, p = pulse(); a = [x for x in p["assemblies"] if x["label"] == ship]
        if a and a[0]["node_id"] == "leo_return" and not a[0]["in_transit"]: break
        time.sleep(.5)
    print("in LEO", t, a[0])
    for i in range(25):
        t, _ = pulse(); dv, tof = best("leo_return", dst, t + 1, tofs)[0]
        print("depart", t + 1, "tof", tof, "dv", round(dv, 3))
        if dv < 3.95:
            got = act(f"ken-h{n}-depart-{t}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": dst,
                                              "tof_hours": float(tof), "transfer_mode": "lambert", "kits": [kit]}], 15)
            if got and got[0][1].get("ok"): break
        time.sleep(2.5)
    else: raise SystemExit("never departed")
    while True:
        t, p = pulse(); a = [x for x in p["assemblies"] if x["label"] == ship]
        if a and a[0].get("node_id") == dst and not a[0]["in_transit"]: break
        time.sleep(1)
    act(f"ken-h{n}-deploy", [{"kind": "deploy_kit", "kit_id": kit, "label": st},
        {"kind": "bind_site_autonomy", "assembly_id": st, "program_id": "ken_compute_v3"},
        {"kind": "set_policy", "assembly_id": st, "enabled": True, "duty_cycle": 1.0, "priority": 1}], 60)

if __name__ == "__main__": main(int(sys.argv[1]), sys.argv[2])
