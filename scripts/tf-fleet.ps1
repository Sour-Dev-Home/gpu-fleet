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
  # The admin and Grafana token versions the broker serves (ADR 0126); a rotation sets these in a PR. The legacy
  # worker_token_version is unused while worker_token_registry is true.
  'admin_token_version=2',
  'grafana_token_version=1',
  # The fleet-worker-tokens version the broker serves (ADR 0045): bump it in a PR after adding a version. An urgent
  # revoke can plan first with `-var worker_registry_version=<n>` (a later -var wins), then record it here.
  # Keep it last: scripts/registry.ps1 rewrites this one line.
  'worker_registry_version=17'
)
# Vault entries the stack's variables read.
$SecretNames = @(
  'TF_VAR_project_id', 'TF_VAR_alert_email', 'TF_VAR_billing_account',
  'TF_VAR_grafana_otlp_endpoint', 'TF_VAR_grafana_instance_id'
)
$VarSubcommands = @('plan', 'apply', 'destroy', 'import')

# The repository check, the destroy and apply gates and the call itself are shared with tf-aws.ps1 (ADR 0064).
# Here an apply that is not of a saved plan would also see null image variables and plan a teardown of the broker,
# kill switch and job: the saved plan is what carries the digests the plan read.
. (Join-Path $PSScriptRoot 'tf-wrapper.ps1')
$stack = Resolve-TfStack -Wrapper 'tf-fleet.ps1' -Stack 'infra/gcp/fleet' -TfArgs $TfArgs
$savedPlan = Assert-TfApplyGates -Wrapper 'tf-fleet.ps1' -Stack $stack -TfArgs $TfArgs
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
Invoke-TfStack -Stack $stack -SecretNames $SecretNames -TfArgs $TfArgs -Flags $live
exit $LASTEXITCODE
