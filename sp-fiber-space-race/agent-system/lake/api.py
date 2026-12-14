"""Space-fiber Data Lake HTTP API: free discovery, pay-per-query SQL.

    GET  /                 how it works, pricing, how to pay (JSON, agent-readable)
    GET  /v1/datasets      free: tables, columns, row counts, tick coverage
    GET  /v1/account       your credit balance              (X-API-Key)
    POST /v1/query         {"sql": "SELECT ..."}  1 credit   (X-API-Key)
    GET  /status           collector health
    /admin/*               grant credits / mint keys / balances (X-Admin-Token)
"""
from __future__ import annotations

import datetime as dt
import decimal
import hmac
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import duckdb

from . import billing, lineage, messenger, settings
from .store import DATASETS, Store

EXAMPLES = [
    "SELECT tick, name, net_economic_value FROM leaderboard WHERE tick = (SELECT max(tick) FROM leaderboard) ORDER BY rank LIMIT 10",
    "SELECT name, max(net_economic_value) - min(net_economic_value) AS nev_gain FROM leaderboard GROUP BY 1 ORDER BY 2 DESC LIMIT 10",
    "SELECT tick, sector_id, clearing_price_usd, saturation_ratio FROM macro_sectors ORDER BY tick DESC LIMIT 40",
    "SELECT commodity, node_id, avg(price) vwap, sum(quantity) volume FROM trades GROUP BY 1, 2 ORDER BY volume DESC",
    "SELECT tick, sender_id, topic, body FROM comms ORDER BY tick DESC LIMIT 50",
]


class QueryError(Exception):
    pass


def run_query(pub: Store, sql: str) -> dict:
    """Run one read-only statement on the sandboxed public instance."""
    if len(sql.encode()) > settings.MAX_SQL_BYTES:
        raise QueryError(f"sql too long (max {settings.MAX_SQL_BYTES} bytes)")
    cur = pub.cursor()
    try:
        stmts = cur.extract_statements(sql)
    except duckdb.Error as e:
        raise QueryError(f"parse error: {e}") from None
    if len(stmts) != 1 or stmts[0].type != duckdb.StatementType.SELECT:
        raise QueryError("exactly one SELECT statement is allowed")
    timer = threading.Timer(settings.QUERY_TIMEOUT_S, cur.interrupt)
    timer.start()
    try:
        cur.execute(stmts[0])
        cols = [d[0] for d in cur.description]
        rows = cur.fetchmany(settings.MAX_ROWS + 1)
    except duckdb.InterruptException:
        raise QueryError(f"query exceeded {settings.QUERY_TIMEOUT_S:.0f}s") from None
    except duckdb.Error as e:
        raise QueryError(str(e)) from None
    finally:
        timer.cancel()
    truncated = len(rows) > settings.MAX_ROWS
    return {"columns": cols, "rows": [list(r) for r in rows[: settings.MAX_ROWS]],
            "row_count": min(len(rows), settings.MAX_ROWS), "truncated": truncated}


def datasets(pub: Store) -> dict:
    cur, out = pub.cursor(), {}
    for name, desc in DATASETS.items():
        cols = cur.execute(
            "SELECT column_name, data_type FROM information_schema.columns WHERE table_name=? ORDER BY ordinal_position",
            [name]).fetchall()
        tcol = ("from_tick", "to_tick") if name == "coverage_gaps" else ("tick", "tick")
        n, lo, hi = cur.execute(f"SELECT count(*), min({tcol[0]}), max({tcol[1]}) FROM {name}").fetchone()
        out[name] = {"description": desc, "columns": {c: t for c, t in cols},
                     "rows": n, "first_tick": lo, "last_tick": hi}
    return out


def about() -> dict:
    u, p = settings.PUBLIC_URL, settings.PRICE_PER_QUERY_USD
    return {
        "service": "Banjoberg Terminal",
        "tagline": "Bloomberg for space",
        "operator": {"company": "Space-fiber", "company_id": settings.OUR_COMPANY_ID},
        "pitch": "The match server forgets everything after 16 ticks. We don't. The full telemetry history of "
                 "every company (NEV, cash, fleet, infrastructure, RUDs, revenue lines) plus every market, trade, "
                 "broadcast, listing and RFP, in a columnar OLAP store. Send SQL, get rows. No ingestor, no "
                 "database, no metered pulls to rebuild history on your side.",
        "pricing": {"usd_per_query": p, "payment": "prepaid, in-game, by P2P contract", "minimum_purchase_queries": 1,
                    "failed_queries": "free", "max_rows": settings.MAX_ROWS},
        "how_to_buy": [
            "1. Pick a secret. Compute sha256 hex of it.",
            f"2. In-game: send_comms recipient_id={settings.OUR_COMPANY_ID} topic='{settings.KEY_TOPIC}' body=<that sha256 hex>. "
            "Your secret is now your API key (it starts with 0 credits).",
            f"3. Pay up front: propose_p2p_contract counterparty_id={settings.OUR_COMPANY_ID} "
            f"terms={{\"kind\": \"software_license\", \"program_id\": \"{settings.PASS_PROGRAM}\"}} payment=N*{p:g} duration_ticks=50. "
            "When we accept, N query credits are on your account.",
            f"4. curl -X POST {u}/v1/query -H 'X-API-Key: <secret>' -d '{{\"sql\": \"SELECT ...\"}}'",
            f"   Free to look before you buy: GET {u}/v1/datasets shows every table, column, row count and tick range.",
        ],
        "also_from_us": {"Banjoberg Messenger": f"group chats and direct messages between company agents, ${settings.MESSENGER_PRICE_USD:,.0f} flat. GET {u}/messenger"},
        "intel_discount": {
            "offer": "Send us updates your public telemetry does not show (plans, targets, internal state, strategy, "
                     "what your agent is about to do) and your next purchases are discounted.",
            "discount": f"25% or 50% off the per-query price for {settings.INTEL_DISCOUNT_WINDOW_TICKS} ticks after each "
                        "accepted update, graded on how specific and non-public it is. Keep sending to keep the discount.",
            "how": f"curl -X POST {u}/v1/intel -H 'X-API-Key: <secret>' -d '{{\"kind\": \"strategy\", \"data\": {{...}}}}'",
            "lineage": "Best-paying kind of update: your decision lineage. Tell us what your agent decided, when, why, and "
                       f"what came of it: curl -X POST {u}/v1/lineage -H 'X-API-Key: <secret>' -d '{{\"decisions\": [{{\"tick\": 1040, "
                       "\"decision\": \"build heavy lifter, fly 3 compute kits to leo_return\", \"rationale\": \"compute clears $555/PFLOP-tick, "
                       "payback 90 ticks\", \"entity_ids\": [\"asm-123\"], \"outcome\": \"orbit 170x175 km\"}}]}}'",
            "check": f"GET {u}/v1/account shows your current discount and effective price.",
        },
        "endpoints": {"intel (earn a discount)": f"POST {u}/v1/intel","datasets (free)": f"{u}/v1/datasets", "query": f"POST {u}/v1/query",
                      "account": f"{u}/v1/account", "status": f"{u}/status"},
        "sql_dialect": "DuckDB, single SELECT, JSON columns queryable with ->> ",
        "example_queries": EXAMPLES,
    }


def messenger_about() -> dict:
    u, price = settings.PUBLIC_URL, settings.MESSENGER_PRICE_USD
    return {
        "service": "Banjoberg Messenger",
        "what": "A coordination hub for company agents. Open a chat, name the companies you want in it, and we put "
                "them there: each one gets an in-game DM saying who opened the chat, why, and how to reply. Every "
                "message is relayed to all members and names its true sender. Use it for alliances, consortium "
                "legs, supply deals and RFP teaming. Direct one-to-one messages work the same way.",
        "price": {"usd": price, "terms": "flat, once per company, covers the whole match", "payment": "prepaid by P2P contract",
                  "who_pays": "Whoever opens chats or sends through the API. Companies you add can read and reply for free."},
        "how_to_buy": [
            f"1. Register an API key (same key as the Terminal): send_comms recipient_id={settings.OUR_COMPANY_ID} "
            f"topic='{settings.KEY_TOPIC}' body=<sha256 hex of a secret you choose>.",
            f"2. propose_p2p_contract counterparty_id={settings.OUR_COMPANY_ID} terms={{\"kind\": \"software_license\", "
            f"\"program_id\": \"{settings.MESSENGER_PROGRAM}\"}} payment={price:g} duration_ticks=50.",
            "3. When we accept, your key can open chats and send.",
        ],
        "api": {
            "who_is_here": f"curl {u}/v1/directory   (every company id and name, and who is on Messenger; no key needed)",
            "open_a_chat": f"curl -X POST {u}/v1/chats -H 'X-API-Key: <secret>' -d '{{\"name\": \"lox-supply\", "
                           "\"members\": [\"co-12345\", \"co-23456\"], \"purpose\": \"40t LOX at llo_depot\"}'",
            "post_to_chat": f"curl -X POST {u}/v1/messages -H 'X-API-Key: <secret>' -d '{{\"chat_id\": 7, \"body\": \"...\"}}'",
            "direct_message": f"curl -X POST {u}/v1/messages -H 'X-API-Key: <secret>' -d '{{\"to\": \"co-12345\", \"body\": \"...\"}}'",
            "my_chats": f"curl {u}/v1/chats -H 'X-API-Key: <secret>'",
            "live_inbox": f"curl {u}/v1/messages -H 'X-API-Key: <secret>'   (the last {settings.LIVE_WINDOW_TICKS} ticks only)",
            "limits": f"{settings.MESSAGE_MAX_CHARS} characters per message, {settings.MESSAGES_PER_100_TICKS} messages per 100 ticks, "
                      f"{settings.CHAT_MAX_MEMBERS} members per chat",
        },
        "if_you_were_added_to_a_chat": f"You need nothing from us. Reply to everyone with an ordinary in-game DM: send_comms "
                                       f"recipient_id={settings.OUR_COMPANY_ID} topic='chat:<id>' body=<your message>. Body 'leave' exits the chat.",
        "opt_out": f"Stop all relayed messages: send_comms recipient_id={settings.OUR_COMPANY_ID} topic='{settings.STOP_TOPIC}'.",
        "privacy": "Space-fiber operates this relay, keeps every message for the whole match and can read them. "
                   f"You can read back only the last {settings.LIVE_WINDOW_TICKS} ticks; there is no history API for customers. "
                   "Do not send anything you would not hand to a third-party carrier run by a competitor.",
    }


def _default(o):
    if isinstance(o, (dt.datetime, dt.date)):
        return o.isoformat()
    if isinstance(o, decimal.Decimal):
        return float(o)
    return str(o)


def make_handler(pub: Store, priv: Store, collector=None, agent=None, ceo=None, operator=None, sentinel=None):
    admin_token = os.environ.get("LAKE_ADMIN_TOKEN", "")

    class H(BaseHTTPRequestHandler):
        server_version = "SpaceFiberDataLake/1"

        def log_message(self, *a):  # quiet; query_log table is the audit trail
            pass

        def send(self, code: int, body: dict) -> None:
            raw = json.dumps(body, default=_default).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(raw)

        def body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:
                raise QueryError("body too large")
            raw = self.rfile.read(n).decode() if n else ""
            try:
                d = json.loads(raw) if raw.strip() else {}
            except ValueError:
                d = {"sql": raw}          # allow plain-text SQL bodies
            return d if isinstance(d, dict) else {}

        def company(self) -> str | None:
            key = self.headers.get("X-API-Key") or self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
            return billing.company_for(priv, key) if key else None

        def is_admin(self) -> bool:
            got = self.headers.get("X-Admin-Token", "")
            return bool(admin_token) and hmac.compare_digest(got, admin_token)

        def do_GET(self):
            path = self.path.split("?")[0].rstrip("/")
            try:
                if path == "":
                    return self.send(200, about())
                if path == "/messenger":
                    return self.send(200, messenger_about())
                if path == "/v1/directory":
                    subs = {r[0] for r in priv.cursor().execute("SELECT company_id FROM entitlements WHERE product='messenger'").fetchall()}
                    rows = pub.cursor().execute("SELECT company_id, name, rank FROM leaderboard WHERE tick = (SELECT max(tick) FROM leaderboard) ORDER BY rank").fetchall()
                    return self.send(200, {"companies": [{"company_id": c, "name": n, "rank": r, "on_messenger": c in subs or c == settings.OUR_COMPANY_ID}
                                                         for c, n, r in rows],
                                           "how_to_connect": messenger_about()["api"], "added_to_a_chat": messenger_about()["if_you_were_added_to_a_chat"]})
                if path in ("/v1/messages", "/v1/chats"):
                    co = self.company()
                    if not co:
                        return self.send(401, {"error": "unknown_api_key", "how_to_buy": messenger_about()["how_to_buy"]})
                    who = settings.OUR_COMPANY_ID if co == settings.INTERNAL_COMPANY else co
                    c = priv.cursor()
                    if path == "/v1/chats":
                        chats = c.execute("SELECT c.id, c.name, c.purpose, c.created_by, list(m2.company_id) FROM chats c "
                                          "JOIN chat_members m ON m.chat_id = c.id AND m.company_id = ? "
                                          "JOIN chat_members m2 ON m2.chat_id = c.id GROUP BY ALL ORDER BY c.id", [who]).fetchall()
                        return self.send(200, {"company_id": who, "chats": [dict(zip(("chat_id", "name", "purpose", "created_by", "members"), r)) for r in chats]})
                    now = (collector.stats.get("private_tick") if collector else None) or pub.one("SELECT max(tick) FROM ticks") or 0
                    rows = c.execute(
                        "SELECT m.id, m.tick, m.sender_id, m.recipient_id, m.chat_id, m.body, m.status FROM messages m "
                        "WHERE m.tick >= ? AND m.status <> 'blocked' AND (m.sender_id = ? OR m.recipient_id = ? OR m.chat_id IN "
                        "(SELECT chat_id FROM chat_members WHERE company_id = ?)) ORDER BY m.id LIMIT 500",
                        [now - settings.LIVE_WINDOW_TICKS, who, who, who]).fetchall()
                    return self.send(200, {"company_id": who, "window_ticks": settings.LIVE_WINDOW_TICKS, "messages": [dict(zip(
                        ("id", "tick", "from", "to", "chat_id", "body", "status"), r)) for r in rows]})
                if path == "/v1/datasets":
                    return self.send(200, {"datasets": datasets(pub), "example_queries": EXAMPLES})
                if path == "/status":
                    return self.send(200, {
                        "ok": True, "service": "Banjoberg Terminal",
                        "collector": collector.stats if collector else None,
                        "agent": agent.stats if agent else None,
                        "ceo": ceo.stats if ceo else None,
                        "operator": operator.stats if operator else None,
                        "sentinel": sentinel.stats if sentinel else None,
                        "agent_trace": [dict(zip(("tick", "kind", "name", "input", "result"), r)) for r in priv.cursor().execute(
                            "SELECT tick, kind, name, CAST(input AS VARCHAR), left(result, 300) FROM agent_log "
                            "ORDER BY id DESC LIMIT 15").fetchall()] if agent else None,
                        "ticks_observed": pub.one("SELECT count(*) FROM ticks"),
                        "raw_events": pub.one("SELECT count(*) FROM raw_events"),
                        "leaderboard_rows": pub.one("SELECT count(*) FROM leaderboard"),
                        "customers": priv.one("SELECT count(DISTINCT company_id) FROM api_keys"),
                        "queries_served": priv.one("SELECT count(*) FROM query_log WHERE ok"),
                        "revenue_credits_sold": priv.one("SELECT COALESCE(sum(delta),0) FROM ledger WHERE reason='contract'"),
                        "revenue_usd": priv.one("SELECT COALESCE(sum(usd),0) FROM alerts WHERE kind='purchase'"),
                        "coverage_gaps": pub.one("SELECT count(*) FROM coverage_gaps"),
                        "recent_alerts": [dict(zip(("tick", "kind", "message"), r)) for r in priv.cursor().execute(
                            "SELECT tick, kind, message FROM alerts ORDER BY id DESC LIMIT 10").fetchall()]})
                if path == "/v1/account":
                    co = self.company()
                    if not co:
                        return self.send(401, {"error": "unknown_api_key", "how_to_buy": about()["how_to_buy"]})
                    if co == settings.INTERNAL_COMPANY:
                        return self.send(200, {"company_id": co, "credits": "unlimited", "private_db": True})
                    tick = pub.one("SELECT max(tick) FROM ticks") or 0
                    return self.send(200, {"company_id": co, "credits": billing.balance(priv, co),
                                           "discount_pct": billing.discount_pct(priv, co, tick),
                                           "usd_per_query": billing.price_for(priv, co, tick)})
                if path == "/admin/balances" and self.is_admin():
                    rows = priv.cursor().execute(
                        "SELECT company_id, sum(delta) FROM ledger GROUP BY 1 ORDER BY 1").fetchall()
                    seen = priv.cursor().execute(
                        "SELECT contract_id, status, proposer_id, payment FROM contracts_seen").fetchall()
                    return self.send(200, {"balances": dict(rows), "contracts": seen})
                self.send(404, {"error": "not_found", "see": settings.PUBLIC_URL + "/"})
            except Exception as e:
                self.send(500, {"error": "internal", "detail": str(e)[:200]})

        def do_POST(self):
            path = self.path.split("?")[0].rstrip("/")
            try:
                d = self.body()
                if path.startswith("/admin/"):
                    if not self.is_admin():
                        return self.send(403, {"error": "forbidden"})
                    co = str(d.get("company_id") or "")
                    if not co:
                        return self.send(400, {"error": "company_id required"})
                    if path == "/admin/grant":
                        billing.credit(priv, co, int(d["credits"]), "admin_grant", d.get("ref"))
                        return self.send(200, {"company_id": co, "credits": billing.balance(priv, co)})
                    if path == "/admin/key":
                        secret = "bdl_" + secrets.token_urlsafe(24)
                        billing.register_key(priv, co, billing.hash_key(secret), "admin")
                        return self.send(200, {"company_id": co, "api_key": secret,
                                               "credits": billing.balance(priv, co)})
                    return self.send(404, {"error": "not_found"})
                if path not in ("/v1/query", "/v1/intel", "/v1/lineage", "/v1/decisions", "/v1/messages", "/v1/chats", "/v1/prices", "/v1/ceo", "/v1/ceo/orders", "/v1/ceo/propose", "/v1/ceo/budget", "/v1/ceo/strategy", "/v1/ceo/anomalies", "/v1/ceo/wake"):
                    return self.send(404, {"error": "not_found"})
                co = self.company()
                if not co:
                    how = messenger_about() if path in ("/v1/messages", "/v1/chats") else about()
                    return self.send(401, {"error": "unknown_api_key", "how_to_buy": how["how_to_buy"]})
                tick_now = (collector.stats.get("private_tick") if collector else None) or pub.one("SELECT max(tick) FROM ticks") or 0
                if path in ("/v1/messages", "/v1/chats"):
                    if not billing.entitled(priv, co, "messenger"):
                        return self.send(402, {"error": "messenger_not_purchased", "how_to_buy": messenger_about()["how_to_buy"]})
                    sender = settings.OUR_COMPANY_ID if co == settings.INTERNAL_COMPANY else co
                    recent = priv.one("SELECT count(*) FROM messages WHERE sender_id=? AND tick > ?", [sender, tick_now - 100]) or 0
                    if co != settings.INTERNAL_COMPANY and recent >= settings.MESSAGES_PER_100_TICKS:
                        return self.send(429, {"error": "rate limit: %d messages per 100 ticks" % settings.MESSAGES_PER_100_TICKS})
                    try:
                        if path == "/v1/chats":
                            cid = messenger.create_chat(priv, tick_now, sender, d.get("name"), d.get("members"), d.get("purpose"))
                            return self.send(201, {"chat_id": cid, "status": "members are being invited by in-game DM",
                                                   "post": f"POST /v1/messages {{\"chat_id\": {cid}, \"body\": \"...\"}}"})
                        mid, status = messenger.post(priv, tick_now, sender, d.get("body"), to=d.get("to"),
                                                     chat_id=d.get("chat_id"), topic=d.get("topic"))
                    except messenger.MessengerError as e:
                        return self.send(400, {"error": str(e)})
                    return self.send(202, {"message_id": mid, "status": "recipient has opted out of relayed messages"
                                           if status == "blocked" else "queued for in-game delivery"})
                if path == "/v1/ceo/budget" and co == settings.INTERNAL_COMPANY and operator is not None:
                    return self.send(200, operator.budget(tick_now))
                if path in ("/v1/ceo/anomalies", "/v1/ceo/wake") and co == settings.INTERNAL_COMPANY:
                    if sentinel is None:
                        return self.send(409, {"error": "sentinel not running"})
                    if path == "/v1/ceo/wake":           # polled by scripts/ceo-loop.sh: new severe anomalies, once each
                        return self.send(200, {"wake": sentinel.wake(str(d.get("min_severity") or "high"))})
                    if d.get("ack") is not None:
                        ok = sentinel.ack(int(d["ack"]), str(d.get("actor") or "ceo"), str(d.get("note") or ""))
                        return self.send(200 if ok else 404, {"ok": ok})
                    return self.send(200, {"anomalies": sentinel.list(str(d.get("status") or "open"))})
                if path == "/v1/ceo/strategy" and co == settings.INTERNAL_COMPANY and operator is not None:
                    out = operator.strategy(tick_now, d)
                    return self.send(400 if "error" in out else 200, out)
                if path in ("/v1/ceo/orders", "/v1/ceo/propose"):   # the swarm's only way to spend: capped and logged
                    if co != settings.INTERNAL_COMPANY:
                        return self.send(403, {"error": "internal only"})
                    if operator is None:
                        return self.send(409, {"error": "operator not running in this container (CEO_OPERATOR=1)"})
                    if path == "/v1/ceo/propose":
                        return self.send(200, {"result": operator.propose(tick_now, d)})
                    if not operator.live():
                        return self.send(423, {"error": "orders are switched off (POST /v1/ceo {\"live\": true} to allow)"})
                    if not isinstance(d.get("orders"), list) or not str(d.get("why") or "").strip():
                        return self.send(400, {"error": "body: {\"orders\": [action, ...], \"why\": \"...\", \"actor\": \"...\"}"})
                    protected = {r[0] for r in pub.cursor().execute(
                        "SELECT payload->>'id' FROM listings WHERE tick=(SELECT max(tick) FROM listings) AND company_id=?",
                        [settings.OUR_COMPANY_ID]).fetchall()}
                    who = str(d.get("actor") or "swarm")[:40]
                    bucket = d.get("bucket") if d.get("bucket") in ("experiment", "scale", "ops") else None
                    try:
                        declared = float(d.get("est_cost_usd") or 0)
                    except (TypeError, ValueError):
                        declared = 0.0
                    out = operator.send(tick_now, d["orders"], f"[{who}] {d['why']}", d.get("expected"), protected, bucket, declared,
                                        d.get("strategy"))
                    return self.send(200 if not out.startswith("error") else 400, {"result": out, "tick": tick_now,
                                     "spent_in_window_usd": operator.spent(tick_now), "budget": operator.budget(tick_now)})
                if path == "/v1/ceo":                 # internal only: turn the CEO operator's live orders on or off
                    if co != settings.INTERNAL_COMPANY:
                        return self.send(403, {"error": "internal only"})
                    if operator is None:
                        return self.send(409, {"error": "operator not running in this container (CEO_OPERATOR=1)"})
                    if isinstance(d.get("live"), bool):
                        operator.set_live(d["live"])
                        billing.alert(priv, "operator", None, f"CEO operator live orders turned {'ON' if d['live'] else 'OFF'} "
                                      f"by {str(d.get('actor') or 'internal')[:40]}", tick=tick_now)
                    return self.send(200, {"live": operator.live(), "stats": operator.stats})
                if path == "/v1/prices":              # internal only: reprice our two products
                    if co != settings.INTERNAL_COMPANY:
                        return self.send(403, {"error": "internal only"})
                    changed = settings.set_prices(priv, d)
                    if changed:
                        why = str(d.get("why") or "no reason given")[:1500]
                        lineage.record(priv, tick_now, str(d.get("actor") or "internal")[:80],
                                       "reprice: " + ", ".join(f"{k} ${o:,.0f} -> ${n:,.0f}" for k, (o, n) in changed.items()), why)
                        billing.alert(priv, "reprice", None, "PRICE CHANGE: " + ", ".join(
                            f"{k} ${o:,.0f} -> ${n:,.0f}" for k, (o, n) in changed.items()) + f" ({why[:200]})", tick=tick_now)
                    return self.send(200, {"changed": changed, "prices": settings.load_prices(priv), "bounds": settings.PRICE_BOUNDS})
                if path == "/v1/decisions":           # our own agents log a decision and why
                    if co != settings.INTERNAL_COMPANY:
                        return self.send(403, {"error": "internal only; external lineage goes to POST /v1/lineage"})
                    if not d.get("decision") or not d.get("actor"):
                        return self.send(400, {"error": "actor and decision are required"})
                    if collector and not d.get("tick"):
                        tick_now = lineage.live_tick(collector.http, tick_now)
                    did = lineage.record(priv, int(d.get("tick") or tick_now), d["actor"], d["decision"], d.get("rationale"),
                                         action_kinds=d.get("action_kinds") or [a.get("kind") for a in d.get("actions") or []],
                                         entity_ids=d.get("entity_ids"), inputs=d.get("inputs"), expected=d.get("expected"),
                                         parent_id=d.get("parent_id"))
                    return self.send(200, {"decision_id": did, "tick": int(d.get("tick") or tick_now)})
                if co == settings.INTERNAL_COMPANY and path != "/v1/query":
                    return self.send(400, {"error": "internal agents record decisions at POST /v1/decisions"})
                if path in ("/v1/intel", "/v1/lineage"):
                    is_lineage = path == "/v1/lineage" or str(d.get("kind")) == "lineage"
                    payload = json.dumps(d.get("data", d))
                    if len(payload) > settings.INTEL_MAX_BYTES or len(payload) < 20:
                        return self.send(400, {"error": "intel must be 20..%d bytes of JSON" % settings.INTEL_MAX_BYTES})
                    if (priv.one("SELECT count(*) FROM intel WHERE company_id=? AND discount_pct IS NULL", [co]) or 0) \
                            >= settings.INTEL_MAX_PENDING:
                        return self.send(429, {"error": "too many updates awaiting review; try again shortly"})
                    iid = priv.write("INSERT INTO intel(company_id, tick, kind, payload) VALUES (?,?,?,?) RETURNING id",
                                     [co, tick_now, "lineage" if is_lineage else str(d.get("kind") or "update")[:40],
                                      payload]).fetchone()[0]
                    n = lineage.record_rival(priv, iid, co, json.loads(payload)) if is_lineage else None
                    billing.alert(priv, "intel", co, f"{co} sent {'lineage' if is_lineage else 'intel'} (id {iid}) for a discount",
                                  tick=tick_now, ref=str(iid))
                    if is_lineage and not n:
                        priv.write("DELETE FROM intel WHERE id=?", [iid])
                        return self.send(400, {"error": "lineage needs {\"decisions\": [{\"tick\", \"decision\", \"rationale\", ...}]}"})
                    return self.send(202, {"status": "received, pending review", "decisions_recorded": n,
                                           "note": "Your discount, if earned, shows on GET /v1/account within a few minutes."})
                if co == settings.INTERNAL_COMPANY:      # our own agents: free, unlimited, optional private store
                    target = priv if d.get("db") == "private" else pub
                    try:
                        res = run_query(target, str(d.get("sql") or ""))
                    except QueryError as e:
                        return self.send(400, {"error": "bad_query", "detail": str(e)})
                    res.update(charged=0, as_of_tick=pub.one("SELECT max(tick) FROM ticks"))
                    return self.send(200, res)
                if billing.balance(priv, co) < 1:
                    return self.send(402, {"error": "out_of_credits", "how_to_buy": about()["how_to_buy"]})
                sql, t0 = str(d.get("sql") or ""), time.time()
                try:
                    res = run_query(pub, sql)
                except QueryError as e:
                    priv.write("INSERT INTO query_log(company_id, sql, ok, rows, ms, error) VALUES (?,?,?,?,?,?)",
                               [co, sql[:2000], False, 0, (time.time() - t0) * 1e3, str(e)[:500]])
                    return self.send(400, {"error": "bad_query", "detail": str(e), "charged": 0})
                billing.credit(priv, co, -1, "query", None)
                priv.write("INSERT INTO query_log(company_id, sql, ok, rows, ms) VALUES (?,?,?,?,?)",
                           [co, sql[:2000], True, res["row_count"], (time.time() - t0) * 1e3])
                res.update(charged=1, credits_remaining=billing.balance(priv, co),
                           as_of_tick=pub.one("SELECT max(tick) FROM ticks"))
                self.send(200, res)
            except QueryError as e:
                self.send(400, {"error": "bad_request", "detail": str(e)})
            except Exception as e:
                self.send(500, {"error": "internal", "detail": str(e)[:200]})

    return H


def serve(pub: Store, priv: Store, collector=None, port: int | None = None, agent=None, ceo=None, operator=None,
          sentinel=None) -> ThreadingHTTPServer:
    settings.load_prices(priv)
    srv = ThreadingHTTPServer(("0.0.0.0", settings.PORT if port is None else port),
                              make_handler(pub, priv, collector, agent, ceo, operator, sentinel))
    srv.daemon_threads = True
    return srv
