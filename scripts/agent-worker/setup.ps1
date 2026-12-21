#Requires -Version 7
<#
.SYNOPSIS
Prepares a project's Claude config folder for fleet agent jobs on this worker (ADR 0117).

.DESCRIPTION
Run after the project's own setup (for Metaphor, its scripts/setup/claude.ps1 builds the config folder). Copies the
game-launch and git-stash guards into <ConfigDir>/fleet-hooks and registers them as one PreToolUse hook entry, and adds
Edit and Write denies for this machine's game and save folders. Every other setting is kept; a second run changes
nothing.

.EXAMPLE
./scripts/agent-worker/setup.ps1 -ConfigDir "$env:LOCALAPPDATA\fleet\agent\claude-metaphor" `
    -DenyDir 'D:\Games\Metaphor ReFantazio', "$env:APPDATA\SEGA\Metaphor" -Python (Get-Command python).Source
#>
param(
    [Parameter(Mandatory)][string]$ConfigDir,
    [string[]]$DenyDir = @(),
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'

function ConvertTo-RulePath([string]$Dir) {
    $d = $Dir.TrimEnd('\', '/')
    if ($d -match '^([A-Za-z]):[\\/]') {
        $rest = $d.Substring(2) -replace '\\', '/'
        return '//' + $Matches[1].ToLower() + $rest
    }
    if ($d.StartsWith('/')) { return '/' + $d }
    throw "-DenyDir needs an absolute path: $Dir"
}

$rules = foreach ($dir in $DenyDir) { $p = ConvertTo-RulePath $dir; "Edit($p/**)"; "Write($p/**)" }

$hooksDst = Join-Path $ConfigDir 'fleet-hooks'
New-Item -ItemType Directory -Force -Path $hooksDst | Out-Null
$names = 'no_game_launch.py', 'no_git_stash.py'
foreach ($n in $names) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'hooks' $n) -Destination (Join-Path $hooksDst $n) -Force
}

$settingsPath = Join-Path $ConfigDir 'settings.json'
$settings = if (Test-Path -LiteralPath $settingsPath) {
    Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json -AsHashtable
} else { $null }
if ($null -eq $settings) { $settings = [ordered]@{} }
if ($null -eq $settings['hooks']) { $settings['hooks'] = [ordered]@{} }
# Take out this script's own two files only, in a folder named exactly fleet-hooks (either slash, any Python or
# config path): a guard added by hand to the same entry stays (heavy_guard, ADR 0130), and so does my-fleet-hooks/x.py
$ownCommand = '(?<=[\\/])fleet-hooks[\\/]+(?:' + (($names | ForEach-Object { [regex]::Escape($_) }) -join '|') + ')(?![\w.-])'
$kept = @(foreach ($entry in @($settings['hooks']['PreToolUse'])) {
    if (-not $entry) { continue }
    $all = @($entry['hooks'] | Where-Object { $_ })  # an entry without hooks, or with hooks: null, stays as it was
    $others = @($all | Where-Object { "$($_['command'])" -notmatch $ownCommand })
    if ($others.Count -eq $all.Count) { $entry; continue }
    if ($others.Count -gt 0) { $entry['hooks'] = $others; $entry }
})
$commands = @(foreach ($n in $names) {
    [ordered]@{ type = 'command'; command = "`"$Python`" `"$(Join-Path $hooksDst $n)`"" }
})
$settings['hooks']['PreToolUse'] = @($kept) + @([ordered]@{ matcher = 'Bash|PowerShell'; hooks = $commands })

if ($null -eq $settings['permissions']) { $settings['permissions'] = [ordered]@{} }
$deny = [System.Collections.Generic.List[string]]::new()
foreach ($r in @($settings['permissions']['deny'])) { if ($r) { $deny.Add($r) } }
foreach ($r in $rules) { if (-not $deny.Contains($r)) { $deny.Add($r) } }
$settings['permissions']['deny'] = @($deny)

$settings | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $settingsPath -Encoding utf8NoBOM
Write-Host "fleet agent guards registered in $settingsPath"
