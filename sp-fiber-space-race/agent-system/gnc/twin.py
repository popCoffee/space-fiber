"""Local 0.5 s polar 2D RK4 ascent twin (PHYSICS_SPEC §4). $0 iteration before HITL.

    uv run python -m gnc.twin gnc/flight_sw/ascent_v1.py --az 46.5 [--seed 7]
"""
from __future__ import annotations

import argparse
import json
import math
import random
from dataclasses import dataclass, field

from astro.launch import spaceport, v_rot as vrot_fn
from .lint_vm import load_controller
from .vehicles import STARTER_LIFTER, Vehicle

G0 = 9.80665
EARTH = dict(mu=3.986004418e14, R=6_371_000.0, rho0=1.225, H=8400.0, atm_top=110_000.0,
             p0=101_325.0, T0=288.0, gammaR=401.8, kSG=1.7415e-4)
DT = 0.5


@dataclass
class Result:
    outcome: str
    diagnostic: str
    t: float
    apo_m: float | None = None
    peri_m: float | None = None
    ecc: float | None = None
    peak_q: float = 0.0
    peak_g: float = 0.0
    prop_left_t: float = 0.0
    trace: list = field(default_factory=list)


def atmosphere(h_asl: float, atm_disp: float):
    b = EARTH
    if h_asl >= b["atm_top"]:
        return 0.0, 0.0, 300.0
    H = b["H"] * (1.04 if h_asl < 12_000 else 0.90)
    tau = min(1.0, max(0.0, (b["atm_top"] - h_asl) / 6000.0))
    ex = math.exp(-h_asl / H) * tau * atm_disp
    T = max(190.0, b["T0"] - 0.0055 * min(h_asl, 12_000.0))
    return b["rho0"] * ex, b["p0"] * ex, max(180.0, math.sqrt(b["gammaR"] * T))


def wind(h_asl: float, live_shear: float, wind_disp: float) -> float:
    z = (h_asl - 11_500.0) / 4200.0
    if live_shear:
        sign = -1.0 if wind_disp < -0.15 else 1.0
        fade = min(1.0, max(0.0, (EARTH["atm_top"] - h_asl) / 35_000.0))
        return sign * live_shear * (0.32 + 0.68 * math.exp(-0.5 * z * z)) * fade * (1.0 + 0.10 * wind_disp)
    return wind_disp * 26.0 * math.exp(-0.5 * z * z)


def cd_ascent(M: float, faired: bool, f: float) -> float:
    base = min(0.34, max(0.14, 0.34 / math.sqrt(f)))
    trans = 0.28 * math.exp(-(((M - 1.05) / 0.32) ** 2))
    sup = 0.13 / math.sqrt(max(0.3, M * M - 0.85)) if M > 1.25 else 0.0
    return (base + trans + sup) * (1.0 if faired else 2.75)


def orbit(r, vr, vt, mu, R):
    E = 0.5 * (vr * vr + vt * vt) - mu / r
    h = r * vt
    e = math.sqrt(max(0.0, 1 + 2 * E * h * h / (mu * mu)))
    if E >= 0:
        return None, None, e
    a = -mu / (2 * E)
    return a * (1 + e) - R, a * (1 - e) - R, e


def simulate(step, veh: Vehicle = STARTER_LIFTER, spaceport_id: str = "earth_uchinoura", az: float = 46.5,
             target_alt_m: float = 400_000.0, seed: int | None = None, live_shear: float = 0.0,
             max_t: float = 2400.0, keep_trace: bool = False) -> Result:
    sp = spaceport(spaceport_id)
    rng = random.Random(seed)
    atm_disp = rng.uniform(0.985, 1.015) if seed is not None else 1.0
    thr_disp = rng.uniform(0.990, 1.010) if seed is not None else 1.0
    wind_disp = rng.uniform(-1.0, 1.0) if seed is not None else 0.0
    if seed is not None and not live_shear:
        live_shear = 0.0

    mu, R = EARTH["mu"], EARTH["R"]
    elev = sp["elevation_m"]
    vrot = vrot_fn(sp["lat_deg"], az)
    stages = [dict(s=s, fuel=s.prop_t) for s in veh.stages]
    sidx = 0
    faired = True
    qmax_lim = veh.max_q_pa
    fair_mass = 0.0
    f_ratio = min(12.0, max(1.5, veh.fairing_l_m / veh.fairing_d_m))

    def mass():
        return sum(st["s"].dry_t + st["fuel"] for st in stages[sidx:]) + veh.payload_t + fair_mass

    r, th, vr, vt = R, 0.0, 0.0, vrot
    t = 0.0
    mem: dict = {}
    peak_q = peak_g = 0.0
    trace = []
    min_safe_peri = EARTH["atm_top"] + 35_000.0
    tgt = max(target_alt_m, EARTH["atm_top"] + 35_000.0)

    while t < max_t:
        alt = r - R
        h_asl = max(0.0, alt) + max(0.0, elev)
        rho, p_amb, a_snd = atmosphere(h_asl, atm_disp)
        vw = wind(h_asl, live_shear, wind_disp)
        v_air_t = vt - vrot * (r / R) - vw
        v_air = math.hypot(vr, v_air_t)
        Mach = v_air / a_snd
        Q = 0.5 * rho * v_air * v_air
        st = stages[sidx]["s"]
        eta = st.eta_p(p_amb)
        fmax_kn = st.n_engines * st.f_vac_kn * eta * thr_disp
        m_t = mass()
        telem = {
            "phase": "ascent", "body_id": "earth", "t": t, "alt_m": alt, "r_m": r, "body_radius_m": R,
            "body_mu_m3_s2": mu, "body_g_ms2": G0, "gravity_ms2": G0, "local_g_ms2": mu / (r * r),
            "rot_vel_ms": vrot, "escape_vel_ms": math.sqrt(2 * mu / r), "target_alt_m": target_alt_m,
            "downrange_m": th * R, "v_radial_ms": vr, "v_tangential_ms": vt, "v_rel_tangential_ms": v_air_t,
            "v_air_ms": v_air, "wind_shear_ms": live_shear, "speed_ms": math.hypot(vr, vt),
            "orbital_speed_ms": math.hypot(vr, vt), "mach": Mach, "dyn_pressure_pa": Q,
            "max_q_limit_pa": qmax_lim, "atm_pressure_pa": p_amb, "mass_t": m_t, "stage_idx": sidx,
            "stage_fuel_t": stages[sidx]["fuel"], "engine_count": st.n_engines,
            "single_engine_thrust_kn": st.f_vac_kn * eta, "min_throttle": 0.32, "max_thrust_kn": fmax_kn,
            "isp_eff_s": st.isp_vac * eta, "nozzle_eps": st.eps, "fairing_attached": faired,
        }
        cmd = step(telem, mem) or {}
        thr = float(cmd.get("throttle", 0.0))
        pitch = float(cmd.get("pitch_deg", 90.0))
        pitch = max(-90.0, min(90.0, pitch))
        if cmd.get("fairing_jettison") and faired:
            faired = False
            if h_asl < EARTH["atm_top"]:
                qmax_lim = 14_000.0
        if cmd.get("stage_sep") and sidx < len(stages) - 1:
            sidx += 1
            continue

        if keep_trace and int(t * 2) % 20 == 0:
            trace.append((round(t, 1), round(alt), round(vr), round(vt), round(Q), round(pitch, 1), round(thr, 2), sidx))

        # SECO / orbit check
        apo, peri, e = orbit(r, vr, vt, mu, R)
        if thr < 0.01 and t > 10:
            if apo is not None and peri >= min_safe_peri and e < 0.22 and apo < 4 * tgt:
                return Result("success", f"Orbit {peri/1e3:.1f} x {apo/1e3:.1f} km at T+{t:.1f}s", t, apo, peri, e,
                              peak_q, peak_g, stages[-1]["fuel"], trace)
            if mem.get("_coast_ok") is None and alt > EARTH["atm_top"] and vr < 0:
                return Result("failure", f"SECO outside orbit envelope (peri {None if peri is None else round(peri/1e3,1)} km)",
                              t, apo, peri, e, peak_q, peak_g, stages[-1]["fuel"], trace)

        # forces
        active = int(cmd.get("active_engines", st.n_engines))
        if thr > 0 and stages[sidx]["fuel"] > 0:
            F = fmax_kn * 1000 * min(1.0, max(0.32, thr)) * (active / st.n_engines)
            mdot = F / (st.isp_vac * eta * G0) / 1000.0  # t/s
        else:
            F, mdot = 0.0, 0.0
        cd = cd_ascent(Mach, faired, f_ratio)
        A = math.pi * (max(1.0, veh.fairing_d_m) / 2) ** 2
        D = 0.5 * rho * v_air * v_air * cd * A
        pr = math.radians(pitch)
        fpa = math.atan2(vr, v_air_t) if v_air > 15 else math.pi / 2
        aoa = min(math.pi, abs(pr - fpa)) if v_air > 40 else 0.0

        peak_q = max(peak_q, Q)
        g_load = (F + D) / (m_t * 1000) / G0
        peak_g = max(peak_g, g_load)
        if Q > qmax_lim:
            return Result("rud", f"Max-Q exceeded {Q:.0f} > {qmax_lim:.0f} Pa at T+{t:.1f}s", t, peak_q=peak_q, peak_g=peak_g)
        if Q > 5000 and Q * math.sin(aoa) > 0.30 * qmax_lim:
            return Result("rud", f"aero load Q*sin(aoa) at T+{t:.1f}s (aoa {math.degrees(aoa):.1f})", t, peak_q=peak_q, peak_g=peak_g)
        if g_load > 13.0:
            return Result("rud", f"axial load {g_load:.1f} g at T+{t:.1f}s", t, peak_q=peak_q, peak_g=peak_g)
        if not faired and h_asl < EARTH["atm_top"]:
            qd = EARTH["kSG"] * math.sqrt(rho / 1.5) * v_air ** 3
            if qd > 280_000:
                return Result("rud", f"unfaired heating at T+{t:.1f}s", t, peak_q=peak_q, peak_g=peak_g)

        def deriv(s, m):
            r_, th_, vr_, vt_ = s
            alt_ = r_ - R
            h_ = max(0.0, alt_) + max(0.0, elev)
            rho_, _, _ = atmosphere(h_, atm_disp)
            vat = vt_ - vrot * (r_ / R) - wind(h_, live_shear, wind_disp)
            va = math.hypot(vr_, vat)
            D_ = 0.5 * rho_ * va * va * cd * A
            Dr, Dt = (-D_ * vr_ / va, -D_ * vat / va) if va > 1e-6 else (0.0, 0.0)
            Fr, Ft = F * math.sin(pr), F * math.cos(pr)
            mk = m * 1000
            return (vr_, vt_ / r_ - vrot / R,
                    (Fr + Dr) / mk - mu / (r_ * r_) + vt_ * vt_ / r_,
                    (Ft + Dt) / mk - (vr_ * vt_) / r_)

        s0 = (r, th, vr, vt)
        k1 = deriv(s0, m_t)
        k2 = deriv(tuple(s0[i] + 0.5 * DT * k1[i] for i in range(4)), m_t - 0.5 * DT * mdot)
        k3 = deriv(tuple(s0[i] + 0.5 * DT * k2[i] for i in range(4)), m_t - 0.5 * DT * mdot)
        k4 = deriv(tuple(s0[i] + DT * k3[i] for i in range(4)), m_t - DT * mdot)
        r, th, vr, vt = (s0[i] + DT / 6 * (k1[i] + 2 * k2[i] + 2 * k3[i] + k4[i]) for i in range(4))
        stages[sidx]["fuel"] = max(0.0, stages[sidx]["fuel"] - mdot * DT)
        t += DT
        if r < R and t > 5:
            return Result("crash", f"impact at T+{t:.1f}s", t, peak_q=peak_q, peak_g=peak_g)

    apo, peri, e = orbit(r, vr, vt, mu, R)
    return Result("timeout", "no SECO before timeout", t, apo, peri, e, peak_q, peak_g)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("script")
    ap.add_argument("--az", type=float, default=46.5)
    ap.add_argument("--spaceport", default="earth_uchinoura")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--shear", type=float, default=0.0)
    ap.add_argument("--trace", action="store_true")
    a = ap.parse_args()
    step, _ = load_controller(a.script)
    res = simulate(step, spaceport_id=a.spaceport, az=a.az, seed=a.seed, live_shear=a.shear, keep_trace=a.trace)
    d = res.__dict__.copy()
    tr = d.pop("trace")
    print(json.dumps(d, indent=2, default=lambda x: round(x, 1)))
    if a.trace:
        print("t alt vr vt Q pitch thr stage")
        for row in tr:
            print(*row)
