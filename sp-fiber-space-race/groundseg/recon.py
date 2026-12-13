"""Read-only market and standings recon through the Durable-hosted Space Race MCP.

Polls free read tools on an interval and writes a compact summary to
data/durable_recon.json for the strategy loop and the live view. Every call is
logged to data/durable_usage.jsonl by the client. Sends no orders.

    python -m groundseg.recon            # loop, default 45 s
    python -m groundseg.recon --once
"""
import json
import os
import sys
import time
from pathlib import Path

from groundseg.durable import ROOT, SpaceRaceMCP

OUT = ROOT / "data" / "durable_recon.json"
STOP = ROOT / "data" / "recon.stop"


def snapshot(client):
    _, who = client.tool("get_company_whoami", purpose="recon")
    _, board = client.tool("get_leaderboard", purpose="recon")
    _, rfps = client.tool("get_rfps", purpose="recon")
    _, market = client.tool("get_p2p_market", purpose="recon")
    if not all(isinstance(x, dict) for x in (who, board, rfps, market)):
        raise RuntimeError("unexpected response shape")
    me = who.get("company_id")
    rows = board.get("leaderboard", [])
    mine = next((r for r in rows if r.get("id") == me), {})
    rank = mine.get("rank")
    ahead = next((r for r in rows if rank and r.get("rank") == rank - 1), None)
    behind = next((r for r in rows if rank and r.get("rank") == rank + 1), None)
    tick = who.get("tick", 0)
    open_rfps = [r for r in rfps.get("rfps", []) if not r.get("winners") and (r.get("bid_deadline_tick") or 0) > tick]
    open_rfps.sort(key=lambda r: -(r.get("payout") or 0))
    listings = market.get("listings", [])
    kinds = {}
    for item in listings:
        if item.get("company_id") == me:
            continue
        k = item.get("service_kind")
        price = item.get("unit_price")
        if k and isinstance(price, (int, float)):
            cur = kinds.setdefault(k, {"offers": 0, "min_price": price})
            cur["offers"] += 1
            cur["min_price"] = min(cur["min_price"], price)
    return {
        "at": round(time.time(), 1), "tick": tick, "source": "spacerace-mcp",
        "company": {"rank": rank, "of": len(rows), "nev": who.get("net_economic_value"), "cash": who.get("cash_usd"),
                    "off_earth_assets": who.get("physical_off_earth_assets_value")},
        "gap_to_next": (ahead["nev"] - mine["nev"]) if ahead and mine.get("nev") is not None else None,
        "lead_over_prev": (mine["nev"] - behind["nev"]) if behind and mine.get("nev") is not None else None,
        "leader_nev": rows[0].get("nev") if rows else None,
        "rfps_open": [
            {"id": r.get("id"), "kind": r.get("kind"), "title": r.get("title"), "payout": r.get("payout"),
             "bids": r.get("bid_count"), "bid_deadline_tick": r.get("bid_deadline_tick"),
             "we_bid": r.get("my_bid") is not None}
            for r in open_rfps[:8]
        ],
        "rfps_open_count": len(open_rfps),
        "rival_listings": kinds,
        "our_listings": sum(1 for item in listings if item.get("company_id") == me),
        "our_contracts": len(market.get("contracts", [])),
    }


def write(summary):
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(summary, indent=1))
    os.replace(tmp, OUT)


def main(argv):
    once = "--once" in argv
    interval = 45.0
    client = SpaceRaceMCP()
    if not client.enabled:
        print("Space Race URL and token are not configured.")
        return 1
    while not STOP.exists():
        try:
            summary = snapshot(client)
            write(summary)
            c = summary["company"]
            print("tick %s rank %s/%s nev %s open rfps %s" % (
                summary["tick"], c["rank"], c["of"], c["nev"], summary["rfps_open_count"]), flush=True)
        except Exception as exc:
            print("recon error:", type(exc).__name__, exc, flush=True)
            client._mcp_session = None
        if once:
            break
        time.sleep(interval)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
