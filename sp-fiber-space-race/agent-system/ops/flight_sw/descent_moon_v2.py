import math
def step(telem, mem):
    # Moon landing with the heavy upper stage. One engine at its lowest setting still pushes harder than lunar gravity,
    # so near the ground this fires single half-second pulses, and only when the pulse leaves us closer to the wanted speed.
    alt = telem["alt_m"]
    vr = telem["v_radial_ms"]
    vt = telem["v_rel_tangential_ms"]
    cmd = {"throttle": 0.0, "pitch_deg": 90.0}
    if alt < 800.0 and telem["terrain_slope_deg"] > 12.0:
        cmd["divert_cmd_ms"] = 12.0
    m = telem["mass_t"]
    if m <= 0.0:
        return cmd
    g = telem["local_g_ms2"]
    n = max(1.0, telem["engine_count"])
    one = telem["single_engine_thrust_kn"] / m
    amax = one * n
    low = telem["min_throttle"]
    h = max(alt - 20.0, 0.0)
    up = max(0.15 * g, min(0.5 * amax - g, 4.0))
    want = -math.sqrt(6.0 + 2.0 * up * h)
    want = max(want, -0.06 * h - 2.5)
    if alt < 600.0 and abs(vt) < 15.0:
        # Predict the speed after half a second with and without the smallest pulse, and pick the better one.
        need = (want - vr) / 0.5 + g
        at = clamp(-vt / 0.5, -0.35 * max(need, low * one), 0.35 * max(need, low * one))
        force = math.hypot(max(need, 0.0), at)
        if need <= 0.0 or force < 0.5 * low * one:
            return cmd
        k = 1.0
        while k < n and k * one < force:
            k += 1.0
        cmd["active_engines"] = int(k)
        cmd["throttle"] = clamp(force / (k * one), low, 1.0)
        cmd["pitch_deg"] = math.degrees(math.atan2(max(need, low * one), at))
        return cmd
    ar = g + (want - vr) * 0.35 - vt * vt / (alt + 1737400.0)
    at = clamp(-vt * 0.35, -0.9 * amax, 0.9 * amax)
    ar = clamp(ar, 0.0, 0.95 * amax)
    room = math.sqrt(max(amax * amax - ar * ar, 0.0))
    at = clamp(at, -room, room)
    force = math.hypot(ar, at)
    if force < 0.6 * low * one:
        return cmd
    k = 1.0
    while k < n and k * one < force:
        k += 1.0
    cmd["active_engines"] = int(k)
    cmd["throttle"] = clamp(force / (k * one), low, 1.0)
    cmd["pitch_deg"] = math.degrees(math.atan2(ar, at))
    return cmd
