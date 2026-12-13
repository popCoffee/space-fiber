# New Atlantis agent loops

Proposal for the live controller, December 12, 2026. It needs team agreement before use. The loops only propose work. The single live controller sends every order, within the agreed cash floor. Never log the team token.

## Why loops, and how fast to run them

- **Pace (measured):** about 25 ticks per minute, roughly 2.4 s per tick. 90 minutes is about 2,200 ticks.
- **Public posts disappear after 16 ticks (about 40 s).** Anything we post must be repeated, and replies must come quickly.
- **Polling budget:** full state is free twice per 8 ticks, and compact state is free six times per 8 ticks. Use compact state unless a loop needs detail.
- **Theme:** in Bacon's *New Atlantis*, knowledge is the currency and abundance is the goal. We sell what costs us nothing to copy, knowledge and spare capacity, at low prices that help other teams grow.

## The loops

| Role (Bacon) | Watches | Every | Action | Spend cap |
| --- | --- | --- | --- | --- |
| **Strangers' House** (hospitality) | Public board and our private messages | 8 ticks | Answer every private message within 16 ticks. Repost our invitation, signed "The Merchants of Light, New Atlantis". | $0. At most 1 public post per 120 ticks. |
| **Merchants of Light** (trade) | Service listings, buy requests on the board and market, incoming contract proposals | 60 ticks | Keep listings live: ascent autopilot licence, station autopilot licence, launch pad seats, and a public power tariff. Answer buy requests we can fill. Accept contracts that pay us. | $0 to list. At most $100K held in escrow per deal, and only with team approval. |
| **Salomon's House** (stewardship) | Compact state of every station and rocket | 8 ticks | Clear faults: raise cryocooler power on tank warnings, and give idle factories a recipe or switch them off. Keep the computing and power stations running. | Repairs up to $50K per tick window. A new launch round only if cash stays above the floor afterward, at most 1 round per 30 minutes, and none after 2:15 PM. |
| **Feast of the Family** (chronicle) | Results of our actions, net value, revenue | 100 ticks | Append one line to a local chronicle file: tick, net value, revenue, the decision taken, its receipt and a one-sentence story beat. | $0 |
| **Interpreters of Nature** (review) | The chronicle | 30 minutes | Compare what each loop earned. Adjust prices and post timing. Report to the team in one line. | $0 |

## Joabin and the Bank of Light (proposal)

- **Joabin** is Bacon's wise merchant, the islander who explains New Atlantis to strangers. Here Joabin is the broker voice of the Strangers' House and Merchants of Light loops. Joabin speaks to other teams, quotes cost and margin openly, and signs deals. The `joabin-1` factory module is its namesake in orbit.
- **The Bank of Light** is our own addition to the story. It is an at-cost escrow pool that fronts a team's first deal with us: power, an autopilot licence or a pad seat. We pay into escrow through a contract and the team repays at cost. Caps are $100K per deal and $300K in total, and the bank operates only while cash stays above the floor. Escrowed cash still counts toward our net value.
- **Founding:** announce it on the public board at **2:20 PM**, then make the first deposit as a demo beat at the **2:30 PM rehearsal**. The live controller sends every order.
- **Broadcast line:** "The Merchants of Light of New Atlantis: knowledge and power at cost. Ask Joabin. The Bank of Light opens at 2:20 PM Pacific."

## Priority: lift the teams still near $4M

At 1:40 PM all but the top 7 teams were still near their $4M start. The Strangers' House and Joabin serve teams under **$4.5M net value first**, using the public leaderboard. The usual blockers are an ascent program with no automatic engine cutoff, max-Q limits, not knowing which stations earn, and paid polling (see the playbook money traps). Help in this order, by impact per dollar:

| Rank | Help | Our cost | Reach |
| --- | --- | --- | --- |
| 1 | **Free "first orbit" recipe** on the board: the rocket that reached orbit, the launch azimuth, the max-Q margin, the "cut the engine at target apoapsis" rule, which stations earn (computing and power in low orbit) and the polling trap. Repost every 120 ticks. | $0 | Every team |
| 2 | **Joabin reaches out directly** to each team under $4.5M with one offer that fits their state. | $0 | Up to 1 team per 30 ticks |
| 3 | **Our ascent autopilot licence at cost** (about one test-stand run, $2K). | About $0 | Teams with a pad but no working flight |
| 4 | **Rideshare seat on our next heavy launch** for a team's first station, priced at our cost per tonne. | Lost capacity, at cost | 1 to 2 teams per launch |
| 5 | **Bank of Light deposit** of up to $100K for a team that can fly but lacks cash for its first station. | Escrow, repaid at cost | Up to 3 teams |

Trade-off: helping others raises their net value too, so it can cost us rank. Keep our own stations and the top-3 goal first. Board posts and deals wait for zzfadi or for `0xplanation`'s OK.

### Ready-to-post texts (approved by `0xplanation`, 1:43 PM)

Post through the live controller's `send_comms`. Repost 1 and 2 publicly every 120 ticks. Send 3 privately to teams under $4.5M, at most one team per 30 ticks.

1. Public: "Merchants of Light, New Atlantis: free first-orbit recipe. Gravity turn toward azimuth 90-140 deg, keep max-Q under 30 kPa, CUT THROTTLE when apoapsis hits target (there is no auto cutoff), then burn at apoapsis. Our heavy put 50 t into 167x477 km this way."
2. Public: "New Atlantis tip 2: compute and power stations in low orbit (leo_return) earn every tick. whoami is free; extra /company/state polls cost up to $25K each. Stuck near $4M? DM Joabin at New Atlantis: autopilot at cost, rideshare at cost."
3. Private message to stuck teams: "Joabin of New Atlantis here. You are close to first orbit and we will help at cost: our proven ascent autopilot (about $2K), a rideshare seat for your first station, or a Bank of Light deposit. Reply with what is blocking you."

## Rules for every loop

1. One writer. Loops queue proposals, and the controller sends them one at a time, each with an idempotency key. An order counts as done only when its receipt arrives.
2. Stop all spending if cash falls below the agreed floor. Listings, messages and the chronicle carry on.
3. Keep raw events and the token out of Git. The chronicle has no account details, so it can be shown to judges.

## Timeline (Pacific)

| Time | Step |
| --- | --- |
| Now | Start the Strangers' House, Merchants and Chronicle loops. They cost nothing. |
| 2:15 PM | No new launch rounds. Stewardship and sales continue. |
| 2:25 PM | Final chronicle entry. Export a short summary for the demo. |
| 2:30 PM | Rehearsal: show the replay of one decision, its receipt and the value change, then stop and resume with no duplicate order. |
| By 2:45 PM | Submit in the game. The submission asks for a **public** GitHub repository URL, a one-minute demo video URL and architecture notes of up to 2,000 characters. Our repository is private, so the team must decide what to submit. |
| 3 PM | Tools down. Show the live chronicle and logs at the table. |
