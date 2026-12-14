// Space-fiber CEO: Claude Code (Fable 5.2) as a long-lived agent that spawns throwaway agents (agents/spawn.py).
// Reuses the registry, pull identity, Container Apps environment and file share created by infra/lake.bicep.
// Deploy with infra/deploy-ceo.sh. No ingress; watch it through the terminal and `az containerapp logs`.
param location string = resourceGroup().location
param prefix string = 'spacefiber'
param image string
@secure()
param anthropicApiKey string
@secure()
param githubToken string
@secure()
param internalKey string
@secure()
@description('Team token, used only for the spacerace MCP server (free tools are allowlisted).')
param spaceraceApiToken string
param lakeUrl string
param githubRepo string = 'popCoffee/space-fiber'
param spaceraceApiUrl string = 'https://space-race.durableintel.com'
@description('Seconds between CEO cycles.')
param cycleSeconds string = '600'
@description('Branch the CEO checks out each cycle.')
param branch string = 'main'

var suffix = uniqueString(resourceGroup().id)

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: '${prefix}acr${suffix}' }
resource pullIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-lake-pull' }
resource env 'Microsoft.App/managedEnvironments@2024-03-01' existing = { name: '${prefix}-env' }

resource ceo 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${prefix}-ceo'
  location: location
  identity: { type: 'SystemAssigned,UserAssigned', userAssignedIdentities: { '${pullIdentity.id}': {} } }
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      activeRevisionsMode: 'Single'
      registries: [ { server: acr.properties.loginServer, identity: pullIdentity.id } ]
      secrets: [
        { name: 'anthropic-api-key', value: anthropicApiKey }
        { name: 'github-token', value: githubToken }
        { name: 'lake-internal-key', value: internalKey }
        { name: 'spacerace-api-token', value: spaceraceApiToken }
      ]
    }
    template: {
      containers: [
        {
          name: 'ceo'
          image: '${acr.properties.loginServer}/${image}'
          resources: { cpu: json('2.0'), memory: '4Gi' }
          env: [
            { name: 'ANTHROPIC_API_KEY', secretRef: 'anthropic-api-key' }
            { name: 'GH_TOKEN', secretRef: 'github-token' }
            { name: 'LAKE_INTERNAL_KEY', secretRef: 'lake-internal-key' }
            { name: 'LAKE_PUBLIC_URL', value: lakeUrl }
            { name: 'SPACERACE_API_URL', value: spaceraceApiUrl }
            { name: 'SPACERACE_API_TOKEN', secretRef: 'spacerace-api-token' }
            { name: 'CEO_GITHUB_REPO', value: githubRepo }
            { name: 'CEO_REPO', value: '/work/repo/agent-system' }
            { name: 'CEO_DATA_DIR', value: '/data/ceo' }
            { name: 'CEO_CYCLE_SECONDS', value: cycleSeconds }
            { name: 'CEO_BRANCH', value: branch }
            { name: 'CEO_AGENT_JOB', value: '${prefix}-agent' }
            { name: 'AZURE_SUBSCRIPTION_ID', value: subscription().subscriptionId }
            { name: 'AZURE_RESOURCE_GROUP', value: resourceGroup().name }
          ]
          volumeMounts: [ { volumeName: 'data', mountPath: '/data' } ]
        }
      ]
      volumes: [
        { name: 'data', storageType: 'AzureFile', storageName: 'lakedata', mountOptions: 'nobrl,uid=1000,gid=1000,dir_mode=0777,file_mode=0777' }
      ]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

// Throwaway agents run as executions of this job: each in its own container, billed only while it runs, and untouched
// when the CEO restarts. Same image; scripts/agent-job.sh claims one queued task from the file share and exits.
resource agentJob 'Microsoft.App/jobs@2024-03-01' = {
  name: '${prefix}-agent'
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${pullIdentity.id}': {} } }
  properties: {
    environmentId: env.id
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 3600
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: [ { server: acr.properties.loginServer, identity: pullIdentity.id } ]
      secrets: [
        { name: 'anthropic-api-key', value: anthropicApiKey }
        { name: 'github-token', value: githubToken }
        { name: 'lake-internal-key', value: internalKey }
        { name: 'spacerace-api-token', value: spaceraceApiToken }
      ]
    }
    template: {
      containers: [
        {
          name: 'agent'
          image: '${acr.properties.loginServer}/${image}'
          command: [ '/usr/local/bin/agent-job.sh' ]
          resources: { cpu: json('1.0'), memory: '2Gi' }
          env: [
            { name: 'ANTHROPIC_API_KEY', secretRef: 'anthropic-api-key' }
            { name: 'GH_TOKEN', secretRef: 'github-token' }
            { name: 'LAKE_INTERNAL_KEY', secretRef: 'lake-internal-key' }
            { name: 'SPACERACE_API_TOKEN', secretRef: 'spacerace-api-token' }
            { name: 'LAKE_PUBLIC_URL', value: lakeUrl }
            { name: 'SPACERACE_API_URL', value: spaceraceApiUrl }
            { name: 'CEO_GITHUB_REPO', value: githubRepo }
            { name: 'CEO_REPO', value: '/work/repo/agent-system' }
            { name: 'CEO_DATA_DIR', value: '/data/ceo' }
          ]
          volumeMounts: [ { volumeName: 'data', mountPath: '/data' } ]
        }
      ]
      volumes: [
        { name: 'data', storageType: 'AzureFile', storageName: 'lakedata', mountOptions: 'nobrl,uid=1000,gid=1000,dir_mode=0777,file_mode=0777' }
      ]
    }
  }
}

// The CEO may start executions of the agent job, and nothing else (Contributor scoped to this one job).
resource ceoStartsJobs 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(agentJob.id, ceo.id, 'contributor')
  scope: agentJob
  properties: {
    principalId: ceo.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'b24988ac-6180-42a0-ab88-20f7382dd24c')
  }
}
