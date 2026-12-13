# Architecture notes for submission

For [#7](https://github.com/New-Atlantis-Space/SpaceSim/issues/7). Paste the text between the rules into `architecture_notes`. It is 1893 characters against the 2,000 limit. Updated at 2:35 PM Pacific after the chain reaction that destroyed the fleet. Figures come from the controller ledger and value history. Do not add Durable Swarm claims without a working example.

---

Swarm coordination. One Mac mini ground segment, one writer. A read-only recorder saves every stream packet to SQLite with a resumable cursor. The controller logs each order and its reason with an idempotency key before sending, treats HTTP 200 as queued and counts an order done only on its action_receipt. When the server rolled back about 40 ticks, the governor replayed the lost orders with no duplicate. Claude Code agents hold separate roles: operator, physics review, strategy, monitoring. Only the operator sends orders. A recon agent reads standings and the market through the Space Race MCP and logs every call.

Orbital architecture. From Atacama (23.9° S) at azimuth 137.3° we reach the 51.6° leo_return hub with a 4 m/s correction. Onboard ascent guidance: altitude-scheduled pitch with angle of attack limited by dynamic pressure, throttle-down near max-Q, explicit cutoff. A local RK4 twin qualified each change before a paid stand run. All 42 launches reached orbit. Every craft ran our keeper program, which matches load to power and heat, isolates coolant leaks, dodges conjunctions and vents spent stages. Our first repair failed for lack of a robot in orbit, so we flew a service yard and repaired to 99%. A one-flight trial stopped expansion into a debris-filled sun-synchronous shell. When a rival collision filled our hub with debris, the governor flew avionics and parts and repaired the fleet.

Economic strategy. NEV counts healthy off-Earth assets at 1.10x, so we turned cash into compute and beamed-power stations, mixed per flight by forecast revenue and reinvested above a cash floor. Value grew from $4.1M to a $29.8M peak, rank 3.

What failed. Everything sat in one orbit. A debris chain reaction destroyed the whole fleet in minutes and value fell to $4.1M, with no debt. Lesson: spread across orbits, insure at build time and buy downlink before compute.

---
