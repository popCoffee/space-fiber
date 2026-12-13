"""One Atlantis Heavy flight: build, fuel, load kits, launch, deploy, hand over to the keeper.

usage: python -m groundseg.heavy <flight_number> <compute_stations> <power_stations> [shell] [yards] [cargo_json] [buy_json]
cargo_json is what rides as loose cargo, in tonnes by commodity; buy_json is how much of it still has to be bought.
Every step goes through the ledger, so re-running after a crash resumes without duplicates.
"""

import json
import sys
import time

from groundseg.ops import Ops

HEAVY_BP = "Atlantis Heavy"
COMPUTE_BP = "Bensalem Compute Station"
POWER_BP = "Salomon Power Station Mk2"
KEEPER = "station_fdir_v6"
YARD_BP = "Joabin Service Yard"
# Each shell: launch azimuth from Atacama, payload qualified on the test stand, and why we go there.
SHELLS = {
    "leo_return": {"azimuth": 137.3, "max_payload_t": 55.4,
                   "why": "Launch to the 400 km hub, where our service yard keeps the fleet repaired."},
    "sso_polar": {"azimuth": 185.0, "max_payload_t": 41.0,
                  "why": "Launch south to the sun-synchronous shell, where a power station sees almost "
                         "constant sunlight and beams about twice the energy of one at 400 km."},
}
CASH_FLOOR_USD = 100_000


def main():
    n, n_compute, n_power = (int(x) for x in sys.argv[1:4])
    dest = sys.argv[4] if len(sys.argv) > 4 else "leo_return"
    n_yard = int(sys.argv[5]) if len(sys.argv) > 5 else 0
    cargo = json.loads(sys.argv[6]) if len(sys.argv) > 6 else None
    buy = json.loads(sys.argv[7]) if len(sys.argv) > 7 else cargo
    shell = SHELLS[dest]
    MAX_PAYLOAD_T = shell["max_payload_t"]
    ops = Ops()

    def run(key, actions, why, **kw):
        receipts = ops.act(key, actions, why, **kw)
        for r in receipts:
            print(r["data"].get("ok"), r["data"].get("summary"), flush=True)
        if len(receipts) < len(actions) or not all(r["data"].get("ok") for r in receipts):
            raise SystemExit(f"step {key} did not fully confirm; stopping before spending more")
        return receipts

    mass = 13.2 * n_compute + 7.8 * n_power + 13.4 * n_yard
    if cargo is None:
        cargo = {"structural_parts": max(0.2, min(3.0, round(MAX_PAYLOAD_T - mass - 0.1, 1)))}
        buy = cargo
    cargo = {k: round(v, 2) for k, v in cargo.items() if v > 0}
    buy = {k: round(v, 2) for k, v in buy.items() if v > 0}
    mass += sum(cargo.values())
    unit_usd = {"structural_parts": 4_400, "silicon": 2_000, "metals": 1_500, "avionics": 31_000}
    cost = 392_000 + 275_000 + 267_000 * n_compute + 116_000 * n_power + 168_000 * n_yard \
        + sum(unit_usd.get(k, 5_000) * v for k, v in buy.items())
    cash = ops.get("/v1/company/whoami")["cash_usd"]
    if mass > MAX_PAYLOAD_T + 0.05:
        raise SystemExit(f"manifest {mass} t exceeds the qualified {MAX_PAYLOAD_T} t")
    if cash - cost < CASH_FLOOR_USD and not ops.ledger.execute(
            "SELECT 1 FROM orders WHERE key=?", (f"h{n}-rocket",)).fetchone():
        raise SystemExit(f"cash {cash:,.0f} minus cost {cost:,.0f} would cross the floor")

    macro = ops.get("/v1/market/macro")["sectors"]
    prices = {k: round(v["clearing_price_usd"]) for k, v in macro.items()}
    rocket = f"atlantis-heavy-{n}"
    kits = [f"bensalem-h{n}-{i}" for i in range(1, n_compute + 1)] + [f"salomon-h{n}-{i}" for i in range(1, n_power + 1)]
    kits += [f"joabin-h{n}-{i}" for i in range(1, n_yard + 1)]
    yard_note = f" and {n_yard} service yard" if n_yard else ""
    cargo_note = ", ".join(f"{v:g} t {k.replace('_', ' ')}" for k, v in cargo.items())
    why = (f"Flight {n} to {dest}: {n_compute} compute and {n_power} power stations{yard_note}, plus {cargo_note} "
           f"to keep the fleet repaired, {mass:.1f} t in all. "
           f"Compute pays ${prices['orbital_compute']} per unit and power ${prices['beamed_energy']} per MWh this tick; "
           f"the flight costs about ${cost:,.0f} and should repay itself in under 20 minutes.")

    run(f"h{n}-rocket", [{"kind": "build_assembly", "blueprint_id": HEAVY_BP, "node_id": "earth", "label": rocket}],
        why, cost_usd=392_000)
    run(f"h{n}-bind", [{"kind": "bind_flight_software", "assembly_id": rocket, "phase": "ascent", "program_id": "ascent_v1"}],
        "Bind qualified ascent guidance.")
    run(f"h{n}-fuel", [
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 400.0},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lox", "delta_tonnes": 381.5},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lch4", "delta_tonnes": 143.1},
        {"kind": "spot_trade", "node_id": "earth", "commodity": "lh2", "delta_tonnes": 46.0},
    ] + [{"kind": "spot_trade", "node_id": "earth", "commodity": k, "delta_tonnes": v} for k, v in buy.items()],
        "Buy one propellant load and the repair supplies for the service yard.", cost_usd=275_000)
    run(f"h{n}-refuel", [{"kind": "refuel_assembly", "assembly_id": rocket,
                          "lox_tonnes": 781.24, "lch4_tonnes": 143.0, "lh2_tonnes": 45.76}], "Load propellant.")
    def blueprint(kit):
        return COMPUTE_BP if kit.startswith("bensalem") else YARD_BP if kit.startswith("joabin") else POWER_BP

    builds = [{"kind": "build_assembly", "blueprint_id": blueprint(k), "node_id": "earth", "packed": True, "label": k}
              for k in kits]
    if builds:
        run(f"h{n}-kits", builds, "Build the station kits for this flight.", cost_usd=cost - 667_000)
    launch = {"kind": "launch_transit", "assembly_id": rocket, "destination_node": dest,
              "launch_azimuth_deg": shell["azimuth"], "kits": kits, "cargo": cargo}
    for attempt in range(10):  # a weather scrub costs nothing; wait for the pad to clear and try again
        key = f"h{n}-launch" + (f"-r{attempt}" if attempt else "")
        receipts = ops.act(key, [launch], shell["why"], wait_ticks=8)
        for r in receipts:
            print(r["data"].get("ok"), r["data"].get("summary"), flush=True)
        if receipts and receipts[0]["data"].get("ok"):
            break
        if not receipts or "WEATHER SCRUB" not in (receipts[0]["data"].get("summary") or ""):
            raise SystemExit(f"step {key} did not confirm; stopping before spending more")
        time.sleep(10)
    else:
        raise SystemExit(f"flight {n}: weather kept the pad closed for ten attempts")
    time.sleep(6)
    if kits:
        run(f"h{n}-deploy", [{"kind": "deploy_kit", "kit_id": k, "label": k} for k in kits], "Unpack the stations.")
    actions = []
    for craft in kits + [rocket]:
        actions.append({"kind": "bind_site_autonomy", "assembly_id": craft, "program_id": KEEPER})
    for craft in kits:
        actions.append({"kind": "set_policy", "assembly_id": craft, "enabled": True, "duty_cycle": 1.0, "priority": 1})
    run(f"h{n}-keeper", actions, "Hand the new stations to the onboard keeper.")
    print(json.dumps({"flight": n, "kits": kits}))


if __name__ == "__main__":
    main()
