<#
Backs up the Terraform state of every remote stack, encrypted (ADR 0062, docs/runbook.md "Back up the Terraform state").

  ./scripts/backup-tf-state.ps1 -OutDir D:\fleet-backups
  $env:FLEET_STATE_BACKUP_DIR = 'D:\fleet-backups'; ./scripts/backup-tf-state.ps1

For each stack: `terraform -chdir=<stack> state pull` (read-only), encrypted with age to the repo's PUBLIC recipient
(the `age:` line in .sops.yaml; the private key is never read), written as
`<stack>-<UTC timestamp>.tfstate.age`. Prints the size and SHA-256 of each encrypted file.

Safety rules, each tested:
- The folder must be outside this repository's working tree (state can hold secret values; a stray `git add` must
  not be able to reach it).
- No plaintext file is ever written: the state goes from terraform's output (held in memory) to age's stdin, and
  age writes only the encrypted file. A failed run removes its partial file.
- `terraform state pull` only reads. Restoring is a separate, deliberate act (the runbook has its warnings).

-StatePull and -Encrypt are script blocks so the tests can stand in for terraform and age.
#>
param(
  [string]$OutDir = $env:FLEET_STATE_BACKUP_DIR,
  # The stacks that keep state in a remote backend. infra/aws/bootstrap keeps local state (it creates the bucket).
  [string[]]$Stacks = @('infra/aws/fleet', 'infra/gcp/fleet', 'infra/gcp/gke', 'infra/homelab'),
  [string]$Recipient,
  [scriptblock]$StatePull = {
    param($Stack)
    $out = terraform "-chdir=$Stack" state pull
    if ($LASTEXITCODE -ne 0) { throw "terraform state pull failed for $Stack" }
    $out
  },
  [scriptblock]$Encrypt = {
    param($Recipient, $OutFile)
    $input | age -r $Recipient -o $OutFile
    if ($LASTEXITCODE -ne 0) { throw 'age failed' }
  }
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path

if (-not $OutDir) { throw 'Give -OutDir or set FLEET_STATE_BACKUP_DIR.' }
$target = [System.IO.Path]::GetFullPath($OutDir).TrimEnd('\', '/')
$root = $repo.TrimEnd('\', '/')
$cmp = if ($IsLinux -or $IsMacOS) { 'Ordinal' } else { 'OrdinalIgnoreCase' }
$sep = [System.IO.Path]::DirectorySeparatorChar
if ($target.Equals($root, $cmp) -or $target.StartsWith($root + $sep, $cmp) -or $target.StartsWith($root + '/', $cmp)) {
  throw "Refusing: $OutDir is inside the repository working tree. Use a folder outside it."
}

if (-not $Recipient) {
  $sops = Get-Content -Raw (Join-Path $repo '.sops.yaml')
  $m = [regex]::Match($sops, 'age:\s*(age1[a-z0-9]+)')
  if (-not $m.Success) { throw 'No age recipient found in .sops.yaml.' }
  $Recipient = $m.Groups[1].Value
}
if ($Recipient -notmatch '^age1[a-z0-9]+$') { throw 'The recipient must be an age public key (age1...).' }

New-Item -ItemType Directory -Force -Path $target | Out-Null
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd\THHmmss\Z')
# Windows PowerShell 5.1 would otherwise pipe text to age as UTF-16/ANSI.
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)

foreach ($stack in $Stacks) {
  $name = ($stack -replace '^infra[/\\]', '') -replace '[/\\]', '-'
  $file = Join-Path $target "$name-$stamp.tfstate.age"
  $state = (& $StatePull $stack | Out-String)
  if ($state.Trim().Length -eq 0) { throw "Empty state from $stack; nothing was written for it." }
  try {
    $state | & $Encrypt $Recipient $file
    if (-not (Test-Path -LiteralPath $file) -or (Get-Item -LiteralPath $file).Length -eq 0) {
      throw "No encrypted file was produced for $stack."
    }
  } catch {
    Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
    throw
  } finally {
    $state = $null
  }
  $info = Get-Item -LiteralPath $file
  $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLower()
  '{0}  {1} bytes  sha256 {2}' -f $info.Name, $info.Length, $hash
}
