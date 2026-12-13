"""Fable strategist: Claude Fable 5.2 reviews the recorded match and ranks what to do next.

The fast loop (governor) keeps flying; this slow loop runs on demand or every
15-60 minutes. It turns the recorder database into a compact snapshot, asks
Fable for ranked recommendations as schema-checked JSON, and saves the answer
with its token cost. It never sends game actions: the operator decides.

usage: python -m groundseg.advisor snapshot   # free: print what Fable would see
       python -m groundseg.advisor advise     # one Fable call, billed to your Console

Credentials: `ant auth login` (or set ANTHROPIC_API_KEY) with the account that
holds the hackathon credits. Optional SPACERACE_API_TOKEN adds the macro market.
"""

import json
import sqlite3
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RECORDER_DB = DATA / "spacerace.db"
ADVICE_LOG = DATA / "advice.jsonl"

MODEL = "claude-fable-5-2"
PRICE_PER_MTOK = {"input": 8.00, "output": 40.00}
MATCH_TICKS = 10_080

SYSTEM = """You are the strategist for New Atlantis, a company in the Space Race simulation.
The score is net economic value (NEV) at match end: cash + escrow + active off-Earth assets (1.10x;
wrecks at 5% health or less count 0.05x) + fleets and stockpiles - credit debt. Credit costs 0.015% per
tick, compounding, plus a 2% draw fee. A deterministic governor flies launches, repairs and scrapping
every few ticks; a human operator approves anything new.

From the snapshot, recommend at most five actions ranked by expected NEV gain by match end. Use only
numbers in the snapshot or simple arithmetic on them, and name the snapshot fields you relied on.
Prefer actions that stop losses before actions that add growth. Say what would prove each one wrong.
Keep the summary under 80 words."""

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "rank": {"type": "integer"},
                    "action": {"type": "string"},
                    "rationale": {"type": "string"},
                    "evidence_fields": {"type": "array", "items": {"type": "string"}},
                    "expected_nev_gain_usd": {"type": "number"},
                    "confidence": {"type": "number"},
                    "falsified_if": {"type": "string"},
                },
                "required": ["rank", "action", "rationale", "evidence_fields",
                             "expected_nev_gain_usd", "confidence", "falsified_if"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "recommendations"],
    "additionalProperties": False,
}


def _rows(db, sql, *args):
    return [json.loads(r[0]) for r in db.execute(sql, args)]


def build_snapshot(recorder=None, macro=None, opportunities=None, window=200):
    """Compact, deterministic view of the match from the recorder database (read-only)."""
    recorder = Path(recorder) if recorder is not None else RECORDER_DB
    db = sqlite3.connect(f"file:{recorder}?mode=ro", uri=True)
    try:
        pulses = _rows(db, "SELECT body FROM packets WHERE kind = 'telemetry_pulse' ORDER BY epoch DESC, seq DESC LIMIT 1")
        if not pulses:
            raise SystemExit("no telemetry recorded yet")
        now = pulses[0]["data"]
        tick = now["tick"]
        before = _rows(db, "SELECT body FROM packets WHERE kind = 'telemetry_pulse' AND tick <= ? "
                           "ORDER BY epoch DESC, seq DESC LIMIT 1", tick - window)
        receipts = _rows(db, "SELECT body FROM packets WHERE kind = 'action_receipt' AND tick > ?", tick - window)
        flights = _rows(db, "SELECT body FROM packets WHERE kind = 'flight_playback'")
    finally:
        db.close()

    def revenue(p):
        return p.get("orbital_compute_revenue_usd", 0.0) + p.get("beamed_power_revenue_usd", 0.0)

    rates = {}
    if before:
        then = before[0]["data"]
        dt = max(1, tick - then["tick"])
        rates = {
            "revenue_usd_per_tick": round((revenue(now) - revenue(then)) / dt),
            "cash_usd_per_tick": round((now["cash"] - then["cash"]) / dt),
            "debt_usd_per_tick": round((now["credit_debt"] - then["credit_debt"]) / dt),
            "window_ticks": dt,
        }

    assemblies = now.get("assemblies", [])
    health = [a.get("health", 1.0) for a in assemblies]
    worn = sorted(((a.get("health", 1.0), a.get("label")) for a in assemblies if a.get("health", 1.0) < 0.6))
    failed = Counter()
    for r in receipts:
        if not r["data"].get("ok"):
            failed[" ".join(str(r["data"].get("summary", "")).split()[:6])] += 1
    seen, outcomes = set(), Counter()
    for f in flights:
        if f["data"]["id"] not in seen:
            seen.add(f["data"]["id"])
            outcomes[(f["data"].get("to_node"), f["data"].get("outcome"))] += 1

    debt = now["credit_debt"]
    ticks_left = MATCH_TICKS - tick
    snapshot = {
        "tick": tick,
        "ticks_left": ticks_left,
        "cash_usd": round(now["cash"]),
        "credit_debt_usd": round(debt),
        "debt_at_match_end_if_held_usd": round(debt * 1.00015 ** ticks_left),
        "revenue_to_date_usd": {"orbital_compute": round(now.get("orbital_compute_revenue_usd", 0)),
                                "beamed_power": round(now.get("beamed_power_revenue_usd", 0))},
        "rates_last_window": rates,
        "fleet": {"assemblies": len(assemblies),
                  "median_health": round(statistics.median(health), 2) if health else None,
                  "below_60pct": len(worn),
                  "worst": [{"label": l, "health": round(h, 2)} for h, l in worn[:5]]},
        "failed_actions_last_window": dict(failed.most_common(5)),
        "flights": [{"to": k[0], "outcome": k[1], "count": v} for k, v in sorted(outcomes.items())],
    }
    if macro:
        snapshot["macro"] = {k: {"clearing_price_usd": round(v["clearing_price_usd"]),
                                 "saturation_ratio": round(v["saturation_ratio"], 2)}
                             for k, v in macro.items()}
    if opportunities:
        snapshot["buy_offers_from_other_companies"] = opportunities[:5]
    return snapshot


def advise(snapshot, client=None):
    """One Fable call with a schema-checked answer. Returns (advice, usage dict)."""
    import anthropic

    client = client or anthropic.Anthropic()
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=SYSTEM,
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": json.dumps(snapshot, sort_keys=True, separators=(",", ":"))}],
    )
    if response.stop_reason == "refusal":
        raise RuntimeError(f"Fable declined: {getattr(response.stop_details, 'category', None)}")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("answer was cut off at max_tokens")
    text = next(b.text for b in response.content if b.type == "text")
    usage = {"model": response.model, "input_tokens": response.usage.input_tokens,
             "output_tokens": response.usage.output_tokens}
    usage["cost_usd"] = round(usage["input_tokens"] / 1e6 * PRICE_PER_MTOK["input"]
                              + usage["output_tokens"] / 1e6 * PRICE_PER_MTOK["output"], 4)
    return json.loads(text), usage


def _market():
    """Macro sectors and ranked buy offers, when the network and a Space Race token are available."""
    import os
    try:
        import httpx
        from groundseg import deals
        token = os.environ.get("SPACERACE_API_TOKEN")
        macro = None
        if token:
            r = httpx.get("https://space-race.durableintel.com/v1/market/macro", timeout=20,
                          headers={"Authorization": f"Bearer {token}"})
            macro = r.json().get("sectors")
        offers = deals.opportunities(deals.read_dms(RECORDER_DB), deals.earth_spot_prices())
        return macro, offers
    except Exception as exc:  # the snapshot stays useful without market data
        print(f"market data unavailable: {exc}", file=sys.stderr)
        return None, None


def main(argv=None):
    cmd = (argv or sys.argv[1:] or ["snapshot"])[0]
    macro, offers = _market()
    snapshot = build_snapshot(macro=macro, opportunities=offers)
    if cmd == "snapshot":
        print(json.dumps(snapshot, indent=2))
        return
    if cmd != "advise":
        raise SystemExit(__doc__)
    advice, usage = advise(snapshot)
    DATA.mkdir(parents=True, exist_ok=True)
    with ADVICE_LOG.open("a") as f:
        f.write(json.dumps({"at": time.time(), "tick": snapshot["tick"], "usage": usage, "advice": advice}) + "\n")
    print(json.dumps({"usage": usage, **advice}, indent=2))


if __name__ == "__main__":
    main()
