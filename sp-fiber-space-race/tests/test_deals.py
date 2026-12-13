import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from groundseg import deals

BID = ("Ad Astra (co-36897) buys refined_rare at $120,000 per tonne delivered at leo_freeflyer: "
       "8 t bid resting on the book with cash escrowed. rare_earths ore wanted at $30,000/t.")


class DigestTest(unittest.TestCase):
    def test_key_order_does_not_change_digest(self):
        a = {"kind": "commodity_delivery", "node_id": "leo_freeflyer", "commodity": "refined_rare", "quantity": 8.0}
        b = dict(reversed(list(a.items())))
        self.assertEqual(deals.digest(a), deals.digest(b))

    def test_any_term_change_changes_digest(self):
        a = {"commodity": "refined_rare", "quantity": 8.0}
        self.assertNotEqual(deals.digest(a), deals.digest({**a, "quantity": 8.5}))


class BidTest(unittest.TestCase):
    def test_parses_price_commodity_and_node(self):
        bids = deals.parse_bids(BID)
        self.assertEqual(bids[0], {"commodity": "refined_rare", "price_usd_per_t": 120000.0, "node": "leo_freeflyer"})
        self.assertEqual(bids[1]["commodity"], "rare_earths")
        self.assertEqual(bids[1]["price_usd_per_t"], 30000.0)

    def test_parses_shorthand_quotes_with_decimals(self):
        text = ("Albion (co-36917) is buying 2.5t refined_rare @ $135,000/t and 8t water_ice @ $10,000/t "
                "at leo_return (cash escrowed).")
        got = {(b["commodity"], b["price_usd_per_t"]) for b in deals.parse_bids(text)}
        self.assertEqual(got, {("refined_rare", 135000.0), ("water_ice", 10000.0)})
        water = [b for b in deals.parse_bids(text) if b["commodity"] == "water_ice"][0]
        self.assertEqual(water["node"], "leo_return")

    def test_ignores_sales_pitches(self):
        self.assertEqual(deals.parse_bids("Our controller passed 4/4 tests. $25,000/license."), [])

    def test_margin_adds_launch_only_off_earth(self):
        msgs = [{"id": "m1", "sender_id": "co-36897", "tick": 3130, "body": BID}]
        spot = {"refined_rare": 58500.0, "rare_earths": 4620.0}
        ops = deals.opportunities(msgs, spot, launch_usd_per_t=7000.0)
        best = ops[0]
        self.assertEqual(best["commodity"], "refined_rare")
        self.assertEqual(best["landed_cost_usd_per_t"], 65500)
        self.assertEqual(best["margin_usd_per_t"], 54500)


class PollTest(unittest.TestCase):
    def test_poll_is_a_direct_message_with_digests(self):
        options = [{"quantity": 8.0}, {"quantity": 16.0}]
        action = deals.poll_message("deal-x", "co-36897", options, reply_by_tick=4000)
        self.assertEqual(action["kind"], "send_comms")
        self.assertEqual(action["recipient_id"], "co-36897")
        body = json.loads(action["body"])
        self.assertEqual(body["options"][1]["digest"], deals.digest(options[1])[:16])
        self.assertEqual(body["reply_by_tick"], 4000)

    def test_poll_rejects_empty_or_oversized(self):
        with self.assertRaises(ValueError):
            deals.poll_message("d", "co-1", [])
        with self.assertRaises(ValueError):
            deals.poll_message("d", "co-1", [{"i": i} for i in range(21)])

    def test_vote_parsing_is_strict(self):
        ok = {"topic": "na.deal/1:vote", "sender_id": "co-2", "body": '{"deal":"d","i":1,"verdict":"prefer"}'}
        self.assertEqual(deals.parse_vote(ok)["verdict"], "prefer")
        self.assertIsNone(deals.parse_vote({**ok, "body": '{"deal":"d","i":1,"verdict":"yes"}'}))
        self.assertIsNone(deals.parse_vote({**ok, "topic": "chat"}))
        self.assertIsNone(deals.parse_vote({**ok, "body": "not json"}))


class FlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "deals.db"
        self.terms = Path(self.tmp.name) / "terms.json"
        self.terms.write_text(json.dumps([
            {"kind": "commodity_delivery", "node_id": "leo_freeflyer", "commodity": "refined_rare", "quantity": 8.0}]))
        self.patch = mock.patch.object(deals, "DEALS_DB", self.db_path)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_contract_requires_finalize_and_unchanged_terms(self):
        with mock.patch("builtins.print") as out:
            deals.main(["poll", "co-36897", str(self.terms)])
        deal_id = json.loads(out.call_args[0][0])["key"].removesuffix("-poll")
        with self.assertRaises(SystemExit):
            deals.main(["contract", deal_id, "960000", "240"])
        with mock.patch("builtins.print"):
            deals.main(["finalize", deal_id, "0"])
        with mock.patch("builtins.print") as out:
            deals.main(["contract", deal_id, "960000", "240"])
        action = json.loads(out.call_args[0][0])["actions"][0]
        self.assertEqual(action["kind"], "propose_p2p_contract")
        self.assertEqual(action["terms"]["quantity"], 8.0)
        db = sqlite3.connect(self.db_path)
        db.execute("UPDATE deals SET options = ? WHERE deal_id = ?", (json.dumps([{"quantity": 9.0}]), deal_id))
        db.commit()
        with self.assertRaises(SystemExit):
            deals.main(["contract", deal_id, "960000", "240"])

    def test_inbox_reads_dms_from_recorder_read_only(self):
        rec = Path(self.tmp.name) / "spacerace.db"
        db = sqlite3.connect(rec)
        db.execute("CREATE TABLE packets (epoch INTEGER, seq INTEGER, tick INTEGER, kind TEXT, body TEXT)")
        packet = {"kind": "dm_received", "data": {"id": "msg-1", "tick": 3130, "sender_id": "co-36897",
                                                  "recipient_id": "co-37003", "topic": "t", "body": BID}}
        db.execute("INSERT INTO packets VALUES (9, 1, 3130, 'dm_received', ?)", (json.dumps(packet),))
        db.execute("INSERT INTO packets VALUES (9, 2, 3131, 'telemetry_pulse', '{}')")
        db.commit(); db.close()
        with mock.patch.object(deals, "RECORDER_DB", rec):
            msgs = deals.read_dms()
        self.assertEqual([m["id"] for m in msgs], ["msg-1"])
        self.assertEqual(deals.opportunities(msgs, {"refined_rare": 58500.0})[0]["node"], "leo_freeflyer")

    def test_unknown_state_is_rejected(self):
        db = deals.open_deals(self.db_path)
        with self.assertRaises(ValueError):
            deals.set_state(db, "d", "done")


if __name__ == "__main__":
    unittest.main()
