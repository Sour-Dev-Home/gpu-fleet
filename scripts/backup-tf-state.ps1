<#
Backs up (and restores) the Terraform state of the remote stacks, encrypted (ADR 0062, docs/runbook.md "Back up the Terraform state").

  ./scripts/backup-tf-state.ps1 -OutDir D:\fleet-backups
  $env:FLEET_STATE_BACKUP_DIR = 'D:\fleet-backups'; ./scripts/backup-tf-state.ps1
  ./scripts/backup-tf-state.ps1 -Restore -File D:\fleet-backups\aws-fleet-<stamp>.tfstate.age -Stack infra/aws/fleet -Identity <age key file>

Backup, for each stack: `terraform -chdir=<stack> state pull` (read-only), encrypted with age to the repo's PUBLIC recipient
(the `age:` line in .sops.yaml; the private key is never read), written as `<stack>-<UTC timestamp>.tfstate.age`.
Prints the size and SHA-256 of each encrypted file.

Safety rules, each tested:
- The folder must be outside any git working tree (this repository by path, and anything where
  `git rev-parse --is-inside-work-tree` succeeds: worktrees, junctions, subst drives). State can hold secret values.
- Byte-exact: terraform's stdout is copied as raw bytes straight into age's stdin (two processes, stream to stream).
  No PowerShell string is in the path, so no console code page (IBM437 on some PCs) or 5.1 encoding can garble it.
- No plaintext file is written on backup. A failed run removes its partial file.
- Restore decrypts to a temp file outside any git working tree, runs `terraform state push <file>`, and deletes the
  temp file in a finally block. It pushes to whatever backend the stack's folder is initialised with: read the runbook.

-Terraform and -Age name the executables so the tests can stand in for them.
#>
param(
  [string]$OutDir = $env:FLEET_STATE_BACKUP_DIR,
  # The stacks that keep state in a remote backend. infra/aws/bootstrap keeps local state (it creates the bucket);
  # it is not backed up here (runbook says why).
  [string[]]$Stacks = @('infra/aws/fleet', 'infra/gcp/fleet', 'infra/gcp/gke', 'infra/homelab'),
  [string]$Recipient,
  [string]$Terraform = 'terraform',
  [string]$Age = 'age',
  [switch]$Restore,
  [string]$File,
  [string]$Stack,
  [string]$Identity
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path

# .NET and child processes resolve relative paths against the process's launch folder, not PowerShell's
# Set-Location. Resolve every path parameter against PowerShell's location up front.
function Resolve-Here([string]$Path) {
  $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

function Assert-OutsideRepo([string]$Path, [string]$What) {
  $target = (Resolve-Here $Path).TrimEnd('\', '/')
  $root = $repo.TrimEnd('\', '/')
  $cmp = if ($IsLinux -or $IsMacOS) { 'Ordinal' } else { 'OrdinalIgnoreCase' }
  $sep = [System.IO.Path]::DirectorySeparatorChar
  if ($target.Equals($root, $cmp) -or $target.StartsWith($root + $sep, $cmp) -or $target.StartsWith($root + '/', $cmp)) {
    throw "Refusing: $What is inside the repository working tree. Use a folder outside it."
  }
  # Covers worktrees, junctions and subst drives: ask git, from the nearest folder that exists.
  $probe = $target
  while ($probe -and -not (Test-Path -LiteralPath $probe -PathType Container)) { $probe = Split-Path -Parent $probe }
  if ($probe) {
    $ErrorActionPreference = 'Continue'  # 5.1 turns git's stderr into a terminating error under 'Stop'
    $inside = & git -C $probe rev-parse --is-inside-work-tree 2>$null
    $ErrorActionPreference = 'Stop'
    $gitOk = ($LASTEXITCODE -eq 0 -and "$inside".Trim() -eq 'true')
    $global:LASTEXITCODE = 0  # git's 128 ("not a repository") is the good answer here; do not leak it as our exit code
    if ($gitOk) {
      throw "Refusing: $What is inside a git working tree. Use a folder outside any repository."
    }
  }
  $target
}

function Quote([string]$s) { '"' + ($s -replace '"', '\"') + '"' }

function Start-Native([string]$Exe, [string]$ArgString, [bool]$RedirIn, [bool]$RedirOut) {
  $cmd = Get-Command $Exe -CommandType Application -ErrorAction Stop | Select-Object -First 1
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = $cmd.Source
  $psi.Arguments = $ArgString
  $psi.WorkingDirectory = (Get-Location).ProviderPath
  $psi.UseShellExecute = $false
  $psi.RedirectStandardInput = $RedirIn
  $psi.RedirectStandardOutput = $RedirOut
  # Windows PowerShell 5.1 (.NET Framework) builds the child's stdin writer from the console input code page and
  # writes that encoding's preamble first: under a UTF-8 console (chcp 65001, a pwsh 7 parent) every byte stream
  # to age starts with a BOM. Only in that case, set a preamble-free encoding while the child starts and restore
  # it afterwards; we write raw bytes to BaseStream, so the encoding never touches the data.
  $oldIn = $null
  if ($RedirIn -and $PSVersionTable.PSEdition -eq 'Desktop') {
    try {
      $cur = [Console]::InputEncoding
      if ($cur.GetPreamble().Length -gt 0) {
        $oldIn = $cur
        [Console]::InputEncoding = New-Object System.Text.UTF8Encoding $false
      }
    } catch { $oldIn = $null }  # no console attached: nothing to inherit
  }
  try { [System.Diagnostics.Process]::Start($psi) }
  finally { if ($oldIn) { [Console]::InputEncoding = $oldIn } }
}

# Copies raw bytes from one stream to another; returns how many.
function Copy-Bytes($From, $To) {
  $buf = New-Object byte[] 65536
  $total = [long]0
  while (($n = $From.Read($buf, 0, $buf.Length)) -gt 0) { $To.Write($buf, 0, $n); $total += $n }
  $To.Flush()
  $total
}

if ($Restore) {
  if (-not $File -or -not $Stack -or -not $Identity) { throw '-Restore needs -File, -Stack and -Identity.' }
  $File = Resolve-Here $File; $Stack = Resolve-Here $Stack; $Identity = Resolve-Here $Identity
  $tempDir = Assert-OutsideRepo ([System.IO.Path]::GetTempPath()) 'the temp folder'
  $tmp = Join-Path $tempDir ('fleet-state-restore-' + [guid]::NewGuid().ToString('N') + '.tfstate')
  try {
    $pAge = Start-Native $Age ("-d -i $(Quote $Identity) -o $(Quote $tmp) $(Quote $File)") $false $false
    $pAge.WaitForExit()
    if ($pAge.ExitCode -ne 0) { throw 'age -d failed' }
    # Backups made by Windows PowerShell 5.1 under a UTF-8 console before the BOM fix start with EF BB BF. A state
    # file never legitimately starts with one, and terraform rejects it: strip exactly one.
    $bytes = [System.IO.File]::ReadAllBytes($tmp)
    if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
      $rest = New-Object byte[] ($bytes.Length - 3)
      [Array]::Copy($bytes, 3, $rest, 0, $rest.Length)
      [System.IO.File]::WriteAllBytes($tmp, $rest)
    }
    $tf =Start-Native $Terraform ("`"-chdir=$Stack`" state push $(Quote $tmp)") $false $false
    $tf.WaitForExit()
    if ($tf.ExitCode -ne 0) { throw "terraform state push failed for $Stack" }
  } finally {
    Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
  }
  return
}

if (-not $OutDir) { throw 'Give -OutDir or set FLEET_STATE_BACKUP_DIR.' }
$target = Assert-OutsideRepo $OutDir $OutDir

if (-not $Recipient) {
  $sops = Get-Content -Raw (Join-Path $repo '.sops.yaml')
  # Only the FIRST age1 recipient is used. If .sops.yaml gains more (a second key, a rotation), extend this to
  # pass every recipient to age with repeated -r flags.
  $m = [regex]::Match($sops, 'age:\s*(age1[a-z0-9]+)')
  if (-not $m.Success) { throw 'No age recipient found in .sops.yaml.' }
  $Recipient = $m.Groups[1].Value
}
if ($Recipient -notmatch '^age1[a-z0-9]+$') { throw 'The recipient must be an age public key (age1...).' }

New-Item -ItemType Directory -Force -Path $target | Out-Null
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd\THHmmss\Z')

foreach ($stack in $Stacks) {
  # Name the file from the part of the path after "infra" (e.g. gcp-fleet), so an absolute stack path such as
  # C:\...\infra\gcp\fleet never puts a drive colon in the name: on NTFS "D:\out\C:\x" silently writes an
  # alternate data stream of a file called C, leaving a 0-byte file that looks like a failed backup.
  $parts = @($stack -split '[/\\]' | Where-Object { $_ -ne '' })
  $at = [Array]::LastIndexOf([string[]]$parts, 'infra')
  if ($at -ge 0 -and $at -lt $parts.Count - 1) { $parts = $parts[($at + 1)..($parts.Count - 1)] }
  $name = ($parts -join '-') -replace '[^A-Za-z0-9._-]', '_'
  if ($name -eq '') { throw "cannot name a backup for stack '$stack'" }
  $file = Join-Path $target "$name-$stamp.tfstate.age"
  $tf = $null; $ag = $null; $ok = $false
  try {
    $tf = Start-Native $Terraform ("`"-chdir=$(Resolve-Here $stack)`" state pull") $false $true
    $ag = Start-Native $Age ("-r $Recipient -o $(Quote $file)") $true $false
    $bytes = Copy-Bytes $tf.StandardOutput.BaseStream $ag.StandardInput.BaseStream
    $ag.StandardInput.Close()
    $tf.WaitForExit(); $ag.WaitForExit()
    if ($tf.ExitCode -ne 0) { throw "terraform state pull failed for $stack" }
    if ($bytes -eq 0) { throw "Empty state from $stack; nothing was written for it." }
    if ($ag.ExitCode -ne 0) { throw "age failed for $stack" }
    if (-not (Test-Path -LiteralPath $file) -or (Get-Item -LiteralPath $file).Length -eq 0) {
      throw "No encrypted file was produced for $stack."
    }
    $ok = $true
  } finally {
    # Also runs on Ctrl+C and early age exits: stop any child still alive (with its children: the stand-ins and
    # terraform wrappers are .cmd/launcher processes) and never leave a partial file.
    foreach ($p in @($tf, $ag)) {
      if ($p -and -not $p.HasExited) {
        & taskkill.exe /PID $p.Id /T /F *> $null
        try { $p.Kill() } catch { }
      }
    }
    if (-not $ok) { Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue }
  }
  $info = Get-Item -LiteralPath $file
  $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLower()
  '{0}  {1} bytes  sha256 {2}' -f $info.Name, $info.Length, $hash
}
