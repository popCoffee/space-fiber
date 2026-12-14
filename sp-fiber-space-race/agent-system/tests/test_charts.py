from dashboard import charts
from dashboard.charts import break_gaps, build, downsample


def test_break_gaps_and_downsample():
    pts = [[1, 1.0], [2, 2.0], [100, 3.0]]
    assert break_gaps(pts, 40) == [[1, 1.0], [2, 2.0], [3, None], [100, 3.0]]
    big = [[i, float(i)] for i in range(1000)]
    d = downsample(big, 100)
    assert len(d) == 100 and d[0] == [0, 0.0] and d[-1] == [999, 999.0]
    assert downsample(pts, 100) is pts


def test_ledger_events_classify_launches_and_losses(tmp_path, monkeypatch):
    (tmp_path / "ken-scout.md").write_text("\n".join([
        "| Time (PT) | Tick | Action | Cost | Result | Why |",
        "|---|---|---|---|---|---|",
        "| 12:14 | 1780 | heavy-19 and heavy-20 to leo_freeflyer: 82 t spare parts | $2,014,852 | All 21 stations back above 90% | Debris |",
        "| 12:19 | 1893 | LOST all 21 stations at leo_freeflyer. Scrapped the 18 remaining wrecks | $0 | NEV about $21.0M | battery |",
        "| 12:14 | 1794 | Repaired stations 277 times since tick 1734 | $0 | 30 refused | Debris wear |",
        "| 11:38 | 740 | CORRECTION: every 'Repaired' row from tick 702 to 738 failed | $0 | x | y |",
        "| 11:00 | 500 | Bought fuel, uploaded code, built kit | $336,429 | Done; first try failed then ok | plan |",
    ]))
    monkeypatch.setattr(charts, "LEDGER_DIR", tmp_path)
    charts._cache.pop("ledger", None)
    ev = {(e["tick"], e["kind"]) for e in charts._ledger_events()}
    assert ev == {(1780, "launch"), (1893, "loss"), (500, "launch")}


def test_build_produces_every_chart():
    hist = [{"tick": t, "nev": 2e7 + 1e4 * t, "cash": 1e7 + 5e3 * t, "rev_compute": 1e6 + 2e4 * t, "rev_beamed": 0.0,
             "p_compute": 300.0, "sat_compute": 1.2,
             "assemblies": {"compute-8f": {"health": 0.95, "node": "leo_return"}, "tug-12": {"health": 0.9, "node": "leo_return"}},
             "debris": {"leo_return": 5.0 + 0.1 * t, "earth_uchinoura": 0.0}} for t in range(2000, 2100)]
    state = {"history": hist, "impacts": [{"id": "imp-1", "node_id": "leo_return", "kind": "orbital_collision",
                                           "tick": 2050, "debris_added_t": 10.2}]}
    analysis = {"metrics": {"tick": 2099, "tick_s": 2.5, "ticks_to_deadline": 3000, "nev": 4e7, "rev_rate": 2e4,
                            "nev_at_end_if_frozen": 2e8},
                "assemblies": [{"node": "leo_return"}], "market": {"compute": {"demand_capacity": 100.0}},
                "early_warning": [{"node": "leo_return", "risk_pct": 64.0, "debris_t": 9.3, "stations": 6}]}
    out = build(state, analysis, None, None)
    tl = out["timeline"]
    assert tl["marks"][0] == {"tick": 5099, "label": "15:00 judging"} and tl["marks"][-1]["tick"] == 10080
    assert any(e["kind"] == "collision" and e["tick"] == 2050 for e in tl["events"])
    assert tl["projection"] == [[2099, 4e7], [10080, 2e8]]
    rev = [v for _, v in out["revenue"]["revenue"] if v is not None]
    assert abs(rev[-1] - 2e4) < 1e-6
    ours = out["compute"]["ours"][-1][1]
    assert abs(ours - 2e4 / 300.0) < 1e-6 and abs(out["compute"]["rivals"][-1][1] - (120.0 - ours)) < 1e-6
    assert list(out["health"]) == ["leo_return"]            # the tug doesn't count as a station
    assert "earth_uchinoura" not in out["debris"]
    assert out["risk_now"][0]["risk"] == 64.0
