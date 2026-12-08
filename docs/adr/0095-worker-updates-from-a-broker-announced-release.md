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

### As built (2026-12-08)

- **`auto` without Ollama (Ruling 11).** Under `-Runner auto`, only a failure of Fleet's own Ollama (it won't
  start, or the model doesn't fit) starts the worker without pass 1: `run.ps1` logs one line naming why and the
  worker drops `pass1` itself. "Your own Ollama has a model loaded" still stops, under `auto` too: the owner is using
  the GPU. An explicit `-Runner pass1` or `pass1,render` stops on any Ollama failure, as before.
- **Launcher contracts.** `start.ps1` takes the installer lock first; the update (`Update-FleetVersion`) and the
  session both run inside it. The lock is released before any prompt, so a window left open on "Press Enter to
  close" never blocks `install.cmd` or another start. `run.ps1` ends by returning `@{ FleetEnd = '<message>' }`;
  `start.ps1` keeps only that hashtable, streams everything else to the window, and shows the message after the
  release (no `FleetEnd`: "Stopped."). These shapes are frozen per installer build, because `start.ps1` never
  replaces itself from a bundle. A Ctrl+C before the worker starts closes the window without a prompt; after it
  starts, the worker finishes the job in hand.
- **Download hosts.** A release asset redirects from `github.com` to `release-assets.githubusercontent.com`
  (seen 2026-12-08), so downloads are allowed from `https://github.com`,
  `https://release-assets.githubusercontent.com` and `https://objects.githubusercontent.com`, every hop checked
  before it is requested.
- **The rollback drill is 0.0.14 back to 0.0.13.** Bundles start with 0.0.13, so announcing 0.0.11 would only fall
  back to the installed version.
- **Attestation before announcing.** The maintainer runs `gh attestation verify` on the app zip before copying its
  SHA-256 into `worker_release`, pinned to the tag (`--source-ref`), its commit (`--source-digest`) and
  `release-worker.yml` (`--signer-workflow`): without those, an attestation from any workflow on any branch of the
  repository passes. The hash the broker serves is then one that GitHub's build provenance vouches for.
- **A local rebuild before announcing.** Provenance says where the zip was built, not that the build was clean, so
  the runbook rebuilds the tag on Linux from `git archive` (the same `uv build` and `build_app_bundle.py`) and
  compares the SHA-256 with the release's. A Windows build doesn't match: its wheel carries different zip metadata.
- **The notebook commits the Ollama pins (Ruling 8).** `OLLAMA_VERSION` and `OLLAMA_SHA256` are in the notebook in
  the repo, the same version as `installer/windows/pins.json`, so a Colab user sets only `RESULTS_HOST` and the
  secrets. They change with a notebook commit, not with a release.
- **No 3-crash fallback (Ruling 9).** The spec's optional "after 3 failed starts, run the previous version" was not
  built: a version that installs but crashes on start keeps crashing on every start until a rollback is announced
  (one reviewed `terraform apply`). The launcher only falls back when the download, the hash or the venv fails.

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
| Under `auto`, a failed Fleet Ollama starts the worker without pass 1; the owner's own Ollama with a model loaded still stops | Stop on any Ollama problem; or start render-only whenever pass 1 can't run | The laptop renders nothing while its owner's Ollama holds a model, even though render might fit beside it | The owner wants render jobs while using their own Ollama (a one-line change in `run.ps1`) |
| Keep two versions, fall back on failure | One version, fail hard | Disk for a second venv (a few hundred MB) | Disk becomes tight on volunteers' machines |
| No 3-crash fallback (Ruling 9): a crash on start is fixed by a rollback announcement | The launcher runs the previous version after 3 failed starts | Every machine on a version that crashes at start stays down until the rollback apply, and nobody is told until someone looks | Volunteers run unattended, or a release crashes on start once |
| Attestation pinned to the tag, its commit and `release-worker.yml`, plus a local rebuild compared by SHA-256 | Trust the attestation alone | A Docker run per release (a few minutes). A build-time compromise (a poisoned build dependency or runner) yields valid provenance from the right workflow and tag; only the rebuild catches it, and only if the compromise is not also in what the rebuild uses (the tag's code, the pinned build constraints, the uv image) | Releases are frequent enough to automate the rebuild in a second, independent CI |

## Alternatives considered

- **Signing releases with our own key (minisign/sigstore) checked by the launcher:** the trust anchor would be one
  more key to protect, while the broker announcement reuses the review gate that already exists.
- **Pushing updates through the lease response:** it would mix job routing with code delivery, and a worker can't
  swap its own venv mid-lease.
