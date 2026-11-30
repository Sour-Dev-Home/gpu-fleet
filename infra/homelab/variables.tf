# Values that describe the maintainer's LAN (the endpoint, the addresses) come from the vault through
# scripts/tf-homelab.ps1, so the repository names no host or address.

variable "proxmox_endpoint" {
  description = "The Proxmox API URL, https://<host>:8006/. From TF_VAR_proxmox_endpoint; never committed."
  type        = string

  validation {
    condition     = can(regex("^https://[^/]+:8006/$", var.proxmox_endpoint))
    error_message = "proxmox_endpoint must be https://<host>:8006/ (HTTPS, the API port, a trailing slash)."
  }
}

variable "proxmox_api_token" {
  description = "The terraform@pve token, '<user>@<realm>!<token id>=<secret>'. From the vault; never committed."
  type        = string
  sensitive   = true

  validation {
    # Only terraform@pve's own tokens: a root token here would bypass the role bootstrap.sh grants.
    condition     = can(regex("^terraform@pve![A-Za-z0-9_-]+=[0-9a-f-]{36}$", var.proxmox_api_token))
    error_message = "proxmox_api_token must be a terraform@pve token: terraform@pve!<id>=<uuid>."
  }
}

variable "proxmox_insecure" {
  description = "Skip TLS verification of the Proxmox API (ADR 0036). False unless the maintainer decides otherwise."
  type        = bool
  default     = false
}

variable "node_name" {
  description = "The Proxmox node the VMs run on."
  type        = string
  default     = "proxmox"
}

variable "pool_id" {
  description = "The resource pool the VMs join; the token's privileges are granted on this pool (bootstrap.sh)."
  type        = string
  default     = "fleet"
}

variable "image_file_id" {
  description = "The Debian 13 genericcloud qcow2, downloaded by hand into local's Import content (ADR 0036)."
  type        = string
  default     = "local:import/debian-13-genericcloud-amd64.qcow2"
}

variable "datastore_id" {
  description = "Where the VM disks and cloud-init drives go: local-lvm, never the data pool."
  type        = string
  default     = "local-lvm"
}

variable "ipv4_addresses" {
  description = "One static address per VM in CIDR form, outside the router's DHCP range. From the vault."
  type        = list(string)

  validation {
    condition     = length(var.ipv4_addresses) == 2 && alltrue([for a in var.ipv4_addresses : can(cidrhost(a, 0))])
    error_message = "ipv4_addresses must be two addresses in CIDR form, e.g. [\"<a.b.c.d>/24\", \"<a.b.c.e>/24\"]."
  }
}

variable "ipv4_gateway" {
  description = "The LAN's gateway (the router). From the vault."
  type        = string

  validation {
    condition     = can(regex("^(\\d{1,3}\\.){3}\\d{1,3}$", var.ipv4_gateway))
    error_message = "ipv4_gateway must be an IPv4 address."
  }
}

variable "ssh_public_key" {
  description = "The fleet key's public half (ssh-ed25519 ...), read from WSL by tf-homelab.ps1."
  type        = string

  validation {
    condition     = can(regex("^ssh-ed25519 [A-Za-z0-9+/=]+( \\S+)?$", trimspace(var.ssh_public_key)))
    error_message = "ssh_public_key must be one ssh-ed25519 public key line."
  }
}
