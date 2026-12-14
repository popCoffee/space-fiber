def step_site(telem, mem):
    # Small asteroid mine: one excavator and one refinery on solar power. Stay warm, stay powered, keep the drill clear.
    cmd = {"enabled": True, "duty_cycle": 1.0, "heater_kw": 0.0, "cryocooler_kw": 0.0, "coolant_loop": "dual", "drill_rpm": 120.0}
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
    gen = telem["solar_gen_kw"] + telem["nuclear_gen_kw"]
    need = max(1.0, telem["full_duty_draw_kw"])
    duty = clamp(0.97 * gen / need + 0.3 * (batt - 0.4), 0.05, 1.0)
    if t > 334.0:
        duty = duty * clamp((364.0 - t) / 30.0, 0.0, 1.0)
    if telem["loop_a_kpa"] < 200.0 or mem.get("a_bad", False):
        mem["a_bad"] = True
        cmd["coolant_loop"] = "loop_b"
        if telem["loop_b_kpa"] < 120.0 and telem["loop_a_kpa"] > telem["loop_b_kpa"]:
            cmd["coolant_loop"] = "loop_a"
    if t < 248.0:
        cmd["heater_kw"] = clamp((252.0 - t) * 3.5, 5.0, 60.0)
        if t < 240.0:
            cmd["coolant_loop"] = "stowed"
    if telem["solar_dust_coat"] > 0.12 and batt > 0.5:
        cmd["eds_dust_sweep_kw"] = 12.0
    # Ice glaze on the auger slows digging: bake it off and run the drill backwards until it is clear.
    if telem["auger_glaze_mm"] > 0.8 or (mem.get("clearing", False) and telem["auger_glaze_mm"] > 0.2):
        mem["clearing"] = True
        if batt > 0.3:
            cmd["bakeout_kw"] = 20.0
            cmd["drill_rpm"] = -40.0
    else:
        mem["clearing"] = False
    if telem["drill_bit_temp_k"] > 520.0:
        cmd["drill_rpm"] = 30.0
    cmd["duty_cycle"] = clamp(duty, 0.0, 1.0)
    return cmd
