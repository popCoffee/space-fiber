import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from groundseg import advisor


def pulse(tick, cash, debt, compute, power, healths):
    return {"kind": "telemetry_pulse", "data": {
        "tick": tick, "cash": cash, "credit_debt": debt,
        "orbital_compute_revenue_usd": compute, "beamed_power_revenue_usd": power,
        "assemblies": [{"label": f"craft-{i}", "health": h} for i, h in enumerate(healths)]}}


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "spacerace.db"
        db = sqlite3.connect(self.db)
        db.execute("CREATE TABLE packets (epoch INTEGER, seq INTEGER, tick INTEGER, kind TEXT, body TEXT)")
        rows = [
            (9, 1, 3600, "telemetry_pulse", pulse(3600, 3_000_000, 2_500_000, 7_000_000, 8_000_000, [1.0])),
            (9, 2, 3800, "telemetry_pulse", pulse(3800, 400_000, 2_580_000, 9_000_000, 11_000_000, [1.0, 0.54, 0.99])),
            (9, 3, 3790, "action_receipt", {"kind": "action_receipt", "data": {"ok": False,
             "summary": "off-Earth robotic repair at 'leo_return' requires 1.24t structural_parts"}}),
            (9, 4, 3791, "action_receipt", {"kind": "action_receipt", "data": {"ok": True, "summary": "built x"}}),
            (9, 5, 3700, "flight_playback", {"kind": "flight_playback", "data": {
                "id": "flt-1", "to_node": "leo_return", "outcome": "success"}}),
        ]
        db.executemany("INSERT INTO packets VALUES (?, ?, ?, ?, ?)", [(*r[:4], json.dumps(r[4])) for r in rows])
        db.commit()
        db.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_snapshot_rates_fleet_failures_and_debt(self):
        s = advisor.build_snapshot(self.db)
        self.assertEqual(s["tick"], 3800)
        self.assertEqual(s["rates_last_window"]["revenue_usd_per_tick"], 25000)
        self.assertEqual(s["rates_last_window"]["debt_usd_per_tick"], 400)
        self.assertEqual(s["fleet"]["below_60pct"], 1)
        self.assertEqual(s["fleet"]["worst"][0]["health"], 0.54)
        self.assertEqual(sum(s["failed_actions_last_window"].values()), 1)
        self.assertEqual(s["flights"], [{"to": "leo_return", "outcome": "success", "count": 1}])
        self.assertGreater(s["debt_at_match_end_if_held_usd"], s["credit_debt_usd"])

    def test_snapshot_is_deterministic(self):
        self.assertEqual(advisor.build_snapshot(self.db), advisor.build_snapshot(self.db))


class FakeMessages:
    def __init__(self, response):
        self.response, self.kwargs = response, None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def fake_client(stop_reason="end_turn", text='{"summary":"s","recommendations":[]}'):
    response = SimpleNamespace(
        stop_reason=stop_reason, stop_details=SimpleNamespace(category="cyber"), model=advisor.MODEL,
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=2000, output_tokens=1000))
    messages = FakeMessages(response)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


class AdviseTest(unittest.TestCase):
    def test_request_shape_and_cost(self):
        client, messages = fake_client()
        advice, usage = advisor.advise({"tick": 1}, client=client)
        kw = messages.kwargs
        self.assertEqual(kw["model"], "claude-fable-5-2")
        self.assertNotIn("thinking", kw)
        self.assertEqual(kw["fallbacks"], "default")
        self.assertIn("server-side-fallback-2026-07-01", kw["betas"])
        self.assertEqual(kw["output_config"]["effort"], "high")
        self.assertEqual(kw["output_config"]["format"]["schema"], advisor.SCHEMA)
        self.assertEqual(advice, {"summary": "s", "recommendations": []})
        self.assertEqual(usage["cost_usd"], round(2000 / 1e6 * 8 + 1000 / 1e6 * 40, 4))

    def test_refusal_and_truncation_raise(self):
        for reason in ("refusal", "max_tokens"):
            client, _ = fake_client(stop_reason=reason)
            with self.assertRaises(RuntimeError):
                advisor.advise({"tick": 1}, client=client)


if __name__ == "__main__":
    unittest.main()
