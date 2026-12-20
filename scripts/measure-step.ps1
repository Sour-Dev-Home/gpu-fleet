<#
Runs one command and measures its memory (ADR 0120). Every -IntervalSeconds (default 2) it records the private working
set (physical RAM held by the process alone) of the started process plus all its descendants and the PC's available memory, into a CSV under .measure/ (git-ignored):
  ./scripts/measure-step.ps1 -- bash scripts/check.sh full
  ./scripts/measure-step.ps1 -IntervalSeconds 1 -OutDir $env:TEMP -- dotnet build
-Label names the run (file <label>-<timestamp>.csv; default: the command's name).
CSV columns: timestamp, tree_ws_mb (the command and its descendants), available_mb, total_mb (installed RAM),
process_count, cpu_busy_pct, then <family>_ws_mb for every family in observability/process-families.json plus other:
the private working set of ALL processes on the machine by family (claude, node, python, dotnet, java, postgres, docker, ollama, shell, other).
review/tools/measure-chart.mjs draws these CSVs. The command's own output passes through
unchanged; this script adds one summary line at the end and exits with the command's exit code.
Why every 2 s: the Alloy scrape runs every 60 s, which misses the peaks of a 4-minute check.
All memory columns are physical RAM, the same quantity as the Alloy metric windows_process_working_set_private_bytes, so
the families plus available_mb add up to at most total_mb. (Commit/PrivatePageCount would not: it includes page-file memory.)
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
# Windows performance counters and process APIs: refuse at once elsewhere ($IsWindows exists from PowerShell 6; 5.1 is Windows).
$onWindows = ($PSVersionTable.PSVersion.Major -lt 6) -or $IsWindows
if ($env:MEASURE_STEP_TEST_PRETEND_NOT_WINDOWS) { $onWindows = $false }
if (-not $onWindows) { throw 'measure-step.ps1: needs Windows (it reads Windows performance counters)' }
if ($Run.Count -and $Run[0] -eq '--') { $Run = $Run[1..($Run.Count - 1)] }
if (-not $Run -or $Run.Count -eq 0) { throw 'measure-step.ps1: give a command after --' }
if ($IntervalSeconds -le 0) { throw 'measure-step.ps1: -IntervalSeconds must be above 0' }

$exe = Get-Command $Run[0] -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $exe) { throw "measure-step.ps1: '$($Run[0])' is not an executable on PATH" }
# WSL's bash comes before Git's on some PATHs: check.sh would then run inside WSL, and its memory would sit in
# vmmemWSL, outside the process tree being measured.
if ($exe.Source -match '(?i)\\(system32|sysnative|syswow64)\\bash\.exe$|\\WindowsApps\\bash\.exe$') {
  throw "measure-step.ps1: '$($Run[0])' resolves to $($exe.Source), the WSL bash, whose memory is not in the measured tree. Give Git's bash instead: & `"`$env:ProgramFiles\Git\bin\bash.exe`" ..."
}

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

# Numbers in the CSV never depend on the culture: the renderer splits on commas and reads "." decimals.
$inv = [Globalization.CultureInfo]::InvariantCulture
function Format-Num([double]$v, [string]$fmt = '0.0') { $v.ToString($fmt, $inv) }

# Processes seen in the tree so far, keyed "pid:creation ticks" (a reused PID has a new creation time). They keep
# counting while they live, so orphans such as MSBuild nodes and VBCSCompiler outlast their parent.
$tracked = New-Object System.Collections.Generic.HashSet[string]
$sampleCalls = 0
$totalMb = [math]::Round((Get-CimInstance Win32_ComputerSystem -Property TotalPhysicalMemory).TotalPhysicalMemory / 1MB, 0)
$slowSamples = 0
$maxSampleSeconds = [double]0
$abortAfter = 0
[void][int]::TryParse($env:MEASURE_STEP_TEST_ABORT_AFTER, [ref]$abortAfter)   # test hook: abort after N samples
$failFirst = 0
[void][int]::TryParse($env:MEASURE_STEP_TEST_FAIL_SAMPLES, [ref]$failFirst)   # test hook: fail the first N samples

function Get-Sample([int]$rootPid) {
  $script:sampleCalls++
  if ($abortAfter -gt 0 -and $script:sampleCalls -gt $abortAfter) { throw 'test: abort' }
  if ($script:sampleCalls -le $failFirst) { throw 'test: sampling failed' }
  $all = @(Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, Name, CreationDate)
  # One query for every process's private working set; instances are named name, name#1, ... so map by IDProcess.
  $ws = @{}
  foreach ($q in @(Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -Property IDProcess, WorkingSetPrivate)) {
    $ws[[int]$q.IDProcess] = [double]$q.WorkingSetPrivate
  }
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
  foreach ($p in $all) {   # earlier members of the tree that are still alive
    $pid1 = [int]$p.ProcessId
    if ($tracked.Contains("${pid1}:$($p.CreationDate.Ticks)") -and $seen.Add($pid1)) { $queue.Enqueue($pid1) }
  }
  $bytes = [double]0
  while ($queue.Count -gt 0) {
    $id = $queue.Dequeue()
    if ($ws.ContainsKey($id)) { $bytes += $ws[$id] }
    if ($children.ContainsKey($id)) {
      foreach ($c in $children[$id]) {
        $cid = [int]$c.ProcessId
        # A child created before its parent is a reused parent PID, not a child.
        if ($cid -ne $id -and $c.CreationDate -ge $byId[$id].CreationDate -and $seen.Add($cid)) { $queue.Enqueue($cid) }
      }
    }
  }
  foreach ($id in $seen) { [void]$tracked.Add("${id}:$($byId[$id].CreationDate.Ticks)") }
  $fam = [ordered]@{}
  foreach ($n in $familyNames) { $fam[$n] = [double]0 }
  foreach ($p in $all) {
    $name = ($p.Name -replace '\.exe$', '' -replace '#\d+$', '').ToLowerInvariant()
    $key = if ($familyOf.ContainsKey($name)) { $familyOf[$name] } else { 'other' }
    if ($ws.ContainsKey([int]$p.ProcessId)) { $fam[$key] += $ws[[int]$p.ProcessId] }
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
$skipped = 0
# A failed sample (CIM hiccup, counter error) is skipped and counted; it never stops the measured command.
function Add-Sample([int]$id) {
  $t = [Diagnostics.Stopwatch]::StartNew()
  try { $rows.Add((Get-Sample $id)) } catch { if ($_.Exception.Message -eq 'test: abort') { throw }; $script:skipped++ }
  $s = $t.Elapsed.TotalSeconds
  if ($s -gt $script:maxSampleSeconds) { $script:maxSampleSeconds = $s }
  if ($s -gt $IntervalSeconds) { $script:slowSamples++ }
}
$normalEnd = $false
$proc = [System.Diagnostics.Process]::Start($psi)
try {
  do {
    Add-Sample $proc.Id
  } while (-not $proc.WaitForExit([int]($IntervalSeconds * 1000)))
  $proc.WaitForExit()
  if ($env:MEASURE_STEP_TEST_ABORT_AT_END) { throw 'test: abort after the root exited' }   # test hook: abort once the root is gone
  Add-Sample $proc.Id   # one more after it ended: the machine's memory once the tree is gone
  $code = $proc.ExitCode
  $normalEnd = $true
} finally {
  # Ctrl+C or an abort: kill the whole tree, not only the root, and every tracked descendant that outlived a dead root
  if (-not $proc.HasExited) { & taskkill.exe /T /F /PID $proc.Id *> $null }
  if (-not $normalEnd) {
    try {
      foreach ($p in @(Get-CimInstance Win32_Process -Property ProcessId, CreationDate)) {
        if ($tracked.Contains("$([int]$p.ProcessId):$($p.CreationDate.Ticks)")) { & taskkill.exe /T /F /PID $p.ProcessId *> $null }
      }
    } catch { }   # best effort: the abort itself must go on
  }
  $rows | ForEach-Object {
    $r = $_
    $o = [ordered]@{ timestamp = $r.Time; tree_ws_mb = (Format-Num $r.TreeMb); available_mb = (Format-Num $r.AvailableMb '0'); total_mb = (Format-Num $totalMb '0'); process_count = (Format-Num $r.Count '0'); cpu_busy_pct = (Format-Num $r.Cpu) }
    foreach ($n in $familyNames) { $o["${n}_ws_mb"] = Format-Num ($r.Fam[$n] / 1MB) }
    [pscustomobject]$o } |
    Export-Csv -Path $csv @typeInfo -Encoding UTF8
}

$skipNote = if ($skipped) { ", skipped $skipped samples" } else { '' }
$slowNote = if ($slowSamples) { ", WARNING: $slowSamples samples took longer than the $IntervalSeconds s interval (slowest {0:N1} s), so the sampling is coarser than asked" -f $maxSampleSeconds } else { '' }
if ($rows.Count -eq 0) {
  Write-Output ('measure-step: duration {0:N0} s, no samples (all {1} failed), exit code {2}{3}' -f $clock.Elapsed.TotalSeconds, $skipped, $code, $slowNote)
} else {
  $peak = ($rows | Measure-Object TreeMb -Maximum).Maximum
  $low = ($rows | Measure-Object AvailableMb -Minimum).Minimum
  Write-Output ('measure-step: duration {0:N0} s, peak tree {1:N0} MB, lowest available {2:N0} MB, exit code {3}, samples {4}{5}{6}' -f $clock.Elapsed.TotalSeconds, $peak, $low, $code, $rows.Count, $skipNote, $slowNote)
}
exit $code
