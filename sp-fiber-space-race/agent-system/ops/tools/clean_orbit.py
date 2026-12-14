"""Stations to a clean orbit: fuel rockets fill the storage at leo_return, a carrier refuels there and burns onward.
Usage: python ops/tools/clean_orbit.py supply N lox_t lh2_t [avionics_t]   one fuel rocket to leo_return, then scrapped
       python ops/tools/clean_orbit.py carry N dest lox_t lh2_t DEPART:TOF_H[,DEPART:TOF_H] Blueprint [Blueprint ...]
The second window is used only if the first order is refused or missed. The carrier is scrapped on arrival for spare parts."""
import os, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act, send_now
from tools.mission import ok, pulse, debris
HOME, STOP, AZ = "earth_uchinoura", "leo_return", 46.55
MAX_DEBRIS, RESERVE = float(os.environ.get("MAX_DEBRIS", 30)), 500_000

def craft(label): return next((a for a in pulse()[1]["assemblies"] if a["label"] == label), None)
def wait(label, node, secs):
    end = time.time() + secs
    while time.time() < end:
        a = craft(label)
        if a and a["node_id"] == node and not a["in_transit"] and a["link_tier"] == "high_gain_pass": return a
        time.sleep(.5)
    raise SystemExit(f"timed out waiting for {label} at {node}")
def check(cost):
    if pulse()[1]["cash"] - cost < RESERVE: raise SystemExit("would break the cash reserve")
    end = time.time() + 90                              # debris spikes usually clear by themselves, so wait before giving up
    while debris(STOP)[0] > MAX_DEBRIS:
        if time.time() > end: raise SystemExit("leo_return too dirty")
        time.sleep(4)

def up(n, kits, cargo):
    """Buy a heavy, fuel it and fly it to leo_return."""
    ship = f"heavy-{n}"
    b = [{"kind": "build_assembly", "blueprint_id": "Banjo-Heavy-A", "node_id": HOME, "label": ship}]
    b += [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": q}
          for c, q in (("lox", 500.0), ("lox", 195.6), ("lch4", 143.0), ("lh2", 31.5))]
    ok(act(f"co-{n}-rocket", b, 30), len(b), "rocket")
    ok(act(f"co-{n}-prep", [{"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": 695.53, "lch4_tonnes": 143.0, "lh2_tonnes": 31.45},
        {"kind": "bind_flight_software", "assembly_id": ship, "phase": "ascent", "program_id": "ken_ascent_heavy_v2"}], 30), 2, "prep")
    end = time.time() + 300
    while pulse()[1]["home_weather"]["clearance"] != "clear":
        if time.time() > end: raise SystemExit("weather hold, rocket is fuelled on the pad")
        time.sleep(1)
    check(0)
    order = {"kind": "launch_transit", "assembly_id": ship, "destination_node": STOP, "launch_azimuth_deg": AZ, "kits": kits}
    if cargo: order["cargo"] = cargo
    ok(act(f"co-{n}-launch-{pulse()[0]}", [order]), 1, "launch")
    return wait(ship, STOP, 60)

def supply(n, lox, lh2, av=0.0):
    goods = {k: v for k, v in (("lox", lox), ("lh2", lh2), ("avionics", av)) if v}
    if sum(goods.values()) > 52: raise SystemExit("too heavy")
    check(750_000)
    if not os.environ.get("STOCKED"): ok(act(f"co-{n}-cargo", [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": round(q + .02, 3)}
        for c, q in goods.items()]), len(goods), "cargo")
    up(n, [], goods)
    act(f"co-{n}-scrap", [{"kind": "scrap_assembly", "assembly_id": f"heavy-{n}"}], 12)   # not critical: the fuel is already delivered

def carry(n, dest, lox, lh2, wins, bps):
    av = float(os.environ.get("AVIONICS", 0))      # tonnes taken from storage at leo_return for the far repair station
    check(1_300_000)
    ship, kits = f"heavy-{n}", [(f"kit-{n}{c}", f"compute-{n}{'f' if b == 'Compute-Fab-1' else c}", b) for c, b in zip("abcd", bps)]
    ok(act(f"co-{n}-kits", [{"kind": "build_assembly", "blueprint_id": b, "node_id": HOME, "packed": True, "label": k} for k, _, b in kits]), len(kits), "kits")
    up(n, [k for k, _, _ in kits], {})
    while pulse()[0] < wins[0][0] - 16: time.sleep(1)
    for i, (o, k) in enumerate(((1.0, 1.0), (.97, .93), (.94, .86), (.9, .8), (.86, .74))):      # stored fuel boils away, so ask for less if refused
        r = act(f"co-{n}-fuel-{i}", [{"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": round(lox * o, 2), "lh2_tonnes": round(lh2 * k, 2)}], 12)
        if r and all(d.get("ok", True) for _, d in r): break
    print("fuel on board", craft(ship)["fuel_t"])
    for depart, tof in wins:
        if pulse()[0] > depart - 1: print("missed", depart); continue
        while pulse()[0] < depart - 1: time.sleep(.1)
        send_now(f"co-{n}-depart-{depart}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": dest,
            "tof_hours": tof, "transfer_mode": "lambert", "kits": [k for k, _, _ in kits], **({"cargo": {"avionics": av}} if av else {})}])
        end = time.time() + 9
        while time.time() < end and not (craft(ship) or {}).get("in_transit"): time.sleep(.3)
        if (craft(ship) or {}).get("in_transit"): break
    else: raise SystemExit("did not depart; carrier is waiting at leo_return")
    print("departed at tick", pulse()[0])
    wait(ship, dest, 400)
    ok(act(f"co-{n}-deploy", [{"kind": "deploy_kit", "kit_id": k, "label": l} for k, l, _ in kits], 40), len(kits), "deploy")
    s = []
    for _, l, b in kits:
        wait(l, dest, 60)
        s += [{"kind": "bind_site_autonomy", "assembly_id": l, "program_id": "ken_compute_v3"},
              {"kind": "set_policy", "assembly_id": l, "enabled": True, "duty_cycle": 1.0, "priority": 1, **({"recipe": "fabricate_parts"} if b == "Compute-Fab-1" else {})}]
    s.append({"kind": "scrap_assembly", "assembly_id": ship})
    ok(act(f"co-{n}-start", s, 40), len(s), "start")

if __name__ == "__main__":
    a = sys.argv[1:]
    if a[0] == "supply": supply(a[1], *map(float, a[2:]))
    else: carry(a[1], a[2], float(a[3]), float(a[4]), [(int(x), float(y)) for x, y in (w.split(":") for w in a[5].split(","))], a[6:])
