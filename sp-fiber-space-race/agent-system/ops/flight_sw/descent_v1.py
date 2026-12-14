import math
def step(telem, mem):
    # Microgravity landing. One engine pulse changes speed far more than the touchdown limit allows, so the craft
    # coasts whenever it is already sinking gently, and makes small corrections with two pulses that mostly cancel.
    alt = telem["alt_m"]
    vr = telem["v_radial_ms"]
    vt = telem["v_rel_tangential_ms"]
    safe = telem["max_touchdown_speed_ms"]
    low = telem["min_throttle"]
    cmd = {"throttle": 0.0, "pitch_deg": 90.0, "anchor_grapple": alt < 40.0, "active_engines": 1}
    if alt < 800.0 and telem["terrain_slope_deg"] > 20.0:
        cmd["divert_cmd_ms"] = 12.0
    if telem["mass_t"] <= 0.0:
        return cmd
    full = 0.5 * telem["single_engine_thrust_kn"] / telem["mass_t"]     # speed change from one half-second step
    if mem.get("second", 0.0) > 0.0:
        cmd["throttle"] = mem["second"]
        cmd["pitch_deg"] = mem["second_pitch"]
        mem["second"] = 0.0
        return cmd
    if vr < -0.3 * safe and vr > -0.8 * safe and abs(vt) < 0.35 * safe:
        return cmd
    dr = -0.55 * safe - vr
    dt = -vt
    need = math.hypot(dr, dt)
    aim = math.atan2(dr, dt)
    if need >= low * full:
        cmd["throttle"] = clamp(need / full, low, 1.0)
        cmd["pitch_deg"] = math.degrees(aim)
        return cmd
    off = math.acos(clamp(need / (2.0 * low * full), 0.0, 1.0))
    a = math.degrees(aim + off)
    b = math.degrees(aim - off)
    if a > 180.0:
        a = a - 360.0
    if b < -180.0:
        b = b + 360.0
    cmd["throttle"] = low
    cmd["pitch_deg"] = a
    mem["second"] = low
    mem["second_pitch"] = b
    return cmd
