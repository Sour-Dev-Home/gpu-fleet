# Worker updates from a broker-announced release: design

**Date:** 2026-12-08. **ADR:** [0095](../../adr/0095-worker-updates-from-a-broker-announced-release.md) (Proposed).
**Status:** the direction was approved in conversation by the maintainer (2026-12-08). The spec waits for review.

## Intent

What the maintainer said: "making the installer every time we add a job is annoying, can we set up updates". They
approved the direction: workers offer every kind they can run, and the broker announces the release (option A).

Two problems, solved separately:
1. **Choosing job kinds.** A new kind today needs an installer change (`start.ps1 -Runner`, #183). With this design,
   a worker offers every kind its release knows and can set up.
2. **Shipping new code.** A worker release today needs `build-installer.ps1` and a manual `install.cmd` on every
   machine. With this design, an installed worker updates itself on start to the release the broker announces.

Success:
- A new worker release reaches the laptop and future volunteers with one reviewed `terraform apply` and no
  installer build.
- A bad release is rolled back the same way.
- No single compromised system (the GitHub release pipeline, or the broker alone) can make machines run new code.
- A machine that can't reach the broker, or gets a bad download, still starts the version it has.

## Components

### 1. The worker offers every kind it can run (`FLEET_RUNNER=auto`)
- `auto` means every runner in `RUNNERS` except test-only ones (`echo`, `smoke`): today `pass1` and `render`.
- Each runner that fails setup is dropped with one log line, as the multi-kind worker already does for
  `RenderUnavailable`.
- New: a missing or unreachable model server drops `pass1`; today it exits the worker (cli.py `missing ...` check,
  the ledger's deferred Task 5 note).
- `auto` with nothing left exits with the reasons.
- `start.ps1` defaults `-Runner` to `auto`, and the ValidateSet gains it. The notebook's `RUNNER` defaults to `"auto"`.
  An explicit list stays an opt-out, for example a volunteer who wants pass 1 only.
- The broker still decides what a worker may receive: data-class clearance on its token (ADR 0015). Offering
  `render` doesn't get a volunteer footage.

### 2. The release bundle (release workflow)
- A `worker-vX.Y.Z` tag already builds the wheel, its `.sha256` and an attestation. New: the workflow also builds
  `fleet-worker-app-X.Y.Z.zip` from the tagged commit. It holds:
  - `installer/windows/{start.ps1, run.ps1, FleetInstaller.psm1, uninstall.ps1}`;
  - the hash-pinned `requirements.txt`;
  - the wheel.
- It also builds the zip's `.sha256`, attests the zip (same `actions/attest-build-provenance` step) and attaches it
  to the release.
- The zip is deterministic (sorted entries, fixed times), so a rebuild of the same tag gives the same hash.
- Per-machine values never go in the bundle: `broker_url`, `results_host` and the token stay in the machine's
  `FleetWorker` folder (`config.json`, written by `install.ps1`).

### 3. The broker announces the release (`GET /worker-release`)
- Authenticated with any worker token, under the existing per-token rate limit.
- Answers `{"version": "0.0.12", "app_url": "https://github.com/<repo>/releases/download/worker-v0.0.12/fleet-worker-app-0.0.12.zip", "app_sha256": "<64 hex>"}`.
- Answers 204 when nothing is announced. Workers then keep what they have.
- Set from one Terraform variable, `worker_release` (an object of version, URL and sha256, validated: semver, an
  https URL on `github.com/<this repo>/releases/download/`, 64 hex). It is passed as env `FLEET_WORKER_RELEASE`.
  Changing it is a reviewed plan: `infra-reviewer`, then the maintainer, as today.
- The broker validates the env value at startup and refuses to start on a malformed one, the same as
  `FLEET_MAX_RESULT_BYTES`.

### 4. A stable launcher on the machine (`start.ps1` becomes small; the logic moves to `run.ps1`)
The Start-menu shortcut runs `start.ps1`, which rarely changes. It:
1. Reads `config.json` and the token. If the token is unreadable, it stops as today.
2. Asks `GET /worker-release`, with a 10 s timeout.
3. If the announced version differs from the installed one (`app\version.txt`):
   - downloads `app_url`, but only from `github.com` or `objects.githubusercontent.com` after redirects;
   - checks the sha256 against the broker's `app_sha256`;
   - unpacks into `app-<version>\` with path guards;
   - installs the requirements with `--require-hashes`, and the wheel into a new venv `venv-<version>`;
   - then switches `current.txt` to the new version.
   - Downgrades are allowed: that is the rollback.
4. Runs `app-<current>\run.ps1 -Runner <choice>`. That is today's start logic: Ollama, the worker window, Ctrl+C.

On any failure in step 2 or 3 (offline, 5xx, a hash mismatch, a disk error):
- it logs one line, keeps `current.txt` as it was, and runs the installed version;
- a half-written `app-<v>` or `venv-<v>` is deleted;
- it keeps the last two versions and deletes older ones.

Changing `start.ps1` itself still needs an installer build, so it is kept to these steps and the tests pin its
shape.

### 5. Colab
- The notebook's config cell gains `WHEEL = "announced"` (the new default). It reads `/worker-release` with the
  notebook's worker token and installs the bundle's wheel and requirements after checking `app_sha256`.
- Pasting a `WHEEL_URL` and `WHEEL_SHA256` still works and wins.

### 6. Out of scope
- The PC worker (`scripts/pc-worker.ps1`), which runs from the repo checkout.
- Homelab VMs: Ansible pins the wheel, and a later change can read the same announcement.
- Updating the uv and Python pins inside a release.
- Changing the model pins (Ollama, the model): those stay in the installer's pins and change with an installer
  build. Releases that need them say so.

## Trust
| Attacker controls | Can they make machines run new code? |
|---|---|
| GitHub release pipeline only (the HashiCorp case) | No, for tampering after the build: the broker's announced sha256 doesn't match their new file. A build-time compromise (a poisoned build dependency or runner) yields a zip with valid provenance from the right workflow and tag; only the maintainer's local rebuild of the tag, compared by sha256 before announcing (runbook), catches it. |
| The broker's Cloud Run config only | No: the URL must be this repo's GitHub releases, and only content with the announced hash installs. They could announce an older real release, a forced downgrade. That's accepted: every old release was reviewed. |
| Both, or the maintainer's Terraform plus GitHub | Yes. Same as today's manual installer. |
| A network attacker | No: HTTPS to both, and the hash check |

Each update is one reviewed `terraform apply`. The maintainer's release steps become:
1. tag;
2. copy the version and the app zip's sha256 from the release page into `worker_release`;
3. plan, review and apply.

## Failure handling
| Case | Behaviour |
|---|---|
| Broker unreachable or 5xx | Run the installed version; one log line |
| 204, nothing announced | Run the installed version |
| Download fails, or the hash differs | Delete the partial download; run the installed version; the log names the expected and the actual hash |
| The new venv fails to install | Delete it; run the installed version |
| The new version crashes at start | The next start still runs it, because the announcement decides. The fix is a rollback announcement. Optional: after 3 consecutive start failures, the launcher runs the previous version and says so. |
| `auto` finds no runnable kind | The worker exits with each kind's reason |

## Testing
- **Worker (pytest):**
  - `auto` expands to the non-test runners;
  - a missing model server drops `pass1` and keeps `render`;
  - all dropped exits with the reasons.
- **Broker (pytest):**
  - `/worker-release` needs a worker token;
  - it answers 200 with the announcement or 204;
  - a malformed `FLEET_WORKER_RELEASE` refuses startup;
  - the Terraform variable's validation is tested in `test_gcp_stack.py`.
- **Release workflow:**
  - the bundle is deterministic (built twice, same hash);
  - it holds exactly the listed files;
  - no `broker_url` or token is in it.
- **Launcher (pwsh, run in the existing installer tests; CI's windows-console job):**
  - update to a new version;
  - rollback to an older one;
  - a hash mismatch keeps the old version;
  - offline keeps the old version;
  - a redirect to a non-GitHub host is refused;
  - path traversal in the zip is refused;
  - only two versions are kept.
  Each test runs against a local fake broker and file server.
- **One real update, by the maintainer:** announce 0.0.12, start the laptop worker, see it update and lease a
  render job. Then announce 0.0.11, and see it roll back.

## Migration
- One last installer build (the version that brings the launcher) goes to the laptop by hand. After that, updates
  arrive by announcement.
- Existing `pins.json` values move to `config.json` when that installer runs.
