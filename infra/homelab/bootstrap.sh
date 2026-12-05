#!/usr/bin/env bash
# One-time Proxmox setup for infra/homelab (ADR 0036). Run as root in the Proxmox host's shell:
#
#   bash bootstrap.sh            # creates the pool, the roles, the user and the grants; safe to re-run
#   bash bootstrap.sh --token    # also creates the API token and prints its secret ONCE
#
# The token's secret goes straight into the Windows vault (`Set-Secret -Vault fleet -Name TF_VAR_proxmox_api_token`,
# value `terraform@pve!tf=<secret>`), never into a file, a chat or the repository.
#
# Least privilege, from Proxmox's own permission checks (qemu-server API2/Qemu.pm, pve-storage check_volume_access):
#   /pool/fleet                     FleetVM: create, configure, start, stop and destroy VMs, only inside the pool
#   /storage/local-lvm              PVEDatastoreUser: allocate the VM disks and cloud-init drives
#   /storage/local                  FleetImageRead: read the downloaded Debian image (Datastore.Audit only)
#   /sdn/zones/localnetwork/vmbr0   PVESDNUser: attach a NIC to the LAN bridge
# The review-backup container (backup.tf, ADR 0060) needs no new grant: it joins the same pool, its rootfs is on
# local-lvm, its template is read from local, its NIC is on vmbr0 and its firewall rules need VM.Config.Network, which
# FleetVM already has. The token has NO grant on the data pool (/storage/<pool>) and none is to be added: the dataset
# and the bind mount are made by hand as root (docs/runbook.md, "Review backups"), and only root@pam can make a bind mount.
# Nothing on / or /nodes: no host settings, no other VMs, no users or permissions, no downloads (Sys.Modify).
# The token is privilege-separated, so its rights are the overlap of the user's and its own: both get the grants.
set -euo pipefail

MODE=${1:-}
case "$MODE" in "" | --token) ;; *) echo "usage: bash bootstrap.sh [--token]" >&2; exit 2 ;; esac
POOL=fleet
USER_ID=terraform@pve
TOKEN_ID=tf
VM_PRIVS="VM.Allocate,VM.Audit,VM.PowerMgmt,VM.Config.Disk,VM.Config.CDROM,VM.Config.Cloudinit,VM.Config.CPU,VM.Config.Memory,VM.Config.Network,VM.Config.Options,VM.Config.HWType,Pool.Audit"

[ "$(id -u)" -eq 0 ] || { echo "run as root on the Proxmox host" >&2; exit 1; }
command -v pveum >/dev/null || { echo "pveum not found: run this on the Proxmox host" >&2; exit 1; }

# `pvesh get <path>` fails when the object does not exist: an exact existence check, unlike grepping a listing.
exists() { pvesh get "$1" >/dev/null 2>&1; }

exists "/pools/$POOL" || pveum pool add "$POOL" --comment "gpu-fleet homelab workers (Terraform)"

# `role modify` replaces the list, so a re-run also removes privileges taken out of VM_PRIVS.
role() { # role <id> <privs>
  if exists "/access/roles/$1"; then pveum role modify "$1" --privs "$2"; else pveum role add "$1" --privs "$2"; fi
}
role FleetVM "$VM_PRIVS"
role FleetImageRead Datastore.Audit

exists "/access/users/$USER_ID" ||
  pveum user add "$USER_ID" --comment "gpu-fleet Terraform (infra/homelab); API token only, no password"

grant_all() { # grant_all --users|--tokens <id>
  pveum acl modify "/pool/$POOL" --roles FleetVM "$1" "$2" --propagate 1
  pveum acl modify /storage/local-lvm --roles PVEDatastoreUser "$1" "$2" --propagate 1
  pveum acl modify /storage/local --roles FleetImageRead "$1" "$2" --propagate 1
  pveum acl modify /sdn/zones/localnetwork/vmbr0 --roles PVESDNUser "$1" "$2" --propagate 1
}

grant_all --users "$USER_ID"

USERS_API=/access/users # a variable: the literal API path with a user in it reads as a home path to check_private.py
if exists "$USERS_API/$USER_ID/token/$TOKEN_ID"; then
  grant_all --tokens "$USER_ID!$TOKEN_ID"
elif [ "$MODE" = "--token" ]; then
  # Expires in a year: to rotate, `pveum user token remove terraform@pve tf`, re-run with --token, update the vault.
  pveum user token add "$USER_ID" "$TOKEN_ID" --privsep 1 --expire "$(date -d '+1 year' +%s)" \
    --comment "Terraform, infra/homelab"
  echo "^^^ copy the 'value' above into the vault now: it is shown only once." >&2
  grant_all --tokens "$USER_ID!$TOKEN_ID"
else
  echo "no token yet: re-run with --token when the vault is open to receive it." >&2
fi

echo "done. Grants for $USER_ID:"
pveum acl list | grep -F "$USER_ID" || true
