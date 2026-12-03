# 0036. Homelab workers on Proxmox: Terraform creates the VMs over the API, Ansible configures them

**Status:** Accepted (maintainer, 2026-11-30, Q123-Q135)
**Date:** 2026-11-30
**Builds on:** [0017](0017-terraform-aws-layout-and-state.md) and [0019](0019-public-broker-on-cloud-run.md) (the state
bucket), [0029](0029-named-worker-tokens.md) (named worker tokens), [0035](0035-gke-autopilot-per-session.md) (one
stack, one state key).

## Context
Phase 8 deploys workers to the maintainer's homelab: one Proxmox VE 9.1 host on the LAN (12 cores, 31 GB, a thin LVM
pool and a ZFS data pool). Every earlier backend was immutable: an image is built and run. These workers are
long-lived machines that are configured in place, which is what Ansible is for.

The hands-on on 2026-11-30 created one VM by hand: the Debian 13 genericcloud qcow2 downloaded into `local`'s Import
content, imported as the boot disk, with cloud-init setting the user, the fleet SSH key and a static address. It
showed that:
- The cloud image has **no qemu-guest-agent**, so Proxmox cannot report the VM's address.
- The network comes up partway through first boot: the first SSH attempt failed with "No route to host".
- The VM also takes an IPv6 address from the router's announcements, so a firewall written only for IPv4 would leave
  SSH open over IPv6.
- Proxmox's generated cloud-init config uses the deprecated `user:` key. cloud-init warns, and it still works until
  cloud-init 27.2.

## Decision
- **Terraform creates the VMs, Ansible configures them** (Q127, option c). The stack is `infra/homelab` with the bpg
  `proxmox` provider, pinned to patch releases (`~> 0.124.0`), since the provider is pre-1.0. Its own state key is
  `homelab/fleet/terraform.tfstate` in the existing bucket (Q132).
- **API only: the provider never logs in to the Proxmox host.** It has no `ssh` block, uploads no snippets and
  downloads nothing. The disk is created with `import_from` the image the maintainer downloaded by hand, and
  cloud-init comes from the `initialization` block. A test fails if a file, download or snippet resource appears.
- **The token's role is least privilege, taken from Proxmox's own permission checks** (Q131). `infra/homelab/bootstrap.sh`
  is run once as root on the host and creates:
  - the user `terraform@pve`, with no password
  - a privilege-separated token. Its rights are the overlap of the user's and its own, so both get the grants.
  - these grants:

  | Path | Role | Why |
  |---|---|---|
  | `/pool/fleet` | `FleetVM`: VM.Allocate, VM.Audit, VM.PowerMgmt, VM.Config.{Disk,CDROM,Cloudinit,CPU,Memory,Network,Options,HWType}, Pool.Audit | Proxmox accepts VM.Allocate on the pool instead of `/vms/<id>` when the VM is created in that pool |
  | `/storage/local-lvm` | built-in `PVEDatastoreUser` | the disks and cloud-init drives |
  | `/storage/local` | `FleetImageRead`: Datastore.Audit | reading an `import` volume needs Datastore.Audit or AllocateSpace |
  | `/sdn/zones/localnetwork/vmbr0` | built-in `PVESDNUser` | a NIC on a bridge needs SDN.Use |

  Nothing is granted on `/` or `/nodes`, and the role has no Sys, User, Permissions or GuestAgent privileges.
  Downloading by hand keeps out `Sys.Modify`, which bpg's download resource needs. The `proxmox_api_token` variable
  only accepts a `terraform@pve` token, so a root token cannot be used by mistake.
- **Two VMs, `fleet-hl-1` and `fleet-hl-2`** (IDs 810-811, Q128 and Q133), in pool `fleet`, each 1 vCPU / 1 GB / 8 GB on
  `local-lvm`, never the data pool.
- **Static addresses through cloud-init, and no guest agent.** The addresses are chosen outside the router's DHCP
  range. The stack outputs them and the Ansible inventory reads them. With the agent enabled the provider waits for
  it after every start, so it is off, and `stop_on_destroy` forces a VM off when a destroy needs it.
  - This revises Q133's "Ansible installs the agent". Nothing needs the agent: Proxmox shuts the VM down by ACPI.
  - The router is the VMs' DNS server. Without a nameserver, Proxmox hands a VM the host's DNS settings, which on a
    host in a tailnet point at a resolver the VMs cannot reach (found live 2026-11-30, PR #75).
- **Nothing about the LAN is committed.** The endpoint, the token, the two addresses and the gateway come from the
  `fleet` vault through `scripts/tf-homelab.ps1`. The SSH key's public half is read from WSL Debian, and its private
  half never leaves WSL (Q129). A test fails on an IPv4 literal or a concrete API URL in the stack.
- **Ansible configures the workers** (`ansible/site.yml`: the roles `base`, `firewall`, then `fleet_worker`, so a worker
  never runs on an open or unpatched VM). A second run must report `changed=0`.
  - **Tooling (Q126):** ansible-core 2.22.1 in WSL, installed with Debian's `pipx` (not uv's install script piped to a
    shell), replacing an older install of the full `ansible` bundle. Every module the roles use is built in, so no
    collection is installed and there is no `requirements.yml`. CI runs a syntax check and ansible-lint's production
    profile in its own job, from hash-pinned requirements, because ansible-core 2.22 needs Python 3.13.
  - **Install (Q124, Q136):**
    - The VM downloads the `worker-v0.0.2` wheel from the GitHub release, and `get_url` checks its SHA-256. That hash
      was taken from a wheel that passed `gh attestation verify` (signed by `release-worker.yml` at the tag).
    - The dependencies come from `worker/uv.lock` at the tag, installed with `--require-hashes`.
    - Everything goes into a root-owned venv at `/opt/fleet-worker`.
  - **Service (Q137):**
    - `fleet-worker.service` runs as the system user `fleet` (no shell, no password), hardened: a read-only system,
      no capabilities, no new privileges, network sockets only, 512 MB.
    - `Restart=on-failure` every 30 s, with a start limit of 5 in 10 minutes. A crash restarts; a revoked token (the
      worker exits 1 on a 401/403) gives up and shows as failed. No idle exit: the worker's backoff keeps polling
      cheap.
  - **Inputs (Q125, Q138, Q139):**
    - `scripts/ansible-fleet.ps1` reads the VMs' addresses from Terraform's `workers` output and the broker URL from
      the fleet stack's output.
    - With `with-secrets.ps1`, it adds the `homelab` token (open clearance) and the results host from the vault.
    - It passes all of these into WSL for one run (`WSLENV`, Windows to WSL only).
    - `ansible/inventory/homelab.py` turns the addresses into the `homelab` group. It refuses a name other than
      `fleet-hl-<n>` and a non-private address.
    - The token is written only to `/etc/fleet-worker/env` (root, `0600`), by a task with `no_log` and no diff.
    - `FLEET_WORKER_ID` is the VM's name, so each result records which VM did it.
  - **Firewall (Q130):** one nftables `inet` table drops inbound traffic by default. It allows SSH and ping from the
    LAN over IPv4, and only the ICMPv6 that IPv6 needs to work; SSH over IPv6 stays closed. The LAN comes from the VM's
    own facts (its default route's network, refused if wider than a /16), and `nft -c` checks the rules before they
    replace the file. The role refuses to run when the SSH connection it arrives on comes from outside that LAN,
    since the new rules would lock the next run out.

- **TLS is verified, at 1.3 or above, through a Tailscale certificate** (Q135, option b). Proxmox signs its own
  certificate with a private CA. Trusting that CA on Windows would let whoever controls the host mint certificates
  for any name. Instead, the host joins the maintainer's tailnet and gets a Let's Encrypt certificate for its one
  tailnet name (`tailscale cert`, free), installed into pveproxy and renewed on a timer. The endpoint in the vault is
  that name. `insecure` stays `false`.
- **The token expires after a year.** To rotate it, remove it, re-run `bootstrap.sh --token`, and update the vault.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Terraform creates the VMs, Ansible configures them | Creating the VMs only by hand (not recreatable identically) | Planning needs the AWS login (state) and the LAN (API); neither is in CI | [NEEDS VERIFICATION] |
| A least-privilege API token derived from Proxmox's source | The provider's example role (Permissions.Modify, User.Modify and Sys.Modify: near-admin) | `Datastore.AllocateSpace` lets a leaked token fill the shared thin pool (denial of service only) | A separate thin pool for the fleet, if that ever matters |
| Proxmox on the maintainer's own host | Hyper-V VMs on the PC (a different virtual switch from WSL) | [NEEDS VERIFICATION] | [NEEDS VERIFICATION] |
| One secret store (the `fleet` vault) | Ansible's own vault | A saved `tfplan` holds the API token in plain text (git-ignored, deleted after apply) | [NEEDS VERIFICATION] |

## Considered and rejected
- **Hyper-V VMs on the maintainer's PC** (Q123, the first proposal). The maintainer has a Proxmox host, and Hyper-V VMs
  sit on a different virtual switch from WSL.
- **Creating the VMs only by hand** (Q127, option a). The VMs could not be recreated identically, and the
  "provision, then configure" handoff would never be built. It was used once, to learn the pieces.
- **The provider's example role.** It includes Permissions.Modify, User.Modify and Sys.Modify, which together amount
  to near-admin.
- **Cloud-init snippets to install the guest agent** (the provider's usual tutorial). They need SFTP to the Proxmox host
  and a sudo rule there, far more access than creating VMs.
- **Trusting Proxmox's CA on Windows, or `insecure = true`** (Q135, options a and c). The first lets a compromised
  host impersonate any site to the PC. The second lets anyone on the LAN read the token in transit.
- **Ansible's own vault for the worker token.** One secret store (the `fleet` vault) is enough. A committed encrypted
  file would be a second store, with its own password to protect.

## Consequences
- A human runs two privileged steps, rarely: `bootstrap.sh` (the pool, the roles, the token) and the image download.
- Planning the homelab needs the AWS login (the state) and the LAN (the API). Neither is in CI, which only runs
  `terraform validate` and these tests.
- The role was derived from Proxmox's source and **proven by the first apply on 2026-11-30**: both VMs were created
  in 8-9 s each with no permission error. A destroy has not run yet. If one fails with a 403, only the named
  privilege is added, on the narrowest path (never `/` or `/nodes`), and recorded here. If it fails on purging job
  configuration, `purge_on_destroy = false` is the fix, not more privilege.
- A saved `tfplan` holds the API token in plain text (Terraform stores input variables in saved plans, sensitive
  ones too). It is git-ignored and deleted right after the apply.
- **Accepted risk: the thin pool.** `Datastore.AllocateSpace` on `local-lvm` lets the token allocate volumes for any VM
  ID through the storage API, not only for pool VMs. A leaked token could fill the thin pool the host's other VMs
  share. That is a denial of service, not a way out of the pool. The token never leaves the vault and expires after
  a year. A separate thin pool for the fleet is the fix if that ever matters.
- The VMs start when the host boots (the provider's default).
