"""Replays the tick ~4982 leo_return incident: repairs refused for parts, assemblies lost, NEV falling."""
import duckdb

from lake.sentinel import Sentinel, norm
from lake.store import open_private, open_public


def incident(tmp_path):
    pub, priv = open_public(tmp_path / "l.duckdb"), open_private(tmp_path / "p.duckdb")
    sim = duckdb.connect()
    sim.execute("CREATE TABLE receipts(tick BIGINT, ok BOOLEAN, summary VARCHAR, cost_usd DOUBLE)")
    sim.execute("CREATE TABLE finance(tick BIGINT, cash DOUBLE, beamed_revenue_usd DOUBLE, compute_revenue_usd DOUBLE, assemblies BIGINT)")
    sim.execute("CREATE TABLE events(tick BIGINT, severity VARCHAR, category VARCHAR, message VARCHAR)")
    sim.execute("CREATE TABLE leaderboard(tick BIGINT, company_id VARCHAR, net_economic_value DOUBLE)")
    beam = 0.0
    for t in range(4600, 5031):
        healthy = t < 4990
        sim.execute("INSERT INTO receipts(tick, ok, summary) VALUES (?, true, 'robotic repair restored asm-1 to 100% (+9%, 5.2 kWh, 0.43t parts)')", [t])
        if not healthy:
            for i in range(30):
                sim.execute("INSERT INTO receipts(tick, ok, summary) VALUES (?, false, ?)", [t, f"off-Earth robotic repair at 'leo_return' requires "
                                                                          f"0.{70 + i % 9}t structural_parts (have 0.0{i % 9}t)"])
            sim.execute("INSERT INTO events VALUES (?, 'warning', 'maintenance', 'beam-1 degraded below 40% health')", [t])
        beam += 30_000 if healthy else 12_000
        n = 229 if t < 5000 else 229 - (t - 5000)
        sim.execute("INSERT INTO finance VALUES (?, ?, ?, 0, ?)", [t, 40e6 + (t - 4600) * 100, beam, n])
        nev = 60e6 + (t - 4600) * 10_000 + (t % 7) * 20_000 if t < 5005 else 64e6 - (t - 5005) * 300_000
        sim.execute("INSERT INTO leaderboard VALUES (?, 'co-36927', ?)", [t, nev])
    pub.write("INSERT INTO ticks(tick) VALUES (5030)")
    rows = []
    s = Sentinel(pub, priv, ledger=lambda *a: rows.append(a))
    s.q = lambda store, sql, params=None: (store.cursor() if "anomalies" in sql else sim).execute(sql, params or []).fetchall()
    return s, rows


def test_sentinel_catches_the_leo_return_incident_and_wakes_the_ceo(tmp_path):
    s, rows = incident(tmp_path)
    found = s.scan(5030)
    signals = {(f[0], f[2]) for f in found}
    assert ("runway", "critical") in signals                 # structural parts ran out at leo_return
    assert any(f[0] == "failures" and f[2] == "critical" for f in found)
    assert ("assets", "critical") in signals                 # 30 assemblies lost
    assert any(f[0] == "nev" for f in found)
    assert any(f[0] == "revenue" and f[1] == "beamed" for f in found)
    assert any(f[0] == "wear" for f in found)
    assert any("structural_parts" in f[1] for f in found if f[0] == "runway")
    woke = s.wake()
    assert woke and all(w["severity"] in ("high", "critical") for w in woke)
    assert s.wake() == []                                    # each anomaly wakes the CEO once
    assert rows and rows[0][1].startswith("ANOMALY")         # and is in the ledger
    n = len(s.list())
    s.scan(5031)                                             # still going: updated, not duplicated
    assert len(s.list()) == n
    assert s.ack(woke[0]["id"], "ceo", "supply rocket ordered")
    assert s.list("acked")[0]["note"] == "supply rocket ordered"


def test_quiet_fleet_raises_nothing(tmp_path):
    s, _ = incident(tmp_path)
    assert s.scan(4980) == []


def fleet(tmp_path, real_losses):
    """Tick ~5370: ken-scout repacks a station, builds and scraps a tanker rocket, scraps 30 stations on purpose, and
    `real_losses` assemblies die with no receipt."""
    pub, priv = open_public(tmp_path / "l.duckdb"), open_private(tmp_path / "p.duckdb")
    sim = duckdb.connect()
    sim.execute("CREATE TABLE receipts(tick BIGINT, ok BOOLEAN, summary VARCHAR)")
    sim.execute("CREATE TABLE finance(tick BIGINT, assemblies BIGINT)")

    def receipt(t, s):
        sim.execute("INSERT INTO receipts VALUES (?, true, ?)", [t, s])
    n = 76
    for t in range(5300, 5400):
        if t == 5310:                                        # before the window's peak: must not offset later losses
            receipt(t, "scrapped 'heavy-190' (asm-1) at leo_return -> +33.5t metals"); n -= 1; n += 1
        if t == 5340:
            receipt(t, "repacked 'beam-10' (asm-40849) into kit kit-45140 (7.8t) at leo_return"); n -= 1
        if t == 5350:
            receipt(t, "built 'heavy-197' (asm-45169) at earth_uchinoura for $289599"); n += 1
        if t == 5355:
            receipt(t, "scrapped 'heavy-197' (asm-45169) at leo_return -> +33.5t metals, +22.3t structural_parts"); n -= 1
        if 5360 <= t < 5360 + real_losses:
            n -= 1
        if t == 5372:
            for i in range(30):
                receipt(t, f"scrapped 'beam-{i}' (asm-{i}) at leo_return -> +1t metals")
            n -= 30
        sim.execute("INSERT INTO finance VALUES (?, ?)", [t, n])
    s = Sentinel(pub, priv)
    s.q = lambda store, sql, params=None: (store.cursor() if "anomalies" in sql else sim).execute(sql, params or []).fetchall()
    return s


def test_deliberate_scraps_repacks_and_short_lived_rockets_are_not_losses(tmp_path):
    assert fleet(tmp_path, 0).assets(5380) == []
    assert fleet(tmp_path / "b", 2).assets(5380) == []      # under the threshold of 3


def test_true_losses_are_counted_apart_from_scraps_and_repacks(tmp_path):
    (sig, key, sev, value, peak, forecast, msg), = fleet(tmp_path, 5).assets(5380)
    assert (sig, value, sev, peak) == ("assets", 5, "high", 76)
    assert "5 assemblies lost since tick 5321" in msg
    assert "31 scrapped, 1 repacked; 1 built or deployed" in msg
    assert forecast == 40 / (5 / (5380 - 5321))             # fleet of 40 at 5 true losses per 59 ticks, not 36 per 59


def quiet(tmp_path, cash, assemblies, receipts):
    """A fleet with only the given finance series and ok receipts [(tick, summary, cost)]."""
    d = tmp_path / f"q{len(list(tmp_path.iterdir()))}"
    d.mkdir()
    pub, priv = open_public(d / "l.duckdb"), open_private(d / "p.duckdb")
    sim = duckdb.connect()
    sim.execute("CREATE TABLE receipts(tick BIGINT, ok BOOLEAN, summary VARCHAR, cost_usd DOUBLE)")
    sim.execute("CREATE TABLE finance(tick BIGINT, cash DOUBLE, beamed_revenue_usd DOUBLE, compute_revenue_usd DOUBLE, assemblies BIGINT)")
    for t in range(5300, 5501):
        sim.execute("INSERT INTO finance VALUES (?, ?, 0, 0, ?)", [t, cash(t), assemblies(t)])
        sim.execute("INSERT INTO receipts VALUES (?, true, 'transferred 1.0 kWh', NULL)", [t])
    for t, summary, cost in receipts:
        sim.execute("INSERT INTO receipts VALUES (?, true, ?, ?)", [t, summary, cost])
    s = Sentinel(pub, priv)
    s.q = lambda store, sql, params=None: sim.execute(sql, params or []).fetchall()
    return s


def test_capex_is_not_burn(tmp_path):
    # tick 5485 false alarm: cash 39.5M -> 35.6M on builds and buys while operations earned ~35k/tick
    buys = [(t, "built 'heavy-1' (asm-1) at earth_uchinoura for $1,000,000", 1_000_000.0) for t in (5390, 5400, 5410)]
    buys += [(5412, "packed payload kit 'kit-1a' (kit-1, blueprint Compute)", 400_000.0),
             (5414, "bought 10.0t lox at earth_uchinoura for $2,000 ($200/t)", 2_000_000.0)]
    s = quiet(tmp_path, lambda t: 39.5e6 + 35_000 * (t - 5385) - sum(c for bt, _, c in buys if bt <= t), lambda t: 70, buys)
    found = s.cash(5485)
    assert all(f[2] not in ("high", "critical") for f in found)
    if found:
        assert "capex $5,400,000" in found[0][6] and abs(found[0][4] - 35_000) < 1
    # real operating burn still raises high
    s = quiet(tmp_path, lambda t: 30e6 - 20_000 * (t - 5300), lambda t: 70, [])
    (f,) = s.cash(5485)
    assert f[2] == "high" and f[4] < 0
    # near the floor raises high even with positive operations
    s = quiet(tmp_path, lambda t: 11e6 + 1_000 * (t - 5300), lambda t: 70, [])
    (f,) = s.cash(5485)
    assert f[2] == "high" and "within 20%" in f[6]


def test_refusals_group_without_numbers():
    assert norm("requires 0.78t structural_parts (have 0.03t) asm-41910") == norm("requires 1.40t structural_parts (have 140.93t) asm-1")
