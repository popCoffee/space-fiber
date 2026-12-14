#!/usr/bin/env bash
# Bring a tool into the IaC, or redeploy it: builds infra/apps/<name>/Dockerfile, pushes it to our registry and
# deploys banjo-<name> from infra/app.bicep with the settings in infra/apps/<name>/app.json.
#   az login (your hack-userNN account); set -a; source .env; set +a; open -a Docker
#   infra/deploy-app.sh <name>
# Secret values are read from your environment by the names listed in app.json "secrets". After the first deploy,
# pushes to main that touch the app's "watch" paths or its folder redeploy it automatically (.github/workflows/deploy.yml).
set -euo pipefail
cd "$(dirname "$0")/.."
NAME="${1:?usage: infra/deploy-app.sh <name>   (a folder in infra/apps/)}"
PREFIX="${AZURE_PREFIX:-spacefiber}"
DIR="infra/apps/$NAME"; RG="${AZURE_RESOURCE_GROUP:-space-fiber-rg}"
[ "$NAME" != _example ] || { echo "copy infra/apps/_example to infra/apps/<your-tool> first"; exit 1; }
[ -f "$DIR/app.json" ] && [ -f "$DIR/Dockerfile" ] || { echo "need $DIR/app.json and $DIR/Dockerfile"; exit 1; }
CFG="$DIR/app.json"
SECRETS=$(jq -c '[.secrets // [] | .[]] | map({key: ., value: env[.]}) | if any(.value == null) then error("missing secret in your environment: " + (map(select(.value == null).key) | join(", "))) else from_entries end' "$CFG")
TAG="$NAME:$(date -u +%Y%m%d-%H%M%S)"
ACR=$(az acr list -g "$RG" --query "[?starts_with(name,'${PREFIX}acr')].name|[0]" -o tsv)
az acr login -n "$ACR" >/dev/null
SERVER=$(az acr show -n "$ACR" --query loginServer -o tsv)
docker build --platform linux/amd64 -f "$DIR/Dockerfile" -t "$SERVER/$TAG" .
docker push "$SERVER/$TAG"
PARAMS=$(mktemp); trap 'rm -f "$PARAMS"' EXIT
jq -n --arg name "$NAME" --arg image "$TAG" --argjson secretEnv "$SECRETS" --slurpfile c "$CFG" '
  $c[0] as $c | {"$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
  contentVersion: "1.0.0.0", parameters: ({name: {value: $name}, image: {value: $image}, secretEnv: {value: $secretEnv}}
  + ($c | with_entries(select(.key | IN("cpu","memory","port","command","env","replicas","mountData"))) | map_values({value: .})))}' > "$PARAMS"
chmod 600 "$PARAMS"
FQDN=$(az deployment group create -g "$RG" -n "app-$NAME" -f infra/app.bicep -p prefix="$PREFIX" @"$PARAMS" --query properties.outputs.fqdn.value -o tsv)
# Let the keyless deploy identity roll new images of this app on push to main (nothing else).
DEPLOYER=$(az identity show -g "$RG" -n ${PREFIX}-deployer --query principalId -o tsv 2>/dev/null || true)
if [ -n "$DEPLOYER" ]; then
  az role assignment create --assignee-object-id "$DEPLOYER" --assignee-principal-type ServicePrincipal --role Contributor \
    --scope "$(az containerapp show -g "$RG" -n "$PREFIX-$NAME" --query id -o tsv)" -o none 2>/dev/null || true
fi
echo "${PREFIX}-$NAME deployed ($TAG)${FQDN:+ at https://$FQDN}"
echo "Logs: az containerapp logs show -g $RG -n ${PREFIX}-$NAME --follow --format text"
echo "Now log it: python3 scripts/ledger.py --agent <you> --tick <tick> --action \"deployed ${PREFIX}-$NAME\" --result \"...\" --why \"...\""
