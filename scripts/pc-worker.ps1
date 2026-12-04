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

  foreach ($k in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FLEET_*' -or $_.Name -like 'OTEL_*' })) { Remove-Item "Env:$($k.Name)" }
  foreach ($k in $new.Keys) { Set-Item "Env:$k" $new[$k] }
  New-Item -ItemType Directory -Force -Path $env:FLEET_RESULTS_DIR | Out-Null
  Write-Host "Fleet PC worker: pass 1, model $Model. Close this window to stop it."
  & uv run --directory (Join-Path $root 'worker') --extra pass1 fleet-worker --max-consecutive-failures 3
  $code = $LASTEXITCODE
  Write-Host "The worker stopped (status $code)."
} catch {
  Write-Host "Fleet PC worker did not start: $($_.Exception.Message)" -ForegroundColor Red
} finally {
  foreach ($k in @(Get-ChildItem Env: | Where-Object { $_.Name -like 'FLEET_*' })) { Remove-Item "Env:$($k.Name)" -ErrorAction SilentlyContinue }
}
Read-Host 'Press Enter to close'
