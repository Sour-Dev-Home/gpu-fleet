<#
Makes a contributor invite (ADR 0044; docs/runbook.md "Adding a contributor"): an `open`-only worker token, capped
at one lease, written into <name>.fleetinvite for the contributor installer.

  ./scripts/new-invite.ps1 -Name alex -BrokerUrl https://<broker host> -OutFile ./alex.fleetinvite

It runs new-worker-token.ps1 -Clearance open (the token goes into the `fleet` vault as FLEET_WORKER_TOKEN_<NAME>),
reads the token back from the vault, writes {"v": 1, "broker_url", "name", "token"} to -OutFile, and prints ONLY
the registry entry, with "max_leases": 1. The invite holds the token in plain text: send it privately, never in a
shared channel, then delete your copy. The entry goes live with the next registry roll.
-BrokerUrl must be exactly the URL built into the installer (scripts/build-installer.ps1): https://<host> in lower
case, no port, path or trailing slash. The installer refuses an invite whose URL differs by one character.
#>
param(
  [Parameter(Mandatory)][string]$Name,
  [Parameter(Mandatory)][string]$BrokerUrl,
  [Parameter(Mandatory)][string]$OutFile
)
$ErrorActionPreference = 'Stop'

# Every check first: a refused call must leave no token in the vault.
if ($Name -cnotmatch '^[a-z0-9-]{1,32}\z') { throw "-Name must be 1-32 lower-case letters, digits or '-'" }
if ($BrokerUrl -cnotmatch '^https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?\z') {
  throw '-BrokerUrl must be https://<host> in lower case, with no port, path or trailing slash'
}
if ([IO.Path]::GetExtension($OutFile) -cne '.fleetinvite') { throw '-OutFile must end in .fleetinvite' }
$full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutFile)
if (Test-Path -LiteralPath $full) { throw "$OutFile already exists; delete it or choose another name" }

$entryLine = & (Join-Path $PSScriptRoot 'new-worker-token.ps1') -Name $Name -Clearance open
$secretName = 'FLEET_WORKER_TOKEN_' + $Name.ToUpperInvariant().Replace('-', '_')
$token = Get-Secret -Vault fleet -Name $secretName -AsPlainText
try {
  $invite = [ordered]@{ v = 1; broker_url = $BrokerUrl; name = $Name; token = $token } | ConvertTo-Json -Compress
  [IO.File]::WriteAllText($full, $invite, (New-Object System.Text.UTF8Encoding $false))
} finally {
  $token = $null
  $invite = $null
}

$entry = $entryLine | ConvertFrom-Json
[ordered]@{ name = $entry.name; sha256 = $entry.sha256; clearance = @($entry.clearance); max_leases = 1 } | ConvertTo-Json -Compress
[Console]::Error.WriteLine("Wrote $OutFile. Send it privately, then delete your copy: it holds the token. Add the line above to the registry and roll (docs/runbook.md, 'Adding a contributor'). The contributor's first run downloads about 8 GB.")
