"""SQLite WAL store. Every stream packet keyed by (stream_epoch, seq).

Derived tables (flights, receipts, events, geoscan cells, telemetry) are
written in the same transaction as the raw packet so they never drift.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
CREATE TABLE IF NOT EXISTS cursor (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  stream_epoch INTEGER NOT NULL,
  last_seq INTEGER NOT NULL,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS packets (
  stream_epoch INTEGER NOT NULL,
  seq INTEGER NOT NULL,
  tick INTEGER,
  kind TEXT NOT NULL,
  data TEXT NOT NULL,
  received_at TEXT DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (stream_epoch, seq)
);
CREATE INDEX IF NOT EXISTS packets_kind_tick ON packets(kind, tick);
CREATE TABLE IF NOT EXISTS epoch_log (
  at TEXT DEFAULT CURRENT_TIMESTAMP, note TEXT, hello TEXT
);
CREATE TABLE IF NOT EXISTS telemetry (
  tick INTEGER PRIMARY KEY, cash REAL, credit_debt REAL, weather TEXT,
  clearance TEXT, wind_shear_ms REAL, in_transit INTEGER, queue_len INTEGER,
  assemblies TEXT
);
CREATE TABLE IF NOT EXISTS receipts (
  stream_epoch INTEGER, seq INTEGER, tick INTEGER, ok INTEGER, summary TEXT,
  created_id TEXT, data TEXT, PRIMARY KEY (stream_epoch, seq)
);
CREATE TABLE IF NOT EXISTS flights (
  id TEXT PRIMARY KEY, tick INTEGER, assembly_id TEXT, phase TEXT,
  outcome TEXT, diagnostic TEXT, apo_m REAL, peri_m REAL, data TEXT
);
CREATE TABLE IF NOT EXISTS events (
  stream_epoch INTEGER, seq INTEGER, tick INTEGER, severity TEXT,
  category TEXT, message TEXT, PRIMARY KEY (stream_epoch, seq)
);
CREATE TABLE IF NOT EXISTS geoscan_cells (
  body_id TEXT, lat_deg REAL, lon_deg REAL, scanned_tick INTEGER,
  noise_sigma REAL, grades TEXT, slope_deg REAL, boulder REAL, data TEXT,
  PRIMARY KEY (body_id, lat_deg, lon_deg, scanned_tick)
);
CREATE TABLE IF NOT EXISTS order_fills (
  id TEXT PRIMARY KEY, tick INTEGER, node_id TEXT, commodity TEXT,
  buyer_id TEXT, seller_id TEXT, price REAL, quantity REAL
);
CREATE TABLE IF NOT EXISTS dms (
  id TEXT PRIMARY KEY, tick INTEGER, sender_id TEXT, topic TEXT, body TEXT
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def get_cursor(conn) -> tuple[int, int] | None:
    row = conn.execute("SELECT stream_epoch, last_seq FROM cursor WHERE id=1").fetchone()
    return (row[0], row[1]) if row else None


def set_cursor(conn, epoch: int, seq: int) -> None:
    conn.execute(
        "INSERT INTO cursor(id, stream_epoch, last_seq) VALUES (1, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET stream_epoch=excluded.stream_epoch, "
        "last_seq=excluded.last_seq, updated_at=CURRENT_TIMESTAMP",
        (epoch, seq),
    )


def log_epoch(conn, note: str, hello: dict) -> None:
    conn.execute("INSERT INTO epoch_log(note, hello) VALUES (?, ?)", (note, json.dumps(hello)))


def store_packet(conn, epoch: int, pkt: dict[str, Any]) -> bool:
    """Persist one packet + derived rows atomically. Returns False if duplicate."""
    seq, tick, kind, data = pkt["seq"], pkt.get("tick"), pkt["kind"], pkt.get("data") or {}
    conn.execute("BEGIN")
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO packets(stream_epoch, seq, tick, kind, data) VALUES (?,?,?,?,?)",
            (epoch, seq, tick, kind, json.dumps(data)),
        )
        if cur.rowcount == 0:
            conn.execute("ROLLBACK")
            return False
        _derive(conn, epoch, seq, tick, kind, data)
        prev = get_cursor(conn)
        if prev is None or prev[0] != epoch or seq > prev[1]:
            set_cursor(conn, epoch, seq)
        conn.execute("COMMIT")
        return True
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _derive(conn, epoch, seq, tick, kind, d) -> None:
    if kind == "telemetry_pulse":
        w = d.get("home_weather") or {}
        conn.execute(
            "INSERT OR REPLACE INTO telemetry VALUES (?,?,?,?,?,?,?,?,?)",
            (d.get("tick", tick), d.get("cash"), d.get("credit_debt"), json.dumps(w),
             w.get("clearance"), w.get("wind_shear_ms"), d.get("in_transit_count"),
             d.get("command_queue_len"), json.dumps(d.get("assemblies", []))),
        )
    elif kind == "action_receipt":
        conn.execute(
            "INSERT OR IGNORE INTO receipts VALUES (?,?,?,?,?,?,?)",
            (epoch, seq, tick, int(bool(d.get("ok"))), d.get("summary"), d.get("created_id"), json.dumps(d)),
        )
    elif kind == "flight_playback":
        conn.execute(
            "INSERT OR REPLACE INTO flights VALUES (?,?,?,?,?,?,?,?,?)",
            (d.get("id") or f"{epoch}:{seq}", d.get("tick", tick), d.get("assembly_id"), d.get("phase"),
             d.get("outcome"), d.get("diagnostic"), d.get("achieved_apoapsis_m"),
             d.get("achieved_periapsis_m"), json.dumps(d)),
        )
    elif kind == "event":
        conn.execute(
            "INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?)",
            (epoch, seq, d.get("tick", tick), d.get("severity"), d.get("category"), d.get("message")),
        )
    elif kind == "recon_geoscan":
        for c in d.get("cells", []):
            conn.execute(
                "INSERT OR REPLACE INTO geoscan_cells VALUES (?,?,?,?,?,?,?,?,?)",
                (c.get("body_id", d.get("body_id")), c.get("lat_deg"), c.get("lon_deg"),
                 c.get("scanned_tick"), c.get("noise_sigma"), json.dumps(c.get("grades")),
                 c.get("terrain_slope_deg"), c.get("boulder_hazard"), json.dumps(c)),
            )
    elif kind == "order_fill":
        conn.execute(
            "INSERT OR IGNORE INTO order_fills VALUES (?,?,?,?,?,?,?,?)",
            (d.get("id"), d.get("tick", tick), d.get("node_id"), d.get("commodity"),
             d.get("buyer_id"), d.get("seller_id"), d.get("price"), d.get("quantity")),
        )
    elif kind == "dm_received":
        conn.execute(
            "INSERT OR IGNORE INTO dms VALUES (?,?,?,?,?)",
            (d.get("id"), d.get("tick", tick), d.get("sender_id"), d.get("topic"), d.get("body")),
        )


def latest_telemetry(conn) -> dict | None:
    row = conn.execute("SELECT * FROM telemetry ORDER BY tick DESC LIMIT 1").fetchone()
    return dict(row) if row else None
