"""Typed-ish HTTP client for the Space Race company plane.

Retry policy follows PROTOCOL_ICD §2: GETs, ws-ticket and idempotent action
batches retry with backoff; register and test-stand calls NEVER auto-retry.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import httpx

from .config import Config, load

RETRY_STATUS = {429, 502, 503, 504}
BACKOFF = (0.35, 0.8, 1.6)


class SpaceRaceError(RuntimeError):
    def __init__(self, status: int, body: Any):
        super().__init__(f"HTTP {status}: {body}")
        self.status, self.body = status, body


class Client:
    def __init__(self, cfg: Config | None = None, source: str = "daemon"):
        self.cfg = cfg or load()
        self.http = httpx.Client(
            base_url=self.cfg.api_url,
            headers={
                "Authorization": f"Bearer {self.cfg.token}",
                "Accept-Encoding": "gzip",
                "X-Spacerace-Source": source,
            },
            timeout=20.0,
        )

    # -- transport -------------------------------------------------------
    def _req(self, method: str, path: str, *, retry: bool, **kw) -> Any:
        attempts = len(BACKOFF) + 1 if retry else 1
        for i in range(attempts):
            try:
                r = self.http.request(method, path, **kw)
            except httpx.TransportError:
                if i + 1 >= attempts:
                    raise
                time.sleep(BACKOFF[i])
                continue
            if r.status_code in RETRY_STATUS and i + 1 < attempts:
                time.sleep(float(r.headers.get("Retry-After", BACKOFF[i])))
                continue
            try:
                body = r.json()
            except ValueError:
                body = r.text
            if r.status_code >= 400:
                raise SpaceRaceError(r.status_code, body)
            return body
        raise AssertionError("unreachable")

    def get(self, path: str, **params) -> Any:
        return self._req("GET", path, retry=True, params=params or None)

    # -- $0 reads --------------------------------------------------------
    def health(self): return self.get("/v1/health")
    def whoami(self): return self.get("/v1/company/whoami")
    def catalog(self): return self.get("/v1/catalog")
    def stream(self, after_seq: int, limit: int = 1000): return self.get("/v1/company/stream", after_seq=after_seq, limit=limit)
    def macro(self): return self.get("/v1/market/macro")
    def orderbook(self, **f): return self.get("/v1/market/orderbook", **f)
    def rfps(self): return self.get("/v1/rfps")
    def leaderboard(self): return self.get("/v1/leaderboard")

    def ws_ticket(self) -> str:
        return self._req("POST", "/v1/company/ws-ticket", retry=True)["ticket"]

    # -- metered / irreversible -----------------------------------------
    def telemetry(self, compact: bool = True):
        """Cold-recovery resync only. Metered: 2 compact / 16 ticks free."""
        return self.get("/v1/company/telemetry", compact=1 if compact else 0)

    def actions(self, actions: list[dict], idempotency_key: str | None = None, *,
                why: str | None = None, actor: str | None = None, **lineage) -> Any:
        """Enqueue actions. SPENDS IN-SIM RESOURCES. 200 == queued, not executed.

        Pass `why="..."` (and optionally actor=, expected=, inputs=, parent_id=, entity_ids=) to record
        the decision in the Banjoberg Terminal so it can be traced to its outcome with SQL.
        """
        key = idempotency_key or deterministic_key(actions)
        resp = self._req("POST", "/v1/company/actions", retry=True,
                         json={"idempotency_key": key, "actions": actions})
        if why:
            record_decision(actor or self.http.headers.get("X-Spacerace-Source", "unknown"),
                            ", ".join(a.get("kind", "?") for a in actions), why,
                            action_kinds=[a.get("kind") for a in actions], **lineage)
        return resp

    def test_stand_flight(self, body: dict) -> Any:
        """$2,000 per completed run. Never auto-retried."""
        return self._req("POST", "/v1/company/test-stand/flight", retry=False, json=body)

    def test_stand_autonomy(self, body: dict) -> Any:
        """$750 per completed run. Never auto-retried."""
        return self._req("POST", "/v1/company/test-stand/autonomy", retry=False, json=body)


def deterministic_key(actions: list[dict], salt: str = "") -> str:
    blob = json.dumps(actions, sort_keys=True) + salt
    return "space-fiber-" + hashlib.sha256(blob.encode()).hexdigest()[:24]


def record_decision(actor: str, decision: str, rationale: str, **fields) -> int | None:
    """Log a decision and its reason to the Banjoberg Terminal. Best effort: never raises, never blocks a flight.

    Needs LAKE_PUBLIC_URL and LAKE_INTERNAL_KEY in the environment. Returns the decision id (use it as
    parent_id on follow-up decisions to chain them).
    """
    import os
    url, key = os.environ.get("LAKE_PUBLIC_URL"), os.environ.get("LAKE_INTERNAL_KEY")
    if not (url and key):
        return None
    try:
        r = httpx.post(f"{url.rstrip('/')}/v1/decisions", headers={"X-API-Key": key}, timeout=4.0,
                       json={"actor": actor, "decision": decision, "rationale": rationale, **fields})
        return r.json().get("decision_id")
    except Exception:
        return None
