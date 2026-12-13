"""Read-only Space Race company stream recorder."""

import argparse
import asyncio
import fcntl
import json
import os
import sqlite3
import sys
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus


class RecorderError(Exception):
    """An operator-actionable error that is safe to print."""


class Reconnect(Exception):
    """A transient failure that should reopen the stream."""


class MissingPackets(Reconnect):
    """A packet arrived before its predecessors were saved."""


def integer(message, field, minimum=0):
    value = message.get(field)
    if type(value) is not int or value < minimum:
        raise RecorderError(f"Invalid stream field: {field}.")
    return value


def parse_object(raw):
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise RecorderError("The match server returned invalid JSON.") from None
    if not isinstance(value, dict):
        raise RecorderError("The match server returned a non-object JSON response.")
    return value


def match_origin(value):
    url = urlsplit(value)
    loopback = url.hostname in {"127.0.0.1", "::1", "localhost"}
    valid_scheme = url.scheme == "https" or (loopback and url.scheme == "http")
    if (
        not valid_scheme or not url.hostname or url.username is not None or url.password is not None
        or url.path not in {"", "/"} or url.query or url.fragment
    ):
        raise RecorderError("SPACERACE_API_URL must be an HTTPS origin, or a local HTTP origin for testing.")
    return urlunsplit((url.scheme, url.netloc, "", "", ""))


@contextmanager
def single_writer(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + "-lock").open("ab") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RecorderError("A recorder is already writing this database.") from None
        yield


class Store:
    def __init__(self, db, origin, company_id):
        self.db = db
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS cursor_state (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                origin TEXT NOT NULL,
                company_id TEXT NOT NULL,
                epoch INTEGER,
                last_seq INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS packets (
                epoch INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                tick INTEGER NOT NULL,
                kind TEXT NOT NULL,
                body TEXT NOT NULL,
                PRIMARY KEY (epoch, seq)
            );
            CREATE TABLE IF NOT EXISTS gaps (
                epoch INTEGER NOT NULL,
                first_missing INTEGER NOT NULL,
                last_missing INTEGER NOT NULL,
                PRIMARY KEY (epoch, first_missing)
            );
        """)
        with db:
            db.execute(
                "INSERT OR IGNORE INTO cursor_state (singleton, origin, company_id) VALUES (1, ?, ?)",
                (origin, company_id),
            )
            identity = db.execute("SELECT origin, company_id FROM cursor_state").fetchone()
            if identity != (origin, company_id):
                raise RecorderError("This database belongs to a different match origin or company.")

    def cursor(self):
        return self.db.execute("SELECT epoch, last_seq FROM cursor_state").fetchone()

    def set_epoch(self, epoch, latest):
        current, cursor = self.cursor()
        if current == epoch:
            if latest < cursor:
                raise RecorderError("The server cursor regressed within one epoch. Preserve this database and verify the match.")
            return False
        if current is not None and epoch < current:
            raise RecorderError("The match reused a previous epoch. Preserve this database and verify the match.")
        with self.db:
            self.db.execute("UPDATE cursor_state SET epoch = ?, last_seq = 0", (epoch,))
        return True

    def record_eviction(self, message):
        minimum = message.get("min_available_seq")
        if minimum is None:
            return
        minimum = integer(message, "min_available_seq")
        latest = integer(message, "latest_seq")
        if minimum > latest + 1:
            raise RecorderError("The server reported an inconsistent retained stream range.")
        epoch, cursor = self.cursor()
        if minimum <= cursor + 1:
            return
        with self.db:
            self.db.execute("INSERT INTO gaps VALUES (?, ?, ?)", (epoch, cursor + 1, minimum - 1))
            self.db.execute("UPDATE cursor_state SET last_seq = ?", (minimum - 1,))
        print(f"Stream gap in epoch {epoch}, packets {cursor + 1}–{minimum - 1} expired.", file=sys.stderr)

    def record(self, packet):
        epoch, cursor = self.cursor()
        sequence = integer(packet, "seq", minimum=1)
        if sequence <= cursor:
            return
        if sequence != cursor + 1:
            raise MissingPackets
        tick = integer(packet, "tick")
        kind = packet.get("kind")
        if not isinstance(kind, str) or not kind or not isinstance(packet.get("data"), dict):
            raise RecorderError("Invalid stream packet kind or data.")
        with self.db:
            self.db.execute(
                "INSERT INTO packets VALUES (?, ?, ?, ?, ?)",
                (epoch, sequence, tick, kind, json.dumps(packet, allow_nan=False)),
            )
            self.db.execute("UPDATE cursor_state SET last_seq = ?", (sequence,))


class Recorder:
    def __init__(self, client, origin, company_id, store):
        self.client = client
        self.origin = origin
        self.company_id = company_id
        self.store = store

    def check_company(self, message):
        if message.get("company_id") != self.company_id:
            raise RecorderError("The stream returned a different company.")

    async def backfill(self):
        while True:
            epoch, cursor = self.store.cursor()
            page = await request(
                self.client, "GET", "/v1/company/stream", params={"after_seq": cursor, "limit": 500}
            )
            self.check_company(page)
            if integer(page, "stream_epoch") != epoch:
                raise Reconnect
            self.store.record_eviction(page)
            packets = page.get("packets")
            if not isinstance(packets, list) or not isinstance(page.get("has_more"), bool):
                raise RecorderError("Invalid stream backfill page.")
            for packet in packets:
                if not isinstance(packet, dict):
                    raise RecorderError("Invalid packet in stream backfill.")
                self.store.record(packet)
            if not page["has_more"]:
                return
            if self.store.cursor()[1] <= cursor:
                raise RecorderError("Stream backfill did not advance its cursor.")

    async def session(self):
        _, cursor = self.store.cursor()
        ticket = (await request(self.client, "POST", "/v1/company/ws-ticket")).get("ticket")
        if not isinstance(ticket, str) or not ticket:
            raise RecorderError("The match server did not issue a stream ticket.")
        query = urlencode({"ticket": ticket, "after_seq": cursor})
        origin = urlsplit(self.origin)
        url = urlunsplit(("wss" if origin.scheme == "https" else "ws", origin.netloc, "/ws/company/stream", query, ""))
        async with connect(url, open_timeout=8, proxy=None) as socket:
            hello = parse_object(await asyncio.wait_for(socket.recv(), timeout=8))
            if hello.get("kind") != "hello":
                raise RecorderError("The stream did not begin with a hello frame.")
            self.check_company(hello)
            epoch = integer(hello, "stream_epoch")
            if self.store.set_epoch(epoch, integer(hello, "latest_seq")) and cursor:
                raise Reconnect  # The previous epoch's cursor went out on this ticket.
            self.store.record_eviction(hello)
            while True:
                packet = parse_object(await asyncio.wait_for(socket.recv(), timeout=30))
                if packet.get("kind") == "stream_lagged":
                    await self.backfill()
                    continue
                try:
                    self.store.record(packet)
                except MissingPackets:
                    await self.backfill()
                    self.store.record(packet)

    async def run(self):
        delay = 0.5
        while True:
            before = self.store.cursor()
            try:
                await self.session()
            except InvalidStatus as error:
                if error.response.status_code not in {401, 429, 500, 502, 503, 504}:
                    raise RecorderError(f"WebSocket handshake failed with HTTP {error.response.status_code}.") from None
            except InvalidHandshake:
                raise RecorderError("The match server did not accept the WebSocket protocol.") from None
            except (ConnectionClosed, httpx.TransportError, OSError, TimeoutError, Reconnect):
                pass
            if self.store.cursor() != before:
                delay = 0.5
            print(f"Stream disconnected; reconnecting in {delay:g}s.", file=sys.stderr)
            await asyncio.sleep(delay)
            delay = min(5, delay * 2)


async def request(client, method, route, **kwargs):
    response = await client.request(method, route, **kwargs)
    if response.status_code in {429, 500, 502, 503, 504}:
        raise Reconnect
    if not response.is_success:
        raise RecorderError(f"{route} returned HTTP {response.status_code}.")
    return parse_object(response.content)


async def record(path, expected_company):
    origin = match_origin(os.environ.get("SPACERACE_API_URL", ""))
    token = os.environ.get("SPACERACE_API_TOKEN", "").strip()
    if not token:
        raise RecorderError("Set SPACERACE_API_TOKEN from the team credential manager.")
    headers = {"Authorization": f"Bearer {token}", "X-Spacerace-Source": "custom"}
    with single_writer(path):
        async with httpx.AsyncClient(base_url=origin, headers=headers, timeout=10, trust_env=False) as client:
            try:
                identity = await request(client, "GET", "/v1/company/whoami")
            except (httpx.TransportError, Reconnect):
                raise RecorderError("Could not verify the company. Check connectivity and retry.") from None
            company_id = identity.get("company_id")
            if identity.get("name") != expected_company or not isinstance(company_id, str) or not company_id:
                raise RecorderError("The provided token did not identify the expected company.")
            with closing(sqlite3.connect(path)) as db:
                store = Store(db, origin, company_id)
                print("Company verified. Recording telemetry.", flush=True)
                await Recorder(client, origin, company_id, store).run()


def status(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db, db:
        db.execute("BEGIN")
        epoch, cursor = db.execute("SELECT epoch, last_seq FROM cursor_state").fetchone()
        packets = db.execute("SELECT COUNT(*) FROM packets").fetchone()[0]
        receipts = db.execute("SELECT COUNT(*) FROM packets WHERE kind = 'action_receipt'").fetchone()[0]
        gaps = db.execute("SELECT COUNT(*) FROM gaps").fetchone()[0]
        print(json.dumps({"epoch": epoch, "cursor": cursor, "packets": packets, "receipts": receipts, "gaps": gaps}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("record", "status"))
    parser.add_argument("--db", type=Path, default=Path("data/spacerace.db"))
    parser.add_argument("--company", default="New Atlantis", help="Expected company name for record")
    args = parser.parse_args()
    path = args.db.resolve()
    os.umask(0o077)
    try:
        if args.command == "record":
            asyncio.run(record(path, args.company))
        else:
            status(path)
    except KeyboardInterrupt:
        return 0
    except RecorderError as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"Recorder failed ({type(error).__name__}). Check the local database and match configuration.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
