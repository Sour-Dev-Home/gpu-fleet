# The Cloud Run job backend (ADR 0033): one more worker, started by hand (`gcloud run jobs execute fleet-job`).
# It pulls from the public broker like any other worker, with its own named token (`gpujob`, clearance open),
# and exits when the queue stays empty. Exit is what ends the bill, so every task has three:
#   --idle-exit (FLEET_IDLE_EXIT), --stop-claiming-after (FLEET_STOP_CLAIMING_AFTER), and the task timeout.
# The kill switch needs nothing here: once it removes public access, the broker's front end answers 403 and the
# worker stops (Q113, worker/tests/test_killswitch_exit.py).
#
# CPU first (Q112): Google refused the L4 quota on 2026-11-29. job_gpu flips the task to 1 L4 once quota exists.
# Created only with an image (like the broker) and with S3 mode, which gives the results host.

locals {
  job_enabled = var.job_image != null && var.broker_image != null && var.s3_mode
  job_region  = coalesce(var.job_region, var.region)

  # The L4 minimum is 4 vCPU and 16 GiB (Cloud Run's GPU rule). The CPU-only task runs the echo runner, which
  # needs almost nothing.
  job_limits = var.job_gpu ? {
    cpu              = "4"
    memory           = "16Gi"
    "nvidia.com/gpu" = "1"
    } : {
    cpu    = "1"
    memory = "512Mi"
  }
}

# The job's identity: it reads its own token and nothing else. No project roles. Pulling the image from this
# project's registry is the Cloud Run service agent's job, not this account's.
resource "google_service_account" "job" {
  account_id   = "fleet-job"
  display_name = "Fleet Cloud Run job worker"
  description  = "Runs fleet-worker in the fleet-job Cloud Run job (ADR 0033). Reads only its own worker token."
}

# The token's value is never in Terraform (no secret in state): add a version from the vault, as in the runbook.
resource "google_secret_manager_secret" "job_token" {
  secret_id = "fleet-worker-token-gpujob"

  replication {
    auto {}
  }

  depends_on = [google_project_service.api]
}

resource "google_secret_manager_secret_iam_member" "job_reads_token" {
  secret_id = google_secret_manager_secret.job_token.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.job.email}"
}

resource "google_cloud_run_v2_job" "worker" {
  count = local.job_enabled ? 1 : 0

  name     = "fleet-job"
  location = local.job_region
  # Stateless: the queue and the results live elsewhere, so a destroy loses nothing.
  deletion_protection = false

  template {
    task_count  = 1 # Q109: one task per execution
    parallelism = 1

    template {
      service_account = google_service_account.job.email
      timeout         = "3600s" # Q109: the backstop for a worker that hangs inside a call
      max_retries     = 0       # the broker already retries a job whose lease expires

      # Q111: zonal redundancy off (cheaper, and the only quota the L4 request asked for). GPU tasks only.
      gpu_zonal_redundancy_disabled = var.job_gpu ? true : null
      dynamic "node_selector" {
        for_each = var.job_gpu ? [1] : []
        content {
          accelerator = "nvidia-l4"
        }
      }

      containers {
        name  = "worker"
        image = var.job_image

        resources {
          limits = local.job_limits
        }

        env {
          name  = "FLEET_BROKER_URL"
          value = google_cloud_run_v2_service.broker[0].uri
        }
        env {
          name = "FLEET_WORKER_TOKEN"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.job_token.secret_id
              version = "latest"
            }
          }
        }
        env {
          name  = "FLEET_RUNNER"
          value = "echo" # CPU first (Q112); the model server comes with round 2
        }
        env {
          # The worker refuses a presigned URL for any other host (SSRF guard, cli.py).
          name  = "FLEET_RESULTS_HOST"
          value = "${data.terraform_remote_state.aws[0].outputs.results_bucket}.s3.amazonaws.com"
        }
        env {
          name  = "FLEET_IDLE_EXIT"
          value = var.job_idle_exit
        }
        env {
          name  = "FLEET_STOP_CLAIMING_AFTER"
          value = var.job_stop_claiming_after
        }
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.job_reads_token]
}
