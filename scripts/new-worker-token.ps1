<#
Makes one named worker token for the broker's token registry (ADR 0029, docs/secrets.md "Named worker tokens").

  ./scripts/new-worker-token.ps1 -Name pc -Clearance footage,derived,open
  ./scripts/new-worker-token.ps1 -Name colab -Clearance open
  ./scripts/new-worker-token.ps1 -Name kind-scaler -Clearance open -Role scaler
  ./scripts/new-worker-token.ps1 -Name viewer -Clearance open,derived -Role viewer

`-Role scaler` (Q116) makes a token that can only read GET /queue, counted with its clearance: KEDA uses one to
scale Kubernetes workers. The entry then carries "role": "scaler"; a worker entry carries no role.
`-Role viewer` (ADR 0038) makes a token that can only read GET /batches and GET /batches/{batch}, counting only jobs
within its clearance: `fleet-progress` uses one (FLEET_VIEWER_TOKEN) to watch a batch.

It generates 32 random bytes (43 URL-safe characters), stores the token in the local `fleet` vault as
FLEET_WORKER_TOKEN_<NAME> (upper case, "-" becomes "_"), and prints ONLY the registry entry: the name, the
SHA-256 of the token and the clearance. The token itself is never printed, never passed on a command line
and never written to a file. Read it later the way every vault secret is read:
  ./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN_PC -- <the worker command>

The entry is not secret (a hash of 256 random bits), but the registry is configuration the broker trusts:
paste it into the registry JSON that goes into the Secret Manager version (infra/gcp/fleet/README.md).
It refuses to overwrite an existing vault entry: a second token for the same name would orphan the first.
#>
param(
  [Parameter(Mandatory)][ValidatePattern('^[a-z0-9-]{1,32}$')][string]$Name,
  [Parameter(Mandatory)][ValidateSet('footage', 'derived', 'open')][string[]]$Clearance,
  [ValidateSet('worker', 'scaler', 'viewer')][string]$Role = 'worker'
)
$ErrorActionPreference = 'Stop'

# ValidatePattern ignores case, and $ also matches before a trailing newline: check again exactly, as the broker does.
if ($Name -cnotmatch '^[a-z0-9-]{1,32}\z') { throw "-Name must be 1-32 lower-case letters, digits or '-' (the broker's registry rule)" }

$secretName = 'FLEET_WORKER_TOKEN_' + $Name.ToUpperInvariant().Replace('-', '_')
if (Get-SecretInfo -Vault fleet -Name $secretName -ErrorAction SilentlyContinue) {
  throw "$secretName already exists in the fleet vault. Remove it first (Remove-Secret -Vault fleet -Name $secretName) if you mean to replace the token."
}

$bytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
$token = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')

Set-Secret -Vault fleet -Name $secretName -Secret $token

$sha = [System.Security.Cryptography.SHA256]::Create()
try {
  $digest = ($sha.ComputeHash([System.Text.Encoding]::ASCII.GetBytes($token)) | ForEach-Object { $_.ToString('x2') }) -join ''
} finally { $sha.Dispose() }
$token = $null

# Order and spelling as the broker's registry documents them; -Compress: one line, easy to paste.
$entry = [ordered]@{ name = $Name; sha256 = $digest; clearance = @($Clearance | Select-Object -Unique) }
if ($Role -ne 'worker') { $entry.role = $Role }
$entry | ConvertTo-Json -Compress
[Console]::Error.WriteLine("Stored the token as $secretName in the fleet vault. Add the line above to the registry (docs/secrets.md).")
