"""Text checks on the fleet-job Cloud Run job (job.tf, ADR 0033): three exits, no retries, one task, an identity that
reads only its own token, and a GPU that stays off until quota exists. No cloud call."""

import re

from test_gcp_stack import all_code, block


def job() -> str:
    return block("job.tf", 'resource "google_cloud_run_v2_job" "worker"')


def default(variable: str) -> str:
    v = block("variables.tf", f'variable "{variable}"')
    return re.search(r'default\s*=\s*"?([^"\n]*)"?', v).group(1).strip()


def seconds(duration: str) -> int:
    n, unit = re.fullmatch(r"(\d+)([smh])", duration).groups()
    return int(n) * {"s": 1, "m": 60, "h": 3600}[unit]


def test_every_task_has_three_exits():
    j = job()
    assert re.search(r'timeout\s*=\s*"\$\{local\.job_timeout_s\}s"', j)
    timeout = re.search(r"job_timeout_s\s*=\s*(\d+)", block("job.tf", "locals {")).group(1)
    assert int(timeout) == 3600
    assert re.search(r'name\s*=\s*"FLEET_IDLE_EXIT"\s*value\s*=\s*var\.job_idle_exit', j)
    assert re.search(
        r'name\s*=\s*"FLEET_STOP_CLAIMING_AFTER"\s*value\s*=\s*var\.job_stop_claiming_after', j
    )
    assert default("job_idle_exit") == "2m"
    # Stopping claims must leave time to finish the job in hand before the hard timeout.
    assert seconds(default("job_stop_claiming_after")) < int(timeout)


def test_one_task_at_a_time_and_no_cloud_run_retries():
    j = job()
    assert re.search(r"task_count\s*=\s*1\b", j)
    assert re.search(r"parallelism\s*=\s*1\b", j)
    assert re.search(r"max_retries\s*=\s*0\b", j)


def test_the_job_identity_reads_only_its_own_token():
    text = all_code()
    uses = re.findall(r"google_service_account\.job\.\w+", text)
    assert uses  # the account exists and is used
    # Exactly two places: the job runs as it, and the one secret grant names it. No project roles.
    assert len(uses) == 2
    grant = block("job.tf", 'resource "google_secret_manager_secret_iam_member" "job_reads_token"')
    assert "google_secret_manager_secret.job_token.secret_id" in grant
    assert 'role      = "roles/secretmanager.secretAccessor"' in grant
    assert re.search(r"service_account\s*=\s*google_service_account\.job\.email", job())


def test_the_token_value_is_never_in_terraform():
    assert 'resource "google_secret_manager_secret_version" "job_token"' not in all_code()
    j = job()
    assert re.search(
        r'name = "FLEET_WORKER_TOKEN"\s*value_source \{\s*secret_key_ref \{\s*'
        r"secret\s*=\s*google_secret_manager_secret\.job_token\.secret_id",
        j,
    )


def test_the_gpu_is_off_by_default_and_needs_the_flag():
    assert default("job_gpu") == "false"
    j = job()
    assert re.search(r'dynamic "node_selector" \{\s*for_each = var\.job_gpu \? \[1\] : \[\]', j)
    assert "gpu_zonal_redundancy_disabled = var.job_gpu ? true : null" in j  # Q111
    limits = re.search(
        r"job_limits = var\.job_gpu \? \{([^}]*)\} : \{([^}]*)\}", block("job.tf", "locals {")
    )
    gpu, cpu = limits.groups()
    assert re.search(r'"nvidia\.com/gpu"\s*=\s*"1"', gpu)
    assert "nvidia" not in cpu


def test_the_job_exists_only_with_an_image_a_broker_and_s3_mode():
    local = block("job.tf", "locals {")
    assert "job_enabled = var.job_image != null && var.broker_image != null && var.s3_mode" in local
    assert re.search(r"count\s*=\s*local\.job_enabled \? 1 : 0", job())
    image = block("variables.tf", 'variable "job_image"')
    assert "@sha256:[0-9a-f]{64}" in image and "validation" in image


def test_results_host_comes_from_the_aws_state():
    j = job()
    assert (
        'value = "${data.terraform_remote_state.aws[0].outputs.results_bucket}.s3.amazonaws.com"'
        in j
    )


def test_the_job_runs_the_echo_runner_until_round_2():
    assert re.search(r'name\s*=\s*"FLEET_RUNNER"\s*value\s*=\s*local\.job_runner\b', job())
    assert re.search(r'job_runner\s*=\s*"echo"', block("job.tf", "locals {"))


def test_plan_refuses_a_gpu_for_echo_and_a_late_stop_claiming():
    # Variables a reviewer might set by hand: the plan fails instead of paying for an idle L4 or a useless exit.
    j = job()
    assert 'condition     = !var.job_gpu || local.job_runner != "echo"' in j
    assert "condition     = local.job_stop_claiming_s < local.job_timeout_s" in j
    local = block("job.tf", "locals {")
    assert "var.job_stop_claiming_after" in local.split("job_stop_claiming_s", 1)[1]
