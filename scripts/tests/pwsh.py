"""Runs PowerShell from pytest for the contributor installer's tests (ADR 0044).

Every shell found is used: pwsh 7 (CI's Ubuntu runners, the maintainer's PC) and Windows PowerShell 5.1
(what a contributor's Windows has; found only on Windows). 5.1 is started without the parent's
PSModulePath: inheriting pwsh 7's module folders breaks 5.1's own cmdlets (Get-FileHash and
Import-PowerShellDataFile go missing; seen on the maintainer's PC, 2026-12-01)."""

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WIN = ROOT / "installer" / "windows"
MODULE = WIN / "FleetInstaller.psm1"
SHELLS = [s for s in (shutil.which("pwsh"), shutil.which("powershell")) if s]
PREAMBLE = (
    "$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'; "
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    f"Import-Module '{MODULE}' -Force; "
)


def shell_id(path: str) -> str:
    return Path(path).stem.lower()


def ps_command(shell: str, script: str, **env: str) -> tuple[list[str], dict[str, str]]:
    """The argv and environment that run `script` after the module is imported (for subprocess.Popen too)."""
    environment = {**os.environ, **env}
    if shell_id(shell) == "powershell":
        # Windows' os.environ spells every name in upper case, so match the name without regard to case.
        environment = {k: v for k, v in environment.items() if k.upper() != "PSMODULEPATH"}
    argv = [
        shell,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        PREAMBLE + script,
    ]
    return argv, environment


def run_ps(shell: str, script: str, **env: str) -> subprocess.CompletedProcess:
    argv, environment = ps_command(shell, script, **env)
    return subprocess.run(argv, capture_output=True, encoding="utf-8", check=False, env=environment)


def ps(shell: str, script: str, **env: str) -> object:
    proc = run_ps(shell, script, **env)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout) if proc.stdout.strip() else None
