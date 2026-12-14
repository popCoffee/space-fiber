"""Debris watch and automatic evacuation guard. Plain code, no model calls; the sentinel calls it every scan.

Why (geo_ring, ticks 6447-6485): orbital debris at the node went from under 1 t to 136 t, all 35 of our beam stations
lost ~3% health per tick, repairs were refused (no structural_parts) and by tick 6467 none was above 50%, the minimum
for repack_assembly. We lost 34 stations (~$3.5M, ~$26k/tick of revenue). The window was 14 ticks (35 s): too short
for a human or a CEO cycle. So:

  (A) debris signal, per node where the latest telemetry_pulse shows our assemblies, from the free catalog
      (GET /v1/catalog, nodes[].orbital_debris_t and collision_risk_pct; one cached fetch per scan):
        warning  > DEBRIS_WARN_T (10 t), or debris doubled within DEBRIS_DOUBLING_TICKS (50) ticks
        high     > DEBRIS_HIGH_T (20 t)
        critical > DEBRIS_CRITICAL_T (40 t), or WEAR_STATIONS (3)+ of our stations at the node each lost
                 >= WEAR_DROP_PER_TICK (1.5%) health per tick for WEAR_PULSES (3) pulses in a row
  (B) evacuation guard (EVAC_GUARD=0 turns it off): on critical at a node, every non-rocket station of ours there with
      health >= EVAC_MIN_HEALTH (0.52), not in transit and not already ordered, gets set_policy enabled=false then
      repack_assembly, through the CEO gateway (agents/operator.py: bucket ops, strategy auto-evac, est $0, at most 8
      actions per batch). Once per assembly (table evac_orders). Never scraps. Respects the gateway's off switch.
      One row in ledger/sentinel.md, an alert, and a critical `evac` anomaly that wakes the CEO.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Callable

import httpx

from lake import billing, settings
from lake.store import Store

log = logging.getLogger("evac")

SCHEMA = """
CREATE TABLE IF NOT EXISTS debris_samples (tick BIGINT, node_id VARCHAR, debris_t DOUBLE, risk_pct DOUBLE);
CREATE TABLE IF NOT EXISTS evac_orders (
  assembly_id VARCHAR PRIMARY KEY, tick BIGINT, node_id VARCHAR, label VARCHAR, health DOUBLE, status VARCHAR,
  detail VARCHAR, tries INTEGER DEFAULT 1, updated_at TIMESTAMP DEFAULT now()
);
"""
ASM = re.compile(r"\basm-\d+\b")
EPS = 1e-6


def http_catalog() -> dict:
    """The free public catalog (no token, so no draw on the team's rate limit)."""
    r = httpx.get(f"{settings.API_URL}/v1/catalog", timeout=10.0)
    r.raise_for_status()
    return r.json()


def pulses(priv: Store, n: int) -> list[tuple[int, list[dict]]]:
    """The latest n telemetry pulses (one per tick, newest last) as (tick, assemblies)."""
    rows = priv.cursor().execute("SELECT tick, data FROM company_packets WHERE kind='telemetry_pulse' "
                                 "ORDER BY seq DESC LIMIT ?", [max(4 * n, 20)]).fetchall()
    by_tick: dict[int, list[dict]] = {}
    for tick, data in rows:                          # newest first: the first pulse seen for a tick wins
        if tick is None or tick in by_tick:
            continue
        d = json.loads(data) if isinstance(data, str) else (data or {})
        by_tick[int(tick)] = [a for a in d.get("assemblies") or [] if isinstance(a, dict)]
    return sorted(by_tick.items())[-n:]


def is_station(a: dict) -> bool:
    node = str(a.get("node_id") or "")
    return bool(a.get("assembly_id")) and not node.startswith("earth") and not re.match(
        settings.EVAC_SKIP_LABELS, str(a.get("label") or ""), re.I)


def wearing(series: list[tuple[int, list[dict]]]) -> dict[str, list[str]]:
    """Per node, the stations that lost >= WEAR_DROP_PER_TICK per tick in each of the last WEAR_PULSES pulses."""
    k = settings.WEAR_PULSES
    if len(series) < k + 1:
        return {}
    window = series[-(k + 1):]
    hist: dict[str, list[tuple[int, float]]] = {}
    for tick, assemblies in window:
        for a in assemblies:
            if isinstance(a.get("health"), (int, float)):
                hist.setdefault(a["assembly_id"], []).append((tick, float(a["health"])))
    out: dict[str, list[str]] = {}
    for a in window[-1][1]:
        if not is_station(a) or a.get("in_transit"):
            continue
        h = hist.get(a["assembly_id"], [])
        if len(h) != k + 1:
            continue
        drops = [(h[i - 1][1] - h[i][1]) / max(1, h[i][0] - h[i - 1][0]) for i in range(1, len(h))]
        if all(d >= settings.WEAR_DROP_PER_TICK - EPS for d in drops):
            out.setdefault(a["node_id"], []).append(a.get("label") or a["assembly_id"])
    return {n: ids for n, ids in out.items() if len(ids) >= settings.WEAR_STATIONS}


class Evac:
    """Packs our stations at a node into kits through the CEO gateway. Never scraps."""

    def __init__(self, priv: Store, gateway=None, ledger: Callable[[int, str, str, str], None] | None = None):
        self.priv, self.gateway, self.ledger = priv, gateway, ledger
        priv.cursor().execute(SCHEMA)

    def ordered(self, tick: int) -> set:
        """Assemblies with a repack or scrap already sent or done (gateway orders, receipts, our own table)."""
        ids = {r[0] for r in self.priv.cursor().execute(
            "SELECT assembly_id FROM evac_orders WHERE status <> 'rejected' OR tries >= 2").fetchall()}
        try:
            for (acts,) in self.priv.cursor().execute("SELECT actions FROM operator_actions WHERE status='sent' AND tick > ?",
                                                      [tick - 500]).fetchall():
                for a in json.loads(acts) if isinstance(acts, str) else acts or []:
                    if isinstance(a, dict) and a.get("kind") in ("repack_assembly", "scrap_assembly"):
                        ids.add(str(a.get("assembly_id")))
        except Exception as e:                       # no gateway table in this store
            log.debug("operator_actions unavailable: %r", e)
        try:
            for (s,) in self.priv.cursor().execute("SELECT summary FROM receipts WHERE ok AND tick > ? AND "
                                                   "(summary ILIKE 'repacked %' OR summary ILIKE 'scrapped %')", [tick - 500]).fetchall():
                ids.update(ASM.findall(s or ""))
        except Exception as e:
            log.debug("receipts unavailable: %r", e)
        return ids

    def guard(self, tick: int, node: str, reason: str, assemblies: list[dict]) -> dict:
        """Evacuate `node`. Returns {"packed": [...], "skipped": {...}, "result": str, "sent": bool}."""
        out: dict[str, Any] = {"packed": [], "skipped": {}, "result": "", "sent": False}
        if not settings.EVAC_GUARD:
            out["result"] = "evacuation guard is off (EVAC_GUARD=0); nothing sent"
            return out
        if self.gateway is None:
            out["result"] = "no order gateway in this container (CEO_OPERATOR=1); nothing sent"
            return out
        if not self.gateway.live():
            out["result"] = "orders are switched off (POST /v1/ceo {\"live\": true}); nothing sent"
            return out
        done, todo = self.ordered(tick), []
        for a in assemblies:
            if a.get("node_id") != node or not is_station(a):
                continue
            name, h = a.get("label") or a["assembly_id"], a.get("health")
            why = ("in transit" if a.get("in_transit") else "already ordered" if a["assembly_id"] in done else
                   f"health below {settings.EVAC_MIN_HEALTH:.0%}" if not isinstance(h, (int, float)) or h < settings.EVAC_MIN_HEALTH
                   else None)
            if why:
                out["skipped"].setdefault(why, []).append(name)
            else:
                todo.append(a)
        todo.sort(key=lambda a: a["health"])          # closest to the 50% repack minimum first
        per = max(1, settings.EVAC_BATCH_ACTIONS // 2)
        results = []
        for i in range(0, len(todo), per):
            batch = todo[i:i + per]
            orders = [o for a in batch for o in ({"kind": "set_policy", "assembly_id": a["assembly_id"], "enabled": False},
                                                 {"kind": "repack_assembly", "assembly_id": a["assembly_id"]})]
            for a in batch:                          # claim first: a crash mid-send must not order it twice
                self.priv.write("INSERT INTO evac_orders(assembly_id, tick, node_id, label, health, status, detail, tries) "
                                "VALUES (?,?,?,?,?,'sending','',1) ON CONFLICT (assembly_id) DO UPDATE SET "
                                "tries = evac_orders.tries + 1, status='sending', tick=excluded.tick, updated_at=now()",
                                [a["assembly_id"], tick, node, a.get("label"), a["health"]])
            try:
                res = str(self.gateway.send(tick, orders, f"[sentinel auto-evac] {reason}",
                                            "stations packed into kits before they fall below the 50% repack minimum",
                                            set(), "ops", 0.0, settings.EVAC_STRATEGY, log=False))
            except Exception as e:
                res = f"error: {e!r}"
            ok = not res.startswith("error") and not res.startswith("rejected")
            for a in batch:
                self.priv.write("UPDATE evac_orders SET status=?, detail=?, updated_at=now() WHERE assembly_id=?",
                                ["sent" if ok else "rejected", res[:500], a["assembly_id"]])
            if ok:
                out["packed"] += [a.get("label") or a["assembly_id"] for a in batch]
            results.append(res[:120])
        out["sent"] = bool(out["packed"])
        skipped = "; ".join(f"{k}: {', '.join(v)}" for k, v in out["skipped"].items())
        out["result"] = (f"packing {len(out['packed'])} at {node}: {', '.join(out['packed']) or 'none'}"
                         + (f". Skipped {skipped}" if skipped else "")
                         + (f". Gateway: {' | '.join(results)}" if results else ""))
        if todo:
            msg = f"AUTO-EVAC {node}: set_policy enabled=false + repack_assembly"
            billing.alert(self.priv, "anomaly", None, f"CRITICAL {msg}: {out['result']}"[:900], tick=tick, ref=f"evac:{node}:{tick}")
            for write, path in ((self.ledger, None), (getattr(self.gateway, "ledger", None), "ledger/ceo-operator.md")):
                if not write:
                    continue
                try:
                    if path:
                        write(tick, f"ORDERS [ops: {settings.EVAC_STRATEGY}] (sentinel) {msg}", 0, out["result"][:380], reason[:380], path)
                    else:
                        write(tick, msg, out["result"][:380], reason[:380])
                except Exception as e:
                    log.warning("evac ledger row failed: %r", e)
        return out


class DebrisWatch:
    """Check (A), and the trigger for (B). `fetch` returns the catalog dict; None disables the watch (tests, offline)."""

    def __init__(self, priv: Store, fetch: Callable[[], dict] | None = None, evac: Evac | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.priv, self.fetch, self.evac, self.clock = priv, fetch, evac, clock
        priv.cursor().execute(SCHEMA)
        self.cache: dict | None = None
        self.cache_at = float("-inf")
        self.sampled_tick = None
        self.fetches = 0

    def catalog(self) -> dict | None:
        """At most one fetch per DEBRIS_FETCH_MIN_S; a failed fetch keeps the last good copy."""
        if self.fetch is None:
            return None
        if self.clock() - self.cache_at >= settings.DEBRIS_FETCH_MIN_S:
            self.cache_at = self.clock()
            try:
                self.fetches += 1
                self.cache = self.fetch()
            except Exception as e:
                log.warning("catalog fetch failed: %r", e)
        return self.cache

    def check(self, tick: int) -> list:
        cat = self.catalog()
        series = pulses(self.priv, settings.WEAR_PULSES + 1)
        if not series:
            return []
        latest = series[-1][1]
        ours: dict[str, list[dict]] = {}
        for a in latest:
            if a.get("node_id") and not a.get("in_transit"):
                ours.setdefault(a["node_id"], []).append(a)
        nodes = {n["id"]: n for n in (cat or {}).get("nodes") or [] if isinstance(n, dict) and n.get("id") in ours}
        ctick = int((cat or {}).get("tick") or tick)
        if nodes and ctick != self.sampled_tick:
            self.sampled_tick = ctick
            self.priv.writemany("INSERT INTO debris_samples VALUES (?,?,?,?)",
                                [(ctick, nid, float(n.get("orbital_debris_t") or 0), float(n.get("collision_risk_pct") or 0))
                                 for nid, n in nodes.items()])
        wear = wearing(series)
        out = []
        for node in sorted(set(nodes) | set(wear)):
            n = nodes.get(node) or {}
            d, risk = float(n.get("orbital_debris_t") or 0), float(n.get("collision_risk_pct") or 0)
            base = self.priv.one("SELECT min(debris_t) FROM debris_samples WHERE node_id=? AND tick >= ? AND tick < ?",
                                 [node, ctick - settings.DEBRIS_DOUBLING_TICKS, ctick])
            doubled = base is not None and d >= settings.DEBRIS_DOUBLING_MIN_T and d >= 2 * float(base)
            hit = wear.get(node, [])
            sev = ("critical" if d > settings.DEBRIS_CRITICAL_T or hit else "high" if d > settings.DEBRIS_HIGH_T
                   else "warning" if d > settings.DEBRIS_WARN_T or doubled else None)
            if not sev:
                continue
            stations = [a for a in ours.get(node, []) if is_station(a)]
            why = [f"debris {d:,.1f} t at {node} (collision risk {risk:.0f}%"
                   + (f", was {float(base):,.1f} t within {settings.DEBRIS_DOUBLING_TICKS} ticks)" if base is not None else ")")]
            if hit:
                why.append(f"{len(hit)} stations losing >= {settings.WEAR_DROP_PER_TICK:.1%}/tick for {settings.WEAR_PULSES} "
                           f"pulses: {', '.join(hit[:12])}")
            msg = f"{'; '.join(why)}. {len(stations)} of our stations there"
            # Debris alone packs the stations only above EVAC_DEBRIS_T: between 40 and 80 t stations with a parts stock
            # hold their health (leo_return, ticks 6700-7120), and packing them would throw away their income.
            evacuate = bool(hit) or d > settings.EVAC_DEBRIS_T
            if sev == "critical" and not evacuate:
                msg += (f". Evac guard: holding, stations are not wearing (it packs on group wear or above "
                        f"{settings.EVAC_DEBRIS_T:,.0f} t)")
            elif sev == "critical" and self.evac is not None:
                r = self.evac.guard(tick, node, msg, latest)
                msg += f". Evac guard: {r['result']}"
                if r["sent"]:
                    out.append(("evac", f"{node}@{tick}", "critical", len(r["packed"]), len(stations), None,
                                f"AUTO-EVACUATED {node}: {r['result']}. Cause: {'; '.join(why)}. Kits stay ours; redeploy "
                                f"them once debris clears (or move them)."))
            elif sev == "critical":
                msg += ". No evacuation guard wired in"
            out.append(("debris", node, sev, d, float(base) if base is not None else None, None, msg))
        return out
