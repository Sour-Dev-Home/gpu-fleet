"""Text checks that alerts reach the maintainer (ADR 0061). No cloud call."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_flood_alert_stack import res
from test_gcp_stack import ROOT, all_code, block, code

ALERTS = (ROOT / "observability" / "grafana" / "alerts.yaml").read_text(encoding="utf-8")
EMAIL = "google_monitoring_notification_channel.email.id"


EMAIL_FILE = ROOT / "observability" / "grafana" / "alerts-email.yaml"
DUMMY_ENV = {
    "FLEET_ADMIN_TOKEN": "x",
    "FLEET_WORKER_TOKEN": "x",
    "FLEET_DB_PASSWORD": "x",
}


def compose_config(*files, **extra_env):
    """`docker compose config` as JSON, with dummy secrets; skips where Docker is not installed."""
    if shutil.which("docker") is None:
        pytest.skip("docker not installed")
    env = {k: v for k, v in os.environ.items() if k != "FLEET_ALERT_EMAIL"}
    env.update(DUMMY_ENV, **extra_env)
    args = ["docker", "compose"]
    for f in files:
        args += ["-f", f]
    out = subprocess.run(
        args + ["config", "--format", "json"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr[-300:]
    return json.loads(out.stdout)


def mounts(cfg):
    return [v["target"] for v in cfg["services"]["lgtm"].get("volumes", [])]


def test_contact_point_and_policy_live_in_their_own_file_with_the_address_from_the_environment():
    email = EMAIL_FILE.read_text(encoding="utf-8")
    assert re.search(r"(?m)^contactPoints:", email) and re.search(r"(?m)^policies:", email)
    assert "type: email" in email and "${FLEET_ALERT_EMAIL}" in email
    name = re.search(r"(?m)^\s+name: (\S+)$", email.split("contactPoints:")[1]).group(1)
    assert f"receiver: {name}" in email.split("policies:")[1]
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", email)
    # the default stack must not carry them: an email contact point with no address stops Grafana starting
    assert "contactPoints:" not in ALERTS and "policies:" not in ALERTS


def test_default_obs_stack_mounts_no_email_contact_point():
    cfg = compose_config("compose.yaml", "compose.obs.yaml")
    assert not any("alerting/fleet-email" in t for t in mounts(cfg))
    assert "FLEET_ALERT_EMAIL" not in cfg["services"]["lgtm"].get("environment", {})


def test_email_override_mounts_the_contact_point_and_passes_the_address():
    cfg = compose_config(
        "compose.yaml",
        "compose.obs.yaml",
        "compose.obs.email.yaml",
        FLEET_ALERT_EMAIL="a@example.test",
    )
    assert any("alerting/fleet-email" in t for t in mounts(cfg))
    assert cfg["services"]["lgtm"]["environment"]["FLEET_ALERT_EMAIL"] == "a@example.test"


def test_email_override_refuses_an_empty_address():
    cfg = None
    if shutil.which("docker") is None:
        pytest.skip("docker not installed")
    env = {k: v for k, v in os.environ.items() if k != "FLEET_ALERT_EMAIL"} | DUMMY_ENV
    out = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "compose.yaml",
            "-f",
            "compose.obs.yaml",
            "-f",
            "compose.obs.email.yaml",
            "config",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode != 0 and "FLEET_ALERT_EMAIL" in out.stderr, cfg


def test_every_new_gcp_alert_goes_to_the_email_channel():
    for kind, name in [
        ("google_monitoring_alert_policy", "broker_5xx"),
        ("google_monitoring_alert_policy", "broker_down"),
        ("google_monitoring_alert_policy", "cloudsql_down"),
        ("google_monitoring_alert_policy", "cloudsql_cpu"),
    ]:
        assert EMAIL in res("alerting.tf", kind, name), name


def test_5xx_alert_counts_5xx_responses_of_the_broker():
    text = res("alerting.tf", "google_monitoring_alert_policy", "broker_5xx")
    assert 'response_code_class = \\"5xx\\"' in text
    assert "fleet-broker" in text


def test_cloud_sql_alerts_use_the_up_and_cpu_metrics():
    assert "cloudsql.googleapis.com/database/up" in res(
        "alerting.tf", "google_monitoring_alert_policy", "cloudsql_down"
    )
    assert "cloudsql.googleapis.com/database/cpu/utilization" in res(
        "alerting.tf", "google_monitoring_alert_policy", "cloudsql_cpu"
    )


def test_no_email_address_is_committed_in_the_stack():
    assert not re.search(r"[\w.+-]+@(?!\w+\.iam)[\w-]+\.(com|org|net|dev)", all_code())


def test_runbook_and_adr_exist_and_the_index_lists_it():
    assert "## Alerts and who gets them" in (ROOT / "docs" / "runbook.md").read_text(
        encoding="utf-8"
    )
    adr = Path(ROOT / "docs" / "adr" / "0061-alerts-reach-the-maintainer.md").read_text(
        encoding="utf-8"
    )
    assert "**Status:** Accepted" in adr and "Trade-offs" in adr
    assert "0061-alerts-reach-the-maintainer.md" in (ROOT / "docs" / "adr" / "README.md").read_text(
        encoding="utf-8"
    )


def test_uptime_check_is_authenticated_and_accepts_only_2xx():
    check = res("alerting.tf", "google_monitoring_uptime_check_config", "broker_health")
    assert "status_value" not in check and "403" not in check
    assert 'type = "OIDC_TOKEN"' in check and "service_agent_authentication" in check
    grant = res("alerting.tf", "google_cloud_run_v2_service_iam_member", "uptime_invokes_broker")
    assert "roles/run.invoker" in grant and "local.uptime_agent" in grant
    # The Monitoring service agent that signs uptime-check tokens (the same one killswitch.tf uses).
    assert "@gcp-sa-monitoring-notification.iam.gserviceaccount.com" in code("alerting.tf")
    assert "@gcp-sa-monitoring.iam" not in code("alerting.tf")
    assert "count = var.broker_image == null" in grant


def test_uptime_check_targets_the_cloud_run_service_not_a_url():
    # Google refuses service-agent auth on uptime_url ("not supported for arbitrary URLs", 400, 2026-12-04). The
    # shape below is what the console stored for a Cloud Run check (read back with gcloud): all five labels, two empty.
    check = re.sub(
        r"\s+", " ", res("alerting.tf", "google_monitoring_uptime_check_config", "broker_health")
    )
    assert 'type = "cloud_run_revision"' in check and "uptime_url" not in check
    for label in ("project_id", "service_name", "location", "revision_name", "configuration_name"):
        assert f"{label} =" in check, label
    assert 'path = "/health"' in check and 'checker_type = "STATIC_IP_CHECKERS"' in check
    assert "log_check_failures = true" in check
    # Google allows validate_ssl only on uptime_url checks ("currently only allowed on uptime_url checks", 400 on
    # apply, 2026-12-04); the console leaves it off for Cloud Run checks. TLS still runs (use_ssl).
    assert "validate_ssl = false" in check and "use_ssl = true" in check
    down = re.sub(r"\s+", " ", res("alerting.tf", "google_monitoring_alert_policy", "broker_down"))
    assert "uptime_url" not in down and "resource.label.host" not in down
    assert 'group_by_fields = ["metric.labels.check_id"]' in down
    # Google requires a resource.type restriction in an alert filter (400 without it); the live check's series carry
    # cloud_run_revision (read from the Monitoring API, 2026-12-04).
    assert 'resource.type = \\"cloud_run_revision\\"' in down


def test_the_console_made_check_is_imported_not_duplicated():
    imports = code("imports.tf")
    assert "to = google_monitoring_uptime_check_config.broker_health[0]" in imports
    assert "uptimeCheckConfigs/fleet-broker-health-" in imports and "var.project_id" in imports


def test_uptime_alert_aligns_longer_than_the_check_period():
    text = res("alerting.tf", "google_monitoring_alert_policy", "broker_down")
    assert 'alignment_period     = "600s"' in text


def test_5xx_alert_counts_errors_in_five_minute_windows_and_is_gated_on_the_broker():
    text = res("alerting.tf", "google_monitoring_alert_policy", "broker_5xx")
    assert "ALIGN_DELTA" in text and 'alignment_period     = "300s"' in text
    assert "threshold_value = 5" in text and 'duration        = "0s"' in text
    assert "count = var.broker_image == null ? 0 : 1" in text


def test_cloudsql_down_also_fires_on_missing_data_and_only_for_the_fleet_instance():
    text = res("alerting.tf", "google_monitoring_alert_policy", "cloudsql_down")
    assert "condition_absent" in text and 'duration = "600s"' in text
    assert text.count('resource.labels.database_id = \\"${var.project_id}:fleet\\"') == 2
    assert 'name             = "fleet"' in (ROOT / "infra/gcp/fleet/cloudsql.tf").read_text(
        encoding="utf-8"
    )


def test_cloudsql_cpu_alert_has_an_off_switch_that_defaults_to_on():
    text = res("alerting.tf", "google_monitoring_alert_policy", "cloudsql_cpu")
    assert "count = var.enable_cloudsql_cpu_alert ? 1 : 0" in text
    var = block("variables.tf", 'variable "enable_cloudsql_cpu_alert"')
    assert "default     = true" in var and "billed" in var


def test_runbook_does_not_send_the_budget_kill_to_the_4xx_email():
    rb = (ROOT / "docs" / "runbook.md").read_text(encoding="utf-8")
    section = " ".join(rb.split("## Alerts and who gets them")[1].split("\n## ")[0].split())
    assert "budget email and the IAM-change email" in section
    assert "you get the 4xx and IAM-change" not in section


def test_adr_records_the_iam_widening_and_the_unverified_cost():
    adr = (ROOT / "docs" / "adr" / "0061-alerts-reach-the-maintainer.md").read_text(
        encoding="utf-8"
    )
    assert "may invoke the broker" in adr
    assert "observability-pricing-examples" in adr and "2026-12-25" in adr
    assert "enable_cloudsql_cpu_alert" in adr and "Cost UNVERIFIED" not in adr
