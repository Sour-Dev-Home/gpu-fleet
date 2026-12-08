<#
Fleet contributor installer (ADR 0044; spec docs/superpowers/specs/2026-12-01-contributor-installer-design.md).
Started by install.cmd. Installs under %LOCALAPPDATA%\FleetWorker for this Windows user, without admin rights;
every download is checked against a SHA-256 in pins.json before it is used. Running a newer installer over an old
install updates it and keeps the token and the model.
#>
param(
    [Parameter(Position = 0)][string]$Invite,  # the .fleetinvite; default: the one next to this script
    [switch]$TestMode                          # Windows Sandbox test: no GPU check, no ROCm (docs/runbook.md)
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Stop-Install([string]$Message) {
    Write-Host ''
    Write-Host $Message -ForegroundColor Yellow
    # No console (-NonInteractive, redirected input): Read-Host throws, and the trap below would re-enter here.
    try { [void](Read-Host 'Press Enter to close') } catch { }
    exit 1
}
function Assert-Exit([string]$What) {
    if ($LASTEXITCODE -ne 0) { Stop-Install "$What failed (exit $LASTEXITCODE). Run install.cmd again; if it repeats, send the maintainer a screenshot." }
}
# Any other error (a failed download, a hash mismatch) also waits for Enter: install.cmd's window would otherwise
# close before the contributor can read it.
trap { Stop-Install ("The install stopped: $($_.Exception.Message) Run install.cmd again; if it repeats, send the maintainer a screenshot.") }

Import-Module (Join-Path $PSScriptRoot 'FleetInstaller.psm1') -Force
$pins = Read-Pins -Path (Join-Path $PSScriptRoot 'pins.json')

$notReady = @(Test-ReleasePins -Pins $pins)
if ($notReady.Count -gt 0) { Stop-Install "This installer was not built for release ($($notReady -join ', ')). Ask the maintainer for the release zip." }
$lock = Enter-FleetLock
if ($null -eq $lock) {
    Stop-Install 'Fleet is running. Close its window (Ctrl+C), then run install.cmd again.'
}

$root = Join-Path $env:LOCALAPPDATA 'FleetWorker'
$tokenFile = Join-Path $root 'token.dpapi'
$updating = Test-Path -LiteralPath $tokenFile

# 1. The invite, before anything else: a bad one costs nothing.
$inviteFile = $null
$accepted = $null
if ($Invite) {
    $inviteFile = (Resolve-Path -LiteralPath $Invite).ProviderPath
} else {
    $found = @(Get-ChildItem -LiteralPath $PSScriptRoot -Filter '*.fleetinvite' -File)
    if ($found.Count -gt 1) { Stop-Install 'There is more than one .fleetinvite file next to the installer. Keep only yours and run install.cmd again.' }
    if ($found.Count -eq 1) { $inviteFile = $found[0].FullName }
}
if ($inviteFile) {
    if ((Get-Item -LiteralPath $inviteFile).Length -gt 4096) { Stop-Install 'That file is too large to be an invite.' }
    $accepted = Test-Invite -Text ([System.IO.File]::ReadAllText($inviteFile)) -BrokerUrl $pins.broker_url
    if (-not $accepted.Ok) { Stop-Install $accepted.Message }
    Write-Host $accepted.Message
} elseif (-not $updating) {
    Stop-Install 'Put the .fleetinvite file you were sent next to install.cmd, then run install.cmd again.'
}

# 2. The hardware, before any download (spec section 1).
$gpu = $null
if (-not $TestMode) {
    $gpu = Get-GpuVerdict -Adapters @(Get-GpuInventory)
    if (-not $gpu.Ok) { Stop-Install $gpu.Message }
    Write-Host $gpu.Message
}
$needed = 12GB
if ($updating) { $needed = 3GB }
$drive = New-Object System.IO.DriveInfo ([System.IO.Path]::GetPathRoot($env:LOCALAPPDATA))
$disk = Test-FreeDisk -FreeBytes $drive.AvailableFreeSpace -NeededBytes $needed
if (-not $disk.Ok) { Stop-Install $disk.Message }

# 3. Folders, and the marker uninstall.ps1 insists on before it deletes anything.
foreach ($d in 'app', 'downloads', 'logs', 'models', 'results') { New-Item -ItemType Directory -Force -Path (Join-Path $root $d) | Out-Null }
[System.IO.File]::WriteAllText((Join-Path $root '.fleetworker'), $pins.version)
$downloads = Join-Path $root 'downloads'
Stop-PrivateOllama -Root $root

# 4. uv, Python 3.12 and the worker, all hash-checked.
Write-Host 'Downloading uv (16 MB)...'
$uvZip = Join-Path $downloads 'uv.zip'
Save-PinnedFile -Url $pins.uv.url -Sha256 $pins.uv.sha256 -Path $uvZip
Expand-PinnedZip -Zip $uvZip -Destination (Join-Path $root 'uv')
$uv = (Get-ChildItem -LiteralPath (Join-Path $root 'uv') -Recurse -Filter 'uv.exe' | Select-Object -First 1).FullName
$env:UV_NO_CONFIG = '1'  # ignore any uv.toml this user has
$env:UV_PYTHON_INSTALL_DIR = Join-Path $root 'python'
$env:UV_CACHE_DIR = Join-Path $downloads 'uv-cache'
Write-Host "Installing Python $($pins.python)..."
# No python3.12.exe in ~\.local\bin and no registry entry: nothing outside FleetWorker for uninstall to miss.
& $uv python install --no-bin --no-registry $pins.python
Assert-Exit 'Installing Python'
# The worker (ADR 0095): this release's app bundle side by side as app-<v> and venv-<v>, by the same code path as
# the launcher's updates, then current.txt points at it.
Write-FleetConfig -Pins $pins -Root $root  # before the venv step, which reads the Python pin from it
$bundle = Join-Path $PSScriptRoot $pins.app.file
if (-not (Test-FileHash -Path $bundle -Sha256 $pins.app.sha256)) { Stop-Install 'The worker bundle in this zip does not match its pinned SHA-256. Ask the maintainer for a fresh copy.' }
Write-Host 'Installing the worker and its dependencies (about 150 MB)...'
$previous = Get-CurrentFleetVersion -Root $root
if (-not (Test-FleetVersionComplete -Root $root -Version $pins.version -Sha256 $pins.app.sha256)) {
    if ($previous -ceq $pins.version) { $previous = $null }  # reinstalling the same version: nothing else to keep
    Install-FleetVersion -Root $root -Version $pins.version -Zip $bundle -Sha256 $pins.app.sha256
}
Switch-FleetVersion -Root $root -Version $pins.version
$keep = @($pins.version)
if ($previous) { $keep += $previous }
Remove-OldFleetVersions -Root $root -Keep $keep

# 5. The private Ollama (spec section 1): its own copy, so the contributor's Ollama, if any, is untouched.
$ollamaDir = Join-Path $root 'ollama'
$flavour = 'cuda'
if ($null -ne $gpu -and $gpu.Vendor -ceq 'amd') { $flavour = 'rocm' }
$want = "$($pins.ollama_version) $flavour"
$stamp = Join-Path $ollamaDir 'fleet-version.txt'
$have = ''
if (Test-Path -LiteralPath $stamp) { $have = [System.IO.File]::ReadAllText($stamp).Trim() }
if ($have -cne $want) {
    Write-Host 'Downloading Ollama (1.7 GB; this takes a while)...'
    $zip = Join-Path $downloads 'ollama.zip'
    Save-PinnedFile -Url $pins.ollama.url -Sha256 $pins.ollama.sha256 -Path $zip
    Expand-PinnedZip -Zip $zip -Destination $ollamaDir
    Remove-Item -LiteralPath $zip -Force
    if ($flavour -ceq 'rocm') {
        Write-Host 'Downloading the AMD part of Ollama (270 MB)...'
        $rocm = Join-Path $downloads 'ollama-rocm.zip'
        Save-PinnedFile -Url $pins.ollama_rocm.url -Sha256 $pins.ollama_rocm.sha256 -Path $rocm
        Expand-PinnedZip -Zip $rocm -Destination $ollamaDir -Keep
        Remove-Item -LiteralPath $rocm -Force
    }
    [System.IO.File]::WriteAllText($stamp, $want)
}

# 6. The app files and the shortcuts.
foreach ($f in 'start.ps1', 'uninstall.ps1', 'FleetInstaller.psm1') {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $f) -Destination (Join-Path $root 'app') -Force
}
Get-ChildItem -LiteralPath (Join-Path $root 'app') -File | Unblock-File
New-FleetShortcuts -AppDir (Join-Path $root 'app')
# The layout before ADR 0095: one venv, and pins.json beside the scripts. Removed only now, once the new launcher
# is in place: an install cut short before here leaves the old start.ps1 and everything it needs.
Remove-Item -LiteralPath (Join-Path $root 'venv') -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath (Join-Path (Join-Path $root 'app') 'pins.json') -Force -ErrorAction SilentlyContinue

# 7. Last: the token, stored with DPAPI for this Windows user; then the invite is deleted (spec section 2).
if ($null -ne $accepted) {
    Protect-FleetToken -Token $accepted.Token -Path $tokenFile
    $accepted = $null
    Remove-Item -LiteralPath $inviteFile -Force
}
$lock.ReleaseMutex()
$lock.Dispose()
Write-Host ''
Write-Host 'Installed.' -ForegroundColor Green
Write-Host "Start 'Fleet - contribute GPU' from the Start menu. The first start downloads the model (about 6 GB)."
[void](Read-Host 'Press Enter to close')
