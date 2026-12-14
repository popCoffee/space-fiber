"""Market the data lake inside the game: a P2P service listing plus a public broadcast.

    uv run python -m lake.listing                      # dry run: print the action batch
    uv run python -m lake.listing --live --i-understand-this-is-public   # HUMAN DECISION

Both actions are public and visible to every team. Outcomes arrive as `action_receipt`
packets on the company stream (HTTP 200 only means queued).
"""
from __future__ import annotations

import json
import sys

from ground.config import _load_dotenv

_load_dotenv()

from . import settings  # noqa: E402

LISTING_VERSION = "v1"   # bump to publish a changed listing (it feeds the idempotency key)


def actions(node_id: str = "earth") -> list[dict]:
    """The fixed fallback copy. In production the Banjoberg agent writes its own (agents/banjoberg.py)."""
    u, p = settings.PUBLIC_URL, settings.PRICE_PER_QUERY_USD
    pitch = (f"BANJOBERG TERMINAL, Bloomberg for space: full telemetry history of every company plus all market "
             f"data as SQL over HTTPS. The server forgets after 16 ticks; we keep it. ${p:g}/query prepaid by P2P "
             f"contract, no ingestor or DB to run.")
    return [
        {"kind": "publish_service_listing", "service_kind": "survey_intel", "node_id": node_id, "unit_price": p,
         "capacity": 100000.0, "description": f"{pitch} Docs: GET {u}/"},
        {"kind": "send_comms", "recipient_id": None, "topic": "banjoberg", "body": f"{pitch} How to buy: GET {u}/"},
    ]


def main(argv: list[str]) -> None:
    batch = actions()
    key = f"banjoberg-listing-{LISTING_VERSION}"
    print(json.dumps({"idempotency_key": key, "actions": batch}, indent=2))
    if "--live" not in argv or "--i-understand-this-is-public" not in argv:
        print("\nDRY RUN. Nothing sent. Add --live --i-understand-this-is-public to publish.")
        return
    if "localhost" in settings.PUBLIC_URL:
        raise SystemExit("LAKE_PUBLIC_URL is not set; refusing to advertise localhost.")
    from ground.client import Client
    print(Client(source="lake").actions(batch, idempotency_key=key))
    print("Queued. Watch the company stream for the two action_receipt packets.")


if __name__ == "__main__":
    main(sys.argv[1:])
