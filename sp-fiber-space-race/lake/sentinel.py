"""Sentinel: passive crisis forecasting over the terminal, no model calls.

Lesson from tick ~4982 (leo_return): the repair bot ran out of structural parts and avionics, repairs were refused
20-48 times a tick, stations wore down, 25 assemblies were lost and NEV fell $5.6M in 17 ticks, while the CEO (which
polls every ~10 minutes and had filtered repair receipts out of its own query) noticed nothing. The sentinel watches
for that class of problem in general, all the time:

  * failures    - any kind of refused order, grouped by its message with numbers stripped, against its own baseline
  * runway      - any stock a refusal says we are short of ("requires X t <thing> (have Y t)"): rate of shortfall
  * assets      - assemblies disappearing (finance.assemblies falls) beyond what scrap and repack receipts explain
  * nev         - NEV falling faster than its usual swings (robust z-score over 20-tick changes)
  * revenue     - beamed or compute revenue per tick falling against the trailing 100 ticks
  * wear        - maintenance and fault warnings per tick against their baseline
  * cash        - ticks to the cash floor on operating cash flow (capex shown separately), if before the match ends
  * debris      - orbital debris at nodes where we have assemblies (free catalog), and stations wearing fast together;
                  a critical finding triggers the automatic evacuation guard in lake/evac.py (EVAC_GUARD=0 turns it off)

Every finding is an `anomalies` row (open until it clears for CLEAR_TICKS), with a forecast of ticks until it becomes
a crisis where one exists. A new high or critical anomaly raises an alert and a ledger row, and is queued to wake the
Claude Code CEO at once (`POST /v1/ceo/wake`, polled by scripts/ceo-loop.sh). An anomaly that escalates to critical
reopens even if the CEO had acked it, and a critical one interrupts a running CEO cycle (ceo-loop.sh polls with
min_severity=critical during cycles). This is detection, not action, with one exception: the evacuation guard
(lake/evac.py), because a debris storm can wreck a node faster than any CEO cycle.
"""
from __future__ import annotations

import logging
import os
import re
import statistics
import threading
from typing import Callable

from lake import billing, evac
from lake.store import Store

log = logging.getLogger("sentinel")
EVERY_TICKS = int(os.environ.get("SENTINEL_EVERY_TICKS", "5"))
CLEAR_TICKS = int(os.environ.get("SENTINEL_CLEAR_TICKS", "20"))
MATCH_END_TICK = int(os.environ.get("MATCH_END_TICK", "10080"))
CASH_FLOOR_USD = float(os.environ.get("SENTINEL_CASH_FLOOR_USD", "10000000"))   # the gateway keeps cash above this
SEVERE = ("high", "critical")

SCHEMA = """
CREATE SEQUENCE IF NOT EXISTS anomaly_seq;
CREATE TABLE IF NOT EXISTS anomalies (
  id BIGINT PRIMARY KEY DEFAULT nextval('anomaly_seq'), signal VARCHAR, key VARCHAR, severity VARCHAR,
  value DOUBLE, baseline DOUBLE, forecast_ticks DOUBLE, message VARCHAR, status VARCHAR, first_tick BIGINT,
  last_tick BIGINT, woke_ceo BOOLEAN DEFAULT false, acked_by VARCHAR, note VARCHAR, updated_at TIMESTAMP DEFAULT now()
);
"""
SHORT = re.compile(r"requires ([\d.]+)t (\w+) \(have ([\d.]+)t\)")
AT_NODE = re.compile(r"at '([\w-]+)'")


def norm(summary: str) -> str:
    """Group refusals by kind: drop numbers and ids so 'requires 0.78t ... (have 0.03t)' variants collapse."""
    s = re.sub(r"\b(asm|kit|ord|p2p|bp)-\d+\b", r"\1-*", summary or "")
    return re.sub(r"\d+(\.\d+)?", "#", s)[:160]


def rank(sev: str) -> int:
    return ("info", "warning", "high", "critical").index(sev) if sev in ("info", "warning", "high", "critical") else 0


class Sentinel:
    def __init__(self, pub: Store, priv: Store, ledger: Callable[[int, str, str, str], None] | None = None,
                 gateway=None, fetch: Callable[[], dict] | None = None):
        self.pub, self.priv = pub, priv
        self.priv.cursor().execute(SCHEMA)
        self.stop = threading.Event()
        self.stats = {"runs": 0, "open": 0, "errors": 0, "last_tick": None, "debris_runs": 0}
        self.ledger = ledger                         # (tick, action, result, why) -> row in ledger/sentinel.md
        # Debris watch: `fetch` returns the free catalog (None = off, e.g. in tests). `gateway` is the CEO operator.
        self.watch = evac.DebrisWatch(priv, fetch, evac.Evac(priv, gateway, ledger)) if fetch else None

    # ---- queries ---------------------------------------------------------------------------------------------
    def q(self, store: Store, sql: str, params=None) -> list:
        try:
            return store.cursor().execute(sql, params or []).fetchall()
        except Exception as e:                       # a missing view must not stop the other checks
            log.debug("query failed: %r", e)
            return []

    # ---- checks: each returns [(signal, key, severity, value, baseline, forecast_ticks, message)] ---------------
    def failures(self, tick: int) -> list:
        rows = self.q(self.priv, "SELECT tick, summary FROM receipts WHERE NOT ok AND tick > ? AND tick <= ?", [tick - 200, tick])
        if not rows:
            return []
        recent, base = {}, {}
        for t, s in rows:
            k = norm(s)
            (recent if t > tick - 10 else base).setdefault(k, []).append(s)
        out = []
        for k, ss in recent.items():
            rate, prior = len(ss) / 10, len(base.get(k, [])) / 190
            if rate < 0.5 or rate < 3 * prior:
                continue
            sev = "critical" if rate >= 10 else "high" if rate >= 2 else "warning"
            out.append(("failures", k, sev, rate, prior, None,
                        f"{len(ss)} refusals in 10 ticks (baseline {prior:.2f}/tick): {ss[-1][:200]}"))
        return out

    def runway(self, tick: int) -> list:
        """Stocks a refusal says we are short of, by node and commodity."""
        rows = self.q(self.priv, "SELECT tick, summary FROM receipts WHERE NOT ok AND tick > ? AND summary LIKE '%requires%have%' AND tick <= ?",
                      [tick - 30, tick])
        short: dict = {}
        for t, s in rows:
            node = (AT_NODE.search(s) or [None, "?"])[1]
            for need, what, have in SHORT.findall(s):
                if float(have) < float(need):
                    short.setdefault((node, what), []).append((t, float(need), float(have)))
        out = []
        for (node, what), xs in short.items():
            n_recent = sum(1 for t, _, _ in xs if t > tick - 10)
            if n_recent < 3:
                continue
            gap = sum(need - have for t, need, have in xs if t > tick - 10)
            out.append(("runway", f"{node}:{what}", "critical" if n_recent >= 20 else "high", gap / 10, 0.0, 0.0,
                        f"{what} at {node} has run out: {n_recent} orders refused in 10 ticks, short ~{gap / 10:.1f} t per "
                        f"tick. Whatever depends on it (repairs, builds) is stalled now."))
        return out

    def assets(self, tick: int) -> list:
        rows = self.q(self.priv, "SELECT tick, assemblies FROM finance WHERE tick > ? AND tick <= ? AND assemblies IS NOT NULL ORDER BY tick",
                      [tick - 60, tick])
        if len(rows) < 3:
            return []
        peak = max(a for t, a in rows if t <= tick - 1)
        first = next(t for t, a in rows if a == peak)
        last, now = rows[-1]
        # Only what happened after the peak explains the fall. Scraps and repacks remove assemblies on purpose; builds and
        # kit deploys add them (a rocket built and scrapped a few ticks later must net to zero, not hide a real loss).
        c = self.q(self.priv, "SELECT count(*) FILTER (WHERE summary ILIKE 'scrapped %'), count(*) FILTER (WHERE summary ILIKE "
                              "'repacked %'), count(*) FILTER (WHERE summary ILIKE 'built %' OR summary ILIKE 'deployed kit %') "
                              "FROM receipts WHERE ok AND tick > ? AND tick <= ?", [first, last])
        scrapped, repacked, added = (int(x or 0) for x in (c[0] if c else (0, 0, 0)))
        lost = max(0, peak - now + added - scrapped - repacked)
        if lost < 3:
            return []
        rate = lost / max(1, last - first)
        return [("assets", "assemblies", "critical" if lost >= 10 else "high", lost, peak, now / rate,
                 f"{lost} assemblies lost since tick {first} ({peak} -> {now}; on purpose: {scrapped} scrapped, {repacked} "
                 f"repacked; {added} built or deployed). At this rate of true losses the fleet is gone in ~{now / rate:,.0f} ticks")]

    def nev(self, tick: int) -> list:
        rows = self.q(self.pub, "SELECT tick, net_economic_value FROM leaderboard WHERE company_id=? AND tick > ? AND tick <= ? ORDER BY tick",
                                [settings.OUR_COMPANY_ID, tick - 500, tick])
        if len(rows) < 12:
            return []
        ticks, vals = [r[0] for r in rows], [float(r[1]) for r in rows]
        changes = []
        for i in range(len(rows)):              # change over ~20 ticks ending at each sample
            j = next((j for j in range(i, -1, -1) if ticks[i] - ticks[j] >= 20), None)
            if j is not None:
                changes.append(vals[i] - vals[j])
        if len(changes) < 8:
            return []
        hist, last = changes[:-1], changes[-1]
        med = statistics.median(hist)
        mad = statistics.median(abs(c - med) for c in hist) or 1.0
        z = (last - med) / (1.4826 * mad)
        if z > -4 or last > -0.01 * vals[-1]:
            return []
        sev = "critical" if last < -0.05 * vals[-1] else "high"
        return [("nev", "nev", sev, last, med, None,
                 f"NEV fell ${-last:,.0f} over ~20 ticks (usual change ${med:+,.0f}, z={z:.1f}); now ${vals[-1]:,.0f}")]

    def revenue(self, tick: int) -> list:
        rows = self.q(self.priv, "SELECT tick, beamed_revenue_usd, compute_revenue_usd FROM finance WHERE tick > ? AND tick <= ? ORDER BY tick",
                      [tick - 120, tick])
        if len(rows) < 30:
            return []
        out = []
        for col, name in ((1, "beamed"), (2, "compute")):
            pts = [(r[0], float(r[col])) for r in rows if r[col] is not None]
            if len(pts) < 30:
                continue
            def rate(a, b):
                return (b[1] - a[1]) / max(1, b[0] - a[0])
            recent = rate(next(p for p in pts if p[0] >= tick - 15), pts[-1])
            base = rate(pts[0], next(p for p in reversed(pts) if p[0] <= tick - 15))
            if base > 1000 and recent < 0.75 * base:
                sev = "high" if recent < 0.5 * base else "warning"
                out.append(("revenue", name, sev, recent, base, None,
                            f"{name} revenue {recent:,.0f}/tick over the last 15 ticks against {base:,.0f}/tick before"))
        return out

    def wear(self, tick: int) -> list:
        rows = self.q(self.priv, "SELECT tick, category FROM events WHERE tick > ? AND tick <= ? AND severity IN ('warning','critical') "
                                 "AND category IN ('maintenance','subsystem_fault','impact')", [tick - 200, tick])
        out = []
        for cat in ("maintenance", "subsystem_fault", "impact"):
            recent = sum(1 for t, c in rows if c == cat and t > tick - 10) / 10
            base = sum(1 for t, c in rows if c == cat and t <= tick - 10) / 190
            if recent >= 1 and recent >= 4 * max(base, 0.05):
                out.append(("wear", cat, "high" if recent >= 5 else "warning", recent, base, None,
                            f"{recent:.1f} {cat} warnings per tick (baseline {base:.2f}); see events"))
        return out

    def cash(self, tick: int) -> list:
        """Runway on operating cash flow: cash change plus what builds, buys and kit packing cost (capex) in the window.

        Planned purchases are not a burn (tick 5485 woke the CEO for builds while income was ~$35k/tick). High only if
        operating cash flow is negative or cash is within 20% of the floor; a capex-driven fall is at most a warning."""
        rows = self.q(self.priv, "SELECT tick, cash FROM finance WHERE tick > ? AND tick <= ? AND cash IS NOT NULL ORDER BY tick", [tick - 100, tick])
        if len(rows) < 10:
            return []
        (t0, c0), (t1, c1) = rows[0], rows[-1]
        dt = max(1, t1 - t0)
        spent = self.q(self.priv, "SELECT sum(cost_usd) FROM receipts WHERE ok AND tick > ? AND tick <= ? AND cost_usd > 0 AND "
                                  "(summary ILIKE 'built %' OR summary ILIKE 'bought %' OR summary ILIKE 'packed payload kit%')", [t0, t1])
        capex = float(spent[0][0] or 0) if spent else 0.0
        op = (c1 - c0 + capex) / dt                              # operating cash flow per tick
        burn = (c0 - c1) / dt                                    # total fall per tick, capex included
        near_floor = c1 < 1.2 * CASH_FLOOR_USD
        detail = f"operating cash flow ${op:+,.0f}/tick, capex ${capex:,.0f} over {dt} ticks"
        if op < 0:
            left = max(0.0, c1 - CASH_FLOOR_USD) / -op
            if left <= MATCH_END_TICK - tick or near_floor:
                return [("cash", "cash", "critical" if left < 300 else "high", c1, op, left,
                         f"cash ${c1:,.0f}: {detail}; reaches the ${CASH_FLOOR_USD:,.0f} floor in ~{left:,.0f} ticks")]
        if near_floor:
            return [("cash", "cash", "high", c1, op, None, f"cash ${c1:,.0f} is within 20% of the ${CASH_FLOOR_USD:,.0f} floor; {detail}")]
        if burn > 0 and (c1 - CASH_FLOOR_USD) / burn <= MATCH_END_TICK - tick:
            left = max(0.0, c1 - CASH_FLOOR_USD) / burn
            return [("cash", "cash", "warning", c1, op, left,
                     f"cash ${c1:,.0f} falls ${burn:,.0f}/tick from spending, not operations: {detail}; at this spend rate "
                     f"the ${CASH_FLOOR_USD:,.0f} floor is ~{left:,.0f} ticks away")]
        return []

    def debris(self, tick: int) -> list:
        """Debris and fast group wear per node; a critical one runs the evacuation guard (lake/evac.py)."""
        return self.watch.check(tick) if self.watch else []

    CHECKS = ("failures", "runway", "assets", "nev", "revenue", "wear", "cash", "debris")

    # ---- bookkeeping -----------------------------------------------------------------------------------------
    def scan(self, tick: int) -> list:
        found = []
        for name in self.CHECKS:
            try:
                found += getattr(self, name)(tick)
            except Exception as e:
                self.stats["errors"] += 1
                log.warning("check %s failed: %r", name, e)
        self.record(tick, found)
        seen = {(f[0], f[1]) for f in found}
        for aid, signal, key, last in self.q(self.priv, "SELECT id, signal, key, last_tick FROM anomalies "
                                                        "WHERE status IN ('open','acked')"):
            if (signal, key) not in seen and tick - last >= CLEAR_TICKS:
                self.priv.write("UPDATE anomalies SET status='resolved', updated_at=now() WHERE id=?", [aid])
        self.stats.update(runs=self.stats["runs"] + 1, last_tick=tick,
                          open=self.priv.one("SELECT count(*) FROM anomalies WHERE status IN ('open','acked')"))
        return found

    def fast(self, tick: int) -> list:
        """The debris check alone, between full scans (a debris storm wrecks a node in ~14 ticks)."""
        try:
            found = self.debris(tick)
        except Exception as e:
            self.stats["errors"] += 1
            log.warning("debris check failed: %r", e)
            return []
        self.record(tick, found)
        self.stats["debris_runs"] += 1
        return found

    def record(self, tick: int, found: list) -> None:
        """One anomaly row per (signal, key). Escalation to high or critical wakes the CEO again, and escalation to
        critical reopens a row the CEO had acked: it is a new crisis, not the one being handled."""
        for signal, key, sev, value, base, fc, msg in found:
            row = self.priv.cursor().execute("SELECT id, severity FROM anomalies WHERE signal=? AND key=? "
                                             "AND status IN ('open','acked')", [signal, key]).fetchone()
            if row:
                worse = rank(sev) > rank(row[1])
                self.priv.write("UPDATE anomalies SET severity=?, value=?, baseline=?, forecast_ticks=?, message=?, last_tick=?, "
                                "woke_ceo = CASE WHEN ? THEN false ELSE woke_ceo END, "
                                "status = CASE WHEN ? THEN 'open' ELSE status END, updated_at=now() WHERE id=?",
                                [sev if worse else row[1], value, base, fc, msg[:1000], tick, worse and sev in SEVERE,
                                 worse and sev == "critical", row[0]])
                if worse and sev in SEVERE:
                    self.announce(tick, signal, key, sev, msg)
                continue
            self.priv.write("INSERT INTO anomalies(signal, key, severity, value, baseline, forecast_ticks, message, status, "
                            "first_tick, last_tick) VALUES (?,?,?,?,?,?,?,'open',?,?)",
                            [signal, key, sev, value, base, fc, msg[:1000], tick, tick])
            if sev in SEVERE:
                self.announce(tick, signal, key, sev, msg)

    def announce(self, tick: int, signal: str, key: str, sev: str, msg: str) -> None:
        billing.alert(self.priv, "anomaly", None, f"{sev.upper()} {signal}/{key}: {msg}", tick=tick, ref=f"{signal}:{key}:{sev}:{tick // 50}")
        if self.ledger:
            try:
                self.ledger(tick, f"ANOMALY {sev.upper()}: {signal}/{key}", msg[:380], "sentinel (passive crisis watch); CEO woken")
            except Exception as e:
                log.warning("sentinel ledger row failed: %r", e)

    # ---- the CEO's wake-up -----------------------------------------------------------------------------------
    def wake(self, min_severity: str = "high") -> list[dict]:
        """Severe open anomalies the CEO has not been woken for; marks them as sent. scripts/ceo-loop.sh polls with
        min_severity='critical' while a cycle runs (a new critical one interrupts it) and 'high' between cycles."""
        sevs = ("critical",) if min_severity == "critical" else SEVERE
        rows = self.q(self.priv, "SELECT id, signal, key, severity, message, forecast_ticks, first_tick FROM anomalies "
                                 f"WHERE status='open' AND NOT woke_ceo AND severity IN ({','.join('?' * len(sevs))}) ORDER BY id",
                      list(sevs))
        if rows:
            self.priv.write(f"UPDATE anomalies SET woke_ceo=true WHERE id IN ({','.join('?' * len(rows))})", [r[0] for r in rows])
        return [{"id": r[0], "signal": r[1], "key": r[2], "severity": r[3], "message": r[4], "forecast_ticks": r[5],
                 "since_tick": r[6]} for r in rows]

    def list(self, status: str = "open") -> list[dict]:
        rows = self.q(self.priv, "SELECT id, signal, key, severity, value, baseline, forecast_ticks, message, status, first_tick, "
                                 "last_tick, acked_by, note FROM anomalies WHERE ? = 'all' OR status = ? OR (? = 'open' AND status='acked') "
                                 "ORDER BY id DESC LIMIT 100", [status, status, status])
        cols = ("id", "signal", "key", "severity", "value", "baseline", "forecast_ticks", "message", "status", "first_tick",
                "last_tick", "acked_by", "note")
        return [dict(zip(cols, r)) for r in rows]

    def ack(self, aid: int, who: str, note: str) -> bool:
        if not self.priv.one("SELECT 1 FROM anomalies WHERE id=?", [aid]):
            return False
        self.priv.write("UPDATE anomalies SET status='acked', acked_by=?, note=?, updated_at=now() WHERE id=?", [who[:60], note[:1000], aid])
        return True

    def run(self, period_s: float = 5.0) -> None:
        log.info("sentinel up: scan every %s ticks", EVERY_TICKS)
        last = None
        while not self.stop.wait(period_s):
            try:
                tick = self.pub.one("SELECT max(tick) FROM ticks")
                if tick is None:
                    continue
                if last is not None and tick - last < EVERY_TICKS:
                    if self.watch:                   # debris between full scans; its catalog cache paces the fetches
                        self.fast(int(tick))
                    continue
                last = tick
                self.scan(int(tick))
            except Exception as e:
                self.stats["errors"] += 1
                log.warning("sentinel scan failed: %r", e)
