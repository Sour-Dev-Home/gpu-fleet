"""The PC worker at logon (ADR 0059): the Scheduled Task definition and the worker's environment are built by
pure functions in scripts/PcWorker.psm1, run here under every PowerShell found (7 and Windows 5.1). No task is
registered: Register-ScheduledTask is never called by a test."""

import json
import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "scripts" / "PcWorker.psm1"
AUTOSTART = ROOT / "scripts" / "pc-worker-autostart.ps1"
LAUNCHER = ROOT / "scripts" / "pc-worker.ps1"
SHELLS = [s for s in (shutil.which("pwsh"), shutil.which("powershell")) if s]
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}

pytestmark = pytest.mark.skipif(not SHELLS, reason="PowerShell is not installed")


def run(shell: str, script: str, **env: str):
    environment = {**os.environ, **env}
    if Path(shell).stem.lower() == "powershell":  # 5.1 breaks on pwsh 7's module path
        environment = {k: v for k, v in environment.items() if k.upper() != "PSMODULEPATH"}
    proc = subprocess.run(
        [
            shell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            f"$ErrorActionPreference='Stop'; Import-Module '{MODULE}' -Force; " + script,
        ],
        capture_output=True,
        encoding="utf-8",
        check=False,
        env=environment,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def task_xml(shell: str, script_path: str, user: str = "HOST\\someone") -> ET.Element:
    out = run(
        shell,
        f"New-PcWorkerTaskXml -Shell 'C:\\Program Files\\PowerShell\\7\\pwsh.exe' "
        f"-ScriptPath '{script_path}' -UserId '{user}'",
    )
    return ET.fromstring(out.strip().split("\n", 1)[1])  # drop the XML declaration (UTF-16 claim)


@pytest.mark.parametrize("shell", SHELLS)
def test_trigger_is_logon_of_that_user_only(shell):
    root = task_xml(shell, "C:\\fleet\\scripts\\pc-worker.ps1")
    triggers = root.findall("t:Triggers/*", NS)
    assert [t.tag.split("}")[1] for t in triggers] == ["LogonTrigger"]
    assert triggers[0].findtext("t:UserId", namespaces=NS) == "HOST\\someone"


@pytest.mark.parametrize("shell", SHELLS)
def test_no_stored_credentials_and_no_admin(shell):
    p = task_xml(shell, "C:\\fleet\\scripts\\pc-worker.ps1").find("t:Principals/t:Principal", NS)
    assert (
        p.findtext("t:LogonType", namespaces=NS) == "InteractiveToken"
    )  # runs only while logged on
    assert p.findtext("t:RunLevel", namespaces=NS) == "LeastPrivilege"
    assert p.find("t:Password", NS) is None


@pytest.mark.parametrize("shell", SHELLS)
def test_action_quotes_a_path_with_spaces_and_minimizes(shell):
    script = "C:\\My Projects\\gpu fleet\\scripts\\pc-worker.ps1"
    exe = task_xml(shell, script).find("t:Actions/t:Exec", NS)
    args = exe.findtext("t:Arguments", namespaces=NS)
    assert args.endswith(f'-File "{script}"')
    assert "-WindowStyle Minimized" in args and "-NoProfile" in args
    assert exe.findtext("t:Command", namespaces=NS) == "C:\\Program Files\\PowerShell\\7\\pwsh.exe"
    assert (
        exe.findtext("t:WorkingDirectory", namespaces=NS) == "C:\\My Projects\\gpu fleet\\scripts"
    )


@pytest.mark.parametrize("shell", SHELLS)
def test_xml_special_characters_are_escaped_and_no_time_limit(shell):
    root = task_xml(
        shell, "C:\\a&b\\pc-worker.ps1", user="HOST\\o''neil"
    )  # '' is one quote inside the PowerShell literal
    assert "a&b" in root.findtext("t:Actions/t:Exec/t:Arguments", namespaces=NS)
    assert root.findtext("t:Settings/t:ExecutionTimeLimit", namespaces=NS) == "PT0S"
    assert root.findtext("t:Settings/t:MultipleInstancesPolicy", namespaces=NS) == "IgnoreNew"


@pytest.mark.parametrize("shell", SHELLS)
def test_worker_env_never_idle_exits_even_if_the_profile_sets_it(shell):
    out = run(
        shell,
        "$b = @{ PATH = 'x'; FLEET_IDLE_EXIT = '20m'; FLEET_STOP_CLAIMING_AFTER = '1h'; OTEL_X = '1' }; "
        "Get-PcWorkerEnv -Base $b -BrokerUrl 'https://b.example' -ResultsHost 'r.example' -Token 'tok' "
        "| ConvertTo-Json -Compress",
    )
    env = json.loads(out)
    assert "FLEET_IDLE_EXIT" not in env and "FLEET_STOP_CLAIMING_AFTER" not in env
    assert env["PATH"] == "x"
    assert env["FLEET_RUNNER"] == "pass1" and env["FLEET_WORKER_TOKEN"] == "tok"
    assert (
        env["FLEET_BROKER_URL"] == "https://b.example"
        and env["FLEET_MODEL"] == "qwen3-vl:8b-instruct"
    )


@pytest.mark.parametrize("shell", SHELLS)
def test_worker_env_keeps_worker_id_and_otel_but_strips_the_three_exit_knobs(shell):
    out = run(
        shell,
        "$b = @{ FLEET_WORKER_ID = 'pc-1'; OTEL_EXPORTER_OTLP_ENDPOINT = 'http://x'; "
        "FLEET_IDLE_EXIT = '1'; FLEET_STOP_CLAIMING_AFTER = '1'; FLEET_MAX_CONSECUTIVE_FAILURES = '9' }; "
        "Get-PcWorkerEnv -Base $b -BrokerUrl 'https://b.example' -ResultsHost 'r' -Token 't' "
        "| ConvertTo-Json -Compress",
    )
    env = json.loads(out)
    assert env["FLEET_WORKER_ID"] == "pc-1"
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://x"
    for gone in ("FLEET_IDLE_EXIT", "FLEET_STOP_CLAIMING_AFTER", "FLEET_MAX_CONSECUTIVE_FAILURES"):
        assert gone not in env


@pytest.mark.parametrize("shell", SHELLS)
def test_task_priority_is_normal(shell):
    root = task_xml(shell, "C:\\fleet\\scripts\\pc-worker.ps1")
    assert root.findtext("t:Settings/t:Priority", namespaces=NS) == "5"


@pytest.mark.parametrize("shell", SHELLS)
def test_command_line_matcher_sees_python_trampoline_and_uv_but_not_the_scripts(shell):
    cases = {
        r"C:\r\worker\.venv\Scripts\python.exe C:\r\worker\.venv\Scripts\fleet-worker.exe --x": True,
        r"C:\r\worker\.venv\Scripts\fleet-worker.exe --max-consecutive-failures 3": True,
        r"uv run --directory C:\r\worker --extra pass1 fleet-worker": True,
        r"python -m fleet_worker.cli": True,
        r"python -m http.server": False,
        r"pwsh -File C:\r\scripts\pc-worker.ps1": False,
        "": False,
    }
    for line, want in cases.items():
        got = run(shell, f"Test-PcWorkerCommandLine -CommandLine '{line}'").strip()
        assert got == ("True" if want else "False"), line


@pytest.mark.parametrize("shell", SHELLS)
def test_status_text_separates_stuck_task_from_running_worker(shell):
    def text(state, running):
        return run(
            shell, f"Get-PcWorkerStatusText -TaskState '{state}' -WorkerRunning ${running}"
        ).strip()

    assert "check its console" in text("Running", "false")
    assert text("Running", "true") == "A worker process is running."
    assert text("Ready", "false") == "No worker process is running."


@pytest.mark.parametrize("shell", SHELLS)
def test_shell_chooser_avoids_the_store_alias(shell):
    alias = r"D:\profile\AppData\Local\Microsoft\WindowsApps\pwsh.exe"
    real = r"C:\Program Files\PowerShell\7\pwsh.exe"

    def pick(cmd, home):
        return json.loads(
            run(
                shell,
                f"Select-PcWorkerShell -PwshCommand '{cmd}' -PsHomePwsh '{home}' "
                "-WindowsPowerShell 'C:\\ps51.exe' | ConvertTo-Json -Compress",
            )
        )

    assert pick(alias, real)["Path"] == real
    assert pick(r"C:\tools\pwsh.exe", real)["Path"] == r"C:\tools\pwsh.exe"
    assert pick("", "")["Path"] == "C:\\ps51.exe"
    assert pick(alias, "")["Path"] == alias
    assert pick(alias, real)["Note"]


@pytest.mark.parametrize("shell", SHELLS)
def test_shell_chooser_never_pins_the_versioned_store_package_when_a_machine_pwsh_exists(shell):
    # Run from the Store build, $PSHOME is the versioned package folder: a Store update replaces it and the task
    # would fail at logon. The machine-wide install keeps its path across updates.
    alias = r"D:\profile\AppData\Local\Microsoft\WindowsApps\pwsh.exe"
    package = (
        r"C:\Program Files\WindowsApps\Microsoft.PowerShell_7.7.0.0_x64__8wekyb3d8bbwe\pwsh.exe"
    )
    machine = r"C:\Program Files\PowerShell\7\pwsh.exe"

    def pick(cmd, home, machine_pwsh):
        return json.loads(
            run(
                shell,
                f"Select-PcWorkerShell -PwshCommand '{cmd}' -PsHomePwsh '{home}' "
                f"-MachinePwsh '{machine_pwsh}' -WindowsPowerShell 'C:\\ps51.exe' | ConvertTo-Json -Compress",
            )
        )

    assert pick(alias, package, machine)["Path"] == machine
    assert pick("", package, machine)["Path"] == machine
    # No machine install: the update-stable alias beats the versioned package folder.
    assert pick(alias, package, "")["Path"] == alias
    # Only the package is known: still used (it works until the next update), and the note says so.
    only = pick("", package, "")
    assert only["Path"] == package and "update" in only["Note"]


def test_second_instance_gets_no_mutex_and_exits_cleanly():
    shell = SHELLS[0]
    name = f"Local\\FleetPcWorkerTest{os.getpid()}"
    mod = f"Import-Module '{MODULE}' -Force; "
    holder = subprocess.Popen(
        [shell, "-NoProfile", "-NonInteractive", "-Command",
         mod + f"$m = Enter-PcWorkerInstance -Name '{name}'; 'held'; [Console]::Out.Flush(); Start-Sleep 20"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert holder.stdout.readline().strip() == "held"
        out = run(
            shell,
            f"$m = Enter-PcWorkerInstance -Name '{name}'; if ($null -eq $m) {{ 'none' }} else {{ 'got' }}",
        )
        assert out.strip() == "none"
    finally:
        holder.kill()
        holder.wait()
    out = run(
        shell,
        f"$m = Enter-PcWorkerInstance -Name '{name}'; if ($null -eq $m) {{ 'none' }} else {{ 'got' }}",
    )
    assert out.strip() == "got"


def test_launcher_restores_the_window_before_any_prompt_and_guards_single_instance():
    text = LAUNCHER.read_text(encoding="utf-8")
    first_prompt = min(
        text.index("Get-Secret -Name FLEET_WORKER_TOKEN_PC"), text.index("Read-Host")
    )
    # 9 = SW_RESTORE; 1 (SW_SHOWNORMAL) or 2 (minimize) would leave a minimized console hidden.
    assert "ShowWindow($h, 9)" in text and text.index("ShowWindow($h, 9)") < first_prompt
    assert "Enter-PcWorkerInstance" in text and text.index("Enter-PcWorkerInstance") < first_prompt
    assert "already running" in text
    assert "--frozen" in text and "--extra pass1 --extra otel" in text


def test_autostart_status_and_install_use_the_helpers():
    text = AUTOSTART.read_text(encoding="utf-8")
    for needle in ("Test-PcWorkerCommandLine", "Get-PcWorkerStatusText", "Select-PcWorkerShell"):
        assert needle in text


def test_launcher_has_no_idle_exit_flag_and_never_stores_the_vault_password():
    text = LAUNCHER.read_text(encoding="utf-8")
    assert "--idle-exit" not in text
    assert "--max-consecutive-failures" in text
    assert "Get-Secret" in text and "-Vault fleet" in text
    for forbidden in (
        "ConvertFrom-SecureString",
        "Set-SecretStoreConfiguration",
        "Unlock-SecretStore",
    ):
        assert forbidden not in text


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("script", [AUTOSTART, LAUNCHER])
def test_scripts_parse_under_each_shell(shell, script):
    out = run(
        shell,
        f"$e = $null; $t = $null; [void][System.Management.Automation.Language.Parser]::ParseFile('{script}', "
        "[ref]$t, [ref]$e); ($e | ForEach-Object { $_.Message }) -join '; '",
    )
    assert out.strip() == ""


def test_autostart_script_has_the_three_modes():
    text = AUTOSTART.read_text(encoding="utf-8")
    for needle in (
        "[switch]$Install",
        "[switch]$Uninstall",
        "[switch]$Status",
        "Register-ScheduledTask",
        "Unregister-ScheduledTask",
        "New-PcWorkerTaskXml",
    ):
        assert needle in text
