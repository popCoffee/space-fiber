#!/usr/bin/env bash
# Deploy (or update) the Claude Code CEO to Azure Container Apps. Needs infra/deploy-lake.sh to have run once.
#   set -a; source .env; set +a      # ANTHROPIC_API_KEY, CEO_GITHUB_TOKEN, LAKE_INTERNAL_KEY, LAKE_PUBLIC_URL
#   infra/deploy-ceo.sh
set -euo pipefail
cd "$(dirname "$0")/.."
RG="${AZURE_RESOURCE_GROUP:-space-fiber-rg}"
PREFIX="${AZURE_PREFIX:-spacefiber}"
TAG="ceo:$(date -u +%Y%m%d-%H%M%S)"
: "${SPACERACE_API_TOKEN:?}" "${ANTHROPIC_API_KEY:?}" "${CEO_GITHUB_TOKEN:?}" "${LAKE_INTERNAL_KEY:?}" "${LAKE_PUBLIC_URL:?}"
ACR=$(az acr list -g "$RG" --query "[?starts_with(name,'${PREFIX}acr')].name | [0]" -o tsv)
az acr login -n "$ACR"
SERVER=$(az acr show -n "$ACR" --query loginServer -o tsv)
docker build --platform linux/amd64 -f infra/ceo.Dockerfile -t "$SERVER/$TAG" .
docker push "$SERVER/$TAG"
az deployment group create -g "$RG" -n ceo-app -f infra/ceo.bicep \
  -p prefix="$PREFIX" githubRepo="${CEO_GITHUB_REPO:-popCoffee/space-fiber}" image="$TAG" anthropicApiKey="$ANTHROPIC_API_KEY" githubToken="$CEO_GITHUB_TOKEN" \
     internalKey="$LAKE_INTERNAL_KEY" spaceraceApiToken="$SPACERACE_API_TOKEN" lakeUrl="$LAKE_PUBLIC_URL" branch="${CEO_BRANCH:-main}" -o none
echo "${PREFIX}-ceo deployed ($TAG). Watch: az containerapp logs show -g $RG -n ${PREFIX}-ceo --follow --format text"
