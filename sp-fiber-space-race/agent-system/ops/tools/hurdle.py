"""Cash hurdle: how much net cash per tick we need to beat every rival's projected finish on cash alone.
Usage: python ops/tools/hurdle.py [PLANNED_SPEND_USD]     Read-only and free. Run it before any second mine or launch campaign."""
import os, json, sqlite3, sys, urllib.request
END = int(os.environ.get("END_TICK", 10_080))
COMPANY_ID = os.environ.get("LAKE_COMPANY_ID", os.environ.get("SPACERACE_COMPANY_ID", ""))      # awards are at 5:15 PM, about tick 9,000; the match itself runs to 10,080

def hurdle(rival_nev, pace, ticks_left, cash, spend=0.0):
    return (rival_nev + max(pace, 0.0) * ticks_left - (cash - spend)) / ticks_left

def lake(sql):
    r = urllib.request.Request(os.environ["LAKE_PUBLIC_URL"].strip('"') + "/v1/query", data=json.dumps({"sql": sql}).encode(),
        headers={"X-API-Key": os.environ["LAKE_INTERNAL_KEY"].strip('"'), "Content-Type": "application/json", "User-Agent": "space-fiber"})
    d = json.load(urllib.request.urlopen(r, timeout=30)); return [dict(zip(d["columns"], x)) for x in d["rows"]]

if __name__ == "__main__":
    spend = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0
    with sqlite3.connect(f"file:{os.environ['DB_PATH']}?mode=ro", uri=True) as d:
        rows = d.execute("select tick, json_extract(data,'$.cash') from packets where kind='telemetry_pulse' and epoch=(select max(epoch) from packets) order by tick desc limit 250").fetchall()
    (t, cash), (t0, c0) = rows[0], rows[-1]; ours = (cash - c0) / (t - t0); left = END - t
    print(f"tick {t}: cash ${cash:,.0f}, our net cash ${ours:,.0f}/tick over {t - t0} ticks, planned spend ${spend:,.0f}")
    m = lake("select max(tick) t from leaderboard")[0]["t"]
    for r in lake(f"select name, company_id c, net_economic_value v from leaderboard where tick={m} and company_id<>'{COMPANY_ID}' order by v desc limit 5"):
        h = lake(f"select tick, net_economic_value v from leaderboard where company_id='{r['c']}' and tick>={m - 410} order by tick")
        for w in (100, 400):
            z = [x for x in h if x["tick"] >= m - w]; pace = (z[-1]["v"] - z[0]["v"]) / max(1, z[-1]["tick"] - z[0]["tick"])
            need = hurdle(r["v"], pace, left, cash, spend)
            print(f"  {r['name'][:20]:20} ${r['v'] / 1e6:5.2f}M  pace over {w}: ${pace:7,.0f}  we need ${need:7,.0f}/tick  {'PASS' if ours > need else 'FAIL'}")
