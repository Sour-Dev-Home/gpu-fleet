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
Your own arguments are passed through. Quote -flag=name.ext arguments (PowerShell splits at the dot).
Secrets come from the `fleet` vault via with-secrets.ps1 and exist only as environment variables for that process.
#>
param([Parameter(ValueFromRemainingArguments)][string[]]$TfArgs)
$ErrorActionPreference = 'Stop'

# The live flags: single source of truth. Change them here when the live stack changes.
$LiveVars = @(
  'grafana_export=true',
  'worker_token_registry=true'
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

$tf = @("-chdir=$stack") + @($TfArgs)
# `apply <planfile>`: Terraform refuses -var with a saved plan, which already carries the variables.
$savedPlan = $TfArgs[0] -eq 'apply' -and @($TfArgs | Select-Object -Skip 1 | Where-Object { -not $_.StartsWith('-') }).Count -gt 0
if ($VarSubcommands -contains $TfArgs[0] -and -not $savedPlan) {
  $tf += @($LiveVars | ForEach-Object { '-var'; $_ })
}
& (Join-Path $PSScriptRoot 'with-secrets.ps1') -Names $SecretNames -- terraform @tf
exit $LASTEXITCODE
