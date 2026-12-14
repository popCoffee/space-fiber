"""Leaders: compare us with the teams that matter, at four levels, and infer what each is doing.

Free data only. The leaderboard redacts most of a rival's row (cash, revenue, asset counts read 0), so
the comparison is built from what stays visible, plus public listings and the market totals:

  L1 score         rank, NEV, gap to us, NEV per tick over 5 and 15 minutes, ticks to catch us
  L2 balance sheet off-Earth assets vs the Earth side (NEV - off-Earth assets = cash, pads, stock, minus debt)
  L3 operations    orbit, boosters recovered, RUDs, contracts and RFP wins, shipyard, reliability
  L4 market        services they list (public P2P listings); sector supply that isn't ours

Strategy is inferred from how the two balance-sheet halves move: cash turning into off-Earth assets is
building; a growing Earth side is earning; NEV still at the starting value is idle. All of it is an
inference from public numbers, and the panel says so.
"""
from __future__ import annotations

IDLE_NEV = 4_159_271.12        # NEV of a company that never launched (15 teams sat exactly here at tick ~2380)
IDLE_TOL = 2_000.0
W5, W15 = 120, 360             # ticks: 5 and 15 minutes at 2.5 s/tick


def _rate(ser: list, ticks: int, f) -> float | None:
    if len(ser) < 2:
        return None
    end = ser[-1]
    start = next((p for p in ser if p[0] >= end[0] - ticks), ser[0])
    if end[0] == start[0]:
        return None
    return (f(end) - f(start)) / (end[0] - start[0])


def is_idle(row: dict) -> bool:
    return (abs((row.get("net_economic_value") or 0) - IDLE_NEV) < IDLE_TOL
            and not (row.get("physical_off_earth_assets_value") or 0) and not row.get("earth_orbit_achieved"))


def classify(row: dict, assets_rate: float | None, earth_rate: float | None, services: list[str]) -> tuple[str, list[str]]:
    """Return (strategy label, evidence). Rates are $/tick over the last 15 minutes."""
    nev = row.get("net_economic_value") or 0
    assets = row.get("physical_off_earth_assets_value") or 0
    ev = []
    if is_idle(row):
        return "Idle", ["NEV is exactly the starting value: never launched or bought anything"]
    if not row.get("earth_orbit_achieved") and not assets:
        return "Pre-launch", [f"no orbit and nothing in space; NEV {nev - IDLE_NEV:+,.0f} vs the starting value"]
    if assets_rate is not None and earth_rate is not None:
        ev.append(f"off-Earth assets {assets_rate:+,.0f}/tick, Earth side {earth_rate:+,.0f}/tick")
    if row.get("vacuum_shipyard_deployed"):
        ev.append("has a vacuum shipyard (can build transmitters / big stations)")
    if row.get("booster_recovered_count"):
        ev.append(f"recovers boosters ({row['booster_recovered_count']}): cheap reusable launches")
    if row.get("rud_count"):
        ev.append(f"{row['rud_count']} vehicle(s) lost to RUD")
    if (row.get("contracts_completed") or 0) + (row.get("rfp_wins") or 0):
        ev.append(f"{row.get('contracts_completed') or 0} contracts, {row.get('rfp_wins') or 0} RFP wins")
    if services:
        ev.append("sells: " + ", ".join(sorted(set(services))))

    if earth_rate is not None and earth_rate > 500 and (assets_rate or 0) > 500:
        label = "Earning + building"    # income beats spending and space assets still grow
    elif earth_rate is not None and earth_rate > 500:
        label = "Earning"               # cash side grows: income beats spending
    elif assets_rate is not None and assets_rate > 500 and (earth_rate or 0) <= 0:
        label = "Building"              # turning cash into off-Earth assets
    elif nev < IDLE_NEV * 0.97 and assets < 0.2 * IDLE_NEV:
        label = "Burned cash"           # spent more than it holds in space
    elif services and not assets:
        label = "Services"
    else:
        label = "Holding"
    return label, ev


def _profile(cid: str, row: dict, ser: list, listings: list[dict]) -> dict:
    nev = row.get("net_economic_value") or 0
    assets = row.get("physical_off_earth_assets_value") or 0
    services = [lst.get("service_kind") for lst in listings if lst.get("company_id") == cid and lst.get("service_kind")]
    nev5, nev15 = _rate(ser, W5, lambda p: p[1]), _rate(ser, W15, lambda p: p[1])
    assets15 = _rate(ser, W15, lambda p: p[3])
    earth15 = _rate(ser, W15, lambda p: p[1] - p[3])
    label, evidence = classify(row, assets15, earth15, services)
    return {
        "company_id": cid, "name": row.get("name"), "rank": row.get("rank"),
        # L1 score
        "nev": nev, "nev_rate_5m": nev5, "nev_rate_15m": nev15,
        # L2 balance sheet
        "off_earth_assets": assets, "earth_side": nev - assets, "assets_share": (assets / nev) if nev else None,
        "assets_rate_15m": assets15, "earth_rate_15m": earth15,
        # L3 operations
        "orbit": bool(row.get("earth_orbit_achieved")), "boosters": row.get("booster_recovered_count") or 0,
        "ruds": row.get("rud_count") or 0, "contracts": row.get("contracts_completed") or 0,
        "rfp_wins": row.get("rfp_wins") or 0, "shipyard": bool(row.get("vacuum_shipyard_deployed")),
        "reliability": row.get("reliability_score"),
        # L4 market
        "services": sorted(set(services)), "n_listings": len(services),
        "strategy": label, "evidence": evidence,
    }


def compare(raw: dict, market: dict | None = None, top: int = 5) -> dict:
    """raw = RivalTracker.raw(): {"me_id", "last": {cid: row}, "series": {cid: [(tick, nev, rev, assets)]}, "listings"}."""
    me_id, last, series = raw.get("me_id"), raw.get("last") or {}, raw.get("series") or {}
    listings = raw.get("listings") or []
    profiles = {cid: _profile(cid, row, list(series.get(cid) or []), listings) for cid, row in last.items()}
    me = profiles.get(me_id)
    rivals = [p for cid, p in profiles.items() if cid != me_id]
    idle = [p for p in rivals if p["strategy"] == "Idle"]
    prelaunch = [p for p in rivals if p["strategy"] == "Pre-launch"]
    active = sorted((p for p in rivals if p["strategy"] not in ("Idle", "Pre-launch")), key=lambda p: -p["nev"])
    leaders = active[:top]
    picked = {p["company_id"] for p in leaders}
    risers = [p for p in sorted(active, key=lambda p: -(p["nev_rate_15m"] or 0))
              if p["company_id"] not in picked and (p["nev_rate_15m"] or 0) > 0][:3]
    for p in leaders + risers:
        p["group"] = "leader" if p in leaders else "fastest growing"
        if me:
            p["gap_to_us"] = me["nev"] - p["nev"]
            closing = (p["nev_rate_15m"] or 0) - (me["nev_rate_15m"] or 0)
            p["ticks_to_catch_us"] = (p["gap_to_us"] / closing) if (closing > 0 and p["gap_to_us"] > 0) else None

    # L4 sector view: supply in each export market that isn't ours.
    sectors = []
    sec = {"compute": (market or {}).get("compute") or {}, "beamed": (market or {}).get("beamed") or {},
           "rare metals": (market or {}).get("rare") or {}, "zero-g": (market or {}).get("zero_g") or {}}
    ours = {"compute": (((market or {}).get("marginal") or {}).get("compute_cluster") or {}).get("our_pflop"),
            "beamed": (((market or {}).get("marginal") or {}).get("power_transmitter") or {}).get("our_mwh")}
    for name, s in sec.items():
        if not s:
            continue
        world = s.get("tick_world_supply") or 0.0
        mine = min(ours.get(name) or 0.0, world)
        sectors.append({"sector": name, "unit": s.get("unit_label"), "price": s.get("clearing_price_usd"),
                        "world": world, "ours": mine, "rivals": max(0.0, world - mine),
                        "rival_share": (max(0.0, world - mine) / world) if world else 0.0})

    findings = []
    if idle or prelaunch:
        findings.append(f"{len(idle)} teams are idle at the starting NEV (${IDLE_NEV / 1e6:.2f}M) and {len(prelaunch)} "
                        "more have not reached orbit; they rank high only because most flying teams lost money.")
    below = [p for p in active if p["nev"] < IDLE_NEV]
    if active:
        findings.append(f"{len(below)} of {len(active)} active rivals are below the starting NEV: flying cost them more "
                        "than it earned so far.")
    for s in sectors:
        if s["rivals"] > 0.01:
            findings.append(f"Rivals supply {s['rivals']:.1f} {s['unit'] or ''}/tick of {s['sector']} "
                            f"({s['rival_share'] * 100:.0f}% of the market).")
    threats = [p for p in leaders + risers if p.get("ticks_to_catch_us")]
    for p in sorted(threats, key=lambda p: p["ticks_to_catch_us"])[:2]:
        findings.append(f"{p['name']} closes on us at its 15-minute pace: ~{p['ticks_to_catch_us']:,.0f} ticks to catch up.")
    if leaders and not threats:
        findings.append("No rival is closing the gap at its 15-minute pace.")

    return {"me": me, "leaders": leaders, "risers": risers, "idle_count": len(idle), "active_count": len(active),
            "prelaunch_count": len(prelaunch),
            "sectors": sectors, "findings": findings,
            "note": "Rival cash, revenue and asset counts are redacted by the server; strategy is inferred from NEV, "
                    "off-Earth assets, milestones and public listings."}
