"""Universal-variable Lambert solver + porkchop TOF search.

    uv run python -m astro.lambert leo_return llo_depot --tick 0 --tof 60:240:5
"""
from __future__ import annotations

import argparse
import math

from .kepler import MU, body_helio, central_body, helio_state, nodes, local_state, SIM_HOURS_PER_TICK


def _stumpff(z: float) -> tuple[float, float]:
    if z > 1e-6:
        s = math.sqrt(z)
        return (1 - math.cos(s)) / z, (s - math.sin(s)) / s**3
    if z < -1e-6:
        s = math.sqrt(-z)
        return (math.cosh(s) - 1) / -z, (math.sinh(s) - s) / s**3
    return 0.5 - z / 24, 1 / 6 - z / 120


def lambert(r1, r2, tof_s: float, mu: float, prograde: bool = True):
    """Returns (v1, v2) km/s for the short-way (prograde) transfer, or None."""
    R1, R2 = math.sqrt(sum(c * c for c in r1)), math.sqrt(sum(c * c for c in r2))
    cz = r1[0] * r2[1] - r1[1] * r2[0]
    cos_d = max(-1.0, min(1.0, sum(a * b for a, b in zip(r1, r2)) / (R1 * R2)))
    dnu = math.acos(cos_d)
    if (prograde and cz < 0) or (not prograde and cz >= 0):
        dnu = 2 * math.pi - dnu
    A = math.sin(dnu) * math.sqrt(R1 * R2 / (1 - cos_d)) if abs(1 - cos_d) > 1e-12 else 0.0
    if abs(A) < 1e-9:
        return None

    def y(z):
        C, S = _stumpff(z)
        return R1 + R2 + A * (z * S - 1) / math.sqrt(C)

    def F(z):
        C, S = _stumpff(z)
        yz = y(z)
        if yz < 0:
            return None
        return (yz / C) ** 1.5 * S + A * math.sqrt(yz) - math.sqrt(mu) * tof_s

    lo, hi = -4 * math.pi**2, 4 * math.pi**2 - 1e-3
    while y(lo) < 0:
        lo += 0.1
    flo, fhi = F(lo), F(hi)
    if flo is None or fhi is None or flo * fhi > 0:
        return None
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        fm = F(mid)
        if fm is None:
            lo = mid
            continue
        if abs(fm) < 1e-8:
            break
        if fm * flo < 0:
            hi = mid
        else:
            lo, flo = mid, fm
    z = mid
    yz = y(z)
    f = 1 - yz / R1
    g = A * math.sqrt(yz / mu)
    gdot = 1 - yz / R2
    v1 = tuple((r2[i] - f * r1[i]) / g for i in range(3))
    v2 = tuple((gdot * r2[i] - r1[i]) / g for i in range(3))
    return v1, v2


def _norm(v):
    return math.sqrt(sum(c * c for c in v))


def node_state_about(node_id: str, body: str, tick: float):
    """State of node relative to `body` (km, km/s)."""
    if body == "sun":
        return helio_state(node_id, tick)
    rn, vn = helio_state(node_id, tick)
    rb, vb = helio_state(body, tick) if body in nodes() else ((0, 0, 0), (0, 0, 0))
    return tuple(a - b for a, b in zip(rn, rb)), tuple(a - b for a, b in zip(vn, vb))


def _oberth(v_inf: float, mu: float, r: float) -> float:
    """Burn between a circular orbit of radius r and a hyperbola with excess speed v_inf (physics spec, section 3)."""
    v_circ = math.sqrt(mu / r)
    return math.sqrt(v_inf ** 2 + 2 * v_circ ** 2) - v_circ


def _interplanetary_dv(src, dst, bs, bd, depart_tick, tof_hours):
    """Planet-to-planet Lambert, plus the burns to escape the first planet's gravity and be captured by the second.

    Measuring against the spacecraft's own orbital speed instead gives burns below escape speed, which is impossible.
    """
    def state(node, body, tick):
        return helio_state(node, tick) if body == "sun" else body_helio(body, tick)

    def burn(node, body, v_inf):
        if body == "sun":
            return v_inf
        a = nodes()[node]["orbital_elements"]["a"]
        return _oberth(v_inf, MU[body], a)

    r1, v1 = state(src, bs, depart_tick)
    r2, v2 = state(dst, bd, depart_tick + tof_hours / SIM_HOURS_PER_TICK)
    sol = lambert(r1, r2, tof_hours * 3600.0, MU["sun"])
    if sol is None:
        return None
    dv1 = burn(src, bs, math.dist(sol[0], v1))
    dv2 = burn(dst, bd, math.dist(sol[1], v2))
    return {"body": "sun", "dv_depart_kms": dv1, "dv_arrive_kms": dv2, "dv_total_kms": dv1 + dv2}


def transfer_dv(src: str, dst: str, depart_tick: float, tof_hours: float):
    """Two-impulse dv (km/s) between node orbits about the common central body."""
    bs, bd = central_body(src), central_body(dst)
    body = bs if bs == bd else ("earth" if {bs, bd} <= {"earth", "moon"} else "sun")
    if body == "sun":
        return _interplanetary_dv(src, dst, bs, bd, depart_tick, tof_hours)
    mu = MU[body]
    r1, v1 = node_state_about(src, body, depart_tick)
    r2, v2 = node_state_about(dst, body, depart_tick + tof_hours / SIM_HOURS_PER_TICK)
    sol = lambert(r1, r2, tof_hours * 3600.0, mu)
    if sol is None:
        return None
    t1, t2 = sol
    dv1 = _norm([a - b for a, b in zip(t1, v1)])
    dv2 = _norm([a - b for a, b in zip(v2, t2)])
    return {"body": body, "dv_depart_kms": dv1, "dv_arrive_kms": dv2, "dv_total_kms": dv1 + dv2}


def porkchop(src: str, dst: str, depart_ticks, tofs_hours):
    best = None
    for t in depart_ticks:
        for tof in tofs_hours:
            r = transfer_dv(src, dst, t, tof)
            if r and (best is None or r["dv_total_kms"] < best["dv_total_kms"]):
                best = {**r, "depart_tick": t, "tof_hours": tof}
    return best


def _rng(spec: str):
    a, b, s = (float(x) for x in spec.split(":"))
    out, x = [], a
    while x <= b + 1e-9:
        out.append(x)
        x += s
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--tick", default="0:20:1", help="depart tick range a:b:step")
    ap.add_argument("--tof", default="24:2400:24", help="tof hours range a:b:step")
    a = ap.parse_args()
    print(porkchop(a.src, a.dst, _rng(a.tick), _rng(a.tof)))
