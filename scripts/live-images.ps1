# Reads the image digests the live Cloud Run services run (ADR 0058, Q16). Dot-sourced by tf-fleet.ps1 (every plan) and by
# registry.ps1: this file is the one place the reads are written down. PowerShell 7 and 5.1.
#
# Why: the stack's image variables default to null, and null plans a DESTROY of that service (count = var.x == null ? 0 : 1);
# a stale digest plans a rollback. So a plan always starts from what is running.
#
# Regions: the services live in var.region; the job in coalesce(var.job_region, var.region) (infra/gcp/fleet/job.tf).
# Same precedence as Terraform: a -var argument, then the wrapper's own -var flags, then TF_VAR_*, then the default.

$script:DefaultRegion = 'us-central1'
$script:LiveImageSpecs = [ordered]@{
  broker     = @{ Var = 'TF_VAR_broker_image';     Kind = 'service'; Args = @('run', 'services', 'describe', 'fleet-broker', '--region', '{region}', '--format=value(spec.template.spec.containers[0].image)') }
  killswitch = @{ Var = 'TF_VAR_killswitch_image'; Kind = 'service'; Args = @('run', 'services', 'describe', 'fleet-killswitch', '--region', '{region}', '--format=value(spec.template.spec.containers[0].image)') }
  job        = @{ Var = 'TF_VAR_job_image';        Kind = 'job';     Args = @('run', 'jobs', 'describe', 'fleet-job', '--region', '{region}', '--format=value(spec.template.spec.template.spec.containers[0].image)') }
}

function Find-VarValue {
  # The last value given for a Terraform variable in `-var name=value` / `-var=name=value` arguments, or $null.
  param([Parameter(Mandatory)][string]$Name, [string[]]$TfArgs = @())
  $found = $null
  for ($i = 0; $i -lt $TfArgs.Count; $i++) {
    $pair = $null
    if ($TfArgs[$i] -ceq '-var' -and ($i + 1) -lt $TfArgs.Count) { $pair = $TfArgs[$i + 1] }
    elseif ($TfArgs[$i].StartsWith('-var=')) { $pair = $TfArgs[$i].Substring(5) }
    if ($pair -and $pair.StartsWith("$Name=")) { $found = $pair.Substring($Name.Length + 1) }
  }
  $found
}

function Get-LiveRegion {
  # 'service' (broker, kill switch) -> region; 'job' -> job_region, else region. $LiveVars are the wrapper's own 'name=value' flags.
  param([Parameter(Mandatory)][ValidateSet('service', 'job')][string]$Kind, [string[]]$TfArgs = @(), [string[]]$LiveVars = @())
  $lookup = {
    param($name)
    $v = Find-VarValue -Name $name -TfArgs $TfArgs
    if (-not $v) { $v = Find-VarValue -Name $name -TfArgs @($LiveVars | ForEach-Object { '-var'; $_ }) }
    if (-not $v) { $v = [Environment]::GetEnvironmentVariable("TF_VAR_$name") }
    $v
  }
  $region = & $lookup 'region'
  if (-not $region) { $region = $script:DefaultRegion }
  if ($Kind -eq 'job') {
    $jobRegion = & $lookup 'job_region'
    if ($jobRegion) { return $jobRegion }
  }
  $region
}

function Read-LiveImage {
  # One digest from the running service; throws when gcloud fails or prints nothing.
  param(
    [Parameter(Mandatory)][ValidateSet('broker', 'killswitch', 'job')][string]$Which,
    [string[]]$TfArgs = @(), [string[]]$LiveVars = @()
  )
  $spec = $script:LiveImageSpecs[$Which]
  $region = Get-LiveRegion -Kind $spec.Kind -TfArgs $TfArgs -LiveVars $LiveVars
  $gcloudArgs = @($spec.Args | ForEach-Object { $_ -replace '\{region\}', $region })
  $out = & gcloud @gcloudArgs
  if ($LASTEXITCODE -ne 0) { throw "could not read the live $Which image (gcloud exit $LASTEXITCODE); refusing to plan, because an empty image variable plans a destroy of that service" }
  $text = (($out | ForEach-Object { "$_" }) -join "`n").Trim()
  if (-not $text) { throw "the live $Which image is empty; refusing to plan, because an empty image variable plans a destroy of that service" }
  $text
}

function Test-ImageVarGiven {
  # True when the caller already chose this image: the env var is set, or the plan arguments carry -var <name>=...
  param([Parameter(Mandatory)][string]$Which, [string[]]$TfArgs = @())
  $var = $script:LiveImageSpecs[$Which].Var
  if ([Environment]::GetEnvironmentVariable($var)) { return $true }
  $name = "${Which}_image="
  for ($i = 0; $i -lt $TfArgs.Count; $i++) {
    if ($TfArgs[$i] -ceq '-var' -and ($i + 1) -lt $TfArgs.Count -and $TfArgs[$i + 1].StartsWith($name)) { return $true }
    if ($TfArgs[$i].StartsWith("-var=$name")) { return $true }
  }
  $false
}

function Set-LiveImageEnv {
  # Fills each TF_VAR_*_image the caller did not set, from the running service. Reads everything first, so a failure
  # leaves the environment untouched. Returns the names it set.
  param([string[]]$TfArgs = @(), [string[]]$LiveVars = @())
  $found = [ordered]@{}
  foreach ($k in $script:LiveImageSpecs.Keys) {
    if (-not (Test-ImageVarGiven -Which $k -TfArgs $TfArgs)) { $found[$k] = Read-LiveImage -Which $k -TfArgs $TfArgs -LiveVars $LiveVars }
  }
  foreach ($k in $found.Keys) { [Environment]::SetEnvironmentVariable($script:LiveImageSpecs[$k].Var, $found[$k]) }
  @($found.Keys | ForEach-Object { $script:LiveImageSpecs[$_].Var })
}
