"""Compare NEV trajectories using observed leaderboard history, not hidden rival revenue."""
from __future__ import annotations

from dashboard.charts import break_gaps, downsample


def build(raw: dict, leaders: dict, tick: int, tick_s: float = 2.5) -> dict:
    profiles = [leaders.get("me") or {}] + (leaders.get("leaders") or [])[:5] + (leaders.get("risers") or [])[:2]
    series, teams, seen = raw.get("series") or {}, [], set()
    for p in profiles:
        cid = p.get("company_id")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        # Replayed ticks replace earlier samples; never project from future rollback data.
        samples = sorted({s[0]: s[1] for s in series.get(cid, []) if s[0] <= tick}.items())
        if not samples:
            continue
        rates = {}
        for minutes in (5, 15):
            window = max(1, round(minutes * 60 / tick_s))
            recent = [s for s in samples if s[0] >= samples[-1][0] - window]
            span = recent[-1][0] - recent[0][0]
            # A few seconds of data is not a 15-minute trend. Stale series cannot predict a race.
            rates[str(minutes)] = ((recent[-1][1] - recent[0][1]) / span
                                   if span >= window * 0.8 and tick - samples[-1][0] <= 4 else None)
        changes = [r for r in raw.get("changes", []) if r.get("company_id") == cid and r.get("tick", 0) <= tick]
        teams.append({"id": cid, "name": p.get("name") or cid, "ours": cid == raw.get("me_id"),
                      "rank": p.get("rank"), "tick": samples[-1][0], "nev": samples[-1][1],
                      "points": downsample(break_gaps([list(s) for s in samples], 40)),
                      "rates": rates, "strategy": p.get("strategy"), "evidence": p.get("evidence") or [],
                      "latest_moves": changes[-1].get("moves", []) if changes else [], "catch": {}})
    me = next((p for p in teams if p["ours"]), None)
    for p in teams:
        for minutes in ("5", "15"):
            mine, theirs = (me["rates"][minutes] if me else None), p["rates"][minutes]
            gap = me["nev"] - p["nev"] if me else None
            closing = theirs - mine if mine is not None and theirs is not None else None
            wait = gap / closing if gap is not None and gap > 0 and closing is not None and closing > 0 else None
            p["catch"][minutes] = {"closing_usd_per_tick": closing, "ticks": wait,
                                  "minutes": wait * tick_s / 60 if wait is not None else None,
                                  "at_tick": tick + wait if wait is not None else None,
                                  "status": "us" if p["ours"] else "ahead" if gap is not None and gap <= 0
                                  else "insufficient history" if closing is None else "closing" if wait is not None else "not closing"}
    return {"tick": tick, "tick_s": tick_s, "end_tick": 10080, "teams": teams,
            "note": "Solid lines: observed NEV. Dashed lines: both teams continuing their selected recent NEV growth. "
                    "Growth includes transfers, spending and asset valuation; it is not operating revenue. "
                    "Activity is inferred from public scores and listings. Projections require 80% window coverage; "
                    "recording gaps break lines. Future rates can change."}
