<#
Starts the PC worker at Windows logon (ADR 0059): a per-user Scheduled Task, no admin, no stored password.
  ./scripts/pc-worker-autostart.ps1 -Install     # register (or replace) the task for the current user
  ./scripts/pc-worker-autostart.ps1 -Uninstall   # remove it
  ./scripts/pc-worker-autostart.ps1 -Status      # task state, last run, and whether a worker process is running
The task opens a minimized console running scripts/pc-worker.ps1 (it restores its own window if it needs the
vault password). It runs only while you are logged on, and runs whatever code the main checkout has at logon.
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
  # The vault module lives with PowerShell 7. Avoid pinning the WindowsApps Store alias; prefer the running pwsh.
  $homePwsh = if ($PSVersionTable.PSVersion.Major -ge 6) { Join-Path $PSHOME 'pwsh.exe' } else { '' }
  $machinePwsh = Join-Path $env:ProgramFiles 'PowerShell\7\pwsh.exe'
  $choice = Select-PcWorkerShell -PwshCommand "$((Get-Command pwsh -ErrorAction SilentlyContinue).Source)" `
    -PsHomePwsh $(if ($homePwsh -and (Test-Path $homePwsh)) { $homePwsh } else { '' }) `
    -MachinePwsh $(if (Test-Path $machinePwsh) { $machinePwsh } else { '' }) -WindowsPowerShell (Get-Command powershell).Source
  $shell = $choice.Path
  Write-Host "Task shell: $shell ($($choice.Note))"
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
  $running = @(Get-CimInstance Win32_Process | Where-Object { Test-PcWorkerCommandLine $_.CommandLine })
  Write-Host (Get-PcWorkerStatusText -TaskState "$($task.State)" -WorkerRunning ([bool]$running.Count))
}
