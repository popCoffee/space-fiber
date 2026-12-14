def step_site(telem, mem):
    cmd = {"enabled": True, "duty_cycle": 1.0, "heater_kw": 0.0, "cryocooler_kw": 0.0, "coolant_loop": "dual"}
    cmd["edac_scrub"] = telem["edac_seu_count"] > 0
    cmd["auto_repair"] = telem["health"] < 0.92 and telem["repair_parts_needed_t"] > 0.0
    if telem["sel_latched"]:
        cmd["avionics_power_cycle"] = True
        cmd["duty_cycle"] = 0.0
        return cmd
    if telem["collision_risk_pct"] > 1.2:
        cmd["evade_conjunction"] = True

    batt = telem["battery_pct"]
    t = telem["bus_temp_k"]
    # Match the load to incoming power. The battery is small (130 kWh is about 4% of one
    # tick at full load), so it only gets a gentle say; a strong one makes the load swing.
    gen = telem["solar_gen_kw"] + telem["nuclear_gen_kw"]
    need = max(1.0, telem["full_duty_draw_kw"])
    duty = clamp(0.97 * gen / need + 0.04 * (batt - 0.5), 0.05, 1.0)
    prev = mem.get("duty", duty)
    duty = clamp(duty, prev - 0.25, prev + 0.08)
    # Compute output derates above 335 K; damage starts at 395 K.
    if t > 334.0:
        duty = duty * clamp((364.0 - t) / 30.0, 0.0, 1.0)
    mem["duty"] = duty
    # A leaking loop drags the other down in dual mode, so isolate onto the good one.
    if telem["loop_a_kpa"] < 200.0 or mem.get("a_bad", False):
        mem["a_bad"] = True
        cmd["coolant_loop"] = "loop_b"
        if telem["loop_b_kpa"] < 120.0 and telem["loop_a_kpa"] > telem["loop_b_kpa"]:
            cmd["coolant_loop"] = "loop_a"
    if t < 248.0:
        cmd["heater_kw"] = clamp((252.0 - t) * 3.5, 5.0, 60.0)
    if telem["solar_dust_coat"] > 0.12 and batt > 0.5:
        cmd["eds_dust_sweep_kw"] = 12.0
    # One-off clean-up: scrap metal filled the storage at this node and stopped the fabricators.
    left = mem.get("vent_left", 1200.0)
    if left > 0.0:
        cmd["vent"] = {"metals": 100.0}
        mem["vent_left"] = left - 100.0
    cmd["duty_cycle"] = clamp(duty, 0.0, 1.0)
    return cmd
