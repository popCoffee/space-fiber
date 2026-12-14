// Generic Space-fiber container app: one tool, one container, on the shared Container Apps environment.
// Used by infra/deploy-app.sh for every folder in infra/apps/. Reuses the registry, pull identity, environment and
// file share created by infra/lake.bicep. Secrets become Container App secrets (never baked into the image).
param location string = resourceGroup().location
param prefix string = 'spacefiber'
param name string
param image string
param cpu string = '0.5'
param memory string = '1Gi'
@description('0 = no ingress. Otherwise the port the app listens on (gets a public HTTPS URL).')
param port int = 0
param command array = []
@description('Plain environment variables: {"NAME": "value"}.')
param env object = {}
@secure()
@description('Secret environment variables: {"NAME": "value"}. Stored as Container App secrets.')
param secretEnv object = {}
@description('Mount the shared file share at /data (use /data/<name>/ for your files).')
param mountData bool = true
@description('Anything that sends game orders or writes shared state must stay at 1.')
param replicas int = 1

var suffix = uniqueString(resourceGroup().id)
var secretItems = items(secretEnv)
var plainEnv = [for e in items(env): { name: e.key, value: string(e.value) }]
var secretRefs = [for s in secretItems: { name: s.key, secretRef: toLower(replace(s.key, '_', '-')) }]

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: '${prefix}acr${suffix}' }
resource pullIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = { name: '${prefix}-lake-pull' }
resource cae 'Microsoft.App/managedEnvironments@2024-03-01' existing = { name: '${prefix}-env' }

resource app 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${prefix}-${name}'
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${pullIdentity.id}': {} } }
  properties: {
    managedEnvironmentId: cae.id
    configuration: {
      activeRevisionsMode: 'Single'
      registries: [ { server: acr.properties.loginServer, identity: pullIdentity.id } ]
      secrets: [for s in secretItems: { name: toLower(replace(s.key, '_', '-')), value: s.value }]
      ingress: port == 0 ? null : { external: true, targetPort: port, transport: 'auto' }
    }
    template: {
      containers: [
        {
          name: name
          image: '${acr.properties.loginServer}/${image}'
          command: empty(command) ? null : command
          resources: { cpu: json(cpu), memory: memory }
          env: concat(plainEnv, secretRefs)
          volumeMounts: mountData ? [ { volumeName: 'data', mountPath: '/data' } ] : []
        }
      ]
      volumes: mountData ? [ { name: 'data', storageType: 'AzureFile', storageName: 'lakedata', mountOptions: 'nobrl,uid=1000,gid=1000,dir_mode=0777,file_mode=0777' } ] : []
      scale: { minReplicas: replicas, maxReplicas: replicas }
    }
  }
}

output fqdn string = port == 0 ? '' : app.properties.configuration.ingress.fqdn
