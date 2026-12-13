# Operator trials

`python -m groundseg.trials <trial> ...` prints the exact `{key, actions, reason}` batches for `groundseg.ops.Ops.act`.
It is a dry run unless you add `--send`, and only the operator (single writer) runs `--send`. Keys are deterministic, so a
re-run never duplicates an order. The README's venv and `.env` apply; dry runs need no credentials.

| Trial | Issue | Dry run | Record on the issue |
| --- | --- | --- | --- |
| `localfab [--blueprint --node --label]` | #37 | one `build_assembly` with `use_local_fabrication` | Full receipt text, ok or rejected, and any BOM shortfall it lists |
| `zerog --assembly ID [--recipe --duty]` | #20 | one `set_policy` with the recipe | Receipt (a rejection is free; retry on the Joabin yard), then the `zerog-measure` report |
| `zerog-measure --assembly ID` | #20 | read-only on `data/spacerace.db` | The report, or the missing data it names |
| `sell-rare --buyer CO --tonnes N --node NODE [--price-per-t P]` | #22 | private DM asking for an escrowed `commodity_delivery`, with SHA-256 terms digest | The buyer's reply and contract id, plus the heavy cargo line |
| `utility-grid --yard ID --power ID... [--shipyard-fee --power-price]` | #18 | tariffs batch, then offering + licence listing batch | Receipts and any inbound DMs |
| `submit --video-url URL [--repo URL]` | #7 | the exact POST body | HTTP status and confirmation; check the links signed out |

Notes
- `zerog`: feed the assembly feedstock in its own cargo first, avoid docking or kit deploys during the run (the recipes are
  vibration sensitive), keep the keeper bound (heat x1.25). `fabricate_zero_g_semiconductors` needs `shipyard_core`.
  `zerog-measure` scans pulses for output-like fields that changed; if the pulse has none it says so, and you should
  read the assembly's cargo with a GET before and after instead.
- `sell-rare` also prints (stderr) the cargo JSON for the next `groundseg.heavy` flight and the `CARGO_USD_PER_T` entry
  (63,000/t) if `governor.py` lacks it. It edits nothing. Earth may refuse to sell refined_rare (#20), so do not put it in
  the buy list; accept the buyer's proposed contract only when its terms hash to the digest in the DM.
- `utility-grid`: the listing schema has no blueprint field, so the `software_license` listing advertises the Atlantis Heavy
  licence; the licence itself goes out as a `propose_p2p_contract` with `{"kind":"blueprint_license","blueprint_id":"Atlantis Heavy"}`.
- `submit` reads the notes between the `---` rules in `docs/architecture-notes.md`, refuses more than 2,000 characters,
  requires a `https://github.com/<owner>/<repo>` URL and an https video URL, and defaults to the public snapshot repo.
  `--send` posts only to `/v1/company/submission`.
