def step(telem, mem):
    # Lifting reentry: fly lift-up while sinking fast, roll lift sideways when shallow,
    # and point lift down if the capsule starts to climb, so it never skips back out.
    vr = telem["v_radial_ms"]
    alt = telem["alt_m"]
    bank = 0.0
    if vr > -25.0:
        bank = 85.0
    if vr > 5.0:
        bank = 180.0
    if alt < 30000.0:
        bank = 0.0
    return {"aoa_cmd_deg": 22.0, "bank_deg": bank, "throttle": 0.0}
