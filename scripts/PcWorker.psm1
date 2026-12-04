# Pure helpers for scripts/pc-worker.ps1 and scripts/pc-worker-autostart.ps1 (ADR 0059). No I/O here, so
# pytest can run them under PowerShell 5.1 and 7 (scripts/tests/test_pc_worker_autostart.py).
Set-StrictMode -Version Latest

$script:TaskName = 'Fleet PC worker'
function Get-PcWorkerTaskName { $script:TaskName }

function Get-PcWorkerEnv {
    <#
    The environment the PC worker runs with: Base minus every FLEET_* and OTEL_* name (a stray FLEET_IDLE_EXIT
    or FLEET_STOP_CLAIMING_AFTER from the user's profile must not make an always-on worker leave), plus the
    pass 1 settings. No --idle-exit and no FLEET_IDLE_EXIT: the worker keeps polling (empty polls back off to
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
        if ($k -notlike 'FLEET_*' -and $k -notlike 'OTEL_*') { $out[$k] = $Base[$k] }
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
    $workDir = Split-Path -Parent $ScriptPath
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

Export-ModuleMember -Function Get-PcWorkerTaskName, Get-PcWorkerEnv, New-PcWorkerTaskXml
