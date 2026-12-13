import math


def step(telem, mem):
    alt = telem["alt_m"]
    vr = telem["v_radial_ms"]
    vt = telem["v_tangential_ms"]
    vrel = telem["v_rel_tangential_ms"]
    q = telem["dyn_pressure_pa"]
    qlim = telem["max_q_limit_pa"]
    r = telem["r_m"]
    peri = telem["periapsis_m"]
    stage = telem["stage_idx"]
    fuel = telem["stage_fuel_t"]
    out = {"throttle": 1.0, "pitch_deg": 90.0}

    if mem.get("done", False):
        out["throttle"] = 0.0
        out["pitch_deg"] = 0.0
        return out

    if stage == 0:
        # Booster: vertical rise, then an altitude-scheduled turn held close to the airflow.
        if alt > 250.0:
            frac = clamp((alt - 250.0) / 62000.0, 0.0, 1.0)
            prog = 90.0 - 68.0 * pow(frac, 0.62)
            pitch = prog
            vair = hypot(vr, vrel)
            if vair > 45.0 and q > 1500.0:
                fpa = degrees(atan2(vr, vrel))
                lim = degrees(asin(clamp(0.10 * qlim / q, 0.02, 1.0)))
                pitch = clamp(prog, fpa - lim, fpa + lim)
            out["pitch_deg"] = clamp(pitch, 0.0, 90.0)
        if q > 0.72 * qlim:
            out["throttle"] = clamp(1.0 - (q - 0.72 * qlim) / (0.20 * qlim), 0.40, 1.0)
        if fuel < 0.6:
            out["stage_sep"] = True
        return out

    # Upper stage: hold a vertical-speed profile toward the parking altitude, burn prograde.
    if alt > 114000.0 and telem["fairing_attached"]:
        out["fairing_jettison"] = True
    goal = max(telem["target_alt_m"], 185000.0)
    vr_des = clamp((goal - alt) / 55.0, -60.0, 450.0)
    acc = max(telem["max_accel_ms2"], 0.5)
    need = telem["local_g_ms2"] - vt * vt / r + (vr_des - vr) / 12.0
    sinp = clamp(need / acc, -0.35, 0.92)
    out["pitch_deg"] = degrees(asin(sinp))
    if peri >= 152000.0:
        mem["done"] = True
        out["throttle"] = 0.0
        out["pitch_deg"] = 0.0
    return out
