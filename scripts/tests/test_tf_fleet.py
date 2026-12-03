"""scripts/tf-fleet.ps1 (ADR 0032): the live stack's flags live in one wrapper, so a plan cannot omit them.

The script runs for real: a copy sits in a fake repo next to a fake with-secrets.ps1 that prints what it was
given instead of calling Terraform.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "tf-fleet.ps1"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PWSH is None, reason="needs PowerShell 7 (pwsh)")

# The registry pin moves with every invite and revocation (ADR 0045): read it from the wrapper, so only the
# wrapper's one line changes then. test_the_live_registry_is_pinned_to_a_version_number checks what it holds.
PIN = re.search(r"'(worker_registry_version=[^']*)'", SCRIPT.read_text(encoding="utf-8")).group(1)
LIVE = ["-var", "grafana_export=true", "-var", "worker_token_registry=true", "-var", PIN]
NAMES = (
    "TF_VAR_project_id",
    "TF_VAR_alert_email",
    "TF_VAR_billing_account",
    "TF_VAR_grafana_otlp_endpoint",
    "TF_VAR_grafana_instance_id",
)

FAKE_WITH_SECRETS = """
param([string[]]$Names, [Parameter(ValueFromRemainingArguments)][string[]]$Rest)
Write-Output ("NAMES " + ($Names -join ','))
foreach ($a in $Rest) { Write-Output ("ARG " + $a) }
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts" / "tf-fleet.ps1")
    (tmp_path / "scripts" / "with-secrets.ps1").write_text(FAKE_WITH_SECRETS, encoding="utf-8")
    stack = tmp_path / "infra" / "gcp" / "fleet"
    stack.mkdir(parents=True)
    (stack / "main.tf").write_text("", encoding="utf-8")
    return tmp_path


def run(repo: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PWSH, "-NoProfile", "-File", str(repo / "scripts" / "tf-fleet.ps1"), *args],
        check=False,  # the tests assert on the exit code
        cwd=cwd or repo,
        capture_output=True,
        text=True,
        timeout=60,
    )


def terraform_args(out: str) -> list[str]:
    args = [line[4:] for line in out.splitlines() if line.startswith("ARG ")]
    if args[:1] == ["--"]:  # PowerShell usually consumes the end-of-parameters marker itself
        args = args[1:]
    assert args[:1] == ["terraform"], args
    return args[1:]


def names(out: str) -> list[str]:
    line = next(line for line in out.splitlines() if line.startswith("NAMES "))
    return line[6:].split(",")


def test_plan_gets_the_live_flags_and_all_five_secrets(repo: Path) -> None:
    r = run(repo, "plan", "-out=tfplan")
    assert r.returncode == 0, r.stderr
    args = terraform_args(r.stdout)
    assert args[0].startswith("-chdir=")
    assert args[1:] == ["plan", *LIVE, "-out=tfplan"]
    assert sorted(names(r.stdout)) == sorted(NAMES)


def test_apply_of_a_saved_plan_gets_no_var(repo: Path) -> None:
    # Terraform refuses -var with a saved plan: the plan already carries the variables.
    (repo / "infra" / "gcp" / "fleet" / "tfplan").write_text("", encoding="utf-8")
    r = run(repo, "apply", "tfplan")
    assert r.returncode == 0, r.stderr
    args = terraform_args(r.stdout)
    assert args[1:] == ["apply", "tfplan"]


def test_apply_of_a_missing_plan_file_gets_the_flags_before_it(repo: Path) -> None:
    # No such file: not a saved plan. Terraform stops reading flags at the first positional argument, so flags
    # after `tfplan` were "Too many command line arguments"; before it, Terraform reports the missing plan file.
    r = run(repo, "apply", "tfplan")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["apply", *LIVE, "tfplan"]


def test_an_emergency_registry_version_overrides_the_pin(repo: Path) -> None:
    # ADR 0045: revoking before the pin's PR lands. Terraform takes the last -var for a name, so the operator's own
    # value must come after the wrapper's.
    urgent = "worker_registry_version=999999"
    r = run(repo, "plan", "-out=tfplan", "-var", urgent)
    assert r.returncode == 0, r.stderr
    args = terraform_args(r.stdout)
    assert args.index(PIN) < args.index(urgent)


def test_the_live_registry_is_pinned_to_a_version_number() -> None:
    # ADR 0045: never "latest" on the live stack: a revision names the exact registry it serves.
    pin = next(a for a in LIVE if a.startswith("worker_registry_version="))
    assert pin.split("=", 1)[1].isdigit()
    cloudrun = (ROOT / "infra" / "gcp" / "fleet" / "cloudrun.tf").read_text(encoding="utf-8")
    block = cloudrun[cloudrun.index('FLEET_WORKER_TOKENS = "fleet-worker-tokens"') :]
    block = block[: block.index("}\n      }")]
    assert "version = var.worker_registry_version" in block


def test_apply_with_a_var_value_still_gets_the_live_flags(repo: Path) -> None:
    r = run(repo, "apply", "-var", "s3_mode=false")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["apply", *LIVE, "-var", "s3_mode=false"]


def test_a_flag_value_that_names_a_file_is_not_a_saved_plan(repo: Path) -> None:
    (repo / "infra" / "gcp" / "fleet" / "tfplan").write_text("", encoding="utf-8")
    r = run(repo, "apply", "-target", "tfplan")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["apply", *LIVE, "-target", "tfplan"]


def test_plan_out_with_a_space_passes_through(repo: Path) -> None:
    # `-out` would bind to PowerShell's -OutVariable/-OutBuffer if the script declared parameters.
    r = run(repo, "plan", "-out", "tfplan")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["plan", *LIVE, "-out", "tfplan"]


def test_destroy_auto_approve_is_refused(repo: Path) -> None:
    r = run(repo, "destroy", "-auto-approve")
    assert r.returncode != 0
    assert "ARG terraform" not in r.stdout


def test_apply_without_a_plan_file_gets_the_live_flags(repo: Path) -> None:
    r = run(repo, "apply")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["apply", *LIVE]


def test_other_subcommands_get_no_var(repo: Path) -> None:
    r = run(repo, "output", "-raw", "service_url")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["output", "-raw", "service_url"]


def test_it_refuses_to_run_outside_the_repo(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    r = run(repo, "plan", cwd=tmp_path_factory.mktemp("elsewhere"))
    assert r.returncode != 0
    assert "ARG terraform" not in r.stdout


def test_no_arguments_is_a_usage_error(repo: Path) -> None:
    r = run(repo)
    assert r.returncode != 0
    assert "ARG terraform" not in r.stdout
