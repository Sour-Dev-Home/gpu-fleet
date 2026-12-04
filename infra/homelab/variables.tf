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

# --- review backups (ADR 0060): the container exists while backup_enabled is true ---

variable "backup_enabled" {
  description = <<-EOT
    Whether the review-backup container should exist. A committed default, not derived from a vault value: a plain plan
    must never see the container as unwanted and propose to destroy it. While true, backup_ipv4 and backup_allowed_source
    are required (the container's preconditions fail otherwise) and scripts/tf-homelab.ps1 reads both from the vault on
    every run. Default false: the runbook flips it to true in a one-line PR once the vault values exist and
    check-homelab-firewall.ps1 passes (its plan must show only creates). To retire the container: set false, plan, review
    the destroy.
  EOT
  type        = bool
  default     = false
}

variable "lan_cidr" {
  description = "The LAN's network in CIDR form; the backup container's firewall drops its outbound traffic to it (after DNS to the router). Null means the network of backup_ipv4."
  type        = string
  default     = null

  validation {
    # A network address, not a host inside it (a.b.c.50/24 is refused; a.b.c.0/24 is the form).
    condition     = var.lan_cidr == null || try(cidrsubnet(var.lan_cidr, 0, 0) == var.lan_cidr, false)
    error_message = "lan_cidr must be a network in CIDR form, e.g. \"<a.b.c.0>/24\", or null."
  }
}

variable "backup_ipv4" {
  description = "The backup container's static address in CIDR form, outside the router's DHCP range. From the vault; required while backup_enabled is true."
  type        = string
  default     = null

  validation {
    # The prefix must describe the LAN (/30 or wider): lan_cidr falls back to this network, and a /32 would make the
    # container's LAN DROP cover only itself.
    condition     = var.backup_ipv4 == null || try(can(cidrhost(var.backup_ipv4, 0)) && tonumber(split("/", var.backup_ipv4)[1]) <= 30, false)
    error_message = "backup_ipv4 must be one address with the LAN's prefix, e.g. \"<a.b.c.d>/24\" (/30 or wider), or null."
  }
}

variable "backup_allowed_source" {
  description = <<-EOT
    The ONE address the container's firewall accepts SSH from: the address the PC's connections ARRIVE from, a bare IPv4
    or a /32. A wider range is refused, because the worker VMs share the bridge. Prefer the PC's own LAN address; through
    a Tailscale subnet router it is the router's LAN address, which then admits every tailnet device the router SNATs
    (ADR 0060, trade-offs). From the vault. Required while backup_enabled is true.
  EOT
  type        = string
  default     = null

  validation {
    condition = var.backup_allowed_source == null || (
      can(regex("^(\\d{1,3}\\.){3}\\d{1,3}(/32)?$", var.backup_allowed_source)) &&
      can(cidrhost("${split("/", var.backup_allowed_source)[0]}/32", 0))
    )
    error_message = "backup_allowed_source must be one IPv4 address (bare, or with /32), not a range."
  }
}

variable "backup_ct_id" {
  description = "The container's VM ID (the workers are 810 and 811)."
  type        = number
  default     = 820
}

variable "lxc_template_file_id" {
  description = "The Debian 13 standard LXC template, downloaded by hand into local's CT Templates (the token cannot download). Match `pveam list local`."
  type        = string
  default     = "local:vztmpl/debian-13-standard_13.1-2_amd64.tar.zst"
}
