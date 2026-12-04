<#
Runs Terraform on the AWS coordination stack (infra/aws/fleet: results bucket, broker role, budgets), ADR 0064.

  ./scripts/tf-aws.ps1 init
  ./scripts/tf-aws.ps1 plan "-out=tfplan"     # reviewed (infra-reviewer and maintainer) before the apply
  ./scripts/tf-aws.ps1 apply tfplan
  ./scripts/tf-aws.ps1 output -raw results_bucket

From the `fleet` vault, for the terraform process only (with-secrets.ps1; never printed): TF_VAR_alert_email,
TF_VAR_admin_principal_arn and TF_VAR_broker_google_sa_unique_id. account_id is not here: Terraform reads it from the
stack's git-ignored terraform.tfvars (infra/aws/README.md). Needs the AWS sign-in first (`aws login --profile fleet`,
`$env:AWS_PROFILE = "fleet"`).

Every subcommand that can prompt for a variable gets -input=false, so a missing value fails instead of being typed in.
Terraform's yes prompt for a destroy still shows (an apply here is always of a reviewed saved plan, which never prompts). Shared with tf-fleet.ps1 (scripts/tf-wrapper.ps1): `apply`
takes only a saved plan file in the stack directory, at most 30 minutes old; `destroy -auto-approve` is refused; it
runs only from inside this repository. Quote -flag=name.ext arguments (PowerShell splits at the dot).
#>
# No param() block, as in tf-fleet.ps1: PowerShell would bind `-out` to its common parameters.
$TfArgs = [string[]]@($args)
$ErrorActionPreference = 'Stop'

# Vault entries the stack's variables read (account_id aside, see above).
$SecretNames = @('TF_VAR_alert_email', 'TF_VAR_admin_principal_arn', 'TF_VAR_broker_google_sa_unique_id')
# Subcommands that accept -input (and would otherwise prompt for an unset variable).
$InputSubcommands = @('init', 'plan', 'apply', 'destroy', 'import', 'refresh')

. (Join-Path $PSScriptRoot 'tf-wrapper.ps1')
$stack = Resolve-TfStack -Wrapper 'tf-aws.ps1' -Stack 'infra/aws/fleet' -TfArgs $TfArgs
[void](Assert-TfApplyGates -Wrapper 'tf-aws.ps1' -Stack $stack -TfArgs $TfArgs)
$flags = if ($InputSubcommands -contains $TfArgs[0]) { @('-input=false') } else { @() }
Invoke-TfStack -Stack $stack -SecretNames $SecretNames -TfArgs $TfArgs -Flags $flags
exit $LASTEXITCODE
