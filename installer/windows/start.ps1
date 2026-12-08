<#
"Fleet - contribute GPU" (ADR 0044, ADR 0095): the launcher the Start-menu shortcut runs. It changes only with an
installer build, so it stays small: take the installer's lock, ask the broker which worker release to run, install
it when it differs (FleetInstaller.psm1 Update-FleetVersion: GitHub's release hosts only, the announced SHA-256, a
new app-<v> and venv-<v>, the last two kept), then run that version's run.ps1. Any update failure runs the
installed version.
#>
param([switch]$TestMode, [ValidateSet('auto', 'pass1', 'render', 'pass1,render')][string]$Runner = 'auto')
# -TestMode: the Windows Sandbox test (docs/runbook.md). -Runner: which job kinds this worker offers; auto is every kind
# its release can set up (ADR 0095), and the broker still decides what this token may receive.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Import-Module (Join-Path $PSScriptRoot 'FleetInstaller.psm1') -Force
$root = Join-Path $env:LOCALAPPDATA 'FleetWorker'

function Stop-Launcher([string]$Message) {
    [Console]::WriteLine($Message)
    [Console]::WriteLine('Press Enter to close.')
    [void][Console]::ReadLine()
}

# The installer's lock, held for the whole session: install, update, start and uninstall never overlap.
# run.ps1 takes no lock of its own (a second Enter-FleetLock in this process would always be refused).
$lock = Enter-FleetLock
if ($null -eq $lock) {
    Stop-Launcher 'Fleet is already running in another window, or its installer or uninstaller is.'
    exit 1
}

function Invoke-Update {
    # The version to run, or $null with the reason in $script:end. The token lives in this function only.
    try {
        $config = Read-FleetConfig -Root $root
        $token = Unprotect-FleetToken -Path (Join-Path $root 'token.dpapi')
    } catch {
        $script:end = 'Fleet cannot read its settings or its token. Run install.cmd again; if it repeats, ask the maintainer for a new invite.'
        return $null
    }
    $update = Update-FleetVersion -Root $root -BrokerUrl $config.broker_url -Token $token
    # One line per start; a full disk must not stop the start.
    try { Add-Content -LiteralPath (Join-Path (Join-Path $root 'logs') 'update.log') -Value ((Get-Date -Format 's') + ' ' + $update.Message) -Encoding Ascii } catch { }
    [Console]::WriteLine($update.Message)
    # Version $null: current.txt exists but can't be read (Update-FleetVersion installs nothing over it), or nothing
    # is installed and no announced version could be installed. Only an unreadable current.txt is never reinstalled
    # from here: a missing one was already repaired above when a release is announced.
    if (-not $update.Version) {
        $script:end = 'No worker version is installed. Run install.cmd again.'
        return $null
    }
    return $update.Version
}

# What to tell the user at the end. Shown only after the lock is released: a window waiting for Enter must not
# block install.cmd or another start.
$script:end = $null
$version = $null
try {
    try {
        $version = Invoke-Update
        if ($version) {
            $run = Join-Path (Join-Path $root ('app-' + $version)) 'run.ps1'
            # That version's session (Ollama, the worker, Ctrl+C), in this window and under this lock. It returns
            # its end message as @{ FleetEnd = '...' } (the last one wins). Its output streams to the window; only
            # that hashtable is kept, anything else passes through. No FleetEnd: 'Stopped.'.
            $script:end = 'Stopped.'
            & $run -Root $root -Version $version -Runner $Runner -TestMode:$TestMode | ForEach-Object {
                if ($_ -is [hashtable] -and $_.ContainsKey('FleetEnd')) { $script:end = [string]$_['FleetEnd'] } else { $_ }
            }
        }
    } catch {
        # Any version's run.ps1, a broken one too: the launcher still ends with a message and a prompt.
        $script:end = "Something went wrong: $($_.Exception.Message)"
    }
} finally {
    $lock.ReleaseMutex()
    $lock.Dispose()
}
if ($script:end) { Stop-Launcher $script:end }
if (-not $version) { exit 1 }
