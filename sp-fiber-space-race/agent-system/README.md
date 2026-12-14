# Space-fiber agent and flight system

This folder adds the Python system from the reference ZIP as an isolated package. It includes the agent modules, local dashboard, data lake, ground services, mission planners and flight controls, plus manual Azure deployment templates. It does not include the source team’s old ledger/history files or GitHub Actions workflows.

## Configure

Requires Python 3.11+, `uv`; for Azure deployment, Bash (or WSL/Git Bash), Azure CLI, Docker, and an existing Azure subscription. From this folder:

```bash
cp .env.example .env
# edit .env with your own API token, company ID and optional keys
uv sync
```

Never commit `.env`. Set `LAKE_COMPANY_ID` to your own Space Race company ID. The deployment scripts use `AZURE_RESOURCE_GROUP`, `AZURE_LOCATION` and `AZURE_PREFIX`; set `AZURE_SUBSCRIPTION_ID` when using the ground-segment deployment script.

## Local run

Start the local data lake and collector:

```bash
uv run python -m lake
```

In another terminal, start the read-only dashboard:

```bash
uv run python -m dashboard 8091 2
```

Open `http://127.0.0.1:8091`. To enable the advisory CEO agent, add `ANTHROPIC_API_KEY` and set `CEO_AGENT=1`. It generates strategy briefs; it does not send game orders.

## Flight controls

Mission tools and flight software live in `ops/`. The source includes scripts that can buy, fuel, launch, repair, and reconfigure assets. Review a script before running it against the live match. Most direct-order tools require `SP_LIVE=1`. The ground service starts with `DAEMON_LIVE=0`. The Azure data-lake template defaults `CEO_OPERATOR=0`, `CEO_LIVE=0`, `CEO_PULSE=0`, `SP_AGENT=0`, and `CEO_AGENT=0`. Keep these off while validating credentials and deployment. Flight blueprints and program IDs in `ops/` came from the source project and must be registered or changed for your match before live use. The dashboard advisor also contains source-project historical cost assumptions; review those before relying on its recommendations.

## Manual Azure deployment

Create or select a resource group, log in with `az login`, and load the environment variables in a Bash shell. Create an admin token locally with `openssl rand -hex 24` and set it as `LAKE_ADMIN_TOKEN` in `.env`. Then deploy the data lake:

```bash
set -a; source .env; set +a
az group create -n "$AZURE_RESOURCE_GROUP" -l "$AZURE_LOCATION"
bash infra/deploy-lake.sh
```

The script creates Azure Container Apps, a registry, and storage resources; Azure charges may apply. For the ground status/ingestion service, run `bash scripts/deploy-azure.sh` after configuring the subscription. To deploy the long-running Claude Code CEO and its agent job, set `ANTHROPIC_API_KEY` and `CEO_GITHUB_TOKEN`, set `LAKE_PUBLIC_URL` from the lake deployment output, and run `bash infra/deploy-ceo.sh`. That CEO can delegate code tasks; its code-shipping helper can push changes to `main`, so deploy it only after reviewing its permissions and configuration.

No GitHub Actions workflow is included; deployments are manual and do not need the `workflow` token scope. The scripts are templates and should be reviewed against your Azure resource group and permissions before use.
