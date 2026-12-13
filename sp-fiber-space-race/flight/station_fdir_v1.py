def step_site(telem, mem):
    # Bensalem station keeper: never draw more than the arrays give, never cook the bus,
    # and step aside when debris gets close.
    gen = telem.get("solar_gen_kw", 0.0) + telem.get("nuclear_gen_kw", 0.0)
    base = telem.get("base_draw_kw", 0.0)
    full = max(telem.get("full_duty_draw_kw", 1.0), 1.0)
    temp = telem.get("bus_temp_k", 290.0)
    batt = telem.get("battery_pct", 50.0)
    duty = mem.get("duty", 0.6)

    span = max(full - base, 1.0)
    power_duty = clamp((gen * 0.97 - base) / span, 0.0, 1.0)
    if batt > 70.0:
        power_duty = min(1.0, power_duty + 0.04)
    if batt < 25.0:
        power_duty = power_duty * 0.8

    # Compute runs at full value up to 335 K. Hold a margin under it.
    heat_duty = 1.0
    if temp > 322.0:
        heat_duty = clamp(1.0 - (temp - 322.0) / 22.0, 0.15, 1.0)
    target = min(power_duty, heat_duty)
    duty = clamp(duty + clamp(target - duty, -0.25, 0.10), 0.0, 1.0)
    if telem.get("last_power_ratio", 1.0) < 0.98:
        duty = duty * 0.93
    mem["duty"] = duty

    out = {
        "enabled": True,
        "duty_cycle": duty,
        "priority": 1,
        "coolant_loop": 3,
        "auto_repair": True,
        "edac_scrub": telem.get("edac_seu_count", 0) > 0,
        "heater_kw": 6.0 if temp < 232.0 else 0.0,
    }
    if telem.get("sel_latched", False):
        out["avionics_power_cycle"] = True
    if telem.get("collision_risk_pct", 0.0) > 1.0 or telem.get("has_active_fault", False):
        out["evade_conjunction"] = True
    if telem.get("flare_active", False) or telem.get("cme_eta_ticks", 99) <= 1:
        out["duty_cycle"] = min(duty, 0.3)
        out["edac_scrub"] = True
    return out
