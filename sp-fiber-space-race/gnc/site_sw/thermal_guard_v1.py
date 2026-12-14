def step_site(telem, mem):
    t = telem.get("bus_temp_k", 300.0)
    cmd = {"coolant_loop": 2, "edac_scrub": True, "auto_repair": True}
    if t > 385.0:
        cmd["duty_cycle"] = 0.0
    elif t > 360.0:
        cmd["duty_cycle"] = 0.3
    elif t > 340.0:
        cmd["duty_cycle"] = 0.7
    else:
        cmd["duty_cycle"] = 1.0
    if t < 240.0:
        cmd["heater_kw"] = 20.0
    return cmd
