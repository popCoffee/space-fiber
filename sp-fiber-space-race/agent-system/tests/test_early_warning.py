"""Early-warning rules, replaying the leo_freeflyer loss (ticks 1624-1893)."""
from datetime import datetime

from dashboard.advisor import analyze
from dashboard.early_warning import FULL_REPAIR_KWH, assess


def st(label, node="leo_freeflyer", health=0.9, kwh=90.0, temp=320.0, left=None):
    return {"label": label, "node": node, "health": health, "battery_kwh": kwh, "temp_k": temp,
            "battery_ticks_left": left, "vehicle": False, "in_transit": False}


def hist_with(debris_by_tick=None, repairs=None, t0=1800, t1=1860):
    """Per-tick samples. repairs: {tick: [(label, node, h_before)]} -> health jumps to 1.0 that tick."""
    out = []
    health = {lab: (node, h0) for evs in (repairs or {}).values() for lab, node, h0 in evs}   # worn before t0
    for t in range(t0, t1 + 1):
        for lab, node, h0 in (repairs or {}).get(t - 1, []):
            health[lab] = (node, h0)
        asm = {lab: {"health": h, "node": node} for lab, (node, h) in health.items()}
        for lab, node, _ in (repairs or {}).get(t, []):
            asm[lab] = {"health": 1.0, "node": node}
        s = {"tick": t, "assemblies": asm}
        if debris_by_tick:
            s["debris"] = {"leo_freeflyer": debris_by_tick(t)}
        out.append(s)
    return out


def titles(alerts):
    return [(a["level"], a["title"]) for a in alerts]


def test_orbit_alarm_levels():
    fleet = [st("compute-6"), st("compute-8f"), st("compute-2")]
    for risk, want in ((100.0, "critical"), (60.0, "warn")):
        _, al = assess(fleet, [], {"leo_freeflyer": {"debris_t": 118.0, "risk_pct": risk}}, [], [], 1900)
        assert any(lvl == want and t.startswith("Orbit") for lvl, t in titles(al)), (risk, titles(al))
    _, al = assess(fleet, [], {"leo_freeflyer": {"debris_t": 0.6, "risk_pct": 1.0}}, [], [], 1900)
    assert not any(t.startswith("Orbit") for _, t in titles(al))


def test_debris_growing_on_its_own_is_critical_even_below_risk_threshold():
    h = hist_with(debris_by_tick=lambda t: 30.0 + 0.2 * (t - 1800))     # 30 t -> 42 t over 60 ticks
    _, al = assess([st("compute-6"), st("compute-8f")], h, {"leo_freeflyer": {"debris_t": 42.0, "risk_pct": 40.0}},
                   [], [], 1860)
    assert ("critical", "Orbit alarm leo_freeflyer: debris is growing faster than it decays") in titles(al)
    # A decaying spike (leo_return after 1832) is not an alarm.
    h = hist_with(debris_by_tick=lambda t: 23.0 - 0.3 * (t - 1800))
    _, al = assess([st("compute-6"), st("compute-8f")], h, {"leo_freeflyer": {"debris_t": 5.0, "risk_pct": 20.0}},
                   [], [], 1860)
    assert not any(t.startswith("Orbit") for _, t in titles(al))


def test_collisions_at_node_are_counted():
    imp = [{"node_id": "leo_freeflyer", "kind": "orbital_collision", "tick": 1890},
           {"node_id": "leo_freeflyer", "kind": "debris_strike", "tick": 1895},
           {"node_id": "moon", "kind": "bolide_impact", "tick": 1895},
           {"node_id": "leo_freeflyer", "kind": "orbital_collision", "tick": 1700}]   # too old
    table, _ = assess([st("compute-6")], [], {"leo_freeflyer": {"debris_t": 100.0, "risk_pct": 100.0}}, imp, [], 1900)
    assert table[0]["collisions"] == 2


def test_repair_cover():
    nodes = {"leo_freeflyer": {"debris_t": 118.0, "risk_pct": 100.0}}
    # 21 stations relying on compute-6 alone, in a 100%-risk orbit: critical.
    fleet = [st("compute-6")] + [st(f"compute-x{i}") for i in range(20)]
    _, al = assess(fleet, [], nodes, [], [], 1840)
    assert ("critical", "Single repair station at leo_freeflyer: compute-6") in titles(al)
    # Clean orbit: still flagged, as a warning.
    _, al = assess(fleet, [], {"leo_freeflyer": {"debris_t": 0.1, "risk_pct": 0.1}}, [], [], 1840)
    assert ("warn", "Single repair station at leo_freeflyer: compute-6") in titles(al)
    # After compute-6 wrecked (tick 1873): no repairs possible.
    _, al = assess([st("compute-6", health=0.04), st("compute-2", health=0.5)], [], nodes, [], [], 1873)
    assert ("critical", "No repair station at leo_freeflyer") in titles(al)
    # Clean orbit, no wear: informational only (compute-4 at sel1_sentinel).
    _, al = assess([st("compute-4", node="sel1_sentinel", health=0.7)], [],
                   {"sel1_sentinel": {"debris_t": 0.02, "risk_pct": 0.2}}, [], [], 2227)
    assert titles(al) == [("info", "No repair station at sel1_sentinel (clean orbit, no wear now)")]
    # Tugs and probes are not stations; the 'f' suffix marks a fabricator (compute-32f).
    table, al = assess([st("compute-32a", node="eml4_shipyard"), st("compute-32f", node="eml4_shipyard"),
                        st("probe-12", node="llo_depot")], [],
                       {"eml4_shipyard": {"debris_t": 0.04, "risk_pct": 1.0}}, [], [], 2227)
    assert [r["node"] for r in table] == ["eml4_shipyard"]
    assert [r["label"] for r in table[0]["repairers"]] == ["compute-32f"]
    # Two repair stations: no cover alert. "fab" in the label also counts (Compute-Fab-1 kits).
    _, al = assess([st("compute-8f"), st("compute-fab-1"), st("compute-9a")], [], nodes, [], [], 1900)
    assert not any("repair station at" in t for _, t in titles(al))


def test_repair_station_battery_and_heat():
    nodes = {"leo_freeflyer": {"debris_t": 1.0, "risk_pct": 1.0}}
    _, al = assess([st("compute-6", kwh=FULL_REPAIR_KWH - 2), st("compute-8f")], [], nodes, [], [], 1852)
    assert any(lvl == "critical" and "compute-6 battery" in t for lvl, t in titles(al))
    _, al = assess([st("compute-6", kwh=60.0, left=25.0), st("compute-8f")], [], nodes, [], [], 1850)
    assert any(lvl == "warn" and "compute-6 battery low" in t for lvl, t in titles(al))
    _, al = assess([st("compute-6", temp=369.0), st("compute-8f")], [], nodes, [], [], 1872)  # tick 1872 reading
    assert ("warn", "compute-6 (repair station) bus 369 K") in titles(al)
    _, al = assess([st("compute-6", temp=385.0), st("compute-8f")], [], nodes, [], [], 1872)
    assert ("critical", "compute-6 (repair station) bus 385 K") in titles(al)
    # An ordinary station's battery is not a repair alarm.
    _, al = assess([st("compute-6"), st("compute-8f"), st("compute-2", kwh=3.0)], [], nodes, [], [], 1852)
    assert not any("battery" in t for _, t in titles(al))


def test_parts_countdown_from_recorded_stock():
    # 3 repairs per tick (the real rate before tick 1834), one of them below 65% health (avionics).
    reps = {t: [("compute-2", "leo_freeflyer", 0.7), ("compute-3", "leo_freeflyer", 0.7),
                ("compute-5a", "leo_freeflyer", 0.6)] for t in range(1801, 1861, 2)}
    h = hist_with(repairs=reps)
    fleet = [st("compute-6"), st("compute-8f")]
    nodes = {"leo_freeflyer": {"debris_t": 1.0, "risk_pct": 1.0}}
    stock = {"leo_freeflyer": {"tick": 1800, "parts_t": 60.0, "avionics_t": 5.0}}
    table, al = assess(fleet, h, nodes, [], [], 1860, stock)
    row = table[0]
    assert row["repairs_60"] == 90
    assert abs(row["parts_rate"] - 90 * 0.53 / 60) < 1e-9          # ~0.8 t/tick
    assert abs(row["parts_left_t"] - (60.0 - 90 * 0.53)) < 1e-9    # 12.3 t left -> ~15 ticks
    assert any(lvl == "critical" and t.startswith("leo_freeflyer parts run out") for lvl, t in titles(al))
    assert row["avionics_left_t"] < 0
    assert any(lvl == "critical" and t.startswith("leo_freeflyer avionics run out") for lvl, t in titles(al))
    # Plenty of stock: nothing.
    _, al = assess(fleet, h, nodes, [], [], 1860, {"leo_freeflyer": {"tick": 1800, "parts_t": 500.0}})
    assert not any("parts" in t for _, t in titles(al))


def test_refused_repair_receipt_is_critical():
    ev = [{"tick": 1850, "kind": "action_receipt", "ok": False,
           "text": "repair_assembly compute-2 refused: needs 0.31 t avionics at leo_freeflyer (0.04 t)"},
          {"tick": 1851, "kind": "action_receipt", "ok": True, "text": "robotic repair restored compute-3"}]
    _, al = assess([st("compute-6"), st("compute-8f"), st("compute-2")], [],
                   {"leo_freeflyer": {"debris_t": 1.0, "risk_pct": 1.0}}, [], ev, 1855)
    assert ("critical", "Repairs refused at leo_freeflyer: avionics") in titles(al)
    # Old refusals expire.
    _, al = assess([st("compute-6"), st("compute-8f")], [], {"leo_freeflyer": {}}, [], ev, 1950)
    assert not any("refused" in t for _, t in titles(al))


def test_analyze_puts_early_warnings_first():
    hist = [{"tick": t, "nev": 2e7, "cash": 1.9e7, "rev_compute": 1e6 + 40_000 * (t - 1830), "rev_beamed": 0.0,
             "dsn": 0.0, "assemblies": {"compute-6": {"health": 0.9, "node": "leo_freeflyer", "battery": 90 - (t - 1830)}},
             "debris": {"leo_freeflyer": 114.0}} for t in range(1830, 1851)]
    state = {"tick": 1850, "tick_s": 2.5, "history": hist, "rank": 1, "n_companies": 53,
             "company": {"net_economic_value": 2e7, "cash": 1.9e7, "credit_debt": 0.0},
             "pulse": {"assemblies": [{"label": "compute-6", "node_id": "leo_freeflyer", "health": 0.9,
                                       "bus_temp_k": 330.0, "battery_kwh": 70.0, "power_ratio": 1.0},
                                      {"label": "compute-2", "node_id": "leo_freeflyer", "health": 0.9,
                                       "bus_temp_k": 330.0, "battery_kwh": 90.0, "power_ratio": 1.0}]},
             "nodes": {"leo_freeflyer": {"debris_t": 114.0, "risk_pct": 100.0}},
             "impacts": [], "events": [], "board": []}
    out = analyze(state, now=datetime(2026, 12, 12, 12, 0), deadline=datetime(2026, 12, 12, 15, 0))
    assert out["early_warning"][0]["node"] == "leo_freeflyer"
    first = [r["title"] for r in out["recommendations"][:3]]
    assert "Orbit alarm leo_freeflyer: collision risk 100%" in first
    assert "Single repair station at leo_freeflyer: compute-6" in first
    # Battery falls 1 kWh/tick from history -> ~70 ticks left, shown on the repair station.
    rep = out["early_warning"][0]["repairers"][0]
    assert 60 < rep["battery_ticks_left"] < 80
