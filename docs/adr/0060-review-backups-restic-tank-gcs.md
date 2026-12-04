# 0060. Review backups: restic over SFTP to the homelab pool, and the small files off-site in GCS

**Status:** Accepted (maintainer, 2026-12-04, PR #122; identity option (a))
**Date:** 2026-12-04
**Decided by the maintainer 2026-12-04:** Q15b (restic, encrypted on the PC), Q15c (SFTP-only container on Proxmox),
Q18b (a second, off-site copy of the small files), Q23a (the big video once, to the pool only).

## Context
The hours of review work live in one place: `<data>/review/corrections.db` (append-only decisions, ADR 0046) and the
files around it (`borders.confirmed.json`, shot manifests, `pass1-jobs.json`, fetched pass 1 results). They are
irreplaceable (a person's eye on every border) and small (about 10 MB). The 43 GB longplay video is replaceable only by
buying and re-capturing it, so it gets one careful copy. Today the PC has no path to the homelab's ZFS data pool, ADR 0036
limits Proxmox access to its HTTPS API, and the worker VMs on the same bridge run untrusted `open` jobs.

## Decision
- **restic, encrypting on the PC.** `scripts/backup-review.ps1` stages the files (`fleet-review backup-stage`: an
  allow-list, and `corrections.db` as an SQLite online-backup snapshot, never a raw copy of a live file) and runs
  `restic backup`. Retention: `forget --keep-daily 7 --keep-weekly 8 --keep-monthly 12 --prune`, at most weekly, only
  for `review`-tagged snapshots (the video snapshot is never thinned).
- **On-site target (tank):** restic over SFTP to a small unprivileged Debian LXC (`fleet-backup`) with a `tank/backup`
  dataset bind-mounted at `/srv/backup`. One SFTP-only user: chroot, `internal-sftp`, no shell, key-only, the PC's
  dedicated key (root-owned `AuthorizedKeysFile`, `restrict`); the user is `restic-sftp` (uid/gid 1000), not Debian's `backup` account (uid 34). The Proxmox firewall on the container drops all input
  except tcp/22 from ONE address (a validated single IPv4: the one the PC's connections arrive from), with the fleet VMs' explicit drops written BEFORE the accept (Proxmox takes the first match). Output is dropped too, except DNS to the router and apt on 80/443. IPv6 is off in the container. Terraform sets `backup_enabled` as a committed default, so a plain plan never reads a missing vault value as "destroy the container".
  Terraform (`infra/homelab/backup.tf`) makes the container; Ansible (`roles/backup_sftp`) configures sshd.
- **The one manual step is the dataset and the bind mount**, as root in the Proxmox console. The Terraform token is not
  given the data pool, and only root@pam can create a bind mount anyway. Terraform ignores the mount point.
- **Off-site (gcs):** a second restic repository in a private bucket (`infra/gcp/backup`, its own state: uniform
  bucket-level access, public access prevention enforced, versioning, noncurrent versions expire after 30 days,
  `prevent_destroy`). The PC writes as a service account by impersonation (below). It
  receives only the staged small files, never the video. The weekly job runs as the service account `fleet-backup-writer` (`roles/storage.objectUser` on this bucket only), reached by impersonation from the maintainer's login: still no key.
- **Secrets:** the restic password is `RESTIC_PASSWORD` in the `fleet` vault, read into the restic process's
  environment only (never argv). A paper copy sits with the vault password: without it the backups cannot be opened.
- **Hooks:** `fleet-review export` runs the tank backup when `FLEET_REVIEW_BACKUP_SCRIPT` is set, and only warns if it
  fails. A weekly Scheduled Task (`backup-review-task.ps1`) runs both targets.
- **Data class:** the files are `derived` text and decisions. They stay on the maintainer's backends (the pool, and a
  bucket in the maintainer's own project) and are encrypted before they leave the PC. The staged plaintext copy on the PC is deleted after every run. The video is `footage` and goes to
  the pool only.

## Consequences
- A PC disk failure costs at most a week of review (the weekly task) or one export (the hook), not the work.
- One more container and its patching (`unattended-upgrades` through the `base` role), one more bucket, one more secret.
- Nothing is restore-tested until the drill in the runbook is done: "Last drilled: never" until then.
- Cost: the bucket holds about 10 MB x (versions kept): under a cent a month; the pool dataset is local disk.
- The container reaches only what its bind mount holds; a compromise of it yields ciphertext (restic encrypts on the PC),
  not the corrections or the video.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| restic (dedup, snapshots, built-in encryption, SFTP and GCS backends) | `age` + `scp` of a tarball | A new tool to install and learn (`winget install restic.restic`); the repository format is restic's | restic stops being maintained, or a restore needs a tool the PC will not have |
| An SFTP-only LXC with a bind-mounted dataset | An SMB share mapped on the PC | One more container to patch; a manual dataset step. SMB would give a drive letter, but any malware on the PC could then overwrite or encrypt the backups through it | The PC needs file-level browsing of the pool for other reasons |
| An SFTP-only LXC | Proxmox Backup Server | PBS's dedup and verification UI; it backs up VMs and hosts, not a Windows folder, and needs its own server | The homelab grows other things worth backing up with it |
| On-site tank plus off-site GCS (small files only) | On-site only | A second repository and its password sharing; a few cents a month | The video also needs an off-site copy (about 43 GB, roughly a dollar a month in GCS standard) |
| Video to the pool only, once | The video in GCS as well | A fire or theft of the homelab and the PC together loses the video (re-capture needed) | Re-capturing proves costlier than 43 GB of storage |
| A bind mount made by hand as root | Terraform creating it with a root@pam token | One console step, documented | Never for the token: a root@pam token on Terraform is the larger risk |
| Firewall on the container, allow-list of one source | Trusting the LAN | A source address to keep current (a variable) | The PC's address changes, or the PC connects through the tailnet directly |
| Weekly task + export hook | Continuous sync | Up to a week of loss in the worst case when the hook is off | A single export is not recent enough |
| A service account `fleet-backup-writer` with `roles/storage.objectUser` on the bucket, reached by impersonation (`serviceAccountTokenCreator` for the maintainer on that account) | The maintainer's Owner-level login on an unattended weekly job; or a service-account key file | One more identity and a Terraform variable (`maintainer_member`); `restic init` needs a bucket metadata read the writer lacks, so it is run once with the maintainer's own login. restic needs create, read, list AND delete (locks; `forget --prune`), so `objectCreator` + `objectViewer` would break pruning. `objectUser` can delete noncurrent versions too (`storage.objects.delete` covers a generation): a stolen writer could erase history, and only the 7-day soft delete (Owner restores) stands behind versioning. It cannot change bucket IAM, versioning or the lifecycle. Impersonation does NOT protect against a stolen ADC file: it still stores the maintainer's own Owner refresh token as `source_credentials`, so a thief gets the whole project. It narrows what restic does, not what a thief gets (same exposure as any gcloud login on this PC) | A bucket-level retention policy is acceptable (it would block prune), or a second, append-only credential is wanted |
| The firewall's rules, plus a script and a drill that the datacenter firewall is on (`check-homelab-firewall.ps1`) | Trusting that the console switch was flipped | A second, read-only Proxmox token (`Sys.Audit` on `/`) in the vault, and a drill to repeat after Proxmox changes. The datacenter firewall is Proxmox's, not Terraform's: with it off, every container rule is ignored | The Terraform token is ever given a read on `/`, or the firewall options become manageable through the provider |
| One allowed source address; a direct LAN source preferred | A /24 allow-list; the Tailscale subnet router's address | With a Tailscale subnet router, the allowed address is the router's LAN address, so allowing it admits EVERY tailnet device the router SNATs (a phone, a borrowed laptop on the tailnet) to port 22, behind only the key. A direct LAN source admits one machine. A range is refused by validation because the worker VMs share the bridge | The PC always connects through the tailnet, or the router runs with SNAT off |
| Output DROP with DNS (router, 53) and apt (80/443) only | Output ACCEPT | apt's mirrors are a CDN, so 80/443 is by port, not by destination: a compromised container could still reach any web host on those ports. An explicit `out` DROP to the LAN CIDR (`lan_cidr`, default the network of `backup_ipv4`) sits after DNS to the router and before the 80/443 accepts, so those cannot reach LAN hosts | A package source with fixed addresses is available (a local mirror), or the container needs nothing but the pool |
| A committed `backup_enabled` default (false until the runbook's one-line enabling PR, whose plan must show only creates), the vault supplying the address | `count` driven by whether a vault value is present | Turning the container off is a code change, reviewed as a destroy | Never: a missing secret must not read as "destroy it" |
| Plaintext stage folder deleted after every run | Keeping it for the next run's diff | A few hundred milliseconds to re-stage 10 MB each time; no plaintext copy of the corrections sits on disk between runs (the live files remain, of course) | Staging gets slow enough to matter (it will not at 10 MB) |

**Maintainer's decision (2026-12-04): (a).** The ADC file holds the maintainer's Owner refresh token. (a) Accept it: the exposure equals any gcloud login on this PC. Rejected for now: (b) a separate low-privilege Google identity holding only `serviceAccountTokenCreator` on the writer, logged in for ADC, so a stolen file reaches only the backup bucket. Revisit (b) if this PC ever runs less trusted code.

**Shared builder:** `scripts/backup-review-task.ps1` and `scripts/PcWorker.psm1` (ADR 0059) both build their Scheduled Task through
`New-FleetTaskXml` in `scripts/ScheduledTaskXml.psm1`; each supplies only its trigger, settings and arguments.

## Alternatives considered
- **(a) `age` + `scp`:** simple, but no dedup, no snapshots to restore from, and every run re-sends the whole file set.
- **(b) SMB share:** easiest to browse; the PC would hold a writable mapped drive, which is how ransomware reaches a backup.
- **(c) Proxmox Backup Server:** solves a different problem (VM and host backups); one more server for ten megabytes.
- **(d) Tailscale in the container:** would give the container a tailnet address to firewall on, but a container needs
  a TUN device, which is a privileged setting only root@pam may make. Not done; see the runbook's note on the source
  address.
