# 0095: Installed workers update to a release the broker announces, and offer every job kind they can run

**Status:** Proposed
**Date:** 2026-12-08

**Builds on:** [0030](0030-colab-notebook-workers.md) (release wheels, attestation, tag rules),
[0044](0044-contributor-mode.md) (the Windows installer), [0094](0094-blender-render-jobs-and-multi-kind-workers.md)
(multi-kind workers). Design: [2026-12-08-worker-updates-design.md](../superpowers/specs/2026-12-08-worker-updates-design.md).

## Context

Every worker release needs a rebuilt installer, run by hand on each machine. Every new job kind also needs an
installer change: Blender rendering needed `start.ps1 -Runner` (#183). With volunteers planned (phase two), that
doesn't scale. The same week, HashiCorp's release-signing credentials were reported stolen through compromised CI bot
accounts. Updates that trust the release pipeline alone would carry exactly that risk to every volunteer's machine.

## Decision

The maintainer approved the direction on 2026-12-08; the ADR waits for their review.
1. **`FLEET_RUNNER=auto`, the default for installed workers and the notebook.** A worker offers every non-test kind
   its release knows and drops the ones that can't set up. Clearance on the broker still decides what it may
   receive.
2. **The broker announces the release.** `GET /worker-release` (worker token) returns version, app-bundle URL and
   sha256, taken from one Terraform variable that changes only by a reviewed plan.
3. **A small, stable launcher.** It installs the announced bundle only if its sha256 matches and it came from this
   repo's GitHub releases. It keeps two versions, falls back to the installed version on any failure, and allows
   downgrades, which are the rollback.
4. **The release workflow adds a deterministic, attested app bundle** (installer scripts, the hash-pinned
   requirements, the wheel). Per-machine settings stay on the machine.

## Consequences

- A release reaches the laptop and volunteers with a tag and one reviewed apply. A rollback is the same move.
- New code runs only when GitHub and the reviewed Terraform config agree.
- The launcher itself and the model pins still change only with an installer build.
- Machines update on their next start, not mid-job.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Broker-announced hash plus GitHub-hosted bytes | Follow the latest GitHub release; keep manual installers | An apply per release; a broker compromise can force a downgrade to an older real release | Releases become frequent enough that an apply each is a burden |
| Update on start | A background updater service | Long-running workers stay on the old version until restarted | Volunteers run for days without restarting |
| `auto` runner default | An explicit list per machine | A machine may take a kind its owner didn't think about (within its clearance) | A volunteer asks to restrict kinds (`-Runner` still does) |
| Keep two versions, fall back on failure | One version, fail hard | Disk for a second venv (a few hundred MB) | Disk becomes tight on volunteers' machines |

## Alternatives considered

- **Signing releases with our own key (minisign/sigstore) checked by the launcher:** the trust anchor would be one
  more key to protect, while the broker announcement reuses the review gate that already exists.
- **Pushing updates through the lease response:** it would mix job routing with code delivery, and a worker can't
  swap its own venv mid-lease.
