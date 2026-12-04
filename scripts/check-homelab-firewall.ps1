<#
Checks that the Proxmox DATACENTER firewall is on (ADR 0060). The backup container's firewall rules (infra/homelab/backup.tf)
are only enforced while it is: with it off, every container rule is ignored and the container answers the whole LAN,
workers included. Terraform cannot see or set this (the token has no grant on /), so this asks the API, as ADR 0036 says
("API only"): GET /cluster/firewall/options, and fails unless enable is 1.

  ./scripts/check-homelab-firewall.ps1      # run before the first apply, and after any Proxmox upgrade or restore

Needs the API URL (TF_VAR_proxmox_endpoint, from the fleet vault, as for tf-homelab.ps1) and a read-only token: the
Terraform token cannot read cluster options, so a second token with only Sys.Audit on / is kept in the vault as
PVE_AUDIT_TOKEN (runbook, "Review backups", step 1 for the commands). FLEET_PVE_AUDIT_TOKEN in the environment wins.

Exit codes: 0 the firewall is on, 1 it is off, 2 a setting is missing, 4 the API could not be reached.
#>
$ErrorActionPreference = 'Stop'

function Fail([int]$Code, [string]$Message) {
  [Console]::Error.WriteLine("check-homelab-firewall: $Message")
  exit $Code
}

# FLEET_TEST_PVE: a stand-in script for the HTTP call (the tests); it also keeps the tests away from the vault.
$standIn = $env:FLEET_TEST_PVE

function Get-Setting([string]$EnvName, [string]$VaultName) {
  $value = [Environment]::GetEnvironmentVariable($EnvName)
  if ($value) { return $value }
  if ($standIn) { return $null }
  try { return (Get-Secret -Name $VaultName -Vault fleet -AsPlainText) } catch { return $null }
}

$endpoint = Get-Setting 'TF_VAR_proxmox_endpoint' 'TF_VAR_proxmox_endpoint'
$token = Get-Setting 'FLEET_PVE_AUDIT_TOKEN' 'PVE_AUDIT_TOKEN'
if (-not $endpoint -or $endpoint -notmatch '^https://[^/]+:8006/$') {
  Fail 2 'TF_VAR_proxmox_endpoint (https://<host>:8006/) is not set; it is in the fleet vault (docs/secrets.md).'
}
if (-not $token) {
  Fail 2 'no read-only token: set PVE_AUDIT_TOKEN in the fleet vault (runbook, Review backups, step 1) or FLEET_PVE_AUDIT_TOKEN.'
}

$uri = "${endpoint}api2/json/cluster/firewall/options"
try {
  if ($standIn) { $answer = & $standIn -Uri $uri -Token $token } else {
    # The secret is only in the header: never in the URL, never printed.
    $answer = Invoke-RestMethod -Uri $uri -Headers @{ Authorization = "PVEAPIToken=$token" } -TimeoutSec 15
  }
} catch {
  Fail 4 "could not read $uri ($($_.Exception.Message)): is Proxmox up, is the token valid and allowed Sys.Audit on /?"
}
if ($answer -is [string]) { $answer = $answer | ConvertFrom-Json }
$enable = if ($answer -and $answer.data) { $answer.data.enable } else { $null }
if ([string]$enable -ne '1') {
  Fail 1 'the Proxmox datacenter firewall is OFF, so the backup container''s rules are NOT enforced. Datacenter, Firewall, Options: set Firewall to Yes (check first that your own access to 8006 and SSH is allowed), then run this again.'
}
Write-Host 'the Proxmox datacenter firewall is on.'
exit 0
