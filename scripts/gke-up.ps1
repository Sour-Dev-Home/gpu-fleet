#Requires -Version 7.2
<#
KEDA-scaled workers on the GKE Autopilot cluster (ADR 0034, ADR 0035, k8s/gke), then the cluster's destroy.

  ./scripts/tf-gke.ps1 apply tfplan          # first: the cluster (reviewed plan)
  ./scripts/gke-up.ps1                       # 12 echo jobs, watch, then destroy (Terraform's yes prompt)
  ./scripts/gke-up.ps1 -KeepCluster          # leave it running (it bills: KEDA's pods run while it exists)

Needs gcloud with gke-gcloud-auth-plugin, kubectl, helm, the unlocked `fleet` vault with FLEET_WORKER_TOKEN_GKE,
FLEET_WORKER_TOKEN_GKE_SCALER (role scaler; both registered with the broker) and FLEET_RESULTS_HOST. With -Jobs above
0 also FLEET_CLOUD_ADMIN_TOKEN and `aws login --profile fleet`.

The same rules as kind-up.ps1, plus: kubectl reaches the cluster only through its IAM-checked DNS endpoint; the
worker image is the one fleet-job runs and must be pinned by digest (there is no Binary Authorization); KEDA may
read Secrets only in its own namespace, where the scaler token lives; the context name (it holds the project ID)
is never printed, and is removed from kubeconfig after the destroy. Error output and Terraform's destroy plan DO
show the project ID, the node account and the endpoint host: redact them before pasting into docs.
#>
param(
  [ValidateRange(0, 500)][int]$Jobs = 12,
  [ValidatePattern('^[a-z0-9-]{1,40}$')][string]$Run = "gke-$((Get-Date).ToUniversalTime().ToString('yyyyMMddHHmm'))",
  [ValidateRange(0, 3600)][int]$WatchSeconds = 420,
  [string]$BrokerUrl = '',   # default: the fleet stack's service_url output
  [string]$WorkerImage = '', # default: the image fleet-job runs
  [switch]$KeepCluster,
  [string]$TfGke = ''        # the stack's wrapper; replaceable for the tests
)
$ErrorActionPreference = 'Stop'
$KedaChart = '2.21.1' # exact, and its images by digest: the chart pulls by tag with pullPolicy Always
$KedaImages = @{
  'image.keda.tag'             = '2.21.1@sha256:d09d92c0a310e3057a3c54df387b99abf2bf31352218dbe1adcb00e807886488'
  'image.metricsApiServer.tag' = '2.21.1@sha256:747e376b3e80dc4f72bf4f7043f47cc4cdb56f34b1aed9531789f474996e1c84'
  'image.webhooks.tag'         = '2.21.1@sha256:5f4b0b0f7831b9f53738be85e99449a1747a5effa970305fe602455ab0f4fcd3'
}
$Namespace = 'fleet'
$KedaNamespace = 'keda'
$Cluster = 'fleet-gke'
$Region = 'us-central1'
$KubeMinors = 34..36 # what KEDA 2.21 is tested on
$UrlPattern = '^https://[A-Za-z0-9.-]+(:\d+)?\z'
$HostPattern = '^[a-z0-9.-]+\z'
$ImagePattern = '^[a-z0-9.-]+-docker\.pkg\.dev/[a-z0-9._/-]+@sha256:[0-9a-f]{64}\z'
if (-not $TfGke) { $TfGke = Join-Path $PSScriptRoot 'tf-gke.ps1' }

function Assert-Ok([string]$what) { if ($LASTEXITCODE) { throw "$what failed (exit $LASTEXITCODE)." } }

function Read-Vault([string]$name) {
  $v = Get-Secret -Vault fleet -Name $name -AsPlainText
  if (-not $v) { throw "The fleet vault has no $name (docs/secrets.md)." }
  $v
}

function Send-Manifest([string]$what, [hashtable]$manifest, [switch]$ServerSide) {
  $extra = @(if ($ServerSide) { '--server-side' })
  $manifest | ConvertTo-Json -Depth 5 -Compress | kubectl --context $script:Context apply @extra -f -
  Assert-Ok $what
}

function Set-TokenSecret([string]$secretName, [string]$namespace, [string]$vaultName) {
  $tok = Read-Vault $vaultName
  $data = @{ token = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($tok)) }
  Send-Manifest -ServerSide "Creating the Secret $secretName" @{
    apiVersion = 'v1'; kind = 'Secret'; type = 'Opaque'
    metadata = @{ name = $secretName; namespace = $namespace }
    data = $data
  }
}

$destroyed = $false
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
  # 1. The cluster, through its DNS endpoint only. The context get-credentials just wrote, never an older one.
  gcloud container clusters get-credentials $Cluster --location $Region --dns-endpoint 2>&1 | Out-Null
  Assert-Ok "Getting credentials for $Cluster (is it applied? ./scripts/tf-gke.ps1)"
  $script:Context = "$(kubectl config current-context)".Trim()
  if ($script:Context -notlike "gke_*_${Region}_$Cluster") { throw "The current kubectl context is not $Cluster." }
  $server = (kubectl --context $script:Context version -o json | ConvertFrom-Json).serverVersion
  Assert-Ok 'Reaching the cluster'
  if ([int]("$($server.minor)" -replace '\D', '') -notin $KubeMinors) {
    throw "The cluster runs Kubernetes 1.$($server.minor); KEDA 2.21 is tested on 1.34-1.36 (ADR 0035)."
  }
  "cluster: $Cluster, Kubernetes $($server.gitVersion)"

  # Checked before anything is installed.
  Unlock-SecretStore
  if (-not $BrokerUrl) { $BrokerUrl = (& ./scripts/tf-fleet.ps1 output -raw service_url | Select-Object -Last 1).Trim() }
  if ($BrokerUrl -notmatch $UrlPattern) { throw 'The broker URL must be https://host[:port], with nothing after it.' }
  $resultsHost = Read-Vault FLEET_RESULTS_HOST
  if ($resultsHost -notmatch $HostPattern) { throw 'FLEET_RESULTS_HOST in the vault is not a plain host name.' }
  if (-not $WorkerImage) {
    $WorkerImage = gcloud run jobs describe fleet-job --region $Region `
      --format='value(spec.template.spec.template.spec.containers[0].image)'
    Assert-Ok 'Reading the image fleet-job runs'
  }
  if ("$WorkerImage" -notmatch $ImagePattern) {
    throw 'The worker image must be an Artifact Registry image pinned by @sha256 digest (ADR 0035).'
  }

  # 2. KEDA: its code reads Secrets only in its own namespace and it cannot list Secrets anywhere else. Its RBAC
  # still allows a GET by name cluster-wide (ADR 0035 accepts that).
  helm repo add kedacore https://kedacore.github.io/charts --force-update | Out-Null
  Assert-Ok 'helm repo add'
  $pins = @($KedaImages.GetEnumerator() | Sort-Object Key | ForEach-Object { '--set'; "$($_.Key)=$($_.Value)" })
  helm --kube-context $script:Context upgrade --install keda kedacore/keda --namespace $KedaNamespace `
    --create-namespace --version $KedaChart --set permissions.operator.restrict.secret=true @pins --wait --timeout 10m
  Assert-Ok 'The KEDA install'
  "KEDA: $((helm --kube-context $script:Context list -n $KedaNamespace -o json | ConvertFrom-Json).app_version)"

  # 3. The namespace, the tokens (each in the namespace of the one thing that reads it), the ConfigMap.
  kubectl --context $script:Context apply -f k8s/worker/namespace.yaml
  Assert-Ok 'Creating the namespace'
  Set-TokenSecret fleet-worker-token $Namespace FLEET_WORKER_TOKEN_GKE
  Set-TokenSecret fleet-scaler-token $KedaNamespace FLEET_WORKER_TOKEN_GKE_SCALER
  Send-Manifest 'Creating the ConfigMap' @{
    apiVersion = 'v1'; kind = 'ConfigMap'
    metadata = @{ name = 'fleet-worker'; namespace = $Namespace }
    data = @{ FLEET_BROKER_URL = $BrokerUrl; FLEET_RESULTS_HOST = $resultsHost }
  }

  # 4. The ScaledJob.
  $rendered = (kubectl kustomize k8s/gke | Out-String)
  Assert-Ok 'kubectl kustomize'
  $rendered = $rendered.Replace('${FLEET_BROKER_URL}', $BrokerUrl).Replace('${FLEET_WORKER_IMAGE}', $WorkerImage)
  if ($rendered -match '\$\{') { throw 'A placeholder is left in the rendered manifests: nothing applied.' }
  $rendered | kubectl --context $script:Context apply -f -
  Assert-Ok 'Applying k8s/gke'

  # 5. Work, then watch.
  if ($Jobs -gt 0) {
    $bucket = $resultsHost -replace '\.s3[.-].*$', ''
    try {
      $env:FLEET_BROKER_URL = $BrokerUrl
      $env:FLEET_ADMIN_TOKEN = Read-Vault FLEET_CLOUD_ADMIN_TOKEN
      $aws = aws configure export-credentials --profile fleet --format process | ConvertFrom-Json
      Assert-Ok 'Reading the AWS login (run: aws login --profile fleet)'
      $env:AWS_ACCESS_KEY_ID, $env:AWS_SECRET_ACCESS_KEY, $env:AWS_SESSION_TOKEN =
        $aws.AccessKeyId, $aws.SecretAccessKey, $aws.SessionToken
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
  $warned = $false
  while (((Get-Date) - $start).TotalSeconds -lt $WatchSeconds) {
    $pods = @(kubectl --context $script:Context get pods -n $Namespace -l app=fleet-worker --no-headers)
    if ($LASTEXITCODE -and -not $warned) { 'Listing the pods failed (login expired?): the counts below may be zeros.'; $warned = $true }
    $count = { param($pattern) @($pods | Where-Object { $_ -match $pattern }).Count }
    '{0,4}s  pending {1}  running {2}  completed {3}  failed {4}' -f [int]((Get-Date) - $start).TotalSeconds,
      (& $count '\sPending\s'), (& $count '\sRunning\s'), (& $count '\sCompleted\s'),
      (& $count '\s(Error|Failed|CrashLoopBackOff|ImagePullBackOff|ErrImagePull|CreateContainerConfigError)\s')
    Start-Sleep 20
  }

  # 6. The destroy, unless asked to keep the cluster. Nothing may outlive it: no load balancer, no disk. A failed
  # listing stops here too: an empty answer from an expired login is not "nothing left".
  if ($KeepCluster) {
    "Kept $Cluster. It bills while it exists (KEDA's pods): ./scripts/tf-gke.ps1 destroy when done."
    $destroyed = $true # nothing to warn about: keeping it was asked for
    return
  }
  $kinds = @('pvc', 'pv', 'ingress')
  $gateway = @(kubectl --context $script:Context get crd gateways.gateway.networking.k8s.io --ignore-not-found -o name)
  Assert-Ok 'Checking for the Gateway API'
  if ($gateway) { $kinds += 'gateways.gateway.networking.k8s.io' }
  $leftovers = @(kubectl --context $script:Context get ($kinds -join ',') -A -o name)
  Assert-Ok 'Listing what would outlive the cluster'
  $types = @(kubectl --context $script:Context get svc -A --no-headers -o custom-columns=TYPE:.spec.type)
  Assert-Ok 'Listing the services'
  $leftovers = @($leftovers | Where-Object { $_ }) + @($types | Where-Object { $_ -match 'LoadBalancer' })
  if ($leftovers.Count -gt 0) {
    throw "$($leftovers.Count) load balancer(s), ingress(es) or disk(s) would outlive the cluster: delete them first."
  }
  'Destroying the cluster (Terraform asks for yes):'
  & $TfGke destroy
  Assert-Ok 'The destroy'
  $destroyed = $true
  foreach ($what in 'context', 'cluster', 'user') { kubectl config "delete-$what" $script:Context | Out-Null } # all three are named after the project ID
} finally {
  Pop-Location
  if (-not $destroyed) { "$Cluster may still be running and billing: ./scripts/tf-gke.ps1 destroy" }
}
