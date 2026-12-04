<#
Runs Terraform on the live Google Cloud stack (infra/gcp/fleet) with the flags the live deployment needs (ADR 0032).

  ./scripts/tf-fleet.ps1 plan "-out=tfplan"
  ./scripts/tf-fleet.ps1 apply tfplan
  ./scripts/tf-fleet.ps1 plan "-out=tfplan" -var "broker_image=<registry>/broker@sha256:<digest>"
  ./scripts/tf-fleet.ps1 output -raw service_url

Why: the live stack is applied with grafana_export=true and worker_token_registry=true, but both default to false
(a fresh clone must plan without Grafana values). A bare `terraform plan` here therefore plans a TEARDOWN of the Grafana
export and of the token registry. This wrapper is the one place the live flags are written down.

The -var flags go only on plan, apply, destroy and import; other subcommands (output, state, init, ...) get none.
Your own arguments are passed through (`plan -out tfplan` works). `apply` takes only a saved plan (an existing
file in the stack directory) and gets no -var, since a saved plan carries its variables; any other apply is refused. `destroy -auto-approve` is refused. Quote -flag=name.ext arguments (PowerShell splits at the dot).
Every `plan` reads the live image digests of the broker, kill switch and job itself and refuses if one cannot be read
(scripts/live-images.ps1); a TF_VAR_broker_image / killswitch_image / job_image you set (or a -var for it) is kept.
Secrets come from the `fleet` vault via with-secrets.ps1 and exist only as environment variables for that process.
#>
# No param() block on purpose: with one, PowerShell binds `-out` to its common parameters -OutVariable/-OutBuffer
# ("parameter 'out' is ambiguous"). The automatic $args passes every argument through untouched.
$TfArgs = [string[]]@($args)
$ErrorActionPreference = 'Stop'

# The live flags: single source of truth. Change them here when the live stack changes.
$LiveVars = @(
  'grafana_export=true',
  'worker_token_registry=true',
  # The fleet-worker-tokens version the broker serves (ADR 0045): bump it in a PR after adding a version. An urgent
  # revoke can plan first with `-var worker_registry_version=<n>` (a later -var wins), then record it here.
  'worker_registry_version=13'
)
# Vault entries the stack's variables read.
$SecretNames = @(
  'TF_VAR_project_id', 'TF_VAR_alert_email', 'TF_VAR_billing_account',
  'TF_VAR_grafana_otlp_endpoint', 'TF_VAR_grafana_instance_id'
)
$VarSubcommands = @('plan', 'apply', 'destroy', 'import')

$repo = Split-Path -Parent $PSScriptRoot
$stack = Join-Path $repo 'infra/gcp/fleet'
$here = (Get-Location).ProviderPath
if (-not (Test-Path (Join-Path $stack 'main.tf')) -or
    -not ($here + [IO.Path]::DirectorySeparatorChar).StartsWith($repo + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
  throw "tf-fleet.ps1 must run from inside the gpu-fleet repository (infra/gcp/fleet not found under the current directory's repo)."
}
if (-not $TfArgs -or $TfArgs.Count -eq 0) { throw 'usage: tf-fleet.ps1 <terraform subcommand> [args]' }

if ($TfArgs[0] -eq 'destroy' -and ($TfArgs -contains '-auto-approve')) {
  throw 'tf-fleet.ps1 refuses destroy -auto-approve: a destroy must show Terraform''s yes prompt.'
}
# `apply <planfile>`: Terraform refuses -var with a saved plan, which already carries the variables. It is a saved
# plan only when the subcommand is apply, exactly one argument is not a flag and it is the last one, the argument
# before it is not a flag that takes a value, and that file exists in the stack directory.
$ValueFlags = @('-var', '-var-file', '-target', '-replace', '-lock-timeout', '-parallelism')
$savedPlan = $false
if ($TfArgs[0] -eq 'apply' -and $TfArgs.Count -ge 2) {
  $rest = @($TfArgs | Select-Object -Skip 1)
  $plain = @($rest | Where-Object { -not $_.StartsWith('-') })
  $last = $rest[-1]
  $before = if ($rest.Count -ge 2) { $rest[-2] } else { '' }
  $takesValue = ($ValueFlags -contains $before) -or ($before -like '-state*' -and -not $before.Contains('='))
  $savedPlan = $plain.Count -eq 1 -and $plain[0] -eq $last -and -not $takesValue -and
    (Test-Path (Join-Path $stack $last) -PathType Leaf)
}
# The flags go right after the subcommand: Terraform stops reading flags at the first positional argument, so a flag
# after one (`apply tfplan -var ...`) fails as "Too many command line arguments".
if ($savedPlan) {
  # A saved plan describes the stack as it was then: an old one applies stale changes.
  $age = (Get-Date) - (Get-Item (Join-Path $stack $TfArgs[-1])).LastWriteTime
  Write-Host ("Applying a plan file that is {0} minute(s) old." -f [int][Math]::Floor($age.TotalMinutes))
  if ($age.TotalMinutes -gt 30) { throw "tf-fleet.ps1 refuses a plan file older than 30 minutes ($([int]$age.TotalMinutes) minutes): plan again with tf-fleet.ps1 plan -out=tfplan, review it, then apply tfplan." }
}
if ($TfArgs[0] -eq 'apply' -and -not $savedPlan) {
  # A fresh plan-and-apply here would see null image variables and plan a teardown of the broker, kill switch and job.
  throw 'tf-fleet.ps1 refuses an apply without a saved plan file: plan first with tf-fleet.ps1 plan -out=tfplan (it reads the live digests), review it, then apply tfplan.'
}
$live = @()
if ($VarSubcommands -contains $TfArgs[0] -and -not $savedPlan) {
  $live = @($LiveVars | ForEach-Object { '-var'; $_ })
}
# Every plan starts from the images that are running (Q16): an unset image variable plans a destroy of that service, a
# stale one a rollback. Variables the caller already set (or passed as -var) are kept; an unreadable digest refuses.
if ($TfArgs[0] -eq 'plan') {
  . (Join-Path $PSScriptRoot 'live-images.ps1')
  [void](Set-LiveImageEnv -TfArgs $TfArgs -LiveVars $LiveVars)
}
$tf = @("-chdir=$stack", $TfArgs[0]) + $live + @($TfArgs | Select-Object -Skip 1)
& (Join-Path $PSScriptRoot 'with-secrets.ps1') -Names $SecretNames -- terraform @tf
exit $LASTEXITCODE
