"""Heavy rocket with cargo and stations to a low orbit that has a repair station.
Silicon lets the fabricators there turn scrap metal into spare parts (1.4 t metal + 0.3 t silicon -> 1.25 t parts).
Usage: python ops/tools/supply.py N node silicon=24,structural_parts=26 [blueprint ...]   (any Earth goods)
MAX_DEBRIS=80 in the environment allows a rescue flight into a dirty orbit."""
import os, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act
from tools.mission import ok, pulse, debris
AZ = {"leo_return": 46.55, "leo_freeflyer": 90.0}
MASS = {"Compute-LEO-1": 13.2, "Compute-High-1": 12.3, "Compute-Fab-1": 12.4}
COST = {"Compute-LEO-1": 233_000, "Compute-High-1": 219_500, "Compute-Fab-1": 178_500}
MAX_T, MAX_DEBRIS = 52.0, float(os.environ.get("MAX_DEBRIS", 12))   # heaviest load flown so far

PRICE = {"silicon": 2_600, "structural_parts": 4_500, "avionics": 36_000, "lox": 400, "lh2": 900}

def main(n, node, goods, bps):
    load = sum(goods.values()) + sum(MASS[b] for b in bps)
    if load > MAX_T + 1e-6: raise SystemExit(f"{load:.1f} t is more than the {MAX_T} t we have flown")
    cost = 560_000 + sum(q * PRICE[g] for g, q in goods.items()) + sum(COST[b] for b in bps)
    cash = pulse()[1]["cash"]
    if cash - cost < 500_000: raise SystemExit("would break the $500k reserve")
    if debris(node)[0] > MAX_DEBRIS: raise SystemExit(f"{node} too dirty, nothing bought")
    home, ship = "earth_uchinoura", f"heavy-{n}"
    kits = [(f"kit-{n}{c}", f"compute-{n}{c}", b) for c, b in zip("abcd", bps)]
    acts = [{"kind": "build_assembly", "blueprint_id": b, "node_id": home, "packed": True, "label": k} for k, _, b in kits]
    acts += [{"kind": "spot_trade", "node_id": "earth", "commodity": g, "delta_tonnes": round(q + 0.01, 3)} for g, q in goods.items()]
    if acts: ok(act(f"sup-{n}-load", acts, 30), len(acts), "load")      # cargo first, rocket second
    rocket = [{"kind": "build_assembly", "blueprint_id": "Banjo-Heavy-A", "node_id": home, "label": ship}]
    rocket += [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": q} for c, q in
               (("lox", 500.0), ("lox", 195.6), ("lch4", 143.0), ("lh2", 31.5))]
    ok(act(f"sup-{n}-rocket", rocket, 30), len(rocket), "rocket")
    ok(act(f"sup-{n}-prep", [
        {"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": 695.53, "lch4_tonnes": 143.0, "lh2_tonnes": 31.45},
        {"kind": "bind_flight_software", "assembly_id": ship, "phase": "ascent", "program_id": "ken_ascent_heavy_v2"}]), 2, "prep")
    end = time.time() + 600
    while pulse()[1]["home_weather"]["clearance"] != "clear":
        if time.time() > end: raise SystemExit("weather hold, rocket is fuelled on the pad")
        time.sleep(1)
    if debris(node)[0] > MAX_DEBRIS: raise SystemExit("orbit too dirty, rocket is fuelled on the pad")
    order = {"kind": "launch_transit", "assembly_id": ship, "destination_node": node, "launch_azimuth_deg": AZ[node], "kits": [k for k, _, _ in kits]}
    if goods: order["cargo"] = goods
    ok(act(f"sup-{n}-launch-{pulse()[0]}", [order]), 1, "launch")
    def wait(label):
        for _ in range(120):
            a = next((x for x in pulse()[1]["assemblies"] if x["label"] == label), None)
            if a and a["node_id"] == node and not a["in_transit"] and a["link_tier"] == "high_gain_pass": return
            time.sleep(.5)
        raise SystemExit(f"timed out waiting for {label}")
    wait(ship)
    if kits:
        ok(act(f"sup-{n}-deploy", [{"kind": "deploy_kit", "kit_id": k, "label": l} for k, l, _ in kits], 30), len(kits), "deploy")
        for _, l, _ in kits: wait(l)
    s = []
    for _, l, b in kits:
        s += [{"kind": "bind_site_autonomy", "assembly_id": l, "program_id": "ken_compute_v3"},
              {"kind": "set_policy", "assembly_id": l, "enabled": True, "duty_cycle": 1.0, "priority": 1, **({"recipe": "fabricate_parts"} if b == "Compute-Fab-1" else {})}]
    s.append({"kind": "scrap_assembly", "assembly_id": ship})
    ok(act(f"sup-{n}-setup", s, 30), len(s), "setup")

if __name__ == "__main__":
    goods = {k: float(v) for k, v in (x.split("=") for x in sys.argv[3].split(",") if x)}
    main(sys.argv[1], sys.argv[2], goods, sys.argv[4:])
