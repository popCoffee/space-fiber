"""Deep-space probe: one fuel rocket to leo_return, then a carrier with one Scout-Probe-1 refuels there and burns onward.
Usage: python ops/tools/probe.py fly N dest START_TICK DEPART:TOF_H[,DEPART:TOF_H...] [descent_program]
Waits for START_TICK, flies the fuel rocket and the carrier, then tries each window in order. A refused burn prints the
server's reason (including how much fuel it wanted) and the next window is tried. The carrier is kept as a craft at the target.
Set PILOT=1 to add a mine with a catapult, one return capsule and its kerosene, which needs a second fuel rocket."""
import os, re, sqlite3, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from tools.act import act, send_now
from tools.mission import ok, pulse
from tools.clean_orbit import craft, up, supply, check
from ground_segment.config import DB_PATH
LOX, LH2 = 41.5, 10.5      # one fuel rocket; the carrier's own leftover is short of hydrogen, so send extra

EXTRA = {"lox": 16.0, "lh2": 8.0, "silicon": 26.0}      # third tanker for the heavy mining flight: spare fuel, plus silicon for our factories

def next_try(lox, lh2, why):
    """Smaller request after a refusal: take what storage really has, or fix the oxygen-to-hydrogen balance."""
    m = re.search(r"insufficient (lox|lh2) .*have ([0-9.]+)t", why)
    if m and m[1] == "lox": return float(m[2]) * .985, lh2
    if m: return lox, float(m[2]) * .985
    r = re.search(r"LOX is ([0-9.]+)%", why)
    if r: return (lox, lh2 * .92) if float(r[1]) < 85.7 else (lox * .92, lh2)
    return lox * .95, lh2 * .95

def fill(n, ship, lox, lh2):
    for i in range(12):
        r = act(f"deep-{n}-fill-{i}", [{"kind": "refuel_assembly", "assembly_id": ship, "lox_tonnes": round(lox, 2), "lh2_tonnes": round(lh2, 2)}], 15)
        bad = [str(d.get("summary", "")) for _, d in r or [] if not d.get("ok", True)]
        if r and not bad: return True
        lox, lh2 = next_try(lox, lh2, bad[0] if bad else "")
    return False

def last_receipts(tick):
    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as d:
        return d.execute("select tick, json_extract(data,'$.ok'), json_extract(data,'$.summary') from packets where kind='action_receipt' and tick>=? order by recv desc limit 6", (tick,)).fetchall()

def there(label, node, secs):
    end = time.time() + secs
    while time.time() < end:
        a = craft(label)
        if a and a["node_id"] == node and not a["in_transit"]: return a
        time.sleep(1)
    raise SystemExit(f"timed out waiting for {label} at {node}")

def extras(n):
    """Mining pilot: (kit label, station label, blueprint, station code, policy)."""
    if os.environ.get("PILOT") != "1": return [], {}
    return ([(f"mine-kit-{n}", f"mine-{n}", "Ryugu-Mine-2", "ken_mine_v2", {"extract_target": "rare_earths", "recipe": "refine_rare_earths"})] +
            [(f"cap-kit-{n}{c}", f"capsule-{n}{c}", "Return-Capsule-K", "ken_probe_v1", {}) for c in "a"]), {"rp1": .9}

def built(label):
    """True if this payload kit was already packed on Earth ahead of time (last receipt wins)."""
    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as d:
        return d.execute("select count(*) from packets where kind='action_receipt' and json_extract(data,'$.ok')=1 and json_extract(data,'$.summary') like ?", (f"packed payload kit '{label}'%",)).fetchone()[0] > 0

def aboard(i, kit, more, cargo):
    """Lighten the ship if early burns are refused: full load for two tries, then no capsules, then only the probe."""
    if i == 2: more, cargo = more[:1], {}
    if i >= 3: more, cargo = [], {}
    return [kit] + [x[0] for x in more], cargo, more

def fly(n, dest, start, wins, descent=None):
    more, cargo = extras(n)
    while pulse()[0] < start: time.sleep(1)
    check(3_000_000)
    ship, kit, probe, tank = f"heavy-{n}", f"deep-kit-{n}", f"deep-{n}", f"{n}t"
    supply(tank, LOX, LH2)
    if more:
        supply(tank + "2", LOX, LH2)
        ok(act(f"deep-{n}-extra", [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": q + .02} for c, q in EXTRA.items()], 15), len(EXTRA), "extra cargo")
        up(tank + "3", [], dict(EXTRA)); act(f"deep-{n}-extra-scrap", [{"kind": "scrap_assembly", "assembly_id": f"heavy-{tank}3"}], 12)
    loads = 2 if more else 1
    todo = [(k, b) for k, b in [(kit, "Scout-Probe-1")] + [(x[0], x[2]) for x in more] if not built(k)]
    ok(act(f"deep-{n}-kit", [{"kind": "build_assembly", "blueprint_id": b, "node_id": "earth_uchinoura", "packed": True, "label": k}
        for k, b in todo], 30), len(todo), "kits")
    if cargo: ok(act(f"deep-{n}-cargo", [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": q + .02} for c, q in cargo.items()], 15), len(cargo), "cargo")
    kits = [kit] + [x[0] for x in more]
    rider = [k for k in os.environ.get("RIDER", "").split(",") if k]      # kits that stay at leo_return, with a little methane for their engine
    fuel = {"lch4": .3} if rider else {}
    if fuel: ok(act(f"deep-{n}-rider-fuel", [{"kind": "spot_trade", "node_id": "earth", "commodity": "lch4", "delta_tonnes": .32}], 15), 1, "rider fuel")
    up(n, kits + rider, {**cargo, **fuel})
    if descent: ok(act(f"deep-{n}-descent", [{"kind": "bind_flight_software", "assembly_id": ship, "phase": "powered_descent", "program_id": descent}], 20), 1, "descent")
    fill(n, ship, LOX * loads + (EXTRA["lox"] if more else 0), LH2 * loads + (EXTRA["lh2"] if more else 0))      # at once: fuel left in storage boils away three times faster
    print("fuel on board", (craft(ship) or {}).get("fuel_t"), flush=True)
    for i, (depart, tof) in enumerate(wins):
        kits, cargo, more = aboard(i, kit, more, cargo)
        if pulse()[0] > depart - 1: print("missed", depart); continue
        while pulse()[0] < depart - 1: time.sleep(.1)
        send_now(f"deep-{n}-depart-{depart}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": dest, "tof_hours": float(tof), "transfer_mode": "lambert", "kits": kits, **({"cargo": cargo} if cargo else {})}])
        end = time.time() + 9
        while time.time() < end and not (craft(ship) or {}).get("in_transit"): time.sleep(.3)
        print(*last_receipts(depart - 1), sep="\n", flush=True)
        if (craft(ship) or {}).get("in_transit"): break
    else: raise SystemExit("did not depart; carrier is waiting at leo_return")
    print("DEPARTED for", dest, "at tick", pulse()[0], flush=True)
    there(ship, dest, 2.6 * (wins[-1][1] / 8.64 + 60) + 600)
    print("ARRIVED at", dest, "tick", pulse()[0], flush=True)
    ok(act(f"deep-{n}-deploy", [{"kind": "deploy_kit", "kit_id": k, "label": l} for k, l in [(kit, probe)] + [(x[0], x[1]) for x in more]], 180), 1 + len(more), "deploy")
    there(probe, dest, 120)
    ok(act(f"deep-{n}-start", [{"kind": "bind_site_autonomy", "assembly_id": probe, "program_id": "ken_probe_v1"},
        {"kind": "set_policy", "assembly_id": probe, "enabled": True, "duty_cycle": 1.0, "priority": 1}], 180), 2, "start")
    for _, label, _, code, policy in more:
        there(label, dest, 120)
        act(f"deep-{n}-start-{label}", [{"kind": "bind_site_autonomy", "assembly_id": label, "program_id": code},
            {"kind": "set_policy", "assembly_id": label, "enabled": True, "duty_cycle": 1.0, "priority": 1, **policy}], 120)
    print("PROBE RUNNING at", dest, "tick", pulse()[0], flush=True)

if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] != "fly": raise SystemExit(__doc__)
    fly(a[1], a[2], int(a[3]), [(int(x), float(y)) for x, y in (w.split(":") for w in a[4].split(","))], a[5] if len(a) > 5 else None)
