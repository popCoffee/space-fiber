import inspect

from agents import crisis as c


def st(health=0.95, node="leo_freeflyer", power=1.0, temp=322.0, fault=False):
    return {"node": node, "health": health, "power": power, "temp": temp, "fault": fault}


def s(tick, stations=None, **kw):
    base = {"tick": tick, "nev": 20_000_000.0, "cash": 10_000_000.0, "debt": 0.0, "revenue": 40_000.0 * tick,
            "stations": stations or {"compute-6": st(), "compute-2": st(), "compute-4": st(0.71, "sel1_sentinel")},
            "failed": [], "orders": [], "strikes": {}, "hits": [], "price": 220.0, "debris": {"leo_freeflyer": 4.0}, "shocks": [], "rank": 1,
            "rival": "Bluehats", "rival_nev": 5_000_000.0}
    return {**base, **kw}


def rules(hist):
    return {r: sev for sev, r, _ in c.evaluate(hist)}


def test_cannot_send_orders():
    src = inspect.getsource(c)
    for banned in ("/v1/company/actions", "test-stand", "/v1/company/telemetry", "/v1/company/state", "ground.client", ".post("):
        assert banned not in src


def test_quiet_when_healthy_including_stable_unrepairable_station():
    assert rules([s(1500), s(1520), s(1560), s(1580)]) == {}


def test_repairs_behind_and_dying():
    fleet = {"compute-6": st(), "compute-2": st(0.80), "compute-3": st(0.40), "compute-4": st(0.71, "sel1_sentinel")}
    assert rules([s(1500, fleet)]) == {"repairs_behind": c.CRIT, "station_dying": c.CRIT}


def test_lost_station_and_repairer_down():
    before = {"compute-6": st(), "compute-2": st()}
    after = {"compute-6": st(0.5), "compute-2": st(0.03)}
    got = rules([s(1500, before), s(1520, after)])
    assert got["station_lost"] == c.CRIT and got["repairer_down"] == c.CRIT


def test_unrepairable_falling_overheat_and_throttle():
    a = {"compute-6": st(), "compute-4": st(0.71, "sel1_sentinel")}
    b = {"compute-6": st(power=0.15), "compute-4": st(0.64, "sel1_sentinel", power=0.15, temp=502.0)}
    got = rules([s(1500, a), s(1560, b)])
    assert got == {"unrepairable_falling": c.WARN, "overheat": c.CRIT, "fleet_throttled": c.CRIT}


def test_money_rules():
    hist = [s(1440), s(1500), s(1560, nev=19_000_000.0, cash=400_000.0, debt=5.0, revenue=40_000.0 * 1500 + 10_000.0 * 60)]
    assert rules(hist) == {"nev_drop": c.CRIT, "income_fall": c.WARN, "cash_low": c.WARN, "debt_up": c.WARN}


def test_environment_and_rivals():
    hist = [s(1500), s(1560, debris={"leo_freeflyer": 12.0, "sso_polar": 90.0}, shocks=["solar storm"],
                      rival_nev=15_000_000.0, failed=[{"tick": 1559, "summary": "repair refused"}])]
    assert rules(hist) == {"debris_leo_freeflyer": c.WARN, "shock": c.WARN, "rival_close": c.WARN, "order_failed": c.WARN}
    assert rules([s(1500), s(1520, rank=2)])["lead_lost"] == c.CRIT
    assert "rollback" in rules([s(1500), s(1480)])


def test_advisor_off_without_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert c.Advisor().plan([(c.WARN, "x", "y")], [s(1)]) is None


def test_defence_rules():
    got = rules([s(1500), s(1520, orders=[{"tick": 1519, "summary": "Scrapped compute-6"}], hits=["strike on compute-2"],
                         debris={"leo_freeflyer": 70.0}, strikes={"leo_freeflyer": 3})])
    assert got == {"order_seen": c.WARN, "we_were_hit": c.CRIT, "debris_leo_freeflyer": c.WARN}
    assert c.ROUTINE_ORDER.search("robotic repair restored asm-1 to 100%") and not c.ROUTINE_ORDER.search("uploaded flight software")


def test_takeover_watch_names_the_rival_and_the_tick():
    a = s(4300, nev=55_000_000.0, board={"co-s": ("Starbound", 23_000_000.0), "co-o": ("Orbital Foundry", 22_000_000.0)})
    b = s(4400, nev=57_000_000.0, board={"co-s": ("Starbound", 31_000_000.0), "co-o": ("Orbital Foundry", 23_500_000.0)})
    got = {r: (sev, msg) for sev, r, msg in c.evaluate([a, b])}
    sev, msg = got["takeover"]                      # 26M gap closing at 60k per tick: 433 ticks
    assert sev == c.CRIT and "Starbound" in msg and "4,833" in msg
    assert got["jump_co-s"][0] == c.WARN and "$8,000,000" in got["jump_co-s"][1]
    assert "jump_co-o" not in got


def test_takeover_watch_is_quiet_when_nobody_is_catching_us():
    a = s(4300, nev=55_000_000.0, board={"co-o": ("Orbital Foundry", 22_000_000.0)})
    b = s(4400, nev=57_000_000.0, board={"co-o": ("Orbital Foundry", 23_500_000.0)})
    assert not any(r == "takeover" or r.startswith("jump_") for _, r, _ in c.evaluate([a, b]))
    assert c.takeover([s(4400)]) == []              # no board in the sample: nothing to say
