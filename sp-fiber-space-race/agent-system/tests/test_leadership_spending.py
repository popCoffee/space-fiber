from dashboard.leadership import LeadershipWatcher, parse_ledger


def watcher(tmp_path):
    return LeadershipWatcher(repo=tmp_path, log_file=tmp_path / "leadership.jsonl")


def test_unknown_is_not_zero_and_repairs_are_visible(tmp_path):
    w = watcher(tmp_path)
    w.ledgers = {"CFO": parse_ledger("""
| 14:01 | 4300 | PROPOSAL buy beamers | $2,500,000 | not sent | wait |
| 14:02 | 4400 | Guard repaired stations 418 times | $0 | used parts | wear |
| 14:03 | 4500 | Bought avionics | $30,000 | filled | repairs |
""", "CFO")}
    w.history = list(w.ledgers["CFO"])  # cached copies must not double count
    s = w.spending(4724)
    assert s["agents"]["CEO"]["logged_cash_usd"] is None
    cfo = s["agents"]["CFO"]
    assert len(cfo["activity"]) == 3
    assert cfo["logged_cash_usd"] == 30000
    assert cfo["activity"][1]["logged_cash_usd"] == 0
    assert cfo["activity"][2]["logged_cash_usd"] is None


def test_ceo_ledgers_and_reported_model_cost(tmp_path, monkeypatch):
    w = watcher(tmp_path)
    texts = {"ledger/ceo-agents.md": '| 14:01 | 4300 | agent task-1 done | $0 | finished | CEO task (model cost so far $0.63, no match cash) |'}
    monkeypatch.setattr(w, "_git", lambda *args: "")
    monkeypatch.setattr(w, "_read", lambda path: texts.get(path, ""))
    w.poll_git()
    ceo = w.spending(4724)["agents"]["CEO"]
    assert ceo["activity"][0]["model_reported_usd"] == 0.63
    assert ceo["logged_cash_usd"] == 0


def test_missing_key_does_not_request_or_keep_stale_receipts(tmp_path, monkeypatch):
    w = watcher(tmp_path)
    monkeypatch.delenv("LAKE_INTERNAL_KEY", raising=False)
    w.receipt_rows = [{"cost_usd": 123}]
    w.poll_accounting()
    assert not w.receipt_rows
    assert "LAKE_INTERNAL_KEY missing" in w.private_errors["connection"]


def test_private_receipts_and_tokens_are_separate_from_ledger(tmp_path, monkeypatch):
    import httpx

    w = watcher(tmp_path)
    monkeypatch.setenv("LAKE_INTERNAL_KEY", "test-internal-key")
    def post(url, *, headers, json, timeout):
        assert headers["X-API-Key"] == "test-internal-key"
        assert json["db"] == "private" and json["sql"].startswith("SELECT")
        if "decision_trace" in json["sql"]:
            data = {"columns": ["actor", "tick", "seq", "cost_usd", "how"],
                    "rows": [["ken-cfo", 4500, 11, 1200, "tick+kind"]]}
        else:
            data = {"columns": ["id", "tick", "input_tokens", "output_tokens"],
                    "rows": [[4, 4400, 1000, 200]]}
        return httpx.Response(200, json=data, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", post)
    w.poll_accounting()
    s = w.spending(4724)
    assert s["agents"]["CFO"]["linked_receipts"][0]["cost_usd"] == 1200
    assert s["agents"]["CFO"]["logged_cash_usd"] is None
    assert s["agents"]["CEO"]["token_runs"][0]["input_tokens"] == 1000
    assert not s["errors"]


def test_status_summary_does_not_invent_zero_cash(tmp_path):
    from dashboard.leadership import classify

    assert classify("No orders sent. Held beam flight", "$0") == "hold"
    w = watcher(tmp_path)
    w.status = {"operator": {"last": {"tick": 4500, "result": "sent: queued"}}}
    assert w.timeline()[0]["cost"] is None


def test_accounting_keeps_rows_beyond_short_timeline(tmp_path):
    w = watcher(tmp_path)
    w.ledgers = {"CFO": [{"agent": "CFO", "tick": tick, "headline": f"buy {tick}",
                           "kind": "order", "cost": "$1"} for tick in range(4000, 4100)]}
    assert len(w.spending(4724)["agents"]["CFO"]["activity"]) == 100
    assert w.spending(4724)["agents"]["CFO"]["logged_cash_usd"] == 100
