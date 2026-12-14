"""Space-fiber NEV dashboard: `uv run python -m dashboard [port] [interval_s]` -> http://127.0.0.1:8090

Read-only and advisory. Polls free endpoints every 2 s; never sends actions.
Private: binds to 127.0.0.1 only, so it is reachable from this machine alone.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dashboard.advisor import analyze
from dashboard.charts import build as build_charts
from dashboard.leaders import compare as compare_leaders
from dashboard.collector import Collector
from dashboard.leadership import LeadershipWatcher
from dashboard.regime import RegimeTracker
from dashboard.race import build as build_race

INDEX = Path(__file__).with_name("index.html")


def make_handler(col: Collector, regime: RegimeTracker, leadership: LeadershipWatcher | None = None):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # keep the terminal quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                return self._send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
            if self.path.startswith("/api/state"):
                try:
                    return self._send(200, json.dumps(self._state(), default=str).encode(), "application/json")
                except Exception as e:  # noqa: BLE001 - report instead of dropping the connection
                    return self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode(), "application/json")
            self._send(404, b"not found", "text/plain")

        def _state(self) -> dict:
            s = col.snapshot()
            out = analyze(s)
            raw = col.rivals.raw()
            leaders = compare_leaders(raw, out.get("market"))
            hist = s.get("history") or []
            out.update({
                "regime": regime.view(),
                "rivals": col.rivals.view(),
                "leaders": leaders,
                "race": build_race(raw, leaders, s.get("tick") or 0, (s.get("tick_s") or 2.5)),
                "leadership": leadership.view(s.get("tick")) if leadership else None,
                "charts": build_charts(s, out, leaders, raw),
                "changes": (s.get("changes") or [])[-40:][::-1],
                "decisions": (s.get("decisions") or [])[-30:][::-1],
                "updated_at": s.get("updated_at"), "errors": s.get("errors"),
                "events": (s.get("events") or [])[-25:][::-1],
                "board": (s.get("board") or [])[:10],
                "series": [{"tick": h["tick"], "nev": h.get("nev"), "cash": h.get("cash"),
                            "rev": (h.get("rev_compute") or 0) + (h.get("rev_beamed") or 0)} for h in hist[-600:]],
            })
            return out

    return H


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8090
    interval = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0
    col = Collector(interval=interval)
    regime = RegimeTracker()
    col.poll_once()

    def advise_loop():  # record decisions even when no browser is open
        while True:
            s = col.snapshot()
            try:
                a = analyze(s)
                col.record_decisions(a["recommendations"], s.get("tick"))
                regime.update(s, a)   # side 1: record stable patterns; side 2: incidents
            except Exception as e:  # noqa: BLE001
                print("advisor error:", e)
            time.sleep(interval)

    col.start()
    threading.Thread(target=advise_loop, daemon=True, name="advisor").start()
    leadership = LeadershipWatcher()   # CEO / operator / CFO: public /status + ledgers, read-only
    leadership.start()
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(col, regime, leadership))
    print(f"Space-fiber NEV dashboard: http://127.0.0.1:{port}  (private, free endpoints only, poll {interval:g} s)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
