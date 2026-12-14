"""Debris watch and automatic evacuation guard (lake/evac.py via lake/sentinel.py). Fake catalog, pulses and game.

Replays the geo_ring storm (ticks 6447-6485): stations losing ~3% health per tick while repairs are refused."""
import json
from types import SimpleNamespace as NS

import pytest

from agents import operator as op
from lake import evac, settings
from lake.sentinel import Sentinel
from lake.store import open_private, open_public


class FakeGame:
    def __init__(self):
        self.sent = []

    def actions(self, actions, idempotency_key=None):
        self.sent.append((idempotency_key, actions))
        return {"ok": True, "queued": len(actions)}


def station(i, h, node="geo_ring", label=None, **kw):
    return dict({"assembly_id": f"asm-{100 + i}", "label": label or f"beam-{i}", "node_id": node, "health": h,
                 "in_transit": False}, **kw)


class World:
    def __init__(self, tmp_path, monkeypatch, live=True):
        monkeypatch.delenv("CEO_GITHUB_TOKEN", raising=False)
        monkeypatch.setattr(settings, "DEBRIS_FETCH_MIN_S", 0.0)        # every check sees the current fake catalog
        self.pub, self.priv = open_public(tmp_path / "l.duckdb"), open_private(tmp_path / "p.duckdb")
        self.pub.write("INSERT INTO ticks(tick) VALUES (6440)")
        self.game = FakeGame()
        self.gw = op.Operator(self.pub, self.priv, game=self.game, llm=NS())   # the real gateway code path
        self.gw.set_live(live)
        self.rows = []
        self.debris = {"geo_ring": 0.5, "leo_return": 0.5}
        self.fetches = 0
        self.seq = 0
        self.s = Sentinel(self.pub, self.priv, ledger=lambda *a: self.rows.append(a), gateway=self.gw, fetch=self.catalog)

    def catalog(self):
        self.fetches += 1
        return {"tick": self.tick, "nodes": [{"id": n, "orbital_debris_t": d, "collision_risk_pct": min(100, d)}
                                             for n, d in self.debris.items()]}

    def pulse(self, tick, assemblies):
        self.tick, self.seq = tick, self.seq + 1
        self.priv.write("INSERT INTO company_packets(stream_epoch, seq, tick, kind, data) VALUES (1, ?, ?, 'telemetry_pulse', ?)",
                        [self.seq, tick, json.dumps({"assemblies": assemblies})])

    def fleet(self, tick, drop):
        """Six beam stations wearing `drop` per tick from 0.95 at tick 6447, plus things the guard must leave alone."""
        h = round(0.95 - drop * (tick - 6447), 3)
        return [station(i, h) for i in range(6)] + [
            station(10, 0.45 + 0.0 * tick),                                      # below the repack margin
            station(11, h, in_transit=True),                                     # on its way somewhere
            station(12, h, label="heavy-517"),                                   # a rocket, not a station
            station(13, 0.9, node="eml4_shipyard", label="compute-1"),           # another node, healthy
        ]

    def orders(self):
        return [a for _, batch in self.game.sent for a in batch]


def test_group_wear_triggers_evacuation_through_the_gateway(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    for t in range(6447, 6450):
        w.pulse(t, w.fleet(t, 0.03))
        w.s.fast(t)
        assert w.game.sent == []                                  # 2 drops so far: not yet 3 pulses in a row
    w.pulse(6450, w.fleet(6450, 0.03))
    found = w.s.fast(6450)
    assert any(f[0] == "debris" and f[1] == "geo_ring" and f[2] == "critical" for f in found)
    assert any(f[0] == "evac" and f[2] == "critical" for f in found)
    orders = w.orders()
    packed = [a["assembly_id"] for a in orders if a["kind"] == "repack_assembly"]
    assert sorted(packed) == [f"asm-{100 + i}" for i in range(6)]
    assert all(len(batch) <= 8 for _, batch in w.game.sent) and len(w.game.sent) == 2
    assert len({k for k, _ in w.game.sent}) == 2                  # distinct idempotency keys, same second
    for a in packed:                                              # policy off first, then repack, never scrap
        i = orders.index({"kind": "repack_assembly", "assembly_id": a})
        assert orders[i - 1] == {"kind": "set_policy", "assembly_id": a, "enabled": False}
    assert not any(a["kind"] == "scrap_assembly" for a in orders)
    for skipped in ("asm-110", "asm-111", "asm-112", "asm-113"):  # low health, in transit, rocket, other node
        assert skipped not in packed
    acts = w.priv.cursor().execute("SELECT bucket, strategy, est_cost_usd, status FROM operator_actions").fetchall()
    assert acts == [("ops", "auto-evac", 0.0, "sent")] * 2
    assert len([r for r in w.rows if r[1].startswith("AUTO-EVAC")]) == 1   # one row in ledger/sentinel.md
    woke = w.s.wake("critical")
    assert any(x["signal"] == "evac" for x in woke)
    assert w.priv.one("SELECT count(*) FROM alerts WHERE ref LIKE 'evac:geo_ring:%'") == 1


def test_no_double_orders(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    for t in range(6447, 6451):
        w.pulse(t, w.fleet(t, 0.03))
    w.s.fast(6450)
    n = len(w.game.sent)
    for t in range(6451, 6454):                                   # still critical on later scans
        w.pulse(t, w.fleet(t, 0.03))
        w.s.fast(t)
        w.s.scan(t)
    assert len(w.game.sent) == n
    assert len([r for r in w.rows if r[1].startswith("AUTO-EVAC")]) == 1


def test_a_single_noisy_pulse_does_not_trigger(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    hs = [0.95, 0.85, 0.85, 0.85, 0.84]                          # one big drop, then steady
    for t, h in zip(range(6447, 6452), hs):
        w.pulse(t, [station(i, h) for i in range(6)])
        found = w.s.fast(t)
        assert not any(f[2] == "critical" for f in found)
    assert w.game.sent == []


def test_slow_wear_that_repairs_keep_up_with_does_not_trigger(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    for t, h in zip(range(6440, 6447), [0.97, 0.95, 0.94, 0.92, 0.91, 0.89, 0.98]):   # the real ticks before the storm
        w.pulse(t, [station(i, h) for i in range(35)])
        w.s.fast(t)
    assert w.game.sent == []


def test_health_below_margin_is_skipped(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.debris["geo_ring"] = 136.0                                  # debris alone is critical
    w.pulse(6460, [station(0, 0.53), station(1, 0.52), station(2, 0.51), station(3, 0.30)])
    w.s.fast(6460)
    packed = [a["assembly_id"] for a in w.orders() if a["kind"] == "repack_assembly"]
    assert packed == ["asm-101", "asm-100"]                       # lowest healthy first; 0.51 and 0.30 left alone
    msg = w.priv.one("SELECT message FROM anomalies WHERE signal='evac'")
    assert "health below 52%" in msg and "beam-2" in msg and "beam-3" in msg


def test_guard_off(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "EVAC_GUARD", False)
    for t in range(6447, 6451):
        w.pulse(t, w.fleet(t, 0.03))
        found = w.s.fast(t)
    assert w.game.sent == []
    assert any(f[0] == "debris" and f[2] == "critical" and "EVAC_GUARD=0" in f[6] for f in found)
    assert w.s.wake()                                             # the CEO is still woken


def test_gateway_switched_off_sends_nothing(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, live=False)
    w.debris["geo_ring"] = 90.0
    w.pulse(6460, [station(i, 0.9) for i in range(4)])
    found = w.s.fast(6460)
    assert w.game.sent == [] and "switched off" in found[0][6]


def test_debris_levels(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    fleet = [station(0, 0.95), station(1, 0.95, node="leo_return")]
    sev = {}
    for t, (geo, leo) in enumerate([(0.5, 2.0), (15.0, 5.0), (25.0, 5.0)], start=6400):
        w.debris.update(geo_ring=geo, leo_return=leo)
        w.pulse(t, fleet)
        sev[t] = {f[1]: f[2] for f in w.s.fast(t) if f[0] == "debris"}
    assert sev[6400] == {}
    assert sev[6401] == {"geo_ring": "warning", "leo_return": "warning"}   # 15 t; 2 -> 5 t doubled within 50 ticks
    assert sev[6402]["geo_ring"] == "high"
    assert w.game.sent == []                                      # below critical: watch, do not act
    w.debris.update(geo_ring=41.0)
    w.pulse(6403, fleet)
    held = w.s.fast(6403)
    assert w.game.sent == []                                      # 41 t with no wear: critical, wakes the CEO, packs nothing
    assert any(f[0] == "debris" and f[2] == "critical" and "holding" in f[6] for f in held)
    w.debris.update(geo_ring=81.0)
    w.pulse(6404, fleet)
    w.s.fast(6404)
    assert [a["assembly_id"] for a in w.orders() if a["kind"] == "repack_assembly"] == ["asm-100"]   # only geo_ring


def test_catalog_is_cached():
    calls = []
    clock = [0.0]
    watch = evac.DebrisWatch.__new__(evac.DebrisWatch)
    watch.fetch, watch.clock, watch.cache, watch.cache_at, watch.fetches = (lambda: calls.append(1) or {"nodes": []}), \
        (lambda: clock[0]), None, float("-inf"), 0
    watch.catalog()
    watch.catalog()
    assert len(calls) == 1
    clock[0] += settings.DEBRIS_FETCH_MIN_S
    watch.catalog()
    assert len(calls) == 2


def test_escalation_to_critical_wakes_the_ceo_even_if_acked(tmp_path):
    pub, priv = open_public(tmp_path / "l.duckdb"), open_private(tmp_path / "p.duckdb")
    s = Sentinel(pub, priv)
    s.record(100, [("debris", "leo_return", "high", 25.0, None, None, "25 t")])
    first = s.wake()
    assert [x["severity"] for x in first] == ["high"]
    assert s.ack(first[0]["id"], "ceo", "watching")
    s.record(101, [("debris", "leo_return", "high", 26.0, None, None, "26 t")])
    assert s.wake() == []                                         # same level, being handled: no new wake
    s.record(110, [("debris", "leo_return", "critical", 45.0, None, None, "45 t")])
    assert s.wake("critical")[0]["severity"] == "critical"        # escalation reopens it
    s.record(111, [("revenue", "beamed", "high", 1, 2, None, "x")])
    assert s.wake("critical") == []                               # in-cycle polls only take critical ones
    assert [x["signal"] for x in s.wake()] == ["revenue"]
