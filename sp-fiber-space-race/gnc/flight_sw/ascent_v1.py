import math


def orbit_els(telem):
    mu = telem["body_mu_m3_s2"]
    R = telem["body_radius_m"]
    r = telem["r_m"]
    vr = telem["v_radial_ms"]
    vt = telem["v_tangential_ms"]
    E = 0.5 * (vr * vr + vt * vt) - mu / r
    h = r * vt
    e = sqrt(max(0.0, 1.0 + 2.0 * E * h * h / (mu * mu)))
    if E >= 0.0:
        return [1.0e12, -1.0e12, e]
    a = -mu / (2.0 * E)
    return [a * (1.0 + e) - R, a * (1.0 - e) - R, e]


def step(telem, mem):
    alt = telem["alt_m"]
    r = telem["r_m"]
    mu = telem["body_mu_m3_s2"]
    vr = telem["v_radial_ms"]
    vt = telem["v_tangential_ms"]
    q = telem["dyn_pressure_pa"]
    qlim = telem.get("max_q_limit_pa", 52000.0)
    sidx = telem["stage_idx"]
    fuel = telem["stage_fuel_t"]
    mass = telem["mass_t"]
    fmax = telem["max_thrust_kn"]
    aim = mem.get("aim_alt_m", 230000.0)
    peri_min = mem.get("peri_min_m", 160000.0)

    if mem.get("seco", False):
        return {"throttle": 0.0, "pitch_deg": 0.0}

    els = orbit_els(telem)
    apo = els[0]
    peri = els[1]
    ecc = els[2]

    # SECO: explicit cutoff once inside a safe orbit envelope.
    if peri >= peri_min and ecc < 0.2:
        mem["seco"] = True
        return {"throttle": 0.0, "pitch_deg": 0.0}

    cmd = {"throttle": 1.0, "pitch_deg": 90.0}

    # Staging on Stage-1 depletion.
    if sidx == 0 and fuel <= 0.05:
        cmd["stage_sep"] = True
        return cmd

    # Fairing above the sensible atmosphere only.
    if telem.get("fairing_attached", True) and alt > 115000.0:
        cmd["fairing_jettison"] = True

    # Max-Q throttle bucket.
    thr = 1.0
    if q > 0.70 * qlim:
        thr = clamp(1.0 - (q - 0.70 * qlim) / (0.20 * qlim), 0.32, 1.0)
    # Axial g limit (~4 g) for the light upper stage.
    if fmax > 0.0:
        thr = min(thr, clamp(4.0 * 9.80665 * mass / fmax, 0.32, 1.0))
    cmd["throttle"] = thr

    vrel = telem.get("v_rel_tangential_ms", vt - telem.get("rot_vel_ms", 0.0))
    fpa = degrees(atan2(vr, max(1.0, vrel)))

    if alt < 1200.0:
        pitch = 90.0
    elif alt < 4000.0:
        pitch = 86.0
    elif sidx == 0 and alt < 60000.0:
        # Gravity turn: follow air-relative flight path with a small bias.
        pitch = clamp(fpa - 1.5, 20.0, 89.0)
    else:
        # Closed-loop radial-velocity guidance toward the aim altitude.
        a_thr = fmax * thr / max(0.1, mass)
        vr_des = clamp(0.010 * (aim - alt), -150.0, 700.0)
        a_need = (vr_des - vr) / 25.0 + mu / (r * r) - vt * vt / r
        s = clamp(a_need / max(0.1, a_thr), -0.6, 0.95)
        pitch = degrees(asin(s))
    cmd["pitch_deg"] = pitch
    return cmd
