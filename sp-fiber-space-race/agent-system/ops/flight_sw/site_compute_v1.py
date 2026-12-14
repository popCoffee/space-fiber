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
    # Match the load to the power coming in, and let the battery level trim it.
    gen = telem["solar_gen_kw"] + telem["nuclear_gen_kw"]
    need = max(1.0, telem["full_duty_draw_kw"])
    duty = clamp(gen / need + 0.5 * (batt - 0.5), 0.1, 1.0)
    if batt < 0.12:
        duty = min(duty, 0.1 if gen < 1.0 else 0.6 * gen / need)
    # Compute output derates above 335 K; damage starts at 395 K.
    if t > 336.0:
        duty = duty * clamp((362.0 - t) / 26.0, 0.0, 1.0)
    eta = telem["cme_eta_ticks"]
    if telem["flare_active"] or (eta >= 0.0 and eta <= 1.0):
        duty = min(duty, 0.15)
    if t < 248.0:
        cmd["heater_kw"] = clamp((252.0 - t) * 3.5, 5.0, 60.0)
        cmd["coolant_loop"] = "stowed"
    if telem["solar_dust_coat"] > 0.12 and batt > 0.5:
        cmd["eds_dust_sweep_kw"] = 12.0
    cmd["duty_cycle"] = clamp(duty, 0.0, 1.0)
    return cmd
