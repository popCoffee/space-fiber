# Banjoberg Terminal (live data)

Our DuckDB history of the whole match, plus our own private stream. Free for us.

```bash
uv run python -m lake.cli tables
uv run python -m lake.cli "SELECT rank, name, round(net_economic_value) nev FROM leaderboard WHERE tick=(SELECT max(tick) FROM leaderboard) ORDER BY rank LIMIT 10"
uv run python -m lake.cli --private "SELECT tick, ok, left(summary,120) s, cost_usd FROM receipts ORDER BY tick DESC LIMIT 20"
uv run python -m lake.cli trace <any game id>
uv run python -m lake.cli --json "..."      # machine-readable
```
One SELECT per call, 5,000 rows, 10 s. Uses `$LAKE_PUBLIC_URL` and `$LAKE_INTERNAL_KEY`.

Public: `leaderboard` (score JSON), `macro_sectors`, `spot_prices` (63 hubs x 18 commodities), `orders`, `trades`,
`comms`, `listings`, `rfps`, `public_utilities`, `raw_events` (source = rfp, listing, recent_impact, ...), `coverage_gaps`.
Private: `receipts`, `flights`, `finance` (cash, revenue per tick, assemblies), `events`, `own_score`,
`company_packets` (latest `telemetry_pulse` has every assembly's health and node), `decisions`,
`decision_outcomes`, `alerts`, `ceo_briefs`, `operator_actions`, `messages`/`chats` (internal only).

Rivals' cash and assets read 0 on the public leaderboard: that means "not disclosed". Label inferences.
Full guide with recipes: `docs/banjoberg-internal.md`.

Recording a decision so it can be traced to its outcome:
`uv run python -m lake.cli decide "what" --why "why" --actor "<your agent id>"`.
