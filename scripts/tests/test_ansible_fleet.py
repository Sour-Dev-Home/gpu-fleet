"""scripts/ansible-fleet.ps1 (ADR 0036, Q134/Q138): Terraform's outputs and two vault values reach WSL for one run.

The script runs for real in a fake repo: stand-ins for tf-homelab.ps1, tf-fleet.ps1, with-secrets.ps1 and wsl.exe
print what they were given, so a test sees exactly what would have reached WSL.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ansible-fleet.ps1"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PWSH is None, reason="needs PowerShell 7 (pwsh)")

WORKERS = {"fleet-hl-1": "10.0.0.5", "fleet-hl-2": "10.0.0.6"}
BROKER = "https://broker.example.test"

FAKE_TF_HOMELAB = """
if (($args -join ' ') -ne 'output -json workers') { exit 9 }
if ($env:FAKE_WORKERS -eq 'FAIL') { exit 1 }
Write-Output $env:FAKE_WORKERS
exit 0  # like the real wrappers, which always end with `exit $LASTEXITCODE`
"""
FAKE_TF_FLEET = """
if (($args -join ' ') -ne 'output -raw service_url') { exit 9 }
Write-Output $env:FAKE_BROKER
exit 0
"""
# Like the real one: the names, then the command run with the rest of the arguments. The real one passes
# `@(...)`, one array argument, which a native program (wsl.exe) receives as separate arguments; this stand-in
# calls a .ps1, so it splats a variable (`@tail`) to give the same separate arguments.
FAKE_WITH_SECRETS = """
param([string[]]$Names, [Parameter(ValueFromRemainingArguments)][string[]]$Rest)
Write-Output ("NAMES " + ($Names -join ','))
if ($Rest[0] -eq '--') { $Rest = $Rest[1..($Rest.Count - 1)] }
$tail = @($Rest | Select-Object -Skip 1)
& $Rest[0] @tail
exit $LASTEXITCODE
"""
# Plain $args: a param() block would add common parameters, and `-e` would match -ErrorAction.
FAKE_WSL = """
foreach ($a in $args) { Write-Output ("WSLARG " + $a) }
Write-Output ("WORKERS " + $env:FLEET_HOMELAB_WORKERS)
Write-Output ("BROKER " + $env:FLEET_BROKER_URL)
Write-Output ("WSLENV " + $env:WSLENV)
exit 0
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(SCRIPT, scripts / "ansible-fleet.ps1")
    for name, body in [
        ("tf-homelab.ps1", FAKE_TF_HOMELAB),
        ("tf-fleet.ps1", FAKE_TF_FLEET),
        ("with-secrets.ps1", FAKE_WITH_SECRETS),
        ("fake-wsl.ps1", FAKE_WSL),
    ]:
        (scripts / name).write_text(body, encoding="utf-8")
    (tmp_path / "ansible").mkdir()
    (tmp_path / "ansible" / "site.yml").write_text("", encoding="utf-8")
    return tmp_path


def run(
    repo: Path,
    *args: str,
    workers: str | None = None,
    broker: str = BROKER,
    wslenv: str | None = None,
):
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"WSLENV", "FLEET_HOMELAB_WORKERS", "FLEET_BROKER_URL"}
    }
    env.update(
        FAKE_WORKERS=json.dumps(WORKERS) if workers is None else workers,
        FAKE_BROKER=broker,
        FLEET_TEST_WSL=str(repo / "scripts" / "fake-wsl.ps1"),
    )
    if wslenv is not None:
        env["WSLENV"] = wslenv
    return subprocess.run(
        [PWSH, "-NoProfile", "-File", str(repo / "scripts" / "ansible-fleet.ps1"), *args],
        check=False,  # the tests assert on the exit code
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def lines(out: str, prefix: str) -> list[str]:
    return [line[len(prefix) :] for line in out.splitlines() if line.startswith(prefix)]


def test_wsl_runs_run_sh_in_the_ansible_dir_with_the_playbook_arguments(repo: Path) -> None:
    r = run(repo, "--check", "--diff", "--limit", "fleet-hl-1")
    assert r.returncode == 0, r.stderr
    args = lines(r.stdout, "WSLARG ")
    assert args[:2] == ["-d", "Debian"]
    assert args[2] == "--cd" and Path(args[3]) == repo / "ansible"
    assert args[4:] == ["-e", "bash", "./run.sh", "--check", "--diff", "--limit", "fleet-hl-1"]


def test_only_the_token_and_results_host_come_from_the_vault(repo: Path) -> None:
    r = run(repo)
    assert r.returncode == 0, r.stderr
    assert lines(r.stdout, "NAMES ") == ["FLEET_WORKER_TOKEN_HOMELAB,FLEET_RESULTS_HOST"]


def test_the_addresses_and_broker_reach_wsl_through_wslenv(repo: Path) -> None:
    r = run(repo)
    assert r.returncode == 0, r.stderr
    assert json.loads(lines(r.stdout, "WORKERS ")[0]) == WORKERS
    assert lines(r.stdout, "BROKER ") == [BROKER]
    wslenv = lines(r.stdout, "WSLENV ")[0].split(":")
    for name in [
        "FLEET_HOMELAB_WORKERS",
        "FLEET_BROKER_URL",
        "FLEET_RESULTS_HOST",
        "FLEET_WORKER_TOKEN_HOMELAB",
    ]:
        assert f"{name}/u" in wslenv  # /u: Windows to WSL only


def test_an_existing_wslenv_is_kept(repo: Path) -> None:
    r = run(repo, wslenv="USERPROFILE/p")
    assert r.returncode == 0, r.stderr
    assert lines(r.stdout, "WSLENV ")[0].startswith("USERPROFILE/p:")


@pytest.mark.parametrize("workers", ["FAIL", "not json", "[]", "{}"])
def test_no_workers_output_stops_before_wsl(repo: Path, workers: str) -> None:
    r = run(repo, workers=workers)
    assert r.returncode != 0
    assert not lines(r.stdout, "WSLARG ")


@pytest.mark.parametrize(
    "broker", ["", "http://broker.example.test", "https://broker.example.test/path"]
)
def test_a_bad_broker_url_stops_before_wsl(repo: Path, broker: str) -> None:
    r = run(repo, broker=broker)
    assert r.returncode != 0
    assert not lines(r.stdout, "WSLARG ")
