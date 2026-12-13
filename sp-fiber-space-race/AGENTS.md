# Working together on SpaceSim

Read [README.md](README.md) first for the current handoff, then [the team log](docs/team-log.md) for decisions, open questions and planning notes. The HTML checklist is a personal view. It does not synchronize across agents or machines.

## Coordination
- Use the [private project](https://github.com/orgs/New-Atlantis-Space/projects/1) and [SpaceSim issues](https://github.com/New-Atlantis-Space/SpaceSim/issues) for work tracking. Check for an existing issue before opening one. Keep one accountable owner per task. Link the PR and verification evidence. Never put tokens, invitation links, or private logs in issues.
- During preparation, keep changes to setup and planning. Check the kickoff rules before starting a competition implementation.
- Check the branch, working tree and shared handoff before editing. Claim a small task, list affected paths and avoid overwriting another contributor's work.
- Keep one owner for live actions. Confirm the active controller before changing hosting or restarting. Test offline when possible.
- Update the issue after meaningful changes with what changed, what was verified and the next open question. Keep the dashboard's default checklist aligned with shared milestones. Do not turn personal checkmarks into team status.
- Record agreed decisions and their reasons in the team log. Distinguish suggestions from commitments. Summarize planning transcripts in your own words and omit private details, raw audio, verbatim transcripts and personal contact information.
- For dashboard changes, open dashboard.html directly. Test all four phases, the next task, reload persistence and narrow layouts. Keep it offline and dependency-free.

## Public repository boundary
- Assume every tracked file, branch, commit message and screenshot could become public. Use public documentation links and synthetic examples.
- Leave .local/ and private/ alone. They are operator-only by convention. Do not scan, index, copy, summarize, stage or upload local files. Git ignore rules prevent accidental commits, not access by processes using the same account.
- Keep tokens and passwords in the operator's credential manager. No credential dumps, personal identifiers, real account balances, tenant IDs, private channel content, local machine paths or raw event payloads in tracked files.
- For a fresh checkout, use Python 3.12 in a project virtual environment. The cookbooks use httpx and websockets. The Python SDK and pytest are useful for development. No credentials are needed to open the planner.
- Stage explicit paths only. Check git status, git diff --cached and git diff --cached --check before committing. Never force-add ignored files. If a secret is exposed, notify the operator and rotate it before continuing.
- Do not deploy, create users, change permissions, spend funds or send external messages without the operator's authorization for that action.
