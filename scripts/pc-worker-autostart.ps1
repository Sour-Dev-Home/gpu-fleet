<#
Starts the PC worker at Windows logon (ADR 0059): a per-user Scheduled Task, no admin, no stored password.
  ./scripts/pc-worker-autostart.ps1 -Install     # register (or replace) the task for the current user
  ./scripts/pc-worker-autostart.ps1 -Uninstall   # remove it
  ./scripts/pc-worker-autostart.ps1 -Status      # task state, last run, and whether a worker process is running
The task opens a minimized console running scripts/pc-worker.ps1. It runs only while you are logged on.
#>
param([switch]$Install, [switch]$Uninstall, [switch]$Status)
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'PcWorker.psm1') -Force
if (@($Install, $Uninstall, $Status).Where({ $_ }).Count -ne 1) {
  throw 'Give exactly one of -Install, -Uninstall, -Status.'
}
$name = Get-PcWorkerTaskName
$task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue

if ($Install) {
  $shell = (Get-Command pwsh -ErrorAction SilentlyContinue).Source  # the vault module lives with PowerShell 7
  if (-not $shell) { $shell = (Get-Command powershell).Source }
  $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
  $xml = New-PcWorkerTaskXml -Shell $shell -ScriptPath (Join-Path $PSScriptRoot 'pc-worker.ps1') -UserId $user
  [void](Register-ScheduledTask -TaskName $name -Xml $xml -Force)
  Write-Host "Registered '$name' for ${user}: it starts at your next logon. Start it now: Start-ScheduledTask -TaskName '$name'"
} elseif ($Uninstall) {
  if ($task) { Unregister-ScheduledTask -TaskName $name -Confirm:$false; Write-Host "Removed '$name'." }
  else { Write-Host "'$name' is not registered." }
} else {
  if (-not $task) { Write-Host "'$name' is not registered."; exit 1 }
  $info = Get-ScheduledTaskInfo -TaskName $name
  Write-Host "'$name': $($task.State); last run $($info.LastRunTime); last result $($info.LastTaskResult)"
  $running = @(Get-CimInstance Win32_Process -Filter "Name like 'python%'" | Where-Object { $_.CommandLine -like '*fleet_worker*' -or $_.CommandLine -like '*fleet-worker*' })
  Write-Host ($(if ($running.Count) { 'A worker process is running.' } else { 'No worker process is running.' }))
}
