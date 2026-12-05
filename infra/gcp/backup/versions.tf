terraform {
  required_version = ">= 1.11"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }

  # Its own state, apart from gcp/fleet (ADR 0060): tearing the fleet stack down must never be able to take the backups
  # with it. Same bucket and settings as the other stacks (ADR 0019); the AWS login is needed to run it.
  backend "s3" {
    bucket       = "fleet-tfstate-190d94"
    key          = "gcp/backup/terraform.tfstate"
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
    stack      = "gcp-backup"
  }
}
