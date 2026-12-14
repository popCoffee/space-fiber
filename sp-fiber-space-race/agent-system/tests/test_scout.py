"""Scout probe: fuel maths against real flights, window margins, onboard code."""
import importlib
from pathlib import Path

import pytest

from gnc.lint_vm import load_controller

OPS = Path(__file__).resolve().parent.parent / "ops"


@pytest.fixture
def scout(monkeypatch):
    monkeypatch.syspath_prepend(str(OPS))
    return importlib.import_module("tools.scout")


def telem(**kw):
    return {"edac_seu_count": 0, "sel_latched": False, "collision_risk_pct": 0.0, "health": 1.0, "repair_parts_needed_t": 0.0,
            "battery_pct": 0.8, "bus_temp_k": 285.0, "loop_a_kpa": 300.0, "loop_b_kpa": 300.0, **kw}


def test_capability_matches_heavy_4_flight(scout):
    # heavy-4: 12.3 t payload, 47.58 t burned for 3613 m/s from 49.59 t on board (server receipt, tick 714)
    import math
    m0 = scout.SHIP_DRY_T + 12.3 + 49.59
    assert scout.VE * math.log(m0 / (m0 - 47.58)) == pytest.approx(3613, rel=0.005)


def test_windows_keep_margin(scout):
    w = scout.windows(1620, 1632)
    assert w and all(dv <= scout.capability() - scout.MARGIN_KMS for _, _, dv in w)


def test_second_probe_costs_moon_range(scout):
    assert scout.capability() < scout.capability(launched_t=scout.PROBE_T)


def test_unaffordable_window_is_refused(scout, monkeypatch):
    monkeypatch.setattr(scout, "moon_dv", lambda *a: 9.9)
    monkeypatch.setenv("SPACERACE_API_URL", "http://127.0.0.1:9"); monkeypatch.setenv("SPACERACE_API_TOKEN", "test")
    with pytest.raises(SystemExit, match="too much"):
        scout.fly("t", 1360, 188)


def test_rocket_not_bought_if_probe_refused(scout, monkeypatch):
    monkeypatch.setenv("SPACERACE_API_URL", "http://127.0.0.1:9"); monkeypatch.setenv("SPACERACE_API_TOKEN", "test")
    act, sent = importlib.import_module("tools.act"), []
    monkeypatch.setattr(act, "act", lambda key, actions, wait=0: sent.append(key) or [(1, {"ok": False, "summary": "refused"})] * len(actions))
    monkeypatch.setattr(importlib.import_module("tools.mission"), "pulse", lambda: (1, {"cash": 5e6}))
    with pytest.raises(SystemExit, match="probes"):
        scout.build("t")
    assert sent == ["scout-t-probes"]


def test_probe_code_handles_faults():
    step, _ = load_controller(str(OPS / "flight_sw/site_probe_v1.py"), "step_site")
    assert step(telem(), {})["duty_cycle"] == 1.0
    assert step(telem(sel_latched=True), {})["avionics_power_cycle"]
    assert step(telem(collision_risk_pct=5.0), {})["evade_conjunction"]
    assert step(telem(bus_temp_k=370.0), {})["duty_cycle"] < 0.2
    assert step(telem(bus_temp_k=230.0), {})["heater_kw"] > 0
    mem = {}
    step(telem(loop_a_kpa=100.0), mem)
    assert step(telem(), mem)["coolant_loop"] == "loop_b"
