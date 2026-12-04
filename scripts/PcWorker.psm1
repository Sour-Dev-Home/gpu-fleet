# Pure helpers for scripts/pc-worker.ps1 and scripts/pc-worker-autostart.ps1 (ADR 0059). No I/O here, so
# pytest can run them under PowerShell 5.1 and 7 (scripts/tests/test_pc_worker_autostart.py).
Set-StrictMode -Version Latest

$script:TaskName = 'Fleet PC worker'
function Get-PcWorkerTaskName { $script:TaskName }

$script:StrippedNames = @('FLEET_IDLE_EXIT', 'FLEET_STOP_CLAIMING_AFTER', 'FLEET_MAX_CONSECUTIVE_FAILURES')
function Get-PcWorkerStrippedNames { $script:StrippedNames }

function Test-PcWorkerCommandLine {
    <# True for a worker process's command line: the fleet-worker entry point, whether python, the uv trampoline or uv itself runs it. #>
    param([AllowNull()][AllowEmptyString()][string]$CommandLine)
    if (-not $CommandLine) { return $false }
    ($CommandLine -match 'fleet[-_]worker') -and ($CommandLine -notmatch 'pc-worker(-autostart)?\.ps1')
}

function Get-PcWorkerStatusText {
    <# One line for -Status: separates "task running but no worker" (stuck at a prompt) from "worker running". #>
    param([string]$TaskState, [bool]$WorkerRunning)
    if ($WorkerRunning) { 'A worker process is running.' }
    elseif ($TaskState -eq 'Running') { 'The task is running but the worker has not started: check its console window (it may be waiting for the vault password).' }
    else { 'No worker process is running.' }
}

function Select-PcWorkerShell {
    <# The shell the task pins: a real pwsh.exe whose path survives updates. Anything under \WindowsApps\ is a last
       resort: the per-user alias is a stub that can fail from a task, and the Store package folder ($PSHOME when
       running the Store build) carries the version in its name, so a Store update removes it. #>
    param([string]$PwshCommand, [string]$PsHomePwsh, [string]$MachinePwsh, [string]$WindowsPowerShell)
    $isStore = { param($p) $p -and $p -like '*\WindowsApps\*' }
    if ($PwshCommand -and -not (& $isStore $PwshCommand)) { return @{ Path = $PwshCommand; Note = 'pwsh found on PATH' } }
    if ($MachinePwsh) { return @{ Path = $MachinePwsh; Note = 'the machine-wide pwsh (Program Files)' } }
    if ($PsHomePwsh -and -not (& $isStore $PsHomePwsh)) { return @{ Path = $PsHomePwsh; Note = 'pwsh from the running PowerShell' } }
    if ($PwshCommand) { return @{ Path = $PwshCommand; Note = 'pwsh Store alias (no real pwsh.exe found)' } }
    if ($PsHomePwsh) { return @{ Path = $PsHomePwsh; Note = 'the Store pwsh package folder: a Store update of PowerShell will break the task; run -Install again after one' } }
    @{ Path = $WindowsPowerShell; Note = 'Windows PowerShell 5.1 (pwsh not found; the vault module may be missing)' }
}

function Enter-PcWorkerInstance {
    <# Takes the named mutex; returns it, or $null if another worker holds it. The caller keeps it for the process lifetime. #>
    param([string]$Name = 'Local\FleetPcWorker')
    $m = New-Object System.Threading.Mutex($false, $Name)
    $got = $false
    try { $got = $m.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $got = $true }
    if ($got) { return $m }
    $m.Dispose()
    $null
}

function Get-PcWorkerEnv {
    <#
    The environment the PC worker runs with: Base minus FLEET_IDLE_EXIT, FLEET_STOP_CLAIMING_AFTER and
    FLEET_MAX_CONSECUTIVE_FAILURES (a stray value from the user's profile must not make an always-on worker
    leave; the launcher sets its own failure cap), plus the pass 1 settings. FLEET_WORKER_ID and OTEL_* are kept
    (identity.py and the telemetry setup rely on them). No --idle-exit and no FLEET_IDLE_EXIT: the worker keeps polling (empty polls back off to
    60 s, worker/src/fleet_worker/backoff.py) until its window is closed.
    #>
    param(
        [Parameter(Mandatory)][hashtable]$Base,
        [Parameter(Mandatory)][string]$BrokerUrl,
        [Parameter(Mandatory)][string]$ResultsHost,
        [Parameter(Mandatory)][string]$Token,
        [string]$Model = 'qwen3-vl:8b-instruct',
        [string]$ModelUrl = 'http://127.0.0.1:11434',
        [string]$ResultsDir = 'results'
    )
    $out = @{}
    foreach ($k in $Base.Keys) {
        if ($k -notin $script:StrippedNames) { $out[$k] = $Base[$k] }
    }
    $out['FLEET_BROKER_URL'] = $BrokerUrl
    $out['FLEET_RESULTS_HOST'] = $ResultsHost
    $out['FLEET_RUNNER'] = 'pass1'
    $out['FLEET_MODEL_URL'] = $ModelUrl
    $out['FLEET_MODEL'] = $Model
    $out['FLEET_RESULTS_DIR'] = $ResultsDir
    $out['FLEET_WORKER_TOKEN'] = $Token
    $out
}

function New-PcWorkerTaskXml {
    <#
    The Scheduled Task definition (Task Scheduler schema 1.2): at logon of this one user, interactive token
    (runs only while logged on; no password is stored), least privilege (no admin), a minimized console, no time
    limit, never two copies.
    #>
    param(
        [Parameter(Mandatory)][string]$Shell,       # full path of pwsh.exe or powershell.exe
        [Parameter(Mandatory)][string]$ScriptPath,  # full path of scripts/pc-worker.ps1
        [Parameter(Mandatory)][string]$UserId,      # DOMAIN\user
        [string]$Delay = 'PT30S'                    # lets the network and Ollama's tray app come up first
    )
    $esc = { param($s) [System.Security.SecurityElement]::Escape($s) }
    $arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File "' + $ScriptPath + '"'
    # The task is a Windows artifact: take the folder by string, since Split-Path on a Linux host (CI) rewrites
    # the backslashes to slashes.
    $cut = $ScriptPath.LastIndexOfAny([char[]]'\/')
    $workDir = if ($cut -gt 0) { $ScriptPath.Substring(0, $cut) } else { $ScriptPath }
    @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Starts the Fleet PC worker (pass 1) at logon. ADR 0059.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$(& $esc $UserId)</UserId>
      <Delay>$Delay</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$(& $esc $UserId)</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <Priority>5</Priority>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <StartWhenAvailable>false</StartWhenAvailable>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$(& $esc $Shell)</Command>
      <Arguments>$(& $esc $arguments)</Arguments>
      <WorkingDirectory>$(& $esc $workDir)</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
}

Export-ModuleMember -Function Get-PcWorkerTaskName, Get-PcWorkerEnv, New-PcWorkerTaskXml, Get-PcWorkerStrippedNames, `
    Test-PcWorkerCommandLine, Get-PcWorkerStatusText, Select-PcWorkerShell, Enter-PcWorkerInstance
