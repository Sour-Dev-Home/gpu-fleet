"""Text checks that alerts reach the maintainer (ADR 0061). No cloud call."""

import re
from pathlib import Path

from test_flood_alert_stack import res
from test_gcp_stack import ROOT, all_code

ALERTS = (ROOT / "observability" / "grafana" / "alerts.yaml").read_text(encoding="utf-8")
EMAIL = "google_monitoring_notification_channel.email.id"


def test_grafana_file_has_a_contact_point_and_a_policy_with_the_address_from_the_environment():
    assert re.search(r"(?m)^contactPoints:", ALERTS)
    assert re.search(r"(?m)^policies:", ALERTS)
    assert "type: email" in ALERTS
    assert "${FLEET_ALERT_EMAIL}" in ALERTS
    # the policy must point at the contact point that is defined
    name = re.search(r"(?m)^\s+name: (\S+)$", ALERTS.split("contactPoints:")[1]).group(1)
    assert f"receiver: {name}" in ALERTS.split("policies:")[1]
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", ALERTS)
    assert "No contact point yet" not in ALERTS


def test_compose_passes_the_address_through_without_a_default():
    compose = (ROOT / "compose.obs.yaml").read_text(encoding="utf-8")
    assert re.search(r"FLEET_ALERT_EMAIL: \$\{FLEET_ALERT_EMAIL:-\}", compose)


def test_every_new_gcp_alert_goes_to_the_email_channel():
    for kind, name in [
        ("google_monitoring_alert_policy", "broker_5xx"),
        ("google_monitoring_alert_policy", "broker_down"),
        ("google_monitoring_alert_policy", "cloudsql_down"),
        ("google_monitoring_alert_policy", "cloudsql_cpu"),
    ]:
        assert EMAIL in res("alerting.tf", kind, name), name


def test_uptime_check_tolerates_403_so_the_kill_switch_does_not_page_as_an_outage():
    check = res("alerting.tf", "google_monitoring_uptime_check_config", "broker_health")
    assert '"/health"' in check
    assert "STATUS_CLASS_2XX" in check
    assert "status_value = 403" in check
    assert "kill switch" in res("alerting.tf", "google_monitoring_alert_policy", "broker_down")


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
    assert "**Status:** Proposed" in adr and "Trade-offs" in adr
    assert "0061-alerts-reach-the-maintainer.md" in (ROOT / "docs" / "adr" / "README.md").read_text(
        encoding="utf-8"
    )
