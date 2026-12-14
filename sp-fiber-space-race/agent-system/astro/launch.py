"""Earth launch azimuth / inclination geometry (PHYSICS_SPEC §2).

    uv run python -m astro.launch earth_uchinoura leo_return
"""
from __future__ import annotations

import json
import math
import sys

from .kepler import CATALOG

SHELL_INC = {"leo_equatorial": 2.5, "leo_return": 51.64, "leo_freeflyer": 28.5,
             "sso_polar": 97.6, "meo_ring": 55.0, "geo_ring": 0.2}
SHELL_A_KM = {"leo_equatorial": 6778, "leo_return": 6778, "leo_freeflyer": 6938,
              "sso_polar": 6998, "meo_ring": 26578, "geo_ring": 42164}
MU_EARTH_KM = 398_600.4418


def spaceport(sp_id: str) -> dict:
    for s in json.loads(CATALOG.read_text())["earth_spaceports"]:
        if s["id"] == sp_id:
            return s
    raise KeyError(sp_id)


def inclination(lat_deg: float, az_deg: float) -> float:
    return math.degrees(math.acos(max(-1, min(1, math.cos(math.radians(lat_deg)) * math.sin(math.radians(az_deg))))))


def v_rot(lat_deg: float, az_deg: float) -> float:
    return 465.1 * math.cos(math.radians(lat_deg)) * math.sin(math.radians(az_deg))


def plane_change_dv(inc_a: float, inc_t: float, a_km: float) -> float:
    v = math.sqrt(MU_EARTH_KM / a_km) * 1000
    return 2 * v * math.sin(math.radians(abs(inc_a - inc_t)) / 2)


def best_azimuth(sp_id: str, shell: str) -> dict:
    sp = spaceport(sp_id)
    lat, lo, hi = sp["lat_deg"], sp["min_azimuth_deg"], sp["max_azimuth_deg"]
    inc_t, a = SHELL_INC[shell], SHELL_A_KM[shell]
    best = None
    az = lo
    while az <= hi + 1e-9:
        inc = inclination(lat, az)
        cost = plane_change_dv(inc, inc_t, a) - v_rot(lat, az)  # lower is better
        if best is None or cost < best["cost_ms"]:
            best = {"azimuth_deg": round(az, 2), "inc_deg": round(inc, 3), "v_rot_ms": round(v_rot(lat, az), 1),
                    "plane_change_ms": round(plane_change_dv(inc, inc_t, a), 1), "cost_ms": cost}
        az += 0.05
    best["cost_ms"] = round(best["cost_ms"], 1)
    return {"spaceport": sp_id, "lat_deg": lat, "corridor": [lo, hi], "shell": shell, **best}


if __name__ == "__main__":
    sp = sys.argv[1] if len(sys.argv) > 1 else "earth_uchinoura"
    shells = sys.argv[2:] or list(SHELL_INC)
    for sh in shells:
        print(best_azimuth(sp, sh))
