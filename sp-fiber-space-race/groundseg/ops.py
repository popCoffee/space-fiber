"""Single-writer action client for New Atlantis.

Every order carries a deterministic idempotency key and is written to a local
ledger before it is sent, so a restart can never issue the same order twice.
An HTTP 200 only means "queued": the order counts as done when a matching
action_receipt packet shows up in the recorder database.
"""

import json
import os
import sqlite3
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RECORDER_DB = DATA / "spacerace.db"
LEDGER_DB = DATA / "ops.db"
DECISIONS = DATA / "decisions.jsonl"
ACTIONS = DATA / "actions.jsonl"
CONTROLLER = DATA / "controller.json"
CASH_FLOOR_USD = 1_500_000


def load_env():
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return os.environ["SPACERACE_API_URL"].rstrip("/"), os.environ["SPACERACE_API_TOKEN"]


class Ops:
    def __init__(self):
        self.base, token = load_env()
        self.http = httpx.Client(
            base_url=self.base, timeout=30.0,
            headers={"Authorization": f"Bearer {token}", "X-Spacerace-Source": "daemon"},
        )
        DATA.mkdir(exist_ok=True)
        self.ledger = sqlite3.connect(LEDGER_DB)
        self.ledger.execute("PRAGMA journal_mode=WAL")
        self.ledger.execute(
            "CREATE TABLE IF NOT EXISTS orders (key TEXT PRIMARY KEY, sent_at REAL, tick INTEGER,"
            " actions TEXT, reason TEXT, response TEXT, receipts TEXT)"
        )
        self.ledger.commit()

    def get(self, path, **params):
        for attempt in range(3):
            try:
                reply = self.http.get(path, params=params)
                if reply.status_code in (429, 502, 503, 504):
                    time.sleep(0.5 * (attempt + 1))
                    continue
                reply.raise_for_status()
                return reply.json()
            except httpx.TransportError:
                time.sleep(0.5 * (attempt + 1))
        raise RuntimeError(f"GET {path} failed")

    def tick(self):
        return self.get("/v1/health")["tick"]

    def latest_pulse(self):
        with sqlite3.connect(f"file:{RECORDER_DB}?mode=ro", uri=True) as db:
            row = db.execute(
                "SELECT body FROM packets WHERE kind='telemetry_pulse' ORDER BY epoch DESC, seq DESC LIMIT 1"
            ).fetchone()
        return json.loads(row[0])["data"] if row else None

    def last_seq(self):
        with sqlite3.connect(f"file:{RECORDER_DB}?mode=ro", uri=True) as db:
            return db.execute("SELECT COALESCE(MAX(seq), 0) FROM packets").fetchone()[0]

    def receipts_since(self, seq):
        with sqlite3.connect(f"file:{RECORDER_DB}?mode=ro", uri=True) as db:
            rows = db.execute(
                "SELECT body FROM packets WHERE seq > ? AND kind IN ('action_receipt','command_queued')"
                " ORDER BY epoch, seq", (seq,),
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def decide(self, title, reason, **facts):
        """Append a human-readable decision with its reason to the decision log."""
        entry = {"at": time.time(), "tick": facts.pop("tick", None), "title": title, "reason": reason,
                 "confidence": facts.pop("confidence", None), "action_ids": facts.pop("action_ids", []), **facts}
        with DECISIONS.open("a") as out:
            out.write(json.dumps(entry) + "\n")
        return entry

    def act(self, key, actions, reason, wait_ticks=3, cost_usd=0.0, confidence=0.8):
        """Send one batch exactly once. Returns the receipts seen for it."""
        known = self.ledger.execute("SELECT response, receipts FROM orders WHERE key=?", (key,)).fetchone()
        if known and known[1]:
            return json.loads(known[1])
        tick = self.tick()
        seq_before = self.last_seq()
        if not known:
            self.ledger.execute(
                "INSERT INTO orders (key, sent_at, tick, actions, reason) VALUES (?,?,?,?,?)",
                (key, time.time(), tick, json.dumps(actions), reason),
            )
            self.ledger.commit()
        ids = [f"{key}:{i}" for i in range(len(actions))]
        with ACTIONS.open("a") as out:
            for action_id, action in zip(ids, actions):
                out.write(json.dumps({"id": action_id, "tick_sent": tick, "type": action["kind"],
                                      "summary": reason, "cost_usd": cost_usd / len(actions), "status": "queued"}) + "\n")
        CONTROLLER.write_text(json.dumps({"state": "running", "cash_floor_usd": CASH_FLOOR_USD, "credit_limit_usd": 0}))
        body = {"actions": actions, "idempotency_key": key}
        reply = None
        for attempt in range(4):
            try:
                reply = self.http.post("/v1/company/actions", json=body)
                if reply.status_code in (429, 502, 503, 504):
                    time.sleep(0.4 * 2**attempt)
                    continue
                break
            except httpx.TransportError:
                time.sleep(0.4 * 2**attempt)
        if reply is None or reply.status_code != 200:
            detail = reply.text[:600] if reply is not None else "no response"
            self.ledger.execute("UPDATE orders SET response=? WHERE key=?", (f"ERROR {detail}", key))
            self.ledger.commit()
            raise RuntimeError(f"order {key} rejected: {detail}")
        self.ledger.execute("UPDATE orders SET response=? WHERE key=?", (reply.text, key))
        self.ledger.commit()
        deadline = tick + wait_ticks + 1
        receipts = []
        while True:
            receipts = self.receipts_since(seq_before)[:len(actions)]
            if len(receipts) >= len(actions) or self.tick() > deadline:
                break
            time.sleep(1.0)
        self.ledger.execute("UPDATE orders SET receipts=? WHERE key=?", (json.dumps(receipts), key))
        self.ledger.commit()
        with ACTIONS.open("a") as out:
            for action_id, receipt in zip(ids, receipts):
                data = receipt.get("data", {})
                out.write(json.dumps({"id": action_id, "status": "confirmed" if data.get("ok") else "failed",
                                      "receipt": {"tick": receipt.get("tick"), "ok": data.get("ok"),
                                                  "summary": data.get("summary")}}) + "\n")
        self.decide(key, reason, tick=tick, confidence=confidence, action_ids=ids,
                    receipts=[r.get("data", {}).get("summary") for r in receipts])
        return receipts
