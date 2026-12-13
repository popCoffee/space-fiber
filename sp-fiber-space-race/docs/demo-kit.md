# New Atlantis demo kit

Everything for the 60-second video, the 90-second judge walkthrough and the questions after it. Every number here was checked against the recorded ledger (`data/actions.jsonl`) and value history (`data/history.jsonl`) at about 2:00 PM Pacific, tick 4056. Refresh the live figures right before recording.

## The story in one line

Our first repair in orbit failed. We sent up a shipyard. When a rival collision later filled our orbit with debris, that shipyard and the controller kept the company alive and it more than doubled in value afterwards.

## Verified facts

| Tick | What the receipt says | Who decided |
| --- | --- | --- |
| 2601 to 2602 | First launch reached orbit: 179 x 221 km, 51.6 degrees, on `ascent_v1` guidance | Claude operator agent, inside the spending FADI approved |
| 2672 to 2673 | `repair_assembly` on bensalem-1 at 75% health **failed**: "requires co-located robotic capability" | Agent tried it, simulator refused |
| 2673 to 2713 | Designed the Atlantis Heavy lifter, a power station and the Joabin Service Yard | Agent, in direct response to the failure |
| 2687 to 2689 | Server rolled back about 40 ticks. Detected by stream epoch change, lost orders replayed from the ledger, no duplicate | Automatic |
| 2729 to 2730 | Heavy lifter reached orbit carrying the yard, four power stations and repair stock (flt-38895) | Agent |
| 2733 to 2735 | Five kits deployed, onboard keeper bound to every craft including the spent stage | Agent |
| 2735 to 2736 | Repair confirmed: asm-38787 restored to **99%** (+25%, 15.0 kWh, 1.24 t parts) | Agent |
| 3166 onward | The governor loop picks every flight's manifest and timing from forecast prices | Autonomous loop |
| 3166 to 3249 | One-flight trial of the sun-synchronous shell. All four craft lost to debris. Expansion there stopped after one flight | Autonomous gate, the loss was real |
| 3439 | Drew the $2.5M credit line | FADI approved, governor executed and will repay |
| 3435 to 3712 | Rival collision filled our orbit with debris. Company value fell from $9.4M to $5.7M | Outside event |
| 3526 to 3741 | Supply flights of parts, then avionics. Worn stages scrapped into metal. Mass repairs at our own yard | Agent wrote new rules into the governor during the storm, the governor ran them |
| 4056 | Value $13.2M, rank 5 of 79, 98 craft in orbit, 22 of 22 launches reached orbit, 221 confirmed repairs | Live |

Be straight about one thing if asked: the first storm repair batch at tick 3554 mostly failed, because deep repairs also need avionics and the hub had none. The controller read those receipts, flew avionics on the next supply flight and the repairs then went through. That is the adaptation, and the receipts show it.

Starting value was $4.15M. Humans set the budget, the cash floor, the credit decision and the single-writer rule. Agents wrote the code and chose the missions. The governor loop runs flights, repairs, scrapping and rollback recovery without anyone at the keyboard.

## 60-second video

Target 55 seconds. One narrator. Put a "REPLAY, recorded receipts" label on replay shots and "LIVE" on live shots.

| Time | Screen | Narration | Caption |
| --- | --- | --- | --- |
| 0 to 6 | Terminal: `python -m groundseg.replay 2672 2673`, red FAIL line | "Our first repair in orbit failed. The station had debris damage and nothing up there could fix it." | Tick 2672. Repair failed. |
| 6 to 13 | Live dashboard, clock and fleet | "We are New Atlantis. Claude agents run a real company in a simulated space economy, on one Mac mini, with one writer." | New Atlantis. 79 companies. One live controller. |
| 13 to 24 | Replay 2673 to 2736 with `--brief --slow` | "The agent read that receipt, designed a heavy lifter and a service yard, launched them, and the same repair went through. Ninety-nine percent." | Tick 2736. Repaired to 99%. |
| 24 to 38 | Value chart on the dashboard, the dip at tick 3435 to 3712. Then replay 3526 3741 `--brief` scrolling | "Then a rival collision filled our orbit with debris. Value fell from 9.4 to 5.7 million. The governor measured the wear, flew parts and avionics, scrapped dead stages and repaired the fleet at our own yard." | Debris storm. $9.4M to $5.7M. |
| 38 to 48 | `flight/station_fdir_v6.py` beside the decisions panel with reasons | "Every station runs our own onboard code. Every order is logged with its reason before it is sent, and counts only when the receipt comes back. A server rollback cost us nothing." | Reason, order, receipt. No duplicates. |
| 48 to 55 | LIVE dashboard: value, rank, fleet | "Today: 13 million, rank five of seventy-nine, and still flying." | $4.1M to $13.2M. New Atlantis. |

Shot list to capture between 1:50 and 2:10:

1. Terminal, large font, dark theme: `python -m groundseg.replay 2672 2673` then `python -m groundseg.replay 2673 2736 --brief --slow`.
2. Terminal: `python -m groundseg.replay 3526 3741 --brief` scrolling.
3. Live dashboard at `http://127.0.0.1:8787/`, full screen. Value chart, decisions panel, fleet. Crop out the browser bar and any other tabs.
4. Editor on `flight/station_fdir_v6.py`, ten seconds of slow scroll.
5. Final frame: live value and rank, held for two seconds.

The replay command only reads a local file. Nothing in this list sends an order.

## 90-second judge walkthrough

1. **Hook, 10 s.** "Getting to orbit was the easy part. Keeping a business alive up there is where the intelligence matters." Show the failed repair receipt.
2. **Recovery, 20 s.** Replay 2672 to 2736. Failure, shipyard mission, 99%.
3. **Storm, 20 s.** Value chart dip and recovery. Point at the avionics lesson in the receipts.
4. **How it works, 25 s.** Recorder with a resumable cursor, ledger with idempotency keys, governor as the single writer, onboard keeper on every craft, read-only MCP recon. Rollback replayed with no duplicate.
5. **Business, 15 s.** Compute and beamed power, mixed per flight by forecast revenue, reinvested above a cash floor. $4.1M to $13.2M, rank 5 of 79.

## What judges asked to see, and where it is

| Ask | Show | Honest status |
| --- | --- | --- |
| Running swarm | `pgrep -fl groundseg` shows recorder, status, governor, recon. Live dashboard | Running |
| Live cloud logs | The Azure Static Web Apps planner and its status API fed by `deploy/publish_snapshot.py` | The controller itself runs on the Mac mini, not in Azure. Say so. Cloud holds the viewer and snapshot relay |
| Local test results | `python -m pytest -q tests` | 5 recorder tests pass on this branch. Main has more (advisor, deals) and the ground segment branch reports 40 |
| Onboard flight code | `flight/ascent_v1.py`, `flight/station_fdir_v6.py`, `flight/reentry_v2.py` | Flown. Keeper went through six versions, each with a logged reason |
| Durable traces | `python -m groundseg.durable report` and `data/durable_recon.json` | 72 calls, 0 errors, median 310 ms, all through the Space Race MCP that came with registration. We have **no** Durable Swarm or Nenya traces, because no key arrived. Do not claim them |

## Likely questions

- **What was autonomous?** Flight selection, manifests, repairs, scrapping, rollback replay and credit repayment run in the governor loop. Mission design and new rules came from Claude agents. Budget, credit and going public were human calls.
- **How do you avoid duplicate orders?** Deterministic idempotency key written to SQLite before sending. Done only on receipt. One process holds the writer lock.
- **What went wrong?** Sun-synchronous trial lost four craft. About $12.7k lost to metered telemetry early. First storm repairs failed for lack of avionics. Each produced a rule that is now in the code.
- **Why compute and power?** Score counts healthy off-Earth assets at 1.10x, so hardware that also earns counts twice. Power was 17% saturated when compute was at 189%.

## Architecture notes for the submission field

One version lives at `docs/architecture-notes.md` on main, 1,995 characters. One edit is needed before submitting: it says "All 20 launches reached orbit" and the ledger now shows 22 of 22. Recount right before submitting with the replay tool.
