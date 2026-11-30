# Two homelab worker VMs on Proxmox (ADR 0036). Terraform creates them; Ansible (ansible/) configures them.
# The Debian cloud image is imported over the API and cloud-init sets the user, the key and a static address, so
# nothing here needs SSH to the Proxmox host or a guest agent.

locals {
  vms = {
    "fleet-hl-1" = { vm_id = 810, ipv4 = var.ipv4_addresses[0] }
    "fleet-hl-2" = { vm_id = 811, ipv4 = var.ipv4_addresses[1] }
  }
}

resource "proxmox_virtual_environment_vm" "worker" {
  for_each = local.vms

  name        = each.key
  description = "gpu-fleet homelab worker; managed by Terraform (infra/homelab), configured by Ansible."
  tags        = ["fleet", "terraform"]
  node_name   = var.node_name
  vm_id       = each.value.vm_id
  pool_id     = var.pool_id

  # The Debian cloud image has no qemu-guest-agent. With the agent enabled, the provider waits for it after every
  # start; off, Proxmox shuts the VM down by ACPI and this forces it off when a destroy needs it.
  agent {
    enabled = false
  }
  stop_on_destroy = true

  operating_system {
    type = "l26"
  }

  cpu {
    cores = 1
    type  = "x86-64-v2-AES"
  }

  memory {
    dedicated = 1024
  }

  # The image (about 3 GB) is copied onto local-lvm and grown to 8 GB; cloud-init grows the filesystem at first boot.
  disk {
    datastore_id = var.datastore_id
    import_from  = var.image_file_id
    interface    = "scsi0"
    size         = 8
    discard      = "on"
    # The VMs are cattle: Terraform and Ansible rebuild one in under a minute, so a Proxmox backup job would only
    # copy an OS image (and the token's env file) to backup storage.
    backup = false
  }
  boot_order = ["scsi0"]

  initialization {
    datastore_id = var.datastore_id
    interface    = "ide2" # pinned, so a provider default change cannot move the cloud-init drive

    ip_config {
      ipv4 {
        address = each.value.ipv4
        gateway = var.ipv4_gateway
      }
    }

    # Without a nameserver, Proxmox hands the VM the host's DNS settings. The host is on Tailscale, so those point
    # at a resolver only the tailnet can reach, and every lookup times out. Setting one stops the inheritance
    # (search domain included). The home router answers DNS on its gateway address.
    dns {
      servers = [var.ipv4_gateway]
    }

    # Only the fleet key, and no password: cloud-init leaves password login off.
    user_account {
      username = "ansible"
      keys     = [trimspace(var.ssh_public_key)]
    }
  }

  network_device {
    bridge = "vmbr0"
    model  = "virtio"
  }

  # Debian's cloud image writes its console to ttyS0: without a serial port the console goes quiet after GRUB,
  # which hides first-boot problems.
  serial_device {}
}
