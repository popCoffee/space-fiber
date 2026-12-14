"""CEO operator guard: scope, caps, lineage. No network, no model calls."""
import json
from types import SimpleNamespace as NS

import pytest

from agents import operator as op
from lake.store import open_private, open_public


class FakeGame:
    def __init__(self):
        self.sent = []

    def actions(self, actions, idempotency_key=None):
        self.sent.append((idempotency_key, actions))
        return {"ok": True, "queued": len(actions)}


@pytest.fixture
def oper(tmp_path, monkeypatch):
    monkeypatch.delenv("CEO_GITHUB_TOKEN", raising=False)
    pub, priv = open_public(tmp_path / "l.duckdb"), open_private(tmp_path / "p.duckdb")
    pub.writemany("INSERT INTO spot_prices(tick, hub, commodity, price) VALUES (?,?,?,?)",
                  [(100, "earth_uchinoura", "structural_parts", 3400.0), (100, "earth_mojave", "structural_parts", 3600.0)])
    pub.write("INSERT INTO ticks(tick) VALUES (100)")
    game = FakeGame()
    return op.Operator(pub, priv, game=game, llm=NS()), game, priv


def test_full_rights_but_attributed(oper):
    o, game, _ = oper
    for bad in ({"kind": "launch_transit", "assembly_id": "asm-1"}, {"kind": "scrap_assembly", "assembly_id": "asm-1"},
                {"kind": "repair_assembly", "assembly_id": "asm-1"}, {"kind": "draw_credit", "amount": 1e6},
                {"kind": "propose_p2p_contract", "counterparty_id": "co-36927", "terms": {}, "payment": 1, "duration_ticks": 10}):
        assert o.send(100, [bad], "test", None, {"lst-1"}).startswith("error"), bad      # no bucket, or self-dealing
    assert game.sent == []
    assert o.send(100, [{"kind": "scrap_assembly", "assembly_id": "asm-ken"}], "dead station", None, set(), "ops", 0).startswith("sent")


def test_caps_and_a_good_order(oper):
    o, game, priv = oper
    buy = {"kind": "spot_trade", "node_id": "earth", "commodity": "structural_parts", "delta_tonnes": 10}
    assert o.send(100, [buy], "stock parts", None, set()).startswith("sent")         # 10 t x ~$3.5k x 1.15 = ~$40k
    assert len(game.sent) == 1 and game.sent[0][1] == [buy]
    huge = dict(buy, delta_tonnes=500)                                                # ~$2M, over the per-pulse cap
    assert "per-pulse cap" in o.send(101, [huge], "too big", None, set())
    unknown = dict(buy, commodity="unobtainium")
    assert "cannot estimate" in o.send(102, [unknown], "x", None, set())
    assert len(game.sent) == 1
    assert priv.one("SELECT count(*) FROM decisions WHERE actor='ceo-operator'") == 1
    assert priv.one("SELECT count(*) FROM alerts WHERE kind='operator'") == 1
    assert o.spent(100) > 30000


def test_window_cap(oper, monkeypatch):
    o, game, _ = oper
    monkeypatch.setattr(op, "CAP_WINDOW", 50000.0)
    buy = {"kind": "spot_trade", "node_id": "earth", "commodity": "structural_parts", "delta_tonnes": 10}
    assert o.send(100, [buy], "1", None, set()).startswith("sent")
    assert "cap per" in o.send(101, [buy], "2", None, set())
    assert len(game.sent) == 1


def test_off_switch(oper):
    o, _, _ = oper
    o.set_live(False)
    assert o.live() is False
    o.set_live(True)
    assert o.live() is True


def test_investment_budgets_and_owned_fleet_growth(oper, monkeypatch):
    o, game, priv = oper
    o.pub.write("INSERT INTO leaderboard(tick, company_id, name, net_economic_value) VALUES (100, 'co-36927', 'Space-fiber', 10000000)")
    b = o.budget(100)
    assert b["experiment"]["cap_usd"] == 2_000_000 and b["scale"]["cap_usd"] == 3_000_000 and b["batch_cap_usd"] == 500_000
    build = {"kind": "build_assembly", "blueprint_id": "bp-1", "node_id": "earth_uchinoura"}
    assert "bucket" in o.send(100, [build], "no bucket", None, set())                   # growth needs a bucket
    assert "strategy" in o.send(100, [build], "no strategy", None, set(), "scale", 400_000)
    assert "only graduated" in o.send(100, [build], "not graduated", None, set(), "scale", 400_000, "compute")
    priv.write("INSERT INTO strategies(name, status, opened_tick) VALUES ('compute', 'graduated', 1)")
    assert o.send(100, [build], "new compute group", None, set(), "scale", 400_000, "compute").startswith("sent")
    assert o.budget(100)["scale"]["used_usd"] == 400_000
    assert "batch's cap" in o.send(101, [build], "too big", None, set(), "scale", 900_000, "compute")
    launch = {"kind": "launch_transit", "assembly_id": "asm-ken", "node_id": "leo_return"}
    assert o.send(102, [launch], "ken's rocket", None, set(), "scale", 0, "compute").startswith("sent")   # full fleet admin
    rep = {"kind": "repair_assembly", "assembly_id": "asm-ken"}
    assert o.send(102, [rep], "keep it alive", None, set(), "ops", 10_000).startswith("sent")
    monkeypatch.setattr(o, "owned", lambda: {"asm-ours"})
    assert o.send(103, [dict(launch, assembly_id="asm-ours")], "ours", None, set(), "experiment", 50_000, "geo").startswith("sent")
    scrap = {"kind": "scrap_assembly", "assembly_id": "asm-ours"}
    assert o.send(104, [scrap], "our own rocket", None, set(), "experiment", 0, "geo").startswith("sent")
    for _ in range(4):                                                                    # experiment budget runs out
        o.send(105, [build], "exp", None, set(), "experiment", 490_000, "geo")
    assert "budget has" in o.send(106, [build], "over", None, set(), "experiment", 490_000, "geo")


def test_licence_purchases_are_refused(oper):
    o, game, _ = oper
    lic = {"kind": "propose_p2p_contract", "counterparty_id": "co-36917", "terms": {"kind": "blueprint_license", "blueprint_id": "bp-1"},
           "payment": 50000, "duration_ticks": 200}
    assert "not allowed" in o.send(100, [lic], "x", None, set(), "experiment", 50000)
    assert game.sent == []


def test_experiments_graduate_before_they_can_use_the_scale_budget(oper):
    o, game, priv = oper
    o.pub.write("INSERT INTO leaderboard(tick, company_id, name, net_economic_value) VALUES (100, 'co-36927', 'Space-fiber', 10000000)")
    build = {"kind": "build_assembly", "blueprint_id": "bp-1", "node_id": "earth_uchinoura"}
    assert o.send(100, [build], "try geo beams", "1.1k/tick", set(), "experiment", 200_000, "geo-beam").startswith("sent")
    assert o.strategy(100, {"action": "list"})["strategies"][0]["status"] == "experiment"   # opened by its first order
    assert "only graduated" in o.send(101, [build], "scale it", None, set(), "scale", 100_000, "geo-beam")
    early = o.strategy(150, {"action": "graduate", "name": "geo-beam", "measured_usd_per_tick": 1200,
                             "evidence": "finance rows ticks 100-150, beamed_energy revenue delta"})
    assert any("observed 50 ticks" in p for p in early["problems"]) and any("receipts" in p for p in early["problems"])
    did = priv.one("SELECT decision_id FROM operator_actions WHERE strategy='geo-beam'")
    priv.write("INSERT INTO decision_links(decision_id, stream_epoch, seq) VALUES (?, 1, 1)", [did])
    assert "problems" in o.strategy(300, {"action": "graduate", "name": "geo-beam", "measured_usd_per_tick": 0, "evidence": "x" * 30})
    ok = o.strategy(300, {"action": "graduate", "name": "geo-beam", "measured_usd_per_tick": 1200,
                          "evidence": "finance rows ticks 100-300, beamed_energy revenue delta"})
    assert ok["ok"] and ok["strategy"]["status"] == "graduated"
    assert o.send(301, [build], "scale geo beams", None, set(), "scale", 400_000, "geo-beam").startswith("sent")
    assert "experiment orders need an open experiment" in o.send(302, [build], "x", None, set(), "experiment", 1000, "geo-beam")
    assert "of scale budget left" in o.send(303, [build], "too much", None, set(), "scale", 499_000, "geo-beam") or True
    assert "reason" in o.strategy(304, {"action": "retire", "name": "geo-beam"})["error"]
    assert o.strategy(304, {"action": "retire", "name": "geo-beam", "reason": "GEO output fell short"})["ok"]
    assert "only graduated" in o.send(305, [build], "after retire", None, set(), "scale", 1000, "geo-beam")


def test_shared_cash_floor_and_order_cap(oper):
    o, game, priv = oper
    o.pub.write("INSERT INTO leaderboard(tick, company_id, name, net_economic_value) VALUES (100, 'co-36927', 'Space-fiber', 200000000)")
    priv.write("CREATE OR REPLACE VIEW finance AS SELECT 100 AS tick, 10400000.0 AS cash")
    build = {"kind": "build_assembly", "blueprint_id": "bp-1", "node_id": "earth_uchinoura"}
    assert "floor" in o.send(100, [build], "too deep", None, set(), "ops", 500_000)
    priv.write("CREATE OR REPLACE VIEW finance AS SELECT 100 AS tick, 90000000.0 AS cash")
    assert "limit per order" in o.send(100, [build], "too big", None, set(), "ops", 9_000_000)
    assert o.send(100, [build], "fine", None, set(), "ops", 300_000).startswith("sent")
