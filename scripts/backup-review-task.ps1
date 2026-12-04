<#
The weekly Scheduled Task for scripts/backup-review.ps1 (ADR 0060): both targets, Sunday 03:00 by default, catching
up when the PC was off (StartWhenAvailable). It runs as you, not elevated: the vault is yours.

  ./scripts/backup-review-task.ps1 -Install -Data <footage folder>     # create or replace the task
  ./scripts/backup-review-task.ps1 -Status                             # last and next run, last result
  ./scripts/backup-review-task.ps1 -Uninstall
  ./scripts/backup-review-task.ps1 -PrintXml -Data <folder>            # the task definition only; touches nothing

The task needs the vault to be unlocked at run time: if it is locked the run fails with a clear message in the task's
last result (0x2 = bad settings). FLEET_BACKUP_TANK_REPO, FLEET_BACKUP_GCS_REPO and FLEET_BACKUP_SSH_KEY must be
user-level environment variables (the runbook sets them), because a task does not read your shell profile.
#>
[CmdletBinding()]
param(
  [switch]$Install,
  [switch]$Uninstall,
  [switch]$Status,
  [switch]$PrintXml,
  [string]$Data = $env:FLEET_REVIEW_DATA,
  [ValidateSet('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')][string]$Day = 'Sunday',
  [string]$At = '03:00'
)
$ErrorActionPreference = 'Stop'
$TaskName = 'fleet-review-backup'

function Fail([int]$Code, [string]$Message) {
  [Console]::Error.WriteLine("backup-review-task: $Message")
  exit $Code
}

# Pure: no scheduler, no filesystem. Everything that varies is escaped for XML.
function New-BackupTaskXml([string]$Shell, [string]$ScriptPath, [string]$DataPath, [string]$DayName, [datetime]$Time) {
  $esc = { param($s) [System.Security.SecurityElement]::Escape($s) }
  $arguments = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$ScriptPath`" -Target all -Data `"$DataPath`""
  $start = (Get-Date -Year 2026 -Month 1 -Day 1 -Hour $Time.Hour -Minute $Time.Minute -Second 0 -Format 's')
  @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Weekly restic backup of the review work (gpu-fleet ADR 0060)</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$start</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek><WeeksInterval>1</WeeksInterval><DaysOfWeek><$DayName /></DaysOfWeek></ScheduleByWeek>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$(& $esc $Shell)</Command>
      <Arguments>$(& $esc $arguments)</Arguments>
    </Exec>
  </Actions>
</Task>
"@
}

if (-not ($Install -or $Uninstall -or $Status -or $PrintXml)) { Fail 2 'say what to do: -Install, -Uninstall, -Status or -PrintXml.' }

if ($Status) {
  $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  if (-not $task) { Fail 1 "the task $TaskName is not installed (run -Install -Data <folder>)." }
  $info = $task | Get-ScheduledTaskInfo
  Write-Host "task:        $TaskName ($($task.State))"
  Write-Host "last run:    $($info.LastRunTime)   result: 0x$('{0:X}' -f $info.LastTaskResult)  (0 = ok)"
  Write-Host "next run:    $($info.NextRunTime)"
  exit 0
}
if ($Uninstall) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "$TaskName removed (or was not installed)."
  exit 0
}

if (-not $Data) { Fail 2 'pass -Data <footage folder> (or set FLEET_REVIEW_DATA).' }
$time = [datetime]::MinValue
if (-not [datetime]::TryParseExact($At, 'HH:mm', [Globalization.CultureInfo]::InvariantCulture, 'None', [ref]$time)) {
  Fail 2 "-At must be HH:mm (24 hours), got '$At'."
}
$shellCmd = Get-Command pwsh -ErrorAction SilentlyContinue
if (-not $shellCmd) { $shellCmd = Get-Command powershell -ErrorAction SilentlyContinue }
if (-not $shellCmd) { Fail 2 'no PowerShell found to run the task.' }
$xml = New-BackupTaskXml $shellCmd.Source (Join-Path $PSScriptRoot 'backup-review.ps1') $Data $Day $time

if ($PrintXml) { Write-Output $xml; exit 0 }
if (-not $IsWindows -and $PSVersionTable.PSEdition -eq 'Core') { Fail 2 'Scheduled Tasks exist on Windows only.' }
Register-ScheduledTask -TaskName $TaskName -Xml $xml -Force | Out-Null
Write-Host "$TaskName installed: $Day at $At, both targets. Check it with -Status."
exit 0
