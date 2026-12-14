def step(telem, mem):
    TURN_ALT = 40000.0
    TURN_POW = 0.5
    END_PITCH = 20.0
    SEP_FUEL_T = 0.5
    HOLD_ALT = 175000.0
    PERI_GOAL = 158000.0
    APO_MAX = 500000.0

    r = telem["r_m"]
    rb = telem["body_radius_m"]
    # Server v18.3.0 dropped body_mu_m3_s2, which lost heavy-27 on the pad. Local gravity works on both versions.
    mu = telem["local_g_ms2"] * r * r
    vr = telem["v_radial_ms"]
    vt = telem["v_tangential_ms"]
    vh = max(telem["v_rel_tangential_ms"], 0.1)
    alt = telem["alt_m"]
    q = telem["dyn_pressure_pa"]
    if mem.get("first", None) == None:
        mem["first"] = telem["stage_idx"]
        mem["done"] = False
    upper = telem["stage_idx"] != mem["first"]

    # Orbit from vis-viva. Cut the engines once it is safe and stay off.
    energy = 0.5 * (vr * vr + vt * vt) - mu / r
    h = r * vt
    ecc = sqrt(max(0.0, 1.0 + 2.0 * energy * h * h / (mu * mu)))
    peri = -rb
    apo = 1.0e12
    if energy < 0.0:
        a = -mu / (2.0 * energy)
        peri = a * (1.0 - ecc) - rb
        apo = a * (1.0 + ecc) - rb
    if upper and peri >= PERI_GOAL and apo <= APO_MAX:
        mem["done"] = True
    if mem["done"]:
        return {"throttle": 0.0, "pitch_deg": 0.0}

    fpa = degrees(atan2(vr, vh))

    if not upper:
        # Pitch follows altitude, so a heavy or slow rocket still flies the same arc.
        pitch = 90.0
        if vr > 45.0:
            frac = clamp(alt / TURN_ALT, 0.0, 1.0)
            ref = 90.0 - (90.0 - END_PITCH) * frac ** TURN_POW
            pitch = ref + 1.0 * (ref - fpa)
            lim = clamp(120000.0 / max(q, 1.0), 4.0, 15.0)
            pitch = clamp(pitch, fpa - lim, fpa + lim)
        throttle = 1.0
        if q > 38000.0:
            throttle = clamp(1.0 - (q - 38000.0) / 12000.0, 0.5, 1.0)
        out = {"throttle": throttle, "pitch_deg": clamp(pitch, -10.0, 90.0)}
        if telem["stage_fuel_t"] <= SEP_FUEL_T:
            out["stage_sep"] = True
        return out

    # Upper stage: steer to HOLD_ALT with zero climb rate at the predicted burnout.
    acc = telem["max_thrust_kn"] / telem["mass_t"]
    ve = telem["isp_eff_s"] * 9.80665
    dv = max(0.0, sqrt(mu / r) - vt)
    cosp = max(0.6, mem.get("cosp", 0.95))
    tgo = max(25.0, ve / acc * (1.0 - exp(-dv / (ve * cosp))))
    grav = mu / (r * r) - vt * vt / r
    need = 6.0 * (HOLD_ALT - alt) / (tgo * tgo) - 4.0 * vr / tgo
    sinp = clamp((need + grav) / acc, -0.5, 0.8)
    mem["cosp"] = sqrt(1.0 - sinp * sinp)
    pitch = degrees(asin(sinp))
    if q > 800.0:
        pitch = clamp(pitch, fpa - 15.0, fpa + 15.0)
    out = {"throttle": 1.0, "pitch_deg": pitch}
    if telem["fairing_attached"] and alt > 112000.0:
        out["fairing_jettison"] = True
    return out
