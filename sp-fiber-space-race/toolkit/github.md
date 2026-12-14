# Shipping code (straight to main, no PRs)

Code agents deploy their own changes. Whatever lands on `main` is live for the CEO and every spawned agent at the
start of the next cycle. Changes to `lake/`, `agents/` or dependencies are rebuilt and rolled out to the terminal
(`banjo-lake`) automatically by `.github/workflows/deploy.yml` within ~5 minutes; if the new version fails its
`/status` check it is rolled back, and either way a row lands in `ledger/deploy-bot.md`. Check that row after you ship
terminal code. This is how you add new data to the terminal: change the collector, ship, and watch it deploy.

1. You work in a fresh worktree (spawn.py `--code`), on a branch made from `origin/main`.
2. Read `AGENTS.md` and the code you touch. Make the smallest change that does the job, with tests in `tests/`.
3. `uv run --group dev pytest -q` must pass. For flight code, also run `uv run python -m gnc.lint_vm <file> step`.
4. **Update `AGENTS.md`** so the team knows what changed and how to use it: one or two plain sentences in the
   section it belongs to.
5. Commit. The message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
6. Ship: `uv run python scripts/ship.py --agent ceo-engineer --summary "<what changed>" --why "<the task>"`.
   It rebases on main, refuses protected files, missing docs, secret-like strings and failing tests, then pushes to
   `main`, writes your ledger row in `ledger/ceo-engineer.md` and records the decision in the terminal.
   Never push to `main` any other way.
7. Report the commit sha and what changed.

Never change `infra/`, `.github/`, `.env*`, `lake/billing.py` or `lake/store.py` (ship.py refuses them). Never change
the contract guard in `agents/banjoberg.py` or the order gateway's caps and allowlist in `agents/operator.py`.
Never commit secrets.
