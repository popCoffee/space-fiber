"""Two-sided money loop, evaluated on every dashboard update.

STABLE / GROWING  -> record the pattern (what drives revenue) every PATTERN_EVERY ticks
                     into data/patterns.jsonl, so we learn what "good" looks like at scale.
DROPPING          -> open an incident: collect the evidence around the drop (shocks, debris
                     strikes, damage, lost assets, overheats, price moves, failed receipts,
                     brownouts), diagnose causes, propose quick actions and prevention, and
                     keep it updated until revenue recovers. Closed incidents go to
                     data/incidents.jsonl with duration and revenue lost.

Advisory only: it never sends actions.
"""
from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path

from ground.config import ROOT

PATTERNS_FILE = ROOT / "data" / "patterns.jsonl"
INCIDENTS_FILE = ROOT / "data" / "incidents.jsonl"

PATTERN_EVERY = 24        # ticks (~1 min) between pattern snapshots while stable
DROP_RATIO = 0.80         # 1-min revenue below 80% of baseline...
DROP_CONFIRM = 3          # ...for 3 consecutive evaluations opens an incident
RECOVER_RATIO = 0.95      # back above 95% of the pre-drop baseline...
RECOVER_CONFIRM = 5       # ...for 5 evaluations closes it
DAMAGE_KINDS = {"damage", "asset_lost", "overheat"}


def _rate(m: dict, win: str, key: str):
    return ((m.get("windows") or {}).get(win) or {}).get(key)


def diagnose(evidence: dict) -> list[dict]:
    """Map evidence to causes, each with quick actions and prevention."""
    out = []

    def cause(name, why, quick, prevent):
        out.append({"cause": name, "evidence": why, "quick_actions": quick, "prevention": prevent})

    for sh in evidence["shocks"]:
        cause(f"World shock: {sh.get('kind')}",
              f"{sh.get('description')} (ticks {sh.get('start_tick')}-{sh.get('end_tick')}, severity {sh.get('severity')})",
              ["Hold launches until it ends", "Watch deep-space stations (no relay cover); repair right after it ends",
               "Don't misread the dip as our fault: compare world supply in the macro panel"],
              ["Comms relays mitigate CME wear (catalog shock text)", "Keep spare parts + a fabricator at each orbit",
               "Spread stations so one exposed orbit doesn't hold most of the income"])
    lost = [c for c in evidence["changes"] if c["kind"] == "asset_lost"]
    scrapped = " ".join(e.get("text", "") for e in evidence["events"] if "scrapped" in e.get("text", ""))
    lost = [c for c in lost if c["text"].split(" ")[0] not in scrapped]
    if lost:
        cause("Earning assets lost", "; ".join(c["text"] for c in lost),
              ["Check the stream for a debris strike / RUD at that orbit", "Scrap wrecks for parts to repair the rest"],
              ["Check debris trend before deploying", "Insure high-value kits (+8% premium, 45% payout)"])
    dmg = [c for c in evidence["changes"] if c["kind"] in ("damage", "overheat")]
    if dmg:
        nodes = sorted({c.get("node") for c in dmg if c.get("node")})
        cause("Stations damaged", "; ".join(c["text"] for c in dmg[:6]),
              ["repair_assembly via the fabricator at that orbit (≈0.5 t parts each)",
               "Overheat: step_site coolant_loop=2 and lower duty_cycle on the hot station"],
              [f"Fabricator + parts stock at {', '.join(nodes) or 'every station orbit'}",
               "Radiators in station blueprints sized for full sun (deep space has no eclipse)"])
    hits = [i for i in evidence["impacts"] if i.get("node_id") in evidence["our_nodes"]]
    if hits:
        cause("Debris strikes at our orbits", "; ".join(i.get("summary", "")[:120] for i in hits[:4]),
              ["Repair hit stations now", "Pause deployments to that orbit until debris settles"],
              ["Prefer low-debris orbits (dashboard 'lowest debris')", "Scrap spent rockets at once (they can't dodge)"])
    price = [c for c in evidence["changes"] if c["kind"] == "price"]
    if price and evidence.get("price_drop_pct", 0) > 3:
        cause("Compute price fell", f"{evidence['price_drop_pct']:.0f}% since the baseline ({'; '.join(c['text'] for c in price[-3:])})",
              ["Hold new compute kits until payback is rechecked"],
              ["Pace launches against the demand curve; watch rivals' supply", "Unblock a second business (needs refined_rare)"])
    brown = [a for a in evidence["assemblies"] if (a.get("power_ratio") or 1) < 0.9 and not a.get("vehicle")]
    if brown:
        cause("Stations under-powered", ", ".join(f"{a['label']} {100 * (a.get('power_ratio') or 0):.0f}%" for a in brown[:6]),
              ["Check solar/battery; reduce duty_cycle on the weakest so the rest run full"],
              ["More solar area / battery in blueprints for eclipse orbits"])
    nolink = [a for a in evidence["assemblies"] if a.get("link") and a["link"] != "high_gain_pass" and not a.get("vehicle")]
    if nolink:
        cause("Downlink limited", ", ".join(f"{a['label']} {a['link']}" for a in nolink[:6]),
              ["Nothing quick: compute revenue is capped outside high-gain passes"],
              ["Relay coverage (comms_relay) for far orbits"])
    failed = [e for e in evidence["events"] if e.get("ok") is False]
    if failed:
        cause("Actions failing", "; ".join(e["text"][:100] for e in failed[:4]),
              ["Read the receipt errors; fix the operating script"], ["Validate actions against ACTIONS_REF before sending"])
    if not out:
        cause("Unknown", "No shock, damage, price move or failure in the window",
              ["Check link tier and power per station; read the full stream"],
              ["Add the missing signal to the dashboard once found (LESSONS.md)"])
    return out


class RegimeTracker:
    def __init__(self, patterns_file: Path = PATTERNS_FILE, incidents_file: Path = INCIDENTS_FILE):
        self.patterns_file, self.incidents_file = patterns_file, incidents_file
        self.state = "warming_up"
        self.since_tick = None
        self.reason = "collecting history"
        self.incident: dict | None = None
        self.lock = threading.RLock()  # loop thread writes, HTTP thread reads
        self._low = self._high = 0
        self._last_pattern_tick = 0
        self.patterns = self._tail(patterns_file, 50)
        self.incidents = self._tail(incidents_file, 30)

    @staticmethod
    def _tail(path: Path, n: int) -> list:
        if not path.exists():
            return []
        rows = []
        for line in path.read_text().splitlines()[-n:]:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return rows

    @staticmethod
    def _append(path: Path, row: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(json.dumps(row, default=str) + "\n")

    # ------------------------------------------------------------------
    def update(self, state: dict, analysis: dict) -> dict:
        with self.lock:
            self._update(state, analysis)
        return self.view()

    def _update(self, state: dict, analysis: dict) -> None:
        m = analysis["metrics"]
        tick = m.get("tick") or 0
        r1, r5, r15 = _rate(m, "1m", "rev_rate"), _rate(m, "5m", "rev_rate"), _rate(m, "15m", "rev_rate")
        if not r1 or not r15 or len(state.get("history") or []) < 30:
            return self.view()
        baseline = max(r5 or 0, r15)
        recent = [c for c in (state.get("changes") or []) if (c.get("tick") or 0) >= tick - 10]
        hurt = [c for c in recent if c["kind"] in DAMAGE_KINDS and not self._was_scrapped(c, state)]

        if self.incident is None:
            dropping = r1 < DROP_RATIO * baseline
            self._low = self._low + 1 if (dropping or hurt) else 0
            if self._low >= DROP_CONFIRM:
                self._open(tick, r1, baseline, "revenue drop" if dropping else "assets damaged", state, analysis)
            else:
                self._set("growing" if r1 > 1.05 * r15 else "stable", tick,
                          f"1-min revenue ${r1:,.0f}/t vs 15-min ${r15:,.0f}/t")
                if tick - self._last_pattern_tick >= PATTERN_EVERY:
                    self._record_pattern(tick, state, analysis)
        else:
            self._refresh(tick, r1, state, analysis)
            ok = r1 >= RECOVER_RATIO * self.incident["baseline_rev"] and not hurt
            self._high = self._high + 1 if ok else 0
            if self._high >= RECOVER_CONFIRM:
                self._close(tick, r1)
        return self.view()

    @staticmethod
    def _was_scrapped(change: dict, state: dict) -> bool:
        if change["kind"] != "asset_lost":
            return False
        label = change["text"].split(" ")[0]
        return any("scrapped" in (e.get("text") or "") and label in (e.get("text") or "") for e in state.get("events") or [])

    def _set(self, st: str, tick: int, reason: str) -> None:
        if st != self.state:
            self.since_tick = tick
        self.state, self.reason = st, reason

    # ---------------------------------------------------------- side 1
    def _record_pattern(self, tick: int, state: dict, analysis: dict) -> None:
        m, mk = analysis["metrics"], analysis["market"]
        comp = mk.get("compute") or {}
        mc = (mk.get("marginal") or {}).get("compute_cluster") or {}
        earning = [a for a in analysis["assemblies"] if not a["vehicle"] and not a["in_transit"]]
        n = len(earning) or 1
        window = [c for c in (state.get("changes") or []) if (c.get("tick") or 0) > tick - PATTERN_EVERY]
        count = lambda k: sum(1 for c in window if c["kind"] == k)  # noqa: E731
        evs = [e for e in (state.get("events") or []) if (e.get("tick") or 0) > tick - PATTERN_EVERY]
        row = {
            "tick": tick, "t": time.time(), "regime": self.state,
            "nev": m["nev"], "rank": m.get("rank"), "cash": m["cash"],
            "rev_per_tick": _rate(m, "1m", "rev_rate"), "rev_15m": _rate(m, "15m", "rev_rate"),
            "nev_per_tick": _rate(m, "5m", "nev_rate"), "spend_per_tick": _rate(m, "5m", "spend_rate"),
            "stations": len(earning), "rev_per_station": (_rate(m, "1m", "rev_rate") or 0) / n,
            "stations_by_node": m.get("stations_by_node"),
            "avg_health": sum(a["health"] or 0 for a in earning) / n,
            "max_temp_k": max([a["temp_k"] or 0 for a in earning] or [0]),
            "compute_price": comp.get("clearing_price_usd"), "world_supply": comp.get("tick_world_supply"),
            "saturation": comp.get("saturation_ratio"), "our_share": mc.get("our_share"),
            "next_kit_rev": mc.get("delta_rev_per_tick"),
            "debris_at_our_nodes": {nid: (state.get("nodes") or {}).get(nid, {}).get("debris_t")
                                    for nid in (m.get("stations_by_node") or {})},
            "repairs": count("repair"), "damage_events": count("damage"), "assets_added": count("asset_added"),
            "conjunctions_dodged": sum(1 for e in evs if "Conjunction avoided" in (e.get("text") or "")),
            "dsn_fee_events": count("dsn_fee"),
        }
        prev = self.patterns[-1] if self.patterns else None
        row["drivers"] = self._drivers(prev, row)
        self.patterns.append(row)
        self.patterns = self.patterns[-50:]
        self._append(self.patterns_file, row)
        self._last_pattern_tick = tick

    @staticmethod
    def _drivers(prev: dict | None, cur: dict) -> list[str]:
        if not prev:
            return ["first snapshot"]
        out = []
        ds = cur["stations"] - prev["stations"]
        if ds:
            out.append(f"stations {prev['stations']} -> {cur['stations']}")
        p0, p1 = prev.get("compute_price"), cur.get("compute_price")
        if p0 and p1 and abs(p1 - p0) / p0 > 0.02:
            out.append(f"compute price ${p0:.0f} -> ${p1:.0f}")
        r0, r1 = prev.get("rev_per_station") or 0, cur.get("rev_per_station") or 0
        if r0 and abs(r1 - r0) / r0 > 0.05:
            out.append(f"revenue/station ${r0:,.0f} -> ${r1:,.0f}")
        if cur["repairs"]:
            out.append(f"{cur['repairs']} repairs kept health at {cur['avg_health']:.2f}")
        if cur["damage_events"]:
            out.append(f"{cur['damage_events']} damage events")
        return out or ["steady"]

    # ---------------------------------------------------------- side 2
    def _evidence(self, tick: int, state: dict, analysis: dict) -> dict:
        start = (self.incident or {}).get("start_tick", tick) - 15
        our_nodes = set((analysis["metrics"].get("stations_by_node") or {}).keys())
        p_hist = [s.get("p_compute") for s in state.get("history") or [] if (s.get("tick") or 0) >= start and s.get("p_compute")]
        drop = 100 * (1 - p_hist[-1] / max(p_hist)) if p_hist else 0
        return {
            "shocks": analysis["metrics"].get("shocks") or [],
            "changes": [c for c in state.get("changes") or [] if (c.get("tick") or 0) >= start],
            "events": [e for e in state.get("events") or [] if (e.get("tick") or 0) >= start],
            "impacts": [i for i in state.get("impacts") or [] if (i.get("tick") or 0) >= start],
            "assemblies": [{**a, "link": a.get("link")} for a in analysis["assemblies"]],
            "our_nodes": our_nodes, "price_drop_pct": drop,
        }

    def _open(self, tick, r1, baseline, trigger, state, analysis) -> None:
        self.incident = {"id": f"inc-{tick}", "start_tick": tick, "start_t": time.time(), "trigger": trigger,
                         "baseline_rev": baseline, "min_rev": r1, "rev_lost": 0.0, "last_tick": tick}
        self._high = 0
        self._refresh(tick, r1, state, analysis)

    def _refresh(self, tick, r1, state, analysis) -> None:
        inc = self.incident
        if tick > inc["last_tick"]:
            inc["rev_lost"] += max(0.0, inc["baseline_rev"] - r1) * (tick - inc["last_tick"])
            inc["last_tick"] = tick
        inc["min_rev"] = min(inc["min_rev"], r1)
        inc["current_rev"] = r1
        ev = self._evidence(tick, state, analysis)
        inc["evidence_counts"] = {"shocks": len(ev["shocks"]), "changes": len(ev["changes"]),
                                  "impacts_at_our_orbits": sum(1 for i in ev["impacts"] if i.get("node_id") in ev["our_nodes"]),
                                  "failed_actions": sum(1 for e in ev["events"] if e.get("ok") is False)}
        inc["diagnosis"] = diagnose(ev)
        drop = 100 * (1 - r1 / inc["baseline_rev"]) if inc["baseline_rev"] else 0
        self._set("dropping", inc["start_tick"],
                  f"{inc['trigger']}: revenue ${r1:,.0f}/t vs baseline ${inc['baseline_rev']:,.0f}/t (-{drop:.0f}%)")

    def _close(self, tick, r1) -> None:
        inc = self.incident
        inc.update({"end_tick": tick, "end_t": time.time(), "duration_ticks": tick - inc["start_tick"], "recovered_rev": r1})
        self._append(self.incidents_file, inc)
        self.incidents.append(inc)
        self.incidents = self.incidents[-30:]
        self.incident = None
        self._low = 0
        self._set("stable", tick, f"recovered from {inc['id']} after {inc['duration_ticks']} ticks")

    def view(self) -> dict:
        with self.lock:
            return copy.deepcopy({"state": self.state, "since_tick": self.since_tick, "reason": self.reason,
                                  "incident": self.incident, "incidents": self.incidents[-10:][::-1],
                                  "pattern": self.patterns[-1] if self.patterns else None,
                                  "patterns": self.patterns[-12:][::-1]})
