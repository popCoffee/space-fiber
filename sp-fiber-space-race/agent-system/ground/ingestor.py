"""Persistent WebSocket stream ingestor (PROTOCOL_ICD §4).

    uv run python -m ground.ingestor

- mints a fresh single-use ws-ticket per connection
- resumes with after_seq=<last persisted seq>
- handles hello epoch resets, buffer eviction, and stream_lagged backfill
- reconnects with capped exponential backoff (0.5 -> 1 -> 2 -> 5 s)
"""
from __future__ import annotations

import asyncio
import json
import logging
import signal

import websockets

from . import db
from .client import Client

log = logging.getLogger("ingestor")
BACKOFF = (0.5, 1.0, 2.0, 5.0)


class Ingestor:
    def __init__(self, client: Client | None = None):
        self.client = client or Client(source="daemon")
        self.conn = db.connect(self.client.cfg.db_path)
        cur = db.get_cursor(self.conn)
        self.epoch, self.last_seq = cur if cur else (0, 0)
        self.stop = asyncio.Event()

    # -- gap recovery ----------------------------------------------------
    def backfill(self) -> int:
        n = 0
        while True:
            page = self.client.stream(after_seq=self.last_seq, limit=1000)
            epoch = page.get("stream_epoch", self.epoch)
            for p in page.get("packets", []):
                if db.store_packet(self.conn, epoch, p):
                    n += 1
                self.last_seq = max(self.last_seq, p["seq"])
            self.epoch = epoch
            if not page.get("has_more"):
                return n

    def on_hello(self, hello: dict) -> None:
        epoch, latest = hello.get("stream_epoch", 0), hello.get("latest_seq", 0)
        if epoch != self.epoch or latest < self.last_seq:
            log.warning("stream epoch reset %s->%s (latest %s < stored %s); restarting cursor",
                        self.epoch, epoch, latest, self.last_seq)
            db.log_epoch(self.conn, f"epoch {self.epoch}->{epoch}", hello)
            self.epoch, self.last_seq = epoch, 0
            db.set_cursor(self.conn, epoch, 0)
        evicted = hello.get("buffer_evicted_before_seq")
        if evicted is not None and evicted > self.last_seq + 1:
            log.error("GAP: packets %s..%s evicted from server RAM", self.last_seq + 1, evicted - 1)
            db.log_epoch(self.conn, f"gap {self.last_seq + 1}..{evicted - 1}", hello)
        log.info("hello tick=%s epoch=%s latest_seq=%s (stored %s)",
                 hello.get("current_tick"), epoch, latest, self.last_seq)

    # -- main loop -------------------------------------------------------
    async def run(self) -> None:
        attempt = 0
        while not self.stop.is_set():
            try:
                ticket = await asyncio.to_thread(self.client.ws_ticket)
                url = f"{self.client.cfg.ws_url}/ws/company/stream?ticket={ticket}&after_seq={self.last_seq}"
                async with websockets.connect(url, max_size=32 * 1024 * 1024, ping_interval=20) as ws:
                    attempt = 0
                    async for raw in ws:
                        msg = json.loads(raw)
                        kind = msg.get("kind")
                        if kind == "hello":
                            self.on_hello(msg)
                        elif kind == "stream_lagged":
                            log.warning("stream_lagged skipped=%s; backfilling", msg.get("skipped"))
                            n = await asyncio.to_thread(self.backfill)
                            log.info("backfilled %d packets", n)
                        elif "seq" in msg:
                            if db.store_packet(self.conn, self.epoch, msg):
                                self.last_seq = max(self.last_seq, msg["seq"])
                                if kind != "telemetry_pulse":
                                    log.info("tick=%s seq=%s %s", msg.get("tick"), msg["seq"], kind)
                        if self.stop.is_set():
                            break
            except (OSError, websockets.WebSocketException) as e:
                delay = BACKOFF[min(attempt, len(BACKOFF) - 1)]
                attempt += 1
                log.warning("ws disconnected (%s); reconnecting in %.1fs", e, delay)
                await asyncio.sleep(delay)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ing = Ingestor()
    loop = asyncio.new_event_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, ing.stop.set)
    loop.run_until_complete(ing.run())


if __name__ == "__main__":
    main()
