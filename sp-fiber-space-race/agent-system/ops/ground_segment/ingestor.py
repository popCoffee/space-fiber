"""Keeps a WebSocket open to the match and writes every packet to SQLite."""
import asyncio, json, logging
import httpx, websockets
from .config import API, HEADERS
from . import store

log = logging.getLogger("ingestor")

async def backfill(http, db, epoch, after):
    while True:
        r = await http.get("/v1/company/stream", params={"after_seq": after, "limit": 1000})
        if r.status_code == 429:
            await asyncio.sleep(1); continue
        r.raise_for_status()
        body = r.json()
        if "packets" not in body:   # seen during a server restart
            log.warning("unexpected stream reply: %s", str(body)[:200]); return
        if body.get("stream_epoch", epoch) != epoch:
            return
        pk = body["packets"]
        store.save(db, epoch, pk)
        if not pk or not body.get("has_more"):
            return
        after = pk[-1]["seq"]

async def session(http, db):
    r = await http.post("/v1/company/ws-ticket"); r.raise_for_status()
    stored_epoch, seq = store.get_cursor(db)
    url = f"{API.replace('http', 'ws', 1)}/ws/company/stream?ticket={r.json()['ticket']}&after_seq={seq}"
    async with websockets.connect(url, max_size=None, ping_interval=20) as ws:
        epoch, buf = None, None
        while True:
            # The pulse arrives every tick; a minute of silence means a dead link.
            msg = json.loads(await asyncio.wait_for(ws.recv(), 60))
            if msg["kind"] == "hello":
                epoch = msg["stream_epoch"]
                if stored_epoch is not None and (epoch != stored_epoch or msg["latest_seq"] < seq):
                    store.note_gap(db, epoch, f"epoch/seq reset: had {stored_epoch}/{seq}, now {epoch}/{msg['latest_seq']}")
                    with db: store.set_cursor(db, epoch, 0)
                    seq = 0
                    await backfill(http, db, epoch, 0)
                evicted = msg.get("buffer_evicted_before_seq")
                if evicted is not None and evicted > seq + 1:
                    store.note_gap(db, epoch, f"lost seq {seq + 1}..{evicted - 1}")
                log.info("connected epoch=%s latest_seq=%s tick=%s", epoch, msg["latest_seq"], msg["current_tick"])
            elif msg["kind"] == "stream_lagged":
                log.warning("lagged, skipped=%s", msg["skipped"])
                await backfill(http, db, epoch, store.get_cursor(db)[1])
            else:
                last = store.get_cursor(db)[1]
                if msg["seq"] > last + 1 and last:
                    await backfill(http, db, epoch, last)
                store.save(db, epoch, [msg])
                if msg["kind"] != "telemetry_pulse":
                    log.info("%s t=%s %s", msg["kind"], msg["tick"], json.dumps(msg["data"])[:300])

async def run():
    db, delay = store.connect(), 0.5
    async with httpx.AsyncClient(base_url=API, headers=HEADERS, timeout=15) as http:
        while True:
            t0 = asyncio.get_running_loop().time()
            try:
                await session(http, db)
            except (OSError, asyncio.TimeoutError, httpx.HTTPError, websockets.WebSocketException) as e:
                log.warning("disconnected: %s: %s", type(e).__name__, str(e).split("?")[0][:200])
            except Exception:   # never let one bad message stop the recorder
                log.exception("session error, reconnecting")
            if asyncio.get_running_loop().time() - t0 > 30: delay = 0.5
            await asyncio.sleep(delay); delay = min(5, delay * 2)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    asyncio.run(run())
