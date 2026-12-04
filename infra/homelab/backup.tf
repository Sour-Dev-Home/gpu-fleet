# The review-backup container (ADR 0060): an SFTP-only restic target on the Proxmox host. Terraform makes the empty
# container and its firewall; the data pool's dataset and the bind mount are console steps (runbook, "Review backups"),
# because the token must never reach the data pool and only root@pam may create a bind mount.
#
# Off until `backup_ipv4` is set (from the vault): an apply without it changes nothing here.

locals {
  backup_enabled = var.backup_ipv4 != null
}

resource "proxmox_virtual_environment_container" "backup" {
  count = local.backup_enabled ? 1 : 0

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
      condition     = var.backup_allowed_source != null
      error_message = "set backup_allowed_source when backup_ipv4 is set: with no allowed source the container would be unreachable."
    }
  }
}

resource "proxmox_virtual_environment_firewall_options" "backup" {
  count = local.backup_enabled ? 1 : 0

  node_name    = var.node_name
  container_id = proxmox_virtual_environment_container.backup[0].vm_id

  enabled       = true
  input_policy  = "DROP" # everything not allowed below is dropped, whoever else is on vmbr0
  output_policy = "ACCEPT"
  dhcp          = false
  ipfilter      = false
}

resource "proxmox_virtual_environment_firewall_rules" "backup" {
  count = local.backup_enabled ? 1 : 0

  node_name    = var.node_name
  container_id = proxmox_virtual_environment_container.backup[0].vm_id

  # SSH (and so SFTP), from the one address the PC's connections arrive from. Nothing else gets in.
  rule {
    type    = "in"
    action  = "ACCEPT"
    proto   = "tcp"
    dport   = "22"
    source  = var.backup_allowed_source
    comment = "SFTP from the PC only"
    enabled = true
  }

  # The worker VMs run untrusted open jobs on the same bridge. The default policy already drops them; these rules say so
  # out loud, so a later "allow the LAN" rule added above cannot let them in unnoticed.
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
}
