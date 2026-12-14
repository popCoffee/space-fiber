# Space Race basics

- 2.5 s per tick, match ends at tick 10080. NEV = cash + working assets + stock - debt; a wreck is worth about 5%.
- We are `co-36927`, home spaceport `earth_uchinoura`. Income is mostly orbital compute: price =
  620 / (1 + 0.65 x saturation), so adding supply lowers our own price.
- Orbits: `leo_return`, `leo_freeflyer` (debris is high), `sel1_sentinel`, `eml4_shipyard`, `llo_depot`, further out.
- Unserved markets so far: `rare_metals` and `zero_g_manufacturing` (supply 0). Needs mining/refining/return capability.
- Earth spot buys (`spot_trade`) price at ~1.07x mid plus impact and cannot be resold; only goods returned from
  space can be sold on Earth. P2P limit orders need the goods physically at the node.
- RFPs: sealed reverse auctions, 10% bond, ask 35-100% of the ceiling, before `bid_deadline_tick`.
- Free reads: `/v1/schema`, `/v1/catalog`, `/v1/leaderboard`, `/v1/rfps`, `/v1/p2p/listings`, `/v1/event`.
  Metered: `/v1/company/telemetry` and `/state` ($150 to $25,000 each). Never poll them.
- Full ICDs: `curl -s $SPACERACE_API_URL/SKILL.md`.

## The `spacerace` MCP server

You have the same game MCP server the team uses locally, limited to its free tools: `get_event_info`, `get_catalog`,
`get_flight_computer_spec`, `get_company_whoami`, `poll_company_stream`, `get_orderbook`, `get_rfps`,
`get_p2p_market`, `get_leaderboard`, `get_submission`. Its `submit_actions`, `get_company_telemetry` and
qualification tools are not available to you: orders go through the gateway (`toolkit/orders.md`).
