"""scripts/check-homelab-firewall.ps1 (ADR 0060): the container's firewall rules only count when the Proxmox
datacenter firewall is on. The script asks the API (GET /cluster/firewall/options, ADR 0036 "API only") and fails
unless enable is 1. A stand-in replaces the HTTP call (FLEET_TEST_PVE), so no host is needed."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check-homelab-firewall.ps1"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PWSH is None, reason="needs PowerShell 7 (pwsh)")

TOKEN = "audit@pve!fw=" + "0" * 8 + "-0000-0000-0000-" + "0" * 12  # a stand-in value

# Records the URL and that a token arrived (never its value), then prints the canned response.
FAKE = """
param([string]$Uri, [string]$Token)
Add-Content -Path $env:FAKE_LOG -Value ("GET " + $Uri + " token=" + [bool]$Token)
if ($env:FAKE_DOWN) { throw 'connection refused' }
Write-Output $env:FAKE_BODY
"""


def run(tmp_path: Path, body: str = '{"data":{"enable":1}}', **extra: str):
    fake = tmp_path / "fake-pve.ps1"
    fake.write_text(FAKE, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FLEET_PVE", "TF_VAR"))}
    env.update(
        FLEET_TEST_PVE=str(fake),
        FAKE_LOG=str(tmp_path / "log.txt"),
        FAKE_BODY=body,
        TF_VAR_proxmox_endpoint="https://pve.invalid:8006/",
        FLEET_PVE_AUDIT_TOKEN=TOKEN,
    )
    env.update(extra)
    return subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=60,
    )


def test_the_datacenter_firewall_on_passes_and_asks_the_right_endpoint(tmp_path):
    p = run(tmp_path)
    assert p.returncode == 0, p.stderr + p.stdout
    log = (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert "GET https://pve.invalid:8006/api2/json/cluster/firewall/options token=True" in log
    assert TOKEN not in p.stdout + p.stderr  # the secret is never printed


@pytest.mark.parametrize(
    "body", ['{"data":{"enable":0}}', '{"data":{}}', '{"data":{"enable":"0"}}']
)
def test_off_or_absent_fails_because_every_container_rule_would_be_ignored(tmp_path, body):
    p = run(tmp_path, body)
    assert p.returncode == 1
    assert "firewall" in (p.stderr + p.stdout).lower() and "off" in (p.stderr + p.stdout).lower()


def test_an_unreachable_api_exits_4(tmp_path):
    p = run(tmp_path, FAKE_DOWN="1")
    assert p.returncode == 4


def test_a_missing_token_exits_2_without_calling_the_api(tmp_path):
    p = run(tmp_path, FLEET_PVE_AUDIT_TOKEN="")
    assert p.returncode == 2
    assert not (tmp_path / "log.txt").exists()
