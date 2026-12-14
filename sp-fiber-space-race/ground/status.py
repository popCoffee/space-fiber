"""Read-only /status endpoint for judges: `uv run python -m ground.status [port]`."""
from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import db
from .config import load

CFG = load()


def snapshot() -> dict:
    conn = db.connect(CFG.db_path)
    cur = db.get_cursor(conn)
    q = lambda sql: conn.execute(sql).fetchone()[0]
    return {
        "company": "Space-fiber",
        "cursor": {"stream_epoch": cur[0], "last_seq": cur[1]} if cur else None,
        "packets": q("SELECT COUNT(*) FROM packets"),
        "latest": db.latest_telemetry(conn),
        "flights": [dict(r) for r in conn.execute(
            "SELECT id, tick, phase, outcome, diagnostic FROM flights ORDER BY tick DESC LIMIT 10")],
        "receipts": [dict(r) for r in conn.execute(
            "SELECT tick, ok, summary FROM receipts ORDER BY seq DESC LIMIT 20")],
        "events": [dict(r) for r in conn.execute(
            "SELECT tick, severity, category, message FROM events ORDER BY seq DESC LIMIT 20")],
    }


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.rstrip("/") not in ("", "/status"):
            self.send_error(404)
            return
        body = json.dumps(snapshot(), default=str, indent=2).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    print(f"status on http://0.0.0.0:{port}/status")
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
