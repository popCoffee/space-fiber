# Space Race playbook: what the official docs and real astrodynamics tell us

**For every teammate and agent.** It collects what three research passes found on December 12, around 1 PM Pacific: the organizers' public docs and API, real-world references, and the event Discord. Sources are linked. Lines marked `djdj` are unverified and need a check before anyone relies on them. Search the repo for `djdj` to find them. For practice, open [space-race-learning.html](space-race-learning.html) in a browser and use its predict-then-reveal cards.

## The real axis

The leaderboard ranks **net economic value (NEV) at match end** and nothing else ([event API](https://space-race.durableintel.com/v1/event)). Floor judges pick six finalists at 3:00 PM from what they see running: cloud logs, local test runs, onboard flight code and decision traces ([resources](https://mntnview-hack.durableintel.com/resources)). Space knowledge earns points only where it prevents a cash leak, a failed flight or an unverifiable demo.

## Submission checklist (blocking)

The [event API](https://space-race.durableintel.com/v1/event) lists three asks, submitted via `POST /v1/company/submission`, the `submit_project` MCP tool or the console:

1. **A public GitHub repository** with our Claude Code setup, flight guidance programs and company code. SpaceSim is private today. Making it public is a team decision. Before that, check history for credentials, account balances and private links.
2. **A public video link**, 60 seconds maximum, walking through the swarm, tooling and a live run.
3. **Architecture notes**, up to 2,000 characters, covering swarm coordination, orbital architecture and economic strategy. [Swarm design](swarm-design.md) can be condensed for this.

`djdj` Discord has no posted submission link or judging rubric as of 12:54 PM. Confirm the route and the 3:00 PM cutoff with an organizer in person.

## How NEV is counted

NEV = liquid cash + escrowed cash + off-Earth infrastructure (×1.10 while active, ×0.05 when wrecked) + fleets, stowed kits, recovered boosters and extra Earth pads + conservative hub stockpiles − credit debt ([physics](https://mntnview-hack.durableintel.com/docs/physics), [SKILL.md](https://space-race.durableintel.com/SKILL.md)).

What follows from the formula:

- Spending cash on hardware that stays healthy off Earth can raise NEV, because active infrastructure counts at 1.10×. A crash turns it into 5%.
- Drawing credit costs a 2% fee plus 0.015% per tick, and the debt is subtracted.
- Open orders move cash into escrow. Escrowed cash still counts.

## Money traps

An idle company's cash stays flat. If cash falls, something is paying ([organizer post in #show-and-tell, 11:43 AM]).

| Trap | Cost | Do instead |
| --- | --- | --- |
| Polling `/v1/company/state` or telemetry beyond the free allowance | $150–$5,000 compact, $2,500–$25,000 full, per extra call | Read our own database fed by the stream. `GET /v1/company/whoami` is free. |
| DSN downlink | $180 per MB | Keep downlink small. |
| Test stands | $2,000 per flight run, $750 per autonomy run. Compile errors are free; runtime errors are charged. | Lint and simulate locally first. Never auto-retry a stand call. |
| Credit line | 2% fee, 0.015% per tick, subtracted from NEV | Draw only for a planned, verified purchase. |
| Liquid hydrogen storage | 0.0022 boil-off per tick | Store water ice. Electrolyse just before the burn. |
| Insurance | 8% premium, pays 45% on a destroyed vehicle | Decide per flight. A local simulation pass is cheaper insurance. |
| Selling non-export goods back to Earth | 0.50× haircut | Sell into the macro demands or to other teams. |

Our own leaderboard row shows our cost breakdown when requested with our token: `cash`, `credit_debt`, `escrowed_cash`, `dsn_downlink_cost`, `penalties`. `djdj` Our NEV fell by about 8% between 12:15 PM and 1 PM while orbit and first revenue arrived. Check that row to separate investment from leaks.

## Flying: the paved road

Use the organizers' cookbooks before designing anything ([cookbooks](https://mntnview-hack.durableintel.com/cookbooks)).

| Need | Cookbook |
| --- | --- |
| Never lose stream packets | stream-ingestor (our recorder follows it) |
| Ascent to low Earth orbit | local-rk4-hitl-pipeline: linter, local RK4 twin, explicit engine cutoff, then one paid stand run |
| Launch azimuth and transfer times | astrodynamics-workbench |
| Idempotent actions and the strategy loop | hybrid-swarm-architecture: key from `(mission_id, step_name, target_tick)` |
| Off-Earth sites staying alive | site-autonomy-fdir |
| Azure hosting | azure-deployment-runbook: one Container Apps replica with `/status` |

### Ascent rules a programmer can apply

- **Budget about 9.3–10 km/s** to orbit, including 1.0–1.5 km/s of gravity loss ([gravity loss](https://en.wikipedia.org/wiki/Gravity_loss)).
- **Write the flight as a state machine stored in `mem`:** vertical rise, small pitch kick toward the azimuth, gravity turn following the velocity vector, flatten above the atmosphere, **set throttle to 0 when apoapsis reaches the target**, coast, then burn at apoapsis to circularize ([gravity turn](https://en.wikipedia.org/wiki/Gravity_turn)). There is no automatic cutoff.
- **Respect max-Q.** Dynamic pressure q = ½ρv² peaks low in the atmosphere. Design for 52 kPa. The quickstart says 54 kPa for the Mk-I, and the physics manual and SKILL.md say 52 kPa.
- **Compute orbit elements from raw state:** a = −μ/(2ε) with ε = v²/2 − μ/r; apoapsis r_a = a(1 + e). Use the sim's μ and frame ([orbital state vectors](https://en.wikipedia.org/wiki/Orbital_state_vectors)).
- **Cut early.** At 0.5 s steps a threshold cutoff overshoots. Stop slightly before the target and trim.

### Where Atacama can reach

Inclination follows cos i = cos(latitude) × sin(azimuth). At latitude −23.863° the lowest inclination is **23.9°, at azimuth 90°**, which also gives the full eastward rotation boost of about 425 m/s ([launch azimuth](https://orbiterwiki.org/wiki/Launch_Azimuth)).

| Azimuth | Inclination |
| --- | --- |
| 40° | about 54° |
| 90° | 23.9° |
| 180° | 90° |
| 185° | about 95° |

An equatorial orbit needs a plane change of about 3.2 km/s in low Earth orbit, a third of the ascent budget. Plane changes are cheaper at high altitude ([inclination change](https://en.wikipedia.org/wiki/Orbital_inclination_change)). `djdj` Check whether the sim's `leo_equatorial` and sun-synchronous nodes demand an exact plane or accept a band.

## Which business first

Real-world priorities, to be checked against the sim's live prices:

- **Revenue without new hardware first.** Earth pad tariffs (rivals lease our pad), rideshare and software-licence contracts and market orders ([actions](https://mntnview-hack.durableintel.com/docs/actions)). All posted RFPs closed between ticks 310 and 900.
- **Orbital compute** is already earning for us. The sim pays a posted price, so judge it on price against hardware and power cost.
- **Propellant depots** are the real-world multiplier. Refuelling in orbit lets every launch carry payload instead of fuel ([propellant depots, IEEE 2011](https://sciences.ucf.edu/class/wp-content/uploads/sites/23/2017/02/Propellant-Depots-IEEE-2011.pdf)).
- **Lunar water** is medium-term and only with a buyer, such as our own depot.
- **Zero-g manufacturing** needs the orbital shipyard. It comes late.
- **Asteroid metals** are a real-world trap, because prices fall as supply arrives. `djdj` Check whether the sim's $105,000 rare-metals price moves with supply.
- **Beamed power** fails real-world cost studies ([NASA OTPS, 2024](https://www.nasa.gov/organizations/otps/space-based-solar-power-report)). In the sim only the posted $480 per MWh and the build cost matter.

## Where the official docs disagree

| Topic | Versions | Use |
| --- | --- | --- |
| Server history window | 16 ticks (/sim, /docs) vs 32 ticks (SKILL.md, event API) | The event API says 32. Save every packet anyway. |
| Tick length | 1 s (/sim) vs `tick_ms: 2500` (event API); 10,080 ticks per match | The event API. |
| Free telemetry allowance | three different figures | Do not poll. Use the stream and `whoami`. |
| Starting credit | inside the $4M vs on top of it | Irrelevant unless we draw credit. |
| Max-Q | 54 kPa vs 52 kPa | 52 kPa. |

`djdj` Unanswered on Discord: the meaning of `orbital_earth_return_discount = 0.18`, the Durable token and endpoint, and a working Claude credit link (two other teams also see "Invalid offer").

## How to use this knowledge

- **Physics review:** [today's flights](physics-review.md) confirm the ascent and show the loss came after arrival. Bind a keeper to every asset that stays in orbit.
- **Judging and pitch:** [lessons from space settlement competitions](settlement-competitions.md) map design-contest criteria and scenarios onto our demo.
- **Operator:** read the money traps and ascent rules before each paid action. Pick costs and limits from #2.
- **Strategy:** start from the NEV formula and the business order above. Record the chosen objective in #5.
- **Agents:** load this file, [swarm design](swarm-design.md) and SKILL.md as context. Read state from our database, never by polling.
- **Demo:** show receipts, not intentions. The recorder already holds action receipts and a flight playback from today's run.
- **When a `djdj` is answered:** replace it with the source and remove the marker in the same change.
