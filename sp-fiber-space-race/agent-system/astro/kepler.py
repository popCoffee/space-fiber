"""J2000 Keplerian propagation of catalog nodes (PHYSICS_SPEC §3).

Units: km, s. Heliocentric `a` values in the catalog are AU; planetocentric are km.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

AU_KM = 149_597_870.7
SIM_HOURS_PER_TICK = 8.64
MU = {  # km^3/s^2
    "sun": 1.32712440018e11,
    "earth": 398_600.4418,
    "moon": 4_904.8695,
    "mars": 42_828.37,
    "jupiter": 126_686_534.0,
}
CATALOG = Path(__file__).resolve().parent.parent / "data" / "catalog.json"


@lru_cache(maxsize=1)
def nodes() -> dict[str, dict]:
    return {n["id"]: n for n in json.loads(CATALOG.read_text())["nodes"]}


def solve_kepler(M: float, e: float, tol: float = 1e-12) -> float:
    M = math.fmod(M, 2 * math.pi)
    E = M if e < 0.8 else math.pi
    for _ in range(60):
        d = (E - e * math.sin(E) - M) / (1 - e * math.cos(E))
        E -= d
        if abs(d) < tol:
            break
    return E


def _rot(x, y, inc, raan, argp):
    ci, si = math.cos(inc), math.sin(inc)
    cO, sO = math.cos(raan), math.sin(raan)
    cw, sw = math.cos(argp), math.sin(argp)
    X = (cO * cw - sO * sw * ci) * x + (-cO * sw - sO * cw * ci) * y
    Y = (sO * cw + cO * sw * ci) * x + (-sO * sw + cO * cw * ci) * y
    Z = (sw * si) * x + (cw * si) * y
    return X, Y, Z


def local_state(el: dict, sim_hours: float) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Position/velocity (km, km/s) relative to the element's parent frame."""
    parent = el.get("parent", "sun")
    a = el["a"] * (AU_KM if parent == "sun" else 1.0)
    e, T = el["e"], el["period_hours"]
    if not T:  # surface / fixed node
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    n = 2 * math.pi / (T * 3600.0)
    M = math.radians(el["mean_anomaly_0_deg"]) + n * sim_hours * 3600.0
    E = solve_kepler(M, e)
    xp, yp = a * (math.cos(E) - e), a * math.sqrt(1 - e * e) * math.sin(E)
    Edot = n / (1 - e * math.cos(E))
    vxp, vyp = -a * math.sin(E) * Edot, a * math.sqrt(1 - e * e) * math.cos(E) * Edot
    ang = (math.radians(el["inc_deg"]), math.radians(el["lon_asc_node_deg"]), math.radians(el["arg_periapsis_deg"]))
    return _rot(xp, yp, *ang), _rot(vxp, vyp, *ang)


# Bodies whose own orbits are not in the catalog (their nodes are surface nodes).
# Sim t=0 == J2000 (Earth helio longitude 100.46 deg matches catalog state_vector).
BODY_ELEMENTS = {
    "earth": {"a": 1.00000261, "e": 0.01671123, "inc_deg": 0.0, "lon_asc_node_deg": 0.0,
              "arg_periapsis_deg": 102.93768, "mean_anomaly_0_deg": -2.47311,
              "period_hours": 8766.15, "parent": "sun"},
    "moon": {"a": 384400.0, "e": 0.0549, "inc_deg": 5.145, "lon_asc_node_deg": 125.08,
             "arg_periapsis_deg": 318.15, "mean_anomaly_0_deg": 135.27,
             "period_hours": 655.728, "parent": "earth"},
    "jupiter": {"a": 5.202887, "e": 0.04838624, "inc_deg": 1.30439695, "lon_asc_node_deg": 100.47390909,
                "arg_periapsis_deg": -85.74542926, "mean_anomaly_0_deg": 19.66796068,
                "period_hours": 103982.0, "parent": "sun"},
}


def _frame_body(parent: str) -> str:
    p = parent.lower()
    if p.startswith("earth_moon") or p.startswith("earthmoon") or p.startswith("sun_earth") or p.startswith("sunearth"):
        return "earth"  # Lagrange frames: catalog elements are already primary-centred radii
    return p


def body_helio(body: str, tick: float):
    if body == "sun":
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    if body in BODY_ELEMENTS:
        el = BODY_ELEMENTS[body]
    else:
        ns = nodes()
        n = ns.get(body) or ns.get(body + "_orbit")
        if not n or not n.get("orbital_elements"):
            return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
        el = n["orbital_elements"]
        if _frame_body(el.get("parent", "sun")) == n["id"]:
            return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    lr, lv = local_state(el, tick * SIM_HOURS_PER_TICK)
    pr, pv = body_helio(_frame_body(el.get("parent", "sun")), tick)
    return tuple(a + b for a, b in zip(lr, pr)), tuple(a + b for a, b in zip(lv, pv))


def helio_state(node_id: str, tick: float):
    """Heliocentric state (km, km/s), ecliptic frame with z up."""
    n = nodes()[node_id]
    el = n.get("orbital_elements") or {}
    parent = _frame_body(el.get("parent", "sun"))
    if parent == node_id or not el.get("period_hours"):
        # surface / fixed node: ride on its body
        return body_helio(n.get("body_id") or parent, tick)
    lr, lv = local_state(el, tick * SIM_HOURS_PER_TICK)
    pr, pv = body_helio(parent, tick)
    return tuple(a + b for a, b in zip(lr, pr)), tuple(a + b for a, b in zip(lv, pv))


def to_catalog_frame(v):
    """Catalog state_vector uses y-up: (x, z, -y)."""
    return (v[0], v[2], -v[1])


def _primary(frame: str) -> str:
    return _frame_body(frame)


def central_body(node_id: str) -> str:
    """Body whose gravity dominates a node (for Lambert's mu)."""
    el = nodes()[node_id].get("orbital_elements") or {}
    p = _primary(el.get("parent", "sun"))
    return p if p in MU else "sun"
