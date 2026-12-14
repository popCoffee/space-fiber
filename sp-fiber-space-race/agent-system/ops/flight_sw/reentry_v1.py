def step(telem, mem):
    AOA = 12.0
    G_SOFT = 6.0
    aoa = AOA
    g = telem["g_load"]
    vr = telem["v_radial_ms"]
    alt = telem["alt_m"]
    if g > G_SOFT:
        aoa = clamp(AOA + (g - G_SOFT) * 6.0, AOA, 30.0)
    if vr > -20.0 and alt > 45000.0 and telem["speed_ms"] > 3000.0:
        aoa = -15.0
    return {"aoa_cmd_deg": aoa, "bank_deg": 0.0, "throttle": 0.0}
