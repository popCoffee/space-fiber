"""Deal desk: negotiate with other companies on the game's own channels.

Ideas borrowed from Meetwing, carried over in-game DMs and escrowed contracts:

- Inbox: private DMs (``dm_received``) persist in the recorder database long
  after the server's 32-tick window, with a local acknowledgement.
- Watches: standing rules that turn bids from other companies into margin
  estimates against the Earth spot price plus our launch cost.
- Polls: an offer lists up to 20 candidate terms, each with its own digest.
  The counterparty answers available, prefer or unavailable. There is no
  broadcast; every message names its recipient.
- Exact terms: the SHA-256 digest of canonical terms is fixed when the deal is
  finalized, and the escrowed contract must carry the same terms.
- One state machine (A2A task states) for every deal.

The desk never sends anything. It prints action batches for the single writer
(``groundseg.ops.Ops.act``) and records deal state in its own database. The
recorder database is only read.

usage: python -m groundseg.deals inbox [--all]
       python -m groundseg.deals ack <message_id>...
       python -m groundseg.deals opportunities [--launch-usd-per-t N]
       python -m groundseg.deals poll <recipient_id> <terms.json>
       python -m groundseg.deals finalize <deal_id> <option_index>
       python -m groundseg.deals contract <deal_id> <payment_usd> <duration_ticks>
       python -m groundseg.deals deals
"""

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RECORDER_DB = DATA / "spacerace.db"
DEALS_DB = DATA / "deals.db"

PROTOCOL = "na.deal/1"
VERDICTS = ("available", "prefer", "unavailable")
STATES = ("submitted", "working", "input_required", "completed", "failed", "canceled", "rejected")
MAX_OPTIONS = 20
# Atlantis Heavy: about $392,000 for rocket and propellant, 55.4 t qualified to leo_return.
DEFAULT_LAUNCH_USD_PER_T = 392_000 / 55.4

COMMODITIES = (
    "refined_rare", "rare_earths", "rare_metals", "pgms", "metals", "silicon", "water_ice", "regolith",
    "lox", "lh2", "lch4", "rp1", "xenon", "thorium_isotopes", "structural_parts", "avionics",
    "zblan_fiber", "zero_g_biopharma", "zero_g_semiconductors",
)
_BID = re.compile(
    r"(?P<verb>buys?|buying|bid|wants?|wanted)\b(?:[^.$]|\.(?=\d))*?\b(?P<commodity>" + "|".join(COMMODITIES) + r")\b"
    r"[^$]{0,40}\$(?P<price>[\d,]+(?:\.\d+)?)\s*(?:k\b)?\s*(?:per|/)\s*(?:tonne|t)\b"
    r"(?:[^.$]{0,60}?\bat\s+(?P<node>[a-z][a-z0-9_]+))?",
    re.IGNORECASE,
)
# Shorthand quotes: "water_ice @ $10,000/t at leo_return".
_AT = re.compile(
    r"\b(?P<commodity>" + "|".join(COMMODITIES) + r")\s*@\s*\$(?P<price>[\d,]+(?:\.\d+)?)\s*(?:k\b)?\s*(?:per|/)\s*(?:tonne|t)\b"
    r"(?:[^.$]{0,60}?\bat\s+(?P<node>[a-z][a-z0-9_]+))?",
    re.IGNORECASE,
)
# The same offer worded with the commodity first: "rare_earths ore wanted at $30,000/t".
_WANTED = re.compile(
    r"\b(?P<commodity>" + "|".join(COMMODITIES) + r")\b[^$.]{0,30}?\b(?:wanted|needed|bid)\b"
    r"[^$]{0,20}\$(?P<price>[\d,]+(?:\.\d+)?)\s*(?:k\b)?\s*(?:per|/)\s*(?:tonne|t)\b"
    r"(?:[^.$]{0,60}?\bat\s+(?P<node>[a-z][a-z0-9_]+))?",
    re.IGNORECASE,
)


def canonical(terms):
    """Stable JSON for hashing: sorted keys, no whitespace, floats as written."""
    return json.dumps(terms, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def digest(terms):
    return hashlib.sha256(canonical(terms).encode()).hexdigest()


def open_deals(path=None):
    path = Path(path) if path is not None else DEALS_DB
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS acks (message_id TEXT PRIMARY KEY, acked_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS deals (
            deal_id TEXT PRIMARY KEY,
            counterparty TEXT NOT NULL,
            options TEXT NOT NULL,
            chosen INTEGER,
            terms_digest TEXT,
            state TEXT NOT NULL,
            note TEXT,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    return db


def read_dms(recorder=None):
    """Every private DM the recorder has kept, oldest first. Read-only."""
    recorder = Path(recorder) if recorder is not None else RECORDER_DB
    if not recorder.exists():
        return []
    db = sqlite3.connect(f"file:{recorder}?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT body FROM packets WHERE kind = 'dm_received' ORDER BY epoch, seq"
        ).fetchall()
    finally:
        db.close()
    seen, out = set(), []
    for (raw,) in rows:
        data = json.loads(raw).get("data", {})
        if data.get("id") in seen:
            continue
        seen.add(data.get("id"))
        out.append(data)
    return out


def parse_bids(text):
    """Find buy offers such as '... buys refined_rare at $120,000 per tonne delivered at leo_freeflyer'."""
    bids, seen = [], set()
    text = text or ""
    matches = sorted([*_BID.finditer(text), *_WANTED.finditer(text), *_AT.finditer(text)], key=lambda m: m.start())
    for m in matches:
        price = float(m.group("price").replace(",", ""))
        if re.search(r"\$[\d,.]+\s*k\b", m.group(0), re.IGNORECASE):
            price *= 1000
        bid = {"commodity": m.group("commodity").lower(), "price_usd_per_t": price,
               "node": (m.group("node") or "").lower() or None}
        if (bid["commodity"], price) not in seen:
            seen.add((bid["commodity"], price))
            bids.append(bid)
    explicit = _NODE.search(text)
    for bid in bids:
        if bid["node"] is None and explicit:
            bid["node"] = explicit.group(1).lower()
    return bids


_NODE = re.compile(r"\bat\s+((?:leo|llo|lmo|geo|gso|meo|sso|eml|sel|earth|mars|lunar|moon|phobos|deimos)[a-z0-9_]*)",
                   re.IGNORECASE)


def opportunities(messages, earth_spot, launch_usd_per_t=DEFAULT_LAUNCH_USD_PER_T):
    """Rank bids by margin per tonne: bid - Earth spot - launch. Off-Earth delivery only."""
    found = []
    for msg in messages:
        for bid in parse_bids(msg.get("body", "")):
            spot = earth_spot.get(bid["commodity"])
            if spot is None:
                continue
            delivered_on_earth = bid["node"] in (None, "earth") or (bid["node"] or "").startswith("earth_")
            cost = spot + (0.0 if delivered_on_earth else launch_usd_per_t)
            found.append({
                "message_id": msg.get("id"), "from": msg.get("sender_id"), "tick": msg.get("tick"),
                **bid, "earth_spot_usd_per_t": spot, "landed_cost_usd_per_t": round(cost),
                "margin_usd_per_t": round(bid["price_usd_per_t"] - cost),
            })
    return sorted(found, key=lambda o: o["margin_usd_per_t"], reverse=True)


def poll_message(deal_id, recipient_id, options, reply_by_tick=None):
    """A Meetwing-style poll carried in one DM: numbered options, each with its digest."""
    if not 1 <= len(options) <= MAX_OPTIONS:
        raise ValueError(f"a poll needs 1 to {MAX_OPTIONS} options")
    body = {
        "protocol": PROTOCOL, "deal": deal_id,
        "options": [{"i": i, "terms": t, "digest": digest(t)[:16]} for i, t in enumerate(options)],
        "reply": f"DM topic {PROTOCOL}:vote body {{\"deal\":\"{deal_id}\",\"i\":<n>,"
                 f"\"verdict\":\"available|prefer|unavailable\"}}",
    }
    if reply_by_tick is not None:
        body["reply_by_tick"] = reply_by_tick
    return {"kind": "send_comms", "topic": f"{PROTOCOL}:poll", "body": canonical(body),
            "recipient_id": recipient_id}


def parse_vote(msg):
    """Read a vote reply. Returns None for anything that is not a well-formed vote."""
    if msg.get("topic") != f"{PROTOCOL}:vote":
        return None
    try:
        body = json.loads(msg.get("body", ""))
    except (TypeError, ValueError):
        return None
    if body.get("verdict") not in VERDICTS or not isinstance(body.get("i"), int):
        return None
    return {"deal": body.get("deal"), "i": body["i"], "verdict": body["verdict"], "from": msg.get("sender_id")}


def contract_action(counterparty, terms, payment_usd, duration_ticks):
    """The escrowed in-game contract for finalized terms. The operator sends it."""
    return {"kind": "propose_p2p_contract", "counterparty_id": counterparty, "terms": terms,
            "payment": payment_usd, "duration_ticks": duration_ticks}


def set_state(db, deal_id, state, note=None, **fields):
    if state not in STATES:
        raise ValueError(f"unknown state {state!r}")
    sets = ", ".join(f"{k} = ?" for k in fields)
    db.execute(
        f"UPDATE deals SET state = ?, note = COALESCE(?, note), updated_at = CURRENT_TIMESTAMP"
        f"{', ' + sets if sets else ''} WHERE deal_id = ?",
        (state, note, *fields.values(), deal_id),
    )
    db.commit()


def earth_spot_prices(get=None):
    """Earth spot prices from the free public catalog."""
    if get is None:
        import httpx
        get = lambda: httpx.get("https://space-race.durableintel.com/v1/catalog", timeout=30).json()
    return {k: float(v) for k, v in get().get("spot_prices_earth", {}).items()}


def main(argv=None):
    p = argparse.ArgumentParser(prog="groundseg.deals", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("inbox"); s.add_argument("--all", action="store_true")
    s = sub.add_parser("ack"); s.add_argument("ids", nargs="+")
    s = sub.add_parser("opportunities"); s.add_argument("--launch-usd-per-t", type=float, default=DEFAULT_LAUNCH_USD_PER_T)
    s = sub.add_parser("poll"); s.add_argument("recipient"); s.add_argument("terms_file")
    s = sub.add_parser("finalize"); s.add_argument("deal_id"); s.add_argument("option", type=int)
    s = sub.add_parser("contract"); s.add_argument("deal_id"); s.add_argument("payment", type=float); s.add_argument("duration", type=int)
    sub.add_parser("deals")
    a = p.parse_args(argv)
    db = open_deals()

    if a.cmd == "inbox":
        acked = {r[0] for r in db.execute("SELECT message_id FROM acks")}
        for m in read_dms():
            if a.all or m.get("id") not in acked:
                print(f"{m.get('id')}  tick {m.get('tick')}  from {m.get('sender_id')}  [{m.get('topic')}]")
                print(f"    {m.get('body', '')[:300]}")
    elif a.cmd == "ack":
        db.executemany("INSERT OR IGNORE INTO acks (message_id) VALUES (?)", [(i,) for i in a.ids])
        db.commit()
    elif a.cmd == "opportunities":
        for o in opportunities(read_dms(), earth_spot_prices(), a.launch_usd_per_t):
            print(json.dumps(o))
    elif a.cmd == "poll":
        options = json.loads(Path(a.terms_file).read_text())
        deal_id = "deal-" + digest({"to": a.recipient, "options": options})[:10]
        db.execute("INSERT OR IGNORE INTO deals (deal_id, counterparty, options, state) VALUES (?, ?, ?, 'submitted')",
                   (deal_id, a.recipient, canonical(options)))
        db.commit()
        print(json.dumps({"key": f"{deal_id}-poll", "actions": [poll_message(deal_id, a.recipient, options)],
                          "reason": f"Offer {len(options)} candidate terms to {a.recipient}; no broadcast."}))
    elif a.cmd == "finalize":
        row = db.execute("SELECT options FROM deals WHERE deal_id = ?", (a.deal_id,)).fetchone()
        terms = json.loads(row[0])[a.option]
        set_state(db, a.deal_id, "working", note="finalized", chosen=a.option, terms_digest=digest(terms))
        print(json.dumps({"deal": a.deal_id, "terms": terms, "terms_digest": digest(terms)}))
    elif a.cmd == "contract":
        cp, options, chosen, td = db.execute(
            "SELECT counterparty, options, chosen, terms_digest FROM deals WHERE deal_id = ?", (a.deal_id,)).fetchone()
        if chosen is None:
            sys.exit("finalize the deal first: the contract must carry the exact finalized terms")
        terms = json.loads(options)[chosen]
        if digest(terms) != td:
            sys.exit("terms changed after finalize; make a new poll")
        print(json.dumps({"key": f"{a.deal_id}-contract", "actions": [contract_action(cp, terms, a.payment, a.duration)],
                          "reason": f"Escrow the finalized terms {td[:16]} with {cp}."}))
    elif a.cmd == "deals":
        for r in db.execute("SELECT deal_id, counterparty, state, chosen, substr(terms_digest,1,16), note, updated_at FROM deals"):
            print(r)


if __name__ == "__main__":
    main()
