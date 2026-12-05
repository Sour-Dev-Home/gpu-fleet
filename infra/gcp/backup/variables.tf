# No terraform.tfvars: the project ID and the bucket name stay out of git. Both come from the vault:
#   ./scripts/with-secrets.ps1 -Names TF_VAR_project_id,TF_VAR_backup_bucket_name,TF_VAR_maintainer_member -- terraform plan

variable "project_id" {
  description = "The Google Cloud project. From TF_VAR_project_id; never committed."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a Google Cloud project ID (6-30 lowercase letters, digits, hyphens)."
  }
}

variable "bucket_name" {
  description = "The private backup bucket's name (globally unique; pick a random suffix). From TF_VAR_backup_bucket_name; never committed."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9._-]{4,61}[a-z0-9]$", var.bucket_name))
    error_message = "bucket_name must be a valid bucket name (6-63 characters: lowercase letters, digits, - _ .)."
  }
}

variable "region" {
  description = "A single region: the data is a few hundred MB, so multi-region would cost more for nothing."
  type        = string
  default     = "us-central1"
}

variable "noncurrent_days" {
  description = "How long an overwritten or deleted object's older version is kept before it is removed."
  type        = number
  default     = 30
}

variable "maintainer_member" {
  description = "The maintainer's own Google identity, 'user:<address>', allowed to impersonate the writer service account. From TF_VAR_maintainer_member (the vault); never committed."
  type        = string

  validation {
    condition     = can(regex("^user:[^@[:space:]:]+@[^@[:space:]:]+$", var.maintainer_member))
    error_message = "maintainer_member must be user:<the maintainer's Google account address>."
  }
}
