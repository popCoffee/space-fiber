#!/usr/bin/env bash
# The CEO's outer loop in Azure: one Claude Code session that keeps going across cycles (--continue), with
# its home (sessions, memory, journal) on the persistent share. Work is done by throwaway agents (agents/spawn.py).
set -uo pipefail
export HOME=/data/ceo/home
mkdir -p "$HOME" /data/ceo/logs /work/wt
CLONE_ROOT="${CEO_CLONE_ROOT:-/work/repo}"
REPO="${CEO_REPO:-$CLONE_ROOT/agent-system}"
BRANCH="${CEO_BRANCH:-main}"
CYCLE="${CEO_CYCLE_SECONDS:-600}"
MAX_TURNS="${CEO_MAX_TURNS:-120}"
git config --global user.name "space-fiber-ceo"
git config --global user.email "ceo@space-fiber.invalid"
git config --global credential.helper '!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'
if [ ! -d "$CLONE_ROOT/.git" ]; then git clone -q "https://github.com/${CEO_GITHUB_REPO}.git" "$CLONE_ROOT"; fi
if [ ! -f "$REPO/pyproject.toml" ]; then echo "Missing agent package: $REPO" >&2; exit 1; fi
cd "$REPO" && uv sync -q --group dev
# Same MCP server we use locally: the game's `spacerace` server. Token from the environment, file outside the repo.
export CEO_MCP_CONFIG="$HOME/mcp.json"
jq -n --arg url "${SPACERACE_API_URL}/mcp" --arg auth "Bearer ${SPACERACE_API_TOKEN}" \
  '{mcpServers: {spacerace: {type: "http", url: $url, headers: {Authorization: $auth}}}}' > "$CEO_MCP_CONFIG"
chmod 600 "$CEO_MCP_CONFIG"
MCP_FREE="mcp__spacerace__get_event_info,mcp__spacerace__get_catalog,mcp__spacerace__get_flight_computer_spec,mcp__spacerace__get_company_whoami,mcp__spacerace__poll_company_stream,mcp__spacerace__get_orderbook,mcp__spacerace__get_rfps,mcp__spacerace__get_p2p_market,mcp__spacerace__get_leaderboard,mcp__spacerace__get_submission"
first=1
wake=""
# A redeploy briefly runs the old and new revision side by side; let the old one stop before starting a cycle.
sleep "${CEO_BOOT_DELAY:-60}"
while true; do
  git -C "$CLONE_ROOT" fetch -q origin && git -C "$CLONE_ROOT" checkout -q -B "$BRANCH" "origin/$BRANCH" && git -C "$CLONE_ROOT" reset -q --hard "origin/$BRANCH"
  log="/data/ceo/logs/$(date -u +%Y%m%d-%H%M%S).jsonl"
  prompt="$(cat "$REPO/ceo/CYCLE.md")"
  if [ -n "$wake" ]; then   # woken early by the sentinel: the anomaly comes first
    prompt="ANOMALY WAKE-UP. The sentinel (lake/sentinel.py) flagged these just now; handle them before the usual cycle: $wake

Follow 'When the sentinel wakes you' in ceo/MISSION.md, then the cycle below. A critical anomaly interrupts a running
cycle, so your last cycle may have stopped mid-task: check what it left half done.

$prompt"
  fi
  args=(-p "$prompt" --model claude-fable-5-2 --append-system-prompt-file "$REPO/ceo/MISSION.md"
        --allowedTools "Read,Glob,Grep,Write,Edit,Bash(uv run:*),Bash(curl:*),Bash(git pull:*),Bash(git -C:*),Bash(git log:*),Bash(git status:*),Bash(gh pr list:*),Bash(gh pr view:*),Bash(gh workflow run:*),Bash(gh run list:*),Bash(gh run view:*),Bash(ls:*),Bash(cat:*),Bash(tail:*),Bash(jq:*),$MCP_FREE"
        --mcp-config "$CEO_MCP_CONFIG" --strict-mcp-config --add-dir /data/ceo
        --max-turns "$MAX_TURNS" --output-format stream-json --verbose)
  # Continue the same conversation each cycle (long horizon); start fresh only if there is none yet.
  if [ $first -eq 0 ] || ls "$HOME/.claude/projects" >/dev/null 2>&1; then args+=(--continue); fi
  echo "$(date -u +%FT%TZ) cycle start -> $log"
  wake=""
  ( cd "$REPO" && exec timeout "${CEO_CYCLE_TIMEOUT:-3000}" claude "${args[@]}" ) > "$log" 2>&1 &
  pid=$!
  started=$(date +%s)
  # A NEW critical anomaly (e.g. the evacuation guard fired) interrupts the running cycle, even one that is handling
  # another anomaly: the conversation continues at once with the anomaly first. High ones wait for the cycle to end.
  while kill -0 "$pid" 2>/dev/null; do
    sleep 10
    [ $(( $(date +%s) - started )) -lt "${CEO_PREEMPT_MIN_S:-60}" ] && continue
    w=$(curl -s -m 20 -X POST "${LAKE_PUBLIC_URL}/v1/ceo/wake" -H "X-API-Key: ${LAKE_INTERNAL_KEY}" \
        -d '{"min_severity": "critical"}' 2>/dev/null | jq -c '.wake // [] | select(length > 0)' 2>/dev/null)
    if [ -n "$w" ]; then          # marked as delivered by the server: never drop it, even if the cycle just ended
      wake="$w"; echo "$(date -u +%FT%TZ) cycle interrupted by a critical anomaly: $(echo "$w" | cut -c1-300)"
      kill -TERM "$pid" 2>/dev/null; break
    fi
  done
  wait "$pid"; rc=$?
  echo "$(date -u +%FT%TZ) cycle end rc=$rc $(tail -c 400 "$log" | tr '\n' ' ')"
  first=0
  [ -n "$wake" ] && continue      # interrupted: start the wake-up cycle now
  # Sleep until the next cycle, but check every 30 s whether the sentinel wants the CEO now.
  waited=0
  while [ "$waited" -lt "$CYCLE" ]; do
    w=$(curl -s -m 20 -X POST "${LAKE_PUBLIC_URL}/v1/ceo/wake" -H "X-API-Key: ${LAKE_INTERNAL_KEY}" 2>/dev/null \
        | jq -c '.wake // [] | select(length > 0)' 2>/dev/null)
    if [ -n "$w" ]; then wake="$w"; echo "$(date -u +%FT%TZ) woken by sentinel: $(echo "$w" | cut -c1-300)"; break; fi
    sleep 30; waited=$((waited + 30))
  done
done
