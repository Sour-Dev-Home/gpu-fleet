"""scripts/tf-aws.ps1 (ADR 0064): the AWS stack (infra/aws/fleet) gets its vault secrets and tf-fleet's apply gates.

As in test_tf_fleet.py, the script runs for real from a fake repo next to a fake with-secrets.ps1 that prints what it
was given instead of calling Terraform (so no vault and no terraform are needed).
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_tf_fleet import FAKE_WITH_SECRETS, flat, names, terraform_args

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
PWSH = shutil.which("pwsh")
pytestmark = pytest.mark.skipif(PWSH is None, reason="needs PowerShell 7 (pwsh)")

NAMES = ("TF_VAR_alert_email", "TF_VAR_admin_principal_arn", "TF_VAR_broker_google_sa_unique_id")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    for name in ("tf-aws.ps1", "tf-wrapper.ps1"):
        shutil.copy(SCRIPTS / name, tmp_path / "scripts" / name)
    (tmp_path / "scripts" / "with-secrets.ps1").write_text(FAKE_WITH_SECRETS, encoding="utf-8")
    stack = tmp_path / "infra" / "aws" / "fleet"
    stack.mkdir(parents=True)
    (stack / "main.tf").write_text("", encoding="utf-8")
    return tmp_path


def run(repo: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [PWSH, "-NoProfile", "-File", str(repo / "scripts" / "tf-aws.ps1"), *args],
        check=False,  # the tests assert on the exit code
        cwd=cwd or repo,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        timeout=60,
    )


def plan_file(repo: Path, minutes_old: int = 0) -> Path:
    plan = repo / "infra" / "aws" / "fleet" / "tfplan"
    plan.write_text("", encoding="utf-8")
    if minutes_old:
        old = plan.stat().st_mtime - minutes_old * 60
        os.utime(plan, (old, old))
    return plan


def refused(r: subprocess.CompletedProcess[str]) -> None:
    assert r.returncode != 0
    assert "ARG terraform" not in r.stdout  # terraform never started


def test_plan_runs_in_the_aws_stack_without_prompts_and_with_the_three_secrets(repo: Path) -> None:
    r = run(repo, "plan", "-out=tfplan")
    assert r.returncode == 0, r.stderr
    args = terraform_args(r.stdout)
    assert Path(args[0].removeprefix("-chdir=")) == repo / "infra" / "aws" / "fleet"
    assert args[1:] == ["plan", "-input=false", "-out=tfplan"]
    assert sorted(names(r.stdout)) == sorted(NAMES)


def test_apply_of_a_fresh_saved_plan_runs_and_prints_its_age(repo: Path) -> None:
    plan_file(repo)
    r = run(repo, "apply", "tfplan")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["apply", "-input=false", "tfplan"]
    assert "minute" in r.stdout


def test_apply_refuses_a_plan_file_older_than_30_minutes(repo: Path) -> None:
    plan_file(repo, minutes_old=31)
    r = run(repo, "apply", "tfplan")
    refused(r)
    assert "planagain" in flat(r.stderr)


@pytest.mark.parametrize(
    "args",
    [
        ("apply",),  # plans afresh and applies with no saved plan to review
        ("apply", "tfplan"),  # the file does not exist
        ("apply", "-var", "region=us-west-2"),
        ("apply", "-auto-approve"),
    ],
)
def test_apply_without_a_saved_plan_is_refused(repo: Path, args: tuple[str, ...]) -> None:
    r = run(repo, *args)
    refused(r)
    assert "tf-aws.ps1plan-out=tfplan" in flat(r.stderr)


def test_a_plan_file_outside_the_stack_directory_is_refused(repo: Path) -> None:
    # Another stack's plan, reached by a relative path, is not this stack's saved plan.
    other = repo / "infra" / "gcp" / "fleet"
    other.mkdir(parents=True)
    (other / "tfplan").write_text("", encoding="utf-8")
    refused(run(repo, "apply", "../../gcp/fleet/tfplan"))


def test_a_flag_value_that_names_a_file_is_not_a_saved_plan(repo: Path) -> None:
    plan_file(repo)
    refused(run(repo, "apply", "-target", "tfplan"))


@pytest.mark.parametrize("flag", ["-auto-approve", "-auto-approve=true", "--auto-approve"])
def test_destroy_auto_approve_is_refused(repo: Path, flag: str) -> None:
    refused(run(repo, "destroy", flag))


def test_destroy_keeps_terraforms_prompt(repo: Path) -> None:
    # -input=false does not skip the approval prompt (checked against Terraform 1.16: it stops at "asking for approval").
    r = run(repo, "destroy")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["destroy", "-input=false"]


def test_subcommands_without_an_input_flag_pass_through_untouched(repo: Path) -> None:
    r = run(repo, "output", "-raw", "results_bucket")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["output", "-raw", "results_bucket"]


def test_init_gets_no_prompts(repo: Path) -> None:
    r = run(repo, "init")
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["init", "-input=false"]


def test_the_account_id_file_is_left_to_terraform(repo: Path) -> None:
    # account_id comes from the stack's git-ignored terraform.tfvars, which Terraform reads itself: the wrapper never
    # opens it or passes it on.
    (repo / "infra" / "aws" / "fleet" / "terraform.tfvars").write_text(
        'account_id = "MARKER-ACCOUNT"', encoding="utf-8"
    )
    r = run(repo, "plan", "-out=tfplan")
    assert r.returncode == 0, r.stderr
    assert "MARKER-ACCOUNT" not in r.stdout + r.stderr
    assert not any(a.startswith("-var") for a in terraform_args(r.stdout))


def test_it_refuses_to_run_outside_the_repo(
    repo: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    refused(run(repo, "plan", cwd=tmp_path_factory.mktemp("elsewhere")))


def test_no_arguments_is_a_usage_error(repo: Path) -> None:
    refused(run(repo))


def test_both_wrappers_share_the_gates_instead_of_copying_them() -> None:
    lib = (SCRIPTS / "tf-wrapper.ps1").read_text(encoding="utf-8")
    assert "LastWriteTime" in lib  # the plan-age gate
    for name in ("tf-fleet.ps1", "tf-aws.ps1"):
        text = (SCRIPTS / name).read_text(encoding="utf-8")
        assert "tf-wrapper.ps1" in text, name
        assert "LastWriteTime" not in text, name
        assert "Get-Secret" not in text, (
            name
        )  # secrets reach terraform through with-secrets.ps1 only
