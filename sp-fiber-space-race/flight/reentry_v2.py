def step(telem, mem):
    # Lifting reentry: fly lift-up while sinking fast, roll lift sideways when shallow,
    # point lift down if the capsule starts to climb, then cushion touchdown with the engine.
    vr = telem["v_radial_ms"]
    alt = telem["alt_m"]
    bank = 0.0
    if vr > -25.0:
        bank = 85.0
    if vr > 5.0:
        bank = 180.0
    if alt < 30000.0:
        bank = 0.0
    throttle = 0.0
    if alt < 110.0 and vr < -3.0:
        throttle = 0.62
    return {"aoa_cmd_deg": 22.0, "bank_deg": bank, "throttle": throttle}
