"""scripts/tf-homelab.ps1 (ADR 0036): the homelab stack's secrets from the vault, the key's public half from WSL.

The script runs for real: a copy sits in a fake repo next to a fake with-secrets.ps1 that prints what it was
given (and whether the public key reached its environment) instead of calling Terraform.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "tf-homelab.ps1"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PWSH is None, reason="needs PowerShell 7 (pwsh)")

NAMES = [
    "TF_VAR_proxmox_endpoint",
    "TF_VAR_proxmox_api_token",
    "TF_VAR_ipv4_addresses",
    "TF_VAR_ipv4_gateway",
]
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEXAMPLEEXAMPLEEXAMPLEEXAMPLEEXAMPLEEXAM fleet"

FAKE_WITH_SECRETS = """
param([string[]]$Names, [Parameter(ValueFromRemainingArguments)][string[]]$Rest)
Write-Output ("NAMES " + ($Names -join ','))
Write-Output ("KEY " + $env:TF_VAR_ssh_public_key)
foreach ($a in $Rest) { Write-Output ("ARG " + $a) }
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts" / "tf-homelab.ps1")
    (tmp_path / "scripts" / "with-secrets.ps1").write_text(FAKE_WITH_SECRETS, encoding="utf-8")
    stack = tmp_path / "infra" / "homelab"
    stack.mkdir(parents=True)
    (stack / "main.tf").write_text("", encoding="utf-8")
    return tmp_path


# Plain $args, no param(): a [Parameter()] block adds common parameters, and `-e` would match -ErrorAction.
FAKE_WSL = """
Add-Content -Path (Join-Path $PSScriptRoot 'wsl-calls.txt') -Value ($args -join ' ')
if ($env:FLEET_TEST_WSL_KEY -eq 'FAIL') { exit 1 }
Write-Output $env:FLEET_TEST_WSL_KEY
exit 0  # like wsl.exe, always set $LASTEXITCODE
"""


def run(
    repo: Path, *args: str, key: str | None = KEY, wsl_key: str = KEY, backup: bool = False
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "TF_VAR_ssh_public_key"}
    if backup:  # ADR 0060: the committed default of backup_enabled (variables.tf) is true
        (repo / "infra" / "homelab" / "variables.tf").write_text(
            'variable "backup_enabled" {\n  type    = bool\n  default = true\n}\n', encoding="utf-8"
        )
    if key is not None:  # preset: the script must not go to WSL for it
        env["TF_VAR_ssh_public_key"] = key
    fake = repo / "fake-wsl.ps1"
    fake.write_text(FAKE_WSL, encoding="utf-8")
    env["FLEET_TEST_WSL"] = str(fake)
    env["FLEET_TEST_WSL_KEY"] = wsl_key
    return subprocess.run(
        [PWSH, "-NoProfile", "-File", str(repo / "scripts" / "tf-homelab.ps1"), *args],
        check=False,  # the tests assert on the exit code
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def lines(out: str, prefix: str) -> list[str]:
    return [line[len(prefix) :] for line in out.splitlines() if line.startswith(prefix)]


def terraform_args(out: str) -> list[str]:
    args = lines(out, "ARG ")
    if args[:1] == ["--"]:  # PowerShell usually consumes the end-of-parameters marker itself
        args = args[1:]
    assert args[:1] == ["terraform"], args
    return args[1:]


def test_the_backup_values_are_asked_for_whenever_the_committed_flag_is_on(repo: Path) -> None:
    # No environment variable to remember: a plain plan must never see backup_ipv4 as null while the flag says "on".
    r = run(repo, "plan", backup=True)
    assert r.returncode == 0, r.stderr
    assert lines(r.stdout, "NAMES ")[0].split(",") == [
        *NAMES,
        "TF_VAR_backup_ipv4",
        "TF_VAR_backup_allowed_source",
    ]


def test_the_flag_off_asks_for_nothing_and_a_set_environment_variable_changes_nothing(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FLEET_HOMELAB_BACKUP", "1")  # the old switch, now ignored
    (repo / "infra" / "homelab" / "variables.tf").write_text(
        'variable "backup_enabled" {\n  type    = bool\n  default = false\n}\n', encoding="utf-8"
    )
    r = run(repo, "plan")
    assert lines(r.stdout, "NAMES ")[0].split(",") == NAMES


def test_a_missing_vault_value_stops_the_plan_instead_of_planning_a_destroy(repo: Path) -> None:
    # with-secrets.ps1 throws on a missing secret; the wrapper must carry that out and never reach terraform.
    (repo / "scripts" / "with-secrets.ps1").write_text(
        "param([string[]]$Names, [Parameter(ValueFromRemainingArguments)][string[]]$Rest)\n"
        'if ($Names -contains "TF_VAR_backup_ipv4") { [Console]::Error.WriteLine("secret not found"); exit 1 }\n'
        'Write-Output "TERRAFORM RAN"\n',
        encoding="utf-8",
    )
    r = run(repo, "plan", backup=True)
    assert r.returncode != 0
    assert "TERRAFORM RAN" not in r.stdout


def test_plan_gets_the_four_vault_names_and_the_stack(repo: Path) -> None:
    r = run(repo, "plan", "-out", "tfplan")
    assert r.returncode == 0, r.stderr
    assert lines(r.stdout, "NAMES ")[0].split(",") == NAMES
    args = terraform_args(r.stdout)
    assert args[0].replace("\\", "/").endswith("infra/homelab")
    assert args[0].startswith("-chdir=")
    assert args[1:] == ["plan", "-out", "tfplan"]


def wsl_calls(repo: Path) -> list[str]:
    calls = repo / "wsl-calls.txt"
    return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []


def test_a_preset_key_is_used_and_wsl_is_not_asked(repo: Path) -> None:
    r = run(repo, "plan", wsl_key="FAIL")
    assert r.returncode == 0, r.stderr
    assert lines(r.stdout, "KEY ") == [KEY]
    assert wsl_calls(repo) == []


@pytest.mark.parametrize("sub", ["plan", "apply", "destroy", "import", "console", "refresh"])
def test_the_key_is_read_from_wsl_debian(repo: Path, sub: str) -> None:
    r = run(repo, sub, key=None)
    assert r.returncode == 0, r.stderr
    assert lines(r.stdout, "KEY ") == [KEY]
    assert wsl_calls(repo) == ["-d Debian -e sh -c cat ~/.ssh/fleet_ed25519.pub"]


@pytest.mark.parametrize("wsl_key", ["FAIL", "ssh-rsa AAAAB3Nza fleet", ""])
def test_no_ed25519_key_from_wsl_stops_before_terraform(repo: Path, wsl_key: str) -> None:
    r = run(repo, "plan", key=None, wsl_key=wsl_key)
    assert r.returncode != 0
    assert "fleet_ed25519.pub" in r.stderr
    assert "ARG terraform" not in r.stdout


def test_output_needs_no_key(repo: Path) -> None:
    # Only subcommands that evaluate variables read the key; `output` must not need WSL at all.
    r = run(repo, "output", "-json", "workers", key=None)
    assert r.returncode == 0, r.stderr
    assert lines(r.stdout, "KEY ") == [""]
    assert wsl_calls(repo) == []
    assert terraform_args(r.stdout)[1:] == ["output", "-json", "workers"]


@pytest.mark.parametrize(
    "args",
    [
        ["destroy", "-auto-approve"],
        ["destroy", "--auto-approve"],
        ["destroy", "-auto-approve=true"],
        ["apply", "-destroy", "-auto-approve"],
        ["apply", "-destroy=true", "-auto-approve"],
        ["apply", "--destroy", "-auto-approve"],
        ["plan", "-destroy", "-out", "tfplan"],
        ["plan", "-destroy=true", "-out=tfplan"],
    ],
)
def test_destroy_auto_approve_is_refused(repo: Path, args: list[str]) -> None:
    r = run(repo, *args)
    assert r.returncode != 0
    assert "ARG terraform" not in r.stdout


def test_a_destroy_preview_without_a_saved_plan_is_allowed(repo: Path) -> None:
    r = run(repo, "plan", "-destroy")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["plan", "-destroy"]


def test_a_plain_destroy_shows_the_prompt(repo: Path) -> None:
    r = run(repo, "destroy")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["destroy"]


def test_no_arguments_is_a_usage_error(repo: Path) -> None:
    r = run(repo)
    assert r.returncode != 0
    assert "usage" in r.stderr
