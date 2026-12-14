import math
def step(telem, mem):
    # Moon landing with the heavy upper stage: cancel sideways speed while following a braking curve down.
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
    h = max(alt - 15.0, 0.0)
    # Vertical: sink no faster than the curve we can still brake from, and touch down at about 3 m/s.
    up = max(0.15 * g, min(0.55 * amax - g, 4.0))
    want = -math.sqrt(9.0 + 2.0 * up * h)
    want = max(want, -0.06 * h - 3.0)
    ar = g + (want - vr) * 0.35
    ar = ar - vt * vt / (telem["alt_m"] + 1737400.0) * 1.0
    # Sideways: brake hard first, then trim.
    at = clamp(-vt * 0.35, -0.9 * amax, 0.9 * amax)
    ar = clamp(ar, 0.0, 0.95 * amax)
    room = math.sqrt(max(amax * amax - ar * ar, 0.0))
    at = clamp(at, -room, room)
    need = math.hypot(ar, at)
    low = telem["min_throttle"]
    k = 1.0
    while k < n and k * one < need:
        k += 1.0
    if need < 0.6 * low * one:
        return cmd
    cmd["active_engines"] = int(k)
    cmd["throttle"] = clamp(need / (k * one), low, 1.0)
    cmd["pitch_deg"] = math.degrees(math.atan2(ar, at))
    return cmd
