# Flight controls

This folder contains Space Race mission planners, vehicle programs, ascent/descent controls, and the legacy ground-segment recorder used by those tools. Treat each mission script as code that can spend in-game resources. Review its actions and current game state before enabling it.

Most order scripts require `SP_LIVE=1`; without it they refuse to send orders. Start with local validation and the recorded-state tools. The `ground_segment` package is a separate recorder used by the older mission tools; run it from this folder when needed.

```bash
uv run python tools/qualify_ascent.py 20   # local simulation only
cd ops && uv run python -m ground_segment.ingestor
```

The Azure deployment defaults `DAEMON_LIVE=0`. Do not set live switches just to test that the service starts. The sample flight programs and vehicle blueprints may need updates for the current match catalog.
