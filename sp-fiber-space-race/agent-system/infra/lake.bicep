// Space-fiber Data Lake: DuckDB collector + pay-per-query API on Azure Container Apps.
// Scope: resource group hack-rg. Deploy with infra/deploy-lake.sh (two passes: registry, then app).
//
// - Image pulls use a user-assigned managed identity (AcrPull); the registry admin user is off.
// - DuckDB runs on local disk and is snapshotted every 30 s to an Azure Files share, then restored on start. Container Apps can
//   only mount Azure Files with the account key; it is read here with listKeys() and never
//   leaves Azure (nothing secret is stored in this repo).
// - Exactly one replica: DuckDB is single-writer.

@description('Azure region. Keep everything in one region.')
param location string = resourceGroup().location

@description('Short prefix for resource names.')
param prefix string = 'spacefiber'

@description('Second pass only: create the container app (the image must already be in ACR).')
param deployApp bool = false

@description('Image tag in ACR, e.g. lake:20261212-1105.')
param image string = 'lake:latest'

@secure()
@description('Space Race team token (sr-...). Used only for $0 reads of our own stream and contracts.')
param spaceraceApiToken string = ''

@secure()
@description('Token for the /admin/* endpoints (grant credits, mint keys).')
param adminToken string = ''

@secure()
@description('Anthropic API key for optional agents. Empty disables them.')
param anthropicApiKey string = ''

@secure()
@description('Key our own agents use to query for free (and read the private store).')
param internalKey string = ''

param spaceraceApiUrl string = 'https://space-race.durableintel.com'
param companyId string
@description('1 runs the CEO strategy agent (advisory only; needs the Anthropic key).')
param ceoAgent string = '0'
@description('Start the data-sales agent. Disabled by default.')
param spAgent string = '0'
@description('Enable the live-order gateway. Disabled by default.')
param ceoOperator string = '0'
@description('Game ticks between CEO runs. Each run is several model calls.')
param ceoEveryTicks string = '300'
@description('1 lets the CEO operator send its allowed orders from boot. Toggle at runtime with POST /v1/ceo.')
param ceoLive string = '0'
@description('1 lets the operator decide and order on its own pulses; 0 makes it only the order gateway for the Claude Code CEO.')
param ceoPulse string = '0'
param pricePerQueryUsd string = '150'
param freeTrialQueries string = '0'

@description('Seconds between polls of the match server, or auto to follow the game clock (poll every 8 ticks).')
param pollPeriodSeconds string = 'auto'

@secure()
@description('Optional Discord/Slack incoming-webhook URL that receives sale alerts.')
param alertWebhook string = ''
@secure()
@description('GitHub token that may send repository_dispatch, so the CEO agent can start engineer workflows. Optional.')
param ceoGithubToken string = ''
param ceoGithubRepo string = 'popCoffee/space-fiber'

var suffix = uniqueString(resourceGroup().id)
var acrName = '${prefix}acr${suffix}'
var storageName = '${prefix}lake${suffix}'
var appName = '${prefix}-lake'
var shareName = 'lake-data'

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: acrName
  location: location
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

resource pullIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-lake-pull'
  location: location
}

// AcrPull
resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: acr
  name: guid(acr.id, pullIdentity.id, 'acrpull')
  properties: {
    principalId: pullIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
  }
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-lake-logs'
  location: location
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: { minimumTlsVersion: 'TLS1_2', allowBlobPublicAccess: false, supportsHttpsTrafficOnly: true }
}

resource fileService 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource share 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: fileService
  name: shareName
  properties: { shareQuota: 16 }
}

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${prefix}-env'
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: { customerId: logs.properties.customerId, sharedKey: logs.listKeys().primarySharedKey }
    }
  }
}

resource envStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: env
  name: 'lakedata'
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: share.name
      accessMode: 'ReadWrite'
    }
  }
}

resource app 'Microsoft.App/containerApps@2024-03-01' = if (deployApp) {
  name: appName
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${pullIdentity.id}': {} } }
  dependsOn: [ acrPull ]
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: { external: true, targetPort: 8090, transport: 'auto', allowInsecure: false }
      registries: [ { server: acr.properties.loginServer, identity: pullIdentity.id } ]
      secrets: [
        { name: 'spacerace-api-token', value: spaceraceApiToken }
        { name: 'lake-admin-token', value: adminToken }
        { name: 'lake-internal-key', value: empty(internalKey) ? 'unset-${uniqueString(resourceGroup().id)}' : internalKey }
        { name: 'alert-webhook', value: empty(alertWebhook) ? 'unset' : alertWebhook }
        { name: 'ceo-github-token', value: empty(ceoGithubToken) ? 'unset' : ceoGithubToken }
        { name: 'anthropic-api-key', value: empty(anthropicApiKey) ? 'unset' : anthropicApiKey }
      ]
    }
    template: {
      containers: [
        {
          name: 'lake'
          image: '${acr.properties.loginServer}/${image}'
          resources: { cpu: json('1.0'), memory: '2Gi' }
          env: [
            { name: 'SPACERACE_API_URL', value: spaceraceApiUrl }
            { name: 'SPACERACE_API_TOKEN', secretRef: 'spacerace-api-token' }
            { name: 'LAKE_ADMIN_TOKEN', secretRef: 'lake-admin-token' }
            { name: 'ANTHROPIC_API_KEY', secretRef: 'anthropic-api-key' }
            { name: 'SP_AGENT', value: empty(anthropicApiKey) ? '0' : spAgent }
            { name: 'CEO_AGENT', value: empty(anthropicApiKey) ? '0' : ceoAgent }
            { name: 'CEO_EVERY_TICKS', value: ceoEveryTicks }
            { name: 'CEO_GITHUB_TOKEN', secretRef: 'ceo-github-token' }
            { name: 'CEO_GITHUB_REPO', value: ceoGithubRepo }
            { name: 'CEO_OPERATOR', value: empty(anthropicApiKey) ? '0' : ceoOperator }
            { name: 'CEO_LIVE', value: ceoLive }
            { name: 'CEO_PULSE_TICKS', value: '40' }
            { name: 'CEO_PULSE', value: ceoPulse }
            { name: 'LAKE_INTERNAL_KEY', secretRef: 'lake-internal-key' }
            { name: 'LAKE_COMPANY_ID', value: companyId }
            { name: 'SPACERACE_COMPANY_ID', value: companyId }
            { name: 'LAKE_PRICE_PER_QUERY_USD', value: pricePerQueryUsd }
            { name: 'LAKE_FREE_TRIAL_QUERIES', value: freeTrialQueries }
            { name: 'LAKE_DATA_DIR', value: '/work' }          // live DuckDB files: local disk
            { name: 'LAKE_SNAPSHOT_DIR', value: '/data/snapshots' }      // snapshots: Azure Files share
            { name: 'LAKE_POLL_PERIOD_S', value: pollPeriodSeconds }
            { name: 'LAKE_ALERT_WEBHOOK', secretRef: 'alert-webhook' }
            { name: 'LAKE_PUBLIC_URL', value: 'https://${appName}.${env.properties.defaultDomain}' }
          ]
          volumeMounts: [ { volumeName: 'data', mountPath: '/data' } ]
          probes: [
            { type: 'Liveness', httpGet: { path: '/status', port: 8090 }, periodSeconds: 30, failureThreshold: 5 }
          ]
        }
      ]
      volumes: [
        // Holds snapshots only. The live database is on the replica's local disk.
        { name: 'data', storageType: 'AzureFile', storageName: envStorage.name, mountOptions: 'nobrl' }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

output acrName string = acr.name
output acrLoginServer string = acr.properties.loginServer
output lakeUrl string = 'https://${appName}.${env.properties.defaultDomain}'
