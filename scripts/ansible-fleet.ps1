<#
Configures the homelab worker VMs with Ansible (ansible/site.yml, ADR 0036), from Windows.

  ./scripts/ansible-fleet.ps1 --check --diff        # what would change, changing nothing
  ./scripts/ansible-fleet.ps1                       # apply; a second run must report changed=0
  ./scripts/ansible-fleet.ps1 --limit fleet-hl-1    # any ansible-playbook argument is passed through

Ansible runs in WSL Debian (Q134); the vault stays on Windows. This reads:
  - the VMs' addresses from Terraform's `workers` output (infra/homelab): no address is written to a file
  - the broker URL from the fleet stack's `service_url` output
  - FLEET_RESULTS_HOST and the `homelab` worker token (FLEET_WORKER_TOKEN_HOMELAB) from the `fleet` vault
and passes them into WSL as environment variables (WSLENV) for this one run. Needs the AWS login (both states).
#>
# No param() block: PowerShell would bind ansible-playbook's -C/-D style flags to its common parameters.
$PlaybookArgs = [string[]]@($args)
$ErrorActionPreference = 'Stop'

$repo = Split-Path -Parent $PSScriptRoot
$ansibleDir = Join-Path $repo 'ansible'
if (-not (Test-Path (Join-Path $ansibleDir 'site.yml'))) { throw 'ansible/site.yml not found next to this script.' }
$wsl = if ($env:FLEET_TEST_WSL) { $env:FLEET_TEST_WSL } else { 'wsl.exe' } # a stand-in in the tests

$workers = (& (Join-Path $PSScriptRoot 'tf-homelab.ps1') output -json workers) -join "`n"
if ($LASTEXITCODE -ne 0) { throw 'Could not read the workers output of infra/homelab (AWS login? applied?).' }
try { $parsed = $workers | ConvertFrom-Json -AsHashtable } catch { $parsed = $null }
if (-not ($parsed -is [hashtable]) -or $parsed.Count -eq 0) { throw 'The workers output is not a JSON object of name -> address.' }

$broker = ((& (Join-Path $PSScriptRoot 'tf-fleet.ps1') output -raw service_url) | Select-Object -Last 1)
if ($LASTEXITCODE -ne 0 -or "$broker".Trim() -notmatch '^https://[A-Za-z0-9.-]+(:[0-9]+)?$') {
  throw 'Could not read the broker URL (the fleet stack''s service_url output).'
}

$passed = 'FLEET_HOMELAB_WORKERS/u:FLEET_BROKER_URL/u:FLEET_RESULTS_HOST/u:FLEET_WORKER_TOKEN_HOMELAB/u'
$hadWslenv = Test-Path env:WSLENV
$oldWslenv = $env:WSLENV
try {
  $env:FLEET_HOMELAB_WORKERS = ($parsed | ConvertTo-Json -Compress)
  $env:FLEET_BROKER_URL = "$broker".Trim()
  $env:WSLENV = if ($oldWslenv) { "$oldWslenv`:$passed" } else { $passed }
  # with-secrets puts the two vault values in this process's environment for the one command, then removes them.
  & (Join-Path $PSScriptRoot 'with-secrets.ps1') -Names FLEET_WORKER_TOKEN_HOMELAB, FLEET_RESULTS_HOST -- `
    $wsl -d Debian --cd $ansibleDir -e bash ./run.sh @PlaybookArgs
  exit $LASTEXITCODE
} finally {
  Remove-Item env:FLEET_HOMELAB_WORKERS, env:FLEET_BROKER_URL -ErrorAction SilentlyContinue
  if ($hadWslenv) { $env:WSLENV = $oldWslenv } else { Remove-Item env:WSLENV -ErrorAction SilentlyContinue }
}
