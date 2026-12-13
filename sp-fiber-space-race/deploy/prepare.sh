#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist
if [[ -n $(ls -A dist) ]]; then echo "Expected an empty dist directory" >&2; exit 1; fi
jq -e '.routes[-1] == {"route":"/*","allowedRoles":["planner"]} and (.routes | length == 3) and .routes[1] == {"route":"/api/*","allowedRoles":["planner"]} and .routes[0].statusCode == 404' deploy/staticwebapp.config.json >/dev/null
cp dashboard.html dist/index.html
cp deploy/staticwebapp.config.json dist/
python3 deploy/build_live.py
