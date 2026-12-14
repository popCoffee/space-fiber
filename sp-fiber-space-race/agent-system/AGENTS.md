# Agent-system guidance

- Keep this package isolated under `agent-system/`; do not overwrite the site or its index page.
- Never enable `SP_LIVE`, `DAEMON_LIVE`, `CEO_OPERATOR`, `CEO_LIVE`, or `CEO_PULSE` just to smoke-test a service.
- Do not deploy Azure resources or push commits unless the repository owner explicitly requests that action.
- Keep credentials in `.env` or the cloud secret store; never commit tokens or generated match data.
- Review flight-control changes against the current game catalog before using them.
