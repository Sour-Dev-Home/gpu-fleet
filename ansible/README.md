# ansible

Configures the homelab worker VMs that `infra/homelab` creates
([ADR 0036](../docs/adr/0036-homelab-workers-on-proxmox.md)). Ansible runs in WSL Debian, started from Windows.

```powershell
aws login --profile fleet                        # both Terraform states are in the AWS state bucket
./scripts/ansible-fleet.ps1 --check --diff       # what would change; nothing is changed
./scripts/ansible-fleet.ps1                      # apply
./scripts/ansible-fleet.ps1                      # again: expect changed=0 on every host
```

The vault password is asked once, and the fleet key's passphrase once per run. In `--check` mode the two pip
tasks always report "changed" (Ansible cannot tell without installing); a real second run reports `changed=0`.
The firewall role refuses to run from outside the VMs' LAN, since its rules would then lock the next run out.

| Role | What it does |
|---|---|
| `base` | nftables, python3-venv, unattended-upgrades; daily security updates |
| `firewall` | inbound traffic dropped except SSH and ping from the LAN over IPv4 (one `inet` table, IPv6 too) |
| `fleet_worker` | the release wheel (hash-checked) and its hash-pinned dependencies in `/opt/fleet-worker/venv`; the `fleet-worker` systemd service, hardened, as the user `fleet` |

On a VM:

```bash
systemctl status fleet-worker                    # active (running); "failed" after 5 failed starts in 10 minutes
journalctl -u fleet-worker -n 20                 # the worker's JSON log lines
sudo nft list ruleset                            # the firewall
```

Once in WSL, before the first run: `sudo apt install pipx`, then `pipx install ansible-core==2.22.1`.
