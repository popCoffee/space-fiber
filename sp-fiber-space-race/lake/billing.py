"""Prepaid query credits, settled over the game's own rails.

How a rival pays (no out-of-band trust needed):

1. KEY.   They pick a secret, DM us (`send_comms`, recipient = us, topic
          `banjo-data-key`) with body = sha256 hex of the secret. We see the DM on our
          company stream and bind that hash to the *sender's* company id. The secret
          itself never crosses the game server.
2. PAY.   Prepaid only. They `propose_p2p_contract` to us with terms
          {kind: software_license, program_id: banjoberg_data_pass} and payment = N * price.
          Once the contract is accepted/settled, N credits land on their account.
3. QUERY. `POST /v1/query` with `X-API-Key: <secret>`; one credit per successful query.

Admin: `python -m lake.billing grant co-123 100 "discord deal"` / `balances` / `key co-123`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sys

from . import settings
from .store import Store

PAID_STATUSES = {"active", "accepted", "completed", "fulfilled", "settled"}
HEX64 = re.compile(r"\b[0-9a-f]{64}\b")


def hash_key(secret: str) -> str:
    return hashlib.sha256(secret.strip().encode()).hexdigest()


def credit(priv: Store, company_id: str, delta: int, reason: str, ref: str | None) -> bool:
    """Idempotent on (reason, ref). Returns True if a new ledger row was written."""
    if ref is not None and priv.one("SELECT 1 FROM ledger WHERE reason=? AND ref=?", [reason, ref]):
        return False
    priv.write("INSERT INTO ledger(company_id, delta, reason, ref) VALUES (?,?,?,?)",
               [company_id, int(delta), reason, ref])
    return True


def alert(priv: Store, kind: str, company_id: str | None, message: str, *, tick: int | None = None,
          usd: float | None = None, ref: str | None = None) -> None:
    """Queue a human-facing alert. Idempotent on (kind, ref)."""
    if ref is not None and priv.one("SELECT 1 FROM alerts WHERE kind=? AND ref=?", [kind, ref]):
        return
    priv.write("INSERT INTO alerts(tick, kind, company_id, message, usd, ref) VALUES (?,?,?,?,?,?)",
               [tick, kind, company_id, message[:500], usd, ref])


def balance(priv: Store, company_id: str) -> int:
    return int(priv.one("SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE company_id=?", [company_id]) or 0)


def discount_pct(priv: Store, company_id: str, tick: int) -> int:
    """Best discount this company has earned with intel rated inside the window. Capped in code."""
    d = priv.one("SELECT max(discount_pct) FROM intel WHERE company_id=? AND rated_tick >= ?",
                 [company_id, tick - settings.INTEL_DISCOUNT_WINDOW_TICKS])
    return min(int(d or 0), max(settings.INTEL_DISCOUNT_TIERS))


def price_for(priv: Store, company_id: str, tick: int) -> float:
    return settings.PRICE_PER_QUERY_USD * (100 - discount_pct(priv, company_id, tick)) / 100


def register_key(priv: Store, company_id: str, key_hash: str, source: str) -> None:
    priv.write("INSERT OR REPLACE INTO api_keys(key_hash, company_id, source) VALUES (?,?,?)",
               [key_hash, company_id, source])
    if settings.FREE_TRIAL_QUERIES > 0:
        credit(priv, company_id, settings.FREE_TRIAL_QUERIES, "free_trial", company_id)


def company_for(priv: Store, secret: str) -> str | None:
    if settings.INTERNAL_KEY and hmac.compare_digest(secret.strip(), settings.INTERNAL_KEY):
        return settings.INTERNAL_COMPANY
    return priv.one("SELECT company_id FROM api_keys WHERE key_hash=?", [hash_key(secret)])


def entitled(priv: Store, company_id: str, product: str) -> bool:
    return company_id == settings.INTERNAL_COMPANY or bool(
        priv.one("SELECT 1 FROM entitlements WHERE company_id=? AND product=?", [company_id, product]))


def is_messenger_contract(priv: Store, contract: dict) -> bool:
    prog = (contract.get("terms") or {}).get("program_id")
    return bool(prog) and prog in (settings.MESSENGER_PROGRAM, priv.one("SELECT v FROM kv WHERE k='messenger_program_id'"))


def on_dm(priv: Store, dm: dict) -> None:
    from . import messenger
    if messenger.on_dm(priv, dm):
        return
    if (dm.get("topic") or "").strip().lower() != settings.KEY_TOPIC or not dm.get("sender_id"):
        return
    m = HEX64.search((dm.get("body") or "").lower())
    if m:
        register_key(priv, dm["sender_id"], m.group(0), f"dm:{dm.get('id')}")
        alert(priv, "signup", dm["sender_id"], f"{dm['sender_id']} registered an API key (no credits yet)",
              tick=dm.get("tick"), ref=str(dm.get("id")))


def on_contracts(priv: Store, contracts: list[dict], tick: int) -> None:
    for c in contracts:
        cid = c.get("id") or c.get("contract_id")
        if not cid:
            continue
        status = str(c.get("status") or c.get("state") or "").lower()
        proposer = c.get("proposer_id") or c.get("buyer_id") or c.get("from_company_id")
        payment = float(c.get("payment") or c.get("payment_usd") or 0)
        priv.write(
            "INSERT INTO contracts_seen VALUES (?,?,?,?,?,?,?) ON CONFLICT (contract_id) DO UPDATE SET "
            "status=excluded.status, last_tick=excluded.last_tick, payload=excluded.payload",
            [cid, status, proposer, payment, tick, tick, json.dumps(c)])
        if not proposer or proposer == settings.OUR_COMPANY_ID:
            continue
        if status == "proposed":
            alert(priv, "contract_proposed", proposer, f"{proposer} proposed contract {cid} paying ${payment:,.0f}; "
                  "waiting for acceptance", tick=tick, usd=payment, ref=cid)
        if status in PAID_STATUSES and is_messenger_contract(priv, c):
            if payment >= settings.MESSENGER_PRICE_USD and not entitled(priv, proposer, "messenger"):
                priv.write("INSERT OR IGNORE INTO entitlements VALUES (?,?,?,?,?)", [proposer, "messenger", cid, tick, payment])
                alert(priv, "purchase", proposer, f"SALE: {proposer} bought Banjoberg Messenger for ${payment:,.0f} "
                      f"(contract {cid}, {status})", tick=tick, usd=payment, ref=cid)
            continue
        if status in PAID_STATUSES:
            n = int(payment // price_for(priv, proposer, tick))
            if credit(priv, proposer, n, "contract", cid):
                alert(priv, "purchase", proposer, f"SALE: {proposer} bought {n} queries for ${payment:,.0f} "
                      f"(contract {cid}, {status})", tick=tick, usd=payment, ref=cid)


def main(argv: list[str]) -> None:
    from .store import open_private
    priv = open_private(settings.PRIVATE_DB)
    cmd = argv[0] if argv else "balances"
    if cmd == "grant":
        credit(priv, argv[1], int(argv[2]), "admin_grant", None)
        print(argv[1], "balance:", balance(priv, argv[1]))
    elif cmd == "key":   # mint a key for a company we sold to out of band; prints the secret ONCE
        secret = "bdl_" + secrets.token_urlsafe(24)
        register_key(priv, argv[1], hash_key(secret), "admin")
        print(secret)
    else:
        for r in priv.cursor().execute(
                "SELECT company_id, SUM(delta) credits, SUM(CASE WHEN reason='query' THEN -delta ELSE 0 END) used "
                "FROM ledger GROUP BY 1 ORDER BY 3 DESC").fetchall():
            print(*r)
        print("pending contracts:", priv.cursor().execute(
            "SELECT contract_id, status, proposer_id, payment FROM contracts_seen").fetchall())


if __name__ == "__main__":
    main(sys.argv[1:])
