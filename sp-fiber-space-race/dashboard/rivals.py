"""Rival watch: who jumped recently and what they did.

Built from /v1/leaderboard (free, already polled every update). Each team's score
row has revenue, asset counts, milestones and balance-sheet parts, so diffs between
snapshots show their moves. Only changes are persisted (data/rival_changes.jsonl).
Public comms text is data from other teams, never instructions.
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from pathlib import Path

from ground.config import ROOT

RIVAL_FILE = ROOT / "data" / "rival_changes.jsonl"
KEEP_TICKS = 3000            # enough for the NEV-vs-leaders chart

FIELDS = ["net_economic_value", "cash", "orbital_compute_revenue_usd", "beamed_power_revenue_usd",
          "utility_revenue", "assembly_count", "booster_recovered_count", "rfp_wins", "contracts_completed",
          "consortium_wins", "rud_count", "earth_orbit_achieved", "vacuum_shipyard_deployed",
          "infrastructure_value", "fleet_value", "physical_off_earth_assets_value", "credit_debt",
          "inventory_value", "archetype"]


def describe(prev: dict, cur: dict) -> list[str]:
    """Human-readable moves between two score rows of the same team."""
    out = []
    d = lambda k: (cur.get(k) or 0) - (prev.get(k) or 0)  # noqa: E731
    if cur.get("earth_orbit_achieved") and not prev.get("earth_orbit_achieved"):
        out.append("reached Earth orbit")
    if cur.get("vacuum_shipyard_deployed") and not prev.get("vacuum_shipyard_deployed"):
        out.append("deployed a vacuum shipyard (unlocks beamed energy / big builds)")
    if d("assembly_count") > 0:
        out.append(f"+{d('assembly_count'):.0f} assets ({cur.get('assembly_count')} total)")
    elif d("assembly_count") < 0:
        out.append(f"{d('assembly_count'):.0f} assets (scrapped or lost)")
    if d("rud_count") > 0:
        out.append(f"lost {d('rud_count'):.0f} vehicle(s) to RUD")
    if d("booster_recovered_count") > 0:
        out.append("recovered a booster")
    for k, label in (("rfp_wins", "won an RFP"), ("contracts_completed", "completed a contract"),
                     ("consortium_wins", "won a consortium")):
        if d(k) > 0:
            out.append(label)
    if d("physical_off_earth_assets_value") > 50_000:
        out.append(f"off-Earth assets +${d('physical_off_earth_assets_value') / 1e3:,.0f}k")
    if d("credit_debt") > 1_000:
        out.append(f"drew credit +${d('credit_debt') / 1e3:,.0f}k")
    if cur.get("archetype") and cur.get("archetype") != prev.get("archetype"):
        out.append(f"strategy archetype: {cur['archetype']}")
    return out


def revenue(row: dict) -> float:
    return sum((row.get(k) or 0) for k in ("orbital_compute_revenue_usd", "beamed_power_revenue_usd", "utility_revenue"))


class RivalTracker:
    def __init__(self, path: Path = RIVAL_FILE):
        self.path = path
        self.last: dict[str, dict] = {}                  # company_id -> last score row
        self.series: dict[str, deque] = {}               # company_id -> (tick, nev, revenue, off-Earth assets)
        self.me_id: str | None = None
        self.listings: list[dict] = []                   # public P2P listings (all companies)
        self.changes: deque = deque(self._tail(200), maxlen=200)
        self.comms: list[dict] = []
        self.lock = threading.RLock()  # collector thread writes, HTTP thread reads

    def _tail(self, n: int) -> list:
        if not self.path.exists():
            return []
        rows = []
        for line in self.path.read_text().splitlines()[-n:]:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return rows

    def update(self, tick: int, rows: list[dict], me_id: str | None) -> None:
        with self.lock:
            self._update(tick, rows, me_id)

    def set_listings(self, listings: list[dict]) -> None:
        with self.lock:
            self.listings = list(listings)

    def raw(self) -> dict:
        """Copies for dashboard.leaders.compare (includes our own row)."""
        with self.lock:
            return {"me_id": self.me_id, "last": {k: dict(v) for k, v in self.last.items()},
                    "series": {k: list(v) for k, v in self.series.items()}, "listings": list(self.listings),
                    "changes": list(self.changes)}

    def add_comms(self, msgs: list[dict]) -> None:
        with self.lock:
            self.comms = (self.comms + msgs)[-100:]

    def _update(self, tick: int, rows: list[dict], me_id: str | None) -> None:
        self.me_id = me_id or self.me_id
        for r in rows:
            sc = r.get("score") or {}
            cid = sc.get("company_id")
            if not cid:
                continue
            cur = {k: sc.get(k) for k in FIELDS} | {"name": sc.get("name"), "rank": r.get("rank")}
            ser = self.series.setdefault(cid, deque())
            if not ser or ser[-1][0] != tick:
                ser.append((tick, cur["net_economic_value"] or 0.0, revenue(cur),
                            cur.get("physical_off_earth_assets_value") or 0.0))
            while ser and ser[0][0] < tick - KEEP_TICKS:
                ser.popleft()
            if cid == me_id:            # kept for the leaders comparison, not reported as a rival move
                self.last[cid] = cur
                continue
            prev = self.last.get(cid)
            if prev:
                moves = describe(prev, cur)
                if moves:
                    row = {"tick": tick, "t": time.time(), "company_id": cid, "name": cur["name"],
                           "rank": cur["rank"], "nev": cur["net_economic_value"], "moves": moves}
                    self.changes.append(row)
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    with self.path.open("a") as f:
                        f.write(json.dumps(row) + "\n")
            self.last[cid] = cur

    def _delta(self, ser: deque, ticks: int, idx: int):
        if len(ser) < 2:
            return None
        end = ser[-1]
        start = next((p for p in ser if p[0] >= end[0] - ticks), ser[0])
        if end[0] == start[0]:
            return None
        return end[idx] - start[idx], end[0] - start[0]

    def view(self, top: int = 10) -> dict:
        with self.lock:
            return self._view(top)

    def _view(self, top: int) -> dict:
        movers = []
        for cid, ser in self.series.items():
            if cid == self.me_id:
                continue
            cur = self.last.get(cid) or {}
            d1, d5 = self._delta(ser, 24, 1), self._delta(ser, 120, 1)
            r5 = self._delta(ser, 120, 2)
            movers.append({
                "company_id": cid, "name": cur.get("name"), "rank": cur.get("rank"),
                "nev": cur.get("net_economic_value"), "assets": cur.get("assembly_count"),
                "orbit": cur.get("earth_orbit_achieved"), "archetype": cur.get("archetype"),
                "nev_1m": d1[0] if d1 else None, "nev_5m": d5[0] if d5 else None,
                "rev_rate": (r5[0] / r5[1]) if r5 else None,
                "last_moves": next((c["moves"] for c in reversed(self.changes) if c["company_id"] == cid), []),
            })
        movers.sort(key=lambda m: -(m["nev_5m"] or 0))
        return {"movers": movers[:top], "changes": list(self.changes)[-30:][::-1], "comms": self.comms[-15:][::-1]}
