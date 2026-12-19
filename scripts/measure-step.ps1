<#
Runs one command and measures its memory (ADR 0120). Every -IntervalSeconds (default 2) it records the private memory
of the started process plus all its descendants and the PC's available memory, into a CSV under .measure/ (git-ignored):
  ./scripts/measure-step.ps1 -- bash scripts/check.sh full
  ./scripts/measure-step.ps1 -IntervalSeconds 1 -OutDir $env:TEMP -- dotnet build
-Label names the run (file <label>-<timestamp>.csv; default: the command's name).
CSV columns: timestamp, tree_private_mb (the command and its descendants), available_mb, process_count, cpu_busy_pct,
then <family>_mb for every family in observability/process-families.json plus other: the private memory of ALL
processes on the machine by family (claude, node, python, dotnet, java, postgres, docker, ollama, shell, other).
review/tools/measure-chart.mjs draws these CSVs. The command's own output passes through
unchanged; this script adds one summary line at the end and exits with the command's exit code.
Why every 2 s: the Alloy scrape runs every 60 s, which misses the peaks of a 4-minute check.
Runs in PowerShell 7 and Windows PowerShell 5.1.
#>
[CmdletBinding(PositionalBinding = $false)]   # the command's words go to $Run, never to the parameters
param(
  [double]$IntervalSeconds = 2,
  [string]$OutDir = (Join-Path $PSScriptRoot '..\.measure'),
  [string]$Label = '',
  [Parameter(ValueFromRemainingArguments)][string[]]$Run
)
$ErrorActionPreference = 'Stop'
if ($Run.Count -and $Run[0] -eq '--') { $Run = $Run[1..($Run.Count - 1)] }
if (-not $Run -or $Run.Count -eq 0) { throw 'measure-step.ps1: give a command after --' }
if ($IntervalSeconds -le 0) { throw 'measure-step.ps1: -IntervalSeconds must be above 0' }

$exe = Get-Command $Run[0] -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $exe) { throw "measure-step.ps1: '$($Run[0])' is not an executable on PATH" }

# Windows command-line quoting for one argument.
function ConvertTo-Arg([string]$a) {
  if ($a -ne '' -and $a -notmatch '[\s"]') { return $a }
  return '"' + ($a -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

$availableCounter = New-Object System.Diagnostics.PerformanceCounter('Memory', 'Available MBytes')
$cpuCounter = New-Object System.Diagnostics.PerformanceCounter('Processor', '% Processor Time', '_Total')
[void]$cpuCounter.NextValue()   # the first reading of a rate counter is always 0

# Process name (lower case, no .exe, no "#1" suffix) -> family, from the one shared list.
$familyOf = @{}
$familyNames = @()
$fams = (Get-Content -Raw (Join-Path $PSScriptRoot '..\observability\process-families.json') | ConvertFrom-Json).families
foreach ($f in $fams.PSObject.Properties) {
  $familyNames += $f.Name
  foreach ($n in $f.Value) { $familyOf[$n.ToLowerInvariant()] = $f.Name }
}
$familyNames += 'other'

function Get-Sample([int]$rootPid) {
  $all = @(Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, PrivatePageCount, Name)
  $children = @{}
  foreach ($p in $all) {
    $key = [int]$p.ParentProcessId
    if (-not $children.ContainsKey($key)) { $children[$key] = New-Object System.Collections.Generic.List[object] }
    $children[$key].Add($p)
  }
  $byId = @{}
  foreach ($p in $all) { $byId[[int]$p.ProcessId] = $p }
  $seen = New-Object System.Collections.Generic.HashSet[int]
  $queue = New-Object System.Collections.Generic.Queue[int]
  if ($byId.ContainsKey($rootPid)) { $queue.Enqueue($rootPid); [void]$seen.Add($rootPid) }
  $bytes = [double]0
  while ($queue.Count -gt 0) {
    $id = $queue.Dequeue()
    $bytes += [double]$byId[$id].PrivatePageCount
    if ($children.ContainsKey($id)) {
      foreach ($c in $children[$id]) {
        $cid = [int]$c.ProcessId
        if ($cid -ne $id -and $seen.Add($cid)) { $queue.Enqueue($cid) }   # Add is false for a reused or repeated id
      }
    }
  }
  $fam = [ordered]@{}
  foreach ($n in $familyNames) { $fam[$n] = [double]0 }
  foreach ($p in $all) {
    $name = ($p.Name -replace '\.exe$', '' -replace '#\d+$', '').ToLowerInvariant()
    $key = if ($familyOf.ContainsKey($name)) { $familyOf[$name] } else { 'other' }
    $fam[$key] += [double]$p.PrivatePageCount
  }
  [pscustomobject]@{
    Fam = $fam
    Cpu = [math]::Round($cpuCounter.NextValue(), 1)
    Time = (Get-Date).ToString('o')
    TreeMb = [math]::Round($bytes / 1MB, 1)
    AvailableMb = [math]::Round($availableCounter.NextValue(), 0)
    Count = $seen.Count
  }
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
if (-not $Label) { $Label = [IO.Path]::GetFileNameWithoutExtension($exe.Source) }
$Label = $Label -replace '[^A-Za-z0-9._-]', '_'
$csv = Join-Path (Resolve-Path $OutDir) ('{0}-{1}.csv' -f $Label, (Get-Date -Format 'yyyyMMdd-HHmmss'))
# Windows PowerShell 5.1 writes a #TYPE line unless told not to; PowerShell 7 never does and warns about the switch.
$typeInfo = if ($PSVersionTable.PSVersion.Major -lt 6) { @{ NoTypeInformation = $true } } else { @{} }
$rows = New-Object System.Collections.Generic.List[object]

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $exe.Source
$psi.Arguments = (@($Run | Select-Object -Skip 1) | ForEach-Object { ConvertTo-Arg $_ }) -join ' '
$psi.UseShellExecute = $false      # no redirect: the child writes straight to this console
$psi.WorkingDirectory = (Get-Location).Path
$clock = [Diagnostics.Stopwatch]::StartNew()
$proc = [System.Diagnostics.Process]::Start($psi)
try {
  do {
    $rows.Add((Get-Sample $proc.Id))
  } while (-not $proc.WaitForExit([int]($IntervalSeconds * 1000)))
  $proc.WaitForExit()
  $rows.Add((Get-Sample $proc.Id))   # one more after it ended: the machine's memory once the tree is gone
  $code = $proc.ExitCode
} finally {
  if (-not $proc.HasExited) { try { $proc.Kill() } catch { } }
  $rows | ForEach-Object {
    $r = $_
    $o = [ordered]@{ timestamp = $r.Time; tree_private_mb = $r.TreeMb; available_mb = $r.AvailableMb; process_count = $r.Count; cpu_busy_pct = $r.Cpu }
    foreach ($n in $familyNames) { $o["${n}_mb"] = [math]::Round($r.Fam[$n] / 1MB, 1) }
    [pscustomobject]$o } |
    Export-Csv -Path $csv @typeInfo -Encoding UTF8
}

$peak = ($rows | Measure-Object TreeMb -Maximum).Maximum
$low = ($rows | Measure-Object AvailableMb -Minimum).Minimum
Write-Output ('measure-step: duration {0:N0} s, peak tree {1:N0} MB, lowest available {2:N0} MB, exit code {3}, samples {4}' -f $clock.Elapsed.TotalSeconds, $peak, $low, $code, $rows.Count)
exit $code
