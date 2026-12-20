# No terraform.tfvars here: the project ID stays out of git and files. It comes from the environment:
#   ./scripts/with-secrets.ps1 -Names TF_VAR_project_id,TF_VAR_alert_email -- terraform plan
# (TF_VAR_project_id lives in the local vault; see infra/gcp/fleet/README.md).

variable "project_id" {
  description = "The Google Cloud project this stack builds in. From TF_VAR_project_id; never committed."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a Google Cloud project ID (6-30 lowercase letters, digits, hyphens)."
  }
}

variable "region" {
  description = "One region for everything. us-central1 is a Tier 1 region and has the Cloud Run free tier."
  type        = string
  default     = "us-central1"
}

variable "broker_image" {
  description = <<-EOT
    The broker image, pinned by digest (<registry path>@sha256:...). Null on the first apply: that makes the
    registry, the database and the secrets, and no Cloud Run service, so the image can be pushed before the
    second apply. A tag can be moved after review, a digest cannot.
  EOT
  type        = string
  default     = null
  nullable    = true

  validation {
    condition     = var.broker_image == null ? true : can(regex("@sha256:[0-9a-f]{64}$", var.broker_image))
    error_message = "broker_image must end in @sha256: followed by 64 hex digits (a digest, not a tag)."
  }
}

variable "killswitch_image" {
  description = <<-EOT
    The kill switch image, pinned by digest (<registry path>/killswitch@sha256:...). Null until it is pushed: the
    topic, the budget and the accounts exist without it, and the service and its subscription wait (like broker_image).
  EOT
  type        = string
  default     = null
  nullable    = true

  validation {
    condition     = var.killswitch_image == null ? true : can(regex("@sha256:[0-9a-f]{64}$", var.killswitch_image))
    error_message = "killswitch_image must end in @sha256: followed by 64 hex digits (a digest, not a tag)."
  }
}

variable "billing_account" {
  description = "The billing account ID (XXXXXX-XXXXXX-XXXXXX) the budget is created on. From TF_VAR_billing_account in the vault; never committed, hidden in plan output."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$", var.billing_account))
    error_message = "billing_account must look like 012345-6789AB-CDEF01."
  }
}

variable "budget_usd" {
  description = "Monthly budget in whole US dollars. At 100% of it the kill switch removes public access to the broker (ADR 0024). Normal running is about $10-11."
  type        = number
  default     = 20

  validation {
    condition     = var.budget_usd >= 1 && floor(var.budget_usd) == var.budget_usd
    error_message = "budget_usd must be a whole number of dollars, at least 1."
  }
}

variable "maintenance_utc_hour" {
  description = "Hour (UTC) of the Sunday Cloud SQL maintenance window. 9 = 04:00 US Eastern in winter, 05:00 in summer."
  type        = number
  default     = 9

  validation {
    condition     = var.maintenance_utc_hour >= 0 && var.maintenance_utc_hour <= 23 && floor(var.maintenance_utc_hour) == var.maintenance_utc_hour
    error_message = "maintenance_utc_hour must be a whole hour from 0 to 23."
  }
}

variable "max_instances" {
  description = <<-EOT
    Cloud Run's cap on instances: it bounds compute, the fleet-wide rate limit (the token buckets are per
    instance) and the database connections (instances x pool of 4 must stay under about 25; ADR 0020). It
    does not bound per-request fees. 1 for now (Q65); it rises to 3 when volunteers join (ADR 0021).
  EOT
  type        = number
  default     = 1

  validation {
    condition     = var.max_instances >= 1 && var.max_instances <= 6
    error_message = "max_instances must be 1-6: past 6 the 4-connection pools can exceed the database's limit (ADR 0020)."
  }
}

variable "alert_email" {
  description = "Where the 4xx-rate alert goes. Personal: from TF_VAR_alert_email in the vault, never committed, hidden in plan output."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alert_email))
    error_message = "alert_email must be an email address."
  }
}

variable "s3_mode" {
  description = "Presigned S3 URLs and AWS federation for the broker (ADR 0025). False removes all four S3 settings together: a rollback without a code change."
  type        = bool
  default     = true
}

variable "aws_federation_audience" {
  description = "The audience of the broker's Google ID token for AWS. Must equal federation_audience in infra/aws/fleet (a test compares the defaults). Not a secret."
  type        = string
  default     = "fleet-aws-federation"
}

variable "grafana_export" {
  description = <<-EOT
    Send the broker's metrics, logs and traces to Grafana Cloud over OTLP and schedule the once-a-minute flush
    (ADR 0027). False by default so the stack plans without the two values below. Before turning it on, add a
    version to the secret fleet-grafana-token-broker (README, Grafana Cloud export).
  EOT
  type        = bool
  default     = false
}

variable "grafana_otlp_endpoint" {
  description = "Grafana Cloud's OTLP base URL (https://.../otlp; the SDK appends /v1/metrics etc.). Identifies the account: from TF_VAR_grafana_otlp_endpoint in the vault, never committed, hidden in plan output."
  type        = string
  default     = null
  nullable    = true
  sensitive   = true

  validation {
    condition     = var.grafana_otlp_endpoint == null ? true : startswith(var.grafana_otlp_endpoint, "https://")
    error_message = "grafana_otlp_endpoint must be an https:// URL (the token would travel in cleartext otherwise)."
  }
}

variable "grafana_instance_id" {
  description = "The Grafana Cloud stack's OTLP instance ID: the basic-auth user name. From TF_VAR_grafana_instance_id in the vault, never committed, hidden in plan output."
  type        = string
  default     = null
  nullable    = true
  sensitive   = true

  validation {
    condition     = var.grafana_instance_id == null ? true : can(regex("^[0-9]+$", var.grafana_instance_id))
    error_message = "grafana_instance_id must be the numeric instance ID."
  }
}

variable "worker_token_registry" {
  description = <<-EOT
    True once the secret fleet-worker-tokens has a version (README, "Named worker tokens", ADR 0029): the broker then
    reads its worker tokens and their clearances from that registry and gets neither FLEET_WORKER_TOKEN nor
    FLEET_WORKER_CLEARANCE (setting both is a startup error). False keeps the single worker token, cleared for open
    data. A revision that references the secret before it has a version can't start.
  EOT
  type        = bool
  default     = false
}

variable "worker_registry_version" {
  description = <<-EOT
    The fleet-worker-tokens version the broker serves (ADR 0045). The live stack pins a number in
    scripts/tf-fleet.ps1, so each revision names its exact registry and a new version reaches the broker only
    through a reviewed plan, with no drift. "latest" (the default) is for a fresh clone and tests: a bare
    `terraform plan` on the live stack, without the wrapper (ADR 0032), would unpin the broker.
  EOT
  type        = string
  default     = "latest"
  validation {
    condition     = can(regex("^(latest|[1-9][0-9]*)$", var.worker_registry_version))
    error_message = "worker_registry_version must be \"latest\" or a Secret Manager version number."
  }
}

variable "worker_token_version" {
  description = <<-EOT
    The fleet-worker-token version the broker serves while worker_token_registry is false (the legacy single
    token; ADR 0126). The live stack should pin a number in scripts/tf-fleet.ps1; "latest" (the default) is for a
    fresh clone and tests.
  EOT
  type        = string
  default     = "latest"
  validation {
    condition     = can(regex("^(latest|[1-9][0-9]*)$", var.worker_token_version))
    error_message = "worker_token_version must be \"latest\" or a Secret Manager version number."
  }
}

variable "admin_token_version" {
  description = <<-EOT
    The fleet-admin-token version the broker serves (ADR 0126). The live stack should pin a number in
    scripts/tf-fleet.ps1, so a rotation is a reviewed plan: add a version, set this, plan, apply. "latest" (the
    default) is for a fresh clone and tests: a bare `terraform plan` on the live stack, without the wrapper
    (ADR 0032), would unpin the broker.
  EOT
  type        = string
  default     = "latest"
  validation {
    condition     = can(regex("^(latest|[1-9][0-9]*)$", var.admin_token_version))
    error_message = "admin_token_version must be \"latest\" or a Secret Manager version number."
  }
}

variable "grafana_token_version" {
  description = <<-EOT
    The version of the broker's Grafana token secret (grafana_token_broker) the broker serves when grafana_export
    is true (ADR 0126). The live stack should pin a number in scripts/tf-fleet.ps1 so the 90-day rotation is a
    reviewed plan. "latest" (the default) is for a fresh clone and tests.
  EOT
  type        = string
  default     = "latest"
  validation {
    condition     = can(regex("^(latest|[1-9][0-9]*)$", var.grafana_token_version))
    error_message = "grafana_token_version must be \"latest\" or a Secret Manager version number."
  }
}

variable "rotation_in_progress" {
  description = <<-EOT
    True only while rotating the broker's tokens: passes the "-previous" secrets (empty until you add a version; the
    worker one exists only while worker_token_registry is false, since registry worker tokens rotate per entry)
    to the broker as FLEET_*_TOKEN_PREVIOUS. Add a version to each first (README), or the revision can't start.
  EOT
  type        = bool
  default     = false
}

variable "job_image" {
  description = <<-EOT
    The worker image for the fleet-job Cloud Run job (job.tf, ADR 0033), pinned by digest
    (<registry path>/worker@sha256:...). Null: no job. Like broker_image, read it from the live job before an
    apply that is not about the image (README).
  EOT
  type        = string
  default     = null
  nullable    = true

  validation {
    condition     = var.job_image == null ? true : can(regex("@sha256:[0-9a-f]{64}$", var.job_image))
    error_message = "job_image must end in @sha256: followed by 64 hex digits (a digest, not a tag)."
  }
}

variable "job_gpu" {
  description = "Give each fleet-job task one NVIDIA L4 (4 vCPU, 16 GiB). Needs Cloud Run L4 quota without zonal redundancy in job_region; Google refused it on 2026-11-29 (Q112), so the job runs CPU-only until then."
  type        = bool
  default     = false
}

variable "job_region" {
  description = "Region of the fleet-job Cloud Run job. Null means var.region. Set it if GPU quota is granted in another region (the worker reaches the broker over HTTPS, so the job need not sit next to it)."
  type        = string
  default     = null
  nullable    = true
}

variable "job_idle_exit" {
  description = "FLEET_IDLE_EXIT for fleet-job: exit after this long with no lease (Q109). The first of three exits."
  type        = string
  default     = "2m"

  validation {
    condition     = can(regex("^[0-9]+[smh]$", var.job_idle_exit))
    error_message = "job_idle_exit must be a duration like 90s, 2m or 1h."
  }
}

variable "job_stop_claiming_after" {
  description = "FLEET_STOP_CLAIMING_AFTER for fleet-job: take no new lease after this much uptime (Q109). Keep it under the 1 h task timeout, so the job in hand can finish."
  type        = string
  default     = "50m"

  validation {
    condition     = can(regex("^[0-9]+[smh]$", var.job_stop_claiming_after))
    error_message = "job_stop_claiming_after must be a duration like 90s, 50m or 1h."
  }
}

variable "max_result_bytes" {
  description = <<-EOT
    The largest result /upload-url signs for (FLEET_MAX_RESULT_BYTES). 512 MiB holds a render chunk of about 10
    frames of 4K PNG (ADR 0094); a description is kilobytes. S3's single PUT caps it at 5 GiB.
  EOT
  type        = number
  default     = 536870912

  validation {
    condition     = var.max_result_bytes >= 1 && var.max_result_bytes <= 5368709120
    error_message = "max_result_bytes must be 1 to 5368709120 (S3's single-PUT ceiling)."
  }
}

variable "worker_release" {
  description = <<-EOT
    The worker release installed workers and the notebook run (ADR 0095), served by GET /worker-release as
    FLEET_WORKER_RELEASE. Copy the version and fleet-worker-app-<version>.zip's SHA-256 from the worker-v<version>
    release page. null: nothing announced, every worker keeps what it has. A rollback is an older release here.
  EOT
  type = object({
    version    = string
    app_url    = string
    app_sha256 = string
  })
  default = null

  validation {
    # can() and try() keep the null case from erroring: Terraform evaluates both sides of ||.
    condition = var.worker_release == null || (
      can(regex("^(0|[1-9][0-9]{0,3})\\.(0|[1-9][0-9]{0,3})\\.(0|[1-9][0-9]{0,3})$", var.worker_release.version)) &&
      try(var.worker_release.app_url == "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/worker-v${var.worker_release.version}/fleet-worker-app-${var.worker_release.version}.zip", false) &&
      can(regex("^[0-9a-f]{64}$", var.worker_release.app_sha256))
    )
    error_message = "worker_release needs a version like 0.0.13, app_url = this repository's release asset fleet-worker-app-<version>.zip for that version, and app_sha256 = 64 lower-case hex characters."
  }
}

variable "enable_cloudsql_cpu_alert" {
  description = "Cloud SQL high-CPU alert (ADR 0061). On by default (maintainer, 2026-12-04, Q24): alert conditions are billed per metric reference, about $0.35 a month each. Set false to drop it."
  type        = bool
  default     = true
}
