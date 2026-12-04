# infra/homelab

Two worker VMs on the maintainer's Proxmox host ([ADR 0036](../../docs/adr/0036-homelab-workers-on-proxmox.md)).
Terraform creates them over the Proxmox API; Ansible (`ansible/`) configures them.

## Once, by hand
1. In Proxmox, enable the **Import** content type on `local`, then download
   `https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2` into it.
2. Copy `bootstrap.sh` to the Proxmox host and run it as root: `bash bootstrap.sh`, then `bash bootstrap.sh --token`
   with the vault open. Store the printed token as `terraform@pve!tf=<value>`:
   `Set-Secret -Vault fleet -Name TF_VAR_proxmox_api_token` (it prompts; nothing reaches the shell history).
3. Store the rest the same way:
   - `TF_VAR_proxmox_endpoint`: `https://<host>:8006/`
   - `TF_VAR_ipv4_addresses`: `["<a>/24","<b>/24"]`, two free addresses outside the router's DHCP range
   - `TF_VAR_ipv4_gateway`: the router
4. In WSL Debian: `ssh-keygen -t ed25519 -f ~/.ssh/fleet_ed25519 -C fleet` (with a passphrase).
5. Copy `cert-renew.sh` to the Proxmox host and run `bash cert-renew.sh --install` as root. A weekly timer keeps
   the Tailscale certificate on pveproxy fresh, since it expires after 90 days. Check it with
   `systemctl list-timers fleet-tailscale-cert.timer`.

## Review-backup container (optional, [ADR 0060](../../docs/adr/0060-review-backups-restic-tank-gcs.md))
`backup.tf` builds an unprivileged SFTP-only container and its firewall when `TF_VAR_backup_ipv4` is in the vault, and
nothing otherwise. The data pool's dataset and the bind mount are console steps as root, not Terraform: the token has no
grant on the pool. The steps are in `docs/runbook.md`, "Review backups".

## Each change
```powershell
aws login --profile fleet                        # the state lives in the AWS state bucket
./scripts/tf-homelab.ps1 init
./scripts/tf-homelab.ps1 plan -out tfplan        # reviewed (infra-reviewer and maintainer) before the apply
./scripts/tf-homelab.ps1 apply tfplan
./scripts/tf-homelab.ps1 output -json workers    # the addresses the Ansible inventory reads
```

- **API only.** The provider never logs in to the host. Nothing is uploaded or downloaded, and the token's role is
  limited to the `fleet` pool, the two storages and the LAN bridge.
- **No guest agent.** The addresses are static, so nothing needs to ask the VM for them.
- **Cost:** $0. The VMs use 2 of the host's 12 cores and 2 GB of its RAM.
