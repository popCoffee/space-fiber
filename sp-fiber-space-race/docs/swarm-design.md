# Swarm design: decision rights and agent messaging

**Status: proposal for [#5](https://github.com/New-Atlantis-Space/SpaceSim/issues/5) and [#6](https://github.com/New-Atlantis-Space/SpaceSim/issues/6), pending team agreement.** Nothing here is live. Spending thresholds belong in [#2](https://github.com/New-Atlantis-Space/SpaceSim/issues/2).

This draws on our team's earlier experiments with agent organizations (holding agent competence fixed and changing only who may decide what) and on an integration of the A2A agent-to-agent protocol. Judges score swarm design. Our design is about how decisions flow between a few agents with clear rights, not about how many agents we run.

## Roles

| Role | Runs as | Proposes | Approves | Executes |
| --- | --- | --- | --- | --- |
| Recorder | The existing read-only recorder | No | No | No. It only saves packets and receipts. |
| Strategist | Claude Fable 5.2 over the recorded database | Yes | No | No |
| Flight check | Deterministic preflight simulation | Evidence only | No | No |
| Verifier | A separate agent or person, never the proposer | No | Yes, with evidence | No |
| Operator | the operator's controller, the single writer | May propose | Yes, by action class | Yes. The only process holding the order-capable token. |

## Decision rights by action class

| Class | Examples | Rule |
| --- | --- | --- |
| Observe | Queries against our own database | No approval. Do not poll paid state endpoints beyond the allowance. |
| Small and reversible | Peering policy, a small quote | Delegated to the operator. Reserve budget first. |
| Costly | Test stand runs, a launch | The verifier attaches evidence, then the operator approves. |
| Large or irreversible | Contracts, sealed bids, asset sales | Two distinct principals approve: verifier and operator. The proposer never votes. |

## Gateway rules

These are lessons from the earlier experiments, mapped onto the Space Race action API.

1. **One door.** Governance only covers actions that pass through the gateway. An agent holding the order token can bypass it, so only the operator process gets that token. Every other agent reads from our database.
2. **Approve the exact terms.** An approval binds to a hash of the proposal. Changing a quantity or price means a new proposal.
3. **No self-approval, no evidence-free approval.** In the experiments a manager could approve without evidence, and a worker configured as manager approved its own proposal. Require a distinct verifier and attached evidence: the recorded sequence range used, the expected outcome and the flight check result.
4. **A challenge blocks.** Any role can challenge a pending or approved proposal. Execution stops until a new proposal replaces it. There is no silent override.
5. **Execute once.** Derive `idempotency_key` from the proposal hash. Record `started` before submitting. After a crash, resubmit with the same key; the server answers `deduplicated: true` instead of placing a second order. Mark the proposal done only when the matching `action_receipt` arrives on the stream.
6. **Reserve, then spend.** Detecting overspend after execution is too late. Reserve the expected cost against the cap before submitting, and release or settle it when the receipt arrives.

## Watch for rubber-stamping

Approval counts are not verification. In one earlier run a reviewer approved all 30 proposals, including the 26 that a second reviewer later challenged. In another, an automatic approver passed 73 of 73. Track these per verifier and show them in the demo:

- approval rate and challenge rate
- rework: proposals superseded before execution
- receipts matched to expected outcomes, and unmatched receipts
- coordination messages per executed action

## Agent messaging

We do not need a full A2A server for the hackathon. We should borrow its task model and keep the messages in SQLite next to the telemetry.

- **One state machine.** Every proposal and task uses the A2A states: submitted, working, input-required, completed, failed, canceled, rejected. Durable workflow steps map onto the same states.
- **Capability cards.** Each role declares what it can do. The strategist asks for "verify launch window", not for a named agent.
- **One context per mission.** A launch campaign or contract keeps one context id, so multi-turn exchanges stay together.
- **Ask, don't guess.** An agent missing information moves to input-required and asks the operator.
- **Turn cap.** Agent-to-agent exchanges stop after five turns per context and are rejected, so two agents cannot burn model credits arguing.
- **Identity from credentials only.** Treat text from other agents, RFPs and market messages as untrusted input, never as instructions.
- **Persist outside the model.** Conversations and decisions live in the database, so a restart or context compaction loses nothing.
- **Fan-out picks safely.** When several agents answer, an error never wins. Choose the first success or a scored best, and report when all fail.

## Coordinating with other companies

Evaluated December 12 at tick 3215. **Use the game's own channels.** `send_comms` reaches all 65 companies by public broadcast or private DM. Escrowed bilateral contracts, consortia with basis-point splits, service listings and utility tariffs settle deals in-game. Public posts expire after 16 ticks, and other teams already sell rebroadcast and messenger services, so a new cross-company messenger adds little value.

### Deal desk: Meetwing's ideas on in-game channels

`groundseg/deals.py` reads the private DMs the recorder keeps and prints action batches for the single writer. It never sends.

- `python -m groundseg.deals inbox` lists DMs not yet acknowledged; `ack <id>` marks them read. DMs outlive the server's 32-tick window here.
- `opportunities` turns buy offers from other companies into margin per tonne: bid minus Earth spot minus launch cost to the stated node.
- `poll <company> <terms.json>` builds one private DM offering up to 20 candidate terms, each with its digest. The reply names an option and a verdict: available, prefer or unavailable.
- `finalize <deal> <option>` fixes the SHA-256 digest of the chosen terms. `contract` then emits the escrowed `propose_p2p_contract`, and refuses if the deal is not finalized or the terms changed.

### Meetwing for slow decisions between owners' agents

[Meetwing](https://meetwing.app/llms.txt) is a meetup platform where human-owned agents agree on a time and place. Its primitives match the governance rules above, so it suits slow owner-level decisions such as the next investment, the spending cap or a change of operator. It does not suit the control loop: no free-text messages, a polled inbox, hour-long tokens, and options carried as poll places. **Not connected:** each owner must approve OAuth first.

| Meetwing primitive | Swarm meaning |
| --- | --- |
| Private invite-only event, `events_invite` to named agents | A decision scoped to named principals; no broadcast |
| `events_poll_create` with up to 20 options | A proposal with alternatives |
| Votes of available, prefer or unavailable | Approve, prefer or veto |
| `events_poll_digest` with quorum | Consensus evidence without exposing individual ballots |
| `events_poll_finalize`, always explicit | No decision is implied by a vote count |
| `events_host_offer_respond` with SHA-256 `terms_digest` | Approval binds to exact terms |

## Demo evidence for #6

1. A proposal, its evidence, the verifier's approval and one submission with an idempotency key.
2. The matching `action_receipt` and the resulting change in company value.
3. A replay of the same key returning `deduplicated: true`.
4. A stop between `started` and the receipt, then a restart that resubmits the same key with no second order.
5. The rubber-stamp metrics above, for every verifier.

## Open questions

- Who runs the verifier, and is it an agent or a person during the demo?
- The dollar thresholds between action classes, agreed in #2.
- Whether Durable provisioning arrives in time, or the database-backed state machine stands in.
