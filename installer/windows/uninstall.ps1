<#
"Fleet - uninstall" (ADR 0044; spec section 3). Deletes %LOCALAPPDATA%\FleetWorker (Ollama, the model, Python, the
worker, logs and the token) and the Start menu shortcuts, and nothing else. The registry entry stays live until the
maintainer revokes it, so tell them.
#>
param([switch]$Yes)  # no question asked (Windows Sandbox test)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'FleetInstaller.psm1') -Force
$local = [string]$env:LOCALAPPDATA
$root = ''
if ($local) { $root = Join-Path $local 'FleetWorker' }

function Stop-Uninstall([string]$Message, [int]$Code = 0) {
    Write-Host $Message
    # No console (-NonInteractive, redirected input): Read-Host throws.
    try { [void](Read-Host 'Press Enter to close') } catch { }
    exit $Code
}

# Only <LOCALAPPDATA>\FleetWorker with the installer's marker file: never a parent, never another folder.
if (-not (Test-UninstallTarget -Path $root -LocalAppData $local)) { Stop-Uninstall "Nothing to uninstall at $root." }
if (-not $Yes) {
    $answer = Read-Host 'Remove Fleet from this PC (about 9 GB: Ollama, the model, the worker, the logs and your invite token)? Type yes'
    if ($answer -ne 'yes') { Stop-Uninstall 'Nothing was removed.' }  # case-insensitive on purpose: Yes, YES
}
# The installer's lock: install, start and uninstall never run at the same time.
$lock = Enter-FleetLock
if ($null -eq $lock) {
    Stop-Uninstall 'Close the Fleet window first (Ctrl+C), then uninstall again.' 1
}
$failed = $null
try {
    Stop-PrivateOllama -Root $root
    # Windows cannot delete a folder a process is in: the shortcut starts this one in FleetWorker\app.
    # Set-Location moves PowerShell's location, [Environment]::CurrentDirectory the process's own.
    Set-Location -LiteralPath $env:TEMP
    [Environment]::CurrentDirectory = $env:TEMP
    Remove-FleetShortcuts
    Remove-Item -LiteralPath $root -Recurse -Force
} catch {
    $failed = $_.Exception.Message
} finally {
    $lock.ReleaseMutex()
    $lock.Dispose()
}
if ($failed) { Stop-Uninstall "Not everything was removed: $failed Close every Fleet window, then uninstall again." 1 }
Stop-Uninstall 'Fleet is removed. Please tell the maintainer, so your invite can be switched off too.'
