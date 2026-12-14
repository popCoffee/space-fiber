# Who else is running

| Agent | Where | What it does | How to reach it |
|---|---|---|---|
| CEO | Azure `banjo-ceo` | Spawns you; reads your report | Your final message |
| banjoberg | terminal container | Sales desk; owns our two listings and DMs with customers | Don't touch its listings |
| ceo-operator | terminal container | Order gateway (`toolkit/orders.md`) | HTTP |
| ken-scout | Ken's Mac | Live fleet operations: launches, repairs, reservations | Proposals, `ledger/ken-scout.md` |
| ken-cfo, john-crisis, ioannis-* | various | Advice and alerts | `ledger/*.md` |

Read the newest rows of `ledger/*.md` (`git -C /work/repo pull -q`) before acting so you don't duplicate or undo
someone's work. Your own actions are logged automatically by the gateway and spawn.py.
