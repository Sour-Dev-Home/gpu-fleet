"""scripts/new-invite.ps1 (ADR 0044): an open-only token capped at one lease, written into an invite
file for the contributor installer; only the registry entry is printed."""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "new-invite.ps1"
PWSH = shutil.which("pwsh") or shutil.which("powershell")
BROKER = "https://fleet-broker-abc123-uc.a.run.app"  # a made-up URL of the right shape

pytestmark = pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")

STAND_INS = """
function Get-SecretInfo { param($Vault, $Name) if (Test-Path $env:FLEET_TEST_VAULT) { Get-Content $env:FLEET_TEST_VAULT | Where-Object { $_ -like "$Name=*" } } }
function Set-Secret { param($Vault, $Name, $Secret) Add-Content -Path $env:FLEET_TEST_VAULT -Value "$Name=$Secret" }
function Get-Secret { param($Vault, $Name, [switch]$AsPlainText) (Get-Content $env:FLEET_TEST_VAULT | Where-Object { $_ -like "$Name=*" }) -replace '^[^=]*=', '' }
"""


def run(tmp_path, arguments: str):
    vault = tmp_path / "vault.txt"
    stand_ins = tmp_path / "stand-ins.ps1"
    stand_ins.write_text(STAND_INS, encoding="utf-8")
    env = {**os.environ, "FLEET_TEST_VAULT": str(vault)}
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
        env=env,
        cwd=tmp_path,
    )
    return proc, vault


def registry():
    spec = importlib.util.spec_from_file_location(
        "registry", ROOT / "broker" / "src" / "fleet_broker" / "registry.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_writes_the_invite_and_prints_a_capped_open_entry(tmp_path):
    proc, vault = run(tmp_path, f"-Name alex -BrokerUrl {BROKER} -OutFile ./alex.fleetinvite")
    assert proc.returncode == 0, proc.stderr
    _, _, token = vault.read_text(encoding="utf-8").strip().partition("=")
    raw = (tmp_path / "alex.fleetinvite").read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")  # no BOM
    assert json.loads(raw) == {"v": 1, "broker_url": BROKER, "name": "alex", "token": token}
    entry = json.loads(proc.stdout)
    assert entry == {
        "name": "alex",
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "clearance": ["open"],
        "max_leases": 1,
    }
    assert token not in proc.stdout and token not in proc.stderr
    (parsed,) = registry().parse_registry(
        json.dumps({"tokens": [entry]}), {"footage", "derived", "open"}
    )
    assert parsed.max_leases == 1 and parsed.clearance == {"open"}


@pytest.mark.parametrize(
    "arguments",
    [
        "-Name alex -BrokerUrl http://fleet.example -OutFile ./a.fleetinvite",
        f"-Name alex -BrokerUrl {BROKER}/ -OutFile ./a.fleetinvite",
        "-Name alex -BrokerUrl https://Fleet.example -OutFile ./a.fleetinvite",
        f"-Name alex -BrokerUrl {BROKER}/x -OutFile ./a.fleetinvite",
        f"-Name alex -BrokerUrl {BROKER}:8443 -OutFile ./a.fleetinvite",
        f"-Name Alex -BrokerUrl {BROKER} -OutFile ./a.fleetinvite",
        f"-Name alex -BrokerUrl {BROKER} -OutFile ./a.json",
    ],
)
def test_refuses_bad_input_before_making_a_token(tmp_path, arguments):
    proc, vault = run(tmp_path, arguments)
    assert proc.returncode != 0
    assert not vault.exists()  # nothing stored, no orphan token


def test_refuses_to_overwrite_an_invite(tmp_path):
    (tmp_path / "a.fleetinvite").write_text("x", encoding="utf-8")
    proc, vault = run(tmp_path, f"-Name alex -BrokerUrl {BROKER} -OutFile ./a.fleetinvite")
    assert proc.returncode != 0 and not vault.exists()


def test_invites_are_git_ignored():
    proc = subprocess.run(["git", "check-ignore", "-q", "x.fleetinvite"], cwd=ROOT, check=False)
    assert proc.returncode == 0
