"""The mission code must load, lint, and refuse to spend match cash by default. No network."""
import importlib
from pathlib import Path

import pytest

from gnc.lint_vm import lint

OPS = Path(__file__).resolve().parent.parent / "ops"


@pytest.fixture
def ops(monkeypatch):
    monkeypatch.setenv("SPACERACE_API_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SPACERACE_API_TOKEN", "test")
    monkeypatch.delenv("SP_LIVE", raising=False)
    monkeypatch.syspath_prepend(str(OPS))


@pytest.mark.parametrize("f", sorted((OPS / "flight_sw").glob("*.py")), ids=lambda f: f.name)
def test_flight_code_lints(f):
    assert lint(f.read_text(), "step_site" if f.name.startswith("site_") else "step") == []


@pytest.mark.parametrize("m", ["mission", "heavy_leo", "high_orbit", "pharma", "haul", "supply", "rescue", "relief", "send", "moon_retry", "clean_orbit", "qualify_ascent", "tune_ascent"])
def test_tools_import(ops, m):
    importlib.import_module(f"tools.{m}")


def test_watcher_imports(ops):
    importlib.import_module("ground_segment.watcher")


def test_orders_blocked_without_live_switch(ops, monkeypatch):
    act = importlib.import_module("tools.act")
    monkeypatch.setattr(act, "_act", lambda *a: pytest.fail("order was sent"))
    with pytest.raises(SystemExit, match="SP_LIVE"):
        act.act("test", [{"kind": "noop"}])


def test_pipeline_only_builds_when_it_pays():
    from tools.pipeline import decide, gain
    g = gain(22_000, 279, 188, 100)
    assert 1_500 < g < 5_000 and g < gain(22_000, 279, 188, 100, rivals_x=1.0)
    assert decide(g, 7_000, 25e6, .95, 5) is None
    assert "earnings" in decide(g, 1_500, 25e6, .95, 5)
    assert "cash" in decide(g, 7_000, 11e6, .95, 5)
    assert "station" in decide(g, 7_000, 25e6, .5, 5)
    assert "debris" in decide(g, 7_000, 25e6, .95, 40)


def test_mining_pilot_never_costs_us_the_landing(monkeypatch):
    from tools.probe import aboard, extras
    monkeypatch.setenv("PILOT", "1")
    more, cargo = extras("41")
    assert len(aboard(0, "p", more, cargo)[0]) == 3 and aboard(1, "p", more, cargo)[1]
    assert aboard(2, "p", more, cargo)[0] == ["p", "mine-kit-41"] and aboard(3, "p", more, cargo)[0] == ["p"]
    monkeypatch.delenv("PILOT"); assert extras("41") == ([], {})


def test_cash_hurdle_and_lot_trace():
    from tools.hurdle import hurdle
    from tools.lot_trace import find
    assert round(hurdle(7_000_000, 9_500, 6_868, 38_400_000)) == 4928
    assert hurdle(7e6, 9_500, 6_868, 38.4e6, 2.4e6) > hurdle(7e6, 9_500, 6_868, 38.4e6)
    assert find([(1, "a", "Lambert departure x: leo -> nea_ryugu")], ["lambert", "-> nea_ryugu"])[0] == 1 and find([], ["x"]) is None


def test_refuel_retries_take_what_storage_really_has():
    from tools.probe import next_try
    assert next_try(80, 20, "insufficient lh2 at 'leo_return': need 20.00t, have 14.00t")[1] == 14 * .985
    assert next_try(80, 20, "insufficient lox at 'leo_return': need 80.00t, have 70.00t")[0] == 70 * .985
    lox, lh2 = next_try(48, 17, "bipropellant LOX:Fuel mass ratio violation: LOX is 80.8% of loaded chemical propellant")
    assert lox == 48 and lh2 < 17


def test_repair_bot_covers_every_kind_of_station_we_build():
    from ground_segment.watcher import CARED_FOR, REPAIRER
    for label in ("compute-46a", "beam-3", "solar-20", "yard-1", "farm-test", "mine-41"): assert label.startswith(CARED_FOR)
    assert REPAIRER("compute-8f") and not REPAIRER("beam-3")


def test_moon_mine_keeps_landing_fuel():
    from tools.moon import DRY, LANDING, MINE, fuel_needed
    assert fuel_needed(0) == LANDING and 160 < fuel_needed(4.16) < 185


def test_investor_counts_price_drop_and_time_left():
    from tools.invest import END, gain, rate
    assert 900 < gain(195, 276 * 1.5, 134, 480, 11.2) < 1200           # about $1,035 per tick at tick 4665
    assert gain(400, 276, 134, 480, 11.2) < gain(195, 276, 134, 480, 11.2)
    assert rate(1000, 1.25e6, 4700, 10) > 1.8 > rate(1000, 1.25e6, END - 900, 10)


def test_investor_does_not_buy_supplies_forever():
    from tools.invest import low_stock
    assert not low_stock(322, 14) and low_stock(150, 20)      # tick 4813 stock should have led to beaming


def test_launch_orders_ignore_another_agents_repairs():
    from tools.act import ours
    refused = "off-Earth robotic repair at 'leo_return' requires 1.19t structural_parts (have 0.15t)"
    assert not ours(refused, [{"kind": "spot_trade"}]) and ours(refused, [{"kind": "repair_assembly"}])
    assert ours("bought 42.02t lox", [{"kind": "spot_trade"}])


def test_geo_reuses_idle_paid_beam_kits(ops, tmp_path, monkeypatch):
    from tools import geo
    R = [(4721, "packed payload kit 'ceo-beam-kit-1' (kit-43413, blueprint Beam-O1, 7.8t) at earth_uchinoura for $101010"),
         (4721, "packed payload kit 'ceo-beam-kit-2' (kit-43414, blueprint Beam-O1, 7.8t) at earth_uchinoura for $101010"),
         (4724, "packed payload kit 'geo-kit-116' (kit-43426, blueprint Beam-O1, 7.8t) at earth_uchinoura for $101010"),
         (4752, "deployed kit kit-43426 as 'beam-116' (asm-43487) at geo_ring"),
         (5334, "repacked 'beam-10' (asm-40849) into kit kit-45140 (7.8t) at leo_return"),
         (5612, "packed payload kit 'geo-kit-5020' (kit-46348, blueprint Beam-O1, 7.8t) at earth_uchinoura for $101010"),
         (5612, "packed payload kit 'mine-kit-9' (kit-46000, blueprint Ryugu-Mine-2, 9.0t) at earth_uchinoura for $1")]
    # only the two CEO kits: geo-kit-116 was deployed, kit-45140 is at leo_return, geo-kit-5020 belongs to a flight under way
    assert geo.idle_beam_kits(R, 5650) == ["ceo-beam-kit-1", "ceo-beam-kit-2"]
    gone = R + [(5700, "deployed kit kit-43413 as 'beam-9' (asm-1) at geo_ring")]
    assert geo.idle_beam_kits(gone, 5800) == ["ceo-beam-kit-2", "geo-kit-5020"]
    slots = [f"geo-kit-{k}" for k in range(600, 606)]
    plan = geo.reuse_plan(600, slots, 5650, R, {})
    assert plan == {"geo-kit-600": "ceo-beam-kit-1", "geo-kit-601": "ceo-beam-kit-2"}
    assert geo.reuse_plan(601, slots, 5900, R, {"600": plan}) == {"geo-kit-600": "geo-kit-5020"}   # no kit flies twice
    assert geo.reuse_plan(600, slots, 5900, [], {"600": plan}) == plan                              # RESUME keeps its kits

    monkeypatch.setattr(geo, "REUSE_FILE", tmp_path / "geo_reuse.json")
    monkeypatch.setattr(geo, "DB_PATH", str(tmp_path / "missing.db"))     # lookup fails: build new kits as before
    assert geo.plan_kits(600, slots, False) == {}
    monkeypatch.setenv("GEO_REUSE", "0")
    assert geo.plan_kits(600, slots, False) == {}
