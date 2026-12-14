"""Power-beaming stations to geo_ring, where each sells about 3x as much as at leo_return (estimate until measured).
Fuel rockets first, then a carrier with six Beam-O1, refuelled at leo_return: python ops/tools/geo.py N FIRST_LABEL DEPART:TOF_H[,...] [TANKERS]"""
import json, math, os, re, sqlite3, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT.parent))
from astro.lambert import transfer_dv
from tools.act import act, send_now
from tools import clean_orbit
from tools.clean_orbit import check, craft, supply, up
clean_orbit.MAX_DEBRIS = 400     # these rockets only pass through leo_return, and their scrap feeds the repair stock
from tools.mission import ok, pulse
from tools.probe import built, fill, last_receipts
from ground_segment.config import DB_PATH
DRY, KIT, LOX, LH2, DST = 24.9, 7.8, 42.0, 10.0, "geo_ring"
HOME, MIN_IDLE_TICKS = "earth_uchinoura", 100      # a kit packed by a flight still under way is younger than this
PACKED = re.compile(r"packed payload kit '([^']+)' \((kit-\d+), blueprint Beam-O1, [\d.]+t\) at (\S+)")
REUSE_FILE = Path(DB_PATH).with_name("geo_reuse.json")    # {flight: {slot label: reused kit label}}, so RESUME flies the same kits

def fuel_needed(dv_kms, payload):
    """Fuel at departure, with 3% extra because the server charges a little more than our model."""
    return (DRY + payload) * (math.exp(dv_kms * 1.03 / 4.548) - 1)

def idle_beam_kits(receipts, tick, taken=()):
    """Labels of paid, packed Beam-O1 kits sitting idle at earth_uchinoura, oldest first. `receipts` is [(tick, summary)] of
    ok receipts. Idle: packed at least MIN_IDLE_TICKS ago and named (by id or label) in no later receipt (deploy, scrap...)."""
    packed = [(t, m[1], m[2]) for t, s in receipts if (m := PACKED.match(s or "")) and m[3] == HOME and t <= tick - MIN_IDLE_TICKS]
    out = []
    for t, label, kid in sorted(packed):
        used = any(t2 > t and (re.search(rf"\b{kid}\b", s or "") or f"'{label}'" in (s or "")) for t2, s in receipts)
        if not used and label not in taken and label not in out: out.append(label)
    return out

def reuse_plan(n, slots, tick, receipts, saved):
    """{slot label: idle kit label} for slots not yet built; `saved` holds earlier flights' choices (kept for RESUME)."""
    if str(n) in saved: return saved[str(n)]
    taken = {k for plan in saved.values() for k in plan.values()}
    return dict(zip(slots, idle_beam_kits(receipts, tick, taken)))

def plan_kits(n, slots, resume):
    """Reuse idle kits in place of building new ones (GEO_REUSE=0 turns it off). Any failure: build new ones as before."""
    if os.environ.get("GEO_REUSE", "1") == "0": return {}
    try:
        saved = json.loads(REUSE_FILE.read_text()) if REUSE_FILE.exists() else {}
        if resume: return saved.get(str(n), {})
        with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as d:
            rows = d.execute("select tick, json_extract(data,'$.summary') from packets where kind='action_receipt' and json_extract(data,'$.ok')=1").fetchall()
        plan = reuse_plan(n, [k for k in slots if not built(k)], pulse()[0], rows, saved)
        if plan:
            saved[str(n)] = plan; REUSE_FILE.write_text(json.dumps(saved, indent=1))
            print("reusing idle kits", plan, flush=True)
        return plan
    except Exception as e:
        print("kit reuse lookup failed, building new kits:", repr(e), flush=True)
        return {}

def main(n, first, wins, tankers=4):
    ship = f"heavy-{n}"; fab = os.environ.get("FAB")          # e.g. compute-91f: a repair station rides along in place of two beaming stations
    resume = bool(os.environ.get("RESUME"))          # carrier already at leo_return with its kits: just refuel if needed and go
    slots = [f"geo-kit-{k}" for k in range(first, first + (4 if fab else 6))]
    reuse = plan_kits(n, slots, resume)              # same blueprint and 7.8 t each, so the fuel maths is unchanged
    bp = {reuse.get(k, k): "Beam-O1" for k in slots}
    kits = [(reuse.get(k, k), f"beam-{k[8:]}") for k in slots] + ([(f"geo-fab-{n}", fab)] if fab else []); pay = KIT * 6
    if fab: bp[f"geo-fab-{n}"] = "Compute-Fab-1"
    if not resume: check(3_800_000)
    for k in "abcdef"[:0 if resume else tankers]: supply(f"{n}{k}", LOX, LH2)
    new = [k for k, _ in kits if not built(k)]
    if new and not resume: ok(act(f"geo-{n}-kits", [{"kind": "build_assembly", "blueprint_id": bp[k], "node_id": "earth_uchinoura", "packed": True, "label": k} for k in new], 30), len(new), "kits")
    while not resume and pulse()[0] < next((d for d, _ in wins if d > pulse()[0] + 20), 0) - 24: time.sleep(1)      # a parked carrier overheats and dies after about 40 ticks
    if not resume: up(n, [k for k, _ in kits], {})
    if ((craft(ship) or {}).get("fuel_t") or 0) < 100: fill(f"geo-{n}{'-r' if resume else ''}", ship, LOX * tankers, min(LH2 * tankers, 28.0))      # the hydrogen tank holds 31.46 t in all
    end = time.time() + 15
    while time.time() < end and ((craft(ship) or {}).get("fuel_t") or 0) < 100: time.sleep(.3)      # the fuel reading lags the receipt by a tick or two
    for depart, tof in wins:
        need = fuel_needed(transfer_dv("leo_return", DST, depart, tof)["dv_total_kms"], pay); have = (craft(ship) or {}).get("fuel_t") or 0
        print("fuel", round(have, 1), "need", round(need, 1), "for", depart, flush=True)
        if have < need or pulse()[0] > depart - 1: continue
        while pulse()[0] < depart - 1: time.sleep(.1)
        send_now(f"geo-{n}-depart-{depart}", [{"kind": "launch_transit", "assembly_id": ship, "destination_node": DST, "tof_hours": float(tof), "transfer_mode": "lambert", "kits": [k for k, _ in kits]}])
        end = time.time() + 12
        while time.time() < end and (craft(ship) or {}).get("node_id") == "leo_return" and not (craft(ship) or {}).get("in_transit"): time.sleep(.3)
        print(*last_receipts(depart - 1)[:2], sep="\n", flush=True)
        if (craft(ship) or {}).get("in_transit") or (craft(ship) or {}).get("node_id") == DST: break
    else: raise SystemExit("did not depart; carrier is waiting at leo_return")
    print("DEPARTED for", DST, "at", pulse()[0], flush=True)
    end = time.time() + 120
    while time.time() < end and (craft(ship) or {}).get("node_id") != DST or (craft(ship) or {}).get("in_transit"): time.sleep(.3)
    s = [{"kind": "deploy_kit", "kit_id": k, "label": l} for k, l in kits]
    ok(act(f"geo-{n}-deploy", s, 40), len(kits), "deploy")
    while not all(craft(l) for _, l in kits): time.sleep(.3)
    s = [x for _, l in kits for x in ({"kind": "bind_site_autonomy", "assembly_id": l, "program_id": "ken_compute_v3" if l == fab else "ken_beam_v1"},
        {"kind": "set_policy", "assembly_id": l, "enabled": True, "duty_cycle": 1.0 if l == fab else 1.5, "priority": 1, **({"recipe": "fabricate_parts"} if l == fab else {})})]
    ok(act(f"geo-{n}-start", s + [{"kind": "scrap_assembly", "assembly_id": ship}], 40), 2 * len(kits) + 1, "start")
    print("BEAMING from", DST, "at tick", pulse()[0], flush=True)

if __name__ == "__main__":
    if os.environ.get("SP_LIVE") != "1": raise SystemExit("Refusing: live orders. Set SP_LIVE=1.")
    a = sys.argv[1:]; main(a[0], int(a[1]), [tuple(map(int, w.split(":"))) for w in a[2].split(",")], int(a[3]) if len(a) > 3 else 4)
