terraform {
  required_version = ">= 1.11"

  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.124.0"
    }
  }

  # Its own state key (ADR 0036), in the same bucket and with the same settings as the other stacks (ADR 0019).
  # The state holds the VMs' settings and the fleet SSH key's public half; the API token is never in it.
  backend "s3" {
    bucket       = "fleet-tfstate-190d94"
    key          = "homelab/fleet/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

# API only (ADR 0036): no `ssh` block. Nothing here uploads snippets or files, so the provider never logs in to the
# Proxmox host itself; the token's role (bootstrap.sh) is all it can do.
provider "proxmox" {
  endpoint  = var.proxmox_endpoint
  api_token = var.proxmox_api_token
  insecure  = var.proxmox_insecure
  min_tls   = "1.3"
}
