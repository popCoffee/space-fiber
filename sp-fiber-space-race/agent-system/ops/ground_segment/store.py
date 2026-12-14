"""SQLite WAL store. Every stream packet is kept, keyed by (stream_epoch, seq)."""
import json, sqlite3, time
from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS packets(
  epoch INTEGER, seq INTEGER, tick INTEGER, kind TEXT, data TEXT, recv REAL,
  PRIMARY KEY(epoch, seq));
CREATE INDEX IF NOT EXISTS ix_kind ON packets(kind, epoch, tick);
CREATE TABLE IF NOT EXISTS cursor(id INTEGER PRIMARY KEY CHECK(id=1), epoch INTEGER, seq INTEGER);
CREATE TABLE IF NOT EXISTS gaps(ts REAL, epoch INTEGER, note TEXT);
"""

def connect(path=DB_PATH):
    db = sqlite3.connect(path, timeout=10)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    return db

def get_cursor(db):
    return db.execute("SELECT epoch, seq FROM cursor WHERE id=1").fetchone() or (None, 0)

def set_cursor(db, epoch, seq):
    db.execute("INSERT INTO cursor VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET epoch=excluded.epoch, seq=excluded.seq", (epoch, seq))

def save(db, epoch, packets):
    """Store packets and advance the cursor in one transaction."""
    if not packets:
        return
    with db:
        db.executemany("INSERT OR IGNORE INTO packets VALUES(?,?,?,?,?,?)",
            [(epoch, p["seq"], p["tick"], p["kind"], json.dumps(p["data"]), time.time()) for p in packets])
        e, s = get_cursor(db)
        top = max(p["seq"] for p in packets)
        set_cursor(db, epoch, max(top, s if e == epoch else 0))

def note_gap(db, epoch, note):
    with db:
        db.execute("INSERT INTO gaps VALUES(?,?,?)", (time.time(), epoch, note))

def latest(db, kind, n=1):
    rows = db.execute("SELECT tick, data FROM packets WHERE kind=? ORDER BY epoch DESC, seq DESC LIMIT ?", (kind, n)).fetchall()
    return [(t, json.loads(d)) for t, d in rows]

def since(db, epoch, seq, kind=None):
    q = "SELECT seq, tick, kind, data FROM packets WHERE epoch=? AND seq>?" + (" AND kind=?" if kind else "") + " ORDER BY seq"
    return [(s, t, k, json.loads(d)) for s, t, k, d in db.execute(q, (epoch, seq) + ((kind,) if kind else ()))]
