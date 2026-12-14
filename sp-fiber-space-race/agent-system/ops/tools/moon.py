"""HELD, do not fly (tick 4000): the mine code froze and died about 20 ticks into the paid lunar-night test; a night lasts about 41.
Moon mine: three fuel rockets, then a carrier that lands a mine with a catapult at 6 N, 23 W.
python ops/tools/moon.py N START_TICK DEPART:TOF_H[,DEPART:TOF_H...]"""
import math, os, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT.parent))
from astro.lambert import transfer_dv
from tools.act import act, send_now
from tools.clean_orbit import check, craft, supply, up
from tools.mission import ok, pulse
from tools.probe import built, fill, last_receipts
LAT, LON, LOX, LH2 = 6.0, -23.0, 42.0, 10.0
DRY, MINE, LANDING = 24.9, 25.2, 37.0      # tonnes; the landing code needs 36 t of fuel left on arrival

def fuel_needed(dv_kms):
    """Fuel at departure so that LANDING tonnes are left, with 4% extra because the server charges more than our model."""
    return (DRY + MINE + LANDING) * math.exp(dv_kms * 1.04 / 4.548) - DRY - MINE

def main(n, start, wins):
    ship, kit, mine = f"heavy-{n}", f"moon-kit-{n}", f"mine-{n}"
    while pulse()[0] < start: time.sleep(1)
    check(3_000_000)
    for k in "abc": supply(f"{n}{k}", LOX, LH2)
    if not built(kit): ok(act(f"moon-{n}-kit", [{"kind": "build_assembly", "blueprint_id": "Moon-Mine-1", "node_id": "earth_uchinoura", "packed": True, "label": kit}], 30), 1, "kit")
    up(n, [kit], {})
    ok(act(f"moon-{n}-descent", [{"kind": "bind_flight_software", "assembly_id": ship, "phase": "powered_descent", "program_id": "ken_descent_moon_v2"}], 20), 1, "descent code")
    fill(f"moon-{n}", ship, LOX * 3, LH2 * 3)
    need = max(fuel_needed(transfer_dv("leo_return", "moon", d, h)["dv_total_kms"]) for d, h in wins[:2])
    if ((craft(ship) or {}).get("fuel_t") or 0) < need + 2:
        print("short of fuel, need", round(need), "- sending one more tanker", flush=True)
        supply(f"{n}d", LOX, LH2); fill(f"moon-{n}-top", ship, LOX, LH2)
    print("fuel on board", (craft(ship) or {}).get("fuel_t"), "at", pulse()[0], flush=True)
    for depart, tof in wins:
        if pulse()[0] > depart - 1: print("missed", depart); continue
        if ((craft(ship) or {}).get("fuel_t") or 0) < fuel_needed(transfer_dv("leo_return", "moon", depart, tof)["dv_total_kms"]): print("not enough fuel for", depart); continue
        while pulse()[0] < depart - 1: time.sleep(.1)
        send_now(f"moon-{n}-depart-{depart}", [{"kind": "launch_transit", "assembly_id": ship, "target_body": "moon", "target_lat_deg": LAT, "target_lon_deg": LON,
            "tof_hours": float(tof), "transfer_mode": "lambert", "kits": [kit]}])
        end = time.time() + 9
        while time.time() < end and not (craft(ship) or {}).get("in_transit"): time.sleep(.3)
        print(*last_receipts(depart - 1)[:2], sep="\n", flush=True)
        if (craft(ship) or {}).get("in_transit"): break
    else: raise SystemExit("did not depart; carrier is waiting at leo_return")
    print("DEPARTED for the Moon at", pulse()[0], flush=True)
    end = time.time() + 200
    while time.time() < end and ((craft(ship) or {}).get("in_transit") or (craft(ship) or {}).get("node_id") == "leo_return"): time.sleep(.5)
    a = craft(ship)
    if not a: raise SystemExit("LOST: the carrier is gone")
    print("LANDED at", a["node_id"], "tick", pulse()[0], flush=True)
    ok(act(f"moon-{n}-deploy", [{"kind": "deploy_kit", "kit_id": kit, "label": mine}], 60), 1, "deploy")
    while not craft(mine): time.sleep(.5)
    ok(act(f"moon-{n}-start", [{"kind": "bind_site_autonomy", "assembly_id": mine, "program_id": "ken_mine_v2"},
        {"kind": "set_policy", "assembly_id": mine, "enabled": True, "duty_cycle": 1.0, "priority": 1, "extract_target": "rare_earths", "recipe": "refine_rare_earths"}], 60), 2, "start")
    print("MINING at tick", pulse()[0], craft(mine), flush=True)

if __name__ == "__main__":
    if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: live orders. Set SP_LIVE=1.")
    a = sys.argv[1:]; main(a[0], int(a[1]), [tuple(map(int, w.split(":"))) for w in a[2].split(",")])
