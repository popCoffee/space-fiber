"""Local 0.5 s RK4 ascent twin, written from spacerace-docs/docs_physics section 4."""
import math, random
from dataclasses import dataclass, field

G0, R, MU, RHO0, P0, H, TOP, T0 = 9.80665, 6371000.0, 3.986004418e14, 1.225, 101325.0, 8400.0, 110000.0, 288.0
K_SG, GAMMA_R, DT = 1.7415e-4, 401.8, 0.5
MIN_PERI, PARKING = 145000.0, 220000.0
ISP = {"kerolox": 342.0, "methalox": 378.0, "hydrolox": 455.0}

@dataclass
class Stage:
    prop_t: float; dry_t: float; engines: int; thrust_kn: float; eps: float; propellant: str
    @property
    def isp_vac(self):
        return ISP[self.propellant] * (0.91 + 0.13 * min(1, max(0, math.log(self.eps / 8) / math.log(15))))

@dataclass
class Vehicle:
    stages: list
    fairing_t: float; fairing_d: float; fairing_l: float; max_q: float
    other_dry_t: float = 0.0   # blueprint dry mass not attributed to a stage or the fairing

STARTER = Vehicle(
    [Stage(410.0, 31.62721739130435, 9, 890.0, 16.0, "methalox"),
     Stage(110.0, 9.988695652173911, 2, 580.0, 78.0, "hydrolox")],
    1.6153846153846154, 4.8, 12.5, 54000.0,
    47.443297658862875 - 31.62721739130435 - 9.988695652173911 - 1.6153846153846154)

@dataclass
class Result:
    ok: bool; outcome: str; t: float; peri_km: float = 0; apo_km: float = 0; ecc: float = 0
    prop_left_t: float = 0; peak_q: float = 0; peak_g: float = 0; sep_t: float = 0
    trace: list = field(default_factory=list)

def orbit(r, vr, vt):
    e_ = 0.5 * (vr * vr + vt * vt) - MU / r
    h = r * vt
    ecc = math.sqrt(max(0.0, 1 + 2 * e_ * h * h / MU ** 2))
    if e_ >= 0: return ecc, math.inf, -R
    a = -MU / (2 * e_)
    return ecc, a * (1 + ecc) - R, a * (1 - ecc) - R

def atmosphere(h_asl, disp):
    if h_asl >= TOP: return 0.0, 0.0, 300.0
    h = max(0.0, h_asl)
    he = (1.04 if h < 12000 else 0.90) * H
    f = math.exp(-h / he) * min(1.0, max(0.0, (TOP - h) / 6000)) * disp
    return RHO0 * f, P0 * f, max(180.0, math.sqrt(GAMMA_R * max(190.0, T0 - 0.0055 * min(h, 12000))))

def wind(h, shear, wd):
    z = (h - 11500.0) / 4200.0
    if shear:
        return (-1 if wd < -0.15 else 1) * shear * (0.32 + 0.68 * math.exp(-0.5 * z * z)) * min(1, max(0, (TOP - h) / 35000)) * (1 + 0.10 * wd)
    return wd * 26.0 * math.exp(-0.5 * z * z)

def simulate(step, payload_t=0.0, azimuth=46.54, lat=31.251, elev=210.0, shear=7.0, seed=None,
             vehicle=STARTER, trace=False, t_max=1400.0):
    rng = random.Random(seed)
    ad, td, wd = (rng.uniform(.985, 1.015), rng.uniform(.99, 1.01), rng.uniform(-1, 1)) if seed is not None else (1.0, 1.0, 0.0)
    vrot = 465.1 * math.cos(math.radians(lat)) * math.sin(math.radians(azimuth))
    r, th, vr, vt, t, idx, fairing = R, 0.0, 0.0, vrot, 0.0, 0, True
    fuel = vehicle.stages[0].prop_t
    mem, peak_q, peak_g, sep_t, rows = {}, 0.0, 0.0, 0.0, []
    area = math.pi * (max(1.0, vehicle.fairing_d) / 2) ** 2
    cdb = min(.34, max(.14, .34 / math.sqrt(min(12, max(1.5, vehicle.fairing_l / vehicle.fairing_d)))))

    def dry():
        return (sum(s.dry_t for s in vehicle.stages[idx:]) + sum(s.prop_t for s in vehicle.stages[idx + 1:])
                + vehicle.other_dry_t + payload_t + (vehicle.fairing_t if fairing else 0))

    def forces(r, vr, vt, m, thr, n, pitch):
        st = vehicle.stages[idx]; h = max(0.0, r - R) + elev
        rho, p, a = atmosphere(h, ad)
        vat = vt - vrot * (r / R) - (wind(h, shear, wd) if h < TOP else 0.0)
        va = math.hypot(vr, vat); M = va / a; q = 0.5 * rho * va * va
        cd = cdb + .28 * math.exp(-((M - 1.05) / .32) ** 2) + (.13 / math.sqrt(max(.3, M * M - .85)) if M > 1.25 else 0)
        D = q * cd * (1 if fairing else 2.75) * area
        eta = max(.20, 1 - min(.72, max(0, p / 101325 * (.045 + .0072 * st.eps))))
        fmax = st.engines * st.thrust_kn * 1000 * eta * td
        F = fmax * thr * n / st.engines if thr > 0 else 0.0
        isp = st.isp_vac * eta
        dr, dt_ = (-D * vr / va, -D * vat / va) if va > 1e-6 else (0.0, 0.0)
        return dict(ar=(F * math.sin(pitch) + dr) / m, at=(F * math.cos(pitch) + dt_) / m, mdot=F / (isp * G0), q=q, M=M,
                    va=va, vat=vat, rho=rho, p=p, fmax=fmax, isp=isp, g=math.hypot(F - D if F else D, 0) / m / G0)

    def fail(name):
        ecc, ap, pe = orbit(r, vr, vt)
        return Result(False, name, t, pe / 1e3, ap / 1e3, ecc, fuel if idx else 0, peak_q, peak_g, sep_t, rows)

    pitch = math.pi / 2
    while t < t_max:
        st = vehicle.stages[idx]; m = (dry() + fuel) * 1000
        s = forces(r, vr, vt, m, 0, st.engines, pitch)
        fpa = math.atan2(vr, s["vat"]) if s["va"] > 15 else math.pi / 2
        telem = dict(phase="ascent", body_id="earth", t=t, alt_m=r - R, r_m=r, body_radius_m=R, body_mu_m3_s2=MU, body_g_ms2=G0,
            gravity_ms2=G0, local_g_ms2=MU / r ** 2, rot_vel_ms=vrot, escape_vel_ms=math.sqrt(2 * MU / r), target_alt_m=PARKING,
            downrange_m=th * R, v_radial_ms=vr, v_tangential_ms=vt, v_rel_tangential_ms=vt - vrot * r / R,
            v_surface_ms=math.hypot(vr, vt - vrot * r / R), v_air_ms=s["va"], wind_shear_ms=shear, orbital_speed_ms=math.sqrt(MU / r),
            speed_ms=math.hypot(vr, vt), mach=s["M"], dyn_pressure_pa=s["q"], max_q_limit_pa=vehicle.max_q,
            aoa_deg=math.degrees(abs(pitch - fpa)) if s["va"] > 40 else 0.0, atm_pressure_pa=s["p"], mass_t=m / 1000, stage_idx=idx,
            stage_fuel_t=fuel, engine_count=st.engines, single_engine_thrust_kn=st.thrust_kn, min_throttle=.32,
            max_thrust_kn=s["fmax"] / 1000, isp_eff_s=s["isp"], nozzle_eps=st.eps, fairing_attached=fairing)
        cmd = step(telem, mem)
        pitch = math.radians(min(90, max(-90, cmd.get("pitch_deg", 90))))
        if cmd.get("fairing_jettison"): fairing = False
        if cmd.get("stage_sep") and idx + 1 < len(vehicle.stages):
            idx += 1; st = vehicle.stages[idx]; fuel = st.prop_t; sep_t = t
        thr = cmd.get("throttle", 0.0); thr = 0.0 if thr < .01 or fuel <= 0 else min(1, max(.32, thr))
        n = min(st.engines, max(1, int(cmd.get("active_engines", st.engines))))
        m = (dry() + fuel) * 1000
        ecc, ap, pe = orbit(r, vr, vt)
        if cmd.get("throttle", 0.0) < .01 and pe >= MIN_PERI and ecc < .22 and ap < 4 * PARKING:
            return Result(True, "orbit", t, pe / 1e3, ap / 1e3, ecc, fuel, peak_q, peak_g, sep_t, rows)

        def deriv(y):
            r_, th_, vr_, vt_, m_ = y
            f = forces(r_, vr_, vt_, m_, thr, n, pitch)
            return (vr_, vt_ / r_ - vrot / R, f["ar"] - MU / r_ ** 2 + vt_ ** 2 / r_, f["at"] - vr_ * vt_ / r_, -f["mdot"])
        y = (r, th, vr, vt, m)
        k1 = deriv(y); k2 = deriv([a + DT / 2 * b for a, b in zip(y, k1)])
        k3 = deriv([a + DT / 2 * b for a, b in zip(y, k2)]); k4 = deriv([a + DT * b for a, b in zip(y, k3)])
        r, th, vr, vt, m2 = [a + DT / 6 * (b + 2 * c + 2 * d + e) for a, b, c, d, e in zip(y, k1, k2, k3, k4)]
        fuel = max(0.0, fuel - (m - m2) / 1000); t += DT
        if r < R:
            if t < 5: r, vr = R, max(0.0, vr)
            else: return fail("crash")
        f = forces(r, vr, vt, (dry() + fuel) * 1000, thr, n, pitch)
        fpa = math.atan2(vr, f["vat"]) if f["va"] > 15 else math.pi / 2
        aoa = min(math.pi, abs(pitch - fpa)) if f["va"] > 40 else 0.0
        peak_q, peak_g = max(peak_q, f["q"]), max(peak_g, f["g"])
        if trace: rows.append((t, idx, r - R, vr, vt, fuel, math.degrees(pitch), f["q"], math.degrees(aoa), f["g"]))
        if f["q"] > (vehicle.max_q if fairing else 14000): return fail("rud_max_q")
        if f["q"] > 5000 and f["q"] * math.sin(aoa) > .30 * vehicle.max_q: return fail("rud_aoa")
        if not fairing and K_SG * math.sqrt(f["rho"] / 1.5) * f["va"] ** 3 > 280000: return fail("rud_heat")
        if f["g"] > 13: return fail("rud_g")
    return fail("timeout")
