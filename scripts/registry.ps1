<#
Adds or removes worker tokens in the broker's live token registry and plans the change (ADR 0058, ADR 0045).

  ./scripts/new-worker-token.ps1 -Name laptop -Clearance footage,derived,open     # first: the token goes to the vault
  ./scripts/registry.ps1 add laptop -Clearance footage,derived,open
  ./scripts/registry.ps1 add friend1,friend2 -Clearance open -MaxLeases 1
  ./scripts/registry.ps1 remove colab2
  ./scripts/registry.ps1 add laptop -Clearance open -DryRun                        # show the plan, change nothing

What it does:
  1. Reads the registry the broker SERVES: the version pinned in tf-fleet.ps1, via `gcloud secrets versions access`.
     The vault's FLEET_WORKER_TOKENS copy is never read (it goes stale).
  2. Prints the changes (names, clearance, role: never tokens or hashes) and asks to confirm (-Yes skips the prompt).
  3. Adds the new registry as a Secret Manager version through stdin, sets the pin in tf-fleet.ps1 to its number,
     reads the live image digests so the plan does not destroy the broker, kill switch or job, and runs
     `tf-fleet.ps1 plan "-out=tfplan"`.
  4. Reads the plan: unless the only change is the FLEET_WORKER_TOKENS version on the broker service it refuses, deletes
     tfplan and puts the pin back.
It never applies and never commits: review the plan (infra-reviewer), run `./scripts/tf-fleet.ps1 apply tfplan`, then
ship the one-line pin change as a PR. Needs gcloud logged in, terraform, and the `fleet` vault.
-Clearance, -Role and -MaxLeases apply to every name given to `add`; existing entries are left exactly as they are.
#>
param(
  [Parameter(Mandatory, Position = 0)][ValidateSet('add', 'remove')][string]$Action,
  [Parameter(Mandatory, Position = 1)][string[]]$Name,
  [ValidateSet('footage', 'derived', 'open')][string[]]$Clearance,
  [ValidateSet('worker', 'scaler', 'viewer')][string]$Role = 'worker',
  [ValidateRange(1, 1000)][int]$MaxLeases,
  [switch]$Yes,
  [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'registry-lib.ps1')

$repo = Split-Path -Parent $PSScriptRoot
$stack = Join-Path $repo 'infra/gcp/fleet'
$region = 'us-central1'
$secret = 'fleet-worker-tokens'

function Invoke-Native {
  param([string]$What, [scriptblock]$Command)
  $out = & $Command
  if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)" }
  ($out | ForEach-Object { "$_" }) -join "`n"
}

$ports = @{
  ReadRegistry = { param($v) Invoke-Native 'gcloud secrets versions access' { gcloud secrets versions access "$v" "--secret=$secret" } }
  GetToken     = { param($n) Get-Secret -Vault fleet -Name $n -AsPlainText -ErrorAction SilentlyContinue }
  Confirm      = { param($q) (Read-Host $q) -in @('y', 'Y', 'yes') }
  AddVersion   = {
    param($json)   # stdin only: the registry never reaches argv or a file
    $out = $json | & gcloud secrets versions add $secret '--data-file=-' '--format=value(name)'
    if ($LASTEXITCODE -ne 0) { throw "gcloud secrets versions add failed (exit $LASTEXITCODE)" }
    ("$out").Trim().Split('/')[-1]
  }
  LiveImages   = {
    @{
      broker     = Invoke-Native 'gcloud run services describe fleet-broker' { gcloud run services describe fleet-broker --region $region '--format=value(spec.template.spec.containers[0].image)' }
      killswitch = Invoke-Native 'gcloud run services describe fleet-killswitch' { gcloud run services describe fleet-killswitch --region $region '--format=value(spec.template.spec.containers[0].image)' }
      job        = Invoke-Native 'gcloud run jobs describe fleet-job' { gcloud run jobs describe fleet-job --region $region '--format=value(spec.template.spec.template.spec.containers[0].image)' }
    }
  }
  Plan         = { & (Join-Path $PSScriptRoot 'tf-fleet.ps1') plan '-out=tfplan'; $LASTEXITCODE }
  ShowPlan     = { Invoke-Native 'terraform show' { terraform "-chdir=$stack" show -json tfplan } }
  RemovePlan   = { Remove-Item (Join-Path $stack 'tfplan') -Force -ErrorAction SilentlyContinue }
}

try {
  $splat = @{
    Action = $Action; Names = $Name; TfFleetPath = (Join-Path $PSScriptRoot 'tf-fleet.ps1'); Ports = $ports
    Clearance = $Clearance; Role = $Role; Yes = $Yes; DryRun = $DryRun
  }
  if ($PSBoundParameters.ContainsKey('MaxLeases')) { $splat.MaxLeases = $MaxLeases }
  [void](Invoke-RegistryChange @splat)
} catch {
  [Console]::Error.WriteLine("registry.ps1: $($_.Exception.Message)")
  exit 1
}
