# Alerts that reach the maintainer (ADR 0061, Q17). Same email channel as the 4xx and kill-switch alerts
# (monitoring.tf), whose address comes from TF_VAR_alert_email and is never committed.
# Cost UNVERIFIED: each alert policy condition may bill (see monitoring.tf); 4 conditions here, plus the uptime check.
#
# KILL SWITCH: when it fires, public access is removed and /health answers Google's 403 (not our 204). The uptime
# check below accepts 403 as "alive", so a kill switch never pages as an outage; the switch has its own emails (4xx
# flood, IAM change). A real outage is a timeout, a 5xx, or Cloud Run not answering.

locals {
  broker_host = var.broker_image == null ? null : trimprefix(google_cloud_run_v2_service.broker[0].uri, "https://")
}

resource "google_monitoring_uptime_check_config" "broker_health" {
  count = var.broker_image == null ? 0 : 1

  display_name = "fleet-broker /health"
  timeout      = "10s"
  period       = "300s"

  http_check {
    path           = "/health"
    port           = 443
    use_ssl        = true
    validate_ssl   = true
    request_method = "GET"

    accepted_response_status_codes {
      status_class = "STATUS_CLASS_2XX"
    }
    # The kill switch removed public access: Google answers 403. Not an outage (see the header).
    accepted_response_status_codes {
      status_value = 403
    }
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project_id
      host       = local.broker_host
    }
  }

  depends_on = [google_project_service.api]
}

resource "google_monitoring_alert_policy" "broker_down" {
  count = var.broker_image == null ? 0 : 1

  display_name = "fleet-broker: /health not answering"
  combiner     = "OR"

  conditions {
    display_name = "uptime check failing for 10 minutes"

    condition_threshold {
      filter          = "metric.type = \"monitoring.googleapis.com/uptime_check/check_passed\" AND metric.labels.check_id = \"${google_monitoring_uptime_check_config.broker_health[0].uptime_check_id}\" AND resource.type = \"uptime_url\""
      comparison      = "COMPARISON_GT"
      threshold_value = 1 # failed checks counted across the check's regions
      duration        = "600s"

      aggregations {
        alignment_period     = "300s"
        per_series_aligner   = "ALIGN_NEXT_OLDER"
        cross_series_reducer = "REDUCE_COUNT_FALSE"
        group_by_fields      = ["resource.label.host"]
      }
    }
  }

  notification_channels = [google_monitoring_notification_channel.email.id]

  documentation {
    content   = "The broker's /health has not answered 2xx for 10 minutes (timeout or 5xx). A 403 does NOT trigger this: that is the kill switch, which has its own emails; see docs/runbook.md, Alerts and who gets them. First: gcloud run services describe fleet-broker, then the Cloud Run logs."
    mime_type = "text/markdown"
  }

  depends_on = [google_project_service.api]
}

resource "google_monitoring_alert_policy" "broker_5xx" {
  display_name = "fleet-broker: 5xx responses"
  combiner     = "OR"

  conditions {
    display_name = "5xx above 0.1/s for 5 minutes"

    condition_threshold {
      # 503 for a busy database is counted by the broker too (ADR 0026); here every 5xx counts, all instances together.
      filter          = "resource.type = \"cloud_run_revision\" AND resource.labels.service_name = \"fleet-broker\" AND metric.type = \"run.googleapis.com/request_count\" AND metric.labels.response_code_class = \"5xx\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0.1 # 30+ errors in 5 minutes: more than a stray one
      duration        = "300s"

      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_RATE"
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
      filter          = "resource.type = \"cloudsql_database\" AND metric.type = \"cloudsql.googleapis.com/database/up\""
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

  notification_channels = [google_monitoring_notification_channel.email.id]

  documentation {
    content   = "The Cloud SQL instance reports not up for 5 minutes. First: the instance's page in the console (maintenance? restart?). The broker will answer 5xx meanwhile. See docs/runbook.md, Alerts and who gets them."
    mime_type = "text/markdown"
  }

  depends_on = [google_project_service.api]
}

resource "google_monitoring_alert_policy" "cloudsql_cpu" {
  display_name = "fleet Cloud SQL: high CPU"
  combiner     = "OR"

  conditions {
    display_name = "CPU above 80% for 15 minutes"

    condition_threshold {
      filter          = "resource.type = \"cloudsql_database\" AND metric.type = \"cloudsql.googleapis.com/database/cpu/utilization\""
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
