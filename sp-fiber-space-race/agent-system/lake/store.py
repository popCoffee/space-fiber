"""DuckDB OLAP store for the Space-fiber Data Lake.

Two separate database files, on purpose:

- PUBLIC  (lake.duckdb):  everything scraped from the match server's public
  feeds. This is the only file customer SQL can ever touch.
- PRIVATE (private.duckdb): our own company stream, API keys and the billing
  ledger. Never attached to the public instance.
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Iterable

import duckdb

PUBLIC_SCHEMA = """
CREATE TABLE IF NOT EXISTS ticks (
  tick BIGINT PRIMARY KEY, observed_at TIMESTAMP DEFAULT now(),
  companies INTEGER, paused BOOLEAN
);
-- Every item from every public feed, verbatim. Snapshot feeds get one row per
-- (source, tick, item_id); event feeds (trades, comms) one row per item ever.
CREATE TABLE IF NOT EXISTS raw_events (
  source VARCHAR NOT NULL, tick BIGINT NOT NULL, item_id VARCHAR NOT NULL,
  payload JSON NOT NULL, ingested_at TIMESTAMP DEFAULT now(),
  PRIMARY KEY (source, tick, item_id)
);
CREATE TABLE IF NOT EXISTS leaderboard (
  tick BIGINT NOT NULL, company_id VARCHAR NOT NULL, name VARCHAR, rank INTEGER,
  net_economic_value DOUBLE, cash DOUBLE, escrowed_cash DOUBLE, credit_debt DOUBLE,
  fleet_value DOUBLE, infrastructure_value DOUBLE, inventory_value DOUBLE,
  assembly_count INTEGER, rud_count INTEGER, earth_orbit_achieved BOOLEAN,
  rfp_wins INTEGER, contracts_completed INTEGER, utility_revenue DOUBLE,
  reliability_score DOUBLE, score JSON,
  PRIMARY KEY (tick, company_id)
);
CREATE TABLE IF NOT EXISTS macro_sectors (
  tick BIGINT NOT NULL, sector_id VARCHAR NOT NULL, base_price_usd DOUBLE,
  clearing_price_usd DOUBLE, demand_capacity DOUBLE, saturation_ratio DOUBLE,
  tick_world_supply DOUBLE, unit_label VARCHAR,
  PRIMARY KEY (tick, sector_id)
);
CREATE TABLE IF NOT EXISTS spot_prices (
  tick BIGINT NOT NULL, hub VARCHAR NOT NULL, commodity VARCHAR NOT NULL,
  price DOUBLE, detail JSON,
  PRIMARY KEY (tick, hub, commodity)
);
-- Honest coverage: stretches where we could not have seen every event (poll gap wider than the server's memory).
CREATE TABLE IF NOT EXISTS coverage_gaps (
  source VARCHAR NOT NULL, from_tick BIGINT NOT NULL, to_tick BIGINT NOT NULL, note VARCHAR,
  PRIMARY KEY (source, from_tick)
);
CREATE OR REPLACE VIEW orders AS
  SELECT tick, item_id AS order_id, payload->>'company_id' AS company_id,
         payload->>'node_id' AS node_id, payload->>'commodity' AS commodity,
         payload->>'side' AS side, CAST(payload->>'limit_price' AS DOUBLE) AS limit_price,
         CAST(payload->>'quantity' AS DOUBLE) AS quantity, payload
  FROM raw_events WHERE source = 'orderbook_order';
CREATE OR REPLACE VIEW trades AS
  SELECT tick, item_id AS trade_id, payload->>'node_id' AS node_id,
         payload->>'commodity' AS commodity, payload->>'buyer_id' AS buyer_id,
         payload->>'seller_id' AS seller_id, CAST(payload->>'price' AS DOUBLE) AS price,
         CAST(payload->>'quantity' AS DOUBLE) AS quantity, payload
  FROM raw_events WHERE source = 'trade';
CREATE OR REPLACE VIEW comms AS
  SELECT tick, item_id AS message_id, payload->>'sender_id' AS sender_id,
         payload->>'topic' AS topic, payload->>'body' AS body, payload
  FROM raw_events WHERE source = 'comms';
CREATE OR REPLACE VIEW listings AS
  SELECT tick, item_id AS listing_id, payload->>'company_id' AS company_id,
         payload->>'service_kind' AS service_kind, payload->>'node_id' AS node_id,
         CAST(payload->>'unit_price' AS DOUBLE) AS unit_price,
         CAST(payload->>'capacity' AS DOUBLE) AS capacity,
         payload->>'description' AS description, payload
  FROM raw_events WHERE source = 'listing';
CREATE OR REPLACE VIEW rfps AS
  SELECT tick, item_id AS rfp_id, payload FROM raw_events WHERE source = 'rfp';
CREATE OR REPLACE VIEW consortiums AS
  SELECT tick, item_id AS consortium_id, payload FROM raw_events WHERE source = 'consortium';
CREATE OR REPLACE VIEW public_utilities AS
  SELECT tick, item_id AS utility_id, payload FROM raw_events WHERE source = 'public_utility';
CREATE OR REPLACE VIEW shocks AS
  SELECT tick, item_id AS shock_id, payload FROM raw_events WHERE source IN ('active_shock', 'recent_impact');
"""

PRIVATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS company_packets (
  stream_epoch BIGINT NOT NULL, seq BIGINT NOT NULL, tick BIGINT, kind VARCHAR,
  data JSON, ingested_at TIMESTAMP DEFAULT now(),
  PRIMARY KEY (stream_epoch, seq)
);
CREATE TABLE IF NOT EXISTS kv (k VARCHAR PRIMARY KEY, v VARCHAR);
CREATE TABLE IF NOT EXISTS api_keys (
  key_hash VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL,
  created_at TIMESTAMP DEFAULT now(), source VARCHAR
);
CREATE SEQUENCE IF NOT EXISTS ledger_seq;
CREATE TABLE IF NOT EXISTS ledger (
  id BIGINT PRIMARY KEY DEFAULT nextval('ledger_seq'), company_id VARCHAR NOT NULL,
  delta BIGINT NOT NULL, reason VARCHAR NOT NULL, ref VARCHAR,
  created_at TIMESTAMP DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ledger_ref ON ledger(reason, ref);
CREATE TABLE IF NOT EXISTS contracts_seen (
  contract_id VARCHAR PRIMARY KEY, status VARCHAR, proposer_id VARCHAR,
  payment DOUBLE, first_tick BIGINT, last_tick BIGINT, payload JSON
);
CREATE SEQUENCE IF NOT EXISTS intel_seq;
-- Internal updates rivals send us in exchange for a discount. UNVERIFIED: treat as claims, not facts.
CREATE TABLE IF NOT EXISTS intel (
  id BIGINT PRIMARY KEY DEFAULT nextval('intel_seq'), company_id VARCHAR NOT NULL, tick BIGINT,
  kind VARCHAR, payload JSON, discount_pct INTEGER, rated_tick BIGINT, reason VARCHAR,
  created_at TIMESTAMP DEFAULT now()
);
CREATE SEQUENCE IF NOT EXISTS alert_seq;
-- Things a human wants to hear about at once: purchases, contract proposals, signups, intel.
CREATE TABLE IF NOT EXISTS alerts (
  id BIGINT PRIMARY KEY DEFAULT nextval('alert_seq'), tick BIGINT, kind VARCHAR NOT NULL, company_id VARCHAR,
  message VARCHAR NOT NULL, usd DOUBLE, ref VARCHAR, delivered BOOLEAN DEFAULT false, created_at TIMESTAMP DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS alerts_ref ON alerts(kind, ref);
-- Banjoberg Messenger. PRIVATE: only our internal key can query these. Customers see only their own
-- messages through the API.
CREATE SEQUENCE IF NOT EXISTS message_seq;
CREATE TABLE IF NOT EXISTS messages (
  id BIGINT PRIMARY KEY DEFAULT nextval('message_seq'), tick BIGINT, sender_id VARCHAR NOT NULL,
  recipient_id VARCHAR NOT NULL, topic VARCHAR, body VARCHAR NOT NULL,
  status VARCHAR DEFAULT 'queued',          -- queued | relayed | blocked | failed
  relayed_tick BIGINT, created_at TIMESTAMP DEFAULT now()
);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS chat_id BIGINT;       -- set for chat messages (recipient_id = 'chat')
CREATE SEQUENCE IF NOT EXISTS chat_seq;
CREATE TABLE IF NOT EXISTS chats (
  id BIGINT PRIMARY KEY DEFAULT nextval('chat_seq'), name VARCHAR NOT NULL, purpose VARCHAR,
  created_by VARCHAR NOT NULL, tick BIGINT, created_at TIMESTAMP DEFAULT now()
);
CREATE TABLE IF NOT EXISTS chat_members (
  chat_id BIGINT NOT NULL, company_id VARCHAR NOT NULL, added_by VARCHAR, tick BIGINT,
  PRIMARY KEY (chat_id, company_id)
);
CREATE TABLE IF NOT EXISTS entitlements (
  company_id VARCHAR NOT NULL, product VARCHAR NOT NULL, contract_id VARCHAR, tick BIGINT, usd DOUBLE,
  PRIMARY KEY (company_id, product)
);
CREATE TABLE IF NOT EXISTS relay_blocklist (company_id VARCHAR PRIMARY KEY, tick BIGINT);
CREATE TABLE IF NOT EXISTS query_log (
  created_at TIMESTAMP DEFAULT now(), company_id VARCHAR, sql VARCHAR, ok BOOLEAN,
  rows BIGINT, ms DOUBLE, error VARCHAR
);
"""

# What customers are told exists (name -> description). Everything is public-feed data.
DATASETS = {
    "ticks": "One row per sim tick we observed (wall-clock timestamp, company count).",
    "leaderboard": "Full NEV leaderboard for every company at every sampled tick (the server only shows 'now').",
    "macro_sectors": "Earth export demand curves per sector per tick: clearing price, saturation, world supply.",
    "spot_prices": "Earth and hub spot prices per commodity per sampled tick.",
    "orders": "Resting P2P limit orders, snapshotted every observed tick.",
    "trades": "Every uniform-price batch trade ever cleared (server forgets after 16 ticks).",
    "comms": "Every public broadcast ever sent (server forgets after 16 ticks).",
    "listings": "P2P service listings, snapshotted per sampled tick.",
    "rfps": "Sealed-bid RFPs, snapshotted per sampled tick (payload JSON).",
    "consortiums": "Consortium proposals, snapshotted per sampled tick (payload JSON).",
    "public_utilities": "Public utility tariffs, snapshotted per sampled tick (payload JSON).",
    "shocks": "Active macro shocks / recent impacts from the catalog (payload JSON).",
    "coverage_gaps": "Tick ranges where our polling could have missed events. Empty means nothing was missed.",
    "raw_events": "Verbatim JSON of every item above, keyed by (source, tick, item_id).",
}


class Store:
    """Thin thread-safe wrapper: one DuckDB instance, a write lock, per-thread cursors."""

    def __init__(self, path: Path | str, schema: str, *, sandbox: bool = False):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = duckdb.connect(str(path))
        self.conn.execute(schema)
        if sandbox:
            # Customer SQL runs on this instance: no filesystem / network / extensions.
            self.conn.execute("SET enable_external_access = false")
            self.conn.execute("SET autoinstall_known_extensions = false")
            self.conn.execute("SET autoload_known_extensions = false")
            self.conn.execute("SET memory_limit = '1GB'")
            self.conn.execute("SET lock_configuration = true")
        self.lock = threading.RLock()
        self._tx: duckdb.DuckDBPyConnection | None = None

    def cursor(self) -> duckdb.DuckDBPyConnection:
        return self.conn.cursor()

    @contextlib.contextmanager
    def transaction(self):
        """Group writes into one commit. Matters on network disks, where every commit is an fsync."""
        with self.lock:
            if self._tx is not None:      # nested: join the outer transaction
                yield
                return
            cur = self.conn.cursor()
            cur.execute("BEGIN")
            self._tx = cur
            try:
                yield
                cur.execute("COMMIT")
            except BaseException:
                with contextlib.suppress(duckdb.Error):
                    cur.execute("ROLLBACK")
                raise
            finally:
                self._tx = None

    def write(self, sql: str, params: Iterable[Any] | None = None):
        with self.lock:
            cur = self._tx or self.conn.cursor()
            return cur.execute(sql, list(params) if params is not None else None)

    def writemany(self, sql: str, rows: list[tuple]) -> None:
        if rows:
            with self.transaction():
                self._tx.executemany(sql, rows)

    def one(self, sql: str, params: Iterable[Any] | None = None):
        row = self.cursor().execute(sql, list(params) if params is not None else None).fetchone()
        return row[0] if row else None

    def checkpoint(self) -> None:
        with self.lock:
            self.conn.execute("CHECKPOINT")


def open_public(path: Path | str) -> Store:
    return Store(path, PUBLIC_SCHEMA, sandbox=True)


def open_private(path: Path | str) -> Store:
    from .lineage import LINEAGE_SCHEMA
    return Store(path, PRIVATE_SCHEMA + LINEAGE_SCHEMA, sandbox=True)   # internal agents run SQL here too: no file/network access


def put_raw(store: Store, source: str, tick: int, items: list[tuple[str, Any]]) -> None:
    store.writemany(
        "INSERT OR IGNORE INTO raw_events(source, tick, item_id, payload) VALUES (?,?,?,?)",
        [(source, tick, str(i), json.dumps(p)) for i, p in items],
    )


def restore(live: Path, snapshot_dir: Path | None) -> str:
    """Before opening: bring back the last snapshot if this replica has no live file yet."""
    live.parent.mkdir(parents=True, exist_ok=True)
    snap = snapshot_dir / live.name if snapshot_dir else None
    if live.exists() or not (snap and snap.exists()):
        return "kept live file" if live.exists() else "fresh database"
    shutil.copyfile(snap, live)
    try:
        duckdb.connect(str(live), read_only=True).close()
        return f"restored {snap} ({snap.stat().st_size} bytes)"
    except duckdb.Error as e:          # never let a bad snapshot stop the service
        live.rename(live.with_suffix(f".corrupt-{int(time.time())}"))
        return f"snapshot unreadable ({e}); starting fresh"


def snapshot(store: Store, live: Path, snapshot_dir: Path) -> None:
    """Copy the database file to durable storage. Holding the write lock makes the copy consistent."""
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    tmp = snapshot_dir / f"{live.name}.tmp-{os.getpid()}"
    with store.lock:
        try:
            store.conn.cursor().execute("CHECKPOINT")
        except duckdb.Error:
            pass                        # a reader is mid-query; the file is still consistent as of the last checkpoint
        shutil.copyfile(live, tmp)
    os.replace(tmp, snapshot_dir / live.name)


class WriteQueue:
    """Event queue between the fetchers and the database.

    Fetchers enqueue write operations and return at once; one writer drains them in batches, one
    commit per batch. A slow disk or a long customer query can no longer delay the next poll, and
    nothing is dropped: when the queue is full the fetcher waits (counted as backpressure).
    Same write()/writemany() interface as Store, so feed code does not care which it is given.
    """

    def __init__(self, store: Store, maxsize: int = 20000):
        self.store, self.q = store, queue.Queue(maxsize=maxsize)
        self.stats = {"enqueued": 0, "written": 0, "batches": 0, "max_depth": 0, "backpressure": 0, "errors": 0}

    def _put(self, op) -> None:
        try:
            self.q.put_nowait(op)
        except queue.Full:
            self.stats["backpressure"] += 1
            self.q.put(op)
        self.stats["enqueued"] += 1
        self.stats["max_depth"] = max(self.stats["max_depth"], self.q.qsize())

    def write(self, sql: str, params: Iterable[Any] | None = None) -> None:
        self._put((sql, [tuple(params)] if params is not None else [()]))

    def writemany(self, sql: str, rows: list[tuple]) -> None:
        if rows:
            self._put((sql, rows))

    def drain(self, wait_s: float = 0.0) -> int:
        """Write everything queued right now as one transaction. Returns operations written."""
        ops = []
        try:
            ops.append(self.q.get(timeout=wait_s) if wait_s else self.q.get_nowait())
            while len(ops) < 5000:
                ops.append(self.q.get_nowait())
        except queue.Empty:
            pass
        if not ops:
            return 0
        try:
            with self.store.transaction():
                for sql, rows in ops:
                    self.store._tx.executemany(sql, rows)
            self.stats["written"] += len(ops)
            self.stats["batches"] += 1
        except Exception:
            self.stats["errors"] += 1
            raise
        finally:
            for _ in ops:
                self.q.task_done()
        return len(ops)

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set() or not self.q.empty():
            try:
                self.drain(wait_s=0.5)
            except Exception as e:   # keep the writer alive; the failed batch is counted in stats
                logging.getLogger("lake.writer").warning("batch failed: %r", e)
