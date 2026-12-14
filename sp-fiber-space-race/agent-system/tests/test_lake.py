"""Lake unit tests: all offline, $0."""
import hashlib
import json
import threading
import urllib.error
import urllib.request

import httpx
import pytest

from lake import billing, settings
from lake.api import QueryError, run_query, serve
from lake.collector import Collector
from lake.store import open_private, open_public

FEEDS = {
    "/v1/market/orderbook": {"tick": 8, "orders": [{"id": "ord-1", "company_id": "co-1", "node_id": "leo", "commodity": "lox",
                                                     "side": "sell", "limit_price": 1200.0, "quantity": 5.0}],
                             "recent_trades": [{"id": "fill-1", "tick": 7, "node_id": "leo", "commodity": "lox",
                                                "buyer_id": "co-1", "seller_id": "co-2", "price": 1280.0, "quantity": 12.5}],
                             "macro_economy": {"sectors": {"rare_metals": {"base_price_usd": 105000.0, "clearing_price_usd": 99000.0,
                                                                           "demand_capacity": 138.0, "saturation_ratio": 0.1,
                                                                           "tick_world_supply": 2.0, "unit_label": "tonne"}}}},
    "/v1/comms": {"messages": [{"id": "msg-1", "tick": 7, "sender_id": "co-2", "topic": "lox", "body": "selling"}]},
    "/v1/leaderboard": {"leaderboard": [{"rank": 1, "score": {"company_id": "co-1", "name": "A", "net_economic_value": 5e6, "cash": 4e6}}]},
    "/v1/p2p/listings": {"listings": [{"id": "lst-1", "company_id": "co-2", "service_kind": "haulage", "unit_price": 9.0}]},
    "/v1/rfps": {"rfps": [{"id": "rfp-1"}], "consortiums": [], "public_utilities": []},
    "/v1/catalog": {"spot_prices_by_hub": {"earth": {"lox": 140.4}}, "active_shocks": [], "recent_impacts": []},
}


@pytest.fixture
def stores():
    return open_public(":memory:"), open_private(":memory:")


def collector(pub, priv=None):
    http = httpx.Client(base_url="http://sim", transport=httpx.MockTransport(
        lambda req: httpx.Response(200, json=FEEDS[req.url.path])))
    return Collector(pub, priv, http=http)


def test_collect_is_idempotent_and_typed(stores):
    pub, _ = stores
    c = collector(pub)
    assert c.once() == 8
    assert c.once() is None            # same tick: nothing new
    c.last_tick = -1
    c.once()                           # full re-poll must not duplicate
    q = lambda s: run_query(pub, s)["rows"]
    assert q("SELECT count(*) FROM trades") == [[1]]
    assert q("SELECT tick, price, quantity FROM trades") == [[7, 1280.0, 12.5]]
    assert q("SELECT name, net_economic_value FROM leaderboard") == [["A", 5e6]]
    assert q("SELECT clearing_price_usd FROM macro_sectors") == [[99000.0]]
    assert q("SELECT side, limit_price FROM orders") == [["sell", 1200.0]]
    assert q("SELECT body FROM comms") == [["selling"]]
    assert q("SELECT price FROM spot_prices WHERE hub='earth' AND commodity='lox'") == [[140.4]]


@pytest.mark.parametrize("sql", [
    "DROP TABLE leaderboard",
    "SELECT 1; SELECT 2",
    "INSERT INTO ticks(tick) VALUES (1)",
    "ATTACH 'x.db'",
    "COPY ticks TO '/tmp/x.csv'",
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM read_text('/etc/passwd')",
    "PRAGMA database_list",
    "SET memory_limit='100GB'",
    "INSTALL httpfs",
])
def test_sandbox_rejects(stores, sql):
    with pytest.raises(QueryError):
        run_query(stores[0], sql)


def test_private_data_unreachable_from_public(stores):
    pub, priv = stores
    billing.register_key(priv, "co-9", billing.hash_key("s3cret"), "test")
    for t in ("api_keys", "ledger", "company_packets"):
        with pytest.raises(QueryError):
            run_query(pub, f"SELECT * FROM {t}")


def test_billing_dm_contract_and_idempotency(stores, monkeypatch):
    _, priv = stores
    monkeypatch.setattr(settings, "FREE_TRIAL_QUERIES", 3)
    h = hashlib.sha256(b"my-secret").hexdigest()
    billing.on_dm(priv, {"id": "msg-1", "sender_id": "co-7", "topic": "other", "body": h})
    assert billing.company_for(priv, "my-secret") is None
    for _ in range(2):   # replayed DM must not double the free trial
        billing.on_dm(priv, {"id": "msg-2", "sender_id": "co-7", "topic": settings.KEY_TOPIC, "body": f"key: {h}"})
    assert billing.company_for(priv, "my-secret") == "co-7"
    assert billing.balance(priv, "co-7") == settings.FREE_TRIAL_QUERIES
    c = {"id": "p2p-1", "status": "proposed", "proposer_id": "co-7", "payment": 10 * settings.PRICE_PER_QUERY_USD}
    billing.on_contracts(priv, [c], 5)
    assert billing.balance(priv, "co-7") == settings.FREE_TRIAL_QUERIES   # not paid until accepted
    for _ in range(3):
        billing.on_contracts(priv, [dict(c, status="active")], 6)
    assert billing.balance(priv, "co-7") == settings.FREE_TRIAL_QUERIES + 10
    billing.on_contracts(priv, [{"id": "p2p-2", "status": "active", "proposer_id": settings.OUR_COMPANY_ID, "payment": 1e6}], 6)
    assert billing.balance(priv, settings.OUR_COMPANY_ID) == 0          # our own proposals never mint credits


def test_prepaid_only_by_default(stores):
    _, priv = stores
    assert settings.FREE_TRIAL_QUERIES == 0
    billing.register_key(priv, "co-8", billing.hash_key("x"), "test")
    assert billing.balance(priv, "co-8") == 0


def test_http_paywall(stores, monkeypatch):
    pub, priv = stores
    monkeypatch.setattr(settings, "FREE_TRIAL_QUERIES", 1)
    collector(pub).once()
    billing.register_key(priv, "co-7", billing.hash_key("k"), "test")
    srv = serve(pub, priv, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, sql=None, key=None):
        req = urllib.request.Request(base + path, data=json.dumps({"sql": sql}).encode() if sql else None,
                                     headers={"X-API-Key": key} if key else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    try:
        assert call("/")[1]["pricing"]["usd_per_query"] == settings.PRICE_PER_QUERY_USD
        assert call("/v1/datasets")[1]["datasets"]["trades"]["rows"] == 1
        assert call("/v1/query", "SELECT 1")[0] == 401
        assert call("/v1/query", "SELECT 1", "wrong")[0] == 401
        code, bad = call("/v1/query", "DROP TABLE ticks", "k")
        assert code == 400 and bad["charged"] == 0                      # failed queries are free
        code, ok = call("/v1/query", "SELECT count(*) AS n FROM leaderboard", "k")
        assert code == 200 and ok["rows"] == [[1]] and ok["credits_remaining"] == 0
        assert call("/v1/query", "SELECT 1", "k")[0] == 402             # out of credits
        assert call("/admin/balances")[0] == 404                        # admin disabled without a token
    finally:
        srv.shutdown()


def test_internal_key_is_free_and_intel_earns_a_capped_discount(stores, monkeypatch):
    pub, priv = stores
    monkeypatch.setattr(settings, "INTERNAL_KEY", "team-secret")
    assert billing.company_for(priv, "team-secret") == settings.INTERNAL_COMPANY
    assert billing.company_for(priv, "nope") is None
    assert billing.price_for(priv, "co-7", 100) == settings.PRICE_PER_QUERY_USD
    priv.write("INSERT INTO intel(company_id, tick, kind, payload, discount_pct, rated_tick) VALUES ('co-7', 90, 's', '{}', 50, 100)")
    priv.write("INSERT INTO intel(company_id, tick, kind, payload, discount_pct, rated_tick) VALUES ('co-7', 90, 's', '{}', 99, 100)")
    assert billing.discount_pct(priv, "co-7", 120) == 50                      # capped at the top tier
    pay = 10 * settings.PRICE_PER_QUERY_USD
    billing.on_contracts(priv, [{"id": "p2p-9", "status": "active", "proposer_id": "co-7", "payment": pay}], 120)
    assert billing.balance(priv, "co-7") == 20                                # half price: twice the credits
    assert billing.discount_pct(priv, "co-7", 100 + settings.INTEL_DISCOUNT_WINDOW_TICKS + 1) == 0   # expires


def test_lineage_decision_to_flight_and_money(stores):
    from lake import lineage
    _, priv = stores
    pk = [
        (1, 10, "telemetry_pulse", {"cash": 1000000.0, "assemblies": []}),
        (2, 11, "action_receipt", {"ok": True, "created_id": "asm-5", "summary": "built 'lifter' (asm-5) at earth_x for $181,171"}),
        (3, 11, "action_receipt", {"ok": True, "created_id": "kit-6", "summary": "packed payload kit 'k' (kit-6, 13.2t) for $232960"}),
        (4, 12, "action_receipt", {"ok": True, "summary": "bound Ascent GNC 'a' (gnc-1) to asm-5"}),
        (5, 12, "action_receipt", {"ok": True, "summary": "bound Ascent GNC 'a' (gnc-1) to asm-99"}),     # another rocket, same program
        (6, 20, "flight_playback", {"id": "flt-7", "assembly_id": "asm-5", "outcome": "success",
                                    "achieved_apoapsis_m": 175000.0, "achieved_periapsis_m": 171000.0}),
        (7, 21, "event", {"message": "asm-5 arrived at leo from earth_x (0.0t cargo, 1 kits)"}),
        (8, 22, "action_receipt", {"ok": True, "created_id": "asm-8", "summary": "deployed kit kit-6 as 'compute' (asm-8) at leo"}),
        (9, 22, "telemetry_pulse", {"cash": 600000.0, "assemblies": [1]}),
    ]
    priv.writemany("INSERT INTO company_packets(stream_epoch, seq, tick, kind, data) VALUES (1,?,?,?,?)",
                   [(s, t, k, json.dumps(d)) for s, t, k, d in pk])
    did = lineage.record(priv, 10, "strategy", "fly a compute kit", "compute pays back in 90 ticks",
                         action_kinds=["build_assembly", "build_assembly"])
    assert lineage.link(priv, 11) == 0            # window still open
    assert lineage.link(priv, 14) == 2
    q = lambda sql: priv.cursor().execute(sql).fetchall()
    assert q("SELECT direct_spend_usd, cash_at_decision, cash_latest FROM decision_outcomes") == [(414131.0, 1000000.0, 600000.0)]
    story = q(f"SELECT what, outcome, apoapsis_km FROM decision_lineage({did})")
    assert any(o == "success" and a == 175.0 for _, o, a in story)                 # decision -> flight distance
    assert any("deployed kit kit-6" in (w or "") for w, _, _ in story)                      # -> what the kit became
    assert not any("asm-99" in (w or "") for w, _, _ in story)                              # shared program is not walked through
    assert ("asm-8",) in q("SELECT entity_id FROM lineage_of('kit-6')")
    assert lineage.record_rival(priv, 1, "co-7", {"decisions": [{"tick": 5, "decision": "d", "rationale": "r"}, {"junk": 1}]}) == 1


def test_purchase_alert_fires_once_and_queue_reports(stores):
    pub, priv = stores
    c = {"id": "p2p-5", "status": "proposed", "proposer_id": "co-3", "payment": 3000.0}
    billing.on_contracts(priv, [c], 9)
    for _ in range(3):
        billing.on_contracts(priv, [dict(c, status="active")], 10)
    kinds = [r[0] for r in priv.cursor().execute("SELECT kind FROM alerts ORDER BY id").fetchall()]
    assert kinds == ["contract_proposed", "purchase"]
    assert priv.one("SELECT usd FROM alerts WHERE kind='purchase'") == 3000.0
    col = collector(pub)
    col.once()
    assert col.pub.stats["written"] == col.pub.stats["enqueued"] > 0 and col.pub.q.empty()


def test_adaptive_period_and_gap(stores, monkeypatch):
    pub, _ = stores
    col = collector(pub)
    monkeypatch.setattr(settings, "POLL_PERIOD_S", "auto")
    col.tick_clock = [(100, 1000.0), (110, 1030.0)]                 # 3 s per tick
    assert col.period() == 3.0 * settings.POLL_TARGET_TICKS
    col.tick_clock = [(100, 1000.0), (100, 1030.0)]                 # paused clock
    assert col.period() == settings.POLL_MAX_S
    monkeypatch.setitem(FEEDS, "/v1/market/orderbook", dict(FEEDS["/v1/market/orderbook"], tick=100))
    col.last_tick = 60                                              # we were away for 40 ticks
    col.once()
    assert run_query(pub, "SELECT from_tick, to_tick FROM coverage_gaps")["rows"] == [[61, 84]]
    assert run_query(pub, "SELECT count(*) FROM coverage_gaps")["rows"] == [[1]]


def test_messenger_chats_paywall_privacy_and_optout(stores):
    from lake import messenger
    pub, priv = stores
    pub.write("INSERT INTO ticks(tick) VALUES (50)")
    for co, k in (("co-1", "k1"), ("co-2", "k2"), ("co-3", "k3"), ("co-4", "k4")):
        billing.register_key(priv, co, billing.hash_key(k), "test")
    msgr = {"kind": "software_license", "program_id": settings.MESSENGER_PROGRAM}
    billing.on_contracts(priv, [{"id": "p2p-a", "status": "completed", "proposer_id": "co-1", "terms": msgr,
                                 "payment": settings.MESSENGER_PRICE_USD}], 50)
    billing.on_contracts(priv, [{"id": "p2p-b", "status": "completed", "proposer_id": "co-2", "terms": msgr,
                                 "payment": settings.MESSENGER_PRICE_USD - 1}], 50)        # underpaid: nothing
    assert billing.entitled(priv, "co-1", "messenger") and not billing.entitled(priv, "co-2", "messenger")
    assert billing.balance(priv, "co-1") == 0                       # a Messenger contract never mints query credits
    billing.on_dm(priv, {"id": "m9", "tick": 50, "sender_id": "co-3", "topic": settings.STOP_TOPIC, "body": ""})
    srv = serve(pub, priv, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None, key=None):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body else None,
                                     headers={"X-API-Key": key} if key else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    try:
        assert "can read" in call("/messenger")[1]["privacy"]                         # operator access is disclosed
        assert call("/v1/chats", {"name": "x", "members": ["co-1"]}, "k2")[0] == 402  # not purchased
        code, chat = call("/v1/chats", {"name": "lox deal", "members": ["co-2", "co-3", "co-4"], "purpose": "40t LOX"}, "k1")
        assert code == 201
        cid = chat["chat_id"]
        assert call("/v1/messages", {"chat_id": cid, "body": "who can supply?"}, "k1")[0] == 202
        assert call("/v1/messages", {"to": "co-3", "body": "hello"}, "k1")[1]["status"].startswith("recipient has opted out")
        assert call("/v1/messages", {"to": "co-1", "body": "self"}, "k1")[0] == 400
        assert call("/v1/chats", key="k2")[1]["chats"][0]["members"] == ["co-1", "co-2", "co-4"]   # opted-out co-3 was not added
        assert call("/v1/query", {"sql": "SELECT * FROM messages"}, "k1")[0] in (400, 402)   # customers cannot query the store
    finally:
        srv.shutdown()
    # a member who never paid replies with a plain in-game DM; a non-member cannot
    billing.on_dm(priv, {"id": "m10", "tick": 51, "sender_id": "co-2", "topic": f"chat:{cid}", "body": "I can, 30t"})
    billing.on_dm(priv, {"id": "m11", "tick": 51, "sender_id": "co-9", "topic": f"chat:{cid}", "body": "let me in"})
    actions, ids = messenger.relay_batch(priv)
    assert len(ids) == 3                                             # invite, question, reply (the blocked DM is not queued)
    assert all(a["kind"] == "send_comms" and a["recipient_id"] != "co-3" for a in actions)
    reply = [a for a in actions if "I can, 30t" in a["body"]]
    assert sorted(a["recipient_id"] for a in reply) == ["co-1", "co-4"] and "from co-2" in reply[0]["body"]
    assert priv.one("SELECT count(*) FROM messages WHERE sender_id='co-9'") == 0
    billing.on_dm(priv, {"id": "m12", "tick": 52, "sender_id": "co-4", "topic": f"chat:{cid}", "body": "leave"})
    assert priv.one("SELECT count(*) FROM chat_members WHERE chat_id=?", [cid]) == 2


def test_banjoberg_sells_only_to_losing_companies(tmp_path):
    from types import SimpleNamespace as NS
    from agents import banjoberg
    from lake.store import open_private, open_public
    pub, priv = open_public(tmp_path / "l.duckdb"), open_private(tmp_path / "p.duckdb")
    rows = [(4000, "co-big", 20e6), (4300, "co-big", 21e6),          # rich: refused
            (4000, "co-fast", 3e6), (4300, "co-fast", 4.5e6),        # small but growing $5k/tick: refused
            (4000, "co-lose", 4.0e6), (4300, "co-lose", 3.9e6)]      # losing: fine
    pub.writemany("INSERT INTO leaderboard(tick, company_id, name, net_economic_value) VALUES (?,?,?,?)",
                  [(t, c, c, v) for t, c, v in rows])
    b = banjoberg.Banjoberg.__new__(banjoberg.Banjoberg)
    b.pub, b.priv = pub, priv
    assert "NEV" in b.not_losing("co-big")
    assert "growing" in b.not_losing("co-fast")
    assert b.not_losing("co-lose") is None
    assert b.not_losing("co-36918")                                   # refuse list
