# Live mission view

A read-only page for following the company during the match. It never sends actions and reads no credentials.

## Run it

```sh
python3 serve_live.py
```

Open `http://127.0.0.1:8787/`. To let teammates on the same network watch, run `python3 serve_live.py --host 0.0.0.0` and share the host machine's address with port 8787. Only the page and its status feed are served. Nothing else in the folder is reachable. Do not use a general-purpose file server from the repository root, because it would expose local files.

The page is [deploy/live-template.html](../deploy/live-template.html). Opening it straight from disk shows built-in sample data, clearly labelled, and a status file can be loaded by hand from the banner.

The signed-in Azure copy is built from the same page. Its feed is relayed from this local server by `deploy/publish_snapshot.py`, so the Azure view goes stale if this server stops.

## Where the numbers come from

The server builds the status feed on each request from files under `data/`, which Git ignores. Every input is optional.

| Input | Shown as |
| --- | --- |
| Recorder database, opened read-only | Cash, debt, fleet, events and receipts |
| Latest state and leaderboard snapshots | Company name, vehicle types, rank |
| Public leaderboard and market prices, fetched without credentials | Net value, rank, sector prices |
| `data/decisions.jsonl` | Strategy decisions with their reasons |
| `data/actions.jsonl` | Actions matched to receipts |
| `data/controller.json` | Controller state, cash floor and credit limit |
| `data/durable_usage.jsonl` | Durable MCP call count, latency and error rate |
| `data/durable_recon.json` | Rank, gap to the next team, open RFPs and rival listing prices |

Pass `--offline` to skip the public fetches.

## What the controller should write

Append one JSON object per line. Lines that share an `id` are merged, so the controller can add the receipt later.

```json
{"tick": 1224, "title": "Buy a relay payload", "reason": "Why this was the best move now.", "confidence": "high", "action_ids": ["act-001"]}
```

```json
{"id": "act-001", "tick_sent": 1224, "type": "buy_module", "summary": "Relay payload", "cost_usd": 1500000, "status": "queued"}
{"id": "act-001", "status": "confirmed", "receipt": {"tick": 1225, "ok": true, "summary": "Module created"}}
```

`data/controller.json` holds `{"state": "running", "cash_floor_usd": 2000000, "credit_limit_usd": 0}`. Status is one of `queued`, `confirmed` or `failed`. The values above are synthetic. [live-status.sample.json](../live-status.sample.json) shows the full feed shape the page accepts.
