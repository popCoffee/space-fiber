# Public repository readiness

The submission needs a public GitHub URL. Checked at about 2:05 PM Pacific on December 12, 2026. Nothing here has been changed yet. The operator decides.

## Must settle before flipping to public

| Item | Finding | Options |
| --- | --- | --- |
| Personal emails in commit metadata | On main, 10 of 43 commits carry two teammates' personal addresses. Across all branches it is 27 | Each teammate says yes, or the history is rewritten to noreply addresses, or we publish a fresh single-commit copy |
| Unmerged branches | 18 remote branches become public too. `ground-segment/skeleton` and its rebase have an exact cash figure in `ground_segment/README.md` line 112 | Delete merged branches. Fix or accept that line |
| Planner URL | README, team log and dashboard name the Azure planner address | Low risk. It sits behind GitHub sign-in with an invited role |
| Issues and PRs | 23 issues and 33 PRs become readable, including operator handoff threads | Skim #2, #3 and #21 for anything private |

## Checked and clean

- Pattern scan of main for team tokens, Anthropic keys, long bearer strings and local home paths: no matches.
- `.gitignore` covers `.env`, `data/`, `logs/`, databases and jsonl files, so the ledger and recorder database are not tracked. `notes/` with the transcripts is excluded only on the operator machine, not in `.gitignore`. It is not tracked today. Add `/notes/` to `.gitignore` so it stays that way on other clones.
- No credentials in the four new docs or the replay tool.

## Fastest safe route if time is short

Create a new public repository with one commit holding the current main tree plus the controller branch files, authored with a noreply address. Submit that URL. The private repository, its history, branches and issues stay private. This avoids every item in the first table and takes a few minutes. The cost is that judges do not see the commit history.

## Before submitting

1. Merge or copy in `groundseg/replay.py`, `docs/demo-kit.md`, `docs/journey.md` and this file.
2. Update "All 20 launches" in `docs/architecture-notes.md` to the current count.
3. Open the public URL and the video link in a signed-out browser.
4. Submit once from the operator machine and save the confirmation.
