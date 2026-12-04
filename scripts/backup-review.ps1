<#
Backs up the maintainer's irreplaceable review work with restic (ADR 0060). Encryption happens here, on the PC.

  ./scripts/backup-review.ps1 -Init                  # once per target: create the restic repository
  ./scripts/backup-review.ps1                        # back up to the homelab (tank); the weekly task and the export hook
  ./scripts/backup-review.ps1 -Target all            # tank, then the off-site GCS copy (small files only)
  ./scripts/backup-review.ps1 -Check                 # reachability, `restic check`, the latest snapshot
  ./scripts/backup-review.ps1 -Video <file>          # ONCE: the big longplay video to the tank, hash before and after

What goes in (fleet-review backup-stage picks it): review/corrections.db as an SQLite online-backup snapshot (never a
raw copy of the live file), every borders.confirmed.json, the cut manifests, pass1-jobs.json, the fetched pass 1
results and the card files. Never footage clips, proxies or the preview cache. The video is only ever sent to the tank.

Settings, from the environment (nothing is committed; see the runbook "Review backups"):
  FLEET_BACKUP_TANK_REPO   restic repository on the homelab, sftp:<user>@<tailscale or LAN name>:/restic
  FLEET_BACKUP_GCS_REPO    restic repository in the private bucket, gs:<bucket>:/review (the maintainer's own gcloud login)
  FLEET_BACKUP_SSH_KEY     the PC's dedicated backup key (private half) for the tank
  FLEET_REVIEW_DATA        the footage/data folder (or pass -Data)
  FLEET_RESTIC             a restic executable that is not on PATH (tests use a stand-in)
The restic password is read from the `fleet` vault (secret RESTIC_PASSWORD) into this process's environment only; it
is never on a command line. Already-set RESTIC_PASSWORD, RESTIC_PASSWORD_COMMAND or RESTIC_PASSWORD_FILE win
(scripts/with-secrets.ps1 -Names RESTIC_PASSWORD -- ... also works).

Exit codes: 0 done, 1 a backup or check failed, 2 bad settings or usage, 3 restic is missing, 4 a target is unreachable.
#>
[CmdletBinding()]
param(
  [ValidateSet('tank', 'gcs', 'all')][string]$Target = 'tank',
  [switch]$Init,
  [switch]$Check,
  [string]$Video,
  [switch]$SkipRestoreCheck,
  [string]$Data = $env:FLEET_REVIEW_DATA,
  [string]$StateDir = (Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'fleet-backup')
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$RetainDays = 7 # forget + prune at most once a week per target

function Fail([int]$Code, [string]$Message) {
  [Console]::Error.WriteLine("backup-review: $Message")
  exit $Code
}

function Find-Restic {
  $given = $env:FLEET_RESTIC
  if ($given) { if (Test-Path -LiteralPath $given) { return $given } } else {
    $found = Get-Command restic -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
  }
  Fail 3 "restic is not installed. Install it with:  winget install restic.restic   (then open a new terminal)"
}

function Get-TargetSettings([string]$Name) {
  $var = if ($Name -eq 'tank') { 'FLEET_BACKUP_TANK_REPO' } else { 'FLEET_BACKUP_GCS_REPO' }
  $repository = [Environment]::GetEnvironmentVariable($var)
  if (-not $repository) { Fail 2 "$var is not set (the restic repository for the $Name target; see the runbook, Review backups)." }
  $globals = @()
  if ($Name -eq 'tank') {
    # Key-only, never a prompt; a dead host fails in 15 s, not at the OS timeout; keepalives for the long video copy.
    $ssh = '-o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=30'
    if ($env:FLEET_BACKUP_SSH_KEY) { $ssh = "-i `"$($env:FLEET_BACKUP_SSH_KEY)`" -o IdentitiesOnly=yes $ssh" }
    $globals = @('-o', "sftp.args=$ssh")
  }
  [pscustomobject]@{ Name = $Name; Repository = $repository; Globals = $globals }
}

# Runs restic, printing its output; returns its exit code. The repository goes in the environment, so the
# command line holds no credentials, and the password never appears here at all.
function Invoke-Restic($Settings, [string[]]$ResticArgs) {
  $env:RESTIC_REPOSITORY = $Settings.Repository
  $all = @($ResticArgs) + @($Settings.Globals)
  & $script:Restic @all | Out-Host
  return $LASTEXITCODE
}

function Test-Reachable($Settings) {
  $code = Invoke-Restic $Settings @('cat', 'config')
  if ($code -eq 0) { return $true }
  $why = switch ($code) {
    10 { "there is no restic repository at the $($Settings.Name) target yet: run  backup-review.ps1 -Init -Target $($Settings.Name)" }
    12 { "restic rejected the password (the vault's RESTIC_PASSWORD does not match this repository)" }
    default { "could not reach the $($Settings.Name) target (restic exit $code): is the PC on the tailnet or LAN, is the container up, does the key match, are you logged in to gcloud?" }
  }
  [Console]::Error.WriteLine("backup-review: $why")
  return $false
}

function Initialize-Password {
  if ($env:RESTIC_PASSWORD -or $env:RESTIC_PASSWORD_COMMAND -or $env:RESTIC_PASSWORD_FILE) { return }
  try {
    $env:RESTIC_PASSWORD = Get-Secret -Name RESTIC_PASSWORD -Vault fleet -AsPlainText
    $script:SetPassword = $true
  } catch {
    Fail 2 "could not read RESTIC_PASSWORD from the fleet vault (unlock it with Unlock-SecretStore, or add the secret; see docs/secrets.md): $($_.Exception.Message)"
  }
}

function Invoke-Stage([string]$Stage) {
  if (-not $Data -or -not (Test-Path -LiteralPath $Data -PathType Container)) {
    Fail 2 'no data folder: pass -Data <folder> or set FLEET_REVIEW_DATA.'
  }
  $cli = Get-Command fleet-review -ErrorAction SilentlyContinue
  if ($cli) { & $cli.Source backup-stage --data $Data --out $Stage | Out-Host } else {
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { Fail 2 'neither fleet-review nor uv is on PATH (the staging step needs one).' }
    & uv run --project (Join-Path $repo 'review') fleet-review backup-stage --data $Data --out $Stage | Out-Host
  }
  if ($LASTEXITCODE -ne 0) { Fail 1 "staging the files failed (fleet-review backup-stage exit $LASTEXITCODE)." }
}

function Invoke-Backup($Settings, [string]$Stage) {
  if (-not (Test-Reachable $Settings)) { return 4 }
  $code = Invoke-Restic $Settings @('backup', $Stage, '--tag', 'review')
  if ($code -ne 0) { [Console]::Error.WriteLine("backup-review: restic backup to $($Settings.Name) failed (exit $code)."); return 1 }
  # Weekly: thin old snapshots. Only review snapshots (--tag), and the video snapshot is also protected by its tag.
  $marker = Join-Path $StateDir "last-forget-$($Settings.Name).txt"
  $due = -not (Test-Path -LiteralPath $marker) -or ((Get-Date).ToUniversalTime() - (Get-Item -LiteralPath $marker).LastWriteTimeUtc).TotalDays -ge $RetainDays
  if ($due) {
    $code = Invoke-Restic $Settings @('forget', '--tag', 'review', '--keep-tag', 'video', '--keep-daily', '7', '--keep-weekly', '8', '--keep-monthly', '12', '--prune')
    if ($code -ne 0) { [Console]::Error.WriteLine("backup-review: restic forget on $($Settings.Name) failed (exit $code); the backup itself is safe."); return 1 }
    Set-Content -LiteralPath $marker -Value (Get-Date -Format o)
  }
  return 0
}

function Invoke-InitTarget($Settings) {
  $code = Invoke-Restic $Settings @('cat', 'config')
  if ($code -eq 0) { Write-Host "$($Settings.Name): repository already exists; nothing to do."; return 0 }
  if ($code -ne 10) { [Console]::Error.WriteLine("backup-review: could not reach the $($Settings.Name) target (restic exit $code)."); return 4 }
  $code = Invoke-Restic $Settings @('init')
  if ($code -ne 0) { [Console]::Error.WriteLine("backup-review: restic init on $($Settings.Name) failed (exit $code)."); return 1 }
  return 0
}

function Invoke-CheckTarget($Settings) {
  if (-not (Test-Reachable $Settings)) { return 4 }
  foreach ($verb in @(@('check'), @('snapshots', '--latest', '1', '--tag', 'review'))) {
    $code = Invoke-Restic $Settings $verb
    if ($code -ne 0) { [Console]::Error.WriteLine("backup-review: restic $($verb[0]) on $($Settings.Name) failed (exit $code)."); return 1 }
  }
  return 0
}

function Get-Sha256([string]$Path) { (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }

# The one-time big copy. Only the hash is ever printed or recorded (never the file's name in the repository).
function Invoke-VideoBackup($Settings, [string]$Path) {
  $full = (Resolve-Path -LiteralPath $Path).Path
  $size = (Get-Item -LiteralPath $full).Length
  $check = -not $SkipRestoreCheck
  $tmp = Join-Path $StateDir 'restore-check'
  if ($check) {
    $free = ([IO.DriveInfo]::new([IO.Path]::GetPathRoot((Resolve-Path -LiteralPath $StateDir).Path))).AvailableFreeSpace
    if ($free -lt $size * 1.05) { Fail 2 "not enough free space on the state folder's drive for the restore check ($([math]::Round($size / 1GB, 1)) GB needed); free some, point -StateDir elsewhere, or use -SkipRestoreCheck." }
  }
  if (-not (Test-Reachable $Settings)) { return 4 }
  Write-Host 'hashing the source (SHA-256) ...'
  $before = Get-Sha256 $full
  Write-Host "sha256 before: $before"
  $code = Invoke-Restic $Settings @('backup', $full, '--tag', 'video')
  if ($code -ne 0) { [Console]::Error.WriteLine("backup-review: restic backup of the video failed (exit $code)."); return 1 }
  $after = Get-Sha256 $full
  Write-Host "sha256 after:  $after"
  if ($after -ne $before) { [Console]::Error.WriteLine('backup-review: the video changed while it was being backed up (hash differs); run it again.'); return 1 }
  if (-not $check) { return 0 }
  try {
    $code = Invoke-Restic $Settings @('restore', 'latest', '--tag', 'video', '--target', $tmp, '--verify')
    if ($code -ne 0) { [Console]::Error.WriteLine("backup-review: restore check failed (exit $code)."); return 1 }
    $restored = Get-ChildItem -LiteralPath $tmp -Recurse -File | Where-Object Name -EQ (Split-Path -Leaf $full) | Select-Object -First 1
    if (-not $restored) { [Console]::Error.WriteLine('backup-review: the restore check found no restored video file.'); return 1 }
    $again = Get-Sha256 $restored.FullName
    Write-Host "sha256 restored: $again"
    if ($again -ne $before) { [Console]::Error.WriteLine('backup-review: the restored video differs from the source (hash differs). The backup is NOT good.'); return 1 }
  } finally { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
  Write-Host 'the video is backed up and a restore matched its hash.'
  return 0
}

$script:SetPassword = $false
$worst = 0
# The staged copy is PLAINTEXT (corrections, borders): it lives only for the run and is deleted in `finally`, whatever
# the outcome. restic's encrypted repository is the only copy that stays on disk.
$stage = Join-Path $StateDir 'stage'
try {
  if ($Video) {
    if ($Target -ne 'tank') { Fail 2 'the video goes to the tank only (-Target tank): the off-site copy takes the small files only.' }
    if (-not (Test-Path -LiteralPath $Video -PathType Leaf)) { Fail 2 'the -Video file does not exist.' }
  }
  $script:Restic = Find-Restic
  $names = if ($Target -eq 'all') { @('tank', 'gcs') } else { @($Target) }
  $settings = @($names | ForEach-Object { Get-TargetSettings $_ })
  New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
  Initialize-Password

  $backingUp = -not ($Video -or $Init -or $Check)
  if ($backingUp) { Invoke-Stage $stage }
  foreach ($s in $settings) {
    $codes = @()
    if ($Video) { $codes += Invoke-VideoBackup $s $Video } else {
      if ($Init) { $codes += Invoke-InitTarget $s }
      if ($Check) { $codes += Invoke-CheckTarget $s }
      if ($backingUp) { $codes += Invoke-Backup $s $stage }
    }
    foreach ($c in $codes) { if ($c -gt 0 -and $worst -eq 0) { $worst = $c } }
  }
} finally {
  Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item Env:RESTIC_REPOSITORY -ErrorAction SilentlyContinue
  if ($script:SetPassword) { Remove-Item Env:RESTIC_PASSWORD -ErrorAction SilentlyContinue }
}
exit $worst
