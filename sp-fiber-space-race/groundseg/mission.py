"""Step-by-step launch runbook. Each step is safe to re-run: the ledger dedupes.

usage: python -m groundseg.mission <step> [mission_number]
steps: stand, software, fuel, station, launch, deploy, autostand
"""

import json
import sys
from pathlib import Path

from groundseg.ops import ROOT, Ops

ROCKET_BP = "bp_starter_lifter_mk1"
STATION_BP = "Bensalem Compute Station"
STATION_MODULES = ["compute_cluster"] * 2 + ["solar_array"] * 4 + ["radiator"] * 2
STATION_MASS_T = 3.0 + 2 * 2.4 + 4 * 0.85 + 2 * 1.0
DEST = "leo_return"
AZIMUTH = 137.3  # cos(inc) = cos(lat) * sin(az) gives 51.64 deg from Atacama, no plane change
FUEL = {"lox": 414.2, "lch4": 90.3, "lh2": 15.8}


def show(receipts):
    for r in receipts:
        print(json.dumps(r)[:700])


def main():
    step = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    rocket = "asm_starter_lifter_1" if n == 1 else f"atlantis-lifter-{n}"
    kit = f"bensalem-{n}"
    ops = Ops()
    ascent = (ROOT / "flight/ascent_v1.py").read_text()
    fdir = (ROOT / "flight/station_fdir_v6.py").read_text()

    if step == "stand":
        body = {"blueprint_id": ROCKET_BP, "phase": "ascent", "launch_azimuth_deg": AZIMUTH,
                "payload_mass_t": STATION_MASS_T, "script": ascent}
        if len(sys.argv) > 3:
            body["dispersion_seed"] = int(sys.argv[3])
        reply = ops.http.post("/v1/company/test-stand/flight", json=body, timeout=120)
        out = reply.json()
        Path(ROOT / "data" / f"stand_{n}_{sys.argv[3] if len(sys.argv) > 3 else 'nominal'}.json").write_text(json.dumps(out))
        print(reply.status_code, json.dumps({k: v for k, v in out.items() if not isinstance(v, (list, dict))})[:1500])
        ops.decide("Qualify ascent on the official stand",
                   "The free local twin passed 150 of 150 flights. One paid run confirms the server agrees before real hardware flies.",
                   confidence=0.9, outcome=out.get("outcome"))
    elif step == "autostand":
        reply = ops.http.post("/v1/company/test-stand/autonomy",
                              json={"code": fdir, "scenario": sys.argv[3], "ticks": 48}, timeout=120)
        out = reply.json()
        Path(ROOT / "data" / f"autostand_{sys.argv[3]}.json").write_text(json.dumps(out))
        print(reply.status_code, json.dumps(out)[:2500])
    elif step == "software":
        show(ops.act("sw-ascent-v1", [
            {"kind": "upload_flight_software", "name": "ascent_v1", "phase": "ascent", "source": ascent}],
            "Upload the qualified ascent guidance."))
        show(ops.act("sw-fdir-v1", [
            {"kind": "upload_site_autonomy", "name": "station_fdir_v6", "source": fdir}],
            "Upload the station keeper that matches compute load to power and heat."))
    elif step == "rocket":
        show(ops.act(f"m{n}-rocket", [
            {"kind": "build_assembly", "blueprint_id": ROCKET_BP, "node_id": "earth", "label": rocket}],
            "Build another lifter. A station repays its whole launch within minutes.", cost_usd=207_000))
    elif step == "fuel":
        show(ops.act(f"m{n}-bind", [
            {"kind": "bind_flight_software", "assembly_id": rocket, "phase": "ascent", "program_id": "ascent_v1"}],
            "Bind ascent guidance to the lifter."))
        show(ops.act(f"m{n}-fuel-buy", [
            {"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": t} for c, t in FUEL.items()],
            "Buy exactly one full propellant load. Atacama sells propellant 4% under world price.", cost_usd=105_000))
        show(ops.act(f"m{n}-refuel", [
            {"kind": "refuel_assembly", "assembly_id": rocket, "lox_tonnes": 414.07, "lch4_tonnes": 90.2, "lh2_tonnes": 15.73}],
            "Load propellant right away so liquid hydrogen does not boil off in storage."))
    elif step == "station":
        if n == 1:
            show(ops.act("bp-bensalem", [
                {"kind": "register_blueprint", "name": STATION_BP, "frame": "frame_orbital", "modules": STATION_MODULES}],
                "Design the Bensalem station: two compute clusters, four solar arrays, two radiators, 13.2 t to fit one lifter."))
        show(ops.act(f"m{n}-kit", [
            {"kind": "build_assembly", "blueprint_id": STATION_BP, "node_id": "earth", "packed": True,
             "label": kit, "insured": True}],
            "Build the station as a packed kit, insured because the 400 km shell has live debris strikes.", cost_usd=330_000))
    elif step == "launch":
        show(ops.act(f"m{n}-launch", [
            {"kind": "launch_transit", "assembly_id": rocket, "destination_node": DEST,
             "launch_azimuth_deg": AZIMUTH, "kits": [kit]}],
            "Launch to the 400 km hub at 51.6 degrees, the inclination Atacama reaches with no plane change.",
            wait_ticks=6))
    elif step == "deploy":
        show(ops.act(f"m{n}-deploy", [{"kind": "deploy_kit", "kit_id": kit, "label": kit}],
                     "Unpack the station in orbit."))
        show(ops.act(f"m{n}-bind-fdir", [
            {"kind": "bind_site_autonomy", "assembly_id": kit, "program_id": "station_fdir_v6"},
            {"kind": "set_policy", "assembly_id": kit, "enabled": True, "duty_cycle": 0.8, "priority": 1}],
            "Hand the station to its onboard keeper so it earns without ground contact."))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
