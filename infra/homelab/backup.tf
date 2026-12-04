# The review-backup container (ADR 0060): an SFTP-only restic target on the Proxmox host. Terraform makes the empty
# container and its firewall; the data pool's dataset and the bind mount are console steps (runbook, "Review backups"),
# because the token must never reach the data pool and only root@pam may create a bind mount.
#
# On while the committed `backup_enabled` is true. The address and the allowed source come from the vault; if they are
# missing the preconditions below fail the plan, so a missing vault value can never read as "destroy the container".
#
# The firewall only counts while the Proxmox DATACENTER firewall is on (Datacenter, Firewall, Options): if it is off every
# rule here is ignored and the container is open to the LAN. scripts/check-homelab-firewall.ps1 asks the API; run it
# before the apply (runbook, "Review backups").

resource "proxmox_virtual_environment_container" "backup" {
  count = var.backup_enabled ? 1 : 0

  description   = "gpu-fleet review backups: SFTP-only restic target (ADR 0060); managed by Terraform, configured by Ansible."
  tags          = ["fleet", "terraform", "backup"]
  node_name     = var.node_name
  vm_id         = var.backup_ct_id
  pool_id       = var.pool_id # the pool the token already manages: no new grant
  unprivileged  = true
  start_on_boot = true
  started       = true

  operating_system {
    template_file_id = var.lxc_template_file_id
    type             = "debian"
  }

  cpu {
    cores = 1
  }

  memory {
    dedicated = 256
    swap      = 0
  }

  # The OS only (about 400 MB used). The backups live on the bind-mounted dataset, not on this disk.
  disk {
    datastore_id = var.datastore_id
    size         = 2
  }

  network_interface {
    name     = "eth0"
    bridge   = "vmbr0"
    firewall = true # the Proxmox firewall below filters this NIC
  }

  initialization {
    hostname = "fleet-backup"

    ip_config {
      ipv4 {
        address = var.backup_ipv4
        gateway = var.ipv4_gateway
      }
    }

    # As for the worker VMs: without a nameserver the container inherits the host's tailnet-only resolver.
    dns {
      servers = [var.ipv4_gateway]
    }

    # Root with the fleet key and no password: Ansible's way in (it needs root to set up sshd); the firewall limits who
    # can reach port 22 at all, and sshd's Match block keeps the backup user out of any shell.
    user_account {
      keys = [trimspace(var.ssh_public_key)]
    }
  }

  lifecycle {
    # The bind mount is added by `pct set` as root (runbook); without this the next plan would try to remove it.
    ignore_changes = [mount_point]

    precondition {
      condition     = var.backup_ipv4 != null
      error_message = "backup_enabled is true but backup_ipv4 is not set: read it from the vault with scripts/tf-homelab.ps1 (set backup_enabled = false only to retire the container)."
    }

    precondition {
      condition     = var.backup_allowed_source != null
      error_message = "set backup_allowed_source while backup_enabled is true: with no allowed source the container would be unreachable."
    }
  }
}


resource "proxmox_virtual_environment_firewall_options" "backup" {
  count = var.backup_enabled ? 1 : 0

  node_name    = var.node_name
  container_id = proxmox_virtual_environment_container.backup[0].vm_id

  enabled       = true
  input_policy  = "DROP" # everything not allowed below is dropped, whoever else is on vmbr0
  output_policy = "DROP" # only DNS and apt leave (rules below): a compromised container cannot reach the LAN or the internet
  dhcp          = false
  ipfilter      = false
}

# Proxmox applies the FIRST rule that matches a packet, in the order written here. So the drops for the worker VMs come
# before the accept: if the allowed source were ever a range that covers them, they would still be dropped first.
resource "proxmox_virtual_environment_firewall_rules" "backup" {
  count = var.backup_enabled ? 1 : 0

  node_name    = var.node_name
  container_id = proxmox_virtual_environment_container.backup[0].vm_id

  # The worker VMs run untrusted open jobs on the same bridge. Named drops, first, so nothing below can admit them.
  dynamic "rule" {
    for_each = local.vms
    content {
      type    = "in"
      action  = "DROP"
      source  = split("/", rule.value.ipv4)[0]
      comment = "never from ${rule.key}"
      enabled = true
    }
  }

  # SSH (and so SFTP), from the one address the PC's connections arrive from (validated: a single IPv4). Nothing else gets in.
  rule {
    type    = "in"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "22"
    source  = var.backup_allowed_source
    comment = "SFTP from the PC only"
    enabled = true
  }

  # Outbound is dropped by default (above); these are the only exceptions. Replies to the PC's SSH are not outbound
  # connections: the firewall is stateful.
  rule {
    type    = "out"
    action  = "ACCEPT"
    proto   = "udp"
    dport   = "53"
    dest    = var.ipv4_gateway # the resolver the container is given (the initialization block)
    comment = "DNS to the router"
    enabled = true
  }

  rule {
    type    = "out"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "53"
    dest    = var.ipv4_gateway
    comment = "DNS over tcp to the router"
    enabled = true
  }

  # Nothing else on the LAN: the first matching rule wins, so DNS to the router (above) still works, and the 80/443 accepts
  # below (any destination) can no longer reach LAN hosts, the worker VMs and the Proxmox host included.
  rule {
    type    = "out"
    action  = "DROP"
    dest    = coalesce(var.lan_cidr, cidrsubnet(var.backup_ipv4, 0, 0))
    comment = "LAN: no egress to it"
    enabled = true
  }

  # apt (security updates by unattended-upgrades): the Debian mirrors are a CDN with no fixed addresses, so by port only.
  rule {
    type    = "out"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "80"
    comment = "apt over http"
    enabled = true
  }

  rule {
    type    = "out"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "443"
    comment = "apt over https"
    enabled = true
  }
}
