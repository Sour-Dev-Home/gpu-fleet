"""scripts/with-secrets.ps1: vault secrets as environment variables for one command. Get-Secret is replaced by a
stand-in function (a function wins over the cmdlet), so no vault is needed. Runs under every PowerShell found."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "with-secrets.ps1"
SHELLS = [s for s in (shutil.which("pwsh"), shutil.which("powershell")) if s]

pytestmark = pytest.mark.skipif(not SHELLS, reason="PowerShell is not installed")

# The child prints the variables it sees; the outer script then prints them again after with-secrets returns.
SHOW = "'{0}|{1}' -f $env:FLEET_WORKER_TOKEN, $env:FLEET_WORKER_TOKEN_LAPTOP"


@pytest.fixture(params=SHELLS, ids=lambda s: Path(s).stem.lower())
def shell(request):
    return request.param


def run(shell, args, tmp_path):
    child = tmp_path / "child.ps1"
    child.write_text(f"Write-Output ({SHOW})\n", encoding="utf-8")
    f = tmp_path / "t.ps1"
    f.write_text(
        "function Get-Secret { param($Name, $Vault, [switch]$AsPlainText) if ($Vault -ne 'fleet') { throw 'vault' }; 'v-' + $Name }\n"
        f"try {{ & '{SCRIPT}' {args} -- '{shell}' -NoProfile -NonInteractive -File '{child}' }} catch {{ Write-Output \"ERR $_\" }}\n"
        f"Write-Output ('after ' + ({SHOW}))\n",
        encoding="utf-8",
    )
    cmd = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(f)]
    return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout.splitlines()


def test_map_gives_a_vault_secret_another_variable_name(shell, tmp_path):
    # The runbook's laptop start (ADR 0117): the worker reads FLEET_WORKER_TOKEN, the vault holds FLEET_WORKER_TOKEN_LAPTOP.
    out = run(shell, "-Map @{ FLEET_WORKER_TOKEN = 'FLEET_WORKER_TOKEN_LAPTOP' }", tmp_path)
    assert "v-FLEET_WORKER_TOKEN_LAPTOP|" in out  # only the mapped name is set, not the vault name
    assert "after |" in out  # removed again when the command ends


def test_names_still_sets_the_same_name(shell, tmp_path):
    out = run(shell, "-Names FLEET_WORKER_TOKEN_LAPTOP", tmp_path)
    assert "|v-FLEET_WORKER_TOKEN_LAPTOP" in out


def test_neither_names_nor_map_is_refused(shell, tmp_path):
    out = run(shell, "", tmp_path)
    assert any(line.startswith("ERR ") and "-Names or -Map" in line for line in out), out
