<#
The PC worker (RX 9070, native Ollama on 127.0.0.1:11434), pass 1, in this window (ADR 0059).
  ./scripts/pc-worker.ps1
Run by hand, or at logon by the task that scripts/pc-worker-autostart.ps1 -Install registers.
It never exits on idle: it keeps polling (an empty poll backs off to one request a minute), Ollama loads the model
only when a job arrives. Close the window or press Ctrl+C to stop it.
The token comes from the local "fleet" vault (docs/secrets.md), like scripts/with-secrets.ps1: if the vault is
locked, the vault's own password prompt appears in this window and you type it. The password is never stored.
FLEET_BROKER_URL and FLEET_RESULTS_HOST: from the environment, else from vault entries of the same name.
#>
param([string]$Model = 'qwen3-vl:8b-instruct')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Import-Module (Join-Path $PSScriptRoot 'PcWorker.psm1') -Force
$modelUrl = 'http://127.0.0.1:11434'

# One worker per logon session: a second launch must not touch the vault or the GPU.
$instance = Enter-PcWorkerInstance
if (-not $instance) { Write-Host 'A PC worker is already running (already running in another window); not starting a second one.'; exit 0 }

# The task starts this window minimized: a vault password prompt in a minimized window would never be seen, and
# the worker would silently never start. Restore it and bring it forward before any prompt.
function Show-ThisConsole {
  try {
    if (-not ('FleetConsoleWin' -as [type])) {
      Add-Type -Namespace '' -Name FleetConsoleWin -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll")] public static extern System.IntPtr GetConsoleWindow();
[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern bool ShowWindow(System.IntPtr h, int cmd);
[System.Runtime.InteropServices.DllImport("user32.dll")] public static extern bool SetForegroundWindow(System.IntPtr h);
'@
    }
    $h = [FleetConsoleWin]::GetConsoleWindow()
    if ($h -ne [System.IntPtr]::Zero) { [void][FleetConsoleWin]::ShowWindow($h, 9); [void][FleetConsoleWin]::SetForegroundWindow($h) }  # 9 = SW_RESTORE
  } catch { }  # best effort: never block the worker on window handling
}
Show-ThisConsole

function Read-Setting([string]$Name) {
  $v = [Environment]::GetEnvironmentVariable($Name)
  if (-not $v) { $v = Get-Secret -Name $Name -Vault fleet -AsPlainText -ErrorAction SilentlyContinue }
  if (-not $v) { throw "$Name is neither an environment variable nor an entry in the fleet vault." }
  "$v".Trim()
}

try {
  $token = Get-Secret -Name FLEET_WORKER_TOKEN_PC -Vault fleet -AsPlainText  # may prompt for the vault password here
  $base = @{}
  foreach ($e in Get-ChildItem Env:) { $base[$e.Name] = $e.Value }
  $new = Get-PcWorkerEnv -Base $base -BrokerUrl (Read-Setting 'FLEET_BROKER_URL') -ResultsHost (Read-Setting 'FLEET_RESULTS_HOST') `
    -Token $token -Model $Model -ModelUrl $modelUrl -ResultsDir (Join-Path $env:LOCALAPPDATA 'FleetPcWorker\results')
  $token = $null

  # At logon Ollama's tray app may still be starting: the worker's own startup check would stop it.
  $deadline = (Get-Date).AddMinutes(3)
  while ($true) {
    try { Invoke-RestMethod -Uri "$modelUrl/api/version" -TimeoutSec 3 | Out-Null; break } catch { }
    if ((Get-Date) -gt $deadline) { throw "Ollama did not answer on $modelUrl within 3 minutes." }
    Start-Sleep -Seconds 5
  }

  foreach ($k in @(Get-ChildItem Env: | Where-Object { $_.Name -in (Get-PcWorkerStrippedNames) })) { Remove-Item "Env:$($k.Name)" }
  foreach ($k in $new.Keys) { Set-Item "Env:$k" $new[$k] }
  New-Item -ItemType Directory -Force -Path $env:FLEET_RESULTS_DIR | Out-Null
  Write-Host "Fleet PC worker: pass 1, model $Model. Close this window to stop it."
  & uv run --frozen --directory (Join-Path $root 'worker') --extra pass1 --extra otel fleet-worker --max-consecutive-failures 3
  $code = $LASTEXITCODE
  Write-Host "The worker stopped (status $code)."
} catch {
  Write-Host "Fleet PC worker did not start: $($_.Exception.Message)" -ForegroundColor Red
} finally {
  foreach ($k in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FLEET_*' -and $_.Name -ne 'FLEET_WORKER_ID' })) { Remove-Item "Env:$($k.Name)" -ErrorAction SilentlyContinue }
}
Read-Host 'Press Enter to close'
