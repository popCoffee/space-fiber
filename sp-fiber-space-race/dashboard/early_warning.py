"""Early warning for the failure chain that lost the leo_freeflyer fleet (ticks 1624-1893).

Pure functions over free data only: catalog debris / collision risk / recent impacts, the telemetry
pulse (health, battery, bus temperature), our own per-tick history and stream receipts.

What happened, and the signal each rule watches:
  1624  collision added 84.6 t, risk 100%, wear 0.2% -> 2.5-3%/tick   -> orbit alarm (risk, debris growth, collisions)
  1834  spare parts ran out                                            -> parts countdown (needs a recorded stock)
  1852  the only repair station's battery ran flat                    -> repair-station battery
  1872  it overheated (369 K) and wrecked; no repairs allowed           -> repair-station heat, single repair station
  1893  the last 18 wrecks were scrapped

Free data has no parts inventory, so the countdown uses `data/parts_stock.json`, written by whoever
knows the stock (ken-scout after each supply flight):
  {"leo_return": {"tick": 1990, "parts_t": 40.0, "avionics_t": 5.0}}
Without it, the rate is still shown and refused-repair receipts still raise the alarm.
"""
from __future__ import annotations

import os
import re

RISK_WARN_PCT = 50.0
RISK_CRITICAL_PCT = 90.0
DEBRIS_RUNAWAY_T = 20.0        # below this, growth is a spike that decays (leo_return: 23 t -> 1.8 t in ~110 ticks)
TREND_WINDOW = 60              # ticks
COLLISION_WINDOW = 100         # ticks
# Repair stations: a fabricator or shipyard must be at the node for any repair (watcher.py, ACTIONS_REF).
REPAIRERS = set(filter(None, os.environ.get("DASHBOARD_REPAIRERS", "compute-6,compute-8f").split(",")))
FULL_REPAIR_KWH = 0.25 * 62 + 1  # watcher.py: kWh the repair station spends on a 25% repair; battery holds ~90
BATTERY_WARN_KWH = 35.0
REPAIRER_TEMP_WARN_K = 345.0   # PHYSICS_SPEC: thermal throttle from 345 K
REPAIRER_TEMP_CRITICAL_K = 380.0  # runaway damage above 395 K; leave a margin
PARTS_PER_REPAIR_T = 0.53      # ledger/ken-scout.md: 0.50-0.55 t per robotic repair
AVIONICS_PER_REPAIR_T = 0.31   # needed below ~65% health (ken-cfo, tick 1646)
AVIONICS_BELOW = 0.65
SUPPLY_LEAD_TICKS = 60         # build + launch + weather hold for a supply heavy (heavy-18 missed by a hold)
REFUSAL_WINDOW = 30            # ticks


NOT_STATIONS = ("tug", "probe", "rover", "scout")   # support craft: no income, not repair cover


def is_repairer(label: str) -> bool:
    """compute-6 (env list), the 'f' suffix used for fabricator stations (compute-8f, compute-32f), or 'fab'."""
    lab = (label or "").lower()
    return label in REPAIRERS or "fab" in lab or re.fullmatch(r"compute-\d+f", lab) is not None


def _node_debris_series(hist: list[dict], node: str) -> list[tuple[int, float]]:
    return [(s["tick"], s["debris"][node]) for s in hist
            if (s.get("debris") or {}).get(node) is not None]


def _repairs_by_node(hist: list[dict], since_tick: int) -> dict:
    """Count repairs (health jumps >= 5 points) per node from our own history, and how many needed avionics."""
    out: dict = {}
    prev = None
    for s in hist:
        if prev is not None and s["tick"] > since_tick:
            pa, ca = prev.get("assemblies") or {}, s.get("assemblies") or {}
            for label, cur in ca.items():
                h0, h1 = (pa.get(label) or {}).get("health"), cur.get("health")
                if h0 is not None and h1 is not None and h1 - h0 >= 0.05 and cur.get("node"):
                    o = out.setdefault(cur["node"], {"repairs": 0, "avionics_repairs": 0})
                    o["repairs"] += 1
                    o["avionics_repairs"] += h0 < AVIONICS_BELOW
        prev = s
    return out


def _refusals(events: list[dict], tick: int) -> list[dict]:
    """Recent repair receipts that failed, with the missing input when the text names it."""
    out = []
    for e in events or []:
        text = (e.get("text") or "").lower()
        if e.get("ok") is not False or "repair" not in text or (e.get("tick") or 0) < tick - REFUSAL_WINDOW:
            continue
        why = ("avionics" if "avionics" in text else "parts" if ("part" in text or "structural" in text)
               else "power" if ("power" in text or "kwh" in text or "battery" in text)
               else "no repair station" if ("fabricator" in text or "shipyard" in text) else "other")
        out.append({"tick": e.get("tick"), "why": why, "text": e.get("text")})
    return out


def assess(assemblies: list[dict], hist: list[dict], nodes: dict, impacts: list[dict], events: list[dict],
           tick: int, parts_stock: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Return (per-orbit table, alerts). Alerts use the advisor's {level, title, detail} shape."""
    alerts: list[dict] = []

    def add(level, title, detail):
        alerts.append({"level": level, "title": title, "detail": detail})

    earning: dict = {}
    for a in assemblies:
        if a.get("vehicle") or a.get("in_transit") or not a.get("node") or str(a["node"]).startswith("earth"):
            continue
        if (a.get("health") or 0) <= 0.05 or str(a["label"]).lower().startswith(NOT_STATIONS):
            continue
        earning.setdefault(a["node"], []).append(a)

    stock = parts_stock or {}
    refusals = _refusals(events, tick)
    rate_counts = _repairs_by_node(hist, tick - TREND_WINDOW)
    table = []
    for node, group in sorted(earning.items(), key=lambda kv: -len(kv[1])):
        n = nodes.get(node) or {}
        debris, risk = n.get("debris_t"), n.get("risk_pct")
        series = [p for p in _node_debris_series(hist, node) if p[0] >= tick - TREND_WINDOW]
        trend = ((series[-1][1] - series[0][1]) / (series[-1][0] - series[0][0])
                 if len(series) >= 2 and series[-1][0] > series[0][0] else None)
        hits = [i for i in impacts or [] if i.get("node_id") == node
                and i.get("kind") in ("orbital_collision", "debris_strike")
                and (i.get("tick") or 0) >= tick - COLLISION_WINDOW]
        stations = group
        repairers = [a for a in group if is_repairer(a["label"])]
        row = {"node": node, "stations": len(stations), "debris_t": debris, "risk_pct": risk,
               "debris_trend": trend, "collisions": len(hits),
               "repairers": [{"label": r["label"], "health": r.get("health"), "battery_kwh": r.get("battery_kwh"),
                              "temp_k": r.get("temp_k"), "battery_ticks_left": r.get("battery_ticks_left")}
                             for r in repairers]}
        hit_txt = f" {len(hits)} collision(s)/strike(s) here in the last {COLLISION_WINDOW} ticks." if hits else ""

        # 1. Orbit alarm: the odds are published every tick, even though single events are not.
        runaway = trend is not None and trend > 0.05 and (debris or 0) >= DEBRIS_RUNAWAY_T
        if (risk or 0) >= RISK_CRITICAL_PCT or runaway:
            why = "debris is growing faster than it decays" if runaway else f"collision risk {risk:.0f}%"
            add("critical", f"Orbit alarm {node}: {why}",
                f"{debris or 0:.1f} t debris, risk {risk or 0:.0f}%, trend {trend or 0:+.2f} t/tick.{hit_txt} "
                f"{len(stations)} stations here. At leo_freeflyer this state (from tick 1624) wore stations 2.5-3%/tick "
                "and supply flights only broke even. Add no stations here; plan to move to a clean orbit.")
        elif (risk or 0) >= RISK_WARN_PCT:
            add("warn", f"Orbit warning {node}: collision risk {risk:.0f}%",
                f"{debris or 0:.1f} t debris, trend {trend or 0:+.2f} t/tick.{hit_txt} Expect faster wear; keep repair "
                "parts and a second repair station here, and don't add stations.")

        # 2. Repair cover: with no repair station at the node, no repair is allowed at all.
        live = [r for r in repairers if (r.get("health") or 0) > 0.05]
        wearing = [a for a in group if (a.get("health_slope") or 0) < -0.001]   # losing >0.1%/tick
        if not live and ((risk or 0) >= RISK_WARN_PCT or wearing):
            add("critical", f"No repair station at {node}",
                f"{len(stations)} stations here can't be repaired and {len(wearing)} are wearing down. Each will end "
                "as a wreck (5% value). Send a fabricator station or move them.")
        elif not live:
            add("info", f"No repair station at {node} (clean orbit, no wear now)",
                f"{len(stations)} station(s), risk {risk or 0:.1f}%. Fine while wear stays near zero; any damage "
                "here is permanent.")
        elif len(live) == 1:
            r = live[0]
            lvl = "critical" if (risk or 0) >= RISK_WARN_PCT else "warn"
            add(lvl, f"Single repair station at {node}: {r['label']}",
                f"If {r['label']} fails, every repair at {node} stops; that is what finished leo_freeflyer "
                "(compute-6, tick 1852-1873). Send a second fabricator station.")

        # 3. Repair-station battery and heat.
        for r in live:
            kwh, temp, left = r.get("battery_kwh"), r.get("temp_k"), r.get("battery_ticks_left")
            if kwh is not None and kwh < FULL_REPAIR_KWH:
                add("critical", f"{r['label']} battery {kwh:.0f} kWh: too low for a full repair",
                    f"A 25% repair takes ~{FULL_REPAIR_KWH:.1f} kWh. Transfer power from a station with >=70 kWh "
                    "(transfer_power) or slow the repair queue. compute-6 ran flat at tick 1852.")
            elif kwh is not None and (kwh < BATTERY_WARN_KWH or (left is not None and left < 40)):
                eta = f", empty in ~{left:.0f} ticks" if left is not None else ""
                add("warn", f"{r['label']} battery low: {kwh:.0f} kWh{eta}",
                    f"Repair station at {r['node']}. Keep it above {BATTERY_WARN_KWH:.0f} kWh so repairs never stall.")
            if temp is not None and temp > REPAIRER_TEMP_CRITICAL_K:
                add("critical", f"{r['label']} (repair station) bus {temp:.0f} K",
                    f"Runaway damage starts at 395 K. Cut its duty cycle and repair load now; losing it stops every "
                    f"repair at {r['node']}.")
            elif temp is not None and temp > REPAIRER_TEMP_WARN_K:
                add("warn", f"{r['label']} (repair station) bus {temp:.0f} K",
                    "Thermal throttle band. compute-6 reached 369 K before it failed. Ease the repair queue.")

        # 4. Parts countdown.
        rc = rate_counts.get(node) or {"repairs": 0, "avionics_repairs": 0}
        span = min(TREND_WINDOW, max(1, tick - (hist[0]["tick"] if hist else tick)))
        rate = rc["repairs"] * PARTS_PER_REPAIR_T / span
        av_rate = rc["avionics_repairs"] * AVIONICS_PER_REPAIR_T / span
        row.update({"repairs_60": rc["repairs"], "parts_rate": rate, "avionics_rate": av_rate})
        st = stock.get(node)
        if st and st.get("tick") is not None:
            used = _repairs_by_node(hist, int(st["tick"])).get(node) or {"repairs": 0, "avionics_repairs": 0}
            parts_left = (st.get("parts_t") or 0) - used["repairs"] * PARTS_PER_REPAIR_T
            av_left = (st.get("avionics_t") or 0) - used["avionics_repairs"] * AVIONICS_PER_REPAIR_T \
                if st.get("avionics_t") is not None else None
            runway = parts_left / rate if rate > 0 else None
            av_runway = av_left / av_rate if (av_left is not None and av_rate > 0) else None
            row.update({"parts_left_t": parts_left, "avionics_left_t": av_left, "runway_ticks": runway,
                        "avionics_runway_ticks": av_runway, "stock_tick": st["tick"]})
            for what, left_t, rw, r_t in (("parts", parts_left, runway, rate), ("avionics", av_left, av_runway, av_rate)):
                if left_t is None:
                    continue
                if left_t <= 0 or (rw is not None and rw < SUPPLY_LEAD_TICKS):
                    add("critical", f"{node} {what} run out in ~{max(0, rw or 0):.0f} ticks",
                        f"~{max(0, left_t):.1f} t left (stock {st.get(what + '_t')} t at tick {st['tick']}, minus "
                        f"repairs since), using {r_t:.2f} t/tick. A supply flight takes ~{SUPPLY_LEAD_TICKS} ticks: "
                        "order it now.")
                elif rw is not None and rw < 2 * SUPPLY_LEAD_TICKS:
                    add("warn", f"{node} {what} for ~{rw:.0f} ticks",
                        f"~{left_t:.1f} t left at {r_t:.2f} t/tick. Plan the next supply flight.")

        # 5. Refused repairs here (the stream receipt is the first hard sign something ran out).
        mine = [f for f in refusals if node in (f.get("text") or "") or any(s["label"] in (f.get("text") or "") for s in group)]
        row["refusals"] = len(mine)
        if mine:
            kinds = sorted({f["why"] for f in mine})
            add("critical", f"Repairs refused at {node}: {', '.join(kinds)}",
                f"{len(mine)} refused in the last {REFUSAL_WINDOW} ticks. Latest: {mine[-1]['text'][:160]}")
        table.append(row)

    if refusals and not any(r.get("refusals") for r in table):
        kinds = sorted({f["why"] for f in refusals})
        add("warn", f"Repairs refused: {', '.join(kinds)}",
            f"{len(refusals)} refused in the last {REFUSAL_WINDOW} ticks. Latest: {refusals[-1]['text'][:160]}")
    return table, alerts
