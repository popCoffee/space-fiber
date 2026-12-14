"""CEO agent: durable steps, analyst tools, forecasting. No network, no model calls."""
import json
import random
from types import SimpleNamespace as NS

import pytest

from agents import ceo as ceo_mod
from lake import forecast
from lake.store import open_private, open_public


def block(name, inp, i=[0]):
    i[0] += 1
    return NS(type="tool_use", name=name, input=inp, id=f"tu{i[0]}")


class FakeLLM:
    """Scripts the model: CEO plans two experiments, analysts query + forecast + report, CEO publishes."""
    def __init__(self):
        self.calls, self.fail_brief = [], False
        self.beta = NS(messages=NS(create=self.create))

    def create(self, *, model, tools, messages, **_):
        names = [t["name"] for t in tools]
        self.calls.append(names[0] if len(names) == 1 else "analyst")
        if names == ["launch_experiments"]:
            content = [block("launch_experiments", {"experiments": [
                {"id": "lox", "question": "Is LOX getting scarcer?", "why_it_matters": "fuel"},
                {"id": "compute", "question": "Where is compute price going?", "why_it_matters": "income"}]})]
        elif names == ["publish_brief"]:
            if self.fail_brief:
                raise RuntimeError("container restarted")
            reports = json.loads(messages[-1]["content"].split("Analyst reports (JSON):\n")[1].split("\n\nPublish")[0])
            content = [block("publish_brief", {"headline": f"{len(reports)} findings", "situation": "ok", "plays": []})]
        elif len(messages) == 1:
            content = [block("query", {"sql": "SELECT count(*) FROM spot_prices"}),
                       block("forecast", {"sql": "SELECT tick, avg(price) FROM spot_prices GROUP BY 1 ORDER BY 1", "horizon_ticks": 64})]
        else:
            results = messages[-1]["content"]
            assert not any(r["is_error"] for r in results), results
            content = [block("report", {"answer": json.loads(results[1]["content"])["verdict"], "confidence": "medium", "limits": "one series"})]
        return NS(content=content, stop_reason="tool_use", usage=NS(input_tokens=10, output_tokens=5), stop_details=None)


@pytest.fixture
def agent(tmp_path):
    pub, priv = open_public(tmp_path / "lake.duckdb"), open_private(tmp_path / "private.duckdb")
    pub.writemany("INSERT INTO spot_prices(tick, hub, commodity, price) VALUES (?,?,?,?)", [(t * 16, "earth", "lox", 100 + 3.0 * t) for t in range(40)])
    pub.write("INSERT INTO ticks(tick) VALUES (640)")
    llm = FakeLLM()
    return ceo_mod.CEO(pub, priv, llm=llm), llm, priv


def test_run_resumes_without_repeating_finished_steps(agent):
    ceo, llm, priv = agent
    rid, tick = ceo.next_run()
    llm.fail_brief = True
    with pytest.raises(RuntimeError):
        ceo.run_once(rid, tick)
    assert priv.one("SELECT status FROM ceo_steps WHERE run_id=? AND step='brief'", [rid]) == "failed"
    first = list(llm.calls)
    assert first.count("launch_experiments") == 1 and first.count("analyst") == 4       # 2 analysts x 2 turns

    llm.fail_brief = False
    assert ceo.next_run() == (rid, tick)                         # the same run is picked up again
    brief = ceo.run_once(rid, tick)
    assert llm.calls[len(first):] == ["publish_brief"]           # plan and experiments were not redone
    assert brief["headline"] == "2 findings"
    assert priv.one("SELECT status FROM ceo_runs WHERE id=?", [rid]) == "done"
    assert priv.one("SELECT count(*) FROM ceo_briefs") == 1
    assert priv.one("SELECT count(*) FROM decisions WHERE actor='ceo'") == 1
    assert priv.one("SELECT count(*) FROM alerts WHERE kind='ceo_brief'") == 1
    assert ceo.next_run() is None                                # not due again yet


def test_analyst_tools_are_read_only_and_bounded(agent):
    ceo, _, _ = agent
    assert ceo.data_tool("query", {"sql": "DROP TABLE spot_prices"}).startswith("error")
    assert ceo.data_tool("query", {"sql": "SELECT * FROM read_text('/etc/hosts')"}).startswith("error")
    assert ceo.data_tool("forecast", {"sql": "SELECT tick, hub, price FROM spot_prices", "horizon_ticks": 64}).startswith("error")
    out = json.loads(ceo.data_tool("forecast", {"sql": "SELECT tick, price FROM spot_prices ORDER BY 1", "horizon_ticks": 64}))
    assert out["forecast"] > out["last_value"] and out["verdict"].startswith("clear")
    assert not any(t["name"] in ("submit_actions", "act") for t in ceo_mod.CEO_TOOLS + ceo_mod.ANALYST_TOOLS)


def test_forecast_does_not_call_noise_a_trend():
    flagged = 0
    for seed in range(30):
        random.seed(seed)
        out = forecast.forecast([(t * 16, 100 + random.gauss(0, 5)) for t in range(60)], 160)
        flagged += not out["verdict"].startswith("no trend")
    assert flagged <= 3
    assert "error" in forecast.forecast([(1, 2.0)], 16)


def test_ceo_can_reprice_within_bounds_only(agent):
    from lake import settings
    ceo, _, priv = agent
    before = dict(settings.load_prices(priv))
    try:
        changed = ceo.reprice(700, {"terminal_query_usd": 90, "messenger_usd": 5, "launch_rocket": 1}, "one buyer at $150, rival at $49")
        assert changed["terminal_query_usd"] == [before["terminal_query_usd"], 90.0]
        assert changed["messenger_usd"][1] == settings.PRICE_BOUNDS["messenger_usd"][0]      # clamped to the floor
        assert settings.PRICE_PER_QUERY_USD == 90.0 and set(changed) == {"terminal_query_usd", "messenger_usd"}
        assert priv.one("SELECT count(*) FROM decisions WHERE actor='ceo' AND decision LIKE 'reprice:%'") == 1
        assert priv.one("SELECT count(*) FROM alerts WHERE kind='reprice'") == 1
        assert ceo.reprice(701, {"terminal_query_usd": 90}, "same") == {}                    # no change, no noise
    finally:
        settings.PRICE_PER_QUERY_USD, settings.MESSENGER_PRICE_USD = before["terminal_query_usd"], before["messenger_usd"]


def test_feature_request_dispatches_engineer(agent, monkeypatch):
    import httpx
    ceo, _, priv = agent
    sent = {}

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, auth=headers["Authorization"], body=json)
        return httpx.Response(204, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.delenv("CEO_GITHUB_TOKEN", raising=False)
    assert ceo.request_feature(1, 700, {"title": "x"})["status"].startswith("requested")      # no token: stored only
    monkeypatch.setenv("CEO_GITHUB_TOKEN", "t0ken")
    monkeypatch.setenv("CEO_GITHUB_REPO", "o/r")
    out = ceo.request_feature(1, 700, {"title": "Per-hub price volatility view", "problem": "p" * 9000,
                                       "proposal": "add a view", "acceptance": "test passes"})
    assert out["status"] == "engineer_started" and sent["url"].endswith("/repos/o/r/dispatches")
    assert sent["body"]["event_type"] == "ceo-feature-request" and len(sent["body"]["client_payload"]["problem"]) == 3000
    assert priv.one("SELECT count(*) FROM feature_requests") == 2
