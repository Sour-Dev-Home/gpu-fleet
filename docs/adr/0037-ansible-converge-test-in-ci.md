# 0037. The Ansible playbook is converged twice in CI, against a Debian 13 systemd container

**Status:** Accepted (maintainer, 2026-11-30)
**Date:** 2026-11-30
**Builds on:** [0036](0036-homelab-workers-on-proxmox.md) (the playbook and the VMs it configures).

## Context
Phase 8's playbook was covered by text tests, `ansible-lint` and `--syntax-check`. On the real VMs three bugs
got through all of them, one per PR: empty apt package lists (#74), a results directory the hardened unit could not
write (#76), and a missing `python3-packaging` for the `pip` module. Each was only visible when the play ran on a
Debian 13 machine with systemd. Nothing in CI did that, so a regression in any of them would have reached the VMs again.

## Decision
- **A job `ansible-e2e`** builds `ansible/ci/target.Dockerfile` (Debian 13 pinned by digest, systemd as PID 1, sshd,
  only what a cloud image already has), then runs `ansible/site.yml` against it over SSH, unchanged, twice.
- **What must hold** (`ansible/ci/e2e.sh`): run 1 exits 0 with `unreachable=0 failed=0 rescued=0 ignored=0`; run 2 the
  same plus `changed=0` (idempotence); 15 s later `fleet-worker` is `ActiveState=active` with `NRestarts=0` and the journal
  holds "worker started". The broker is unreachable on purpose: the worker backs off and stays up.
- **The judging is in shell functions** that `scripts/tests/test_ansible.py` sources and feeds canned output, and
  `scripts/mutate.py` showed that neutralising each check fails a test. A string-presence test would not.
- **`--privileged --cgroupns=host`** on the container. systemd needs the cgroup tree and mount namespaces (the unit uses
  `ProtectSystem=`) and nftables needs `CAP_NET_ADMIN`. The job runs on a GitHub-hosted runner, a single-use VM, so
  the privilege is over a machine that is thrown away. Pull requests from forks get no secrets, and this job uses none
  (`contents: read`, `persist-credentials: false`, a dummy worker token built at run time, an SSH key made on the runner).
- The image is never pushed: the sshd host keys are generated when it is built. Trivy's DS-0002 (no `USER`) is ignored for
  this one file in `.trivyignore.yaml`, and hadolint's DL3008 (unpinned apt packages) in the Dockerfile, each with its reason.

## Consequences
- Of the cases it covers, the #74-#76 bugs would have failed this job before merge.
- The job needs the network: apt, PyPI (hash-pinned) and the worker wheel from the GitHub release. An outage there is
  a red run that is not a bug; re-run it. It takes a few minutes, so it runs on every PR, in parallel with `checks`.
- **Limits.** A container is not the cloud image: no cloud-init, no real boot, a different kernel (the runner's), no
  qemu-guest-agent. The firewall rules are loaded into the runner's network namespace of the container, not on a VM's
  interface. There is no Proxmox: Terraform and the VM's static address are not exercised. The first real VM run after a
  change to those still needs the maintainer.
- A digest bump of the base image is a deliberate change (Dependabot or by hand), like the pinned actions.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A systemd container converged twice on every PR | A VM in CI (QEMU/KVM with the real cloud image: no guaranteed nested virtualisation, minutes to boot, about 300 MB download) | A container is not the cloud image: no cloud-init, no real boot, no Proxmox; the first real VM run after a change still needs the maintainer; an apt, PyPI or release outage gives a red run that is not a bug | A bug the container cannot show gets through |
| A container with systemd | A container without systemd (the `docker` connection); Molecule | A few minutes of CI per PR | [NEEDS VERIFICATION] |

## Alternatives considered
- **Nothing more (text tests and lint only).** Rejected: that is the setup three bugs got through.
- **A VM in CI (QEMU/KVM with the real cloud image).** Closer to production, but GitHub's hosted runners have no nested
  virtualisation guaranteed, a boot takes minutes and the image is a ~300 MB download. Revisit if a bug the container
  cannot show gets through.
- **Container without systemd** (ansible's `docker` connection). Rejected: the service, `ProtectSystem=`, restart policy
  and `NRestarts` are what broke, and they need systemd.
- **Molecule.** Rejected for now: one more framework to learn and pin for one playbook and one platform.
