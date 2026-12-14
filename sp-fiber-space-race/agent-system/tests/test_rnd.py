import inspect
from types import SimpleNamespace as NS

from agents import rnd


def test_cannot_send_orders():
    src = inspect.getsource(rnd)
    for banned in (".put(", ".delete(", "ground.client", "/v1/company/actions", "test-stand", "/v1/company/telemetry"):
        assert banned not in src
    # the only POST is the read-only SQL query to our own data lake
    assert src.count(".post(") == 1 and 'self.http.post(f"{LAKE}/v1/query"' in src


def test_lake_query_refuses_anything_but_one_select(tmp_path, monkeypatch):
    monkeypatch.setattr(rnd, "STATE", tmp_path / "state.json")
    monkeypatch.setenv("SP_API_KEY", "test")
    o = rnd.Office(llm=object(), root=tmp_path)
    for sql in ("DROP TABLE leaderboard", "SELECT 1; SELECT 2", "update x set y=1", ""):
        assert o.tool("lake_query", {"sql": sql}, 1, "t") == "error: one SELECT statement only"
    monkeypatch.delenv("SP_API_KEY")
    monkeypatch.delenv("LAKE_INTERNAL_KEY", raising=False)     # agent containers have it set
    assert o.tool("lake_query", {"sql": "SELECT 1"}, 1, "t").startswith("error: the data lake key")


def test_curve_price_matches_live_sample():
    # tick 1282: base 620, supply 263.29, capacity 94.81 cleared at 221.03
    assert abs(rnd.curve_price(620.0, 263.2858, 94.8075) - 221.03) < 0.01


def test_usd_counts_cache_and_output():
    u = NS(input_tokens=1_000_000, output_tokens=100_000, cache_creation_input_tokens=0, cache_read_input_tokens=1_000_000)
    assert abs(rnd.usd(rnd.MASTER, u) - (4.0 + 0.4 + 2.0)) < 1e-9
    assert abs(rnd.usd(rnd.WORKER, NS(input_tokens=1_000_000, output_tokens=0)) - 0.10) < 1e-9


def test_ledger_new_skips_repairs_own_file_and_seen_rows(tmp_path):
    d = tmp_path / "ledger"
    d.mkdir()
    head = "| Time (PT) | Tick | Action | Cost | Result | Why |\n|---|---|---|---|---|---|\n"
    (d / "ken-claude.md").write_text(head + "| 11:00 | 1 | Old row | $0 | x | y |\n"
                                     "| 11:01 | 2 | Repaired `compute-2` at 89% | $0 | x | y |\n"
                                     "| 11:02 | 3 | FINDING: debris doubled | $0 | x | y |\n")
    (d / f"{rnd.AGENT}.md").write_text(head + "| 11:03 | 4 | PROPOSAL: mine | $0 | x | y |\n")
    rows, counts = rnd.ledger_new({"ledger_lines": {"ken-claude.md": 1}}, tmp_path)
    assert len(rows) == 1 and "FINDING" in rows[0]
    assert counts == {"ken-claude.md": 3}


def test_should_wake(monkeypatch):
    monkeypatch.setattr(rnd, "MAX_USD", 5.0)
    st = {"last_wake_tick": 1000, "docs_hash": "a", "spent_usd": 1.0}
    assert rnd.should_wake({}, 1, "a", []) == "startup"
    assert rnd.should_wake(st, 1050, "b", ["x FINDING"]) is None                  # inside the minimum gap
    assert rnd.should_wake(st, 1200, "b", []) == "game plan, handoff or a mission file changed"
    assert rnd.should_wake(st, 1200, "a", ["ken | Launched heavy-12 |"]) is None  # routine row
    assert "finding" in rnd.should_wake(st, 1200, "a", ["ken | **Loss** of $1 |"])
    assert rnd.should_wake(st, 1500, "a", []) == "interval"
    assert rnd.should_wake({**st, "spent_usd": 5.0}, 1500, "b", ["FINDING"]) is None  # budget used up


class FakeLLM:
    def __init__(self):
        self.calls = 0
        self.messages = self

    def create(self, **kw):
        self.calls += 1
        assert kw["model"] == rnd.WORKER
        return NS(stop_reason="end_turn", content=[NS(type="text", text="42 kW, section 5")],
                  usage=NS(input_tokens=1000, output_tokens=50))


def test_delegate_cap_and_memo(tmp_path, monkeypatch):
    monkeypatch.setattr(rnd, "STATE", tmp_path / ".cache" / "state.json")
    (tmp_path / "GAME_PLAN.md").write_text("plan")
    o = rnd.Office(llm=FakeLLM(), root=tmp_path)
    q = {"role": "thermal", "question": "radiator size?", "documents": ["game_plan"]}
    answers = [o.tool("delegate", q, 1300, "test") for _ in range(rnd.MAX_HAIKU + 1)]
    assert answers[0].startswith("42 kW") and answers[-1].startswith("error")
    assert o.llm.calls == rnd.MAX_HAIKU and o.wake_usd > 0

    memo = {"slug": "Mine Rare/Metals!", "title": "Mine rare metals", "recommendation": "Hold.", "body_markdown": "..."}
    assert o.tool("submit_memo", memo, 1300, "test") == "saved to rnd/t01300-mine-rare-metals.md"
    assert "Proposal only" in (tmp_path / "rnd" / "t01300-mine-rare-metals.md").read_text()
    assert o.tool("submit_memo", memo, 1300, "test").startswith("error")


class OverBudgetLLM:
    """Planner that keeps asking for tools; usage is priced far above the wake cap."""
    def __init__(self):
        self.turns = 0
        self.beta = self
        self.messages = self

    def create(self, **kw):
        self.turns += 1
        assert kw["cache_control"] == {"type": "ephemeral"}
        name = "read_ledger" if self.turns < 3 else "submit_memo"
        args = {"pattern": "x"} if name == "read_ledger" else {"slug": "m", "title": "T", "recommendation": "R", "body_markdown": "B"}
        if self.turns > 3:
            return NS(stop_reason="end_turn", content=[NS(type="text", text="done")], usage=NS(input_tokens=1, output_tokens=1))
        return NS(stop_reason="tool_use", content=[NS(type="tool_use", id=f"t{self.turns}", name=name, input=args)],
                  usage=NS(input_tokens=1_000_000, output_tokens=0))


def test_wake_stops_tools_once_over_budget_but_still_saves_the_memo(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rnd, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(rnd, "MAX_WAKE_USD", 1.0)
    (tmp_path / "ledger").mkdir()
    (tmp_path / "ledger" / "ken.md").write_text("| 1 | x |\n")
    o = rnd.Office(llm=OverBudgetLLM(), root=tmp_path)
    assert o.wake(100, "test", {"tick": 100}) == "done"
    out = capsys.readouterr().out
    assert out.count("budget is used up") == 2 and o.memo and (tmp_path / o.memo["path"]).exists()


def test_race_uses_the_recent_rate_and_marks_one_off_jumps(monkeypatch):
    monkeypatch.setattr(rnd, "PLANNING_DEADLINE_TICK", 9000)
    rows = [["Space-fiber", 4000, 52_000_000.0, 7_000.0, 13_000_000.0, 2_000_000.0, 5_000.0],
            ["Orbital Foundry", 4000, 19_000_000.0, 18_000.0, 6_800_000.0, 0.0, 20_000.0],
            ["Team Kevin #1", 4000, 15_000_000.0, 43_000.0, 5_800_000.0, 2_000_000.0, -1_000.0],
            ["teamx", 4000, 4_159_271.0, 0.0, 0.0, 0.0, 0.0]]
    got = {r["name"]: r for r in rnd.race(rows)}
    assert got["Orbital Foundry"]["passes_us_at_tick"] == 6200           # 33M gap closing at 15k per tick
    assert "one-off jump" in got["Team Kevin #1"]["note"] and "passes_us_at_tick" not in got["Team Kevin #1"]
    assert got["Team Kevin #1"]["straight_line_at_deadline"] == 15_000_000 - 1_000 * 5000
    assert "passes_us_at_tick" not in got["teamx"] and "note" not in got["Orbital Foundry"]
