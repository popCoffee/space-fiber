"""Run the collector and the query API in one process: `uv run python -m lake`.

One process on purpose: DuckDB allows a single writer process per file, so the
collector thread and the API threads share one instance (deploy with exactly 1 replica).
"""
from __future__ import annotations

import logging
import os
import signal
import threading

from ground.config import _load_dotenv

_load_dotenv()

from . import settings  # noqa: E402  (after .env is loaded)
from .api import serve  # noqa: E402
from .collector import Collector  # noqa: E402
from .store import open_private, open_public, restore, snapshot  # noqa: E402


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    for f in (settings.PUBLIC_DB, settings.PRIVATE_DB):
        logging.info("%s: %s", f.name, restore(f, settings.SNAPSHOT_DIR))
    pub, priv = open_public(settings.PUBLIC_DB), open_private(settings.PRIVATE_DB)
    stopping = threading.Event()

    def snapshots() -> None:
        while settings.SNAPSHOT_DIR and not stopping.wait(settings.SNAPSHOT_EVERY_S):
            try:
                snapshot(pub, settings.PUBLIC_DB, settings.SNAPSHOT_DIR)
                snapshot(priv, settings.PRIVATE_DB, settings.SNAPSHOT_DIR)
            except Exception as e:
                logging.warning("snapshot failed: %r", e)

    threading.Thread(target=snapshots, name="snapshots", daemon=True).start()
    col = Collector(pub, priv)
    threading.Thread(target=col.run, name="collector", daemon=True).start()
    agent = None
    if os.environ.get("SP_AGENT") == "1":
        from agents.banjoberg import Banjoberg
        agent = Banjoberg(pub, priv)
        threading.Thread(target=agent.run, name="banjoberg", daemon=True).start()
    ceo = None
    if os.environ.get("CEO_AGENT") == "1":
        from agents.ceo import CEO
        ceo = CEO(pub, priv)
        threading.Thread(target=ceo.run, name="ceo", daemon=True).start()
    operator = None
    if os.environ.get("CEO_OPERATOR") == "1":
        from agents.operator import Operator
        operator = Operator(pub, priv)
        threading.Thread(target=operator.run, name="operator", daemon=True).start()
    from lake.sentinel import Sentinel             # passive crisis watch: always on, no model calls
    from lake.evac import http_catalog              # debris watch + evacuation guard (EVAC_GUARD=0 turns the guard off)
    sentinel = Sentinel(pub, priv, ledger=(lambda t, a, r, w: operator.ledger(t, a, 0, r, w, "ledger/sentinel.md"))
                        if operator is not None else None, gateway=operator, fetch=http_catalog)
    threading.Thread(target=sentinel.run, name="sentinel", daemon=True).start()
    srv = serve(pub, priv, col, agent=agent, ceo=ceo, operator=operator, sentinel=sentinel)

    def shutdown(*_):
        col.stop.set()
        stopping.set()
        sentinel.stop.set()
        for a in (agent, ceo, operator):
            if a:
                a.stop.set()
        threading.Thread(target=srv.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    logging.info("Space-fiber Data Lake on :%s  db=%s  public_url=%s", settings.PORT, settings.PUBLIC_DB, settings.PUBLIC_URL)
    srv.serve_forever()
    pub.checkpoint(); priv.checkpoint()
    if settings.SNAPSHOT_DIR:
        snapshot(pub, settings.PUBLIC_DB, settings.SNAPSHOT_DIR)
        snapshot(priv, settings.PRIVATE_DB, settings.SNAPSHOT_DIR)


if __name__ == "__main__":
    main()
