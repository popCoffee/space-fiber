"""The New Atlantis governor: the always-on loop that runs the company unattended.

Every cycle it reads the recorded stream and free endpoints, then:
  1. detects a server rollback (stream epoch change) and re-verifies the fleet,
  2. keeps the fleet alive: rebinds the current keeper, repairs worn craft, scraps wrecks,
  3. reinvests: when cash covers a flight plus the floor, it picks the manifest with the best
     marginal revenue at forecast prices and flies it,
  4. writes each decision with its reason for the dashboard and the judges.

Only one governor may run. It is the single writer for the company.
"""

import fcntl
import json
import sqlite3
import subprocess
import sys
import time

from groundseg.ops import CONTROLLER, DATA, RECORDER_DB, ROOT, Ops

KEEPER = "station_fdir_v6"
CASH_FLOOR_USD = 150_000
ROCKET_AND_FUEL_USD = 392_000 + 275_000
COMPUTE_USD, POWER_USD = 267_000, 116_000
COMPUTE_T, POWER_T = 13.2, 7.8
YARD_USD = 168_000
# Output per station by shell. The 400 km hub is measured. The sun-synchronous shell is estimated from
# the published beam coupling (0.88 against 0.62) and near-constant sunlight, until the trial flight reports.
SHELLS = {
    "leo_return": {"pflop": 7.4, "mwh": 1.45, "payload_t": 55.4,  # qualified on the stand
                   "manifests": [(3, 0), (2, 2), (1, 4), (0, 6)]},  # each leaves room for repair supplies
    "sso_polar": {"pflop": 8.7, "mwh": 2.9, "payload_t": 41.0, "manifests": [(3, 0), (2, 1), (1, 3), (0, 5)],
                  "first_manifests": [(2, 0), (1, 1), (0, 3)]},  # the first flight also carries a service yard
}
SSO_TRIAL_TICKS = 40  # watch the first sun-synchronous stations this long before sending more
FLEET_CHECK_TICKS = 30
FAST_CHECK_TICKS = 8  # while debris is wearing the fleet quickly
FAST_WEAR_PER_TICK = 0.002
DEEP_DAMAGE_HEALTH = 0.65
MAX_FLIGHTS = 200


def price(base, q, cap):
    return base / (1.0 + 0.65 * q / cap)


def marginal(sector, ours, add, growth):
    """Extra revenue per tick from adding `add` units, at a forecast where rivals keep growing."""
    q = sector["tick_world_supply"] * growth
    cap, base = sector["demand_capacity"], sector["base_price_usd"]
    return (ours + add) * price(base, q + add, cap) - ours * price(base, q, cap)


def choose_manifest(macro, counts, sso):
    """Best flight by payback across shells. `sso` is "untried", "trial", "ok" or "failed"."""
    compute, power = macro["orbital_compute"], macro["beamed_energy"]
    ours_pflop, ours_mwh = counts.get("pflop", 0.0), counts.get("mwh", 0.0)
    best = None
    for shell, spec in SHELLS.items():
        yard = 0
        manifests = spec["manifests"]
        if shell == "sso_polar":
            if sso in ("trial", "failed"):
                continue
            if sso == "untried":
                yard, manifests = 1, spec["first_manifests"]
        for c, p in manifests:
            gain = marginal(compute, ours_pflop, c * spec["pflop"], 1.35) \
                + marginal(power, ours_mwh, p * spec["mwh"], 1.2)
            cost = ROCKET_AND_FUEL_USD + c * COMPUTE_USD + p * POWER_USD + yard * YARD_USD
            option = {"shell": shell, "compute": c, "power": p, "yard": yard, "gain_per_tick": gain, "cost": cost,
                      "payback_ticks": cost / max(gain, 1.0)}
            if best is None or option["payback_ticks"] < best["payback_ticks"]:
                best = option
    return best


def stream_epoch():
    with sqlite3.connect(f"file:{RECORDER_DB}?mode=ro", uri=True) as db:
        return db.execute("SELECT epoch FROM cursor_state").fetchone()[0]


class Governor:
    def __init__(self):
        self.ops = Ops()
        self.state_file = DATA / "governor.json"
        self.state = {"epoch": stream_epoch(), "next_flight": 4, "last_fleet_check": 0, "launch_hold_until": 0,
                      "generation": 0}
        if self.state_file.exists():
            self.state.update(json.loads(self.state_file.read_text()))

    def save(self, **controller):
        self.state_file.write_text(json.dumps(self.state))
        CONTROLLER.write_text(json.dumps({"state": "running", "cash_floor_usd": CASH_FLOOR_USD,
                                          "credit_limit_usd": 0, **controller}))

    def act(self, key, actions, why, **kw):
        receipts = self.ops.act(key, actions, why, **kw)
        for r in receipts:
            print(r["data"].get("ok"), r["data"].get("summary"), flush=True)
        return receipts

    def fleet_check(self, tick, reason):
        """Compare the fleet against what we expect and fix differences. Uses one compact pull."""
        telem = self.ops.get("/v1/company/telemetry")
        gen = self.state["generation"]
        programs = {p.get("name"): pid for pid, p in telem["site_autonomy_programs"].items()}
        fixes, repairs, scraps, candidates = [], [], [], []
        if KEEPER not in programs:
            source = (ROOT / "flight" / f"{KEEPER}.py").read_text()
            self.act(f"g{gen}-t{tick}-keeper-upload",
                     [{"kind": "upload_site_autonomy", "name": KEEPER, "source": source}],
                     f"{reason} The keeper program was missing on the server, so upload it again.")
            programs[KEEPER] = None
        parts_at = {node: inv.get("structural_parts", 0.0) for node, inv in telem["inventories"].items()}
        avionics_at = {node: inv.get("avionics", 0.0) for node, inv in telem["inventories"].items()}
        avionics_short = 0.0
        yards = {a["node_id"] for a in telem["assemblies"].values()
                 if a["label"].startswith("joabin") and a["health"] > 0.05 and not a["in_transit"]}
        counts = {"compute": 0, "power": 0, "stages": 0, "worst_health": 1.0, "pflop": 0.0, "mwh": 0.0,
                  "sso_craft": 0, "sso_worst_health": 1.0}
        for aid, a in telem["assemblies"].items():
            label = a["label"]
            node = a["node_id"]
            if node.startswith("earth") or a["in_transit"]:
                continue
            spec = SHELLS.get(node, SHELLS["leo_return"])
            is_stage = label.startswith("atlantis-heavy") or label.startswith("Starter")
            if a["health"] <= 0.05:
                scraps.append({"kind": "scrap_assembly", "assembly_id": aid})
                continue
            counts["compute"] += label.startswith("bensalem")
            counts["power"] += label.startswith("salomon")
            counts["pflop"] += spec["pflop"] * label.startswith("bensalem")
            counts["mwh"] += spec["mwh"] * label.startswith("salomon")
            counts["stages"] += is_stage
            if not is_stage:
                counts["worst_health"] = min(counts["worst_health"], a["health"])
                if node == "sso_polar":
                    counts["sso_craft"] += 1
                    counts["sso_worst_health"] = min(counts["sso_worst_health"], a["health"])
            if programs.get(KEEPER) is None or a["site_autonomy_program_id"] != programs[KEEPER]:
                fixes.append({"kind": "bind_site_autonomy", "assembly_id": aid, "program_id": KEEPER})
            if not is_stage and not a["policy"]["enabled"]:
                fixes.append({"kind": "set_policy", "assembly_id": aid, "enabled": True, "duty_cycle": 1.0, "priority": 1})
            dbg = (a.get("site_autonomy_mem") or {}).get("dbg") or []
            need = dbg[-1] if dbg and isinstance(dbg[-1], (int, float)) and dbg[-1] > 0 else (1.0 - a["health"]) * 5.0
            if is_stage:
                # A spent stage needs ten times the parts of a station per point of health, so it is never
                # repaired. Once worn it is worth more as metal and spare parts for the stations.
                if a["health"] < 0.5:
                    scraps.append({"kind": "scrap_assembly", "assembly_id": aid})
            elif a["health"] < 0.93 and node in yards:
                worth = (a.get("cost_basis") or 100_000.0) * (1.0 - a["health"]) / max(need, 0.05)
                # Measured in flight: below 65% health a repair also needs avionics, about a quarter of the parts mass.
                avionics = round(need * 0.26, 2) if a["health"] < DEEP_DAMAGE_HEALTH else 0.0
                candidates.append((worth, need, avionics, node, aid))
        for worth, need, avionics, node, aid in sorted(candidates, reverse=True):  # most value restored per tonne first
            if avionics > avionics_at.get(node, 0.0):
                avionics_short += avionics
            elif parts_at.get(node, 0.0) >= need:
                parts_at[node] -= need
                avionics_at[node] = avionics_at.get(node, 0.0) - avionics
                repairs.append({"kind": "repair_assembly", "assembly_id": aid})
        if fixes:
            self.act(f"g{gen}-t{tick}-fix", fixes[:60], f"{reason} {len(fixes)} craft were not on the current keeper; rebind them.")
        if repairs:
            self.act(f"g{gen}-t{tick}-repair", repairs[:60],
                     f"Repair {len(repairs)} stations worn below 93% health at our own service yard, most valuable first, "
                     "using parts already in orbit."
                     + (f" Others wait for {avionics_short:.1f} t of avionics on the next flight." if avionics_short else ""))
        if scraps:
            self.act(f"g{gen}-t{tick}-scrap", scraps[:60],
                     f"Scrap {len(scraps)} dead or spent craft into metals so they do not become debris.")
        healths = {aid: a["health"] for aid, a in telem["assemblies"].items() if not a["node_id"].startswith("earth")}
        last = self.state.get("health_snapshot")
        if last and tick > last["tick"]:
            drops = sorted((last["health"][k] - h) / (tick - last["tick"]) for k, h in healths.items()
                           if k in last["health"] and h <= last["health"][k])
            counts["wear_per_tick"] = round(drops[len(drops) // 2], 5) if drops else 0.0
        self.state["health_snapshot"] = {"tick": tick, "health": healths}
        counts["avionics_short_t"] = round(avionics_short, 2)
        self.state["supplies"] = {node: {k: round(v, 2) for k, v in inv.items()} for node, inv in telem["inventories"].items()}
        self.state["last_fleet_check"] = tick
        self.state["counts"] = counts
        self.state["parts_t"] = parts_at
        self.judge_sso_trial(tick, counts)
        return counts

    def judge_sso_trial(self, tick, counts):
        """After the first sun-synchronous flight, decide from evidence whether to send more there."""
        trial = self.state.get("sso_trial")
        if self.state.get("sso", "untried") != "trial" or not trial or tick - trial["tick"] < SSO_TRIAL_TICKS:
            return
        if counts["sso_craft"] >= trial["craft"] and counts["sso_worst_health"] >= 0.9:
            self.state["sso"] = "ok"
            self.ops.decide("Sun-synchronous trial passed",
                            f"All {counts['sso_craft']} craft sent to the sun-synchronous shell are healthy after "
                            f"{tick - trial['tick']} ticks (worst {counts['sso_worst_health']:.0%}). New power "
                            "stations go there from now on when the numbers favour it.", tick=tick, confidence=0.8)
        else:
            self.state["sso"] = "failed"
            self.ops.decide("Sun-synchronous trial failed",
                            f"Only {counts['sso_craft']} of {trial['craft']} craft survive there, worst health "
                            f"{counts['sso_worst_health']:.0%}. Keep building at the 400 km hub instead.",
                            tick=tick, confidence=0.8)

    def plan_cargo(self, plan):
        """Fill the mass left after the stations with what the yard at that shell is short of."""
        spec = SHELLS[plan["shell"]]
        free = spec["payload_t"] - plan["compute"] * COMPUTE_T - plan["power"] * POWER_T - plan["yard"] * 13.4 - 0.1
        have = (self.state.get("supplies") or {}).get(plan["shell"], {})
        cargo = {}
        # Deep repairs need avionics. Bring what the worn stations are waiting for, plus a reserve of two tonnes.
        short = (self.state.get("counts") or {}).get("avionics_short_t", 0.0) if plan["shell"] == "leo_return" else 0.0
        avionics = min(max(short + 2.0 - have.get("avionics", 0.0), 0.0), free * 0.8)
        if avionics > 0.2:
            cargo["avionics"] = round(avionics, 1)
            free -= cargo["avionics"]
        # The yard turns scrapped-stage metal into parts and needs 0.3 t of silicon per 1.4 t of metal.
        silicon = min(max((have.get("metals", 0.0) + 24.0) * 0.214 - have.get("silicon", 0.0), 0.0), free * 0.6)
        if silicon > 0.2:
            cargo["silicon"] = round(silicon, 1)
            free -= cargo["silicon"]
        if free > 0.2:
            cargo["structural_parts"] = round(free, 1)
        return cargo

    def maybe_repay(self, tick, cash):
        """Clear the credit line once borrowed money no longer buys flights that beat its interest."""
        debt = (self.ops.latest_pulse() or {}).get("credit_debt", 0.0)
        amount = round(min(debt, cash - CASH_FLOOR_USD), 2)
        if debt > 1.0 and amount > 10_000:
            self.act(f"g{self.state['generation']}-t{tick}-repay", [{"kind": "repay_credit", "amount": amount}],
                     f"Expansion has stopped paying, so repay ${amount:,.0f} of the credit line and stop its interest.")

    def maybe_launch(self, tick, cash):
        if tick > 9400:  # a flight this late cannot repay itself before the match ends
            self.maybe_repay(tick, cash)
            return
        if tick < self.state["launch_hold_until"] or self.state["next_flight"] > MAX_FLIGHTS:
            return
        if (DATA / "launch.hold").exists():  # operator hold: keep repairing, stop launching
            return
        counts = self.state.get("counts") or {"compute": 0, "power": 0}
        macro = self.ops.get("/v1/market/macro")["sectors"]
        plan = choose_manifest(macro, counts, self.state.get("sso", "untried"))
        remaining = 10080 - tick
        if cash - plan["cost"] < CASH_FLOOR_USD:
            return
        if plan["payback_ticks"] > 0.6 * remaining:
            self.ops.decide("Stop expanding", f"The best flight now repays in {plan['payback_ticks']:.0f} ticks with "
                            f"{remaining} left. Keep the cash instead.", tick=tick, confidence=0.8)
            self.state["launch_hold_until"] = tick + 400
            self.maybe_repay(tick, cash)
            return
        n = self.state["next_flight"]
        self.ops.decide(
            f"Fly heavy flight {n}",
            f"Cash ${cash:,.0f} covers a ${plan['cost']:,.0f} flight above the ${CASH_FLOOR_USD:,} floor. "
            f"Best manifest at forecast prices is {plan['compute']} compute and {plan['power']} power stations"
            f"{' plus a service yard' if plan['yard'] else ''} to {plan['shell']}: "
            f"about ${plan['gain_per_tick']:,.0f} more per tick, repaid in {plan['payback_ticks']:.0f} ticks "
            f"with {remaining} ticks left.",
            tick=tick, confidence=0.75)
        self.state["next_flight"] = n + 1
        if plan["shell"] == "sso_polar" and self.state.get("sso", "untried") == "untried":
            self.state["sso"] = "trial"
            self.state["sso_trial"] = {"flight": n, "tick": tick, "craft": plan["compute"] + plan["power"] + plan["yard"]}
        self.save()
        cargo = self.plan_cargo(plan)
        result = subprocess.run(
            [sys.executable, "-m", "groundseg.heavy", str(n), str(plan["compute"]), str(plan["power"]),
             plan["shell"], str(plan["yard"]), json.dumps(cargo)],
            cwd=ROOT, capture_output=True, text=True, timeout=900)
        print(result.stdout[-1500:], result.stderr[-800:], flush=True)
        if result.returncode != 0:
            self.ops.decide(f"Flight {n} stopped early",
                            "A step did not confirm, so the governor stopped spending and will re-check the fleet "
                            "before trying again: " + (result.stdout.strip().splitlines() or ["no output"])[-1][:200],
                            tick=tick, confidence=0.5)
            self.state["launch_hold_until"] = tick + 40
            if self.state.get("sso") == "trial" and self.state.get("sso_trial", {}).get("flight") == n:
                self.state["sso"] = "failed"  # do not retry the new shell blindly; a person or a later review can reset this
        self.state["last_fleet_check"] = 0  # force a fleet check so new craft are counted and verified

    def cycle(self):
        who = self.ops.get("/v1/company/whoami")
        tick, cash = who["tick"], who["cash_usd"]
        epoch = stream_epoch()
        if epoch != self.state["epoch"]:
            self.state["epoch"] = epoch
            self.state["generation"] += 1
            self.ops.decide("Server rollback detected",
                            "The stream epoch changed, which means the match server restarted from a checkpoint and "
                            "may have lost recent orders. Re-verify the whole fleet against live telemetry.",
                            tick=tick, confidence=0.95)
            time.sleep(8)
            self.fleet_check(tick, "After the server rollback.")
        else:
            fast = (self.state.get("counts") or {}).get("wear_per_tick", 0.0) >= FAST_WEAR_PER_TICK
            if tick - self.state["last_fleet_check"] >= (FAST_CHECK_TICKS if fast else FLEET_CHECK_TICKS):
                self.fleet_check(tick, "Debris watch fleet check." if fast else "Routine fleet check.")
        self.maybe_launch(tick, cash)
        self.save(tick=tick, cash_usd=cash, next_flight=self.state["next_flight"], fleet=self.state.get("counts"))


def main():
    lock = open(DATA / "governor.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("another governor already holds the single-writer lock")
    governor = Governor()
    while True:
        try:
            governor.cycle()
        except Exception as error:
            print("governor error:", repr(error), flush=True)
        time.sleep(12)


if __name__ == "__main__":
    main()
