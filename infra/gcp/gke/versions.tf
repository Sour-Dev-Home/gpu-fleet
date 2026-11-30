terraform {
  required_version = ">= 1.11"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }

  # Its own state key (ADR 0035): this stack is destroyed after every session, and a destroy here must never be
  # able to reach the broker stack (infra/gcp/fleet). Same bucket and settings as that stack (ADR 0019).
  backend "s3" {
    bucket       = "fleet-tfstate-190d94"
    key          = "gcp/gke/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "google" {
  project = var.project_id
  region  = var.region

  default_labels = {
    project    = "gpu-fleet"
    managed-by = "terraform"
    stack      = "gcp-gke"
  }
}
