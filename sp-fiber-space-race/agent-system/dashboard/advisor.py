"""NEV strategy advisor: pure functions over the collector's state.

Advisory only. Nothing here sends actions; a human (or a teammate's agent)
decides. Every rule cites the spec section it comes from so the team can
check the reasoning.

Spec references:
  PHYSICS_SPEC §5  bus temperature bands (freeze <218 K, nominal 238-345 K,
                   throttle 345-410 K, runaway damage >395 K, wreck <=5% health)
  PHYSICS_SPEC §6  export demand curve P = P_base / (1 + 0.65 * Q_world / Q_cap)
                   NEV = cash + escrow + 1.10x active off-Earth infra + fleet + stock - debt
  ACTIONS_REF 4.6  credit: 2% origination + 0.00015/tick interest
  /v1/event        scoring = "Net Economic Value at Match End"
"""
from __future__ import annotations

from datetime import datetime, timedelta

from dashboard.early_warning import assess as early_warning

MATCH_TICKS = 10080
WRECK_HEALTH = 0.05
CLUSTER_PFLOP = 4.5            # compute_cluster nominal (PHYSICS_SPEC §5)
TRANSMITTER_KW = 420.0         # solar_power_transmitter power_gen_kw (/v1/catalog)
SIM_HOURS_PER_TICK = 8.64
INFRA_END_FACTOR = 1.10        # active off-Earth infra appraisal (PHYSICS_SPEC §6)

# Observed costs from our own action receipts (tick 629 / 756, ledger/ken-claude.md).
COSTS = {
    "compute_kit": 232_960.0,          # Compute-LEO-1 packed kit
    "single_launch_overhead": 295_202.0,  # lifter build + fuel, scrapped after deploy
    "heavy_overhead_per_kit": 168_000.0,  # heavy-5: (1,247,336 - 3 kits - rover) / 3
    # Debris upkeep: repair-supply flights (parts, avionics, silicon) for stations in debris-heavy
    # low orbits. Ticks 1611-1780: heavy-14..20 cost ~$6.0M for ~27 low-orbit stations over ~170
    # ticks, ~$1,300/station/tick (ledger/ken-scout.md + cash drops). Conservative value used.
    "upkeep_per_station_tick": 1_000.0,
}
CASH_RESERVE = 500_000.0           # GAME_PLAN.md reserve
# GAME_PLAN.md (tick ~1300, strategy owner Ioannis): keep the compute fleet alive, STOP adding
# stations unless a fresh check shows payback < 300 ticks. The formula said ~390 ticks for the
# last eight stations; observed was ~800, so the rule uses formula x PAYBACK_REALISM.
MAX_PAYBACK_TICKS = 300
PAYBACK_REALISM = 2.0
NEXT_MARKET = ("rare metals via the Moon scouting mission (missions/moon-scout.md); refined rare unlocks "
               "zero-g biopharma and beamed energy")

# Businesses the server has refused. Only recommend them once unblocked.
# Lesson (12 Dec): I recommended GEO power transmitters from price math alone;
# the server needs a vacuum shipyard + refined_rare + zero-g semiconductors.
# Always check buildability (BOM obtainable) before ranking a business.
BLOCKED = {
    "power_transmitter": "server: requires Vacuum Orbital Shipyard assembly + 2 t refined_rare + "
                         "2.25 t zero_g_semiconductors; Earth won't sell refined_rare (GAME_PLAN.md)",
    "zero_g_manufacturing": "Earth refuses refined_rare / water_ice; order book empty (ledger tick 1020)",
}

# Beaming coupling x sunlit fraction by orbit (PHYSICS_SPEC §5).
BEAM_SITES = {
    "geo_ring": 1.00 * 0.98,
    "meo_ring": 0.88 * 0.86,
    "sso_polar": 0.88 * 0.93,
    "leo_freeflyer": 0.62 * 0.66,
}


# ---------------------------------------------------------------- helpers
def demand_price(base: float, q_world: float, cap: float) -> float:
    return base / (1.0 + 0.65 * max(0.0, q_world) / max(cap, 1e-9))


def slope(samples: list[dict], key, window: int = 20) -> float | None:
    """Per-tick rate of samples[key] over the last `window` ticks."""
    pts = [(s["tick"], key(s) if callable(key) else s.get(key)) for s in samples]
    pts = [(t, v) for t, v in pts if v is not None]
    if len(pts) < 2:
        return None
    t_end = pts[-1][0]
    pts = [p for p in pts if p[0] >= t_end - window]
    if len(pts) < 2 or pts[-1][0] == pts[0][0]:
        return None
    return (pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0])


def robust_trend(values: list[float], max_step: float = 0.05) -> float | None:
    """Median per-tick change, ignoring jumps >= max_step (repairs, one-off hits)."""
    diffs = [b - a for a, b in zip(values, values[1:], strict=False) if abs(b - a) < max_step]
    if len(diffs) < 5:
        return None
    diffs.sort()
    mid = len(diffs) // 2
    return diffs[mid] if len(diffs) % 2 else (diffs[mid - 1] + diffs[mid]) / 2


def thermal_band(temp_k: float | None) -> tuple[str, str]:
    if temp_k is None:
        return "unknown", "no reading (out of pass)"
    if temp_k > 395:
        return "critical", "runaway damage (-28% health/tick)"
    if temp_k > 345:
        return "warn", "thermal throttle band"
    if temp_k < 218:
        return "critical", "freeze damage"
    if temp_k < 238:
        return "warn", "cold battery derating"
    return "ok", "nominal"


def is_vehicle(label: str) -> bool:
    name = (label or "").lower()
    return name.startswith(("heavy", "lifter", "starter", "cap-", "capsule"))


# ---------------------------------------------------------------- analysis
def analyze(state: dict, now: datetime | None = None, deadline: datetime | None = None) -> dict:
    now = now or datetime.now()
    hist = state.get("history") or []
    tick = state.get("tick") or (hist[-1]["tick"] if hist else 0)
    tick_s = state.get("tick_s") or 2.5
    me = state.get("company") or {}
    pulse = state.get("pulse") or {}
    macro = state.get("macro") or {}
    nodes = state.get("nodes") or {}
    board = state.get("board") or []

    if deadline is None:
        deadline = now.replace(hour=15, minute=0, second=0, microsecond=0)
        if deadline < now:
            deadline += timedelta(days=1)
    ticks_to_deadline = max(0, int((deadline - now).total_seconds() / tick_s))
    ticks_to_end = max(0, MATCH_TICKS - tick)

    rev_rate = slope(hist, lambda s: (s.get("rev_compute") or 0) + (s.get("rev_beamed") or 0)) or 0.0
    nev_rate = slope(hist, "nev")
    cash_rate = slope(hist, "cash")
    dsn_rate = slope(hist, "dsn")
    nev = me.get("net_economic_value") or (hist[-1]["nev"] if hist else 0.0)
    cash = me.get("cash") or pulse.get("cash") or 0.0
    debt = me.get("credit_debt") or pulse.get("credit_debt") or 0.0
    spend_rate = (rev_rate - cash_rate) if cash_rate is not None else None

    idle_nev = max([b["nev"] for b in board if not b.get("orbit")] or [4_159_271.0])
    leader = board[0] if board else None
    my_rank = state.get("rank")

    metrics = {
        "tick": tick, "tick_s": tick_s,
        "ticks_to_deadline": ticks_to_deadline, "ticks_to_end": ticks_to_end,
        "nev": nev, "cash": cash, "debt": debt, "rank": my_rank,
        "n_companies": state.get("n_companies"),
        "rev_rate": rev_rate, "nev_rate": nev_rate, "spend_rate": spend_rate,
        "rev_total": (pulse.get("orbital_compute_revenue_usd") or 0) + (pulse.get("beamed_power_revenue_usd") or 0),
        "dsn_cost": me.get("dsn_downlink_cost"),
        "idle_nev": idle_nev,
        "leader": leader,
        "gap_to_leader": (leader["nev"] - nev) if leader else None,
        # If spending stopped now, revenue alone closes the gap at rev_rate.
        "ticks_to_pass_leader_if_frozen": ((leader["nev"] - nev) / rev_rate)
            if leader and rev_rate > 0 and leader["nev"] > nev else 0,
        "nev_at_deadline_if_frozen": nev + rev_rate * ticks_to_deadline,
        "nev_at_end_if_frozen": nev + rev_rate * ticks_to_end,
    }

    # ---- assemblies
    assemblies = []
    for a in pulse.get("assemblies") or []:
        label = a.get("label") or a.get("assembly_id")
        pts = [(s["tick"], (s.get("assemblies") or {}).get(label, {}).get("health")) for s in hist[-60:]]
        pts = [(t, v) for t, v in pts if v is not None]
        between = robust_trend([v for _, v in pts])          # wear between repairs / hits
        net = ((pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0])) \
            if len(pts) >= 10 and pts[-1][0] > pts[0][0] else None  # includes repairs and hits
        # Take the gentler rate: if repairs keep up, there's no wreck countdown (lesson, tick ~1660);
        # a one-off hit followed by a flat line doesn't count either.
        h_slope = max(between, net) if (between is not None and net is not None) else between
        health = a.get("health")
        ttw = None
        if health is not None and h_slope is not None and h_slope < -1e-6:
            ttw = max(0.0, (health - WRECK_HEALTH) / -h_slope)
        kwh = a.get("battery_kwh")
        b_slope = slope(hist[-20:], lambda s, lab=label: ((s.get("assemblies") or {}).get(lab) or {}).get("battery"))
        b_left = (kwh / -b_slope) if (kwh is not None and b_slope is not None and b_slope < -1e-6) else None
        band, band_txt = thermal_band(a.get("bus_temp_k"))
        node = nodes.get(a.get("node_id") or "", {})
        assemblies.append({
            "label": label, "id": a.get("assembly_id"), "node": a.get("node_id"),
            "health": health, "health_slope": h_slope, "ticks_to_wreck": ttw,
            "temp_k": a.get("bus_temp_k"), "thermal": band, "thermal_txt": band_txt,
            "power_ratio": a.get("power_ratio"), "battery_kwh": kwh, "battery_ticks_left": b_left, "fault": a.get("has_fault"), "link": a.get("link_tier"),
            "in_transit": a.get("in_transit"), "fuel_t": a.get("fuel_t"),
            "vehicle": is_vehicle(label), "node_debris_t": node.get("debris_t"),
            "node_risk_pct": node.get("risk_pct"),
        })

    # ---- market: marginal value of one more unit in each export sector
    sec = macro.get("sectors") or {}
    comp, beam = sec.get("orbital_compute") or {}, sec.get("beamed_energy") or {}
    market = {"compute": comp, "beamed": beam, "rare": sec.get("rare_metals") or {},
              "zero_g": sec.get("zero_g_manufacturing") or {}}
    # Recent ticks only: revenue swings with shocks and pass windows.
    comp_rate = slope(hist, "rev_compute", window=6) or 0.0
    beam_rate = slope(hist, "rev_beamed", window=6) or 0.0
    marginal = {}
    if comp:
        qw, cap, base, p = comp["tick_world_supply"], comp["demand_capacity"], comp["base_price_usd"], comp["clearing_price_usd"]
        q_ours = min(comp_rate / p, qw) if p else 0.0
        new_p = demand_price(base, qw + CLUSTER_PFLOP, cap)
        marginal["compute_cluster"] = {
            "our_pflop": q_ours, "our_share": (q_ours / qw) if qw else 0.0,
            "price_now": p, "price_after": new_p,
            # Our revenue change, including the price drop on our existing output.
            "delta_rev_per_tick": (q_ours + CLUSTER_PFLOP) * new_p - q_ours * p,
        }
    if beam:
        qw, cap, base, p = beam["tick_world_supply"], beam["demand_capacity"], beam["base_price_usd"], beam["clearing_price_usd"]
        q_ours = beam_rate / p if p else 0.0
        best = {}
        for site, k in BEAM_SITES.items():
            mwh = TRANSMITTER_KW * SIM_HOURS_PER_TICK / 1000.0 * k
            new_p = demand_price(base, qw + mwh, cap)
            best[site] = {"mwh_per_tick": mwh, "delta_rev_per_tick": (q_ours + mwh) * new_p - q_ours * p}
        marginal["power_transmitter"] = {"our_mwh": q_ours, "price_now": p, "by_site": best,
                                         "blocked": BLOCKED.get("power_transmitter")}
    market["marginal"] = marginal

    # ---- launch economics for one more compute kit on a multi-kit heavy
    launch = {}
    mc = marginal.get("compute_cluster")
    if mc:
        cost = COSTS["compute_kit"] + COSTS["heavy_overhead_per_kit"]
        sunk = COSTS["heavy_overhead_per_kit"]  # kit itself is re-appraised at ~1.10x while healthy
        gross = mc["delta_rev_per_tick"]
        upkeep = COSTS["upkeep_per_station_tick"]
        d = gross - upkeep  # a new station also needs repair parts flown up
        launch = {
            "cash_cost_per_kit": cost,
            "nev_hit_per_kit": sunk,
            "gross_delta_rev_per_tick": gross,
            "upkeep_per_tick": upkeep,
            "delta_rev_per_tick": d,
            "nev_payback_ticks": (sunk / d) if d > 0 else None,
            "cash_payback_ticks": (cost / d) if d > 0 else None,
            "gain_by_deadline": d * ticks_to_deadline - sunk,
            "gain_by_end": d * ticks_to_end - sunk,
        }

    # ---- rolling windows (~1, 5, 15 min of wall clock at 2.5 s/tick)
    windows = {}
    for name, w in (("1m", 24), ("5m", 120), ("15m", 360)):
        r = slope(hist, lambda s: (s.get("rev_compute") or 0) + (s.get("rev_beamed") or 0), window=w)
        c = slope(hist, "cash", window=w)
        windows[name] = {"ticks": w, "nev_rate": slope(hist, "nev", window=w), "rev_rate": r,
                         "spend_rate": (r - c) if (r is not None and c is not None) else None,
                         "price_change": slope(hist, "p_compute", window=w)}
    metrics["windows"] = windows

    # ---- concentration risk: share of earning stations per orbit
    earning = [a for a in assemblies if not a["vehicle"] and not a["in_transit"]]
    by_node: dict = {}
    for a in earning:
        by_node[a["node"]] = by_node.get(a["node"], 0) + 1
    metrics["stations_by_node"] = by_node

    lowest_debris = sorted(
        [(nid, n.get("debris_t")) for nid, n in nodes.items() if n.get("debris_t") is not None],
        key=lambda x: x[1],
    )[:5]

    metrics["shocks"] = [sh for sh in (state.get("shocks") or []) if (sh.get("end_tick") or 0) >= tick]
    recs = recommend(metrics, assemblies, market, launch, nodes, pulse, cash, debt, dsn_rate)
    # Early warning (lesson, tick 1893): orbit risk, repair cover, repair-station power/heat, parts countdown.
    ew_table, ew_alerts = early_warning(assemblies, hist, nodes, state.get("impacts") or [],
                                        state.get("events") or [], tick, state.get("parts_stock"))
    order = {"critical": 0, "warn": 1, "action": 2, "info": 3}
    recs = sorted(ew_alerts + recs, key=lambda r: order[r["level"]])
    return {"metrics": metrics, "assemblies": assemblies, "market": market,
            "launch": launch, "lowest_debris": lowest_debris, "recommendations": recs,
            "early_warning": ew_table}


# ---------------------------------------------------------------- rules
def recommend(metrics, assemblies, market, launch, nodes, pulse, cash, debt, dsn_rate) -> list[dict]:
    R: list[dict] = []

    def add(level, title, detail):
        R.append({"level": level, "title": title, "detail": detail})

    # 1. Keep earning assets alive (a wreck is appraised at 0.05x).
    for a in assemblies:
        if a["thermal"] in ("critical", "warn"):
            lvl = "critical" if a["thermal"] == "critical" or (a["temp_k"] or 0) > 385 else "warn"
            what = "scrap or repack it if it is a spent vehicle" if a["vehicle"] else \
                "step_site: coolant_loop=2, cut duty_cycle"
            add(lvl, f"{a['label']} bus {a['temp_k']:.0f} K: {a['thermal_txt']}",
                f"At {a['node']}. Above 395 K it loses 28% health per tick. Action: {what}.")
        ttw = a["ticks_to_wreck"]
        if ttw is not None and ttw < 120 and not a["vehicle"]:
            add("critical" if ttw < 40 else "warn",
                f"{a['label']} wrecks in ~{ttw:.0f} ticks ({ttw * metrics['tick_s'] / 60:.1f} min)",
                f"Health {a['health']:.2f}, falling {-a['health_slope'] * 100:.2f}%/tick at {a['node']} "
                f"(debris {a['node_debris_t'] or 0:.1f} t). Repair needs a fabricator at the same node.")
        elif a["health"] is not None and a["health"] < 0.8 and not a["vehicle"]:
            add("warn", f"{a['label']} at {a['health'] * 100:.0f}% health",
                "Queue repair_assembly (needs fabricator/shipyard at the node). NEV appraisal scales with health.")
        if a["vehicle"] and not a["in_transit"] and a["node"] and not str(a["node"]).startswith("earth"):
            add("info", f"Spent vehicle {a['label']} idle at {a['node']}",
                "It cannot dodge debris and adds heat/SEU risk. Scrap it into parts for station repairs "
                "unless it has a next job.")

    # 1b. World shocks (catalog.active_shocks) explain sudden drops.
    for sh in metrics.get("shocks") or []:
        left = (sh.get("end_tick") or 0) - metrics["tick"]
        add("warn", f"{sh.get('kind', 'shock')} active: {left} ticks left (until tick {sh.get('end_tick')})",
            f"{sh.get('description', '')} Severity {sh.get('severity')}. Expect lower output and extra wear; hold "
            "launches, watch deep-space stations (no relay cover), repair after it ends.")
    w = metrics.get("windows") or {}
    r1, r15 = (w.get("1m") or {}).get("rev_rate"), (w.get("15m") or {}).get("rev_rate")
    if r1 is not None and r15 and r15 > 0 and r1 < 0.6 * r15:
        cause = " Cause: active shock (see above)." if metrics.get("shocks") else \
            " No shock listed: check station power, link tier and the stream for failures."
        add("critical" if r1 < 0.4 * r15 else "warn",
            f"Revenue down {100 * (1 - r1 / r15):.0f}%: ${r1:,.0f}/tick vs ${r15:,.0f} (15-min avg)", cause.strip())

    # 2. Paid data leaks.
    if dsn_rate and dsn_rate > 1:
        add("warn", f"Paying for data: DSN cost rising ${dsn_rate:,.0f}/tick",
            "Someone is polling /v1/company/telemetry or /state. Read the free stream instead.")

    # 3. Expansion decision.
    mc = market.get("marginal", {}).get("compute_cluster")
    comp_sat = (market.get("compute") or {}).get("saturation_ratio") or 0
    if launch and mc:
        d = launch["delta_rev_per_tick"]
        pb = launch["cash_payback_ticks"]
        real_pb = pb * PAYBACK_REALISM if pb is not None else None
        if real_pb is not None and real_pb < min(MAX_PAYBACK_TICKS, metrics["ticks_to_end"]):
            add("action", f"Compute check passes: +${d:,.0f}/tick per extra kit after upkeep, payback ~{real_pb:.0f} ticks",
                f"Formula {pb:.0f} ticks x{PAYBACK_REALISM:g} realism is under the plan's {MAX_PAYBACK_TICKS}-tick cap. "
                "The plan says stop adding by default: confirm with the strategy owner before building.")
        else:
            pb_txt = f"payback ~{real_pb:.0f} ticks > {MAX_PAYBACK_TICKS}" if real_pb else "never pays back after upkeep"
            add("info", f"Compute growth paused (game plan): {pb_txt}",
                f"Formula {pb or 0:.0f} ticks x{PAYBACK_REALISM:g} (last eight stations took ~2x the formula). Next kit adds "
                f"${d:,.0f}/tick after ${launch['upkeep_per_tick']:,.0f}/tick repair-supply upkeep at ${mc['price_after']:.0f}/PFLOP. Keep the fleet alive; spend on the next market. "
                f"For reference, the end-NEV case is +${launch['gain_by_end'] / 1e6:.1f}M per kit if price held and it survived.")
        if mc["our_share"] > 0.4:
            add("info", f"We supply {mc['our_share'] * 100:.0f}% of world compute",
                f"Each new cluster drops the price on all of ours: ${mc['price_now']:.0f} -> ${mc['price_after']:.0f}/PFLOP.")
    if comp_sat > 1.0:
        add("warn", f"Compute demand {comp_sat * 100:.0f}% of capacity",
            "Price keeps sliding as anyone adds clusters. Blocked until we have refined rare: "
            + "; ".join(f"{k} ({v.split(';')[0]})" for k, v in BLOCKED.items()))
    rare = market.get("rare") or {}
    if rare:
        sold = rare.get("tick_world_supply") or 0
        add("action" if sold == 0 else "info",
            f"Next market: rare metals ${rare.get('clearing_price_usd', 0):,.0f}/t, "
            f"{'nobody selling yet' if sold == 0 else f'{sold:.1f} t/tick sold'}",
            f"Plan: {NEXT_MARKET}. First supplier sets the pace; watch the rival panel for anyone else opening it.")

    # Concentration: one debris event shouldn't take out most of the income.
    nodes_count = metrics.get("stations_by_node") or {}
    total = sum(nodes_count.values())
    if total >= 4:
        top_node, n = max(nodes_count.items(), key=lambda kv: kv[1])
        if n / total > 0.6:
            add("warn", f"{n}/{total} stations share {top_node}",
                f"Debris there: {(nodes.get(top_node) or {}).get('debris_t') or 0:.1f} t. Put the next ones in "
                "another clean orbit with its own fabricator.")

    # 4. Where to put new stations (debris drives wear).
    hot = [(nid, n["debris_t"]) for nid, n in nodes.items() if (n.get("debris_t") or 0) > 20]
    if hot:
        add("info", "Avoid high-debris orbits",
            ", ".join(f"{nid} {d:.0f} t" for nid, d in sorted(hot, key=lambda x: -x[1])))

    # 5. Cash & credit.
    if cash < CASH_RESERVE:
        add("warn", f"Cash ${cash:,.0f} below reserve", "Pause new builds until revenue refills it.")
    if launch and launch.get("nev_payback_ticks") and debt == 0 and cash < 1_500_000:
        cost = 2_500_000 * (0.02 + 0.00015 * 300)
        add("info", "Venture credit is cheap relative to station returns",
            f"$2.5M line: ~${cost:,.0f} in fees+interest over 300 ticks vs ~${launch['delta_rev_per_tick'] * 300 * 5:,.0f} "
            "from 5 more kits in that time. Team decision (debt is subtracted from NEV until repaid).")

    # 6. Weather at home pad.
    w = pulse.get("home_weather") or {}
    if w.get("clearance") and w["clearance"] != "clear":
        add("info", f"Home pad weather: {w['clearance']}",
            f"Next clear in {w.get('next_clear_eta_ticks')} ticks; shear {w.get('wind_shear_ms')} m/s. Hold launches.")

    # 7. End-game.
    if launch.get("nev_payback_ticks"):
        if metrics["ticks_to_end"] < launch["nev_payback_ticks"] * 1.5:
            add("critical", "End-game: freeze launches",
                "A new launch cannot pay back before match end. Keep stations healthy; repay credit.")
        if metrics["ticks_to_deadline"] < launch["nev_payback_ticks"] * 1.5:
            add("warn", "Judging snapshot (15:00) is close",
                "Launches now lower NEV at judging time; they still pay off by match end.")

    order = {"critical": 0, "warn": 1, "action": 2, "info": 3}
    R.sort(key=lambda r: order[r["level"]])
    return R
