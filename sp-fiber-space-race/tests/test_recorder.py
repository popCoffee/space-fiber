import asyncio
import json
import sqlite3
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

import httpx
from websockets.asyncio.server import serve

from recorder import Recorder, RecorderError, Store, match_origin, single_writer, status


def packet(seq, kind="tick_summary"):
    return {"seq": seq, "tick": seq, "kind": kind, "data": {}}


class RecorderTests(unittest.IsolatedAsyncioTestCase):
    async def test_reconnect_resumes_disk_cursor_and_backfills_lag(self):
        websocket_requests = []
        backfill_requests = []
        next_ticket = 0

        async def websocket(socket):
            query = parse_qs(urlsplit(socket.request.path).query)
            websocket_requests.append(query)
            await socket.send(json.dumps({
                "kind": "hello", "company_id": "co_test", "stream_epoch": 4,
                "min_available_seq": 1, "latest_seq": 4,
            }))
            if len(websocket_requests) == 1:
                await socket.send(json.dumps(packet(1)))
                await socket.send(json.dumps(packet(2, "action_receipt")))
            else:
                await socket.send(json.dumps(packet(2, "action_receipt")))
                await socket.send(json.dumps({"kind": "stream_lagged", "latest_seq": 4}))
                await socket.send(json.dumps(packet(5)))
                await socket.wait_closed()

        def http(request):
            nonlocal next_ticket
            if request.method == "POST" and request.url.path == "/v1/company/ws-ticket":
                next_ticket += 1
                return httpx.Response(201, json={"ticket": f"test-{next_ticket}"})
            self.assertEqual((request.method, request.url.path), ("GET", "/v1/company/stream"))
            cursor = int(request.url.params["after_seq"])
            backfill_requests.append(cursor)
            return httpx.Response(200, json={
                "company_id": "co_test", "stream_epoch": 4, "min_available_seq": 1, "latest_seq": 4,
                "packets": [packet(cursor + 1)], "has_more": cursor < 3,
            })

        with TemporaryDirectory() as directory:
            path = Path(directory) / "stream.db"
            async with serve(websocket, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                origin = f"http://127.0.0.1:{port}"
                async with httpx.AsyncClient(base_url=origin, transport=httpx.MockTransport(http)) as client:
                    with closing(sqlite3.connect(path)) as db:
                        store = Store(db, origin, "co_test")
                        task = asyncio.create_task(Recorder(client, origin, "co_test", store).run())
                        try:
                            async with asyncio.timeout(5):
                                while store.cursor() != (4, 5):
                                    await asyncio.sleep(0.01)
                        finally:
                            task.cancel()
                            with self.assertRaises(asyncio.CancelledError):
                                await task
            with redirect_stdout(StringIO()) as stdout:
                status(path)

        self.assertEqual(websocket_requests, [
            {"ticket": ["test-1"], "after_seq": ["0"]},
            {"ticket": ["test-2"], "after_seq": ["2"]},
        ])
        self.assertEqual(backfill_requests, [2, 3])
        self.assertEqual(json.loads(stdout.getvalue()), {
            "epoch": 4, "cursor": 5, "packets": 5, "receipts": 1, "gaps": 0,
        })

    async def test_epoch_reset_reopens_at_zero_and_keeps_old_packets(self):
        query_cursors = []

        async def websocket(socket):
            query = parse_qs(urlsplit(socket.request.path).query)
            query_cursors.append(query["after_seq"][0])
            await socket.send(json.dumps({
                "kind": "hello", "company_id": "co_test", "stream_epoch": 9,
                "min_available_seq": 3, "latest_seq": 3,
            }))
            if query_cursors[-1] == "0":
                await socket.send(json.dumps(packet(3)))
            await socket.wait_closed()

        transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"ticket": "test"}))
        async with serve(websocket, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            origin = f"http://127.0.0.1:{port}"
            async with httpx.AsyncClient(base_url=origin, transport=transport) as client:
                with closing(sqlite3.connect(":memory:")) as db:
                    store = Store(db, origin, "co_test")
                    store.set_epoch(8, 1)
                    store.record(packet(1))
                    task = asyncio.create_task(Recorder(client, origin, "co_test", store).run())
                    try:
                        async with asyncio.timeout(5):
                            while store.cursor() != (9, 3):
                                await asyncio.sleep(0.01)
                    finally:
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                    self.assertEqual(db.execute("SELECT epoch, seq FROM packets ORDER BY epoch").fetchall(), [(8, 1), (9, 3)])
                    self.assertEqual(db.execute("SELECT * FROM gaps").fetchall(), [(9, 1, 2)])
        self.assertEqual(query_cursors, ["1", "0"])

    def test_company_binding_and_regression_protect_saved_data(self):
        with closing(sqlite3.connect(":memory:")) as db:
            store = Store(db, "https://match.example", "co_test")
            store.set_epoch(2, 1)
            store.record(packet(1))
            with self.assertRaisesRegex(RecorderError, "different match origin or company"):
                Store(db, "https://match.example", "co_other")
            with self.assertRaisesRegex(RecorderError, "regressed"):
                store.set_epoch(2, 0)
            self.assertEqual(store.cursor(), (2, 1))

    def test_database_has_one_writer(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "stream.db"
            with single_writer(path), self.assertRaisesRegex(RecorderError, "already writing"), single_writer(path):
                self.fail("A second writer was admitted")
            with single_writer(path):
                self.assertTrue(path.with_name("stream.db-lock").exists())

    def test_only_https_or_local_test_origins(self):
        self.assertEqual(match_origin("https://match.example/"), "https://match.example")
        self.assertEqual(match_origin("http://127.0.0.1:8080"), "http://127.0.0.1:8080")
        for url in ("http://match.example", "https://user@match.example", "https://match.example/v1"):
            with self.subTest(url=url), self.assertRaises(RecorderError):
                match_origin(url)
