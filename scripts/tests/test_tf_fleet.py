"""scripts/tf-fleet.ps1 (ADR 0032): the live stack's flags live in one wrapper, so a plan cannot omit them.

The script runs for real: a copy sits in a fake repo next to a fake with-secrets.ps1 that prints what it was
given instead of calling Terraform.
"""

import os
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
LIVE = [
    "-var",
    "grafana_export=true",
    "-var",
    "worker_token_registry=true",
    "-var",
    "admin_token_version=2",
    "-var",
    "grafana_token_version=1",
    "-var",
    PIN,
]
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
foreach ($v in 'TF_VAR_broker_image', 'TF_VAR_killswitch_image', 'TF_VAR_job_image') { Write-Output ("ENV $v=" + [Environment]::GetEnvironmentVariable($v)) }
"""

# A stand-in gcloud (found on PATH as gcloud.ps1): logs each call, answers per service, fails or prints nothing on request.
FAKE_GCLOUD = """
Add-Content -LiteralPath $env:STUB_LOG -Value "$args"
$a = "$args"
if ($env:STUB_FAIL -and $a -match $env:STUB_FAIL) { exit 3 }
if ($env:STUB_EMPTY -and $a -match $env:STUB_EMPTY) { exit 0 }
if ($a -match 'fleet-broker') { 'b@sha256:1' } elseif ($a -match 'fleet-killswitch') { 'k@sha256:2' } else { 'j@sha256:3' }
exit 0
"""
IMAGE_VARS = ("TF_VAR_broker_image", "TF_VAR_killswitch_image", "TF_VAR_job_image")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir()
    for name in ("tf-fleet.ps1", "tf-wrapper.ps1", "live-images.ps1"):
        shutil.copy(SCRIPT.with_name(name), tmp_path / "scripts" / name)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "gcloud.ps1").write_text(FAKE_GCLOUD, encoding="utf-8")
    (tmp_path / "scripts" / "with-secrets.ps1").write_text(FAKE_WITH_SECRETS, encoding="utf-8")
    stack = tmp_path / "infra" / "gcp" / "fleet"
    stack.mkdir(parents=True)
    (stack / "main.tf").write_text("", encoding="utf-8")
    return tmp_path


def run(
    repo: Path, *args: str, cwd: Path | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    # Image variables start unset (a developer's shell may hold some); tests add what they need through `env`.
    base = {k: v for k, v in os.environ.items() if k not in IMAGE_VARS}
    base["PATH"] = str(repo / "bin") + os.pathsep + base["PATH"]
    base["STUB_LOG"] = str(repo / "gcloud.log")
    return subprocess.run(
        [PWSH, "-NoProfile", "-File", str(repo / "scripts" / "tf-fleet.ps1"), *args],
        check=False,  # the tests assert on the exit code
        cwd=cwd or repo,
        env={**base, **(env or {})},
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


def given_images() -> dict[str, str]:
    return {v: f"given-{v}@sha256:9" for v in IMAGE_VARS}


def gcloud_calls(repo: Path) -> list[str]:
    log = repo / "gcloud.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_plan_gets_the_live_flags_and_all_five_secrets(repo: Path) -> None:
    r = run(repo, "plan", "-out=tfplan", env=given_images())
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


def refused_apply(r: subprocess.CompletedProcess[str]) -> None:
    # An apply that plans afresh with only the live flags would plan a teardown of the broker, kill switch and job
    # (their image variables default to null): only a saved plan is applied.
    assert r.returncode != 0
    assert "ARG terraform" not in r.stdout  # terraform never started
    assert "plan-out=tfplan" in flat(r.stderr)
    assert "applytfplan" in flat(r.stderr)


def test_apply_of_a_missing_plan_file_is_refused(repo: Path) -> None:
    refused_apply(run(repo, "apply", "tfplan"))


def test_an_emergency_registry_version_overrides_the_pin(repo: Path) -> None:
    # ADR 0045: revoking before the pin's PR lands. Terraform takes the last -var for a name, so the operator's own
    # value must come after the wrapper's.
    urgent = "worker_registry_version=999999"
    r = run(repo, "plan", "-out=tfplan", "-var", urgent, env=given_images())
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


def test_apply_with_a_var_value_is_refused(repo: Path) -> None:
    refused_apply(run(repo, "apply", "-var", "s3_mode=false"))


def test_a_flag_value_that_names_a_file_is_not_a_saved_plan(repo: Path) -> None:
    (repo / "infra" / "gcp" / "fleet" / "tfplan").write_text("", encoding="utf-8")
    refused_apply(run(repo, "apply", "-target", "tfplan"))


def test_plan_out_with_a_space_passes_through(repo: Path) -> None:
    # `-out` would bind to PowerShell's -OutVariable/-OutBuffer if the script declared parameters.
    r = run(repo, "plan", "-out", "tfplan", env=given_images())
    assert r.returncode == 0, r.stderr
    assert terraform_args(r.stdout)[1:] == ["plan", *LIVE, "-out", "tfplan"]


@pytest.mark.parametrize("flag", ["-auto-approve", "-auto-approve=true", "--auto-approve"])
def test_destroy_auto_approve_is_refused(repo: Path, flag: str) -> None:
    r = run(repo, "destroy", flag)
    assert r.returncode != 0
    assert "ARG terraform" not in r.stdout


def test_apply_without_a_plan_file_is_refused(repo: Path) -> None:
    refused_apply(run(repo, "apply"))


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


# ---------------------------------------------------------------- live image digests on every plan (Q16, ADR 0058)


def flat(text: str) -> str:
    # Console error output is wrapped and coloured; compare without either. pwsh's error view starts each
    # wrapped line with a "|" border (only visible where the console is narrow, e.g. Linux CI): drop it too.
    if not text:
        return text
    plain = re.sub(chr(27) + r"\[[0-9;]*m", "", text)
    return re.sub(r"\s+", "", re.sub(r"\n[ \t]*\|", "\n", plain))


def test_flat_joins_a_message_that_powershell_wrapped_with_its_border() -> None:
    # Linux CI's pwsh wraps errors at the console width and starts each continued line with "     | ".
    esc = chr(27)
    wrapped = (
        f"{esc}[31;1mException: {esc}[0m/tmp/x/live-images.ps1:59\n"
        f"{esc}[31;1m{esc}[36;1mLine |\n"
        f"{esc}[36;1m     | {esc}[31;1mcould not read the live killswitch image (gcloud exit 3); refusing to\n"
        f"{esc}[36;1m     | {esc}[31;1mplan, because an empty image variable plans a destroy\n"
    )
    assert "refusingtoplan" in flat(wrapped)


def envs(out: str) -> dict[str, str]:
    return {
        k: v
        for k, v in (line[4:].split("=", 1) for line in out.splitlines() if line.startswith("ENV "))
    }


def test_plan_reads_the_three_live_digests_itself(repo: Path) -> None:
    r = run(repo, "plan", "-out=tfplan")
    assert r.returncode == 0, r.stderr
    assert envs(r.stdout) == {
        "TF_VAR_broker_image": "b@sha256:1",
        "TF_VAR_killswitch_image": "k@sha256:2",
        "TF_VAR_job_image": "j@sha256:3",
    }
    assert len(gcloud_calls(repo)) == 3


@pytest.mark.parametrize("which", ["fleet-broker", "fleet-killswitch", "fleet-job"])
def test_plan_refuses_when_a_digest_cannot_be_read(repo: Path, which: str) -> None:
    r = run(repo, "plan", "-out=tfplan", env={"STUB_FAIL": which})
    assert r.returncode != 0
    assert "refusingtoplan" in flat(r.stderr)
    assert "NAMES" not in r.stdout  # terraform never started


@pytest.mark.parametrize("which", ["fleet-broker", "fleet-killswitch", "fleet-job"])
def test_plan_refuses_when_a_digest_is_empty(repo: Path, which: str) -> None:
    r = run(repo, "plan", "-out=tfplan", env={"STUB_EMPTY": which})
    assert r.returncode != 0
    assert "isempty" in flat(r.stderr)
    assert "NAMES" not in r.stdout


def test_explicit_image_env_vars_are_respected_and_not_read(repo: Path) -> None:
    r = run(repo, "plan", "-out=tfplan", env={**given_images(), "STUB_FAIL": "."})
    assert r.returncode == 0, r.stderr
    assert envs(r.stdout) == given_images()
    assert gcloud_calls(repo) == []


def test_only_the_missing_image_is_read(repo: Path) -> None:
    given = given_images()
    del given["TF_VAR_job_image"]
    r = run(repo, "plan", "-out=tfplan", env=given)
    assert r.returncode == 0, r.stderr
    assert envs(r.stdout)["TF_VAR_job_image"] == "j@sha256:3"
    assert envs(r.stdout)["TF_VAR_broker_image"] == given["TF_VAR_broker_image"]
    assert len(gcloud_calls(repo)) == 1


def test_a_var_argument_counts_as_choosing_that_image(repo: Path) -> None:
    given = given_images()
    del given["TF_VAR_broker_image"]
    r = run(repo, "plan", "-out=tfplan", "-var", "broker_image=x@sha256:7", env=given)
    assert r.returncode == 0, r.stderr
    assert gcloud_calls(repo) == []


def test_apply_of_a_saved_plan_reads_no_digest(repo: Path) -> None:
    (repo / "infra" / "gcp" / "fleet" / "tfplan").write_text("", encoding="utf-8")
    r = run(repo, "apply", "tfplan", env={"STUB_FAIL": "."})
    assert r.returncode == 0, r.stderr
    assert gcloud_calls(repo) == []


def regions(repo: Path) -> dict[str, str]:
    # Which --region each gcloud read used, per service (the job lives in coalesce(var.job_region, var.region)).
    out = {}
    for call in gcloud_calls(repo):
        m = re.search(r"fleet-(broker|killswitch|job) .*--region (\S+)", call)
        assert m, call
        out[m.group(1)] = m.group(2)
    return out


def test_the_reads_default_to_us_central1(repo: Path) -> None:
    r = run(repo, "plan", "-out=tfplan", env={"TF_VAR_region": "", "TF_VAR_job_region": ""})
    assert r.returncode == 0, r.stderr
    assert regions(repo) == dict.fromkeys(("broker", "killswitch", "job"), "us-central1")


def test_the_services_read_tf_var_region_and_the_job_follows_it(repo: Path) -> None:
    r = run(
        repo, "plan", "-out=tfplan", env={"TF_VAR_region": "europe-west1", "TF_VAR_job_region": ""}
    )
    assert r.returncode == 0, r.stderr
    assert regions(repo) == dict.fromkeys(("broker", "killswitch", "job"), "europe-west1")


def test_the_job_read_prefers_tf_var_job_region(repo: Path) -> None:
    r = run(
        repo,
        "plan",
        "-out=tfplan",
        env={"TF_VAR_region": "europe-west1", "TF_VAR_job_region": "us-east4"},
    )
    assert r.returncode == 0, r.stderr
    assert regions(repo) == {
        "broker": "europe-west1",
        "killswitch": "europe-west1",
        "job": "us-east4",
    }


def test_a_region_var_argument_wins_over_the_environment(repo: Path) -> None:
    r = run(
        repo,
        "plan", "-out=tfplan", "-var", "region=asia-east1", "-var", "job_region=us-west1",
        env={"TF_VAR_region": "europe-west1", "TF_VAR_job_region": "us-east4"},
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert regions(repo) == {"broker": "asia-east1", "killswitch": "asia-east1", "job": "us-west1"}


def test_a_region_flag_in_the_live_vars_is_used(repo: Path) -> None:
    script = repo / "scripts" / "tf-fleet.ps1"
    text = script.read_text(encoding="utf-8")
    script.write_text(
        text.replace(
            "'grafana_export=true',", "'grafana_export=true', 'region=southamerica-east1',", 1
        ),
        encoding="utf-8",
    )
    r = run(
        repo, "plan", "-out=tfplan", env={"TF_VAR_region": "europe-west1", "TF_VAR_job_region": ""}
    )
    assert r.returncode == 0, r.stderr
    assert set(regions(repo).values()) == {"southamerica-east1"}


def test_registry_script_takes_its_regions_from_the_helper() -> None:
    text = (ROOT / "scripts" / "registry.ps1").read_text(encoding="utf-8")
    assert "us-central1" not in text
    assert "Get-LiveRegion" in text


def test_the_digest_reads_exist_once_in_the_helper() -> None:
    scripts = ROOT / "scripts"
    for name in ("tf-fleet.ps1", "registry.ps1", "registry-lib.ps1"):
        text = (scripts / name).read_text(encoding="utf-8")
        assert "image)" not in text, name  # the image reads live in live-images.ps1 only
    assert "live-images.ps1" in (scripts / "tf-fleet.ps1").read_text(encoding="utf-8")
    assert "live-images.ps1" in (scripts / "registry.ps1").read_text(encoding="utf-8")


def test_the_job_is_deletion_protected() -> None:
    job = (ROOT / "infra" / "gcp" / "fleet" / "job.tf").read_text(encoding="utf-8")
    assert re.search(r"(?m)^\s*deletion_protection\s*=\s*true", job)


def test_apply_refuses_a_plan_file_older_than_30_minutes(repo: Path) -> None:
    plan = repo / "infra" / "gcp" / "fleet" / "tfplan"
    plan.write_text("", encoding="utf-8")
    old = plan.stat().st_mtime - 31 * 60
    os.utime(plan, (old, old))
    r = run(repo, "apply", "tfplan")
    assert r.returncode != 0
    assert "ARG terraform" not in r.stdout
    assert "plan again" in flat(r.stderr).replace("planagain", "plan again") or "planagain" in flat(
        r.stderr
    )


def test_apply_prints_the_age_of_a_fresh_plan_file(repo: Path) -> None:
    (repo / "infra" / "gcp" / "fleet" / "tfplan").write_text("", encoding="utf-8")
    r = run(repo, "apply", "tfplan")
    assert r.returncode == 0, r.stderr
    assert "minute" in r.stdout
