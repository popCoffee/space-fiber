import pytest

from dashboard.race import build


def inputs(rival_rate=200, tick_s=2.5):
    raw = {"me_id": "us", "series": {
        "us": [(t, 100000 + t * 100, 0, 0) for t in range(1000, 1361)],
        "rival": [(t, 50000 + t * rival_rate, 0, 0) for t in range(1000, 1361)]},
        "changes": [{"company_id": "rival", "tick": 1350, "moves": ["recovered a booster"]}]}
    profiles = {"me": {"company_id": "us", "name": "Space-fiber"},
                "leaders": [{"company_id": "rival", "name": "Rival", "strategy": "Building"}]}
    return raw, profiles


def test_relative_growth_and_activity():
    raw, leaders = inputs(120)
    d = build(raw, leaders, 1360)
    rival = d["teams"][1]
    assert rival["rates"]["15"] == 120
    catch = rival["catch"]["15"]
    assert catch["closing_usd_per_tick"] == 20
    gap = d["teams"][0]["nev"] - rival["nev"]
    assert catch["ticks"] == pytest.approx(gap / 20)
    assert catch["minutes"] == pytest.approx(gap / 20 * 2.5 / 60)
    assert rival["latest_moves"] == ["recovered a booster"]


def test_slower_rival_does_not_catch_us():
    raw, leaders = inputs(80)
    c = build(raw, leaders, 1360)["teams"][1]["catch"]["5"]
    assert c["status"] == "not closing" and c["ticks"] is None


def test_short_or_stale_history_has_no_projection():
    raw, leaders = inputs()
    raw["series"]["rival"] = raw["series"]["rival"][-5:]
    assert build(raw, leaders, 1360)["teams"][1]["rates"]["15"] is None
    raw, leaders = inputs()
    assert build(raw, leaders, 1400)["teams"][1]["rates"]["5"] is None


def test_already_ahead_and_tick_duration():
    raw, leaders = inputs(200)
    assert build(raw, leaders, 1360)["teams"][1]["catch"]["15"]["status"] == "ahead"
    raw, leaders = inputs(120)
    # At one second per tick we have enough 5-minute history, but not 15 minutes.
    d = build(raw, leaders, 1360, 1)
    assert d["teams"][1]["rates"]["15"] is None
    assert d["teams"][1]["catch"]["5"]["minutes"] == pytest.approx(1140 / 60)


def test_replay_and_duplicate_team_do_not_duplicate_lines():
    raw, leaders = inputs(120)
    raw["series"]["rival"].append((1400, 999999, 0, 0))
    leaders["risers"] = leaders["leaders"]
    d = build(raw, leaders, 1360)
    assert len(d["teams"]) == 2
    assert d["teams"][1]["tick"] == 1360
