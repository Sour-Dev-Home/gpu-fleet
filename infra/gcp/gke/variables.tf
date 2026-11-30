variable "project_id" {
  description = "The Google Cloud project this stack builds in. From TF_VAR_project_id; never committed."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a Google Cloud project ID (6-30 lowercase letters, digits, hyphens)."
  }
}

variable "region" {
  description = "The cluster's region: the broker's (us-central1). An Autopilot cluster is regional."
  type        = string
  default     = "us-central1"
}

variable "cluster_name" {
  description = "The Autopilot cluster's name."
  type        = string
  default     = "fleet-gke"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,38}[a-z0-9]$", var.cluster_name))
    error_message = "cluster_name: a lowercase letter, then up to 39 lowercase letters, digits or hyphens, not ending in a hyphen."
  }
}
