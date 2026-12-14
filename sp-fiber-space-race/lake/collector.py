"""Poll every public match-server feed into DuckDB before the 16-tick window forgets it.

Public feeds are fetched WITHOUT our bearer token, so they do not draw from the
team's per-company rate-limit bucket (the flight daemon needs that). Only the
private pass (own stream + our P2P contracts, both $0 reads) uses the token.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time

import httpx

from . import billing, lineage, settings
from .store import Store, WriteQueue, put_raw

log = logging.getLogger("lake.collector")
RETRY = {429, 502, 503, 504}


def _id(item: dict, *keys: str) -> str:
    for k in keys:
        if item.get(k) is not None:
            return str(item[k])
    return hashlib.sha1(json.dumps(item, sort_keys=True).encode()).hexdigest()[:20]


class Collector:
    def __init__(self, public: Store, private: Store | None = None, http: httpx.Client | None = None):
        self.store, self.priv = public, private
        self.pub = WriteQueue(public)            # every public-feed write goes through the event queue
        self.writer: threading.Thread | None = None
        self.tick_clock: list[tuple[int, float]] = []   # (tick, wall time) samples for the adaptive rate
        self.http = http or httpx.Client(base_url=settings.API_URL, timeout=20.0,
                                         headers={"Accept-Encoding": "gzip"})
        token = os.environ.get("SPACERACE_API_TOKEN", "")
        self.auth = {"Authorization": f"Bearer {token}", "X-Spacerace-Source": "lake"} if token else None
        self.stop = threading.Event()
        self.last_tick = -1
        self.last_run: dict[str, int] = {}     # step name -> tick it last ran
        self.stats = {"polls": 0, "errors": 0, "last_tick": None, "last_ok_at": None, "last_error": None,
                      "sec_per_tick": None, "poll_period_s": None, "queue": self.pub.stats}

    def get(self, path: str, auth: bool = False, **params):
        for delay in (0.4, 0.9, 1.8, None):
            r = self.http.get(path, params=params or None, headers=self.auth if auth else None)
            if r.status_code in RETRY and delay is not None:
                time.sleep(float(r.headers.get("Retry-After", delay)))
                continue
            r.raise_for_status()
            return r.json()

    # -- public feeds ----------------------------------------------------
    def poll_orderbook(self) -> int:
        d = self.get("/v1/market/orderbook")
        tick = int(d["tick"])
        if tick == self.last_tick:
            return tick
        put_raw(self.pub, "orderbook_order", tick, [(_id(o, "id", "order_id"), o) for o in d.get("orders", [])])
        for t in d.get("recent_trades", []):   # event feed: key on the trade's own tick
            put_raw(self.pub, "trade", int(t.get("tick", tick)), [(_id(t, "id", "trade_id"), t)])
        sectors = (d.get("macro_economy") or {}).get("sectors") or {}
        self.pub.writemany(
            "INSERT OR IGNORE INTO macro_sectors VALUES (?,?,?,?,?,?,?,?)",
            [(tick, sid, s.get("base_price_usd"), s.get("clearing_price_usd"), s.get("demand_capacity"),
              s.get("saturation_ratio"), s.get("tick_world_supply"), s.get("unit_label"))
             for sid, s in sectors.items() if isinstance(s, dict)],
        )
        return tick

    def poll_comms(self, tick: int) -> None:
        d = self.get("/v1/comms", since_tick=max(0, tick - 16))
        for m in d.get("messages", []):
            put_raw(self.pub, "comms", int(m.get("tick", tick)), [(_id(m, "id"), m)])

    def poll_slow(self, tick: int) -> None:
        lb = self.get("/v1/leaderboard").get("leaderboard", [])
        rows = []
        for e in lb:
            s = e.get("score") or {}
            rows.append((tick, s.get("company_id"), s.get("name"), e.get("rank"), s.get("net_economic_value"),
                         s.get("cash"), s.get("escrowed_cash"), s.get("credit_debt"), s.get("fleet_value"),
                         s.get("infrastructure_value"), s.get("inventory_value"), s.get("assembly_count"),
                         s.get("rud_count"), s.get("earth_orbit_achieved"), s.get("rfp_wins"),
                         s.get("contracts_completed"), s.get("utility_revenue"), s.get("reliability_score"),
                         json.dumps(s)))
        self.pub.writemany("INSERT OR IGNORE INTO leaderboard VALUES (" + ",".join("?" * 19) + ")",
                           [r for r in rows if r[1]])
        if self.priv:
            for e in lb:
                sc = e.get("score") or {}
                if sc.get("company_id") == settings.OUR_COMPANY_ID:
                    self.priv.write("INSERT OR REPLACE INTO own_score VALUES (?,?,?,?,?,?,?,?,?,?)",
                                    [tick, e.get("rank"), sc.get("net_economic_value"), sc.get("cash"), sc.get("fleet_value"),
                                     sc.get("infrastructure_value"), sc.get("inventory_value"),
                                     sc.get("orbital_compute_revenue_usd"), sc.get("dsn_downlink_cost"), json.dumps(sc)])
        ls = self.get("/v1/p2p/listings").get("listings", [])
        put_raw(self.pub, "listing", tick, [(_id(x, "id", "listing_id"), x) for x in ls])
        r = self.get("/v1/rfps")
        put_raw(self.pub, "rfp", tick, [(_id(x, "id", "rfp_id"), x) for x in r.get("rfps", [])])
        put_raw(self.pub, "consortium", tick, [(_id(x, "id", "consortium_id"), x) for x in r.get("consortiums", [])])
        put_raw(self.pub, "public_utility", tick,
                [(_id(x, "id", "assembly_id"), x) for x in r.get("public_utilities", [])])

    def poll_catalog(self, tick: int) -> None:
        c = self.get("/v1/catalog")
        rows = [(tick, hub, com, float(p) if isinstance(p, (int, float)) else None,
                 None if isinstance(p, (int, float)) else json.dumps(p))
                for hub, prices in (c.get("spot_prices_by_hub") or {}).items() for com, p in prices.items()]
        self.pub.writemany("INSERT OR IGNORE INTO spot_prices VALUES (?,?,?,?,?)", rows)
        put_raw(self.pub, "active_shock", tick, [(_id(x, "id"), x) for x in c.get("active_shocks", [])])
        put_raw(self.pub, "recent_impact", tick, [(_id(x, "id"), x) for x in c.get("recent_impacts", [])])

    # -- private pass (token; $0 reads) ----------------------------------
    def poll_private(self, tick: int) -> None:
        if not (self.priv and self.auth):
            return
        after = int(self.priv.one("SELECT v FROM kv WHERE k='after_seq'") or 0)
        epoch_prev = self.priv.one("SELECT v FROM kv WHERE k='epoch'")
        while True:
            page = self.get("/v1/company/stream", auth=True, after_seq=after, limit=1000)
            epoch = page.get("stream_epoch", 0)
            if epoch_prev is not None and str(epoch) != str(epoch_prev) and after:
                after, epoch_prev = 0, str(epoch)   # server restarted: replay from 0
                continue
            epoch_prev = str(epoch)
            evicted = page.get("buffer_evicted_before_seq")
            if after and evicted is not None and evicted > after + 1:
                log.error("own stream gap: seq %s..%s evicted before we read them", after + 1, evicted - 1)
                billing.alert(self.priv, "stream_gap", None, f"own stream lost seq {after + 1}..{evicted - 1}", ref=str(evicted))
            pk = page.get("packets", [])
            self.priv.writemany(
                "INSERT OR IGNORE INTO company_packets(stream_epoch, seq, tick, kind, data) VALUES (?,?,?,?,?)",
                [(epoch, p["seq"], p.get("tick"), p.get("kind"), json.dumps(p.get("data") or {})) for p in pk])
            for p in pk:
                after = max(after, p["seq"])
                if p.get("kind") == "dm_received":
                    billing.on_dm(self.priv, p.get("data") or {})
            if not page.get("has_more"):
                break
        self.priv.write("INSERT OR REPLACE INTO kv VALUES ('after_seq', ?), ('epoch', ?)", [str(after), epoch_prev])
        contracts = self.get("/v1/p2p/contracts", auth=True).get("contracts", [])
        tick = int(page.get("current_tick") or tick or 0)
        self.deliver_alerts()
        billing.on_contracts(self.priv, contracts, tick)
        lineage.link(self.priv, tick)
        self.stats["private_tick"] = tick

    def deliver_alerts(self) -> None:
        """Push undelivered alerts to the webhook, if one is configured. Sale events only, never query text."""
        if not settings.ALERT_WEBHOOK:
            return
        for aid, kind, msg in self.priv.cursor().execute(
                "SELECT id, kind, message FROM alerts WHERE NOT delivered ORDER BY id LIMIT 10").fetchall():
            text = f"Banjoberg Terminal [{kind}] {msg}"
            r = httpx.post(settings.ALERT_WEBHOOK, json={"content": text, "text": text}, timeout=5.0)
            if r.status_code < 300:
                self.priv.write("UPDATE alerts SET delivered = true WHERE id = ?", [aid])

    # -- loop --------------------------------------------------------------
    def once(self) -> int | None:
        """One poll of the public feeds. Returns the tick if it was new, else None."""
        self.stats["polls"] += 1
        tick = self.poll_orderbook()
        if tick == self.last_tick:
            return None
        if self.last_tick >= 0 and tick - self.last_tick > settings.RETENTION_TICKS:
            self.pub.write("INSERT OR IGNORE INTO coverage_gaps VALUES (?,?,?,?)",
                           ["trades,comms", self.last_tick + 1, tick - settings.RETENTION_TICKS,
                            "poll interval exceeded the server's 16-tick memory"])
        self.tick_clock = (self.tick_clock + [(tick, time.time())])[-12:]
        self.pub.write("INSERT OR IGNORE INTO ticks(tick) VALUES (?)", [tick])
        for every, fn in ((1, self.poll_comms), (settings.SLOW_EVERY_TICKS, self.poll_slow),
                          (settings.CATALOG_EVERY_TICKS, self.poll_catalog)):
            self._step(every, fn, tick)
        self.last_tick = tick
        self.stats.update(last_tick=tick, last_ok_at=time.time())
        if not (self.writer and self.writer.is_alive()):
            self.pub.drain()                   # no writer thread (tests, one-shot use): write inline
        return tick

    def period(self) -> float:
        """Seconds until the next poll. Auto mode tracks the game clock: poll every POLL_TARGET_TICKS ticks."""
        if settings.POLL_PERIOD_S != "auto":
            return float(settings.POLL_PERIOD_S)
        if len(self.tick_clock) >= 2:
            (t0, w0), (t1, w1) = self.tick_clock[0], self.tick_clock[-1]
            if t1 > t0:
                spt = (w1 - w0) / (t1 - t0)
                self.stats["sec_per_tick"] = round(spt, 2)
                return max(settings.POLL_MIN_S, min(settings.POLL_MAX_S, spt * settings.POLL_TARGET_TICKS))
            return settings.POLL_MAX_S          # clock is not advancing (paused): idle slowly
        return 10.0                             # still measuring

    def _step(self, every: int, fn, tick: int) -> None:
        """Run fn if it is due. Due is measured in elapsed ticks, so a skipped tick never skips a sample."""
        last = self.last_run.get(fn.__name__)
        if last is not None and 0 <= tick - last < every:
            return
        try:
            fn(tick)
            self.last_run[fn.__name__] = tick
        except Exception as e:  # one bad feed must not starve the others
            self.stats["errors"] += 1
            self.stats["last_error"] = f"{fn.__name__}: {e!r}"[:300]
            log.warning("%s failed at tick %s: %r", fn.__name__, tick, e)

    def run(self) -> None:
        self.writer = threading.Thread(target=self.pub.run, args=(self.stop,), name="lake-writer", daemon=True)
        self.writer.start()
        n = 0
        while not self.stop.is_set():
            for name, fn in (("poll_private", lambda: self.poll_private(self.last_tick)), ("public", self.once)):
                try:
                    if fn() is not None and name == "public":
                        n += 1
                        if n % 20 == 0:
                            log.info("tick=%s period=%.1fs queue=%s", self.last_tick, self.period(), self.pub.stats)
                except Exception as e:
                    self.stats["errors"] += 1
                    self.stats["last_error"] = f"{name}: {e!r}"[:300]
                    log.warning("%s failed: %r", name, e)
            p = self.period()
            self.stats["poll_period_s"] = round(p, 1)
            self.stop.wait(p)
