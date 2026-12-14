#!/usr/bin/env bash
# Deploy the Space-fiber ground segment to Azure Container Apps.
# Prereqs: az login (team member or trial owner), Docker running, .env with SPACERACE_API_TOKEN.
# Usage: bash scripts/deploy-azure.sh [image-tag]        (rerun with a new tag to redeploy)
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a
: "${SPACERACE_API_TOKEN:?missing in .env}"
RG=${AZURE_RESOURCE_GROUP:-space-fiber-rg}
LOC=${AZURE_LOCATION:-westus3}
SUB=${AZURE_SUBSCRIPTION_ID:-$(az account show --query id -o tsv)}
PREFIX=${AZURE_PREFIX:-spacefiber}
ACR=${AZURE_ACR_NAME:-${PREFIX}acr${SUB:0:8}}
ENV_NAME=cae-${PREFIX}
APP=${PREFIX}-ground
TAG=${1:-v$(date +%m%d%H%M)}
IMAGE="$ACR.azurecr.io/$APP:$TAG"

az group create -n "$RG" -l "$LOC" --only-show-errors -o none
az account set --subscription "$SUB"
az extension add -n containerapp --upgrade --only-show-errors >/dev/null
for p in Microsoft.App Microsoft.OperationalInsights Microsoft.ContainerRegistry; do
  az provider register -n "$p" --only-show-errors >/dev/null
done

az acr show -n "$ACR" -g "$RG" >/dev/null 2>&1 || az acr create -n "$ACR" -g "$RG" -l "$LOC" --sku Basic --only-show-errors -o none

# az acr build is disabled on free trials: build locally for linux/amd64 and push.
docker build --platform linux/amd64 -t "$IMAGE" .
az acr login -n "$ACR"
docker push "$IMAGE"

az containerapp env show -n "$ENV_NAME" -g "$RG" >/dev/null 2>&1 || \
  az containerapp env create -n "$ENV_NAME" -g "$RG" -l "$LOC" --only-show-errors -o none

SECRETS=(spacerace-token="$SPACERACE_API_TOKEN")
ENVV=(SPACERACE_API_URL="${SPACERACE_API_URL:-https://space-race.durableintel.com}" SPACERACE_API_TOKEN=secretref:spacerace-token DAEMON_LIVE="${DAEMON_LIVE:-0}")
if [[ -n ${ANTHROPIC_API_KEY:-} ]]; then SECRETS+=(anthropic-key="$ANTHROPIC_API_KEY"); ENVV+=(ANTHROPIC_API_KEY=secretref:anthropic-key); fi
if [[ -n ${DURABLE_API_TOKEN:-} ]]; then SECRETS+=(durable-key="$DURABLE_API_TOKEN"); ENVV+=(DURABLE_API_TOKEN=secretref:durable-key); fi

if az containerapp show -n "$APP" -g "$RG" >/dev/null 2>&1; then
  az containerapp secret set -n "$APP" -g "$RG" --secrets "${SECRETS[@]}" -o none
  az containerapp update -n "$APP" -g "$RG" --image "$IMAGE" --set-env-vars "${ENVV[@]}" -o none
else
  # System-assigned managed identity pulls from ACR (no admin password).
  az containerapp create -n "$APP" -g "$RG" --environment "$ENV_NAME" \
    --image "$IMAGE" --registry-server "$ACR.azurecr.io" --registry-identity system \
    --min-replicas 1 --max-replicas 1 --cpu 1.0 --memory 2.0Gi \
    --ingress external --target-port 8080 \
    --secrets "${SECRETS[@]}" --env-vars "${ENVV[@]}" -o none
fi

FQDN=$(az containerapp show -n "$APP" -g "$RG" --query properties.configuration.ingress.fqdn -o tsv)
echo "Deployed $IMAGE"
echo "Status: https://$FQDN/status"
echo "Logs:   az containerapp logs show -n $APP -g $RG --follow"
