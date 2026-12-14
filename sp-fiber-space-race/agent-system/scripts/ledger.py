#!/usr/bin/env python3
"""Log one action locally; pushing requires the explicit --push flag.

    python3 scripts/ledger.py --agent space-fiber-ceo --tick 594 --action "Reviewed flight plan" \
        --cost 0 --result "recommendation recorded" --why "evidence from the match data"

Each agent writes only ledger/<agent>.md. Add --push only when a human wants the script to commit and push.
"""
import argparse, datetime, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET = re.compile(r"sr-[0-9a-f]{6,}|sk-ant-|wst-\w{6,}|AccountKey=|password\s*[:=]", re.I)
HEAD = "# Ledger: {}\n\nNewest at the bottom. Cost is match cash in USD, negative when we earned it.\n\n| Time (PT) | Tick | Action | Cost | Result | Why |\n|---|---|---|---|---|---|\n"

def git(*a, check=True):
    return subprocess.run(["git", "-C", str(ROOT), *a], check=check, capture_output=True, text=True)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--agent", required=True, help="lowercase name, e.g. space-fiber-ceo")
    p.add_argument("--tick", required=True, type=int)
    p.add_argument("--action", required=True); p.add_argument("--cost", type=float, default=0)
    p.add_argument("--result", required=True); p.add_argument("--why", required=True)
    p.add_argument("--no-push", action="store_true")
    p.add_argument("--push", action="store_true", help="explicitly commit and push this ledger row")
    a = p.parse_args()
    if not re.fullmatch(r"[a-z0-9-]+", a.agent): sys.exit("agent must be lowercase letters, digits and dashes")
    cells = [c.replace("|", "/").replace("\n", " ") for c in (a.action, a.result, a.why)]
    if any(SECRET.search(c) for c in cells): sys.exit("that looks like a secret; not logged")
    f = ROOT / "ledger" / f"{a.agent}.md"; f.parent.mkdir(exist_ok=True)
    if not f.exists(): f.write_text(HEAD.format(a.agent))
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=-8))).strftime("%H:%M")
    cost = f"-${-a.cost:,.0f}" if a.cost < 0 else f"${a.cost:,.0f}"
    with f.open("a") as h: h.write(f"| {now} | {a.tick} | {cells[0]} | {cost} | {cells[1]} | {cells[2]} |\n")
    if a.no_push or not a.push: return
    git("add", "--", str(f)); git("commit", "-m", f"ledger({a.agent}): tick {a.tick}", "--", str(f))
    for _ in range(4):
        if git("push", "origin", "HEAD:main", check=False).returncode == 0: return print("logged and pushed")
        r = git("pull", "--rebase", "--autostash", "origin", "main", check=False)
        if r.returncode: sys.exit("logged and committed, but the pull failed:\n" + r.stderr)
    sys.exit("logged and committed, but the push failed; run git push later")

if __name__ == "__main__": main()
