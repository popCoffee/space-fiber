from dashboard.leaders import IDLE_NEV, classify, compare, is_idle
from dashboard.rivals import RivalTracker


def row(name, nev, assets=0.0, orbit=True, **kw):
    return {"name": name, "net_economic_value": nev, "physical_off_earth_assets_value": assets,
            "earth_orbit_achieved": orbit, **kw}


def ser(t0, t1, nev0, nev1, a0=0.0, a1=0.0):
    n = t1 - t0
    return [(t, nev0 + (nev1 - nev0) * (t - t0) / n, 0.0, a0 + (a1 - a0) * (t - t0) / n) for t in range(t0, t1 + 1, 10)]


def test_idle_and_strategy_labels():
    assert is_idle(row("teamx", IDLE_NEV, orbit=False))
    assert classify(row("teamx", IDLE_NEV, orbit=False), None, None, [])[0] == "Idle"
    # Earth side growing -> earning (us).
    assert classify(row("us", 27e6, 3.3e6), 0.0, 25_000.0, [])[0] == "Earning"
    # Cash turning into off-Earth assets -> building.
    assert classify(row("b", 4.0e6, 1.0e6), 2_000.0, -2_100.0, [])[0] == "Building"
    # Below the starting value with little in space -> burned cash; RUDs show in the evidence.
    label, ev = classify(row("c", 1.6e6, 0.1e6, rud_count=2), 0.0, -10.0, [])
    assert label == "Burned cash" and any("RUD" in e for e in ev)
    label, ev = classify(row("d", 4.1e6, 0.0, vacuum_shipyard_deployed=True, booster_recovered_count=3), 0.0, 0.0,
                         ["power_supply", "launch_rideshare"])
    assert any("shipyard" in e for e in ev) and any("boosters" in e for e in ev)
    assert any("sells: launch_rideshare, power_supply" == e for e in ev)


def test_compare_picks_active_leaders_not_idle_and_finds_threats():
    last = {"me": row("Space-fiber", 27e6, 3.3e6) | {"rank": 1},
            "idle1": row("teamx", IDLE_NEV, orbit=False) | {"rank": 3},
            "idle2": row("Kaxim", IDLE_NEV, orbit=False) | {"rank": 4},
            "p": row("plantastic", 4.18e6, 0.19e6) | {"rank": 2},
            "fast": row("rocketeers", 3.0e6, 1.5e6) | {"rank": 20},
            "burn": row("Bluehats", 0.9e6, 0.2e6, rud_count=1) | {"rank": 51},
            "pre": row("UAV", 4.15e6, 0.0, orbit=False) | {"rank": 28}}
    series = {"me": ser(2000, 2360, 26.0e6, 27e6, 3.3e6, 3.3e6),        # +2.8k/tick
              "p": ser(2000, 2360, 4.17e6, 4.18e6, 0.19e6, 0.19e6),
              "fast": ser(2000, 2360, 1.0e6, 3.0e6, 0.5e6, 1.5e6),        # +5.6k/tick: closes on us
              "burn": ser(2000, 2360, 1.5e6, 0.9e6, 0.2e6, 0.2e6)}
    listings = [{"company_id": "fast", "service_kind": "power_supply"}]
    market = {"compute": {"tick_world_supply": 89.4, "clearing_price_usd": 387.0, "unit_label": "PFLOP-tick"},
              "beamed": {"tick_world_supply": 9.9, "clearing_price_usd": 456.0, "unit_label": "MWh"},
              "marginal": {"compute_cluster": {"our_pflop": 89.4}, "power_transmitter": {"our_mwh": 0.0}}}
    out = compare({"me_id": "me", "last": last, "series": series, "listings": listings}, market, top=2)
    assert out["me"]["name"] == "Space-fiber" and out["idle_count"] == 2 and out["active_count"] == 3
    assert [p["name"] for p in out["leaders"]] == ["plantastic", "rocketeers"]          # idle teams skipped
    fast = out["leaders"][1]
    assert fast["strategy"] == "Earning + building" and fast["services"] == ["power_supply"]
    assert abs(fast["gap_to_us"] - 24e6) < 1 and 8_000 < fast["ticks_to_catch_us"] < 9_000
    assert out["leaders"][0]["ticks_to_catch_us"] is None                              # not closing
    beamed = next(s for s in out["sectors"] if s["sector"] == "beamed")
    assert beamed["rivals"] == 9.9 and beamed["rival_share"] == 1.0
    text = " ".join(out["findings"])
    assert out["prelaunch_count"] == 1 and "UAV" not in [p["name"] for p in out["leaders"] + out["risers"]]
    assert "2 teams are idle" in text and "1 more have not reached orbit" in text and "2 of 3 active rivals are below the starting NEV" in text
    assert "rocketeers closes on us" in text and "9.9 MWh/tick of beamed" in text


def test_tracker_keeps_our_row_for_comparison_but_not_as_a_mover(tmp_path):
    tr = RivalTracker(path=tmp_path / "r.jsonl")
    rows = lambda t, n: [{"rank": 1, "score": {"company_id": "me", "name": "Space-fiber", "net_economic_value": n,  # noqa: E731
                                                 "physical_off_earth_assets_value": 1.0}},
                         {"rank": 2, "score": {"company_id": "x", "name": "X", "net_economic_value": 4e6}}]
    tr.update(100, rows(100, 1e7), "me")
    tr.update(110, rows(110, 1.1e7), "me")
    raw = tr.raw()
    assert raw["me_id"] == "me" and "me" in raw["last"] and raw["series"]["me"][-1] == (110, 1.1e7, 0.0, 1.0)
    assert [m["company_id"] for m in tr.view()["movers"]] == ["x"]
