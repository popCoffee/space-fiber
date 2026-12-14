"""Two probes on a Banjo-Heavy-A: one stays in low orbit (debris test), one goes to the Moon. Run from the repo root.

    uv run python ops/tools/scout.py plan 1360 1700       # free: list departure windows
    SP_LIVE=1 ... scout.py build N                     # buys rocket, fuel, two probes
    SP_LIVE=1 ... scout.py fly N DEPART_TICK TOF_HOURS # launches, transfers, deploys
    SP_LIVE=1 ... scout.py scan N                      # scans the sites in SCANS
"""
import math, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT.parent)); sys.path.insert(0, str(ROOT))
from astro.kepler import MU
from astro.lambert import _norm, lambert, node_state_about, transfer_dv

PROBE = ["sensor_suite", "comms_relay", "solar_array", "radiator"]   # on frame_orbital
PROBE_T, SHIP_DRY_T, VE = 6.55, 24.861, 463.7907 * 9.80665
MARGIN_KMS = 0.15
COST = 700_000
SCANS = [("Procellarum north", 35, -40), ("Procellarum south", 0, -35), ("Mare Imbrium", 33, -16),
         ("Mare Tranquillitatis", 8.5, 31.4), ("Shackleton rim", -85, 0), ("South Pole-Aitken", -53, -169)]

def capability(payload_t=PROBE_T, launched_t=2 * PROBE_T):
    """dv (km/s) left in low orbit. Fuel left comes from real flights: 49.6 t at 12.35 t payload, 15.6 t at 52 t."""
    fuel = 49.6 + (12.35 - launched_t) * 0.858
    dry = SHIP_DRY_T + payload_t
    return VE * math.log((dry + fuel) / dry) / 1000

def moon_dv(tick, tof):
    """Worst of two estimates: with and without the Moon's gravity helping the capture burn."""
    plain = transfer_dv("leo_return", "llo_depot", tick, tof)
    r1, v1 = node_state_about("leo_return", "earth", tick); r2, v2 = node_state_about("moon", "earth", tick + tof / 8.64)
    s = lambert(r1, r2, tof * 3600, MU["earth"])
    if not plain or not s: return None
    vc = math.sqrt(4902.8 / 1837.4)
    capture = _norm([a - b for a, b in zip(s[0], v1)]) + math.sqrt(_norm([a - b for a, b in zip(s[1], v2)]) ** 2 + 2 * vc * vc) - vc
    return max(plain["dv_total_kms"], capture)

def windows(t0, t1):
    lim, out = capability() - MARGIN_KMS, []
    for t in range(t0, t1):
        best = min(((dv, tof) for tof in range(50, 240, 6) for dv in [moon_dv(t, tof)] if dv), default=None)
        if best and best[0] <= lim: out.append((t, best[1], best[0]))
    return out

def build(n):
    from tools.act import act
    from tools.mission import ok, pulse
    cash = pulse()[1]["cash"]
    if cash - COST < 500_000: raise SystemExit(f"cash {cash:.0f} would break the $500k reserve")
    home, ship = "earth_uchinoura", f"heavy-{n}"
    # Probes first: if the server refuses them, ok() stops here before the rocket is bought.
    kits = [{"kind": "build_assembly", "blueprint_id": "Scout-Probe-1", "node_id": home, "packed": True, "label": f"{k}-kit-{n}"} for k in ("probe", "tug")]
    ok(act(f"scout-{n}-probes", [{"kind": "register_blueprint", "name": "Scout-Probe-1", "frame": "frame_orbital", "modules": PROBE},
        {"kind": "upload_site_autonomy", "name": "ken_probe_v1", "source": (ROOT / "flight_sw/site_probe_v1.py").read_text()}] + kits, 40), 4, "probes")
    rocket = [{"kind": "build_assembly", "blueprint_id": "Banjo-Heavy-A", "node_id": home, "label": ship}]
    rocket += [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": q}
               for c, q in (("lox", 500.0), ("lox", 195.6), ("lch4", 143.0), ("lh2", 31.5))]
    ok(act(f"scout-{n}-rocket", rocket, 40), len(rocket), "rocket")
    ok(act(f"scout-{n}-prep", [
        {"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": 695.53, "lch4_tonnes": 143.0, "lh2_tonnes": 31.45},
        {"kind": "bind_flight_software", "assembly_id": ship, "phase": "ascent", "program_id": "ken_ascent_heavy_v2"}]), 2, "prep")

def fly(n, depart, tof):
    from tools.act import act, send_now
    from tools.mission import ok, pulse
    ship, kit, probe, tug_kit, tug = f"heavy-{n}", f"probe-kit-{n}", f"probe-{n}", f"tug-kit-{n}", f"tug-{n}"
    dv = moon_dv(depart, tof)
    if not dv or dv > capability() - MARGIN_KMS: raise SystemExit(f"window needs {dv} km/s, too much")
    def craft(label): return next((a for a in pulse()[1]["assemblies"] if a["label"] == label), None)
    def wait(label, node, secs):
        end = time.time() + secs
        while time.time() < end:
            a = craft(label)
            if a and a["node_id"] == node and not a["in_transit"] and a["link_tier"] == "high_gain_pass": return
            time.sleep(1)
        raise SystemExit(f"timed out waiting for {label} at {node}")
    while pulse()[0] < depart - 10: time.sleep(1)
    while pulse()[1]["home_weather"]["clearance"] != "clear":
        if pulse()[0] > depart - 5: raise SystemExit("weather held us past the window; rocket is still on the pad")
        time.sleep(1)
    ok(act(f"scout-{n}-launch-{depart}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": "leo_return",
        "launch_azimuth_deg": 46.55, "kits": [kit, tug_kit]}]), 1, "launch")
    wait(ship, "leo_return", 60)
    while pulse()[0] < depart - 1: time.sleep(.1)
    if pulse()[0] != depart - 1: raise SystemExit("missed the burn tick; rocket is in low orbit with fuel")
    send_now(f"scout-{n}-depart-{depart}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": "llo_depot",
        "tof_hours": float(tof), "transfer_mode": "lambert", "kits": [kit]}])
    end = time.time() + 25
    while time.time() < end and not (craft(ship) or {}).get("in_transit"): time.sleep(.5)
    if not (craft(ship) or {}).get("in_transit"): raise SystemExit("rocket did not leave for the Moon; read the receipts")
    print("Moon departure confirmed at tick", pulse()[0])
    # The Moon burn comes first because its window is one tick wide; the tug can start late.
    act(f"scout-{n}-tug", [{"kind": "deploy_kit", "kit_id": tug_kit, "label": tug}], 30)
    wait(tug, "leo_return", 60)
    act(f"scout-{n}-tug-start", [{"kind": "bind_site_autonomy", "assembly_id": tug, "program_id": "ken_probe_v1"},
        {"kind": "set_policy", "assembly_id": tug, "enabled": True, "duty_cycle": 1.0, "priority": 1}], 30)
    wait(ship, "llo_depot", 240)
    ok(act(f"scout-{n}-deploy", [{"kind": "deploy_kit", "kit_id": kit, "label": probe}], 60), 1, "deploy")
    wait(probe, "llo_depot", 60)
    ok(act(f"scout-{n}-start", [{"kind": "bind_site_autonomy", "assembly_id": probe, "program_id": "ken_probe_v1"},
        {"kind": "set_policy", "assembly_id": probe, "enabled": True, "duty_cycle": 1.0, "priority": 1},
        {"kind": "scrap_assembly", "assembly_id": ship}], 60), 3, "start")

def scan(n):
    from tools.act import act
    for i, (name, lat, lon) in enumerate(SCANS):
        print(name)
        act(f"scout-{n}-scan-{i}", [{"kind": "scan_surface_swathe", "assembly_id": f"probe-{n}", "body_id": "moon",
            "center_lat_deg": float(lat), "center_lon_deg": float(lon), "radius_deg": 12.0}], 30)

if __name__ == "__main__":
    cmd, a = sys.argv[1], sys.argv[2:]
    if cmd == "plan":
        print(f"rocket can do {capability():.2f} km/s, keeping {MARGIN_KMS} spare")
        for t, tof, dv in windows(int(a[0]), int(a[1])): print(f"depart tick {t}  tof {tof} h ({math.ceil(tof/8.64)} ticks)  needs {dv:.2f} km/s")
    elif cmd == "build": build(a[0])
    elif cmd == "fly": fly(a[0], int(a[1]), float(a[2]))
    elif cmd == "scan": scan(a[0])
    else: raise SystemExit(__doc__)
