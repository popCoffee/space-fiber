"""Serve the read-only live mission view.

Usage: python3 serve_live.py [--host 127.0.0.1] [--port 8787] [--offline]

Only two paths are reachable: the page and /data/status.json, which is built on
request from the controller's local files. Nothing else in the folder is
exposed, no credentials are read and no actions are ever sent.

Inputs, all optional, all under data/ (gitignored):
  spacerace.db       recorder database, opened read-only
  state_full.json    latest full state snapshot
  leaderboard.json   latest leaderboard snapshot
  decisions.jsonl    one decision per line: {tick, title, reason, confidence, action_ids}
  actions.jsonl      one line per action or update, merged by id:
                     {id, tick_sent, type, summary, cost_usd, status, receipt: {tick, ok, summary}}
  controller.json    {state, cash_floor_usd, credit_limit_usd, mode}
  durable_usage.jsonl   one line per Durable or Space Race MCP call
  durable_recon.json    latest market reconnaissance summary

Unless --offline is given, the public leaderboard and market prices are also
fetched without credentials every few seconds.
"""

import argparse
import gzip
import json
import sqlite3
import threading
import time
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PAGES = (ROOT / "deploy" / "live-template.html", ROOT / "live.html")
PUBLIC_ORIGIN = "https://space-race.durableintel.com"
HISTORY_POINTS = 300
LOCK = threading.Lock()

pulses = []          # (tick, cash, debt)
events = []          # newest last
receipts = []        # action receipts seen on the stream
latest_pulse = {}
cursor = (None, 0)   # (epoch, seq) already read
public = {"leaderboard": None, "market": None, "nev": [], "prices": {}}


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def read_jsonl(path):
    rows = []
    try:
        for line in path.read_text().splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    except OSError:
        pass
    return rows


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def describe(kind, data):
    for key in ("summary", "message", "text", "note", "title", "description"):
        if isinstance(data.get(key), str) and data[key]:
            return data[key][:240]
    return (kind.replace("_", " ").capitalize() + ": " + json.dumps(data, separators=(", ", ": ")))[:240]


def read_stream():
    """Read packets added since the last call. The database is never written."""
    global cursor, latest_pulse
    path = DATA / "spacerace.db"
    if not path.is_file():
        return None
    info = {}
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
        try:
            epoch, last_seq = db.execute("SELECT epoch, last_seq FROM cursor_state").fetchone()
            info = {"stream_epoch": epoch, "last_seq": last_seq,
                    "gaps": db.execute("SELECT COUNT(*) FROM gaps").fetchone()[0],
                    "company_id": db.execute("SELECT company_id FROM cursor_state").fetchone()[0]}
            if cursor[0] != epoch:
                cursor = (epoch, 0)
            rows = db.execute(
                "SELECT seq, tick, kind, body FROM packets WHERE epoch IS ? AND seq > ? ORDER BY seq",
                cursor).fetchall()
        finally:
            db.close()
    except (sqlite3.Error, TypeError):
        return info or None
    for seq, tick, kind, body in rows:
        try:
            data = json.loads(body).get("data") or {}
        except ValueError:
            data = {}
        if kind == "telemetry_pulse":
            pulses.append((tick, number(data.get("cash")), number(data.get("credit_debt")) or 0))
            latest_pulse = data
        else:
            events.append({"tick": tick, "kind": kind, "summary": describe(kind, data)})
            if kind == "action_receipt":
                receipts.append({"tick": tick, "ok": bool(data.get("ok")), "summary": describe(kind, data)})
        cursor = (cursor[0], seq)
    del events[:-200], receipts[:-200]
    return info


def thin(rows):
    step = max(1, len(rows) // HISTORY_POINTS)
    kept = rows[::step]
    if rows and kept[-1] is not rows[-1]:
        kept.append(rows[-1])
    return kept


def vehicles(state):
    known = (state or {}).get("assemblies") or {}
    blueprints = (state or {}).get("blueprints") or {}
    rows = latest_pulse.get("assemblies")
    if not isinstance(rows, list):
        rows = [dict(v, assembly_id=k) for k, v in known.items() if isinstance(v, dict)]
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        ident = row.get("assembly_id") or row.get("id")
        full = known.get(ident) or {}
        fault = row.get("has_fault") or full.get("active_fault")
        status = "Fault" if fault else "In transit" if row.get("in_transit") else "Ready"
        detail = []
        if number(row.get("health")) is not None:
            detail.append(f"Health {row['health'] * 100:.0f}%")
        if number(row.get("fuel_t")) is not None:
            detail.append(f"fuel {row['fuel_t']:.1f} t")
        if row.get("link_tier"):
            detail.append("link " + str(row["link_tier"]).replace("_", " "))
        kind = (blueprints.get(full.get("blueprint_id")) or {}).get("name")
        result.append({"id": ident, "name": row.get("label") or ident, "kind": kind, "status": status,
                       "location": row.get("node_id"), "detail": ", ".join(detail)})
    return result


def leaderboard(company_id):
    board = public["leaderboard"] or read_json(DATA / "leaderboard.json") or {}
    rows = []
    for entry in board.get("leaderboard") or []:
        score = entry.get("score") or {}
        rows.append({"rank": entry.get("rank"), "name": score.get("name"),
                     "net_value_usd": number(score.get("net_economic_value")),
                     "is_us": bool(company_id) and score.get("company_id") == company_id})
    ours = next((r for r in rows if r["is_us"]), None)
    top = rows[:8]
    if ours and ours not in top:
        top.append(ours)
    return top, len(rows), ours


def market():
    sectors = ((public["market"] or {}).get("sectors")) or {}
    rows = []
    for ident, sector in sectors.items():
        price, base = number(sector.get("clearing_price_usd")), number(sector.get("base_price_usd"))
        rows.append({"commodity": ident.replace("_", " ").capitalize(), "unit": sector.get("unit_label"),
                     "price_usd": price, "history": public["prices"].get(ident, [])[-60:],
                     "change_pct": (price - base) / base * 100 if price is not None and base else None,
                     "change_basis": "vs base price"})
    return rows


def actions():
    merged = {}
    for row in read_jsonl(DATA / "actions.jsonl"):
        key = row.get("id") or f"row-{len(merged)}"
        merged.setdefault(key, {"id": key}).update(row)
    if merged:
        return list(merged.values())[-200:]
    return [{"id": f"receipt-{i}", "tick_sent": r["tick"], "type": "Receipt", "summary": "Seen on the stream",
             "status": "confirmed" if r["ok"] else "failed", "receipt": r} for i, r in enumerate(receipts)]


def durable():
    """Summarize the Durable MCP call log and the latest reconnaissance file."""
    rows = read_jsonl(DATA / "durable_usage.jsonl")
    recon = read_json(DATA / "durable_recon.json")
    if not rows and not isinstance(recon, dict):
        return None
    recon = recon if isinstance(recon, dict) else {}
    latency = sorted(v for v in (number(r.get("latency_ms")) for r in rows) if v is not None)
    errors = sum(1 for r in rows if r.get("error") or (number(r.get("status")) or 0) >= 400)
    tools = {}
    for row in rows:
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        name = row.get("tool") or meta.get("tool") or row.get("purpose") or row.get("path") or "other"
        tools[str(name)[:60]] = tools.get(str(name)[:60], 0) + 1
    stamps = [v for v in (number(r.get("at")) for r in rows) if v]

    def iso(value):
        return datetime.fromtimestamp(value, timezone.utc).isoformat() if number(value) else None

    rfps = []
    for rfp in (recon.get("rfps_open") or [])[:12]:
        if not isinstance(rfp, dict):
            continue
        first = lambda *keys: next((rfp[k] for k in keys if rfp.get(k) not in (None, "")), None)
        rfps.append({"title": str(first("title", "name", "summary", "kind", "rfp_id", "id") or "RFP")[:120],
                     "reward_usd": number(first("reward_usd", "award_usd", "budget_usd", "value_usd", "prize_usd", "reward")),
                     "deadline_tick": number(first("deadline_tick", "closes_tick", "expires_tick", "due_tick"))})
    company = recon.get("company") if isinstance(recon.get("company"), dict) else {}
    listings = recon.get("rival_listings") if isinstance(recon.get("rival_listings"), dict) else {}
    return {
        "calls": len(rows), "errors": errors,
        "error_rate_pct": errors / len(rows) * 100 if rows else None,
        "p50_ms": latency[len(latency) // 2] if latency else None,
        "p95_ms": latency[min(len(latency) - 1, int(len(latency) * 0.95))] if latency else None,
        "last_call_at": iso(max(stamps)) if stamps else None,
        "tools": [{"name": k, "calls": v} for k, v in sorted(tools.items(), key=lambda kv: -kv[1])[:6]],
        "recon_at": iso(recon.get("at")), "recon_tick": number(recon.get("tick")),
        "rank": number(company.get("rank")), "rank_of": number(company.get("of")),
        "gap_to_next_usd": number(recon.get("gap_to_next")), "lead_over_prev_usd": number(recon.get("lead_over_prev")),
        "leader_net_value_usd": number(recon.get("leader_nev")),
        "rfps_open_count": number(recon.get("rfps_open_count")), "rfps": rfps,
        "our_listings": number(recon.get("our_listings")), "our_contracts": number(recon.get("our_contracts")),
        "listings": [{"kind": str(k).replace("_", " ").capitalize()[:40], "offers": number(v.get("offers")),
                      "min_price_usd": number(v.get("min_price"))} for k, v in list(listings.items())[:10] if isinstance(v, dict)],
    }


def build():
    with LOCK:
        stream = read_stream() or {}
        state = read_json(DATA / "state_full.json") or {}
        control = read_json(DATA / "controller.json") or {}
        company_id = stream.get("company_id") or state.get("company_id")
        top, total, ours = leaderboard(company_id)
        cash = pulses[-1][1] if pulses else number(state.get("cash_usd"))
        debt = pulses[-1][2] if pulses else number(state.get("credit_debt")) or 0
        nev = (ours or {}).get("net_value_usd")
        if nev is None:
            nev = number((state.get("score") or {}).get("net_economic_value"))
        tick = pulses[-1][0] if pulses else state.get("tick")
        nev_by_tick = dict(public["nev"])
        history, last_nev = [], None
        for t, c, d in thin(pulses):
            known = [v for k, v in public["nev"] if k <= t]
            last_nev = known[-1] if known else last_nev
            history.append({"tick": t, "cash_usd": c, "debt_usd": d, "net_value_usd": nev_by_tick.get(t, last_nev)})
        newest = 0
        for name in ("spacerace.db-wal", "spacerace.db", "state_full.json"):
            try:
                newest = max(newest, (DATA / name).stat().st_mtime)
            except OSError:
                pass
        age = time.time() - newest if newest else None
        return {
            "schema": 1,
            "mode": control.get("mode") or "live",
            "updated_at": datetime.fromtimestamp(newest, timezone.utc).isoformat() if newest else None,
            "tick": tick,
            "company": {"id": company_id, "name": state.get("name") or (ours or {}).get("name") or "New Atlantis",
                        "home_spaceport": state.get("home_spaceport_id")},
            "controller": {"state": control.get("state") or ("no data" if age is None else "recording" if age < 30 else "stalled"),
                           "stream_epoch": stream.get("stream_epoch"), "last_seq": stream.get("last_seq"),
                           "gaps": stream.get("gaps")},
            "finance": {"cash_usd": cash, "debt_usd": debt, "net_value_usd": nev,
                        "cash_floor_usd": number(control.get("cash_floor_usd")),
                        "credit_limit_usd": number(control.get("credit_limit_usd")), "history": history},
            "vehicles": vehicles(state),
            "decisions": read_jsonl(DATA / "decisions.jsonl")[-100:],
            "actions": actions(),
            "events": events[-80:],
            "leaderboard": top, "leaderboard_total": total,
            "market": market(),
            "durable": durable(),
        }


def fetch_public(path):
    request = urllib.request.Request(PUBLIC_ORIGIN + path, headers={"Accept-Encoding": "gzip", "User-Agent": "live-view"})
    with urllib.request.urlopen(request, timeout=10) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


def poll_public(company_id_source):
    while True:
        try:
            board = fetch_public("/v1/leaderboard")
            prices = fetch_public("/v1/market/macro")
            with LOCK:
                public["leaderboard"], public["market"] = board, prices
                company_id = company_id_source()
                for entry in board.get("leaderboard") or []:
                    score = entry.get("score") or {}
                    if company_id and score.get("company_id") == company_id and number(score.get("net_economic_value")) is not None:
                        if not public["nev"] or public["nev"][-1][0] != board.get("tick"):
                            public["nev"].append((board.get("tick"), score["net_economic_value"]))
                for ident, sector in (prices.get("sectors") or {}).items():
                    if number(sector.get("clearing_price_usd")) is not None:
                        public["prices"].setdefault(ident, []).append(sector["clearing_price_usd"])
                        del public["prices"][ident][:-240]
                del public["nev"][:-5000]
                save_cache()
        except Exception:
            pass
        time.sleep(10)


CACHE = DATA / "live_cache.json"


def save_cache():
    try:
        CACHE.write_text(json.dumps({"nev": public["nev"], "prices": public["prices"]}))
    except OSError:
        pass


def load_cache():
    cached = read_json(CACHE) or {}
    if isinstance(cached.get("nev"), list):
        public["nev"] = [tuple(row) for row in cached["nev"] if isinstance(row, list) and len(row) == 2]
    if isinstance(cached.get("prices"), dict):
        public["prices"] = {k: v for k, v in cached["prices"].items() if isinstance(v, list)}


def company_id_from_files():
    state = read_json(DATA / "state_full.json") or {}
    return state.get("company_id")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/live.html"):
            for page in PAGES:
                if page.is_file():
                    self.reply(page.read_bytes(), "text/html; charset=utf-8")
                    return
            self.send_error(404)
        elif path == "/data/status.json":
            try:
                self.reply(json.dumps(build()).encode(), "application/json")
            except Exception:
                self.send_error(500)
        else:
            self.send_error(404)

    def reply(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serve the read-only live mission view.")
    parser.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to let teammates on the same network connect")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--offline", action="store_true", help="do not fetch the public leaderboard or prices")
    options = parser.parse_args()
    load_cache()
    if not options.offline:
        threading.Thread(target=poll_public, args=(company_id_from_files,), daemon=True).start()
    print(f"Live view on http://{options.host}:{options.port}/  (Ctrl+C to stop)")
    ThreadingHTTPServer((options.host, options.port), Handler).serve_forever()
