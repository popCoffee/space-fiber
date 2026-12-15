

# space-fiber

> Project workspace for the Systems of-Intelligence (Space Race). Credentials, some match data and private links are excluded.

## Setup

1. Copy `.env.example` to `.env` and paste in the team token. The token is shared privately between teammates and **must never be committed**.
2. Load the environment variables into your shell:

```bash
set -a && . ./.env && set +a
```
3. Verify that the token works:

```bash
curl -fsSL -H "Authorization: Bearer \$SPACERACE_API_TOKEN" \
  "\$SPACERACE_API_URL/v1/company/whoami" | jq '{company_id, cash_usd, home_spaceport_id}'
```

## Azure Access for Agents

* See [`docs/azure-hack-rg.md`](docs/azure-hack-rg.md) for the services agents can create in `hack-rg`, the roles they hold, and which services remain blocked.
* Review [`AGENTS.md`](AGENTS.md) for agent operating rules.

## Company Overview

* **Company:**  (`co-....`)
* **Home Spaceport:** `earth_c...` (Spaceport C... — latitude `50.44°`, launch azimuth corridor `-20°` to `115°`)
* **Starting Cash:** `$4,000,000`
* **Hardware & Cost Reference:** See [`docs/starting-hardware.md`](docs/starting-hardware.md) for starting hardware, operational limits, and costs to avoid.

## Local Ascent Simulator (Quickstart Step 04)

`sim/ascent.py` is a local copy of the server's 0.5 s polar RK4 ascent engine, implemented from `spacerace-docs/PHYSICS_SPEC.md` (Section 4). It flies `flight_sw/ascent_v1.py`, our `step(telem, mem)` ascent controller for the **Starter Lifter Mk-I**.

* Runs completely offline and incurs zero match costs.
* Requires **Python 3.11+** with no external packages.


## How the Agent System Works

### Orchestration & Delegation

* **CEO Agent:** A long-running orchestrator that sets high-level strategy and delegates research or coding tasks to up to **four temporary agents** concurrently.
* **Isolated Coding:** Temporary coding agents can operate in separate **Git worktrees** to avoid branch conflicts.

### Specialist & Service Agents

* **Specialist Agents:** Handle ongoing domain workflows including operations, repairs, crisis monitoring, research, and development.
* **Data-Service Agent:** Collects match history and serves queries and listings.

### Infrastructure & Execution

* **Ground Services:** Gather live game updates.
* **Data Lake:** Stores and serves historical and telemetry data.
* **Mission Scripts:** Execute direct interactions with the game environment.
* **Live Execution Guard:** Many live-order tools require setting `SP_LIVE=1` to run against the live match.
* **Testing:** The repository includes a Python test suite, though no separate grader agent is included.

### Out of Scope / Unimplemented Design Ideas

The following concepts are **not implemented** in this codebase and remain future design ideas:

* The proposed seven-VP org chart
* A formal CFO $\Delta\text{NEV}$ scoring committee
* A five-second organization pulse loop
* Strict per-team data views


### agents 

- CEO agent: Sets high-level strategy, asks to investigate questions, and writes recommendations for ppl to review. It can delegate work to agents. (parallel)
- CEO operator: Runs a faster loop that can place certain market orders. Its live mode is controlled separately; it does not handle flight operations.
- Temporary agents: Take focused research or coding tasks. Coding agents can use separate Git worktrees to avoid overwriting one another’s changes.
- R&D agent: Researches possible builds or new business ideas, then writes proposals. It does not send game orders.
- Crisis agent: Watches fleet and financial signals and alerts the team when rules detect a problem.
- Repairs agent: Can send repair orders in live mode.
- Intern agent: Investigates capability gaps and warnings with low-cost next steps advice.
- Spaceberg/data-service agent: Runs the team’s data service, handles listings and messages, and answers data queries.
- Ground, lake, and mission tools: Collect data, store and serve it, and provide the software that connects plans to game actions.
#### hack
To stop its stations from wearing out, can exploit a game mechanic thats folding worn stations into flat-pack "kits" and immediately redeploying them at full health for free

-------------------------------------------------------------------------

**space-fiber** is the project repository. See the [team log](docs/team-log.md) for project decisions and handoffs.

Workspace for the [Systems of Intelligence hackathon](https://mntnview-hack.durableintel.com/). The organizers run the simulated world. build software that observes it, chooses a useful action, and verifies what happened.

**space-fiber is registered.** The team uses one [Space Race company](https://space-race.durableintel.com/#/console). Compare the company ID from the free `get_company_whoami` check with the signed-in live dashboard before connecting software. 

**Joining the work?** Use this repository's issue tracker for live status, owners, blockers and acceptance checks. Read the [team log](docs/team-log.md) for decisions, planning notes and handoffs.

Open the Azure control center (private, team sign-in required) using a GitHub account invited to the planner role. Repository access alone does not assign this role. For an offline copy, open [dashboard.html](dashboard.html) in a browser after cloning. It works offline without a server. Its checkmarks are personal to the browser and may disappear in private browsing. GitHub Issues hold current status. This README provides context. Collaborators and agents should also read [AGENTS.md](AGENTS.md).

## Working plan

- **Reuse the existing recorder.** See [the controller handoff](docs/team-log.md#controller-handoff) before starting another implementation. The offline tests passed. A live operator and spending limits still need agreement.
- **Start locally.** Use one machine to run the controller and save events. The presentation laptop can connect remotely. Test from an outside network first.
- **Use Azure for the planner.** Azure Static Web Apps hosts the checklist. Container Apps is available for a future controller with persistent storage. No simulation workload is deployed
- **Keep the first goal small.** Prove one useful decision with a matching result before adding more agents.
- **Separate responsibilities.** Fast, predictable software handles events and actions. Claude can evaluate longer-term choices. 

## December 12, 2026 

| When | Milestone | Evidence to record |
| --- | --- | --- |
| Before leaving | Test laptop access to the host over a phone hotspot, then pack ID, Luma QR, charger and laptop | Reconnected after leaving the home network |
| 9:30 AM check-in | Verify the roster, partner credits and Durable access 
| 10 AM kickoff | Check submission method, actual match clock, scoring and sponsor requirements 
| 10:30 AM build opens | Verify one company, start recording the stream
| First working milestone | Try one low-cost action and match its receipt 
| By lunch, if feasible | Pick one achievable business goal using the live rules 
| Afternoon | Demonstrate interruption and recovery 
| 2:30 PM rehearsal target | Prepare a short walkthrough 
| By 3 PM | Submit and verify receipt

The [event schedule](https://mntnview-hack.durableintel.com/) and organizer announcements take precedence

## Shared handoff

| Work | State | Next verification |
| --- | --- | --- |
| Local tools, Git and technical references | Checked on the preparation host | Recheck at the venue |
| Remote laptop connection | Open | Try a real off-network connection |
| Coordination · planner maintainer | Registration verified in the team console. Planner published. Group email thread started. | Check whether the two listed members exclude the founder. Confirm all three participants receive judging credit. |
| Planning · coordination agent | Shared notes live in [the team log](docs/team-log.md). Scope covers this handoff and the agent instructions. | Incorporate the next planning discussion. Flag uncertain assignments and record only agreed decisions. |
| Repository · coordination agent | Private transfer complete. All three teammates have repository Admin. | Check the remote on each existing clone before pushing. Azure planner access is separate. |
| Partner access | Anthropic credits received. The account stays individual. Both Azure Contributor assignments were verified at resource group scope. | Confirm individual access and runtime dependencies with the team. |
| Telemetry recorder · owner | Read-only recorder is running against the existing company and advancing its saved cursor. The saved sequence is contiguous since it started. Earlier history had expired and is recorded as one gap. Five offline tests pass. | Test stop, restart and resume. Do not start a second recorder against the same database. |
| Live controller · operator | Running since first orbit and confirmed as the single writer. The governor reinvests, repairs and logs a reason for each decision. See [the controller entry](docs/team-log.md#live-controller-and-the-debris-storm--december-12-afternoon). | Do not start a second writer. Coordinate proposals with the team. Before any restart, check that no flight runbook is mid-flight. |
| Strategy and demo · owner | Planning only: no live orders. The proposed replay demo still needs team agreement. | Agree on one measurable outcome and save a sanitized example before rehearsal. |


## Reference shelf

[Quickstart](https://mntnview-hack.durableintel.com/quickstart) · [Simulation](https://mntnview-hack.durableintel.com/sim) · [API and five manuals](https://mntnview-hack.durableintel.com/docs) · [Cookbooks](https://mntnview-hack.durableintel.com/cookbooks) ·

## Recording company telemetry

Use Python 3.12. The recorder verifies that the existing token identifies space-fiber, opens the company stream, and saves packets and their cursor in one SQLite transaction. It makes only telemetry requests. The database is bound to its match origin and company, and one process can write to it at a time.

```sh
uv venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
```

Set `SPACERACE_API_URL` to the match API origin from the organizers and load `SPACERACE_API_TOKEN` privately from the team credential manager. Once the team agrees on the operator, launch the first command. Use the second from another terminal to check the current cursor and counts.

```sh
.venv/bin/python recorder.py record
.venv/bin/python recorder.py status
```

The default database is the ignored path `data/spacerace.db`. Use `--db` for another local or mounted SQLite path. Stop with Ctrl+C and restart with the same database to resume. The recorder reports expired history as a gap and resumes with the server’s retained packets. A new stream epoch starts a fresh cursor and keeps earlier packets for analysis. Status reports packet, receipt, and gap counts across recorded epochs. Keep the SQLite database private because it contains raw company packets. [Stream cookbook](https://mntnview-hack.durableintel.com/cookbooks/stream-ingestor)
Run `.venv/bin/python -m unittest discover -s tests -v` to verify the recorder against local test traffic without match credentials.
## Deploying the planner
The Azure workflow packages only the planner and its role restrictions via `bash deploy/prepare.sh`. Deployment is separate from the simulation. Keep the staging directory empty before packaging. The site requires the custom `planner` role assigned to invited GitHub users. Store the deployment token only in the repository Actions secret `AZURE_STATIC_WEB_APPS_API_TOKEN`. After a release verify that signed-out visits to both the root and index redirect to GitHub sign-in, then confirm an invited account can load the planner.
## Private live dashboard
The live view (private, team sign-in required) uses the same GitHub planner role as the checklist. It reads a filtered snapshot every ten seconds. 
