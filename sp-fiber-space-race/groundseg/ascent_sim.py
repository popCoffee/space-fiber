"""Local 0.5 s polar RK4 ascent twin built from the published physics spec.

Costs nothing to run. It exists to catch bad guidance before a paid
qualification stand run. The stand remains the source of truth.
"""

import math
from dataclasses import dataclass, field
from pathlib import Path

MU = 398_600.4418e9
R_BODY = 6_371_000.0
G0 = 9.80665
ATM_TOP = 110_000.0
H_SCALE = 8400.0
RHO0 = 1.225
P0 = 101_325.0
PROPELLANT_ISP = {"kerolox": 342.0, "methalox": 378.0, "hydrolox": 455.0}

VM_BUILTINS = {
    name: getattr(math, name)
    for name in (
        "fabs sqrt sin cos tan asin acos atan atan2 hypot exp log log10 pow floor ceil "
        "radians degrees isnan isinf"
    ).split()
}
VM_BUILTINS.update(
    abs=abs, min=min, max=max, sum=sum, len=len, int=int, float=float, bool=bool,
    round=round, range=range, clamp=lambda x, lo, hi: max(lo, min(hi, x)),
)


def load_program(path):
    scope = {"__builtins__": {"__import__": __import__}, **VM_BUILTINS}
    exec(compile(Path(path).read_text(), str(path), "exec"), scope)
    return scope["step"]


@dataclass
class Stage:
    dry_t: float
    prop_t: float
    engines: int
    thrust_kn: float
    eps: float
    propellant: str

    @property
    def isp_vac(self):
        norm = max(0.0, min(1.0, math.log(self.eps / 8.0) / math.log(15.0)))
        return PROPELLANT_ISP[self.propellant] * (0.91 + 0.13 * norm)


@dataclass
class Vehicle:
    stages: list
    dry_total_t: float
    fairing_t: float
    fairing_d: float
    fairing_l: float
    max_q: float

    @classmethod
    def from_blueprint(cls, bp):
        stages = [
            Stage(s["dry_mass_t"], s["propellant_mass_t"], s["engine_count"],
                  s["thrust_per_engine_kn"], s["nozzle_expansion_ratio"], s["propellant"])
            for s in bp["stages"]
        ]
        f = bp["fairing"]
        return cls(stages, bp["dry_mass_t"], f["mass_t"], f["diameter_m"], f["length_m"], f["max_q_pa"])


@dataclass
class Result:
    outcome: str
    t: float
    alt_m: float
    apoapsis_m: float
    periapsis_m: float
    fuel_left_t: float
    max_q: float
    max_g: float
    s1_fuel_at_sep_t: float = 0.0
    trace: list = field(default_factory=list)


def atmosphere(h_asl, atm_disp=1.0):
    if h_asl >= ATM_TOP:
        return 0.0, 0.0
    h_eff = (1.04 if h_asl < 12_000.0 else 0.90) * H_SCALE
    tau = max(0.0, min(1.0, (ATM_TOP - h_asl) / 6000.0))
    scale = math.exp(-h_asl / h_eff) * tau * atm_disp
    return RHO0 * scale, P0 * scale


def wind(h_asl, shear, wind_disp=0.0):
    if shear == 0.0:
        return 0.0
    z = (h_asl - 11_500.0) / 4_200.0
    fade = max(0.0, min(1.0, (ATM_TOP - h_asl) / 35_000.0))
    sign = -1.0 if wind_disp < -0.15 else 1.0
    return sign * shear * (0.32 + 0.68 * math.exp(-0.5 * z * z)) * fade * (1.0 + 0.10 * wind_disp)


def apsides(r, vr, vt):
    energy = 0.5 * (vr * vr + vt * vt) - MU / r
    h = r * vt
    ecc = math.sqrt(max(0.0, 1.0 + 2.0 * energy * h * h / MU**2))
    if energy >= 0:
        return 1e12, r * 0 - R_BODY, ecc
    a = -MU / (2.0 * energy)
    return a * (1 + ecc) - R_BODY, a * (1 - ecc) - R_BODY, ecc


def simulate(vehicle, step, lat_deg, elevation_m, azimuth_deg, shear=0.0, payload_t=0.0,
             target_alt_m=220_000.0, max_t=1500.0, keep_trace=False,
             atm_disp=1.0, thrust_disp=1.0, wind_disp=0.0):
    v_rot = 465.1 * math.cos(math.radians(lat_deg)) * math.sin(math.radians(azimuth_deg))
    fuel = [s.prop_t for s in vehicle.stages]
    stage_idx, fairing = 0, True
    bus_t = vehicle.dry_total_t - vehicle.fairing_t - sum(s.dry_t for s in vehicle.stages)
    area = math.pi * (max(1.0, vehicle.fairing_d) / 2) ** 2
    fineness = max(1.5, min(12.0, vehicle.fairing_l / vehicle.fairing_d))
    cd_base = max(0.14, min(0.34, 0.34 / math.sqrt(fineness)))
    target = max(target_alt_m, ATM_TOP + 35_000.0)
    safe_peri = ATM_TOP + 35_000.0
    state = [R_BODY, 0.0, 0.0, v_rot]
    mem, t, settled, max_q, max_g, s1_left = {}, 0.0, 0, 0.0, 0.0, 0.0
    trace = []

    def mass_t():
        m = bus_t + payload_t + (vehicle.fairing_t if fairing else 0.0)
        return m + sum(vehicle.stages[i].dry_t + fuel[i] for i in range(stage_idx, len(vehicle.stages)))

    def env(r, vr, vt):
        h = max(0.0, r - R_BODY) + elevation_m
        rho, p = atmosphere(h, atm_disp)
        v_air_t = vt - v_rot * (r / R_BODY) - wind(h, shear, wind_disp)
        return rho, p, v_air_t, math.hypot(vr, v_air_t), h

    def engine(p_amb):
        s = vehicle.stages[stage_idx]
        loss = max(0.0, min(0.72, (p_amb / 101_325.0) * (0.045 + 0.0072 * s.eps)))
        eta = max(0.20, 1.0 - loss)
        return s.engines * s.thrust_kn * 1000.0 * eta * thrust_disp, s.isp_vac * eta

    def finish(outcome):
        apo, peri, _ = apsides(state[0], state[2], state[3])
        return Result(outcome, t, state[0] - R_BODY, apo, peri, fuel[stage_idx], max_q, max_g, s1_left, trace)

    while t < max_t:
        r, theta, vr, vt = state
        rho, p_amb, v_air_t, v_air, h = env(r, vr, vt)
        f_max, isp = engine(p_amb)
        m = mass_t() * 1000.0
        q = 0.5 * rho * v_air * v_air
        apo, peri, ecc = apsides(r, vr, vt)
        telem = {
            "phase": "ascent", "t": t, "alt_m": r - R_BODY, "r_m": r, "body_radius_m": R_BODY,
            "downrange_m": theta * R_BODY, "v_radial_ms": vr, "v_tangential_ms": vt,
            "v_rel_tangential_ms": vt - v_rot * (r / R_BODY), "v_air_ms": v_air,
            "dyn_pressure_pa": q, "max_q_limit_pa": vehicle.max_q if fairing else 14_000.0,
            "apoapsis_m": apo, "periapsis_m": peri, "target_alt_m": target,
            "local_g_ms2": MU / (r * r), "body_g_ms2": G0, "mass_t": m / 1000.0,
            "stage_idx": stage_idx, "stage_fuel_t": fuel[stage_idx],
            "max_thrust_kn": f_max / 1000.0, "max_accel_ms2": f_max / m, "isp_eff_s": isp,
            "fairing_attached": fairing, "atm_pressure_pa": p_amb, "min_throttle": 0.32,
            "rot_vel_ms": v_rot, "wind_shear_ms": shear,
        }
        try:
            cmd = step(telem, mem) or {}
        except Exception as error:  # a guidance bug is a failed flight
            return finish(f"script_error: {error!r}")
        throttle = cmd.get("throttle", 0.0) or 0.0
        throttle = 0.0 if throttle <= 0.0 else max(0.32, min(1.0, throttle))
        pitch = math.radians(max(-90.0, min(90.0, cmd.get("pitch_deg", 90.0))))
        if cmd.get("fairing_jettison") and fairing:
            fairing = False
        if cmd.get("stage_sep") and stage_idx + 1 < len(vehicle.stages):
            s1_left = fuel[stage_idx]
            stage_idx += 1
            continue
        if fuel[stage_idx] <= 0.0:
            throttle = 0.0

        limit = vehicle.max_q if fairing else 14_000.0
        max_q = max(max_q, q)
        if q > limit:
            return finish("rud_max_q")
        if v_air > 40.0 and q > 5000.0:
            fpa = math.atan2(vr, v_air_t) if v_air > 15.0 else math.pi / 2
            if q * math.sin(min(math.pi, abs(pitch - fpa))) > 0.30 * limit:
                return finish("rud_aoa")
        thrust = f_max * throttle
        g_load = thrust / m / G0
        max_g = max(max_g, g_load)
        if g_load > 13.0:
            return finish("rud_g")
        if peri >= safe_peri and ecc < 0.22 and apo < 4 * target:
            if throttle < 0.01:
                return finish("success")
            settled += 1
            if settled >= 4:
                return finish("success")
        else:
            settled = 0

        mdot = thrust / (isp * G0)

        def deriv(s, mass):
            rr, _, vrr, vtt = s
            rho_, _, vat, va, _ = env(rr, vrr, vtt)
            mach = va / max(180.0, math.sqrt(401.8 * max(190.0, 288.0 - 0.0055 * min(max(0.0, rr - R_BODY) + elevation_m, 12_000.0))))
            cd = cd_base + 0.28 * math.exp(-(((mach - 1.05) / 0.32) ** 2))
            cd += 0.13 / math.sqrt(max(0.3, mach * mach - 0.85)) if mach > 1.25 else 0.0
            cd *= 1.0 if fairing else 2.75
            drag = 0.5 * rho_ * va * va * cd * area
            d_r = -drag * vrr / va if va > 1e-6 else 0.0
            d_t = -drag * vat / va if va > 1e-6 else 0.0
            return [
                vrr,
                vtt / rr - v_rot / R_BODY,
                (thrust * math.sin(pitch) + d_r) / mass - MU / (rr * rr) + vtt * vtt / rr,
                (thrust * math.cos(pitch) + d_t) / mass - vrr * vtt / rr,
            ]

        dt = 0.5
        k1 = deriv(state, m)
        k2 = deriv([state[i] + 0.5 * dt * k1[i] for i in range(4)], m - 0.5 * dt * mdot)
        k3 = deriv([state[i] + 0.5 * dt * k2[i] for i in range(4)], m - 0.5 * dt * mdot)
        k4 = deriv([state[i] + dt * k3[i] for i in range(4)], m - dt * mdot)
        state = [state[i] + dt / 6 * (k1[i] + 2 * k2[i] + 2 * k3[i] + k4[i]) for i in range(4)]
        fuel[stage_idx] = max(0.0, fuel[stage_idx] - mdot * dt / 1000.0)
        t += dt
        if state[0] < R_BODY:
            if t < 5.0:
                state[0], state[2] = R_BODY, max(0.0, state[2])  # still held down on the pad
            else:
                return finish("crash")
        if keep_trace and int(t * 2) % 20 == 0:
            trace.append((t, state[0] - R_BODY, state[2], state[3], q, stage_idx, fuel[stage_idx], math.degrees(pitch)))
    return finish("timeout")
