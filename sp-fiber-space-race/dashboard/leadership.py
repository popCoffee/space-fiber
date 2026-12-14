"""Leadership agents: what the CEO, the CEO operator and the CFO are doing, how they decide, and when.

Read-only, no keys needed:
  * Banjoberg Terminal public /status (every 20 s): CEO run phase, last brief and tick; operator pulse
    counts and last result; recent alerts (briefs, proposals).
  * Team ledgers in git (every 60 s, `git fetch origin main`): ledger/space-fiber-operator.md,
    plus the Space-fiber game plan.
New decisions are appended to data/leadership_log.jsonl. Nothing here sends orders.

Cadences are the code defaults (env can override them in the deployed containers):
  CEO strategy run  agents/ceo.py       CEO_EVERY_TICKS=300  SCAN -> PLAN -> EXPERIMENTS -> SYNTHESIZE -> DONE
  CEO operator      agents/operator.py  CEO_PULSE_TICKS=40   each pulse ends in submit_orders | propose | hold
  CFO               not included in this package
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import httpx

from ground.config import ROOT

LAKE_URL = os.environ.get("LAKE_PUBLIC_URL", "").rstrip("/")
LOG_FILE = ROOT / "data" / "leadership_log.jsonl"
CEO_EVERY_TICKS = 300
OPERATOR_PULSE_TICKS = 40
CEO_PHASES = ["SCAN", "PLAN", "EXPERIMENTS", "SYNTHESIZE", "DONE"]
LEDGERS = {"CEO operator": "ledger/space-fiber-operator.md"}
EXTRA_LEDGERS = {"CEO": ("ledger/ceo.md", "ledger/ceo-agents.md")}

AGENTS = {
    "CEO": {
        "source": "agents/ceo.py (optional, advisory, off by default)",
        "when": f"Every {CEO_EVERY_TICKS} ticks (CEO_EVERY_TICKS)",
        "how": "Durable run: SCAN the terminal -> PLAN which questions deserve an experiment -> parallel analyst "
               "EXPERIMENTS (forecasts scored against naive baselines) -> SYNTHESIZE a ranked brief. Fable as CEO, "
               "Opus analysts. Each step is checkpointed, so a restart resumes.",
        "authority": "Advisory only; the CEO agent does not send game orders.",
    },
    "CEO operator": {
        "source": "agents/operator.py (optional, off by default)",
        "when": f"Every {OPERATOR_PULSE_TICKS} ticks (CEO_PULSE_TICKS)",
        "how": "Each pulse reads cash, fleet health, receipts, prices, open RFPs, the latest CEO brief and teammates' "
               "ledgers, then must end with exactly one of submit_orders, propose or hold.",
        "authority": "Can place the allowed market orders when explicitly enabled; off by default. Flight actions are outside its scope.",
    },
    "CFO": {
        "source": "not included",
        "when": "Not active",
        "how": "This package has no separate CFO agent or formal ΔNEV committee.",
        "authority": "Human review remains part of the operating process.",
    },
}


def classify(action: str, cost: str) -> str:
    a = action.upper()
    if a.startswith("ADVICE ONLY"):
        return "advice"
    if a.startswith("PROPOSAL") or "PROPOSAL" in a[:40]:
        return "proposal"
    if a.startswith("AZURE"):
        return "deploy"
    if a.startswith(("HOLD", "NO ORDERS SENT")):
        return "hold"
    if cost.strip() not in ("$0", "", "0") or "ORDER" in a[:40]:
        return "order"
    return "note"


def parse_ledger(text: str, agent: str) -> list[dict]:
    rows = []
    for line in text.splitlines():
        if not re.match(r"^\| *\d{1,2}:\d{2} *\| *\d+ *\|", line):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 8:
            continue
        clean = lambda s: re.sub(r"<!--.*?-->", "", s).strip()  # noqa: E731
        action, cost = clean(parts[3]), clean(parts[4])
        rows.append({"agent": agent, "time": parts[1], "tick": int(parts[2]), "kind": classify(action, cost),
                     "headline": action, "cost": cost, "result": clean("|".join(parts[5:-2])), "why": clean(parts[-2])})
    return rows


class LeadershipWatcher:
    def __init__(self, repo: Path = ROOT, log_file: Path = LOG_FILE, status_every: float = 20, git_every: float = 60):
        self.repo, self.log_file = repo, log_file
        self.status_every, self.git_every = status_every, git_every
        self.lock = threading.RLock()
        self.status: dict = {}
        self.receipt_rows: list[dict] = []
        self.token_rows: list[dict] = []
        self.private_errors: dict[str, str] = {}
        self.ledgers: dict[str, list[dict]] = {}
        self.cfo_mode: str | None = None
        self.errors: dict[str, str] = {}
        self.updated = {"status": 0.0, "git": 0.0}
        self._seen: set = set()
        # Decisions we've already seen. Live /status counters reset when a container restarts, so the
        # timeline and "last decided" fall back on this record.
        self.history: list[dict] = []
        if log_file.exists():
            for line in log_file.read_text().splitlines()[-2000:]:
                try:
                    r = json.loads(line)
                    self._seen.add((r["agent"], r["tick"], r["headline"][:80]))
                    self.history.append(r)
                except (json.JSONDecodeError, KeyError):
                    pass

    # ------------------------------------------------------------ sources
    def poll_status(self) -> None:
        try:
            key = os.environ.get("LAKE_INTERNAL_KEY", "")
            r = httpx.get(f"{LAKE_URL}/status", timeout=10,
                          headers={"X-API-Key": key} if key else None)
            r.raise_for_status()
            with self.lock:
                self.status = r.json()
                self.updated["status"] = time.time()
                self.errors.pop("status", None)
        except Exception as e:  # noqa: BLE001
            with self.lock:
                self.errors["status"] = f"{type(e).__name__}: {e}"[:200]
        self.poll_accounting()

    def poll_accounting(self) -> None:
        """Internal SELECTs only; never infer an agent's cost from company cash changes."""
        key = os.environ.get("LAKE_INTERNAL_KEY", "")
        if not key:
            with self.lock:
                self.private_errors = {"connection": "LAKE_INTERNAL_KEY missing: private receipts and token usage unavailable"}
                self.receipt_rows, self.token_rows = [], []
            return
        queries = {
            "receipts": "SELECT DISTINCT actor, receipt_tick AS tick, seq, ok, summary, cost_usd, how "
                        "FROM decision_trace WHERE receipt_tick >= "
                        "(SELECT coalesce(max(tick),0)-1000 FROM company_packets) "
                        "ORDER BY receipt_tick DESC LIMIT 5000",
            "tokens": "SELECT id, tick, input_tokens, output_tokens FROM ceo_runs ORDER BY id DESC LIMIT 100",
        }
        for source, sql in queries.items():
            try:
                r = httpx.post(f"{LAKE_URL}/v1/query", headers={"X-API-Key": key},
                               json={"sql": sql, "db": "private"}, timeout=10)
                r.raise_for_status()
                d = r.json()
                rows = [dict(zip(d["columns"], row)) for row in d["rows"]]
                with self.lock:
                    if source == "receipts":
                        self.receipt_rows = rows
                    else:
                        self.token_rows = rows
                    self.private_errors.pop(source, None)
                    self.private_errors.pop("connection", None)
            except Exception:
                with self.lock:
                    self.private_errors[source] = f"Private {source} query failed; coverage is incomplete"
                    if source == "receipts":
                        self.receipt_rows = []
                    else:
                        self.token_rows = []

    def _git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True,
                              timeout=30, check=True).stdout

    def _read(self, path: str) -> str:
        try:
            return self._git("show", f"origin/main:{path}")
        except Exception:  # noqa: BLE001 - not a git checkout, or file missing upstream
            p = self.repo / path
            return p.read_text() if p.exists() else ""

    def poll_git(self) -> None:
        try:
            self._git("fetch", "-q", "origin", "main")
            self.errors.pop("git", None)
        except Exception as e:  # noqa: BLE001 - offline: fall back to what we have
            self.errors["git"] = f"git fetch failed: {type(e).__name__}"
        ledgers = {agent: parse_ledger(self._read(path), agent) for agent, path in LEDGERS.items()}
        for agent, paths in EXTRA_LEDGERS.items():
            ledgers[agent] = [row for path in paths for row in parse_ledger(self._read(path), agent)]
        plan = self._read("GAME_PLAN.md")
        mode = next((re.sub(r"[*_`]", "", ln).strip("> ").strip() for ln in plan.splitlines()
                     if "CFO" in ln and re.search(r"live (trial|order)", ln, re.I)), None)
        with self.lock:
            self.ledgers, self.cfo_mode = ledgers, mode
            self.updated["git"] = time.time()

    def run_forever(self) -> None:
        last = {"status": 0.0, "git": 0.0}
        while True:
            now = time.time()
            if now - last["status"] >= self.status_every:
                self.poll_status()
                last["status"] = now
            if now - last["git"] >= self.git_every:
                self.poll_git()
                last["git"] = now
            self._record(self.timeline(200))
            time.sleep(2)

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, daemon=True, name="leadership")
        t.start()
        return t

    # ------------------------------------------------------------ views
    def timeline(self, limit: int = 30) -> list[dict]:
        with self.lock:
            rows = [r for rs in self.ledgers.values() for r in rs] + list(self.history[-300:])
            st = self.status
        for a in st.get("recent_alerts") or []:
            kind = a.get("kind")
            if kind in ("ceo_brief", "proposal"):
                rows.append({"agent": "CEO" if kind == "ceo_brief" else "CEO operator", "tick": a.get("tick"),
                             "kind": "brief" if kind == "ceo_brief" else "proposal", "headline": a.get("message", ""),
                             "cost": None, "result": "", "why": "", "time": ""})
        op = (st.get("operator") or {}).get("last")
        if op and op.get("result"):
            res = op["result"]
            rows.append({"agent": "CEO operator", "tick": op.get("tick"), "kind": res.split(":", 1)[0].strip().lower(),
                         "headline": res.split("\n", 1)[0][:300], "cost": None, "result": res[:600], "why": "", "time": ""})
        # Ledger rows come first in `rows`, so for the same agent/tick/type the ledger version (with cost and
        # reasons) wins over the shorter alert copy of the same decision.
        out, seen = [], set()
        for r in sorted(rows, key=lambda r: -(r.get("tick") or 0)):
            key = (r["agent"], r["tick"], r["kind"])
            if key not in seen:
                seen.add(key)
                out.append(r)
        return out[:limit]

    def spending(self, tick: int | None) -> dict:
        end = tick or 0
        start = max(0, end - 1000)
        # Do not use the short UI timeline: accounting needs every row in the window.
        with self.lock:
            rows = [r for rs in self.ledgers.values() for r in rs] + list(self.history)
            receipts, tokens = list(self.receipt_rows), list(self.token_rows)
            errors = dict(self.private_errors)
        agents = {}
        for name in AGENTS:
            seen, activity = set(), []
            for row in rows:
                if row.get("agent") != name or not start <= (row.get("tick") or 0) <= end:
                    continue
                identity = (row["tick"], row.get("headline"))
                if identity in seen:
                    continue
                seen.add(identity)
                cost = str(row.get("cost") or "").strip()
                amount = float(cost.replace("$", "").replace(",", "")) if re.fullmatch(r"\$?\d[\d,]*(?:\.\d+)?", cost) else None
                excluded = row.get("kind") in ("proposal", "advice", "hold", "deploy")
                text = " ".join(str(row.get(k) or "") for k in ("headline", "result", "why"))
                model = re.search(r"model cost(?: so far)? \$(\d+(?:\.\d+)?)", text, re.I)
                activity.append({**row, "logged_cash_usd": None if excluded else amount,
                                 "model_reported_usd": float(model[1]) if model else None})
            linked = [r for r in receipts if agent_name(r.get("actor", "")) == name
                      and start <= (r.get("tick") or 0) <= end]
            amounts = [r["logged_cash_usd"] for r in activity if r["logged_cash_usd"] is not None]
            agents[name] = {"activity": sorted(activity, key=lambda r: -r["tick"]),
                            "logged_cash_usd": sum(amounts) if amounts else None,
                            "linked_receipts": linked,
                            "token_runs": [r for r in tokens if start <= (r.get("tick") or 0) <= end] if name == "CEO" else [],
                            "explanation": "Recorded activity only; actual total attribution remains incomplete."
                            if activity or linked else "No activity records in this window; spending is unknown."}
        return {"from_tick": start, "to_tick": end, "agents": agents, "errors": errors,
                "note": "Shared company cash. Ledger amounts are reported, receipt links may be heuristic, "
                        "and proposals are excluded. Repairs may consume stock without a cash charge. "
                        "Token counts cover the legacy CEO workflow, not every agent session. "
                        "Model figures are reported session amounts, may be cumulative, and are not added to match cash. "
                        "Azure bills and complete API billing are unavailable."}

    def _record(self, rows: list[dict]) -> None:
        new = [r for r in rows if (r["agent"], r["tick"], r["headline"][:80]) not in self._seen]
        if not new:
            return
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        with self.log_file.open("a") as f:
            for r in sorted(new, key=lambda r: r.get("tick") or 0):
                self._seen.add((r["agent"], r["tick"], r["headline"][:80]))
                row = {**r, "seen_at": time.time()}
                f.write(json.dumps(row) + "\n")
                with self.lock:
                    self.history.append(row)
                    self.history = self.history[-2000:]

    def view(self, tick: int | None) -> dict:
        tl = self.timeline(40)
        with self.lock:
            st, mode, errors, updated = self.status, self.cfo_mode, dict(self.errors), dict(self.updated)
        ceo, op = st.get("ceo") or {}, st.get("operator") or {}
        last_of = lambda agent: next((r for r in tl if r["agent"] == agent), None)  # noqa: E731
        ceo_last = ceo.get("last_run_tick")
        op_rec = last_of("CEO operator")
        op_last = (op.get("last") or {}).get("tick") or (op_rec or {}).get("tick")
        if not ceo_last:
            ceo_rec = last_of("CEO")
            ceo_last = (ceo_rec or {}).get("tick")
        cfo_last = None
        cards = {
            "CEO": {**AGENTS["CEO"], "status": ceo.get("phase") or "unknown", "phases": CEO_PHASES,
                    "runs": ceo.get("runs"), "errors": ceo.get("errors"), "last_tick": ceo_last,
                    "next_due_tick": (ceo_last + CEO_EVERY_TICKS) if ceo_last is not None else None,
                    "last_decision": ceo.get("last_headline") or (last_of("CEO") or {}).get("headline")},
            "CEO operator": {**AGENTS["CEO operator"], "status": "live" if op.get("live") else ("off" if op else "unknown"),
                             "counts": {k: op.get(k) for k in ("pulses", "orders_sent", "proposals", "holds", "errors")},
                             "last_tick": op_last,
                             "next_due_tick": (op_last + OPERATOR_PULSE_TICKS) if op_last is not None else None,
                             "restarted": bool(op) and not op.get("pulses") and op_rec is not None,
                             "last_decision": (((op.get("last") or {}).get("result")) or (op_rec or {}).get("headline") or "")[:400]},
            "CFO": {**AGENTS["CFO"], "status": "not included",
                    "last_tick": cfo_last["tick"] if cfo_last else None, "next_due_tick": None,
                    "last_decision": (cfo_last or {}).get("headline")},
        }
        for c in cards.values():
            c["ticks_since"] = (tick - c["last_tick"]) if (tick and c.get("last_tick") is not None) else None
            c["due_in"] = (c["next_due_tick"] - tick) if (tick and c.get("next_due_tick") is not None) else None
        return {"cards": cards, "timeline": tl, "errors": errors, "updated": updated, "lake_url": LAKE_URL,
                "spending": self.spending(tick)}


def agent_name(actor: str) -> str | None:
    actor = actor.lower()
    if actor in ("ceo-operator", "ceo_operator"):
        return "CEO operator"
    if actor == "ceo" or actor.startswith("agent:"):
        return "CEO"
    if "cfo" in actor:
        return "CFO"
    return None
