"""Banjoberg Terminal from the command line, for teammates and their agents (free with the team key).

    uv run python -m lake.cli "SELECT name, rank FROM leaderboard ORDER BY tick DESC, rank LIMIT 5"
    uv run python -m lake.cli --private "SELECT * FROM decision_outcomes ORDER BY tick DESC LIMIT 10"
    uv run python -m lake.cli trace kit-37443              # full story of any game id
    uv run python -m lake.cli tables                       # what exists, row counts, tick coverage
    uv run python -m lake.cli decide "hold launch" --why "wind shear 28 m/s" --actor lakshya
    ... --json prints the raw response instead of a table

Needs LAKE_PUBLIC_URL and LAKE_INTERNAL_KEY (from .env).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import httpx

from ground.config import _load_dotenv


def call(path: str, body: dict | None = None) -> dict:
    url, key = os.environ.get("LAKE_PUBLIC_URL"), os.environ.get("LAKE_INTERNAL_KEY")
    if not (url and key):
        raise SystemExit("Set LAKE_PUBLIC_URL and LAKE_INTERNAL_KEY in .env (set LAKE_INTERNAL_KEY in your environment).")
    r = httpx.request("POST" if body is not None else "GET", url.rstrip("/") + path, json=body,
                      headers={"X-API-Key": key}, timeout=30.0)
    d = r.json()
    if r.status_code >= 400:
        raise SystemExit(f"{r.status_code}: {d.get('detail') or d.get('error') or d}")
    return d


def query(sql: str, private: bool = False) -> dict:
    return call("/v1/query", {"sql": sql, **({"db": "private"} if private else {})})


def show(res: dict) -> None:
    cols, rows = res["columns"], [["" if v is None else str(v) for v in r] for r in res["rows"]]
    width = [min(70, max(len(c), *(len(r[i]) for r in rows))) if rows else len(c) for i, c in enumerate(cols)]
    line = lambda r: "  ".join(v[:w].ljust(w) for v, w in zip(r, width))
    print(line(cols)); print("  ".join("-" * w for w in width))
    for r in rows:
        print(line(r))
    print(f"({res['row_count']} rows{', truncated' if res.get('truncated') else ''}, as of tick {res.get('as_of_tick')})")


def main(argv: list[str]) -> None:
    _load_dotenv()
    ap = argparse.ArgumentParser(prog="python -m lake.cli", description=__doc__.split("\n")[0])
    ap.add_argument("args", nargs="+", help="SQL, or: tables | trace <id> | decide <text>")
    ap.add_argument("--private", action="store_true", help="query our private store instead of the public lake")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--why"); ap.add_argument("--actor", default=os.environ.get("USER", "unknown"))
    ap.add_argument("--parent", type=int)
    a = ap.parse_args(argv)
    cmd = a.args[0]
    if cmd == "tables":
        d = call("/v1/datasets")["datasets"]
        return print(json.dumps(d, indent=2)) if a.json else [
            print(f"{k:18} {v['rows']:>8} rows  ticks {v['first_tick']}..{v['last_tick']}  {v['description']}") for k, v in d.items()] and None
    if cmd == "decide":
        if not a.why or len(a.args) < 2:
            raise SystemExit('usage: decide "<what>" --why "<reason>" [--actor name] [--parent id]')
        return print(json.dumps(call("/v1/decisions", {"actor": a.actor, "decision": a.args[1], "rationale": a.why,
                                                       "parent_id": a.parent})))
    if cmd == "trace":
        if len(a.args) < 2 or not a.args[1].replace("-", "").replace("_", "").isalnum():
            raise SystemExit("usage: trace <game id, e.g. kit-37443>")
        res = query(f"SELECT tick, kind, cost_usd, outcome, round(apoapsis_km, 1) AS apo_km, round(cash_after) AS cash_after, "
                    f"what FROM trace('{a.args[1]}')", private=True)
    else:
        res = query(" ".join(a.args), private=a.private)
    print(json.dumps(res, default=str)) if a.json else show(res)


if __name__ == "__main__":
    main(sys.argv[1:])
