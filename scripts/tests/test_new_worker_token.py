"""scripts/new-worker-token.ps1 (ADR 0029): the token goes to the vault and nowhere else; only the registry
entry, with the token's SHA-256, is printed. Run for real under PowerShell with a stand-in vault."""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "new-worker-token.ps1"
PWSH = shutil.which("pwsh") or shutil.which("powershell")

pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")

# Stand-ins for the SecretManagement cmdlets: the "vault" is a file named by the environment.
STAND_INS = """
function Get-SecretInfo { param($Vault, $Name) if (Test-Path $env:FLEET_TEST_VAULT) { Get-Content $env:FLEET_TEST_VAULT | Where-Object { $_ -like "$Name=*" } } }
function Set-Secret { param($Vault, $Name, $Secret) Add-Content -Path $env:FLEET_TEST_VAULT -Value "$Name=$Secret" }
"""


def run(tmp_path, arguments: str):
    vault = tmp_path / "vault.txt"
    stand_ins = tmp_path / "stand-ins.ps1"
    stand_ins.write_text(STAND_INS, encoding="utf-8")
    proc = subprocess.run(
        [
            PWSH,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f". '{stand_ins}'; & '{SCRIPT}' {arguments}",
        ],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "FLEET_TEST_VAULT": str(vault)},
    )
    return proc, vault


def test_prints_only_the_entry_and_stores_the_token_in_the_vault(tmp_path):
    proc, vault = run(tmp_path, "-Name pc -Clearance footage,open")
    assert proc.returncode == 0, proc.stderr
    name, _, token = vault.read_text(encoding="utf-8").strip().partition("=")
    assert name == "FLEET_WORKER_TOKEN_PC"
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", token)  # 32 bytes, URL-safe, no padding
    assert json.loads(proc.stdout) == {
        "name": "pc",
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "clearance": ["footage", "open"],
    }
    assert token not in proc.stdout and token not in proc.stderr


def test_refuses_a_bad_name_and_an_existing_vault_entry(tmp_path):
    assert run(tmp_path, "-Name Bad_Name -Clearance open")[0].returncode != 0
    assert run(tmp_path, "-Name colab -Clearance open")[0].returncode == 0
    again, _ = run(tmp_path, "-Name colab -Clearance open")
    assert again.returncode != 0 and "already exists" in again.stderr


def test_the_printed_entry_is_what_the_broker_accepts(tmp_path):
    # The broker's own parser (stdlib only), loaded by path: not a copy of its rules.
    spec = importlib.util.spec_from_file_location(
        "registry", ROOT / "broker" / "src" / "fleet_broker" / "registry.py"
    )
    registry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(registry)
    proc, _ = run(tmp_path, "-Name pc -Clearance open")
    (entry,) = registry.parse_registry(
        json.dumps({"tokens": [json.loads(proc.stdout)]}), {"footage", "derived", "open"}
    )
    assert entry.name == "pc" and entry.clearance == {"open"}


def test_a_scaler_entry_carries_its_role_and_a_worker_entry_none(tmp_path):
    # Q116: `-Role scaler` makes a token that can read GET /queue and nothing else.
    spec = importlib.util.spec_from_file_location(
        "registry", ROOT / "broker" / "src" / "fleet_broker" / "registry.py"
    )
    registry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(registry)
    scaler, _ = run(tmp_path, "-Name kind-scaler -Clearance open -Role scaler")
    worker, _ = run(tmp_path, "-Name kind -Clearance open")
    assert scaler.returncode == 0 and worker.returncode == 0, scaler.stderr + worker.stderr
    assert json.loads(scaler.stdout)["role"] == "scaler"
    assert "role" not in json.loads(worker.stdout)  # the printed worker entry is unchanged
    entries = registry.parse_registry(
        json.dumps({"tokens": [json.loads(scaler.stdout), json.loads(worker.stdout)]}),
        {"footage", "derived", "open"},
    )
    assert [e.role for e in entries] == ["scaler", "worker"]
    bad, _ = run(tmp_path, "-Name x -Clearance open -Role admin")
    assert bad.returncode != 0


def test_a_viewer_entry_carries_its_role_and_the_broker_accepts_it(tmp_path):
    # ADR 0038: `-Role viewer` makes a token that can read GET /batches and nothing else.
    spec = importlib.util.spec_from_file_location(
        "registry", ROOT / "broker" / "src" / "fleet_broker" / "registry.py"
    )
    registry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(registry)
    viewer, _ = run(tmp_path, "-Name watch -Clearance open,derived -Role viewer")
    assert viewer.returncode == 0, viewer.stderr
    assert json.loads(viewer.stdout)["role"] == "viewer"
    (entry,) = registry.parse_registry(
        json.dumps({"tokens": [json.loads(viewer.stdout)]}), {"footage", "derived", "open"}
    )
    assert entry.role == "viewer" and entry.clearance == {"open", "derived"}


def test_an_upper_case_name_is_refused(tmp_path):
    # ValidatePattern ignores case: "PC" passed it and made an entry the broker refuses at startup.
    proc, vault = run(tmp_path, "-Name PC -Clearance open")
    assert proc.returncode != 0 and not vault.exists()
