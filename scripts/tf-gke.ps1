<#
Runs Terraform on the per-session GKE Autopilot stack (infra/gcp/gke, ADR 0035), with the project ID from the vault.

  ./scripts/tf-gke.ps1 init
  ./scripts/tf-gke.ps1 plan -out tfplan      # reviewed (infra-reviewer and maintainer) before the apply
  ./scripts/tf-gke.ps1 apply tfplan
  ./scripts/tf-gke.ps1 destroy               # after the session; Terraform's yes prompt is always shown

Needs the AWS login (the state is in the AWS state bucket) and `gcloud auth application-default login`.
#>
# No param() block, as in tf-fleet.ps1: PowerShell would bind `-out` to its common parameters.
$TfArgs = [string[]]@($args)
$ErrorActionPreference = 'Stop'

$repo = Split-Path -Parent $PSScriptRoot
$stack = Join-Path $repo 'infra/gcp/gke'
if (-not (Test-Path (Join-Path $stack 'main.tf'))) { throw 'infra/gcp/gke not found next to this script.' }
if (-not $TfArgs -or $TfArgs.Count -eq 0) { throw 'usage: tf-gke.ps1 <terraform subcommand> [args]' }
# Any destroy (`destroy`, `apply -destroy`) with any spelling of -auto-approve (`-auto-approve=true` too).
$destroys = ($TfArgs[0] -eq 'destroy') -or ($TfArgs -contains '-destroy')
if ($destroys -and @($TfArgs | Where-Object { $_ -match '^--?auto-approve' }).Count -gt 0) {
  throw 'tf-gke.ps1 refuses destroy -auto-approve: a destroy must show Terraform''s yes prompt.'
}
& (Join-Path $PSScriptRoot 'with-secrets.ps1') -Names TF_VAR_project_id -- terraform "-chdir=$stack" @TfArgs
exit $LASTEXITCODE
