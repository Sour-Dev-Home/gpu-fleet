#Requires -Version 7.2
<#
Kubernetes workers in the local kind cluster, scaled by KEDA from the cloud broker's GET /queue (ADR 0034, k8s/).

  ./scripts/kind-up.ps1                      # reuse the cluster, enqueue 12 echo jobs, watch pods come and go
  ./scripts/kind-up.ps1 -Recreate            # delete and recreate the cluster from k8s/kind/cluster.yaml
  ./scripts/kind-up.ps1 -Jobs 0 -WatchSeconds 0   # set up only

Needs Docker Desktop, kind, kubectl, helm, the unlocked `fleet` vault with FLEET_WORKER_TOKEN_KIND,
FLEET_WORKER_TOKEN_KIND_SCALER (role scaler, both registered with the broker: docs/secrets.md) and FLEET_RESULTS_HOST.
With -Jobs above 0 also FLEET_CLOUD_ADMIN_TOKEN and `aws login --profile fleet` (the enqueue uploads inputs).

Order matters: KEDA, then the namespace, the Secrets and the ConfigMap, then the ScaledJob. A pod whose Secret is
missing waits in CreateContainerConfigError, and KEDA counts it as running. Tokens reach kubectl only through stdin,
never on a command line. The broker URL is live, so it is filled into the rendered manifests here, never committed.
Every kubectl and helm call names the kind-fleet context, so a context switch mid-run cannot send anything elsewhere.
#>
param(
  [ValidateRange(0, 500)][int]$Jobs = 12,
  [ValidatePattern('^[a-z0-9-]{1,40}$')][string]$Run = "kind-$((Get-Date).ToUniversalTime().ToString('yyyyMMddHHmm'))",
  [ValidateRange(0, 3600)][int]$WatchSeconds = 360,
  [string]$BrokerUrl = '', # default: the fleet stack's service_url output
  [switch]$Recreate
)
$ErrorActionPreference = 'Stop'
$KedaChart = '~2.21.0' # the KEDA minor ADR 0034 names; patch releases may move
$Namespace = 'fleet'
$Context = 'kind-fleet'
$UrlPattern = '^https://[A-Za-z0-9.-]+(:\d+)?\z' # a host only: no path, no credentials, nothing YAML-special
$HostPattern = '^[a-z0-9.-]+\z'

function Assert-Ok([string]$what) { if ($LASTEXITCODE) { throw "$what failed (exit $LASTEXITCODE)." } }

function Read-Vault([string]$name) {
  $v = Get-Secret -Vault fleet -Name $name -AsPlainText
  if (-not $v) { throw "The fleet vault has no $name (docs/secrets.md)." }
  $v
}

# JSON is YAML, and ConvertTo-Json escapes every value: nothing in a vault value can add a key.
function Send-Manifest([string]$what, [hashtable]$manifest, [switch]$ServerSide) {
  $extra = @(if ($ServerSide) { '--server-side' }) # no copy in last-applied-configuration; @() keeps it an array
  $manifest | ConvertTo-Json -Depth 5 -Compress | kubectl --context $Context apply @extra -f -
  Assert-Ok $what
}

function Set-TokenSecret([string]$secretName, [string]$vaultName) {
  $tok = Read-Vault $vaultName
  $data = @{ token = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($tok)) }
  $tok = $null
  Send-Manifest -ServerSide "Creating the Secret $secretName" @{
    apiVersion = 'v1'; kind = 'Secret'; type = 'Opaque'
    metadata = @{ name = $secretName; namespace = $Namespace }
    data = $data
  }
}

Push-Location (Split-Path $PSScriptRoot -Parent)
try {
  # 1. The cluster, pinned to the Kubernetes version KEDA supports.
  $pinned = [regex]::Match((Get-Content k8s/kind/cluster.yaml -Raw), 'kindest/node:(v\d+\.\d+)\.').Groups[1].Value
  if (-not $pinned) { throw 'k8s/kind/cluster.yaml pins no kindest/node version.' }
  $exists = @(kind get clusters) -contains 'fleet'
  if ($exists -and $Recreate) {
    kind delete cluster --name fleet
    Assert-Ok 'kind delete cluster'
    $exists = $false
  }
  if (-not $exists) {
    kind create cluster --config k8s/kind/cluster.yaml
    Assert-Ok 'kind create cluster'
  }
  $node = kubectl --context $Context get nodes -o jsonpath='{.items[0].status.nodeInfo.kubeletVersion}'
  if (-not "$node".StartsWith("$pinned.")) {
    throw "The cluster runs $node, not $pinned (k8s/kind/cluster.yaml). Run again with -Recreate."
  }
  "node: $node"

  # Checked before anything is built or installed.
  Unlock-SecretStore
  if (-not $BrokerUrl) { $BrokerUrl = (& ./scripts/tf-fleet.ps1 output -raw service_url | Select-Object -Last 1).Trim() }
  if ($BrokerUrl -notmatch $UrlPattern) { throw 'The broker URL must be https://host[:port], with nothing after it.' }
  $resultsHost = Read-Vault FLEET_RESULTS_HOST
  if ($resultsHost -notmatch $HostPattern) { throw 'FLEET_RESULTS_HOST in the vault is not a plain host name.' }

  # 2. The worker image, loaded into the node (never pushed). Uncommitted worker changes are marked in the tag.
  $sha = git rev-parse --short HEAD
  Assert-Ok 'git rev-parse'
  $dirty = git status --porcelain -- worker
  Assert-Ok 'git status'
  $image = "fleet-worker:k-$sha$(if ($dirty) { '-dirty' })"
  docker build -t $image worker
  Assert-Ok 'docker build'
  kind load docker-image $image --name fleet
  Assert-Ok 'kind load docker-image'

  # 3. KEDA, and with it the ScaledJob and TriggerAuthentication kinds.
  helm repo add kedacore https://kedacore.github.io/charts --force-update | Out-Null
  Assert-Ok 'helm repo add'
  helm --kube-context $Context upgrade --install keda kedacore/keda --namespace keda --create-namespace `
    --version $KedaChart --wait --timeout 5m
  Assert-Ok 'The KEDA install'
  "KEDA: $((helm --kube-context $Context list -n keda -o json | ConvertFrom-Json).app_version)"

  # 4. The namespace, then everything the ScaledJob references.
  kubectl --context $Context apply -f k8s/worker/namespace.yaml
  Assert-Ok 'Creating the namespace'
  Set-TokenSecret fleet-worker-token FLEET_WORKER_TOKEN_KIND
  Set-TokenSecret fleet-scaler-token FLEET_WORKER_TOKEN_KIND_SCALER
  Send-Manifest 'Creating the ConfigMap' @{
    apiVersion = 'v1'; kind = 'ConfigMap'
    metadata = @{ name = 'fleet-worker'; namespace = $Namespace }
    data = @{ FLEET_BROKER_URL = $BrokerUrl; FLEET_RESULTS_HOST = $resultsHost }
  }

  # 5. The ScaledJob, with the placeholders filled in (both values were checked against strict patterns above).
  $rendered = (kubectl kustomize k8s/worker | Out-String)
  Assert-Ok 'kubectl kustomize'
  $rendered = $rendered.Replace('${FLEET_BROKER_URL}', $BrokerUrl).Replace('${FLEET_WORKER_IMAGE}', $image)
  if ($rendered -match '\$\{') { throw 'A placeholder is left in the rendered manifests: nothing applied.' }
  $rendered | kubectl --context $Context apply -f -
  Assert-Ok 'Applying k8s/worker'

  # 6. Work, then watch. The credentials live in this process's environment only for the enqueue.
  if ($Jobs -gt 0) {
    $bucket = $resultsHost -replace '\.s3[.-].*$', ''
    try {
      $env:FLEET_BROKER_URL = $BrokerUrl
      $env:FLEET_ADMIN_TOKEN = Read-Vault FLEET_CLOUD_ADMIN_TOKEN
      $aws = aws configure export-credentials --profile fleet --format process | ConvertFrom-Json
      Assert-Ok 'Reading the AWS login (run: aws login --profile fleet)'
      $env:AWS_ACCESS_KEY_ID, $env:AWS_SECRET_ACCESS_KEY, $env:AWS_SESSION_TOKEN =
        $aws.AccessKeyId, $aws.SecretAccessKey, $aws.SessionToken
      # botocore pairs the env credentials with this; one left from an earlier session makes the fresh keys look
      # expired ("refreshed credentials are still expired", a RuntimeError on the first S3 call).
      Remove-Item env:AWS_CREDENTIAL_EXPIRATION -ErrorAction SilentlyContinue
      $aws = $null
      uv run --project broker fleet-enqueue --demo $Jobs --run $Run --data-class open --upload-inputs $bucket
      Assert-Ok 'fleet-enqueue'
    } finally {
      Remove-Item env:FLEET_BROKER_URL, env:FLEET_ADMIN_TOKEN, env:AWS_ACCESS_KEY_ID, env:AWS_SECRET_ACCESS_KEY, `
        env:AWS_SESSION_TOKEN, env:AWS_CREDENTIAL_EXPIRATION -ErrorAction SilentlyContinue
    }
  }
  $start = Get-Date
  while (((Get-Date) - $start).TotalSeconds -lt $WatchSeconds) {
    $pods = @(kubectl --context $Context get pods -n $Namespace -l app=fleet-worker --no-headers 2>$null)
    $count = { param($pattern) @($pods | Where-Object { $_ -match $pattern }).Count }
    '{0,4}s  running {1}  completed {2}  failed {3}' -f [int]((Get-Date) - $start).TotalSeconds,
      (& $count '\sRunning\s'), (& $count '\sCompleted\s'),
      (& $count '\s(Error|Failed|CrashLoopBackOff|ImagePullBackOff|ErrImageNeverPull|CreateContainerConfigError)\s')
    Start-Sleep 20
  }
  "Done. Pods: kubectl --context $Context get pods -n $Namespace. Logs: kubectl --context $Context logs -n $Namespace <pod>."
} finally {
  Pop-Location
}
