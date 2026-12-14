#!/usr/bin/env bash
# Entry point 1 Azure Container Apps Job execution: a fresh container that runs one throwaway agent task
# (queued by agents/spawn.py on the shared file share) and exits. Restarting the CEO does not touch it.
set -uo pipefail
export HOME=/work/home
mkdir -p "$HOME" /work/wt
git config --global user.name "space-fiber-agent"
git config --global user.email "agent@space-fiber.invalid"
git config --global credential.helper '!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'
CLONE_ROOT="${CEO_CLONE_ROOT:-/work/repo}"
REPO="${CEO_REPO:-$CLONE_ROOT/agent-system}"
git clone -q "https://github.com/${CEO_GITHUB_REPO}.git" "$CLONE_ROOT" && cd "$REPO" && uv sync -q --group dev
export CEO_MCP_CONFIG="$HOME/mcp.json"
jq -n --arg url "${SPACERACE_API_URL}/mcp" --arg auth "Bearer ${SPACERACE_API_TOKEN}" \
  '{mcpServers: {spacerace: {type: "http", url: $url, headers: {Authorization: $auth}}}}' > "$CEO_MCP_CONFIG"
chmod 600 "$CEO_MCP_CONFIG"
exec uv run python -m agents.spawn --run-next
