#!/bin/zsh
# Run one live-order script with the right settings: ops/tools/live.sh ops/tools/probe.py fly 40 ...
# Needs ../.env (game token) and ../data/ground_segment.db (written by the recorder). This spends match cash.
cd "${0:A:h}/../.."
set -a; . ../.env; set +a
export DB_PATH=$PWD/../data/ground_segment.db ACT_LOCK=$PWD/../data/act.lock SP_LIVE=1 LEDGER_AGENT=${LEDGER_AGENT:-ken-scout}
exec uv run python -u "$@"
