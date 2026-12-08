<#
"Fleet - contribute GPU", one version's session (ADR 0044, ADR 0095). Run by the launcher (start.ps1) with its lock
held: starts the private Ollama on 127.0.0.1:11535, pulls the model on the first run, runs this version's worker in
this window with one line per job, and stops Ollama when the worker exits. Ctrl+C once: finish the shot in hand,
then exit. Twice, or closing the window: exit now.
#>
param([Parameter(Mandatory)][string]$Root, [Parameter(Mandatory)][string]$Version, [switch]$TestMode, [ValidateSet('auto', 'pass1', 'render', 'pass1,render')][string]$Runner = 'auto')
# -TestMode: the Windows Sandbox test, the smoke runner and a tiny model on the CPU (docs/runbook.md).
# -Runner: which job kinds this worker offers (ADR 0094, ADR 0095); auto is every kind this release can set up.
# The launcher holds the installer's lock for this whole session: taking it again here would always be refused.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Import-Module (Join-Path $PSScriptRoot 'FleetInstaller.psm1') -Force
$config = Read-FleetConfig -Root $root
$ollamaHost = '127.0.0.1:11535'  # loopback only: nothing else on the network can reach it
$ollamaPort = 11535
$ollamaExe = Join-Path $root 'ollama\ollama.exe'
$model = $config.model
if ($TestMode) { $model = 'qwen3:0.6b' }
$logPath = Join-Path $root ('logs\worker-' + (Get-Date -Format 'yyyy-MM-dd') + '.log')

$script:ollama = $null
$script:worker = $null
$script:log = $null
$script:state = $null
$script:errors = $null

function Start-FleetOllama {
    # Returns why the private Ollama cannot serve the model, or $null when it can.
    # One left behind by a closed window: only FleetWorker\ollama\ollama.exe on this port, never another process.
    foreach ($id in @(Get-LeftoverOllama -Records @(Get-PortListener -Port $ollamaPort) -Root $root -Port $ollamaPort)) {
        Stop-Process -Id $id -Force -ErrorAction SilentlyContinue
        Wait-Process -Id $id -Timeout 10 -ErrorAction SilentlyContinue
    }
    if (@(Get-PortListener -Port $ollamaPort).Count -gt 0) {
        return "Another program is using port $ollamaPort, which Fleet needs for its own Ollama. Close it, then start again."
    }
    # A user-wide OLLAMA_* (KV cache type, flash attention, context length...) would change the outputs under the
    # same model digest: the private Ollama and the pull see only the two set here.
    foreach ($v in @(Get-ChildItem -Path 'Env:OLLAMA_*')) { Remove-Item -LiteralPath ('Env:' + $v.Name) }
    $env:OLLAMA_HOST = $ollamaHost
    $env:OLLAMA_MODELS = Join-Path $root 'models'
    # Its own hidden console: a Ctrl+C in this window reaches every process attached to it.
    $script:ollama = Start-Process -FilePath $ollamaExe -ArgumentList 'serve' -WindowStyle Hidden -PassThru -RedirectStandardError (Join-Path $root 'logs\ollama.log') -RedirectStandardOutput (Join-Path $root 'logs\ollama.out.log')
    if (-not (Wait-Ollama -Uri "http://$ollamaHost/api/version" -Seconds 30) -or $script:ollama.HasExited) {
        return "Ollama did not start. Its log: $root\logs\ollama.log"
    }

    $tags = Get-OllamaJson -Uri "http://$ollamaHost/api/tags"
    $have = @($tags.models | Where-Object { $null -ne $_ -and [string]$_.name -ceq $model })
    if ($have.Count -eq 0) {
        Write-Host "Downloading the model $model (about 6 GB, first run only)..."
        # Start-Process, not &: this function's output is its return value, and pull's progress must reach the
        # window, not $why.
        $pull = Start-Process -FilePath $ollamaExe -ArgumentList 'pull', $model -NoNewWindow -Wait -PassThru
        if ($pull.ExitCode -ne 0) { return 'The model download did not finish. Start again to resume it.' }
    }
    if (-not $TestMode) {
        $body = @{ model = $model; keep_alive = '10m' } | ConvertTo-Json
        Invoke-RestMethod -Method Post -Uri "http://$ollamaHost/api/generate" -Body $body -ContentType 'application/json' -TimeoutSec 300 -UseBasicParsing | Out-Null
        $offload = Get-OffloadVerdict -Ps (Get-OllamaJson -Uri "http://$ollamaHost/api/ps") -Model $model
        if (-not $offload.Ok) { return $offload.Message }
        if ($offload.Warning) { Write-Host ('! ' + $offload.Message) -ForegroundColor Yellow }  # a warning: carry on
    }
    return $null
}

function Invoke-FleetSession {
    # Returns why the session ended early, or $null when the worker ran.
    # Local to this function: $Runner carries the ValidateSet, which would refuse 'smoke' at script level.
    $runner = $Runner
    if ($TestMode) { $runner = 'smoke' }
    Get-ChildItem -LiteralPath (Join-Path $root 'logs') -Filter 'worker-*.log' |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-14) } | Remove-Item -Force

    # The user's own Ollama with a model loaded: they are using the GPU, so stop, under auto too (Ruling 11 covers
    # Fleet's own Ollama only).
    $busy = Get-OllamaBusyVerdict -Ps (Get-OllamaJson -Uri 'http://127.0.0.1:11434/api/ps')
    if (-not $busy.Ok) { return $busy.Message }
    try { $why = Start-FleetOllama }
    catch { $why = "Ollama failed: $($_.Exception.Message) The logs are in $root\logs." }
    $fallback = $null
    if ($why) {
        $fallback = Get-OllamaFallback -Runner $runner -Why $why
        if (-not $fallback) { return $why }
        # Ruling 11: no model server at all, so the worker drops pass 1 itself; a half-started Ollama would hold
        # graphics memory for nothing.
        Stop-PrivateOllama -Root $root
        Write-Host ('! ' + $fallback) -ForegroundColor Yellow
    }

    $script:state = New-JobLineState -DoneToday (Get-DoneToday -Path $logPath)
    $script:log = New-Object System.IO.StreamWriter($logPath, $true)
    if ($fallback) { $script:log.WriteLine($fallback); $script:log.Flush() }
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = Join-Path (Join-Path (Join-Path $root ('venv-' + $Version)) 'Scripts') 'python.exe'
    # -I: isolated, so a user-wide PYTHONHOME or PYTHONPATH cannot break the venv or import unchecked packages
    # ahead of it (and the working directory is not on the path). -I ignores PYTHONUNBUFFERED and
    # PYTHONIOENCODING, so -u and -X utf8 do their jobs: every line at once, in UTF-8.
    $psi.Arguments = '-I -u -X utf8 -m fleet_worker.cli --idle-exit 20m --max-consecutive-failures 3'
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $psi.WorkingDirectory = $root
    foreach ($k in @($psi.EnvironmentVariables.Keys)) {
        # No telemetry, no stray settings. PYTHON*: -I ignores them already; removed as well, so nothing relies on it.
        if ($k -like 'FLEET_*' -or $k -like 'OTEL_*' -or $k -like 'PYTHON*') { $psi.EnvironmentVariables.Remove($k) }
    }
    $psi.EnvironmentVariables['FLEET_BROKER_URL'] = $config.broker_url
    $psi.EnvironmentVariables['FLEET_RESULTS_HOST'] = $config.results_host
    $psi.EnvironmentVariables['FLEET_RUNNER'] = $runner
    if (-not $fallback) {
        $psi.EnvironmentVariables['FLEET_MODEL_URL'] = "http://$ollamaHost"
        $psi.EnvironmentVariables['FLEET_MODEL'] = $model
    }
    $psi.EnvironmentVariables['FLEET_RESULTS_DIR'] = Join-Path $root 'results'
    # The token: decrypted into the worker's environment only, never a file, a command line or this window's
    # environment (which Ollama inherits).
    $psi.EnvironmentVariables['FLEET_WORKER_TOKEN'] = Unprotect-FleetToken -Path (Join-Path $root 'token.dpapi')
    $script:worker = [System.Diagnostics.Process]::Start($psi)
    $psi.EnvironmentVariables.Remove('FLEET_WORKER_TOKEN')
    # From here Ctrl+C belongs to the worker: this window keeps showing its lines until it exits.
    # Best effort: without it (Add-Type refused, say) Fleet still runs, with the old Ctrl+C behaviour.
    try { [void](Register-FleetCtrlHandler) } catch { }
    $script:errors = $script:worker.StandardError.ReadToEndAsync()  # in the background, or a full pipe stalls the worker
    Read-WorkerOutput -Process $script:worker -State $script:state -Log $script:log
    return $null
}

$message = $null
try {
    $message = Invoke-FleetSession
} catch {
    $message = "Something went wrong: $($_.Exception.Message) The logs are in $root\logs."
} finally {
    # Reached early by a throw, or by a Ctrl+C before the worker started (after, Register-FleetCtrlHandler keeps
    # the read loop going). A worker that is still running: keep showing its lines until it exits.
    # Its own try: a throw here must not skip stopping Ollama below.
    if ($null -ne $script:worker) {
        try {
            Read-WorkerOutput -Process $script:worker -State $script:state -Log $script:log
            $script:worker.WaitForExit()
            $message = Get-ExitMessage -Code $script:worker.ExitCode -LogPath $logPath
        } catch {
            $message = "Something went wrong while stopping: $($_.Exception.Message) The logs are in $root\logs."
            # Nothing reads its lines any more: left running, it would hold this window, Ollama and the lock.
            try { if (-not $script:worker.HasExited) { $script:worker.Kill() } } catch { }
        }
    }
    # Each in its own try (a full disk throws on the write): nothing here may skip stopping Ollama.
    # A bounded wait, not .Result: a worker that is somehow still running must not hang the window.
    try {
        if ($null -ne $script:log -and $null -ne $script:errors -and $script:errors.Wait(5000)) { $script:log.Write($script:errors.Result) }
    } catch { }
    try { if ($null -ne $script:log) { $script:log.Dispose() } } catch { }
    if ($null -ne $script:ollama -and -not $script:ollama.HasExited) { Stop-Process -Id $script:ollama.Id -Force -ErrorAction SilentlyContinue }
    Stop-PrivateOllama -Root $root  # its runner processes too: frees the graphics memory
    if (-not $message) { $message = 'Stopped.' }
    [Console]::WriteLine('')
}
# The launcher shows it and waits for Enter, after releasing its lock: a window left open must not block install.cmd
# or another start.
return @{ FleetEnd = $message }
