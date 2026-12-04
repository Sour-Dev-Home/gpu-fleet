<#
Runs Terraform on the homelab stack (infra/homelab, ADR 0036): two worker VMs on the maintainer's Proxmox host.

  ./scripts/tf-homelab.ps1 init
  ./scripts/tf-homelab.ps1 plan -out tfplan    # reviewed (infra-reviewer and maintainer) before the apply
  ./scripts/tf-homelab.ps1 apply tfplan
  ./scripts/tf-homelab.ps1 output -json workers
  ./scripts/tf-homelab.ps1 destroy             # Terraform's yes prompt is always shown

From the `fleet` vault: the Proxmox endpoint and API token, the two static addresses (a JSON list, e.g.
["<a.b.c.d>/24","<a.b.c.e>/24"]) and the gateway. The SSH key's public half is read from WSL Debian
(~/.ssh/fleet_ed25519.pub): the private half never leaves WSL. Needs the AWS login (the state is in the AWS bucket).
#>
# No param() block, as in tf-fleet.ps1: PowerShell would bind `-out` to its common parameters.
$TfArgs = [string[]]@($args)
$ErrorActionPreference = 'Stop'

$SecretNames = @(
  'TF_VAR_proxmox_endpoint', 'TF_VAR_proxmox_api_token', 'TF_VAR_ipv4_addresses', 'TF_VAR_ipv4_gateway'
)
$KeySubcommands =@('plan', 'apply', 'destroy', 'import', 'console', 'refresh')

$repo = Split-Path -Parent $PSScriptRoot
$stack = Join-Path $repo 'infra/homelab'
if (-not (Test-Path (Join-Path $stack 'main.tf'))) { throw 'infra/homelab not found next to this script.' }
# The review-backup container (ADR 0060) is on or off by the COMMITTED default of `backup_enabled` in variables.tf (a
# .tfvars file cannot be committed here: they are git-ignored). While it is true, the two backup values must come from
# the vault on every run: if one is missing, with-secrets throws and no plan is made, rather than a plan that sees the
# container as unwanted and proposes to destroy it. (Nothing probes the vault: a locked vault would prompt.)
$variablesFile = Join-Path $stack 'variables.tf'
if ((Test-Path $variablesFile) -and
    ((Get-Content -Raw $variablesFile) -match '(?s)variable\s+"backup_enabled"\s*\{[^}]*?default\s*=\s*true')) {
  $SecretNames += @('TF_VAR_backup_ipv4', 'TF_VAR_backup_allowed_source')
}
if (-not $TfArgs -or $TfArgs.Count -eq 0) { throw 'usage: tf-homelab.ps1 <terraform subcommand> [args]' }
# Any destroy (`destroy`, `apply -destroy`, `-destroy=true`, `--destroy`) with any spelling of -auto-approve.
$destroys = ($TfArgs[0] -eq 'destroy') -or (@($TfArgs | Where-Object { $_ -match '^--?destroy(=(true|1))?$' }).Count -gt 0)
if ($destroys -and @($TfArgs | Where-Object { $_ -match '^--?auto-approve' }).Count -gt 0) {
  throw 'tf-homelab.ps1 refuses destroy -auto-approve: a destroy must show Terraform''s yes prompt.'
}
# A saved plan applies without a prompt, so a saved destroy plan would too: destroys go through `destroy` only.
if ($TfArgs[0] -eq 'plan' -and $destroys -and @($TfArgs | Where-Object { $_ -match '^--?out' }).Count -gt 0) {
  throw 'tf-homelab.ps1 refuses plan -destroy -out: apply of a saved plan never prompts. Use `destroy`.'
}

$hadKey = Test-Path env:TF_VAR_ssh_public_key
try {
  if ($KeySubcommands -contains $TfArgs[0] -and -not $hadKey) {
    $wsl = if ($env:FLEET_TEST_WSL) { $env:FLEET_TEST_WSL } else { 'wsl.exe' } # a stand-in in the tests
    $key = (& $wsl -d Debian -e sh -c 'cat ~/.ssh/fleet_ed25519.pub') -join ''
    if ($LASTEXITCODE -ne 0 -or $key -notmatch '^ssh-ed25519 ') {
      throw 'Could not read ~/.ssh/fleet_ed25519.pub from WSL Debian (make it with ssh-keygen there first).'
    }
    $env:TF_VAR_ssh_public_key = $key.Trim()
  }
  & (Join-Path $PSScriptRoot 'with-secrets.ps1') -Names $SecretNames -- terraform "-chdir=$stack" @TfArgs
  exit $LASTEXITCODE
} finally {
  if (-not $hadKey) { Remove-Item env:TF_VAR_ssh_public_key -ErrorAction SilentlyContinue }
}
