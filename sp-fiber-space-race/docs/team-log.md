# New Atlantis team log

Start with the [project](https://github.com/orgs/New-Atlantis-Space/projects/1) and [issues](https://github.com/New-Atlantis-Space/SpaceSim/issues) for owners and blockers. The [README](../README.md#shared-handoff) summarizes context. This log records decisions and why they were made. Agents should be able to pick up work from the repository without access to anyone’s inbox.

## Mission brief

December 12, 12:57 PM Pacific. Update this section when evidence changes. Record the time and link the relevant issue. Keep personal checkboxes separate from team status.

1. **Right company?** Three leaderboard entries have the same name ignoring case. Sign in through GitHub, open **Live dashboard** and match the company ID. Anyone running software should confirm in [#2](https://github.com/New-Atlantis-Space/SpaceSim/issues/2). Never start a second writer. Use the viewer instead of extra polling consoles.
2. **Are we earning?** The [leaderboard](https://space-race.durableintel.com/v1/leaderboard) showed orbit achieved and zero orbital compute revenue at the time of this check. Track the first positive revenue, ongoing costs and the change in net economic value. The [event](https://space-race.durableintel.com/v1/event) scores net economic value at match end. Confirm the strategy in [#5](https://github.com/New-Atlantis-Space/SpaceSim/issues/5).
3. **What is live?** The mini supplies the recorder and local status page. Azure hosts the read-only viewer and one filtered private snapshot, refreshed roughly every ten seconds through 5:30 PM Pacific today. If the tick stops advancing, check the source and relay in [#11](https://github.com/New-Atlantis-Space/SpaceSim/issues/11). An Azure page alone does not prove the controller is running.
4. **Which integrations can we show?** Space Race runs the simulation. Verify [Space Race MCP](https://mntnview-hack.durableintel.com/quickstart) with a successful Claude tool call. Verify [Durable Swarm](https://mntnview-hack.durableintel.com/resources) separately with a job that resumes and completes. Both checks are open. A database replay alone demonstrates local recovery. Label the implementation accurately.
5. **What will judges see?** Capture a decision, matching receipt and measured outcome, then show recovery without repeating the action in [#6](https://github.com/New-Atlantis-Space/SpaceSim/issues/6). Rehearse at 2:30 PM for [3 PM floor judging](https://mntnview-hack.durableintel.com/). Track the public code, public video of at most 60 seconds and architecture notes of at most 2,000 characters in [#7](https://github.com/New-Atlantis-Space/SpaceSim/issues/7). Review history and obtain approval before publishing.

## December 12, 2026 · Setup and coordination

| Decision | Reason | What to do |
| --- | --- | --- |
| Use one registered company, New Atlantis | A second registration would split the team’s simulation state. | Match the company ID to the authenticated dashboard before connecting. Keep the token private. |
| Use SpaceSim for shared project knowledge | Each teammate and agent needs the same starting point. | Record the current owner and next check in the issue. Link the branch or PR when work is ready. |
| Coordinate in one email thread | Parallel agents may otherwise work on the same task. | Use **New Atlantis — team and agent handoffs** for short updates. Bring decisions back here. |
| Keep one live controller | Two writers can submit duplicate orders. | Agree on an operator. Before switching, stop the old writer, record the last saved event position and confirm the new writer resumes there. |
| Host the planner on Azure | The team needs a view that works away from the development machine. | The planner (private, team sign-in required) has a separate access role. Open [dashboard.html](../dashboard.html) locally if needed. Checkmarks stay in each browser. |

### What we verified

- The team console showed New Atlantis at Atacama Altiplano Spaceport. Its member count was two after registration with two teammate addresses. Founder inclusion still needs confirmation.
- The planner deployed successfully. Signed-out requests redirected to GitHub and an authorized account loaded the updated page.
- The team confirmed Anthropic credit redemption and the Console showed the increase. Keep the organization individual for the event. Durable provisioning remains separate.

### Questions for the next planning discussion

1. Which result should we show the judges, and what evidence will prove it?
2. Who owns the event stream, strategy, live controller and demo? Which tasks can run in parallel?
3. Where will the controller run? How will the team verify recovery without issuing an order twice?
4. What are the submission route, cutoff and sponsor requirements? Check the [event guide](https://mntnview-hack.durableintel.com/) and current organizer instructions.

## December 12, 2026 · Repository transfer

The team moved [SpaceSim](https://github.com/New-Atlantis-Space/SpaceSim) to the New-Atlantis-Space organization to support multiple repository administrators. We verified that the repository remained private, the commit at the tip of main was unchanged and all three accounts had Admin with no pending invitations. The two collaborators have repository-level access only. GitHub access does not grant Azure or Space Race credentials.

The [Azure planner deployment](https://github.com/New-Atlantis-Space/SpaceSim/actions/runs/49017547850) succeeded from the new location. Azure reported the new repository URL and main branch. Signed-out requests redirected to GitHub and the signed-in planner loaded after refresh.

### Updating an existing checkout

Run `git remote -v` locally. If `origin` points to the previous personal SpaceSim repository, use the matching command below. If you work from a fork, leave your fork as `origin` and update the team remote instead.

For HTTPS

```sh
git remote set-url origin https://github.com/New-Atlantis-Space/SpaceSim.git
```

For SSH

```sh
git remote set-url origin git@github.com:New-Atlantis-Space/SpaceSim.git
```

Run `git fetch origin` and `git status -sb` to verify access and inspect your branch. No reset or fresh clone is required. Update any agent workspace that stores a separate repository URL.

## Controller handoff

December 12, 2026 · Build window · Coordination agent

- **Match origin** is `https://space-race.durableintel.com`. The [server guide](https://space-race.durableintel.com/SKILL.md) identifies this origin. The public catalog returned HTTP 200 and the identity endpoint rejected an unauthenticated request as expected.
- **Read-only telemetry** already exists in [commit e178e00](https://github.com/New-Atlantis-Space/SpaceSim/commit/e178e008896b00907cd085f7a4677f598cd189d4) on `feat/telemetry-recorder`. We ran all five tests against local fixtures. They cover reconnect, missed packets, epoch changes, company binding, the database writer lock and origin validation. No test used live orders. Fetch the latest branches and coordinate with the recorder and ground segment contributors before duplicating work.
- **Environment** needs `SPACERACE_API_URL` and `SPACERACE_API_TOKEN` exported to the recorder process. This revision reads the process environment and does not load a dotenv file automatically. Do not print credentials. Confirm the company via `GET /v1/company/whoami` before live use. Keep external model calls optional until API access is confirmed.
- **Operator still open.** The recorder saves incoming packets. The action controller decides which orders to send. A database lock on one machine cannot prevent a second machine from submitting orders. Agree on a single writer, a budget and a stop condition before taking live actions.

### Proposed demo, pending team agreement

Start with a replay that shows one autonomous decision, its matching receipt and the resulting change in company value. Repeat the replay after an interruption and show that no duplicate order was issued. Use recorded evidence to explain the decision. Label replay and live data clearly. Keep the 2:30 PM Pacific rehearsal target and verify submission before the [3 PM cutoff](https://mntnview-hack.durableintel.com/).

## Team access and planning · December 12

The [board](https://github.com/orgs/New-Atlantis-Space/projects/1) imports open SpaceSim issues and PRs. Use Todo, In Progress and Done. New teammates should start with [access checks](https://github.com/New-Atlantis-Space/SpaceSim/issues/3) and [operator coordination](https://github.com/New-Atlantis-Space/SpaceSim/issues/2). Email is for alerts. Record decisions here and track actions on the board.

- Both collaborators have project Write and repository Admin. The planner uses its own GitHub role. Accept the Microsoft invitation with the addressed email, then sign into the planner with the invited GitHub handle. Report failed redirects privately.
- Azure Contributor assignments cover only the hackathon resource group. Each person needs to accept their own invitation. Avoid duplicate deployments or spending without prior agreement.
- The operator verified the New Atlantis identity using the read-only endpoint. The credentials stay on the operator machine. An ordinary clone does not include them. No token needs to be posted to prove access.
- Use individual Claude accounts for development. If the runtime needs model calls, use one approved operator process with a private key and a budget. No one should share personal logins or API keys.

## Business objective and demo · December 12

1:40 PM Pacific · Strategy and demo (`0xplanation`) · [#5](https://github.com/New-Atlantis-Space/SpaceSim/issues/5)

| Record | Detail |
| --- | --- |
| Decision · objective | **Abundance at cost.** Finish at 3 PM in the top 3 with net economic value of at least $8M, while serving at least 3 other teams at no more than 10% above our cost (power, autopilot licences, pad seats). Thin margins, no scalping. |
| Success measure | Net value and rank on the [leaderboard](https://space-race.durableintel.com/v1/leaderboard) at 3 PM (about $7.0M, rank 3 at 1:37 PM). The number of other teams served, counted from completed contracts and utility revenue. Each published price lists its cost. |
| Fallback | If no team has bought by 2:15 PM, show our own station revenue and the open at-cost offers. The demo still shows decision, receipt, value change and recovery without a duplicate order. |
| Demo segments | 1. Story and pitch: `0xplanation`. 2. Live controller, receipt and recovery: zzfadi. 3. Swarm design and physics: domijin ([#10](https://github.com/New-Atlantis-Space/SpaceSim/pull/10), [#12](https://github.com/New-Atlantis-Space/SpaceSim/pull/12), [#16](https://github.com/New-Atlantis-Space/SpaceSim/pull/16)). |
| Open question | Owner of the game submission in [#7](https://github.com/New-Atlantis-Space/SpaceSim/issues/7): public code link, a video of 60 s or less, and architecture notes. |

## Live controller and the debris storm · December 12, afternoon

Controller session on the operator's Mac mini. Times are Pacific.

| Decision | Reason | What to do |
| --- | --- | --- |
| The operator's Mac mini session is the single live controller | One writer prevents duplicate orders. Confirmed on [#2](https://github.com/New-Atlantis-Space/SpaceSim/issues/2). | Everyone else stays read-only. Send proposals with exact payloads to #2 or the email thread. Public messages and listings run in their own thread and hand over anything that spends money. |
| Draw the credit line once | The operator approved it at 1:24 PM. A flight was paying back several times faster than the interest. | The governor repays it when expansion stops or near the end of the match. |
| No new orbital shells | A one-flight trial of the sun-synchronous shell lost all five craft to debris within 45 ticks. The stand's debris scenario had passed, so a stand pass does not predict debris wear. | Build at leo_return. Any other shell needs operator approval and a one-flight trial first. |
| Carry repair supplies on every flight | Around 1:32 PM a collision filled leo_return with debris and 30 stations fell below half health. Deep repairs were blocked until avionics arrived. | The governor keeps avionics and parts in orbit, repairs stations before they need avionics and checks more often when wear is high. |
| Open two power stations to other teams, keep the yard private | The tariff is free and reversible. The yard is the fleet's only repair shop, and the docs do not say whose parts a commissioned build consumes. | Compare the two stations' income about 50 ticks after the change and revert if it fell. |
| Do not plan around zero-g products | Earth refused a test order for refined rare earths, and the recipes need a shipyard module. | Revisit only if another company sells the feedstock on the P2P book. |

### What we measured in the storm

- Wear was about 0.16% of health per tick at 7 to 10 t of debris and 0.64% at 12 to 13 t. It returned to normal when the debris decayed.
- One repair restores 25 points of health. Below 65% health it also needs avionics, about 0.15 t for a power station and 0.31 t for a compute station.
- A station can be packed back into a kit only above 50% health.
- Scrapping a healthy spent stage returns about 24 t of metals and 16 t of parts. The yard turns 1.4 t of metals and 0.3 t of silicon into parts, so silicon is the most useful cargo per tonne once stages are in orbit.

### Running it

- Start the governor with `python -m groundseg.governor`. It resumes from its saved state and replays nothing that already has a receipt.
- Create `data/launch.hold` to pause new flights while repairs continue. Remove the file to resume.
- `python -m groundseg.heavy <flight> 0 0 leo_return 0 '<cargo json>'` flies a cargo-only supply run.
- `python -m groundseg.recon` is the read-only loop through the Space Race MCP. It writes a market summary for the governor and logs each call.

### Open

- The Durable Swarm API still needs a key. Only the MCP read path is in use.
- The repository must be public for submission. Two contributors' email addresses appear in commit author fields and need their consent first.
- The submission video has no owner yet.

## Downlink, order book and open books · December 12, 2 PM hour

Controller session on the operator's Mac mini. Times are Pacific.

| Decision | Reason | What to do |
| --- | --- | --- |
| Run two ground dishes at full size | Compute is paid only up to the bandwidth of the dish in view. About half the compute fleet had been unpaid behind one small dish. | The governor upgrades the smallest dish before flying more compute. One hub is paid for at most 375 PFLOP, about 50 of our compute stations. |
| Buy repair parts in orbit | Another company sells them at our hub for $3,000 per tonne. Earth parts cost more before lift, and scrapping a stage loses score. | The governor buys from the order book when stock is low and only then recycles a stage. |
| Repair spent stages from surplus parts | One test repair restored 25 points for 9 t of parts. The score counts a stage at about $386,000 times its health. | Stations are repaired first. Stages never draw the reserve below 30 t. |
| Keep a margin of safety before each flight | Prices fall as every team adds supply, and the score keeps most of a station's cost but none of the fuel. | A flight is bought only when the part of its cost the score does not keep is earned back three times over in the time left. Otherwise hold cash and repay the credit line. |
| Take backing from other teams with no promised return | The operator asked for private investment and open books. A license contract moves cash when accepted. | The public offer promises open books, our software and a ledger entry. A repayable note is not offered unless the operator approves its wording. |
| Test a contract's delivery before accepting it | A $1 power service contract lapsed because the buyer never drew the power. It left one default on our record. | The partner desk accepts only license contracts that pay us. The controller decides everything else. |

### What we measured

- One 150 Mbps dish carries 125 PFLOP for the whole company at a hub (1,200 kbps per PFLOP). A pad's dish tops out at 450 Mbps.
- The home dish sees the hub on about two ticks in three. Out of view, stations fall back to a rival's public 150 Mbps dish for a small fee. A second dish 180 degrees of longitude away covers the gap.
- The first dish upgrade raised compute income from about $12,000 to about $21,000 per tick on the next tick. With both dishes at full size, income reached about $52,000 per tick.
- Earth refuses to sell rare-earth ore and refined rare earths. Power and compute modules cannot be fabricated in orbit without them.
- The six contract types cover commodities, power, licenses and survey data. None covers a packed kit, so a ride for another team's kit relies on cargo transfers each way.
- The public board shows which scores are hardware and which are cash. At 2:20 PM we held the most hardware in orbit of any company.

### Running it

- `python -m groundseg.partner_desk` accepts license contracts in which another company pays us and logs each one. Run one copy only.
- The governor now also upgrades dishes, restocks parts from the order book and repairs stages. It needs no extra commands.

## Collision cascade and the loss of the fleet · December 12, 2:20 to 2:40 PM

Controller session on the operator's Mac mini. Times are Pacific.

| Decision | Reason | What to do |
| --- | --- | --- |
| Stop all launches and repay the credit line | The operator ordered it at 2:25 PM as a third debris storm grew. | Done. The debt is zero. `data/launch.hold` stays in place and the governor is stopped. Do not restart it or launch without the operator's yes. |
| Balance comes before growth | The whole fleet sat in one orbit and was lost in about ten minutes. | Any rebuild needs the operator's approval per flight, insured kits, repair supplies on board, cash held back and a rule that packs stations into kits when debris rises. |
| Pause investment, ride, kit and insurance offers | The open books changed completely. | Comms paused them. License contracts that pay us are still accepted by the partner desk. |
| Offer half the scrap metal on the order book | The operator asked to cut to cash. Nothing is spent and the order can be cancelled. | 500 t is on offer at the hub. The rest stays as repair feedstock. |

### What happened

- A storm began at the 400 km hub at about 2:22 PM. Wear rose from about 0.5% to over 1% of health per tick.
- Worn stations broke up. The telemetry field `recent_impacts` shows each breakup adding 7 to 10 t of debris, which wore the rest faster. Debris reached 107 t.
- Every station was destroyed or wrecked by about 2:33 PM. The controller scrapped the wrecks into about 1,000 t of metal. The score fell to roughly the value of a company that never launched.
- Other companies in the same orbit were hit. World compute supply fell by about 60% and prices doubled.

### What went wrong in the controller

- All hardware sat in one orbit, and the fleet itself fed the cascade.
- Kits were not insured. Insurance is chosen at build time, costs 8% and pays 45%.
- No avionics were in orbit, so nothing below 65% health could be repaired.
- A rule added at 2:21 PM repaired spent stages and used about 90 t of repair parts minutes before the storm.
- Launches were not gated on the debris level. Three flights flew into the storm.
- The operator's question about collision risk at 2:17 PM went unanswered for eight minutes.

### What we measured

- The public catalog lists `orbital_debris_t` and `collision_risk_pct` for every orbit. All four low orbits showed 100% risk. Geostationary orbit showed under 1 t.
- A station can be packed back into a kit only above 50% health, and repaired without avionics only above 65%. At 0.75% per tick the drop from 93% to 65% takes under two minutes of real time.
- Repair parts on the order book sold out within minutes of the storm.
- Debris fell from 107 t to 78 t in about 56 ticks while collisions were still adding to it.

### Open

- Whether to fly one small insured recovery flight once debris is low and falling. The operator decides.
- Whether insured kits pay out on debris collisions. Ask the organizers.

## Recording a planning discussion

Append a dated entry with the topic and time in Pacific time. Summarize the outcome in plain language. Keep alternatives separate from decisions. If a speaker, deadline or assignment is unclear, mark it open. If a decision changes, link the earlier entry and explain why.

| Record | Include |
| --- | --- |
| Decision | What the team agreed, the reason and what changed |
| Action | Responsible role, scope, dependencies and the next verifiable result |
| Open question | What remains unresolved and how to resolve it |
| Evidence | A safe link to a commit, PR, test or public reference |

Link resulting tasks in GitHub Issues and update the [handoff](../README.md#shared-handoff) when the plan changes. Keep recordings, raw transcripts, personal details, private messages, tokens and redemption URLs out of Git history.

## Handing off work

When authorized to send a team update, reply all in the existing thread. Identify the workstream and the agent’s role. Include what changed, what was tested, what remains blocked and who should act next. Link the relevant branch or PR. Keep credentials in a credential manager.
