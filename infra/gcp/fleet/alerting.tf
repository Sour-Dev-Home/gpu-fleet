# Alerts that reach the maintainer (ADR 0061, Q17). Same email channel as the 4xx and kill-switch alerts
# (monitoring.tf), whose address comes from TF_VAR_alert_email and is never committed.
# Cost (ADR 0061, pricing page read 2026-12-03): about $0.35 per condition per month plus points returned; the
# 6 alert conditions in this stack (5 here) come to roughly $2.25 a month, and the uptime check is inside the free 1M executions.
#
# UPTIME CHECK: authenticated (OIDC token of Google's monitoring service agent, which is granted run.invoker on the
# broker below) and accepts only 2xx. /health always answers 204 (broker app.py), so ANY non-2xx is real: an outage,
# or the agent's own invoker binding removed. Because the check signs as the agent, removing allUsers (kill switch or
# by hand) does NOT fail it. The switch has its own emails (budget, IAM change); the IAM-change alert filters on the
# switch's own account (monitoring.tf; filter unverified until drilled), so a removal by hand sends no email at all
# (runbook, "Uptime drill").

locals {
  # The Monitoring service agent, the identity an OIDC_TOKEN uptime check signs as. It is the same agent that
  # killswitch.tf already uses (gcp-sa-monitoring-notification; the name is historical). Source: Tenable advisory
  # TRA-2026-05 (read 2026-12-03) names it as the uptime-check identity; Google's uptime-check page says only "an
  # identity token is generated for the monitoring service agent". [NEEDS VERIFICATION] on the first apply: if the
  # check reports 401/403, read the caller from the broker's request log and correct it here.
  uptime_agent = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-monitoring-notification.iam.gserviceaccount.com"
}

# IAM widening (ADR 0061 trade-offs): Google's monitoring agent in this project may invoke the broker, so that the
# uptime check can pass without allUsers. The broker still checks its bearer token on every route but /health.
resource "google_cloud_run_v2_service_iam_member" "uptime_invokes_broker" {
  count = var.broker_image == null ? 0 : 1

  name     = google_cloud_run_v2_service.broker[0].name
  location = google_cloud_run_v2_service.broker[0].location
  role     = "roles/run.invoker"
  member   = local.uptime_agent

  # The agent exists only once the project has a notification channel (see killswitch.tf), so a fresh project's
  # first apply must create that channel before this grant.
  depends_on = [google_monitoring_notification_channel.flood]
}

resource "google_monitoring_uptime_check_config" "broker_health" {
  count = var.broker_image == null ? 0 : 1

  display_name = "fleet-broker /health"
  timeout      = "10s"
  period       = "300s"
  checker_type = "STATIC_IP_CHECKERS"
  # This check was made in the console on 2026-12-04 and imported into this resource the same day (ADR 0061), so its
  # settings match what the console stores. Log each failed probe (status, latency) to Cloud Logging, as the console
  # check did: the first place to look when broker_down fires.
  log_check_failures = true

  http_check {
    path    = "/health"
    port    = 443
    use_ssl = true
    # Google allows certificate validation only on uptime_url checks (400 on a Cloud Run check). The request is
    # still TLS, authenticated with the service agent's OIDC token, but the prober does not verify the certificate:
    # accepted because the target is Google's own *.run.app front end and the token is short-lived and service-scoped.
    validate_ssl   = false
    request_method = "GET"

    accepted_response_status_codes {
      status_class = "STATUS_CLASS_2XX"
    }

    service_agent_authentication {
      type = "OIDC_TOKEN"
    }
  }

  # A Cloud Run resource, not a URL: Google allows service-agent (OIDC) auth only on Cloud Run checks and answers
  # "not supported for arbitrary URLs" (400) for uptime_url. The labels are exactly what the console stores (read
  # back with `gcloud monitoring uptime list-configs`, 2026-12-04); labels force a replacement, so keep all five.
  monitored_resource {
    type = "cloud_run_revision"
    labels = {
      project_id         = var.project_id
      service_name       = google_cloud_run_v2_service.broker[0].name
      location           = google_cloud_run_v2_service.broker[0].location
      revision_name      = ""
      configuration_name = ""
    }
  }

  depends_on = [google_project_service.api, google_cloud_run_v2_service_iam_member.uptime_invokes_broker]
}

resource "google_monitoring_alert_policy" "broker_down" {
  count = var.broker_image == null ? 0 : 1

  display_name = "fleet-broker: /health not answering"
  combiner     = "OR"

  conditions {
    display_name = "uptime check failing for 10 minutes"

    condition_threshold {
      # Google requires a resource.type here; a Cloud Run check's series carry cloud_run_revision (read live).
      filter          = "resource.type = \"cloud_run_revision\" AND metric.type = \"monitoring.googleapis.com/uptime_check/check_passed\" AND metric.labels.check_id = \"${google_monitoring_uptime_check_config.broker_health[0].uptime_check_id}\""
      comparison      = "COMPARISON_GT"
      threshold_value = 1 # failed checks counted across the check's regions
      duration        = "600s"

      aggregations {
        alignment_period     = "600s" # longer than the 300s check period (Google's recipe), so a window always has a result
        per_series_aligner   = "ALIGN_NEXT_OLDER"
        cross_series_reducer = "REDUCE_COUNT_FALSE"
        group_by_fields      = ["metric.labels.check_id"] # one series per check (all regions)
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.email.id]

  documentation {
    content   = "The broker's /health has not answered 2xx for 10 minutes (timeout, 5xx, or a 403 meaning public access or the monitoring agent's invoker binding was removed). The kill switch alone does not trigger this; it has its own emails. See docs/runbook.md, Alerts and who gets them. First: gcloud run services describe fleet-broker, then the Cloud Run logs."
    mime_type = "text/markdown"
  }

  depends_on = [google_project_service.api]
}

resource "google_monitoring_alert_policy" "broker_5xx" {
  count = var.broker_image == null ? 0 : 1

  display_name = "fleet-broker: 5xx responses"
  combiner     = "OR"

  conditions {
    display_name = "more than 5 5xx responses in 5 minutes"

    condition_threshold {
      # 503 for a busy database is counted by the broker too (ADR 0026); here every 5xx counts, all instances together.
      filter          = "resource.type = \"cloud_run_revision\" AND resource.labels.service_name = \"fleet-broker\" AND metric.type = \"run.googleapis.com/request_count\" AND metric.labels.response_code_class = \"5xx\""
      comparison      = "COMPARISON_GT"
      threshold_value = 5 # errors per 5-minute window: more than a stray one. A rate (ALIGN_RATE) of 0.1/s never fired on a quiet service.
      duration        = "0s"

      aggregations {
        alignment_period     = "300s"
        per_series_aligner   = "ALIGN_DELTA"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.email.id]

  documentation {
    content   = "fleet-broker is answering 5xx. First: Cloud Run logs for the broker (severity ERROR), then Cloud SQL health (the two alerts next to this one). See docs/runbook.md, Alerts and who gets them."
    mime_type = "text/markdown"
  }

  depends_on = [google_project_service.api]
}

resource "google_monitoring_alert_policy" "cloudsql_down" {
  display_name = "fleet Cloud SQL: instance down"
  combiner     = "OR"

  conditions {
    display_name = "database/up is 0 for 5 minutes"

    condition_threshold {
      filter          = "resource.type = \"cloudsql_database\" AND resource.labels.database_id = \"${var.project_id}:fleet\" AND metric.type = \"cloudsql.googleapis.com/database/up\""
      comparison      = "COMPARISON_LT"
      threshold_value = 1
      duration        = "300s"

      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_MEAN"
      }

      trigger {
        count = 1
      }
    }
  }

  # A stopped or deleted instance may stop reporting rather than report 0: silence is an outage too.
  conditions {
    display_name = "database/up missing for 10 minutes"

    condition_absent {
      filter   = "resource.type = \"cloudsql_database\" AND resource.labels.database_id = \"${var.project_id}:fleet\" AND metric.type = \"cloudsql.googleapis.com/database/up\""
      duration = "600s"

      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_MEAN"
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.email.id]

  documentation {
    content   = "The Cloud SQL instance reports not up for 5 minutes. First: the instance's page in the console (maintenance? restart?). The broker will answer 5xx meanwhile. See docs/runbook.md, Alerts and who gets them."
    mime_type = "text/markdown"
  }

  depends_on = [google_project_service.api]
}

resource "google_monitoring_alert_policy" "cloudsql_cpu" {
  count = var.enable_cloudsql_cpu_alert ? 1 : 0

  display_name = "fleet Cloud SQL: high CPU"
  combiner     = "OR"

  conditions {
    display_name = "CPU above 80% for 15 minutes"

    condition_threshold {
      filter          = "resource.type = \"cloudsql_database\" AND resource.labels.database_id = \"${var.project_id}:fleet\" AND metric.type = \"cloudsql.googleapis.com/database/cpu/utilization\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0.8
      duration        = "900s"

      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_MEAN"
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.email.id]

  documentation {
    content   = "Cloud SQL CPU above 80% for 15 minutes: a shared-core instance is small. First: what is polling hard (workers with a wrong token, a batch with many shots)? See docs/runbook.md, Alerts and who gets them."
    mime_type = "text/markdown"
  }

  depends_on = [google_project_service.api]
}
