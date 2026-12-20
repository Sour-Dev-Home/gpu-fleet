# 0125. CI runs the worker and tooling tests on Windows

**Status:** Proposed
**Date:** 2026-12-20

## Context
The worker ships as a pip package for native Windows, and the laptop and desktop workers run there. In one night
(2026-12-19/20) three bugs surfaced that Linux CI cannot see: `.sh` steps crashed on Windows with WinError 193; `npm`
had to be `npm.cmd` because CreateProcess appends only `.exe`; and ruff EXE001 fired only on Linux. The only
Windows jobs ran the Ctrl+C and launcher tests (ADR 0044, 0095); the rest of the worker suite ran on Windows only
when the maintainer ran it by hand.

## Decision
1. Windows jobs in `ci.yml` on `windows-latest`, on every pull request and push to main, with pwsh as the
   shell and the same pinned checkout, setup-python and setup-uv actions as the Linux jobs. `contents: read` only.
2. Two parallel jobs: `windows-worker` runs the whole worker suite (`uv run --project worker pytest worker`) and
   `windows-scripts` runs `scripts/tests`, each with uv's cache. `test_alert_contact_point.py` is left out by path
   because it runs a real `docker compose config`. The other Docker and PostgreSQL tests use stub programs and run.
   `scripts/tests` runs serially: under pytest-xdist the two fleet-lock tests in `test_installer_install.py`
   failed, because they contend for one machine-wide lock.
   uv is installed from the hash-pinned `.github/ci/requirements.txt` (as `windows-console` does), not the latest
   setup-uv, and there is no cache: a cache would key on a lockfile that does not pin uv or pytest, and the worker's
   dependencies download in well under the job's budget. Add one if the runs show the install is the slow part.
   `scripts/tests/test_workflow_pins.py` fails if any workflow action is not pinned to a 40-character SHA or any
   checkout lacks `persist-credentials: false`.
3. The two jobs are not required checks yet. After the first green runs the maintainer adds `windows-worker` and
   `windows-scripts` to the `main` ruleset; until then a Windows failure can land after auto-merge. `ship-pr.sh`
   waits up to 40 min (`CI_WAIT_POLLS`, was 20) so it still watches them, and reports a failure if it sees one.
4. `windows-console` (Ctrl+C and launcher tests) stays as it is. Its tests also run inside the new jobs
   (`worker/tests/test_windows_console.py`, `test_installer_update.py`), so they run twice; the old job is the one
   that fails when they are skipped. Fold it in (drop it, and add the no-skips check to the new jobs) once the new
   jobs are required checks and have been stable.
5. It does not run `scripts/check.sh` (Docker, PostgreSQL, Terraform, images). Linux stays the full check.
6. A test that cannot run on Windows says why in its own `skipif` reason; none is deselected one by one in the job.

## Consequences
- A Windows-only break in the worker or its tooling fails the PR instead of the next night's run.
- Measured on the maintainer's Windows desktop before this change: worker 1645 passed, 6 skipped (142 s);
  `scripts/tests` 1607 passed, 2 skipped (about 10 min serial). The runner's time is not yet measured, hence the
  20 min timeout; tighten it after the first runs.
- The repo is public, so Actions minutes are free; on a private repo Windows bills 2x (about 25 to 30 billed minutes
  per run by the serial figures).
- The 2 skips in `scripts/tests` are intentional (the real Ctrl+C handler registration is covered by
  `windows-console`).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Windows on every PR | Nightly only | Minutes on every PR and a slower queue behind the Linux jobs; in exchange a Windows break is found before merge, while the change is fresh | The repo goes private and the quota bites, or the job passes in well under a minute of value (never fails) for months |
| Worker plus `scripts/tests` | The full `check.sh` on Windows | No Terraform, tflint, Trivy, images, or PostgreSQL-backed broker tests on Windows (Linux has them; they are not platform-specific); in exchange no Docker on the runner, which Windows runners cannot run as Linux containers anyway | A Windows-specific bug appears in the broker, review app or an image build |
| Windows minutes spent (free on public) | Skipping them to save quota | Nothing today; on a private repo about 2x the minutes | The repo becomes private, or runs exceed 10 min median |
| Serial `scripts/tests`, in its own job beside the worker job | pytest-xdist (3.5 min locally, but 2 lock tests failed) | A slow job (about 10 min on the desktop; wall time is the longer of the two jobs) | The runner shows it over 10 min: then run `test_installer_install.py` alone and the rest under `-n` |

## Alternatives considered
- Matrix over the Linux job: duplicates the Postgres service and Terraform steps that Windows cannot use.
- Self-hosted Windows runner: the maintainer's own machine, which is the thing we want an independent check of.
