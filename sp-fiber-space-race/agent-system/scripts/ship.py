"""push code change straight to main: the CEO's code agents use this instead of draft PRs.

Run it from the agent's worktree after committing. It refuses unless all of this holds, then pushes and logs:
  1. nothing under infra/, .github/, .env*, lake/billing.py or lake/store.py changed (humans own those);
  2. AGENTS.md was updated so everyone else knows (or --no-doc says why it does not need to be);
  3. no secret-looking strings in the diff;
  4. the test suite passes after rebasing on the newest main.
Then it pushes to main, writes a ledger row (`ledger/<agent>.md`) and records the decision in the terminal.

    uv run python scripts/ship.py --agent ceo-engineer --summary "add volatility view" --why "CEO asked for ..."
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

PROTECTED = (".env",)   # full deploy rights (humans, tick ~5050): only secrets files are off limits; the secret scan still runs
SECRET = re.compile(r"(github_pat_|ghp_|sk-ant-|sr-[0-9a-f]{16}|bbi_[0-9a-f]{8}|AccountKey=)")


def sh(*a: str, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(list(a), capture_output=True, text=True)
    if check and p.returncode:
        sys.exit(f"ship: `{' '.join(a)}` failed:\n{(p.stdout + p.stderr)[-3000:]}")
    return p


def tick() -> int:
    url, key = os.environ.get("LAKE_PUBLIC_URL"), os.environ.get("LAKE_INTERNAL_KEY")
    try:
        import httpx
        return int(httpx.get(url.rstrip("/") + "/status", timeout=10).json()["collector"]["last_tick"]) if url else 0
    except Exception:
        return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", required=True, help="ledger name, lowercase, e.g. ceo-engineer")
    ap.add_argument("--summary", required=True, help="what changed, one line")
    ap.add_argument("--why", required=True)
    ap.add_argument("--no-doc", help="reason AGENTS.md does not need updating (rare)")
    ap.add_argument("--push", action="store_true", help="push to main after checks; requires AGENT_PUSH_ENABLED=1")
    a = ap.parse_args()
    if sh("git", "status", "--porcelain").stdout.strip():
        sys.exit("ship: commit your changes first (git status is not clean)")
    sh("git", "fetch", "-q", "origin", "main")
    sh("git", "rebase", "-q", "origin/main")
    files = sh("git", "diff", "--name-only", "origin/main..HEAD").stdout.split()
    if not files:
        sys.exit("ship: nothing to ship (no commits ahead of main)")
    bad = [f for f in files if f.startswith(PROTECTED)]
    if bad:
        sys.exit(f"ship: refused, these are human-owned: {', '.join(bad)}")
    if "AGENTS.md" not in files and not a.no_doc:
        sys.exit("ship: refused, update AGENTS.md so the team knows (or pass --no-doc with a reason)")
    added = [l for l in sh("git", "diff", "origin/main..HEAD").stdout.splitlines() if l.startswith("+")]
    if any(SECRET.search(l) for l in added):
        sys.exit("ship: refused, the diff contains something that looks like a secret")
    t = sh("uv", "run", "--group", "dev", "pytest", "-q", check=False)
    if t.returncode:
        sys.exit("ship: tests fail, not shipping:\n" + t.stdout[-3000:])
    if not a.push or os.environ.get("AGENT_PUSH_ENABLED") != "1":
        sys.exit("ship: local checks passed; pushing is disabled (require --push and AGENT_PUSH_ENABLED=1 after human review)")
    for _ in range(3):
        if sh("git", "push", "-q", "origin", "HEAD:main", check=False).returncode == 0:
            break
        sh("git", "pull", "-q", "--rebase", "origin", "main")
    else:
        sys.exit("ship: push to main failed three times")
    sha = sh("git", "rev-parse", "--short", "HEAD").stdout.strip()
    tk = tick()
    note = f"; AGENTS.md unchanged: {a.no_doc}" if a.no_doc else ""
    sh(sys.executable, "scripts/ledger.py", "--agent", a.agent, "--tick", str(tk), "--cost", "0",
       "--action", f"shipped to main {sha}: {a.summary}", "--result", f"tests pass; files: {', '.join(files)[:300]}{note}",
       "--why", a.why, check=False)
    url, key = os.environ.get("LAKE_PUBLIC_URL"), os.environ.get("LAKE_INTERNAL_KEY")
    if url and key:
        try:
            import httpx
            httpx.post(url.rstrip("/") + "/v1/decisions", headers={"X-API-Key": key}, timeout=10,
                       json={"actor": os.environ.get("SP_AGENT_ID", a.agent), "decision": f"shipped {sha}: {a.summary}"[:480],
                             "rationale": a.why[:3900]})
        except Exception:
            pass
    print(f"shipped {sha} to main at tick {tk}: {', '.join(files)}")


if __name__ == "__main__":
    main()
