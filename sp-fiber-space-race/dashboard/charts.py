"""Chart data for the dashboard: a full-match timeline by tick, plus trend charts.

Built from what we already record (free data only): the per-tick history, the change log, the advisor
decision log, recorded patterns (debris since tick ~1300), the team ledgers, catalog impacts and the rival
tracker. Everything is downsampled so /api/state stays small.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ground.config import ROOT

MATCH_TICKS = 10080
MAX_POINTS = 240
GAP_TICKS = 40                 # a longer gap in our recording breaks the line instead of drawing across it
NOT_STATIONS = ("tug", "probe", "rover", "scout", "heavy", "lifter", "starter", "cap")
DATA = ROOT / "data"
LEDGER_DIR = ROOT / "ledger"

_cache: dict = {}
_impacts: dict = {}            # impact id -> event (catalog keeps only recent ones, so remember them)


def _cached(key: str, paths: list[Path], build):
    """Rebuild only when one of the files changes."""
    stamp = tuple((str(p), p.stat().st_mtime) for p in paths if p.exists())
    hit = _cache.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    val = build()
    _cache[key] = (stamp, val)
    return val


def _jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


def downsample(points: list, n: int = MAX_POINTS) -> list:
    """Keep at most n points, evenly by index, always keeping the last one. Gaps (None) survive."""
    if len(points) <= n:
        return points
    step = len(points) / n
    out = [points[int(i * step)] for i in range(n)]
    if out[-1] is not points[-1]:
        out[-1] = points[-1]
    return out


def break_gaps(points: list, gap: int) -> list:
    """Insert a None point wherever consecutive ticks are further apart than `gap`, so lines don't bridge it."""
    out, prev = [], None
    for p in points:
        if prev is not None and p[0] - prev > gap:
            out.append([prev + 1, None])
        out.append(p)
        prev = p[0]
    return out


def _rates(hist: list[dict], f, smooth: int = 5) -> list:
    """Per-tick rate of a cumulative value, median-smoothed; None across recording gaps."""
    raw = []
    for a, b in zip(hist, hist[1:], strict=False):
        dt = b["tick"] - a["tick"]
        va, vb = f(a), f(b)
        if dt <= 0:
            continue
        raw.append([b["tick"], (vb - va) / dt if (dt <= GAP_TICKS and va is not None and vb is not None) else None])
    out = []
    for i, (t, v) in enumerate(raw):
        if v is None:
            out.append([t, None])
            continue
        win = [w for _, w in raw[max(0, i - smooth + 1): i + 1] if w is not None]
        win.sort()
        out.append([t, win[len(win) // 2]])
    return out


def _is_station(label: str) -> bool:
    return not str(label).lower().startswith(NOT_STATIONS)


# ------------------------------------------------------------------ events
LEDGER_ROW = re.compile(r"^\|\s*[^|]*\|\s*(\d+)\s*\|([^|]*)\|\s*\$?([\d,]+)\s*\|([^|]*)\|")


def _ledger_events() -> list[dict]:
    files = sorted(LEDGER_DIR.glob("*.md"))

    def build():
        out = []
        for f in files:
            agent = f.stem
            for line in f.read_text().splitlines():
                m = LEDGER_ROW.match(line)
                if not m:
                    continue
                tick, action, cost, result = int(m.group(1)), m.group(2).strip(), float(m.group(3).replace(",", "")), m.group(4).strip()
                text = f"{action} {result}"
                low = text.lower()
                if action.startswith(("Repaired", "ADVICE", "PROPOSAL", "FINDING", "CORRECTION")) or "Azure" in action:
                    continue
                if re.search(r"\blost\b|wreck|\brud\b|destroyed", low):
                    kind = "loss"
                elif cost >= 100_000 and re.search(r"launch|heavy-|built|deploy|to leo|to eml|mission|bought", low):
                    kind = "launch"
                else:
                    continue
                out.append({"tick": tick, "kind": kind, "label": f"{action[:110]} ({agent}, ${cost:,.0f})",
                            "cost": cost})
        return out
    return _cached("ledger", files, build)


def _change_events() -> list[dict]:
    path = DATA / "dashboard_changes.jsonl"

    def build():
        by_tick: dict = {}
        for c in _jsonl(path):
            if c.get("kind") not in ("asset_lost", "asset_added"):
                continue
            key = (c["tick"], c["kind"])
            by_tick.setdefault(key, []).append(c.get("text", "").split(" ")[0])
        out = []
        for (tick, kind), labels in sorted(by_tick.items()):
            if kind == "asset_lost":
                out.append({"tick": tick, "kind": "loss", "label": f"{len(labels)} asset(s) gone: {', '.join(labels[:6])}"
                            + (" …" if len(labels) > 6 else "")})
        return out
    return _cached("changes", [path], build)


def _alert_events() -> list[dict]:
    path = DATA / "advisor_decisions.jsonl"

    def build():
        out, last_seen = [], {}
        for d in _jsonl(path):
            if d.get("event") != "raised" or d.get("level") != "critical" or d.get("tick") is None:
                continue
            key = re.sub(r"\d[\d,.]*", "#", d.get("title", ""))
            if d["tick"] - last_seen.get(key, -10**9) < 100:      # the same alert flapping: show once
                continue
            last_seen[key] = d["tick"]
            out.append({"tick": d["tick"], "kind": "alert", "label": d.get("title", "")})
        return out
    return _cached("alerts", [path], build)


def _impact_events(impacts: list[dict], our_nodes: set) -> list[dict]:
    for i in impacts or []:
        if i.get("id") and i.get("node_id") in our_nodes and i.get("kind") in ("orbital_collision", "debris_strike"):
            _impacts[i["id"]] = {"tick": i.get("tick"), "kind": "collision",
                                 "label": f"{i.get('kind', '').replace('_', ' ')} at {i.get('node_id')}: "
                                          f"+{i.get('debris_added_t') or 0:.1f} t debris"}
    return list(_impacts.values())


def _incident_events() -> list[dict]:
    path = DATA / "incidents.jsonl"
    return _cached("incidents", [path], lambda: [
        {"tick": r.get("opened_tick") or r.get("tick"), "kind": "incident",
         "label": f"Incident: {r.get('reason') or r.get('summary') or ''}"[:140]}
        for r in _jsonl(path) if (r.get("opened_tick") or r.get("tick")) is not None])


# ------------------------------------------------------------------ build
def build(state: dict, analysis: dict, leaders: dict | None, rival_raw: dict | None) -> dict:
    hist = state.get("history") or []
    m = analysis.get("metrics") or {}
    tick = m.get("tick") or (hist[-1]["tick"] if hist else 0)
    tick_s = m.get("tick_s") or 2.5
    judging = tick + (m.get("ticks_to_deadline") or 0)
    our_nodes = {a.get("node") for a in analysis.get("assemblies") or [] if a.get("node")}

    # Timeline: NEV and cumulative revenue across the whole match, with phase marks and events.
    def gap_series(f):
        out, prev = [], None
        for s in hist:
            if prev is not None and s["tick"] - prev > GAP_TICKS:
                out.append([prev + 1, None])
            out.append([s["tick"], f(s)])
            prev = s["tick"]
        return downsample(out)
    rev_cum = lambda s: (s.get("rev_compute") or 0) + (s.get("rev_beamed") or 0)  # noqa: E731
    events = (_ledger_events() + _change_events() + _alert_events() + _incident_events()
              + _impact_events(state.get("impacts") or [], our_nodes))
    events = sorted((e for e in events if e.get("tick") is not None), key=lambda e: e["tick"])
    proj = None
    if hist and m.get("rev_rate") is not None:
        proj = [[tick, m.get("nev")], [MATCH_TICKS, m.get("nev_at_end_if_frozen")]]
    timeline = {
        "now": tick, "end": MATCH_TICKS,
        "marks": [{"tick": judging, "label": "15:00 judging"},
                  {"tick": judging + int(90 * 60 / tick_s), "label": "16:30 finals"},
                  {"tick": MATCH_TICKS, "label": "match end"}],
        "nev": gap_series(lambda s: s.get("nev")),
        "revenue": gap_series(rev_cum),
        "projection": proj,
        "events": events[-400:],
        "recorded_from": hist[0]["tick"] if hist else None,
    }

    # Revenue and spending per tick (same unit, one axis).
    rev_rate = _rates(hist, rev_cum)
    cash_rate = dict((t, v) for t, v in _rates(hist, lambda s: s.get("cash")))
    spend = [[t, (r - cash_rate[t]) if (r is not None and cash_rate.get(t) is not None) else None] for t, r in rev_rate]
    spend = [[t, max(0.0, v) if v is not None else None] for t, v in spend]

    # Compute market: price, and supply split ours vs rivals (world = saturation x demand capacity).
    cap = (((analysis.get("market") or {}).get("compute")) or {}).get("demand_capacity")
    comp_rate = dict((t, v) for t, v in _rates(hist, lambda s: s.get("rev_compute")))
    price, ours, rivals = [], [], []
    for s in hist:
        p, sat = s.get("p_compute"), s.get("sat_compute")
        if price and s["tick"] - price[-1][0] > GAP_TICKS:
            price.append([price[-1][0] + 1, None])
        price.append([s["tick"], p])
        r = comp_rate.get(s["tick"])
        if cap and sat is not None and p and r is not None:
            world = sat * cap
            mine = min(max(0.0, r / p), world)
            ours.append([s["tick"], mine])
            rivals.append([s["tick"], max(0.0, world - mine)])

    # Station health by orbit (mean of earning stations), and debris by orbit.
    health: dict = {}
    for s in hist:
        acc: dict = {}
        for label, a in (s.get("assemblies") or {}).items():
            if _is_station(label) and a.get("health") is not None and a.get("node"):
                acc.setdefault(a["node"], []).append(a["health"])
        for node, hs in acc.items():
            health.setdefault(node, []).append([s["tick"], sum(hs) / len(hs), len(hs)])
    debris: dict = {}
    for p in _cached("patterns", [DATA / "patterns.jsonl"], lambda: _jsonl(DATA / "patterns.jsonl")):
        for node, d in (p.get("debris_at_our_nodes") or {}).items():
            debris.setdefault(node, []).append([p.get("tick"), d])
    for s in hist:
        for node, d in (s.get("debris") or {}).items():
            if d is not None:
                debris.setdefault(node, []).append([s["tick"], d])
    debris = {n: v for n, v in debris.items() if not n.startswith("earth")}
    for node in debris:
        pts = sorted((p for p in debris[node] if p[0] is not None), key=lambda p: p[0])
        debris[node] = downsample(break_gaps(pts, 60))       # patterns come every ~24 ticks

    def top_nodes(d: dict, k: int = 5):
        return dict(sorted(d.items(), key=lambda kv: -len(kv[1]))[:k])

    def top_by_peak(d: dict, k: int = 5):
        peak = lambda pts: max((v for _, v in pts if v is not None), default=0)  # noqa: E731
        return dict(sorted(d.items(), key=lambda kv: -peak(kv[1]))[:k])

    # NEV: us vs the leaders (log scale on the page: we are ~7x the next team).
    rivals_nev = []
    if leaders and rival_raw:
        ser = rival_raw.get("series") or {}
        ids = [rival_raw.get("me_id")] + [p["company_id"] for p in (leaders.get("leaders") or [])[:3]] \
            + [p["company_id"] for p in (leaders.get("risers") or [])[:1]]
        names = {cid: (row.get("name") or cid) for cid, row in (rival_raw.get("last") or {}).items()}
        for cid in ids:
            if cid and ser.get(cid):
                rivals_nev.append({"name": names.get(cid, cid) + (" (us)" if cid == rival_raw.get("me_id") else ""),
                                   "points": downsample([[t, n] for t, n, *_ in ser[cid]])})

    risk_now = sorted(({"node": r["node"], "risk": r.get("risk_pct"), "debris": r.get("debris_t"),
                        "stations": r.get("stations")} for r in analysis.get("early_warning") or []),
                      key=lambda r: -(r["risk"] or 0))

    return {
        "timeline": timeline,
        "revenue": {"revenue": downsample(rev_rate), "spend": downsample(spend)},
        "compute": {"price": downsample(price), "ours": downsample(ours), "rivals": downsample(rivals),
                    "capacity": cap},
        "health": {n: downsample(break_gaps([[t, h] for t, h, _ in pts], GAP_TICKS))
                   for n, pts in top_nodes(health).items()},
        "debris": top_by_peak(debris),
        "risk_now": risk_now,
        "nev_vs_leaders": rivals_nev,
    }
