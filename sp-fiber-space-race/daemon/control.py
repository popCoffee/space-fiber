"""1 s deterministic control daemon.

    uv run python -m daemon.control            # dry run: prints the plan, spends nothing
    uv run python -m daemon.control --live --i-understand-this-spends-money

Reads ONLY our local DB (fed by ground.ingestor). The first mission is
"first orbit": fuel the Starter Lifter, upload + bind ascent_v1, and launch to
leo_return inside our spaceport's azimuth corridor when weather is clear.

Every action batch carries a deterministic idempotency_key, and the daemon
advances a step only after the matching action_receipt shows up in the DB.
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path

from astro.launch import best_azimuth
from ground import db
from ground.client import Client, deterministic_key
from gnc.lint_vm import lint

log = logging.getLogger("control")
ROOT = Path(__file__).resolve().parent.parent
ASSEMBLY = "asm_starter_lifter_1"
SHELL = "leo_return"
FUEL = {"lox": 415.0, "lch4": 91.0, "lh2": 16.0}
LOAD = {"lox_tonnes": 414.1, "lch4_tonnes": 90.2, "lh2_tonnes": 15.8}


def first_orbit_plan(home: str) -> list[tuple[str, list[dict]]]:
    src = (ROOT / "gnc/flight_sw/ascent_v1.py").read_text()
    errs = lint(src)
    if errs:
        raise SystemExit("ascent_v1 fails VM lint:\n" + "\n".join(errs))
    az = best_azimuth(home, SHELL)["azimuth_deg"]
    return [
        ("fuel", [{"kind": "spot_trade", "node_id": "earth", "commodity": c, "delta_tonnes": t} for c, t in FUEL.items()]
                 + [{"kind": "refuel_assembly", "assembly_id": ASSEMBLY, **LOAD}]),
        ("software", [
            {"kind": "upload_flight_software", "name": "ascent_v1", "phase": "ascent", "source": src},
            {"kind": "bind_flight_software", "assembly_id": ASSEMBLY, "phase": "ascent", "program_id": "ascent_v1"},
        ]),
        ("launch", [{"kind": "launch_transit", "assembly_id": ASSEMBLY, "destination_node": SHELL,
                     "launch_azimuth_deg": az}]),
    ]


class Daemon:
    def __init__(self, live: bool):
        self.live = live
        self.client = Client(source="daemon")
        self.conn = db.connect(self.client.cfg.db_path)
        who = self.client.whoami()
        self.home = who["home_spaceport_id"]
        self.plan = first_orbit_plan(self.home)
        done = self.conn.execute("SELECT v FROM kv WHERE k='first_orbit_step'").fetchone()
        self.step_i = int(done[0]) if done else 0
        self.pending: tuple[str, int] | None = None  # (key, tick sent)

    def _receipts_since(self, tick: int):
        return self.conn.execute("SELECT ok, summary FROM receipts WHERE tick >= ? ORDER BY seq", (tick,)).fetchall()

    def tick(self) -> None:
        tel = db.latest_telemetry(self.conn)
        if not tel:
            log.info("no telemetry yet; is ground.ingestor running?")
            return
        log.info("tick %s cash $%.0f weather %s shear %.1f", tel["tick"], tel["cash"] or 0,
                 tel["clearance"], tel["wind_shear_ms"] or 0)
        if self.step_i >= len(self.plan):
            return
        name, batch = self.plan[self.step_i]

        if self.pending:
            key, sent = self.pending
            recs = self._receipts_since(sent)
            if len(recs) >= len(batch):
                bad = [r["summary"] for r in recs if not r["ok"]]
                if bad:
                    log.error("step %s failed: %s; halting for human review", name, bad)
                    self.step_i = len(self.plan)
                    return
                log.info("step %s confirmed by receipts", name)
                self.step_i += 1
                self.conn.execute("INSERT OR REPLACE INTO kv VALUES ('first_orbit_step', ?)", (str(self.step_i),))
                self.pending = None
            return

        if name == "launch" and tel["clearance"] != "clear":
            log.info("holding launch: weather %s", tel["clearance"])
            return

        key = deterministic_key(batch, salt=f"first-orbit:{name}")
        if not self.live:
            log.info("[DRY RUN] would POST %s (%d actions) key=%s", name,
                     len(batch), key)
            for a in batch:
                log.info("    %s", json.dumps({k: (v if k != "source" else f"<{len(v)} bytes>") for k, v in a.items()}))
            self.step_i += 1
            return
        resp = self.client.actions(batch, idempotency_key=key, actor="daemon.control",
                                   why=f"first-orbit plan, step '{name}' (previous step confirmed by receipts)")
        log.info("POST %s -> %s", name, resp)
        self.pending = (key, tel["tick"])

    def run(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("tick failed")
            time.sleep(1.0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--i-understand-this-spends-money", dest="ack", action="store_true")
    a = ap.parse_args()
    if a.live and not a.ack:
        raise SystemExit("--live requires --i-understand-this-spends-money")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    Daemon(live=a.live).run()


if __name__ == "__main__":
    main()
