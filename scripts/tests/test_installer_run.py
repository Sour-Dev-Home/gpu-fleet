"""start.ps1 and uninstall.ps1 (ADR 0044, spec section 3): one human line per job, exit messages, the private
Ollama in its own console, the token only in the worker's environment, and an uninstall that cannot miss."""

import json

import pytest
from pwsh import SHELLS, WIN, ps, run_ps, shell_id

START = (WIN / "start.ps1").read_text(encoding="ascii")
UNINSTALL = (WIN / "uninstall.ps1").read_text(encoding="ascii")
needs_ps = pytest.mark.skipif(not SHELLS, reason="PowerShell (pwsh or powershell) is not installed")


@pytest.fixture(scope="module", params=SHELLS, ids=shell_id)
def shell(request):
    return request.param


def line(ts, message, **extra):
    return json.dumps(
        {"ts": ts, "severity": "INFO", "logger": "fleet_worker", "message": message, **extra}
    )


LINES = [
    line("2026-12-01T10:00:00.000+00:00", "worker started: Config(...) prompt_versions=pass1-v2"),
    line("2026-12-01T10:00:01.000+00:00", "job leased", job_id="j1"),
    line("2026-12-01T10:00:10.800+00:00", "job completed", job_id="j1", status="ran"),
    line("2026-12-01T10:00:11.000+00:00", "job leased", job_id="j2"),
    line(
        "2026-12-01T10:00:12.000+00:00", "job failed: bad_output", job_id="j2", status="bad_output"
    ),
    "not json",
    line(
        "2026-12-01T10:00:13.000+00:00",
        "job completed from a stored result",
        job_id="j3",
        status="cached",
    ),
    line("2026-12-01T10:00:14.000+00:00", "received signal 2: stopping after the current job"),
]
SHOWN = [
    "Connected. Waiting for work (Ctrl+C to stop).",
    None,
    "\u2713 shot done in 9.8 s (12 today)",
    None,
    "\u2717 shot failed: bad_output",
    None,
    "\u2713 shot done (13 today)",
    "Finishing the shot in hand. Press Ctrl+C again to stop now.",
]
FORMAT = (
    "$s = New-JobLineState -DoneToday 11; $out = @(); "
    "foreach ($l in [IO.File]::ReadAllLines($env:LINES)) { $out += ,(Format-JobLine -Line $l -State $s) }; "
    "ConvertTo-Json -InputObject $out -Compress"
)


@needs_ps
def test_one_human_line_per_job(shell, tmp_path):
    path = tmp_path / "lines.log"
    path.write_text("\n".join(LINES), encoding="utf-8")
    assert ps(shell, FORMAT, LINES=str(path)) == SHOWN


@needs_ps
def test_format_job_line_ignores_the_locale(shell, tmp_path):
    path = tmp_path / "lines.log"
    path.write_text("\n".join(LINES[1:3]), encoding="utf-8")
    german = "[System.Globalization.CultureInfo]::CurrentCulture = [System.Globalization.CultureInfo]::GetCultureInfo('de-DE'); "
    assert ps(shell, german + FORMAT, LINES=str(path))[1] == "\u2713 shot done in 9.8 s (12 today)"


@needs_ps
def test_todays_count_comes_from_todays_log(shell, tmp_path):
    path = tmp_path / "worker.log"
    path.write_text("\n".join(LINES), encoding="utf-8")
    assert ps(shell, "Get-DoneToday -Path $env:P", P=str(path)) == 2
    assert ps(shell, "Get-DoneToday -Path $env:P", P=str(tmp_path / "none.log")) == 0


@needs_ps
def test_worker_output_is_logged_whole_and_shown_short(shell, tmp_path):
    path = tmp_path / "lines.log"
    path.write_text("\n".join(LINES[1:3]), encoding="utf-8")
    script = (
        "$p = [pscustomobject]@{ StandardOutput = [IO.File]::OpenText($env:LINES) }; $log = New-Object IO.StringWriter; "
        "Read-WorkerOutput -Process $p -State (New-JobLineState) -Log $log; $p.StandardOutput.Dispose(); "
        "[Console]::WriteLine('---'); [Console]::Write($log.ToString())"
    )
    proc = run_ps(shell, script, LINES=str(path))
    assert proc.returncode == 0, proc.stderr
    shown, _, logged = proc.stdout.partition("---")
    assert "\u2713 shot done in 9.8 s (1 today)" in shown
    assert logged.split() == [w for l in LINES[1:3] for w in l.split()]  # every line, unchanged


@needs_ps
@pytest.mark.parametrize(
    ("code", "words"),
    [
        (0, "Start it again"),
        (3, "something is wrong"),
        (4, "no longer valid"),
        (130, "back to the queue"),
        (1, "log"),
    ],
)
def test_exit_messages(shell, code, words):
    message = ps(shell, f"Get-ExitMessage -Code {code} -LogPath 'C:/x/worker.log' | ConvertTo-Json")
    assert words in message


@needs_ps
@pytest.mark.parametrize(
    ("answer", "ok"),
    [
        (None, True),
        ({"models": []}, True),
        ({"models": [{"name": "llama3:8b", "size": 5, "size_vram": 5}]}, False),
    ],
)
def test_another_ollama_with_a_model_loaded_is_refused(shell, tmp_path, answer, ok):
    path = tmp_path / "ps.json"
    path.write_text(json.dumps(answer), encoding="utf-8")
    script = "$a = [IO.File]::ReadAllText($env:P) | ConvertFrom-Json; (Get-OllamaBusyVerdict -Ps $a).Ok | ConvertTo-Json"
    assert ps(shell, script, P=str(path)) is ok


SLOWER = "the model does not fully fit in this GPU's memory; shots will be slower"


@needs_ps
@pytest.mark.parametrize(
    ("models", "ok", "warning"),
    [
        ([{"name": "qwen3-vl:8b-instruct", "size": 100, "size_vram": 100}], True, False),
        # 40% on the CPU: a warning, never a refusal (maintainer's decision 2, 2026-12-01)
        ([{"name": "qwen3-vl:8b-instruct", "size": 100, "size_vram": 60}], True, True),
        ([{"name": "other", "size": 100, "size_vram": 100}], False, False),
        ([], False, False),
    ],
)
def test_a_model_partly_on_the_cpu_is_a_warning(shell, tmp_path, models, ok, warning):
    path = tmp_path / "ps.json"
    path.write_text(json.dumps({"models": models}), encoding="utf-8")
    script = (
        "$a = [IO.File]::ReadAllText($env:P) | ConvertFrom-Json; "
        "$v = Get-OffloadVerdict -Ps $a -Model 'qwen3-vl:8b-instruct'; "
        "@{ ok = $v.Ok; warning = $v.Warning; message = $v.Message } | ConvertTo-Json -Compress"
    )
    got = ps(shell, script, P=str(path))
    assert (got["ok"], got["warning"]) == (ok, warning)
    assert (got["message"] == SLOWER) is warning


@needs_ps
def test_only_fleets_own_ollama_on_its_port_is_a_leftover(shell, tmp_path):
    script = (
        "$mine = Join-Path (Join-Path $env:R 'ollama') 'ollama.exe'; "
        "$r = @("
        "[pscustomobject]@{ Path = $mine; Port = 11535; Pid = 11 }, "
        "[pscustomobject]@{ Path = $mine; Port = 11535; Pid = 11 }, "  # the same process on ::1 too
        "[pscustomobject]@{ Path = (Join-Path $env:R 'other.exe'); Port = 11535; Pid = 12 }, "
        "[pscustomobject]@{ Path = $mine; Port = 11434; Pid = 13 }, "
        "[pscustomobject]@{ Path = $null; Port = 11535; Pid = 14 }, "
        "[pscustomobject]@{ Path = ($mine + '.old'); Port = 11535; Pid = 15 }, "
        "[pscustomobject]@{ Path = $mine.ToUpperInvariant(); Port = 11535; Pid = 16 }); "
        "ConvertTo-Json -Compress -InputObject @("
        "@(Get-LeftoverOllama -Records $r -Root $env:R -Port 11535), "
        "@(Get-LeftoverOllama -Records @() -Root $env:R -Port 11535))"
    )
    assert ps(shell, script, R=str(tmp_path / "FleetWorker")) == [[11, 16], []]


@needs_ps
def test_uninstall_deletes_only_the_marked_fleetworker_folder(shell, tmp_path):
    local = tmp_path / "Local"
    marked = local / "FleetWorker"
    (marked / "app").mkdir(parents=True)
    (marked / ".fleetworker").write_text("0.0.6", encoding="ascii")
    (marked / "app" / ".fleetworker").write_text("0.0.6", encoding="ascii")
    unmarked = tmp_path / "Other" / "FleetWorker"
    unmarked.mkdir(parents=True)
    cases = {
        "marked": (str(marked), str(local), True),
        "trailing separator": (str(marked) + "/", str(local), True),
        "no marker": (str(unmarked), str(tmp_path / "Other"), False),
        "the parent": (str(local), str(local), False),
        "a folder inside": (str(marked / "app"), str(local), False),
        "empty LOCALAPPDATA": (str(marked), "", False),
        "relative LOCALAPPDATA": ("FleetWorker", ".", False),
    }
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({k: v[:2] for k, v in cases.items()}), encoding="utf-8")
    script = (
        "$c = [IO.File]::ReadAllText($env:P) | ConvertFrom-Json; $out = [ordered]@{}; "
        "foreach ($p in $c.PSObject.Properties) { $out[$p.Name] = Test-UninstallTarget -Path $p.Value[0] -LocalAppData $p.Value[1] }; "
        "$out | ConvertTo-Json -Compress"
    )
    assert ps(shell, script, P=str(path)) == {k: v[2] for k, v in cases.items()}


def test_start_runs_ollama_on_loopback_in_its_own_hidden_console():
    assert "$ollamaHost = '127.0.0.1:11535'" in START and "$env:OLLAMA_HOST = $ollamaHost" in START
    serve = next(l for l in START.splitlines() if "Start-Process" in l and "serve" in l)
    assert "-WindowStyle Hidden" in serve  # its own console: Ctrl+C here must not stop it mid-shot
    assert "Stop-PrivateOllama -Root $root" in START
    # Decision 6: a leftover is stopped before the new Ollama starts, and only through Get-LeftoverOllama.
    assert START.index("Get-LeftoverOllama") < START.index(serve)
    assert START.count("Stop-PrivateOllama") == 1  # only in finally, never before the start


def test_start_refuses_when_the_port_is_still_busy_after_the_leftover_is_stopped():
    serve = next(l for l in START.splitlines() if "Start-Process" in l and "serve" in l)
    check = START.index("if (@(Get-PortListener -Port $ollamaPort).Count -gt 0) {")
    # Decision 6 stops only Fleet's own Ollama; anything else still listening is refused, never stopped.
    assert START.index("Stop-Process -Id $id") < check < START.index(serve)
    refusal = START[check:].splitlines()[1].strip()
    assert refusal.startswith('return "Another program is using port $ollamaPort')


def test_start_refuses_when_its_ollama_exited_during_the_readiness_wait():
    lines = START.splitlines()
    wait = next(i for i, l in enumerate(lines) if "Wait-Ollama" in l)
    # Another program that took the port answers /api/version too; our exited Ollama must not pass for it.
    assert "-or $script:ollama.HasExited" in lines[wait]
    assert lines[wait + 1].strip().startswith('return "Ollama did not start.')


def test_a_throw_while_draining_the_worker_still_stops_ollama_and_releases_the_lock():
    fin = START[START.index("} finally {") :]
    drain = fin.index("Read-WorkerOutput")
    catch = fin.index("} catch {", drain)
    assert fin.rindex("try {", 0, drain) < drain < catch
    assert catch < fin.index("Stop-PrivateOllama") < fin.index("$lock.ReleaseMutex()")
    body = fin[catch : fin.index("}", catch + len("} catch {"))]
    assert "throw" not in body and "$message = " in body


def test_start_passes_the_token_through_the_workers_environment_only():
    assert "$env:FLEET_WORKER_TOKEN" not in START
    assert "EnvironmentVariables['FLEET_WORKER_TOKEN'] = Unprotect-FleetToken" in START
    assert "EnvironmentVariables.Remove('FLEET_WORKER_TOKEN')" in START
    assert "EnvironmentVariables['FLEET_BROKER_URL'] = $pins.broker_url" in START
    assert "'-m fleet_worker.cli --idle-exit 20m --max-consecutive-failures 3'" in START
    assert "$runner = 'pass1'" in START


def test_start_and_uninstall_take_the_installers_lock():
    for script in (START, UNINSTALL):
        assert "$lock = Enter-FleetLock" in script and "$lock.ReleaseMutex()" in script


def test_uninstall_checks_the_target_before_deleting():
    assert UNINSTALL.index("Test-UninstallTarget") < UNINSTALL.index(
        "Remove-Item -LiteralPath $root"
    )
    assert "Stop-PrivateOllama -Root $root" in UNINSTALL and "Remove-FleetShortcuts" in UNINSTALL
    # The process's own current directory (the shortcut starts it in app\) would keep that folder.
    assert UNINSTALL.index("[Environment]::CurrentDirectory = $env:TEMP") < UNINSTALL.index(
        "Remove-Item -LiteralPath $root"
    )
