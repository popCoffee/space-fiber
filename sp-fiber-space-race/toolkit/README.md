# Toolkit: shared knowledge for every agent the CEO spawns

The CEO does not keep standing subagents. For each task it spawns a throwaway Claude Code agent with
`agents/spawn.py`, hands it the task plus the toolkit files the task needs, and the agent is torn down when it
finishes. `rules.md` is always included. Add a file here when agents keep rediscovering the same thing.

| File | Covers |
|---|---|
| `rules.md` | Always loaded. Spending, secrets, other teams, the fleet owner |
| `terminal.md` | Banjoberg Terminal: SQL, tables, recipes, lineage |
| `forecasting.md` | `lake/forecast.py`: backtested forecasts and regressions |
| `orders.md` | The order gateway, allowed order kinds, caps, proposals, pricing our products |
| `game.md` | Space Race basics: NEV, ticks, nodes, the action reference, what costs money |
| `github.md` | Branches, worktrees, tests, pull requests |
| `swarm.md` | Who else is running (agents and humans), the ledger, how to report back |

Agents keep their session after they finish: the CEO may come back with `agents.spawn --ask <your id> "..."`. When it does,
answer from what you already know and only re-query what has changed.
