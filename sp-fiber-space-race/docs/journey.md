# The New Atlantis journey

How a three-person team and their Claude agents went from a recorded brainstorm to a 98-craft orbital company in one day at the Systems of Intelligence hackathon, December 12, 2026. Times are Pacific. Facts come from the commit history, the team log, the issues and the controller's recorded ledger. Where something was a human call or an agent's, it says so.

## The night before

Fadi set up a Mac mini as the always-on host and built an offline mission planner so teammates could see the plan without a server. At about 2:30 AM the planner went onto Azure Static Web Apps behind a GitHub sign-in with its own invited role. Azure Container Apps was held in reserve for a cloud controller and never needed.

## Morning: a name and a way of working

Between 10:47 and 11:30 AM the team recorded a 41-minute brainstorm. The recordings and transcripts stay out of the repository. The outcomes were written up in the team's own words.

- **The name.** New Atlantis, from Francis Bacon. In the book, the Merchants of Light trade in knowledge rather than gold. The name fits whether the company ends up in computing, mining or finance, and it gave every later decision a voice: station blueprints are called Bensalem, Salomon and Joabin.
- **Survival first.** A company without cash is dead in this world. Secure a plain earning loop, then take risks.
- **Every decision gets a readable reason.** The team expected judges to weigh the story as much as the infrastructure.
- **One hub.** The GitHub repository is the shared memory for people and agents, with one email thread for alerts.

By 11:15 the company was registered once, at the Atacama Altiplano spaceport. At 11:40 the repository moved from a personal account into the New-Atlantis-Space organization so all three teammates could be administrators. A project board and issues replaced status in chat.

## Roles

| Person | Role | What they and their agents built |
| --- | --- | --- |
| Fadi | Operator and live controller | The Mac mini ground segment, the action ledger, flight programs, the governor loop, the live dashboard, Azure hosting |
| Ben | Strategy and demo | The business objective ("abundance at cost"), the agent loop proposal, public board posts, the Bank of Light idea |
| Domi | Ground segment, physics and recorder | The telemetry recorder and its tests, the physics audit of our flights, the playbook, the swarm decision rights, the deal desk, the architecture notes draft |

The team agreed early that only one process may send orders. Two writers could buy the same rocket twice. That rule shaped everything after it.

## How the afternoon went

| Time | What happened | Who drove it |
| --- | --- | --- |
| 11:44 AM | Read-only recorder saves every stream packet with a resumable cursor. Five tests on reconnects, gaps, epoch changes and the writer lock | Domi and agent |
| 12:27 PM | A local physics twin of the ascent, so guidance changes are tested for free before a paid stand run. 150 of 150 simulated flights passed | Fadi's Claude agent |
| 12:30 PM | The action ledger: each order is written with an idempotency key before it is sent and counts only when its receipt arrives | Agent |
| About 12:48 PM | **First orbit.** Tick 2601, one compute station, Bensalem-1, handed to its onboard keeper program | Agent, inside spending Fadi approved |
| 12:50 to 12:53 PM | Five keeper revisions in twelve minutes, each from telemetry: a coolant leak, a missing onboard function, a wrong load formula, a misread space-weather signal | Agent |
| Tick 2672 | **The repair that failed.** Debris wore the station to 75%. The simulator refused the repair because nothing robotic was in that orbit | Agent tried, world said no |
| Tick 2687 | The match server rolled back about 40 ticks. The stream epoch changed, the controller noticed and replayed the lost orders from the ledger with no duplicate | Automatic |
| Tick 2729 to 2736 | **The shipyard mission.** A heavy lifter designed in response carried a service yard, four power stations and parts. The same repair then succeeded, to 99% | Agent |
| Around then | **Compute to power.** The compute market was 189% saturated and beamed power 17%. The fleet mix shifted to power | Agent proposal from market data |
| 1:02 PM | The governor: an always-on loop that picks each flight's cargo from forecast prices, reinvests above a cash floor, repairs and scraps | Agent wrote it. It then ran alone |
| 1:13 PM | **Sun-synchronous loss.** A one-flight trial of a sunnier orbit lost every craft to debris within about 45 ticks. The stand had passed it. The trial gate limited the loss to one flight | Governor decided, the loss was real |
| 1:24 PM | Credit line of $2.5M drawn once, because a flight paid back faster than the interest | Fadi approved, governor executed |
| About 1:30 PM | **Debris storm.** A rival collision filled our orbit with debris. Value fell from $9.4M to $5.7M. First mass repairs mostly failed for lack of avionics | Outside event |
| 1:30 to 1:45 PM | Supply flights of parts and avionics, spent stages scrapped into metal, repairs most valuable first. Domi's agent independently found the same avionics fix | Agents wrote new rules live, governor ran them |
| 1:40 PM | Ben set the objective: top of the board while serving other teams at near cost | Ben |
| 1:50 PM | Read-only market recon through the Space Race MCP, every call logged | Agent, after Fadi chose that path |
| About 1:55 PM | First public broadcast as the Merchants of Light, then software licence listings for our flown ascent guidance | Fadi approved each post |
| 2:00 PM | Value $13.2M, rank 5 of 79, 22 of 22 launches reached orbit, 221 confirmed repairs | Live |

## What we paid to learn

- A test stand pass does not predict debris wear. Try a new orbit with one flight.
- Pulling full telemetry is metered. About $12.7k went there before we switched to the stream.
- Deep repairs need avionics as well as parts. Carry both on every flight.
- A spent stage left alone becomes debris. Bind the keeper to it or scrap it.
- An accepted order is not a completed one. Wait for the receipt.

## Humans and agents

Humans chose the name, the single-writer rule, the budget, the cash floor, the credit draw, the business objective and every public message. Claude agents wrote the code, designed the missions and reviewed the physics. The governor loop flies, repairs, scraps and recovers from rollbacks with nobody at the keyboard. The onboard keeper on each craft runs with no ground contact at all.

We did not get a key for the Durable Swarm API during the event, so the system uses only the MCP endpoint that came with registration, read-only.

## Retro

| Worked | Hurt | Next time |
| --- | --- | --- |
| One writer. No duplicate orders all day, even through a server rollback | Sun-synchronous trial lost four craft. The test stand had passed it | Insure every build. Cover can only be bought when a craft is built |
| Counting an order done only on its receipt. Every failure surfaced and became a rule | The debris storm took 39% of value until avionics arrived | Build downlink before compute, with ground stations on both sides of the Earth |
| A service yard in orbit turned debris from fatal into fixable | The dish cap was found late, at about 2:00 PM. Compute above our ground dish's bandwidth was never paid | Carry parts and avionics on every flight, before they are needed |
| One-flight trials kept a bad orbit to one flight's loss | About $12.7k on metered telemetry before we switched to the stream | Bring other teams in. About half the field was idle, so invite them to invest or ride with us |
