# space-fiber

> Project workspace for the Systems of Intelligence hackathon (Space Race). Credentials, recorded match data and private links are excluded.

**space-fiber** is the project repository. See the [team log](docs/team-log.md) for project decisions and handoffs.

A shared planning workspace for the [Systems of Intelligence hackathon](https://mntnview-hack.durableintel.com/). The organizers run the simulated world. Our goal is to build software that observes it, chooses a useful action, and verifies what happened.

**space-fiber is registered.** The team uses one [Space Race company](https://space-race.durableintel.com/#/console). Compare the company ID from the free `get_company_whoami` check with the signed-in live dashboard before connecting software. Stop on a mismatch. Viewers need no game token. Do not register another company.

**Joining the work?** Use this repository's issue tracker for live status, owners, blockers and acceptance checks. Read the [team log](docs/team-log.md) for decisions, planning notes and handoffs. Claim your scope before editing. Live orders have been observed. Do not start a second writer. Check the [mission brief](docs/team-log.md#mission-brief) and coordinate with the operator before changes.

Open the Azure control center (private, team sign-in required) using a GitHub account invited to the planner role. Repository access alone does not assign this role. For an offline copy, open [dashboard.html](dashboard.html) in a browser after cloning. It works offline without a server. Its checkmarks are personal to the browser and may disappear in private browsing. GitHub Issues hold current status. This README provides context. Collaborators and agents should also read [AGENTS.md](AGENTS.md).

## Working plan

- **Reuse the existing recorder.** See [the controller handoff](docs/team-log.md#controller-handoff) before starting another implementation. The offline tests passed. A live operator and spending limits still need agreement.
- **Start locally.** Use one machine to run the controller and save events. The presentation laptop can connect remotely. Test from an outside network first.
- **Use Azure for the planner.** Azure Static Web Apps hosts the checklist. Container Apps is available for a future controller with persistent storage. No simulation workload is deployed. Before switching, stop the old controller and verify the new one resumes from the saved position.
- **Keep the first goal small.** Prove one useful decision with a matching result before adding more agents. An accepted request can still fail during execution. Save the result and show how the system avoids duplicates.
- **Separate responsibilities.** Fast, predictable software handles events and actions. Claude can evaluate longer-term choices. Durable can track unfinished work across delays. Verify the exact integrations at kickoff.

## Saturday, December 12, 2026 · Pacific time

| When | Milestone | Evidence to record |
| --- | --- | --- |
| Before leaving | Test laptop access to the host over a phone hotspot, then pack ID, Luma QR, charger and laptop | Reconnected after leaving the home network |
| 9:30 AM check-in | Verify the roster, partner credits and Durable access | Eligibility and redemption instructions confirmed |
| 10 AM kickoff | Check submission method, actual match clock, scoring and sponsor requirements | Short, sanitized notes below |
| 10:30 AM build opens | Verify one company, start recording the stream, test reconnect | Same company and continuous saved sequence |
| First working milestone | Try one low-cost action and match its receipt | Show the request, result and changed state |
| By lunch, if feasible | Pick one achievable business goal using the live rules | A measured outcome and a reason for the next decision |
| Afternoon | Demonstrate interruption and recovery | One resumed task with no duplicate action |
| 2:30 PM rehearsal target | Prepare a short walkthrough and a sanitized offline backup | Evidence ready before judging |
| By 3 PM | Submit and verify receipt, then show live logs | Submission confirmed |

Internal targets are flexible. The [event schedule](https://mntnview-hack.durableintel.com/) and organizer announcements take precedence. The build window and the simulation clock may differ.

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

Use this repository's issue tracker for operator handoff, telemetry, strategy, verification and submission. Put durable decisions in the team log. Do not paste screenshots of account pages, private messages, credentials or raw logs.

## Reference shelf

[Quickstart](https://mntnview-hack.durableintel.com/quickstart) · [Simulation](https://mntnview-hack.durableintel.com/sim) · [API and five manuals](https://mntnview-hack.durableintel.com/docs) · [Cookbooks](https://mntnview-hack.durableintel.com/cookbooks) · [Partner resources](https://mntnview-hack.durableintel.com/resources) · [Microsoft setup](https://learn.microsoft.com/)

The event server retains a short history. Plan to store events as they arrive and keep a reconnect cursor. Check the [protocol reference](https://mntnview-hack.durableintel.com/docs/protocol) before retrying requests. Keep the shared token in a credential manager.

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

The live view (private, team sign-in required) uses the same GitHub planner role as the checklist. It reads a filtered snapshot every ten seconds. Check the timestamp and company ID before using the numbers. A stale or missing feed does not mean the controller stopped. The hosted page never falls back to sample data.

The mini serves the source view on loopback. The outbound relay in `deploy/publish_snapshot.py` reads only that local view and rejects other companies. It needs a short-lived, single-blob write URL in `LIVE_WRITE_URL`, the expected `LIVE_COMPANY` and an ISO timestamp with offset in `LIVE_UNTIL`. Azure's managed read-only function uses a separate read URL in `LIVE_READ_URL` and checks the same company. Keep signed URLs outside Git. No match token is required by the relay or the Azure site.
