def step_site(telem, mem):
    # Bensalem keeper v6: isolate leaking coolant loops, match load to power and heat,
    # relieve cryo tanks on spent stages, and dodge debris.
    gen = telem.get("solar_gen_kw", 0.0) + telem.get("nuclear_gen_kw", 0.0)
    base = telem.get("base_draw_kw", 0.0)
    full = max(telem.get("full_duty_draw_kw", 1.0), 1.0)
    temp = telem.get("bus_temp_k", 290.0)
    batt = telem.get("battery_pct", 50.0)
    la = telem.get("loop_a_kpa", 250.0)
    lb = telem.get("loop_b_kpa", 250.0)
    code = telem.get("anomaly_code", None)
    mem["dbg"] = [round(gen, 1), round(base, 1), round(full, 1), round(temp, 1), round(batt, 1),
                  round(telem.get("solar_flux", -1.0), 3), round(telem.get("last_power_ratio", -1.0), 2),
                  round(telem.get("heat_gen_kw", -1.0), 1), round(telem.get("heat_reject_kw", -1.0), 1),
                  round(telem.get("collision_risk_pct", -1.0), 1),
                  telem.get("cme_eta_ticks", -1), telem.get("repair_parts_needed_t", -1.0)]

    loop = 3
    if la < 0.8 * lb or la < 150.0:
        loop = 2
    if lb < 0.8 * la or lb < 150.0:
        loop = 1
    if la < 150.0 and lb < 150.0:
        loop = 3

    # full_duty_draw_kw is the whole bus at duty 1.0, so duty is simply the share the arrays can carry.
    duty = clamp(gen * 0.985 / full, 0.0, 1.0)
    hgen = telem.get("heat_gen_kw", 0.0)
    hrej = telem.get("heat_reject_kw", 0.0)
    if hgen > 1.0 and hrej > 1.0 and temp > 300.0:
        duty = min(duty, clamp(hrej / hgen, 0.1, 1.0))
    if temp > 324.0:
        duty = duty * clamp(1.0 - (temp - 324.0) / 20.0, 0.15, 1.0)
    mem["duty"] = duty

    out = {
        "enabled": True,
        "duty_cycle": duty,
        "priority": 1,
        "coolant_loop": loop,
        "auto_repair": True,
        "repair_kw": 12.0,
        "edac_scrub": telem.get("edac_seu_count", 0) > 0 or code == "edac_seu",
        "heater_kw": 6.0 if temp < 232.0 else 0.0,
        "evade_conjunction": True,
    }
    if telem.get("sel_latched", False):
        out["avionics_power_cycle"] = True
    if telem.get("solar_dust_coat", 0.0) > 0.05:
        out["eds_dust_sweep_kw"] = 8.0
    if telem.get("stack_fouling", 0.0) > 0.05:
        out["purge_valve_open"] = True
    if code == "gimbal_stiction" or code == "gimbal":
        out["gimbal_dither"] = True

    # Spent stages: dump residual cryogens instead of fighting boiloff with a tiny radiator.
    vent = {}
    lox = telem.get("fuel_lox_t", 0.0)
    lh2 = telem.get("fuel_lh2_t", 0.0)
    if lox > 0.0 and telem.get("lox_ullage_kpa", 0.0) > 240.0:
        vent["lox"] = lox
    if lh2 > 0.0 and telem.get("lh2_ullage_kpa", 0.0) > 240.0:
        vent["lh2"] = lh2
    if len(vent) > 0:
        out["vent"] = vent
    if telem.get("flare_active", False):
        out["edac_scrub"] = True
    mem["flare"] = telem.get("flare_active", False)
    return out
