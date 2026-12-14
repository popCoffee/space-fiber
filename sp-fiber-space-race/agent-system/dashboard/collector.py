"""Polls free Space Race endpoints and keeps a rolling per-tick history.

Free calls only: /v1/health, /v1/company/stream, /v1/leaderboard (every 3 s),
/v1/market/macro (15 s), /v1/catalog (60 s, for live debris). Never touches
/v1/company/telemetry or /state, which are metered (DSN fees).
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from pathlib import Path

from dashboard.rivals import RivalTracker
from ground.client import Client
from ground.config import ROOT

HISTORY_FILE = ROOT / "data" / "dashboard_history.jsonl"
CHANGES_FILE = ROOT / "data" / "dashboard_changes.jsonl"     # what changed, tick by tick
DECISIONS_FILE = ROOT / "data" / "advisor_decisions.jsonl"   # when each recommendation appeared/cleared
PARTS_STOCK_FILE = ROOT / "data" / "parts_stock.json"        # hand-recorded parts stock per orbit (not in free data)
MAX_HISTORY = 3000


class Collector:
    def __init__(self, client: Client | None = None, interval: float = 2.0, history_file: Path = HISTORY_FILE,
                 changes_file: Path = CHANGES_FILE, decisions_file: Path = DECISIONS_FILE):
        self.client = client or Client(source="dashboard")
        self.interval = interval
        self.history_file = history_file
        self.lock = threading.Lock()
        self.state: dict = {"history": [], "events": [], "errors": []}
        self._history: deque = deque(maxlen=MAX_HISTORY)
        self._events: deque = deque(maxlen=80)
        self._cursor = 0
        self._epoch = None
        self._last = {"macro": 0.0, "catalog": 0.0, "comms": 0.0, "listings": 0.0}
        self.rivals = RivalTracker()
        self._comms_seen: set = set()
        self.changes_file, self.decisions_file = changes_file, decisions_file
        self._changes: deque = deque(self._tail(changes_file, 200), maxlen=200)
        self._decisions: deque = deque(self._tail(decisions_file, 200), maxlen=200)
        self._active_recs: dict = {}
        self._load_history()

    @staticmethod
    def _tail(path: Path, n: int) -> list:
        if not path.exists():
            return []
        out = []
        for line in path.read_text().splitlines()[-n:]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return out

    @staticmethod
    def _log(path: Path, buf: deque, row: dict) -> None:
        buf.append(row)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(json.dumps(row) + "\n")

    # ------------------------------------------------------------ persistence
    def _load_history(self) -> None:
        if not self.history_file.exists():
            return
        for line in self.history_file.read_text().splitlines()[-MAX_HISTORY:]:
            try:
                self._history.append(json.loads(line))
            except json.JSONDecodeError:
                continue

    def _append_sample(self, sample: dict) -> None:
        if self._history and self._history[-1]["tick"] >= sample["tick"]:
            self._history[-1] = sample if self._history[-1]["tick"] == sample["tick"] else self._history[-1]
            return
        if self._history:
            for c in diff_samples(self._history[-1], sample):
                self._log(self.changes_file, self._changes, {"tick": sample["tick"], "t": sample["t"], **c})
        self._history.append(sample)
        self.history_file.parent.mkdir(parents=True, exist_ok=True)
        with self.history_file.open("a") as f:
            f.write(json.dumps(sample) + "\n")

    # ------------------------------------------------------------ polling
    def _poll_stream(self) -> dict | None:
        pulse = None
        for _ in range(5):
            s = self.client.stream(after_seq=self._cursor, limit=1000)
            if self._epoch is not None and s.get("stream_epoch") != self._epoch:
                self._cursor = 0
            self._epoch = s.get("stream_epoch")
            for p in s.get("packets") or []:
                self._cursor = max(self._cursor, p.get("seq", 0))
                if p.get("kind") == "telemetry_pulse":
                    pulse = p.get("data") or pulse
                elif p.get("kind") != "hello":
                    d = p.get("data") or {}
                    text = d.get("message") or d.get("summary") or json.dumps(d)[:200]
                    self._events.append({"tick": p.get("tick"), "kind": p.get("kind"),
                                         "ok": d.get("ok"), "text": text})
            if not s.get("has_more"):
                break
        return pulse

    def poll_once(self) -> None:
        errors = []
        now = time.time()
        upd: dict = {}
        try:
            h = self.client.health()
            upd["tick"], upd["tick_s"] = h.get("tick"), (h.get("tick_ms") or 2500) / 1000.0
        except Exception as e:  # noqa: BLE001 - keep the loop alive
            errors.append(f"health: {e}")
        try:
            pulse = self._poll_stream()
            if pulse:
                upd["pulse"] = pulse
        except Exception as e:  # noqa: BLE001
            errors.append(f"stream: {e}")
        try:
            lb = self.client.leaderboard()
            rows = lb.get("leaderboard") or []
            me_id = self.state.get("company_id")
            if me_id is None:
                me_id = self.client.whoami().get("company_id")
                upd["company_id"] = me_id
            board = []
            for r in rows:
                sc = r.get("score") or {}
                board.append({"rank": r.get("rank"), "name": sc.get("name"), "id": sc.get("company_id"),
                              "nev": sc.get("net_economic_value") or 0.0,
                              "orbit": sc.get("earth_orbit_achieved"),
                              "rev": (sc.get("orbital_compute_revenue_usd") or 0) + (sc.get("beamed_power_revenue_usd") or 0)})
                if sc.get("company_id") == me_id:
                    upd["company"], upd["rank"] = sc, r.get("rank")
            upd["board"], upd["n_companies"] = board, len(board)
            self.rivals.update(lb.get("tick") or self.state.get("tick") or 0, rows,
                               me_id or self.state.get("company_id"))
        except Exception as e:  # noqa: BLE001
            errors.append(f"leaderboard: {e}")
        if now - self._last["macro"] > 15:
            try:
                m = self.client.macro()
                upd["macro"] = (m.get("macro_economy") or {}) or {"sectors": m.get("sectors") or {}}
                self._last["macro"] = now
            except Exception as e:  # noqa: BLE001
                errors.append(f"macro: {e}")
        if now - self._last["comms"] > 10:
            try:
                msgs = (self.client.get("/v1/comms") or {}).get("messages") or []
                fresh = []
                for msg in msgs:
                    key = json.dumps(msg, sort_keys=True)
                    if key not in self._comms_seen:
                        self._comms_seen.add(key)
                        fresh.append(msg)
                if fresh:
                    self.rivals.add_comms(fresh)
                self._last["comms"] = now
            except Exception as e:  # noqa: BLE001
                errors.append(f"comms: {e}")
        if now - self._last["listings"] > 60:      # public P2P listings: what rivals sell
            try:
                lst = self.client.get("/v1/p2p/listings") or {}
                self.rivals.set_listings(lst.get("listings", lst) if isinstance(lst, dict) else lst)
                self._last["listings"] = now
            except Exception as e:  # noqa: BLE001
                errors.append(f"listings: {e}")
        if now - self._last["catalog"] > 30:
            try:
                c = self.client.catalog()
                upd["shocks"] = c.get("active_shocks") or []
                upd["impacts"] = c.get("recent_impacts") or []
                upd["nodes"] = {n["id"]: {"debris_t": n.get("orbital_debris_t"), "risk_pct": n.get("collision_risk_pct")}
                                for n in c.get("nodes") or [] if n.get("orbital_debris_t") is not None}
                self._last["catalog"] = now
            except Exception as e:  # noqa: BLE001
                errors.append(f"catalog: {e}")

        try:
            if PARTS_STOCK_FILE.exists():
                upd["parts_stock"] = json.loads(PARTS_STOCK_FILE.read_text())
        except Exception as e:  # noqa: BLE001
            errors.append(f"parts_stock.json: {e}")

        with self.lock:
            self.state.update(upd)
            self.state["events"] = list(self._events)
            self.state["errors"] = errors
            self.state["updated_at"] = now
            me, pulse = self.state.get("company") or {}, self.state.get("pulse") or {}
            tick = self.state.get("tick") or pulse.get("tick")
            if tick and me:
                self._append_sample({
                    "tick": tick, "t": now,
                    "nev": me.get("net_economic_value"), "cash": me.get("cash"),
                    "rev_compute": me.get("orbital_compute_revenue_usd") or pulse.get("orbital_compute_revenue_usd"),
                    "rev_beamed": me.get("beamed_power_revenue_usd") or pulse.get("beamed_power_revenue_usd"),
                    "dsn": me.get("dsn_downlink_cost"), "rank": self.state.get("rank"),
                    "p_compute": ((self.state.get("macro") or {}).get("sectors") or {}).get("orbital_compute", {}).get("clearing_price_usd"),
                    "sat_compute": ((self.state.get("macro") or {}).get("sectors") or {}).get("orbital_compute", {}).get("saturation_ratio"),
                    "assemblies": {a.get("label") or a.get("assembly_id"):
                                   {"health": a.get("health"), "temp": a.get("bus_temp_k"), "node": a.get("node_id"),
                                    "battery": a.get("battery_kwh")}
                                   for a in pulse.get("assemblies") or []},
                    # Debris at the orbits we occupy, so the advisor can see whether it grows or decays.
                    "debris": {nid: (self.state.get("nodes") or {}).get(nid, {}).get("debris_t")
                               for nid in {a.get("node_id") for a in pulse.get("assemblies") or []}
                               if nid in (self.state.get("nodes") or {})},
                })
            self.state["history"] = list(self._history)
            self.state["changes"] = list(self._changes)
            self.state["decisions"] = list(self._decisions)

    def record_decisions(self, recs: list[dict], tick: int | None) -> None:
        """Log when each recommendation first appears and when it clears."""
        now = time.time()
        current = {rec_key(r): r for r in recs}
        with self.lock:
            for k, r in current.items():
                if k not in self._active_recs:
                    self._log(self.decisions_file, self._decisions,
                              {"tick": tick, "t": now, "event": "raised", "level": r["level"], "title": r["title"], "detail": r["detail"]})
            for k, r in list(self._active_recs.items()):
                if k not in current:
                    self._log(self.decisions_file, self._decisions,
                              {"tick": tick, "t": now, "event": "cleared", "level": r["level"], "title": r["title"]})
            self._active_recs = current
            self.state["decisions"] = list(self._decisions)

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.state)

    def run_forever(self) -> None:
        while True:
            t0 = time.time()
            self.poll_once()
            time.sleep(max(0.2, self.interval - (time.time() - t0)))

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, daemon=True, name="collector")
        t.start()
        return t


def rec_key(r: dict) -> str:
    """Stable identity for a recommendation: level + title with numbers stripped."""
    # Strip quantities (" 71%", "$1,082", "~65") but keep asset names like "compute-2".
    return r["level"] + ":" + re.sub(r"(?<![\w-])[$~+-]*\d[\d,.]*[%kKM]?", "#", r["title"])


def diff_samples(prev: dict, cur: dict) -> list[dict]:
    """Notable changes between two consecutive per-tick samples."""
    out = []
    pa, ca = prev.get("assemblies") or {}, cur.get("assemblies") or {}
    for label in ca.keys() - pa.keys():
        out.append({"kind": "asset_added", "text": f"{label} appeared at {ca[label].get('node')}"})
    for label in pa.keys() - ca.keys():
        out.append({"kind": "asset_lost", "node": pa[label].get("node"), "text": f"{label} gone from {pa[label].get('node')} (scrapped or wrecked)"})
    for label in ca.keys() & pa.keys():
        h0, h1 = pa[label].get("health"), ca[label].get("health")
        if h0 is not None and h1 is not None:
            if h1 - h0 >= 0.05:
                out.append({"kind": "repair", "node": ca[label].get("node"), "text": f"{label} health {h0:.2f} -> {h1:.2f}"})
            elif h0 - h1 >= 0.05:
                out.append({"kind": "damage", "node": ca[label].get("node"), "text": f"{label} health {h0:.2f} -> {h1:.2f}"})
        t1 = ca[label].get("temp")
        if t1 and t1 > 345 and not ((pa[label].get("temp") or 0) > 345):
            out.append({"kind": "overheat", "node": ca[label].get("node"), "text": f"{label} bus {t1:.0f} K entered throttle band"})
    if prev.get("rank") and cur.get("rank") and prev["rank"] != cur["rank"]:
        out.append({"kind": "rank", "text": f"rank {prev['rank']} -> {cur['rank']}"})
    p0, p1 = prev.get("p_compute"), cur.get("p_compute")
    if p0 and p1 and abs(p1 - p0) / p0 >= 0.02:
        out.append({"kind": "price", "text": f"compute price ${p0:.0f} -> ${p1:.0f}"})
    c0, c1 = prev.get("cash"), cur.get("cash")
    if c0 is not None and c1 is not None and c0 - c1 >= 100_000:
        out.append({"kind": "spend", "text": f"cash -${(c0 - c1) / 1e3:,.0f}k in one tick"})
    d0, d1 = prev.get("dsn") or 0, cur.get("dsn") or 0
    if d1 - d0 > 0:
        out.append({"kind": "dsn_fee", "text": f"paid data fee ${d1 - d0:,.0f}"})
    return out
