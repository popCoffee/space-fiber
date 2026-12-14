"""Keeps our cash working: again and again, buy the option that adds the most NEV by tick 9,000 per dollar, then log it.
Options: six beaming stations at leo_return, six at geo_ring, or a supply rocket when repair stock runs low.
python ops/tools/invest.py FIRST_ROCKET FIRST_BEAM FIRST_SOLAR   (PLAN=1 only prints what it would buy)"""
import json, os, re, sqlite3, subprocess, sys, time, urllib.request
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT.parent))
from astro.lambert import transfer_dv
END, RESERVE, RIVALS, MIN_RETURN = 9000, 10e6, 1.5, 1.8        # rivals' supply assumed to grow by half; want back 1.8x the cost
GEO_MWH = float(os.environ.get("GEO_MWH", "30"))               # per batch of six; replaced by the measured figure
LEO_MWH, LEO_COST, GEO_COST, KEPT = 11.2, 1.25e6, 3.75e6, .73e6
MAX_DEBRIS = 18                                                # a real spike to 26 t cost parts but no stations
API = "https://space-race.durableintel.com/v1/"
get = lambda p, h={}: json.load(urllib.request.urlopen(urllib.request.Request(API + p, headers={"User-Agent": "curl/8", **h}), timeout=20))

def pulses(n):
    with sqlite3.connect(f"file:{os.environ['DB_PATH']}?mode=ro", uri=True) as d:
        return [(t, json.loads(x)) for t, x in d.execute("select tick,data from packets where kind='telemetry_pulse' order by epoch desc,seq desc limit ?", (n,))]

def gain(own, others, cap, base, add):
    """Extra income per tick from `add` MWh, after the price drop on what we already sell."""
    price = lambda q: base / (1 + .65 * q / cap)
    return (own + add) * price(others + own + add) - own * price(others + own)

def low_stock(parts, si): return parts + si * 4.1 < 300      # 1 t of silicon makes about 4.1 t of parts from scrap metal

def rate(g, cost, tick, delay): return (g * max(0, END - tick - delay) + KEPT) / cost      # NEV back per dollar by END

def windows(tick):
    o = []
    for t in range(tick + 48, tick + 200):
        b = min(((x["dv_total_kms"], t, h) for h in range(4, 14) for x in [transfer_dv("leo_return", "geo_ring", t, h)] if x), default=None)
        if b and b[0] < 5.45: o.append(f"{b[1]}:{b[2]}")
    return ",".join(o[:4])

def stock():
    s = get("company/telemetry", {"Authorization": "Bearer " + os.environ["SPACERACE_API_TOKEN"]}); s = s.get("company", s)
    i = s["inventories"].get("leo_return", {}); return i.get("structural_parts", 0), i.get("silicon", 0), i.get("avionics", 0)

def log(tick, action, cost, result, why):
    subprocess.run([sys.executable, str(ROOT.parent / "scripts/ledger.py"), "--agent", "ken-scout", "--tick", str(tick), "--action", action, "--cost", str(round(cost)), "--result", result, "--why", why], capture_output=True)

def run(tool, *a): return subprocess.run([sys.executable, "-u", str(ROOT / "tools" / tool), *map(str, a)], timeout=1500).returncode

def income():
    P = pulses(11); n = max(1, P[0][0] - P[-1][0]); f = lambda k: (P[0][1][k] - P[-1][1][k]) / n
    return P[0][0], P[0][1], f("beamed_power_revenue_usd"), f("orbital_compute_revenue_usd")

def choose():
    t, p, beam, comp = income(); s = get("market/macro")["sectors"]["beamed_energy"]
    own = beam / s["clearing_price_usd"]; others = (s["tick_world_supply"] - own) * RIVALS
    w = windows(t); g = {k: gain(own, others, s["demand_capacity"], s["base_price_usd"], m) for k, m in (("leo", LEO_MWH), ("geo", GEO_MWH))}
    opts = [(rate(g["leo"], LEO_COST, t, 10), "leo", LEO_COST, g["leo"], "")]
    if w and GEO_MWH: opts.append((rate(g["geo"], GEO_COST, t, int(w.split(":")[0]) - t + 8), "geo", GEO_COST, g["geo"], w))
    if os.environ.get("ONLY"): opts = [o for o in opts if o[1] == os.environ["ONLY"]]      # a second launch line, e.g. ONLY=geo
    debris = next(n["orbital_debris_t"] for n in get("catalog")["nodes"] if n["id"] == "leo_return")
    return t, p["cash"], beam + comp, debris, sorted(opts, reverse=True)

def main(rocket, beam, solar):
    fails = 0
    while True:
        t, cash, inc, debris, opts = choose(); parts, si, av = stock()
        print(f"t{t} cash {cash/1e6:.1f}M income {inc:,.0f} debris {debris:.1f} parts {parts:.0f} silicon {si:.0f} avionics {av:.1f}", [(k, round(r, 2), round(g)) for r, k, _, g, _ in opts], flush=True)
        if not opts: print("no affordable burn soon", flush=True); time.sleep(40); continue
        r, kind, cost, g, w = opts[0]
        if low_stock(parts, si) and not os.environ.get("ONLY"): kind, cost, w, r = "supply", 1.5e6, "", 9
        if os.environ.get("PLAN"): return print("would buy", kind, w)
        if r < MIN_RETURN: print("STOP: nothing returns enough any more", flush=True); return
        if fails >= 2: raise SystemExit("STOP: two failures in a row")
        if cash - cost < RESERVE or debris > (400 if kind == "geo" else MAX_DEBRIS): time.sleep(40); continue
        if kind == "supply":
            log(t, f"STARTING heavy-{rocket}: silicon and avionics to leo_return, then solar stations", 0, "In progress", "Repair stock is low; also adds off-Earth assets")
            rc = run("factory_run.py", rocket, 30, 19); n = max(0, min(8, int((parts + 22 - 150) / 11.2)))      # 8 leaves about 6 t of avionics for deep repairs
            if rc == 0 and n: run("farm.py", "leo_return", solar, n); solar += n
        else:
            log(t, f"STARTING heavy-{rocket}: six beaming stations ({kind}), beam-{beam} on", 0, f"Estimate: +${g:,.0f} per tick for ${cost/1e6:.2f}M", "Best return per dollar by tick 9,000")
            rc = run("beam.py", rocket, beam, 6) if kind == "leo" else run("geo.py", rocket, beam, w, 4); beam += 6
        rocket += 1; fails = fails + 1 if rc else 0; time.sleep(28)
        t2, p2, b2, c2 = income()
        print(("FAILED " if rc else "BOUGHT ") + f"{kind}: income {inc:,.0f} -> {b2 + c2:,.0f}, cash {p2['cash']/1e6:.1f}M", flush=True)
        log(t2, f"heavy-{rocket-1} ({kind}) finished", max(0, cash - p2["cash"] + inc * (t2 - t)), ("FAILED. " if rc else "") + f"Income ${inc:,.0f} to ${b2 + c2:,.0f} per tick", "Cost is estimated from the change in cash")

if __name__ == "__main__":
    if os.environ.get("SP_LIVE") != "1" and not os.environ.get("PLAN"): raise SystemExit("Refusing: live orders. Set SP_LIVE=1.")
    main(*map(int, sys.argv[1:4]))
