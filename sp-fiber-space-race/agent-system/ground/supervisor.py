"""Long-running ground segment: ingestor + control daemon + /status in one process.

    uv run python -m ground.supervisor            # local
    python -m ground.supervisor                   # in the container

Env:
  STATUS_PORT   default 8080
  DAEMON_LIVE   "1" to let the control daemon POST actions (spends money). Default 0 = dry run.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import threading
import time
from http.server import ThreadingHTTPServer

from .ingestor import Ingestor

log = logging.getLogger("supervisor")


def _status_server(port: int) -> None:
    from .status import H
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()


def _daemon_loop(live: bool, stop: threading.Event) -> None:
    from daemon.control import Daemon
    while not stop.is_set():
        try:
            d = Daemon(live=live)
            log.info("control daemon started (live=%s, home=%s)", live, d.home)
            while not stop.is_set():
                try:
                    d.tick()
                except Exception:
                    log.exception("daemon tick failed")
                stop.wait(1.0)
        except Exception:
            log.exception("daemon init failed; retrying in 5s")
            stop.wait(5.0)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    port = int(os.environ.get("STATUS_PORT", "8080"))
    live = os.environ.get("DAEMON_LIVE", "0") == "1"
    if live:
        log.warning("DAEMON_LIVE=1: control daemon WILL spend in-sim cash")

    threading.Thread(target=_status_server, args=(port,), daemon=True, name="status").start()
    log.info("status on :%d/status", port)

    stop = threading.Event()
    threading.Thread(target=_daemon_loop, args=(live, stop), daemon=True, name="daemon").start()

    ing = Ingestor()
    loop = asyncio.new_event_loop()

    def _shutdown(*_):
        log.info("shutting down")
        stop.set()
        ing.stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _shutdown)
    while not ing.stop.is_set():
        try:
            loop.run_until_complete(ing.run())
        except Exception:
            log.exception("ingestor crashed; restarting in 2s")
            time.sleep(2)


if __name__ == "__main__":
    main()
