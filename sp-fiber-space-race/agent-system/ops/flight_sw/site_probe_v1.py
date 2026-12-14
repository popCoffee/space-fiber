def step_site(telem, mem):
    # Scout probe / debris tug: keep the sensor and relay powered, stay cool, dodge debris.
    cmd = {"enabled": True, "duty_cycle": 1.0, "heater_kw": 0.0, "cryocooler_kw": 0.0, "coolant_loop": "dual"}
    cmd["edac_scrub"] = telem["edac_seu_count"] > 0
    if telem["sel_latched"]:
        cmd["avionics_power_cycle"] = True
        cmd["duty_cycle"] = 0.0
        return cmd
    if telem["collision_risk_pct"] > 1.2:
        cmd["evade_conjunction"] = True
    cmd["auto_repair"] = telem["health"] < 0.92 and telem["repair_parts_needed_t"] > 0.0

    # Solar gives far more than the probe draws, so only a nearly flat battery cuts load.
    if telem["battery_pct"] < 0.15:
        cmd["duty_cycle"] = 0.4
    t = telem["bus_temp_k"]
    if t > 340.0:
        cmd["duty_cycle"] = min(cmd["duty_cycle"], clamp((375.0 - t) / 35.0, 0.1, 1.0))
    if t < 248.0:
        cmd["heater_kw"] = clamp((252.0 - t) * 2.0, 2.0, 25.0)
    # Once loop A leaks, stay on B, unless B is worse.
    if telem["loop_a_kpa"] < 200.0 or mem.get("a_bad", False):
        mem["a_bad"] = True
        cmd["coolant_loop"] = "loop_b"
        if telem["loop_b_kpa"] < 120.0 and telem["loop_a_kpa"] > telem["loop_b_kpa"]:
            cmd["coolant_loop"] = "loop_a"
    return cmd
