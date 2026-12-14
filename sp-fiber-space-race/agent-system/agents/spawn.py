"""Spawn a throwaway Claude Code agent for one task, then tear it down.

The CEO calls this instead of keeping standing subagents. Each agent gets the task, `toolkit/rules.md`, the other
toolkit files the task needs, and (for code tasks) its own git worktree. It shares the CEO's environment: the same
terminal key, GitHub token, Anthropic key and repo. When it finishes, its worktree is removed and its report is kept.

Agents run with an explicit tool allowlist (no permission bypass): reading, the terminal CLI and other `uv run`
commands, `curl`, `git`, `gh pr`, and file edits only for code tasks.

    python -m agents.spawn "How fast is Bluehats growing?" --use terminal,forecasting            # wait for the report
    python -m agents.spawn "Add a volatility view" --use terminal,github --code --background   # returns a task id
    python -m agents.spawn --status            # running and recent tasks
    python -m agents.spawn --result <task id>  # a finished task's report
    python -m agents.spawn --forecaster "Forecast X; return a backtested forecast and one order"   # forecasting agent
    python -m agents.spawn --ask <task id> "What if the compute price falls to $60?"   # talk to it again later
    python -m agents.spawn --talk <task id>    # the whole conversation with that agent

Every task is recorded in the terminal's `decisions` (actor `agent:<id>`) with its report, so it can be watched with
`lake.cli --private "SELECT * FROM decisions WHERE actor LIKE 'agent:%' ORDER BY id DESC"`.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLKIT = ROOT / "toolkit"
HOME = Path(os.environ.get("CEO_DATA_DIR", "/data/ceo"))
TASKS = HOME / "tasks"
SESSIONS = HOME / "agent-sessions"       # Claude Code config dir for spawned agents: their sessions persist here
WORKTREES = Path(os.environ.get("CEO_WORKTREE_DIR", "/work/wt"))
MAX_AGENTS = int(os.environ.get("CEO_MAX_AGENTS", "4"))
DEFAULT_MODEL = os.environ.get("CEO_AGENT_MODEL", "claude-opus-5-5")

READ_TOOLS = ["Read", "Glob", "Grep", "Bash(uv run:*)", "Bash(curl:*)", "Bash(git status:*)", "Bash(git log:*)",
              "Bash(git diff:*)", "Bash(git pull:*)", "Bash(git -C:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(jq:*)"]
# The same `spacerace` MCP server we use locally (the game server Durable runs). Free tools only: orders go through
# the capped gateway, and telemetry snapshots and qualification runs cost money.
MCP_FREE = ["get_event_info", "get_catalog", "get_flight_computer_spec", "get_company_whoami", "poll_company_stream",
            "get_orderbook", "get_rfps", "get_p2p_market", "get_leaderboard", "get_submission"]
MCP_TOOLS = [f"mcp__spacerace__{t}" for t in MCP_FREE]
MCP_CONFIG = os.environ.get("CEO_MCP_CONFIG")          # written at container start by scripts/ceo-loop.sh
READ_TOOLS += MCP_TOOLS
# Code agents commit locally and ship with scripts/ship.py (tests, guards, push to main, ledger row); no raw push.
CODE_TOOLS = READ_TOOLS + ["Edit", "Write", "Bash(git add:*)", "Bash(git commit:*)", "Bash(git checkout:*)",
                           "Bash(git rebase:*)", "Bash(git fetch:*)", "Bash(mkdir:*)", "Bash(python3 scripts/ship.py:*)",
                           "Bash(gh workflow run:*)", "Bash(gh run list:*)", "Bash(gh run view:*)"]


def record(actor: str, decision: str, rationale: str) -> None:
    """Best effort: the terminal is where humans watch."""
    url, key = os.environ.get("LAKE_PUBLIC_URL"), os.environ.get("LAKE_INTERNAL_KEY")
    if not (url and key):
        return
    try:
        import httpx
        httpx.post(url.rstrip("/") + "/v1/decisions", headers={"X-API-Key": key}, timeout=10,
                   json={"actor": actor[:80], "decision": decision[:480], "rationale": rationale[:3900]})
    except Exception:
        pass


def ledger(action: str, result: str, why: str, cost: float = 0.0) -> None:
    """Every agent task goes in ledger/ceo-agents.md (start and finish), so the whole team sees what's running."""
    if os.environ.get("SPAWN_NO_LEDGER"):            # local tests only
        return
    repo = Path(os.environ.get("CEO_REPO", ROOT))
    tick = 0
    try:
        import httpx
        tick = int(httpx.get(os.environ["LAKE_PUBLIC_URL"].rstrip("/") + "/status", timeout=10).json()["collector"]["last_tick"])
    except Exception:
        pass
    subprocess.run([sys.executable, str(repo / "scripts" / "ledger.py"), "--agent", "ceo-agents", "--tick", str(tick),
                    "--cost", str(cost), "--action", action[:300], "--result", result[:400], "--why", why[:300]],
                   cwd=repo, capture_output=True, timeout=120)


def meta(tid: str) -> dict:
    p = TASKS / tid / "meta.json"
    return json.loads(p.read_text()) if p.exists() else {}


def save(tid: str, m: dict) -> None:
    (TASKS / tid / "meta.json").write_text(json.dumps(m, indent=2))


def alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


HOST = socket.gethostname()
JOB = os.environ.get("CEO_AGENT_JOB")        # Azure Container Apps Job that runs agents in their own containers


def live(m: dict) -> bool:
    """A running task is alive if its process is (same container) or, in a job container, it is within its timeout."""
    if m.get("status") not in ("running", "queued"):
        return False
    if m.get("host", HOST) == HOST and m.get("status") == "running":
        return alive(m.get("pid"))
    return time.time() - m.get("started", m.get("created", 0)) < m.get("timeout", 1800) + 600


def running() -> list[str]:
    return [d.name for d in sorted(TASKS.glob("t-*")) if TASKS.exists() and live(meta(d.name))]


def arm_token() -> str:
    """Managed identity token for Azure Resource Manager (Container Apps identity endpoint)."""
    import httpx
    r = httpx.get(os.environ["IDENTITY_ENDPOINT"], params={"resource": "https://management.azure.com/", "api-version": "2019-08-01"},
                  headers={"X-IDENTITY-HEADER": os.environ["IDENTITY_HEADER"]}, timeout=15)
    r.raise_for_status()
    return r.json()["access_token"]


def start_job() -> str:
    """Start one execution of the agent job. Each execution claims the oldest queued task."""
    import httpx
    url = (f"https://management.azure.com/subscriptions/{os.environ['AZURE_SUBSCRIPTION_ID']}/resourceGroups/"
           f"{os.environ.get('AZURE_RESOURCE_GROUP', 'hack-rg')}/providers/Microsoft.App/jobs/{JOB}/start?api-version=2024-03-01")
    r = httpx.post(url, headers={"Authorization": f"Bearer {arm_token()}"}, json={}, timeout=30)
    r.raise_for_status()
    return (r.json() or {}).get("name", "")


def claim() -> str | None:  # noqa: D401  (an ask.md next to the marker means: resume and ask)
    """Atomically claim the oldest queued task (rename of its marker file; only one claimant wins)."""
    for d in sorted(TASKS.glob("t-*")):
        q = d / "queued"
        if q.exists():
            try:
                q.rename(d / f"claimed.{HOST}")
                return d.name
            except OSError:
                continue
    return None


def compose(use: list[str]) -> str:
    names = ["rules"] + [u for u in use if u != "rules"]
    parts = []
    for n in names:
        f = TOOLKIT / f"{n}.md"
        if not f.exists():
            raise SystemExit(f"no toolkit file {f.name}; have: {', '.join(sorted(p.stem for p in TOOLKIT.glob('*.md')))}")
        parts.append(f"<!-- toolkit/{f.name} -->\n{f.read_text()}")
    return "\n\n".join(parts)


def create(task: str, use: list[str], model: str, code: bool, max_turns: int, timeout: int, role: str | None = None) -> str:
    if len(running()) >= MAX_AGENTS:
        raise SystemExit(f"{MAX_AGENTS} agents already running ({', '.join(running())}); wait for one to finish")
    tid = "t-" + time.strftime("%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(2)
    d = TASKS / tid
    d.mkdir(parents=True)
    (d / "task.md").write_text(task)
    (d / "prompt.md").write_text(compose(use) + f"\n\nYour agent id is `agent:{tid}`.\n")
    save(tid, {"id": tid, "task": task, "use": use, "model": model, "code": code, "max_turns": max_turns,
               "timeout": timeout, "status": "created", "created": time.time(), "role": role})
    return tid


def run(tid: str, question: str | None = None) -> dict:
    """Run a task, or (with `question`) resume the agent's own session and ask it a follow-up."""
    m, d = meta(tid), TASKS / tid
    repo = Path(os.environ.get("CEO_REPO", ROOT))
    cwd = repo
    if m["code"]:                                    # same path every time, so the session resumes in place
        cwd = WORKTREES / tid
        subprocess.run(["git", "-C", str(repo), "fetch", "-q", "origin"], check=False)
        if not cwd.exists():
            base = ["-b", f"ceo/{tid}", "origin/main"] if not question else ["--detach", "origin/main"]
            subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", str(cwd), *base], check=True)
            subprocess.run(["uv", "sync", "-q", "--group", "dev"], cwd=cwd, check=False)
    turn = len(m.get("turns", [])) + 1
    m.update(status="running", pid=os.getpid(), host=HOST, started=time.time(), cwd=str(cwd))
    save(tid, m)
    if question:
        record(f"agent:{tid}", f"asked (turn {turn}): {question[:400]}", "follow-up on the agent's own session")
        ledger(f"agent {tid} asked follow-up {turn}: {question[:220]}", "running", "CEO follow-up to a live agent")
    else:
        record(f"agent:{tid}", f"spawned: {m['task'][:400]}", f"toolkits: {', '.join(['rules'] + m['use'])}; model {m['model']}; code={m['code']}")
        role = f" ({m['role']})" if m.get("role") else ""
        ledger(f"agent {tid} started{role}: {m['task'][:240]}", "running",
               f"spawned by the CEO; toolkits {', '.join(m['use'])}")
    cmd = ["claude", "-p", question or m["task"], "--model", m["model"], "--append-system-prompt-file", str(d / "prompt.md"),
           "--allowedTools", ",".join(CODE_TOOLS if m["code"] else READ_TOOLS),
           "--max-turns", str(m["max_turns"]), "--output-format", "json"]
    if question:
        if not m.get("session_id"):
            raise SystemExit(f"{tid} has no saved session to resume")
        cmd += ["--resume", m["session_id"]]
    cmd += ["--add-dir", str(HOME)]                    # task files and the CEO's journal are readable
    if MCP_CONFIG and Path(MCP_CONFIG).exists():
        cmd += ["--mcp-config", MCP_CONFIG, "--strict-mcp-config"]
    # Sessions live on the shared drive, so any later container can resume this agent with its full context.
    env = dict(os.environ, SP_AGENT_ID=f"agent:{tid}", CLAUDE_CONFIG_DIR=str(SESSIONS))
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=m["timeout"])
        (d / "output.json").write_text(p.stdout)
        (d / "stderr.log").write_text(p.stderr[-20000:])
        try:
            out = json.loads(p.stdout)
            report = out.get("result") or ""
            cost = float(out.get("total_cost_usd") or 0)
            m.update(session_id=out.get("session_id") or m.get("session_id"), is_error=out.get("is_error"),
                     cost_usd=float(m.get("cost_usd") or 0) + cost, num_turns=out.get("num_turns"))
        except json.JSONDecodeError:
            report = p.stdout[-4000:] or p.stderr[-2000:]
        m["status"] = "done" if p.returncode == 0 else f"failed (exit {p.returncode})"
    except subprocess.TimeoutExpired:
        report, m["status"] = "", f"timed out after {m['timeout']} s"
    (d / "result.md").write_text(report)
    with open(d / "conversation.md", "a") as f:
        f.write(f"\n## {'Q' + str(turn) if question else 'Task'} ({time.strftime('%H:%M:%S', time.gmtime())} UTC)\n\n"
                f"{question or m['task']}\n\n## {'A' + str(turn) if question else 'Report'}\n\n{report or '(no report)'}\n")
    if question:
        m.setdefault("turns", []).append({"q": question[:500], "status": m["status"], "at": time.time()})
    m["finished"] = time.time()
    if m["code"]:                                    # tear down: the branch survives on GitHub if the agent pushed it
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(cwd)], check=False)
        shutil.rmtree(cwd, ignore_errors=True)
    save(tid, m)
    what = f"follow-up {turn}" if question else m["task"][:200]
    record(f"agent:{tid}", f"{m['status']}: {what[:300]}", report[:3800] or "(no report)")
    ledger(f"agent {tid} {m['status']}: {what}", (report or "(no report)").replace("\n", " ")[:380],
           f"CEO task (model cost so far ${float(m.get('cost_usd') or 0):.2f}, no match cash); talk to it: agents.spawn --ask {tid} \"...\"")
    return m


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", nargs="?")
    ap.add_argument("--use", default="terminal", help="comma-separated toolkit files (rules is always included)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--code", action="store_true", help="give the agent its own git worktree and edit tools")
    ap.add_argument("--max-turns", type=int, default=60)
    ap.add_argument("--timeout", type=int, default=1800, help="seconds")
    ap.add_argument("--background", action="store_true", help="return the task id at once")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--result")
    ap.add_argument("--kill")
    ap.add_argument("--ask", metavar="TASK_ID", help="ask a finished agent a follow-up; the question is the positional text")
    ap.add_argument("--forecaster", action="store_true",
                    help="preset for a forecasting agent: terminal, forecasting, orders and game toolkits, 30 turns, background")
    ap.add_argument("--talk", metavar="TASK_ID", help="print an agent's whole conversation so far")
    ap.add_argument("--run", help=argparse.SUPPRESS)
    ap.add_argument("--run-next", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    TASKS.mkdir(parents=True, exist_ok=True)
    if a.run:
        run(a.run)
        return
    if a.run_next:                                   # inside a job container
        tid = claim()
        print(f"claimed {tid}" if tid else "no queued task")
        if tid:
            q = TASKS / tid / "ask.md"
            question = q.read_text() if q.exists() else None
            q.unlink(missing_ok=True)
            run(tid, question)
        return
    if a.talk:
        f = TASKS / a.talk / "conversation.md"
        print(f.read_text() if f.exists() else f"no conversation for {a.talk}")
        return
    if a.ask:
        tid, m = a.ask, meta(a.ask)
        if not m:
            raise SystemExit(f"unknown agent {tid}")
        if not a.task:
            ap.error("--ask needs the question as text")
        if live(m):
            raise SystemExit(f"{tid} is still working; ask when it has finished (agents.spawn --status)")
        if not m.get("session_id"):
            raise SystemExit(f"{tid} has no saved session (it ran before sessions were kept); spawn a new agent")
        if JOB:
            (TASKS / tid / "ask.md").write_text(a.task)
            (TASKS / tid / "queued").touch()
            m.update(status="queued", created=time.time(), execution=start_job())
            save(tid, m)
            if a.background:
                print(tid)
                return
            while meta(tid).get("status") in ("queued", "running") and live(meta(tid)):
                time.sleep(15)
            print(f"[{tid} {meta(tid).get('status')}]\n" + (TASKS / tid / "result.md").read_text())
            return
        m2 = run(tid, a.task)
        print(f"[{tid} {m2['status']}]\n" + (TASKS / tid / "result.md").read_text())
        return
    if a.forecaster:
        a.use = ",".join(dict.fromkeys(["terminal", "forecasting", "orders", "game"] + [u for u in a.use.split(",") if u]))
        a.max_turns = min(a.max_turns, 30)
        a.background = True
    if a.status:
        for d in sorted(TASKS.glob("t-*"))[-20:]:
            m = meta(d.name)
            st = m.get("status") if m.get("status") not in ("running", "queued") or live(m) else "died"
            took = f"{(m.get('finished', time.time()) - m.get('started', time.time())):.0f}s" if m.get("started") else ""
            talk = f"{len(m.get('turns', []))}q" if m.get("session_id") else "  "
            print(f"{d.name}  {(m.get('role') or ''):<10} {st:<22} {took:>6}  ${m.get('cost_usd') or 0:<6.2f} {talk:>3}  {m.get('task', '')[:80]}")
        return
    if a.result:
        f = TASKS / a.result / "result.md"
        print(f"[{meta(a.result).get('status', 'unknown task')}]\n" + (f.read_text() if f.exists() else "no report yet"))
        return
    if a.kill:
        pid = meta(a.kill).get("pid")
        if meta(a.kill).get("host", HOST) == HOST and alive(pid):
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        print(f"killed {a.kill}")
        return
    if not a.task:
        ap.error("give a task, or --status / --result <id>")
    tid = create(a.task, [u.strip() for u in a.use.split(",") if u.strip()], a.model, a.code, a.max_turns, a.timeout,
                 "forecaster" if a.forecaster else None)
    if JOB:                                          # run in its own container; survives CEO restarts
        (TASKS / tid / "queued").touch()
        m = meta(tid)
        m.update(status="queued", execution=start_job())
        save(tid, m)
        record(f"agent:{tid}", f"queued as job {m['execution']}: {a.task[:380]}", f"toolkits: {a.use}")
        if a.background:
            print(tid)
            return
        while meta(tid).get("status") in ("queued", "running") and live(meta(tid)):
            time.sleep(15)
        print(f"[{tid} {meta(tid).get('status')}]\n" + ((TASKS / tid / "result.md").read_text() if (TASKS / tid / "result.md").exists() else ""))
        return
    if a.background:
        subprocess.Popen([sys.executable, "-m", "agents.spawn", "--run", tid], cwd=ROOT, start_new_session=True,
                         stdout=open(TASKS / tid / "runner.log", "w"), stderr=subprocess.STDOUT)
        print(tid)
        return
    m = run(tid)
    print(f"[{tid} {m['status']}]\n" + (TASKS / tid / "result.md").read_text())


if __name__ == "__main__":
    main(sys.argv[1:])
