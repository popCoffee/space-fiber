"""Writes data/status.json every few seconds for the team dashboard.

Read-only against the match server and uses only free endpoints.
Schema (all fields may be null early in the match):
  updated_at, tick, match_ticks, cash_usd, nev_usd, rank, companies, debt_usd,
  compute_revenue_usd, power_revenue_usd, weather, assemblies[], leaders[],
  macro{sector: {price, saturation}}, decisions[] (latest 30), history[] (tick, cash, nev)
"""

import json
import time

from groundseg.ops import DATA, DECISIONS, Ops

STATUS = DATA / "status.json"
HISTORY = DATA / "history.jsonl"


def snapshot(ops, history):
    who = ops.get("/v1/company/whoami")
    health = ops.get("/v1/health")
    board = ops.get("/v1/leaderboard")["leaderboard"]
    macro = ops.get("/v1/market/macro")["sectors"]
    pulse = ops.latest_pulse() or {}
    mine = next((r for r in board if r["score"]["company_id"] == who["company_id"]), None)
    decisions = []
    if DECISIONS.exists():
        decisions = [json.loads(line) for line in DECISIONS.read_text().splitlines()[-30:]]
    history.append({"tick": who["tick"], "cash": who["cash_usd"], "nev": who["net_economic_value"]})
    return {
        "updated_at": time.time(),
        "company": who["name"],
        "tick": who["tick"],
        "match_ticks": health.get("default_match_ticks"),
        "tick_ms": health.get("tick_ms"),
        "cash_usd": who["cash_usd"],
        "nev_usd": who["net_economic_value"],
        "off_earth_assets_usd": who.get("physical_off_earth_assets_value"),
        "compute_revenue_usd": who.get("orbital_compute_revenue_usd"),
        "power_revenue_usd": who.get("beamed_power_revenue_usd"),
        "debt_usd": pulse.get("credit_debt"),
        "rank": mine["rank"] if mine else None,
        "companies": len(board),
        "weather": (who.get("home_spaceport") or {}).get("weather"),
        "assemblies": pulse.get("assemblies", []),
        "leaders": [
            {"rank": r["rank"], "name": r["score"]["name"], "nev_usd": r["score"]["net_economic_value"]}
            for r in board[:10]
        ],
        "macro": {k: {"price": v["clearing_price_usd"], "saturation": v["saturation_ratio"]} for k, v in macro.items()},
        "decisions": decisions,
        "history": history[-600:],
    }


def main():
    ops = Ops()
    history = []
    if HISTORY.exists():
        history = [json.loads(line) for line in HISTORY.read_text().splitlines()[-600:]]
    while True:
        try:
            status = snapshot(ops, history)
            tmp = STATUS.with_suffix(".tmp")
            tmp.write_text(json.dumps(status))
            tmp.replace(STATUS)
            with HISTORY.open("a") as out:
                out.write(json.dumps(history[-1]) + "\n")
        except Exception as error:  # keep the dashboard feed alive through hiccups
            print("status error:", repr(error), flush=True)
        time.sleep(10)


if __name__ == "__main__":
    main()
