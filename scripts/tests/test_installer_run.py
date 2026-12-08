"""start.ps1, run.ps1 and uninstall.ps1 (ADR 0044, ADR 0095, spec section 3): a launcher that updates under the lock,
one human line per job, exit messages, the private Ollama in its own console, the token only in the worker's
environment, and an uninstall that cannot miss."""

import ast
import json
import re
import shutil
import subprocess
import sys

import pytest
from pwsh import MODULE, ROOT, SHELLS, WIN, ps, ps_command, run_ps, shell_id

START = (WIN / "start.ps1").read_text(encoding="ascii")
RUN = (WIN / "run.ps1").read_text(encoding="ascii")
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
def test_exit_now_does_not_claim_a_shot_was_running(shell):
    # 130 also follows a Ctrl+Break or a second Ctrl+C on an idle worker (Windows Sandbox drill).
    message = ps(shell, "Get-ExitMessage -Code 130 | ConvertTo-Json")
    assert "If a shot was in progress" in message and "The unfinished shot" not in message


def test_run_hands_ctrl_c_to_the_worker_once_it_runs():
    # Before the worker starts, a Ctrl+C (say, during the model download) must still stop run.ps1; after, the
    # window must keep reading the worker's lines (worker/tests/test_windows_console.py tests the handler itself).
    started = RUN.index("[System.Diagnostics.Process]::Start($psi)")
    registered = RUN.index("Register-FleetCtrlHandler")
    assert started < registered < RUN.index("Read-WorkerOutput -Process")
    assert RUN.count("Register-FleetCtrlHandler") == 2  # the call and the comment in finally


@needs_ps
def test_the_ctrl_handler_is_a_no_op_off_windows(shell):
    # CI's Ubuntu runners: no kernel32, so no Add-Type of it either.
    if sys.platform == "win32":
        pytest.skip("Windows registers it for real: worker/tests/test_windows_console.py")
    assert ps(shell, "Register-FleetCtrlHandler | ConvertTo-Json") is False


def module_function(name):
    text = MODULE.read_text(encoding="ascii")
    start = text.index(f"function {name} {{")
    return text[start : text.index("\nfunction ", start)]


def worker_constants():
    """Every string literal and every EXIT_* value in the worker's loop.py and cli.py."""
    strings, exits = set(), {}
    for name in ("loop.py", "cli.py"):
        tree = ast.parse(
            (ROOT / "worker" / "src" / "fleet_worker" / name).read_text(encoding="utf-8")
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                strings.add(node.value)
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id.startswith("EXIT_"):
                        exits[t.id] = node.value.value
    return strings, exits


def test_every_message_format_job_line_matches_is_one_the_worker_logs():
    # Contract: a renamed worker message must fail here, not silently vanish from the contributor's window.
    body = module_function("Format-JobLine")
    exact = re.findall(r"\$msg -ceq '([^']*)'", body)
    prefixes = re.findall(r"\$msg\.StartsWith\('([^']*)'\)", body)
    suffixes = re.findall(r"\$msg\.EndsWith\('([^']*)'\)", body)
    assert len(exact) >= 3 and len(prefixes) >= 6 and suffixes  # the patterns above still find them
    strings, _ = worker_constants()
    for s in exact:
        assert s in strings, s
    for s in prefixes:
        assert any(w.startswith(s) for w in strings), s
    for s in suffixes:
        assert any(w.endswith(s) for w in strings), s


def test_every_exit_code_get_exit_message_handles_is_one_the_worker_returns():
    handled = {
        int(c)
        for c in re.findall(r"^\s*(\d+) \{", module_function("Get-ExitMessage"), re.MULTILINE)
    }
    _, exits = worker_constants()
    assert exits and 0 in handled
    assert handled - {0} == set(
        exits.values()
    )  # 0 is a clean exit; every EXIT_* has its own message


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


def test_run_runs_ollama_on_loopback_in_its_own_hidden_console():
    assert "$ollamaHost = '127.0.0.1:11535'" in RUN and "$env:OLLAMA_HOST = $ollamaHost" in RUN
    serve = next(l for l in RUN.splitlines() if "Start-Process" in l and "serve" in l)
    assert "-WindowStyle Hidden" in serve  # its own console: Ctrl+C here must not stop it mid-shot
    assert "Stop-PrivateOllama -Root $root" in RUN
    # Decision 6: a leftover is stopped before the new Ollama starts, and only through Get-LeftoverOllama.
    assert RUN.index("Get-LeftoverOllama") < RUN.index(serve)
    # Never before the start: in finally, and when -Runner auto goes on without it (Ruling 11).
    assert RUN.index("Stop-PrivateOllama") > RUN.index(serve)


def test_run_refuses_when_the_port_is_still_busy_after_the_leftover_is_stopped():
    serve = next(l for l in RUN.splitlines() if "Start-Process" in l and "serve" in l)
    check = RUN.index("if (@(Get-PortListener -Port $ollamaPort).Count -gt 0) {")
    # Decision 6 stops only Fleet's own Ollama; anything else still listening is refused, never stopped.
    assert RUN.index("Stop-Process -Id $id") < check < RUN.index(serve)
    refusal = RUN[check:].splitlines()[1].strip()
    assert refusal.startswith('return "Another program is using port $ollamaPort')


def test_run_refuses_when_its_ollama_exited_during_the_readiness_wait():
    lines = RUN.splitlines()
    wait = next(i for i, l in enumerate(lines) if "Wait-Ollama" in l)
    # Another program that took the port answers /api/version too; our exited Ollama must not pass for it.
    assert "-or $script:ollama.HasExited" in lines[wait]
    assert lines[wait + 1].strip().startswith('return "Ollama did not start.')


def test_a_throw_while_draining_the_worker_still_stops_ollama():
    # The launcher releases the lock in its own finally (test_start_updates_under_the_lock_then_runs_the_current_version).
    fin = RUN[RUN.index("} finally {") :]
    drain = fin.index("Read-WorkerOutput")
    catch = fin.index("} catch {", drain)
    assert fin.rindex("try {", 0, drain) < drain < catch
    assert catch < fin.index("Stop-PrivateOllama")
    body = fin[catch : fin.index("}", catch + len("} catch {"))]
    assert "throw" not in body and "$message = " in body


def in_its_own_try(text, needle):
    """True when `needle` sits inside a try block of `text` that a catch closes right after it."""
    at = text.index(needle)
    opened = text.rindex("try {", 0, at)
    if "catch" in text[opened:at]:
        return False  # the nearest try before it is already closed
    block = text[opened : text.index("catch {", at)]
    return block.count("{") == block.count("}")


def test_a_drain_that_throws_kills_the_worker_and_waits_a_bounded_time():
    fin = RUN[RUN.index("} finally {") :]
    drain = fin.index("Read-WorkerOutput")
    catch = fin.index("} catch {", drain)
    # Left running, the worker would keep its stderr open and the window would wait on it for ever.
    assert (
        "if (-not $script:worker.HasExited) { $script:worker.Kill() }"
        in fin[catch : fin.index("$script:errors")]
    )
    results = [l for l in RUN.splitlines() if "$script:errors.Result" in l]
    assert (
        results
        and all(  # never .Result without a bounded wait before it
            "$script:errors.Wait(5000)" in l[: l.index("$script:errors.Result")] for l in results
        )
    )


def test_a_failed_log_write_still_stops_ollama():
    fin = RUN[RUN.index("} finally {") :]
    for needle in ("$script:log.Write(", "$script:log.Dispose()"):
        assert in_its_own_try(fin, needle), needle
        assert fin.index(needle) < fin.index("Stop-PrivateOllama")


@needs_ps
def test_run_gives_its_ollama_none_of_the_users_ollama_settings(shell):
    lines = RUN.splitlines()
    strip = next(l.strip() for l in lines if "Env:OLLAMA_*" in l)
    names = ps(
        shell,
        strip + "; ConvertTo-Json -Compress -InputObject @(Get-ChildItem -Path 'Env:' | "
        "Where-Object { $_.Name -like 'OLLAMA_*' -or $_.Name -eq 'FLEET_TEST_KEEP' } | ForEach-Object { $_.Name })",
        OLLAMA_KV_CACHE_TYPE="q8_0",
        OLLAMA_FLASH_ATTENTION="1",
        OLLAMA_CONTEXT_LENGTH="2048",
        FLEET_TEST_KEEP="1",
    )
    assert [n.upper() for n in names] == ["FLEET_TEST_KEEP"]
    # Before the two it sets itself, and before both `ollama serve` and `ollama pull` inherit this environment.
    serve = next(l for l in lines if "Start-Process" in l and "serve" in l)
    pull = next(l for l in lines if "Start-Process" in l and "'pull'" in l)
    order = [RUN.index(strip), RUN.index("$env:OLLAMA_HOST = $ollamaHost")]
    order += [RUN.index("$env:OLLAMA_MODELS = "), RUN.index(serve), RUN.index(pull)]
    assert order == sorted(order)


def test_run_runs_the_worker_python_isolated():
    # A user-wide PYTHONHOME breaks the venv; PYTHONPATH would import unchecked packages ahead of it.
    assert "$psi.Arguments = '-I -u -X utf8 -m fleet_worker.cli " in RUN
    strip = next(l for l in RUN.splitlines() if "$psi.EnvironmentVariables.Remove($k)" in l)
    assert all(f"$k -like '{p}'" in strip for p in ("FLEET_*", "OTEL_*", "PYTHON*"))
    assert "EnvironmentVariables['PYTHON" not in RUN  # -I would ignore it anyway


def test_run_passes_the_token_through_the_workers_environment_only():
    assert "$env:FLEET_WORKER_TOKEN" not in RUN
    assert "EnvironmentVariables['FLEET_WORKER_TOKEN'] = Unprotect-FleetToken" in RUN
    assert "EnvironmentVariables.Remove('FLEET_WORKER_TOKEN')" in RUN
    assert "EnvironmentVariables['FLEET_BROKER_URL'] = $config.broker_url" in RUN
    assert "fleet_worker.cli --idle-exit 20m --max-consecutive-failures 3'" in RUN


def test_start_takes_auto_by_default_from_a_fixed_list():
    param = next(l for l in START.splitlines() if l.startswith("param("))
    assert (
        "[ValidateSet('auto', 'pass1', 'render', 'pass1,render')][string]$Runner = 'auto'" in param
    )


def test_start_updates_under_the_lock_then_runs_the_current_version():
    order = [
        "$lock = Enter-FleetLock",
        "Update-FleetVersion -Root $root -BrokerUrl $config.broker_url -Token $token",
        "& $run -Root $root -Version $version -Runner $Runner -TestMode:$TestMode",
        "$lock.ReleaseMutex()",
    ]
    positions = [START.index(s) for s in order]
    assert positions == sorted(positions), positions
    assert START.index("} finally {") < START.index("$lock.ReleaseMutex()")
    # The launcher trusts GitHub's hosts only: the test seams are never used here.
    assert "-TestOrigin" not in START and "-InstallVenv" not in START


def test_start_stops_when_no_version_is_installed_and_never_reinstalls():
    # Update-FleetVersion returns Version $null for "nothing installed" and for "current.txt unreadable" alike:
    # either way the launcher stops with a message, and never runs Install-FleetVersion itself.
    check = START.index("if (-not $update.Version) {")
    assert (
        "$script:end = 'No worker version is installed. Run install.cmd again.'"
        in START[check:].splitlines()[1]
    )
    assert "Install-FleetVersion" not in START and "Switch-FleetVersion" not in START


def test_start_calls_no_module_function_after_run():
    # run.ps1 re-imports its own version's FleetInstaller.psm1 with -Force, replacing the launcher's functions.
    after = START[START.index("& $run ") :]
    assert not re.search(r"\b[A-Z][a-z]+-Fleet\w*|\bUpdate-|\bRead-|\bGet-", after), after


def test_start_keeps_the_token_off_command_lines_and_logs():
    lines = [l for l in START.splitlines() if "$token" in l]
    assert lines and all(
        ("Unprotect-FleetToken" in l or "Update-FleetVersion" in l) for l in lines
    ), lines
    log = next(l for l in START.splitlines() if "update.log" in l)
    assert "$update.Message" in log and "$token" not in log


def test_run_takes_the_launchers_contract_and_no_lock():
    param = RUN[RUN.index("param(") : RUN.index(")\n", RUN.index("param("))]
    for p in (
        "[Parameter(Mandatory)][string]$Root",
        "[Parameter(Mandatory)][string]$Version",
        "[switch]$TestMode",
        "[string]$Runner = 'auto'",
    ):
        assert p in param, p
    assert "Enter-FleetLock" not in RUN and "ReleaseMutex" not in RUN
    assert "$config = Read-FleetConfig -Root $root" in RUN
    assert "Join-Path $root ('venv-' + $Version)" in RUN
    assert "EnvironmentVariables['FLEET_BROKER_URL'] = $config.broker_url" in RUN
    assert "EnvironmentVariables['FLEET_RUNNER'] = $runner" in RUN


def test_run_sets_the_test_runner_in_a_function_scope():
    # $Runner carries the ValidateSet: assigning 'smoke' to it at script level throws ("The variable cannot be
    # validated"), so -TestMode would never start. A function-local $runner has no such attribute.
    session = RUN[RUN.index("function Invoke-FleetSession {") :]
    assert (
        "$runner = 'smoke'" in session and "$runner = 'smoke'" not in RUN[: RUN.index("function ")]
    )
    assert session.index("$runner = $Runner") < session.index("$runner = 'smoke'")


@needs_ps
@pytest.mark.parametrize(
    "runner, goes_on",
    [
        ("auto", True),
        ("pass1", False),
        ("pass1,render", False),
        ("render", False),
        ("smoke", False),
    ],
)
def test_only_auto_goes_on_without_ollama(shell, runner, goes_on):
    # Ruling 11 (2026-12-08): under auto, no private Ollama or a model that does not fit is one logged line and
    # a worker without pass 1; an explicit choice stops, as before.
    got = ps(
        shell,
        "ConvertTo-Json -InputObject (Get-OllamaFallback -Runner $env:R -Why 'Ollama did not start.')",
        R=runner,
    )
    if goes_on:
        assert "Ollama did not start." in got and "\n" not in got
    else:
        assert got is None


def test_run_goes_on_without_ollama_only_through_the_fallback():
    session = RUN[RUN.index("function Invoke-FleetSession {") :]
    why = session.index("$why = Start-FleetOllama")
    fallback = session.index("$fallback = Get-OllamaFallback -Runner $runner -Why $why", why)
    stop = session.index("if (-not $fallback) { return $why }", fallback)
    # Without a model server the worker drops pass 1 itself: no model URL, and Fleet's Ollama stopped (a model
    # that does not fit must not be served from the CPU).
    assert stop < session.index("Stop-PrivateOllama -Root $root", stop)
    assert "$script:log.WriteLine($fallback)" in session
    url = session.index("$psi.EnvironmentVariables['FLEET_MODEL_URL'] = ")
    guard = session.rindex("if (-not $fallback) {", 0, url)
    assert session[guard:url].count("}") == 0


def test_a_users_ollama_with_a_model_loaded_stops_even_under_auto():
    # Ruling 11 covers Fleet's own Ollama only (coordinator's ruling, 2026-12-08): a model loaded in the user's
    # Ollama means they are using the GPU, so the launcher stops rather than render beside them.
    session = RUN[RUN.index("function Invoke-FleetSession {") :]
    busy = session.index("$busy = Get-OllamaBusyVerdict")
    refuse = session.index("if (-not $busy.Ok) { return $busy.Message }", busy)
    assert refuse < session.index("$why = Start-FleetOllama")
    own = RUN[
        RUN.index("function Start-FleetOllama {") : RUN.index("function Invoke-FleetSession {")
    ]
    assert "Get-OllamaBusyVerdict" not in own


def test_run_returns_its_end_message_and_never_prompts():
    # The launcher holds the lock while run.ps1 runs: a prompt in here would keep it held while the window waits.
    assert "ReadLine" not in RUN and "Read-Host" not in RUN
    assert RUN.rstrip().endswith("return @{ FleetEnd = $message }")


def test_start_keeps_only_a_fleetend_hashtable_and_streams_the_rest():
    assert "$_ -is [hashtable]" in START and "ContainsKey('FleetEnd')" in START
    assert "@(& $run" not in START


on_windows = pytest.mark.skipif(
    sys.platform != "win32" or not SHELLS, reason="DPAPI and the lock are Windows-only"
)
VERSION = "0.0.13"
# A stand-in for one version's run.ps1: records how the launcher called it, then does what the test asks.
STUB_RUN = (
    "param([string]$Root, [string]$Version, [switch]$TestMode, [string]$Runner)\n"
    "$got = @{ Version = $Version; Runner = $Runner; TestMode = [bool]$TestMode } | ConvertTo-Json -Compress\n"
    "[System.IO.File]::WriteAllText((Join-Path $Root 'ran.json'), $got)\n"
)


def fake_install(shell, tmp_path, run_body):
    """A FleetWorker folder under a fake LOCALAPPDATA: the real launcher, VERSION installed with a stub run.ps1,
    and a broker that cannot be reached (nothing listens on 127.0.0.1:443)."""
    local = tmp_path / "local"
    root = local / "FleetWorker"
    (root / "app").mkdir(parents=True)
    (root / "logs").mkdir()
    for f in ("start.ps1", "FleetInstaller.psm1"):
        shutil.copy(WIN / f, root / "app" / f)
    config = {
        "broker_url": "https://127.0.0.1",
        "results_host": "bucket.example",
        "model": "m",
        "python": "3.12",
    }
    (root / "config.json").write_text(json.dumps(config), encoding="ascii")
    app = root / f"app-{VERSION}"
    app.mkdir()
    (app / "bundle.sha256").write_text("a" * 64, encoding="ascii")
    (app / "run.ps1").write_text(STUB_RUN + run_body, encoding="ascii")
    (root / f"venv-{VERSION}" / "Scripts").mkdir(parents=True)
    (root / f"venv-{VERSION}" / "Scripts" / "python.exe").write_bytes(b"")
    (root / "current.txt").write_text(VERSION, encoding="ascii")
    ps(
        shell,
        "Protect-FleetToken -Token 'not-a-real-token' -Path $env:P",
        P=str(root / "token.dpapi"),
    )
    return local, root


def skip_unless_lock_free(shell):
    """These tests take the real Local\\FleetWorker lock (no production override of its name): when it is held,
    skip rather than fail."""
    script = (
        "$m = Enter-FleetLock; $ok = $null -ne $m; "
        "if ($ok) { $m.ReleaseMutex(); $m.Dispose() }; $ok | ConvertTo-Json"
    )
    if ps(shell, script) is not True:
        pytest.skip("a Fleet window or another test run holds the lock")


def launch(shell, local, *args):
    _, env = ps_command(shell, "")
    env["LOCALAPPDATA"] = str(local)
    start = local / "FleetWorker" / "app" / "start.ps1"
    argv = [
        shell,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(start),
        *args,
    ]
    return subprocess.Popen(
        argv,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
    )


def finish(proc):
    try:
        return proc.communicate("\n", timeout=120)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise


@on_windows
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
@pytest.mark.parametrize("args, runner", [((), "auto"), (("-Runner", "render"), "render")])
def test_start_runs_the_installed_version_when_the_broker_is_unreachable(
    shell, tmp_path, args, runner
):
    skip_unless_lock_free(shell)
    local, root = fake_install(shell, tmp_path, "return @{ FleetEnd = 'Stopped.' }\n")
    out, err = finish(launch(shell, local, *args))
    assert "Could not check for updates" in out, (out, err)
    ran = json.loads((root / "ran.json").read_text(encoding="utf-8"))
    assert ran == {"Version": VERSION, "Runner": runner, "TestMode": False}


@on_windows
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
@pytest.mark.parametrize(
    "run_body, no_version, shown",
    [
        # run.ps1 hands its end message back: the launcher shows it once the lock is free.
        (
            "return @{ FleetEnd = 'The worker stopped: the end.' }\n",
            False,
            "The worker stopped: the end.",
        ),
        # Stray output is shown, and only the FleetEnd hashtable is the message.
        (
            "'stray line'\n@{ other = 1 } | Out-Null\nreturn @{ FleetEnd = 'x' }\n",
            False,
            "x",
        ),
        # No FleetEnd at all: 'Stopped.'.
        ("return\n", False, "Stopped."),
        # A broken bundle must not take the launcher down with it.
        ("throw 'a broken bundle'\n", False, "Something went wrong: a broken bundle"),
        # No version installed: told so, with the lock free for install.cmd.
        (
            "return @{ FleetEnd = 'Stopped.' }\n",
            True,
            "No worker version is installed. Run install.cmd again.",
        ),
    ],
    ids=["end-message", "stray-output", "no-fleetend", "run-throws", "no-version"],
)
def test_start_prompts_only_after_releasing_the_lock(shell, tmp_path, run_body, no_version, shown):
    skip_unless_lock_free(shell)
    local, root = fake_install(shell, tmp_path, run_body)
    if no_version:
        (root / "current.txt").unlink()
    proc = launch(shell, local)
    try:
        lines = []
        for got in iter(proc.stdout.readline, ""):
            lines.append(got.rstrip())
            if got.strip() == "Press Enter to close.":
                break
        assert lines[-2:] == [shown, "Press Enter to close."], (
            lines,
            proc.stderr.read() if proc.poll() is not None else "",
        )
        # The window waits at the prompt: install.cmd or a second launch can take the lock now.
        script = "$m = Enter-FleetLock; $ok = $null -ne $m; if ($ok) { $m.ReleaseMutex(); $m.Dispose() }; $ok | ConvertTo-Json"
        assert ps(shell, script) is True
    finally:
        finish(proc)


@on_windows
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
def test_start_shows_the_stray_output_of_run(shell, tmp_path):
    skip_unless_lock_free(shell)
    local, _root = fake_install(shell, tmp_path, "'stray line'\nreturn @{ FleetEnd = 'x' }\n")
    out, err = finish(launch(shell, local))
    assert "stray line" in out and out.index("stray line") < out.index("x\n"), (out, err)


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
