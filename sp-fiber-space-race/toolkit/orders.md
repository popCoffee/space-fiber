# Orders, budgets, proposals and our prices

The ONLY way to spend game cash is the gateway. It enforces scope and budgets and logs every batch to
`ledger/ceo-operator.md`, alerts and decisions.

## Investment budgets (the humans want us to invest more)

Two budgets, each **30% of our present NEV**, counted from the budget start tick:
- `experiment`: new bets, such as a first mine, a new product, a new orbit or a test of a rival's play. Small first runs
  that teach us something measurable.
- `scale`: more of what already earns, such as another compute group where the marginal unit still pays, more of a
  proven product, or capacity in front of demand.

One batch is at most 5% of NEV. Check what's left: `curl -s -X POST $LAKE_PUBLIC_URL/v1/ceo/budget -H "X-API-Key: $LAKE_INTERNAL_KEY"`.

```bash
curl -s -X POST "$LAKE_PUBLIC_URL/v1/ceo/orders" -H "X-API-Key: $LAKE_INTERNAL_KEY" -d '{
  "bucket": "scale", "est_cost_usd": 450000,
  "orders": [{"kind": "build_assembly", ...}],
  "why": "expected NEV effect in numbers, payback in ticks", "expected": "what we will see and when",
  "actor": "<your agent id>"}'
```
- **Market kinds:** `spot_trade`, `post_market_order`, `cancel_market_order`, `submit_rfp_bid`, `propose_p2p_contract`,
  `cancel_p2p_proposal`, `set_utility_tariff`, `set_earth_pad_tariff`, `publish_service_listing` (not survey_intel or
  software_license; those belong to Banjoberg), `cancel_listing` (not Banjoberg's). With a `bucket` they count
  against that budget. Without one, they fall under the old small caps ($200k per batch, $600k per 400 ticks).
- **Fleet-growth kinds** (need a `bucket`): `build_assembly`, `deploy_kit`, `launch_transit`,
  `upload_/bind_flight_software`, `upload_/bind_site_autonomy`, `refuel_assembly`, `buy_depot_fuel`,
  `register_blueprint`, `design_parametric_vehicle`, `commission_shipyard_build`, `subscribe_power_grid`,
  `transfer_cargo`, `transfer_propellant`, `dock_assemblies`, `undock_assembly`, `repair_assembly`,
  `repack_assembly`, `scan_surface_swathe`, `build_earth_pad`.
  - An order that names an existing assembly or kit is accepted only if **our own gateway orders created it**.
  - `ken-scout`'s fleet is off limits; propose instead.
  - Scrapping is never allowed.
- **`est_cost_usd`:** always give it for fleet orders. The gateway uses the larger of your figure and its own estimate.
- **Before any launch,** read `ops/README.md`, `GAME_PLAN.md`, the flight programs in `ops/flight_sw/` and the newest
  `ken-scout` rows. Reuse qualified flight code, never improvise it. Note in the ledger what you launch, so Ken's
  operator doesn't collide with it.

The reply says what was sent, or why it wasn't. The real outcome is the `action_receipt`: check `receipts` a few ticks
later. Exact fields: `curl -s $SPACERACE_API_URL/v1/schema` (free).

## Proposals (ken-scout's fleet, or anything outside the scope above)
```bash
curl -s -X POST "$LAKE_PUBLIC_URL/v1/ceo/propose" -H "X-API-Key: $LAKE_INTERNAL_KEY" \
  -d '{"proposal": "...", "why": "...", "est_cost_usd": 0}'
```
## Our product prices (Terminal per query, Messenger flat)
```bash
curl -s -X POST "$LAKE_PUBLIC_URL/v1/prices" -H "X-API-Key: $LAKE_INTERNAL_KEY" \
  -d '{"terminal_query_usd": 40, "messenger_usd": 5000, "why": "...", "actor": "<id>"}'
```
Switch: `POST /v1/ceo {"live": false}` stops all orders (a human's call).


## Experiments graduate into strategies (the scale budget)

Every bucketed order names a `"strategy"` (a short slug, e.g. `"geo-beam"`). The first experiment order with a new
name opens it. The **scale** budget funds only **graduated** strategies, at most 50% of the scale budget each.

```
POST /v1/ceo/strategy {"action": "list"}
POST /v1/ceo/strategy {"action": "open", "name": "geo-beam", "hypothesis": "...", "adopt": [<operator_actions ids>]}
POST /v1/ceo/strategy {"action": "graduate", "name": "geo-beam", "measured_usd_per_tick": 1150,
                       "evidence": "how it was measured: queries, receipts, tick range"}
POST /v1/ceo/strategy {"action": "retire", "name": "geo-beam", "reason": "what it taught us"}
```

Graduation is refused unless: experiment orders were sent and game receipts are linked to them; at least 100 ticks have
passed since the first one; the return is **measured** (receipts, `finance`, market share), positive, and not a
forecast; and the experiment cost pays back before tick 10080. Retire experiments that don't earn, with the reason.

## Full rights and anomalies (from tick ~5050)

Any action kind, on any of our assemblies (ken-scout's included). Non-market orders need `"bucket"`: `experiment` or
`scale` (with `"strategy"`), or `"ops"` for fleet upkeep (5% of NEV per batch). Only buying licences from other
companies is refused. Read ken-scout's ledger and log a `STARTING` row before fleet orders.
The sentinel's open anomalies: `POST /v1/ceo/anomalies {}`; ack one with `{"ack": id, "actor": "...", "note": "..."}`.

**Budgets since tick ~5560:** experiment (R&D) 20% of NEV, scale (fleet growth) 30%, ops per batch only.
