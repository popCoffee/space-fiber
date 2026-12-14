import inspect

import pytest

from agents import repairs as r


def st(health, node="leo_return", link="high_gain_pass", id_="asm-1"):
    return {"id": id_, "node": node, "link": link, "health": health}


FLEET = {"compute-8f": st(0.95), "beam-1": st(0.90), "beam-2": st(0.70), "beam-3": st(0.50), "beam-4": st(0.03),
         "beam-5": st(0.80, link="occluded_blackout"), "compute-4": st(0.60, node="sel1_sentinel")}


def test_only_repair_orders_and_only_when_live(monkeypatch):
    src = inspect.getsource(r)
    assert src.count(".post(") == 1 and src.count('"kind": "repair_assembly"') == 1
    for banned in ("draw_credit", "spot_trade", "scrap_assembly", "launch", "build_assembly", "test-stand"):
        assert banned not in src
    monkeypatch.setenv("SPACERACE_API_TOKEN", "sr-test")
    monkeypatch.delenv("SP_LIVE", raising=False)
    with pytest.raises(SystemExit):
        r.Game().repair(["beam-1"], 100)


def test_needs_skips_orbits_without_a_repair_station_wrecks_and_craft_out_of_contact():
    assert set(r.needs(FLEET, 0.92)) == {"beam-1", "beam-2", "beam-3"}
    assert r.needs({"beam-1": st(0.5), "compute-8f": st(0.04)}, 0.92) == []        # the repair station is a wreck


def test_plan_takes_cheap_repairs_first_and_respects_avionics_and_cooldowns():
    assert r.plan(FLEET, {}, {}, 100) == ["beam-2", "beam-1", "beam-3"]            # stock unknown: try the costly one last
    assert r.plan(FLEET, {"leo_return": 0.1}, {}, 100) == ["beam-2", "beam-1"]     # no avionics: skip the one that needs it
    assert r.plan(FLEET, {"leo_return": 5.0}, {"beam-2": 110}, 100) == ["beam-1", "beam-3"]


def test_receipts_tell_ours_from_someone_elses_and_learn_the_avionics_stock():
    avionics, ours = {}, {"asm-7": 100}
    receipts = [{"ok": True, "summary": "robotic repair restored asm-7 to 100% (+11%, 6.4 kWh, 0.53t parts)"},
                {"ok": True, "summary": "robotic repair restored asm-9 to 100% (+11%, 6.4 kWh, 0.53t parts)"},
                {"ok": False, "summary": "off-Earth robotic repair at 'leo_return' requires 1.24t structural_parts (have 60.46t) + 0.31t avionics (have 0.10t)"},
                {"ok": True, "summary": "scrapped 'beam-9' (asm-3) at leo_return"}]
    assert r.read_receipts(receipts, ours, avionics, 104) == 2                       # asm-9 and the refusal are not ours
    assert avionics == {"leo_return": 0.10}
    assert r.read_receipts(receipts[:1], ours, avionics, 120) == 1                   # too long after our order to be ours
