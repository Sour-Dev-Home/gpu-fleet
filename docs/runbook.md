# Runbook

One section per operation: when to do it, the steps, what you should see, and when it was last drilled. Long
procedures are linked, not copied, so there is one place to fix. `tf` means `./scripts/tf-fleet.ps1` (from the repo root; or
`../../../scripts/tf-fleet.ps1` from `infra/gcp/fleet`), which adds the vault secrets and the live flags
`grafana_export=true` and `worker_token_registry=true` ([ADR 0032](adr/0032-live-stack-flags-in-one-wrapper.md)).
**Never run a bare `terraform plan` or `apply` in `infra/gcp/fleet`: the flags default to false, so it plans a teardown
of the Grafana export and the token registry.** See the stack's [README](../infra/gcp/fleet/README.md). `$url` is `tf output -raw service_url`. Secrets are
never typed on a command line: use the vault ([secrets.md](secrets.md)). The AWS stack (`infra/aws/fleet`) has its own
wrapper, `./scripts/tf-aws.ps1` (same verbs: `plan "-out=tfplan"`, `apply tfplan`, `output`), which loads its three vault
secrets and keeps the same apply gates ([ADR 0064](adr/0064-aws-stack-wrapper.md)).

## The kill switch: budget drill, flood drill, restore

**When.** After the first deploy, after any change to the switch, its IAM or its ingress (it cuts public access for a
minute or more, so do it when nobody depends on the broker). Also to restore after a real trip.

**Steps.** The full text is in [infra/gcp/fleet/README.md](../infra/gcp/fleet/README.md), "Kill switch" and "Flood alert".
- *Budget drill:* `gcloud pubsub topics publish fleet-budget --message='{"costAmount": 21, "budgetAmount": 20}'`
- *Flood drill:* publish to `fleet-flood` an open incident for the 4xx policy with `started_at` set to the current epoch
  seconds (the README has the exact lines; an older or undated message is ignored on purpose, ADR 0028).
- Wait up to a minute, then check from outside (a GET, not a bodyless POST, which Google answers with 411 before IAM).
- *Restore:* find and fix the cause first (a flood? the bill), then `tf plan` (expect only the public binding
  `google_cloud_run_v2_service_iam_member.public` to add), have the plan reviewed (`infra-reviewer`, then the
  maintainer), then `tf apply`. Any apply restores access, even an unrelated one: stop and look if you did not intend it.

**Expected.** `curl.exe -i "$url/nope"` answers Google's HTML `403` instead of the broker's JSON `404`; the killswitch logs
(`gcloud run services logs read fleet-killswitch --region us-central1`) say `budget reached: public access removed` or
`flood alert: public access removed`; an email arrives for the IAM change. "Removed" in the log is not "enforced at the
edge": allow about 90 seconds more (ADR 0024). After the restore the edge answers the broker's `404` JSON on `/nope`.

**Close-out drill (phase 9, decided 2026-12-04).**
- [ ] Re-drill both paths **after 2026-12-25**: the Google welcome credit ends then, so the budget's numbers change, and
      the 2026-11-26 drill predates the image and registry changes.

**Last drilled.** Budget path: 2026-11-26, a real billing notification, passed (published 19:34:21 UTC, edge 403 at
19:36:39, restored 19:41:21). Flood path: 2026-11-26, a fake incident, passed (edge 403 in about 90 s). Both in
[ADR 0024](adr/0024-budget-kill-switch.md). Not re-run since later changes to the broker's image and registry.

## Revoking a worker token

**When.** A token leaked, a worker is retired, or a volunteer leaves.

**Steps.** Registry procedure: [secrets.md](secrets.md) "Named worker tokens" and the GCP README "Revoke one token".
0. Once, after the ADR 0058 change merges and BEFORE the first `registry.ps1` run: apply the `job.tf`
   `deletion_protection = true` change with a normal `./scripts/tf-fleet.ps1 plan "-out=tfplan"` (review it) and
   `./scripts/tf-fleet.ps1 apply tfplan`. Until then the live job lacks the protection, the plan shows `fleet-job (update)`,
   and `registry.ps1` refuses with "touches more than the registry version: fleet-job (update)".
1. To replace the device's token in the same step, make the new one first (`scripts/new-worker-token.ps1 -Name <new>
   -Clearance ...`): one version, one roll, and the device is never without a valid token for its next run.
2. `./scripts/registry.ps1 remove <name>[,<name>...]` (a new token is a separate `add` run, so revoke first
   when it is urgent). It reads the registry the broker serves (the version pinned in `scripts/tf-fleet.ps1`, never the
   vault's `FLEET_WORKER_TOKENS` copy, which is no longer read and may be stale), prints the changes and asks to
   confirm, adds the new version through stdin, moves the pin, reads the live image digests and plans
   ([ADR 0058](adr/0058-registry-script.md), [ADR 0045](adr/0045-pin-the-worker-registry-version.md)). It refuses
   unless the plan's only change is the registry version on `fleet-broker`, and prints "plan OK". It never applies and
   never commits.
3. Have the plan reviewed (infra-reviewer), `./scripts/tf-fleet.ps1 apply tfplan`, and ship the one-line pin change as
   a PR. Urgent (a leaked token): apply at once, then do step 4 at once: until the pin's PR merges, a plan from `main`
   still names the old version, and only a disabled old version keeps that plan from trusting the leaked token again.
   Merge the pin's PR before any other plan.
4. Disable then destroy the old secret versions, never the pinned one (a pin set back to an old version would trust
   the revoked token again), and `Remove-Secret -Vault fleet -Name FLEET_WORKER_TOKEN_<NAME>`.

**If a run is refused or interrupted.** `registry.ps1` adds version N+1 before it plans, so a stop leaves N+1 unserved.
- Refused (it printed "Refused"): the pin is already back at N and `tfplan` is deleted. Read why, then
  `gcloud secrets versions disable N+1 --secret=fleet-worker-tokens` and `gcloud secrets versions destroy N+1
  --secret=fleet-worker-tokens`. If `git diff scripts/tf-fleet.ps1` still shows a changed pin: `git checkout -- scripts/tf-fleet.ps1`.
- Killed or window closed mid-run: the pin may be left at N+1 (unserved) and a half-written `tfplan` may exist. Run
  `git checkout -- scripts/tf-fleet.ps1`, delete `infra/gcp/fleet/tfplan`, then disable and destroy N+1 as above, never N.
  If you do not remember which version is N+1, the broker's served one is N: `gcloud run services describe
  fleet-broker --region <region> --format=json` (`us-central1` unless `region` was changed) (the `FLEET_WORKER_TOKENS` secretKeyRef key).
- Urgent revoke while the kill switch has fired (the broker's public invoker, `allUsers`, was removed): a plan from
  `registry.ps1` would re-add it, so it refuses ("touches more than the registry version"). Keep version N+1, set the
  pin to N+1 by hand, and plan only the broker: `./scripts/tf-fleet.ps1 plan "-out=tfplan"
  "-target=google_cloud_run_v2_service.broker[0]"`. A targeted plan leaves the invoker binding out; check that its only
  change is the `FLEET_WORKER_TOKENS` version, apply `tfplan`, and restore the edge only when the incident is over.
  The refusal warning's advice to disable and destroy N+1 does not apply here: keep N+1, it is the version you serve.
- The next run refuses on its own while N+1 is enabled ("newest enabled version is N+1") or the pin and the served
  version differ; that is the cue to do the steps above, not to force it.
If the leaked token's clearance included footage, also check the broker logs and the bucket for what it leased.

**Expected.** Within seconds of the new revision serving, requests with the old token get `401 bad or missing worker
token` and that worker stops (by design, ADR 0007: a 401 stops it loudly); other workers keep working.

**Last drilled.** 2026-11-29, passed. 300 `smoke-v1` jobs, two workers on the PC: one with the `pc` token, one with
the `colab` token (Colab had no GPU free, and the token, not the platform, is under test). Registry version 2
(`pc` + `colab2`) added 18:30:30 UTC; the colab token kept working until the roll; new revision serving 18:31:14;
the colab-token worker got 401 at 18:31:30 (16 s) and exited; the `pc` worker kept polling with no 401; 300 of 300
jobs done, none lost. Old version disabled, then destroyed. Found: the bare `services update` refusal (step 3, fixed
here) and `--upload-inputs` failing with `aws login` credentials (ADR 0031 amendment). Not yet seen: the Colab
notebook's own reaction to a 401.

## Adding a contributor

**When.** Someone in the trusted circle offers a Windows 10/11 PC with an NVIDIA or AMD GPU of 8 GB or more
([ADR 0044](adr/0044-contributor-mode.md)). Only `open` work goes to them (Q150).

**Steps.**
1. The broker must run the ADR 0044 image or later: an older one refuses a registry with `max_leases` and stops.
2. Make the invite: `./scripts/new-invite.ps1 -Name <name> -BrokerUrl <broker URL> -OutFile ./<name>.fleetinvite`.
   It prints the registry entry with `"max_leases": 1`; the token is in the vault as `FLEET_WORKER_TOKEN_<NAME>`.
3. Add the entry and roll: `./scripts/registry.ps1 add <name>[,<name>...] -Clearance open -MaxLeases 1`, then steps 3-4 of
   "Revoking a worker token" (apply the reviewed plan, ship the pin; several invites per roll). The tool reads the
   token from the vault in memory; the entry printed by `new-invite.ps1` is not pasted anywhere.
   **If a run is refused or interrupted**, follow that subsection under "Revoking a worker token": restore the pin,
   delete `tfplan`, then disable and destroy the unserved version N+1 (killed windows included).
4. Once per worker release, build the installer: `./scripts/build-installer.ps1 -Version <x.y.z> -BrokerUrl <broker
   URL> -ResultsHost <bucket>.s3.amazonaws.com` (needs `gh auth login`); it prints the zip's SHA-256. The
   `-BrokerUrl` must be the same text as the invite's: the installer refuses an invite whose URL differs. The zip
   carries that release's app bundle `fleet-worker-app-<x.y.z>.zip` (ADR 0095), so it needs a `worker-v0.0.13` tag
   or later; after that, the contributor's machine updates itself to the release the broker announces ("Releasing a
   worker update" below), and a new installer is needed only when `start.ps1`, the model or the Ollama pins change.
5. Send the zip and the invite privately (not a shared channel), with the zip's SHA-256; delete your copy of the
   invite. Tell them: unzip, put the invite next to `install.cmd`, double-click it (Windows asks to confirm a
   downloaded file); about 8 GB is downloaded on the first run; "Fleet - contribute GPU" in the Start menu; Ctrl+C
   to stop (if nothing happens, text in the window is selected and Ctrl+C copied it: press Esc, then Ctrl+C again;
   Ctrl+C twice stops at once). To remove it: "Fleet - uninstall" in the same Start menu folder.
6. Have `open` work queued (the Sintel shots, CC-BY) and watch it with `fleet-progress <batch> --watch`.

**Expected.** Their name appears in the batch's worker list holding at most one job at a time. After 20 minutes
without work their window says it stopped.

**Known limit.** After a closed window, the next start stops Fleet's own leftover Ollama on port 11535, but not its
runner processes on other ports (decision 6, ADR 0044). That session may then load the model partly on the CPU
(slower shots; the window shows a warning). When that session ends (Ctrl+C or idle, not a closed window),
`Stop-PrivateOllama` stops every process running from `FleetWorker\ollama`, runners included, so the next one
starts clean.

**Model updates.** The model is pulled by tag, and `start.ps1` does not pull again a tag it already has. If upstream
re-publishes the tag, or `models.lock` moves to another model, the contributor must uninstall and reinstall.

**What the installer leaves (ADR 0095).** In `%LOCALAPPDATA%\FleetWorker`: `config.json` (the broker URL, results
host, model and Python pins), `token.dpapi`, `app\` (the stable launcher `start.ps1`, `uninstall.ps1`,
`FleetInstaller.psm1`; the Start-menu shortcuts point here), one or two versions side by side as `app-<v>\` (the
unpacked bundle, `bundle.sha256` written last) and `venv-<v>\`, `current.txt` (the version that runs; a version
counts only when complete), `ollama\` and `logs\`. The shortcut runs `start.ps1` with `-Runner auto`: every job kind
the version can set up (pass 1 and render today); `-Runner pass1` (or `render`, `pass1,render`) restricts it.

**Last drilled.** Never with a real contributor. The installer itself: see "Testing the installer in Windows
Sandbox" below.

## Releasing a worker update (ADR 0095)

**When.** A worker change is merged to `main` and the installed workers (the laptop, contributors) and the Colab
notebook should run it. Nothing is installed by hand: each of them checks the broker's announcement when it starts.
The PC is not one of them: it runs the worker from the repo checkout (`scripts/pc-worker.ps1`), so it runs whatever
that checkout holds.

**Steps.**
1. Bump `worker/pyproject.toml` (and `uv lock` in `worker/` and `broker/`), merge, then tag `worker-vX.Y.Z` on
   `main`. The release workflow builds the wheel and the app bundle `fleet-worker-app-X.Y.Z.zip`, their `.sha256`
   files and an attestation for each.
2. Download the zip and check where it came from (after `git fetch --tags`, so the local tag is the pushed one):
   `gh release download worker-vX.Y.Z -R Sour-Dev-Home/gpu-fleet -p 'fleet-worker-app-*'`, then
   `gh attestation verify fleet-worker-app-X.Y.Z.zip -R Sour-Dev-Home/gpu-fleet --source-ref refs/tags/worker-vX.Y.Z --source-digest "$(git rev-parse 'worker-vX.Y.Z^{commit}')" --signer-workflow Sour-Dev-Home/gpu-fleet/.github/workflows/release-worker.yml`.
   All four flags matter: without them, an attestation made by any workflow on any branch of the repository passes
   (someone with write access could attest and upload a hostile zip). `sha256sum fleet-worker-app-X.Y.Z.zip` must
   match the release's `.sha256`.
3. Rebuild the tag yourself and compare: the attestation proves where the zip was built, not that the build was
   clean. In Git Bash (Windows PowerShell 5.1 mangles a binary pipe), from the repo root:
   `git archive --format=tar worker-vX.Y.Z | docker run --rm -i ghcr.io/astral-sh/uv:python3.11-bookworm-slim@sha256:4f5d923c9dcea037f57bda425dd209f3ec643da2f0b74227f68d09dab0b3bb36 sh -c 'mkdir /s && tar -x -C /s && cd /s && uv build -q --wheel --require-hashes --build-constraint .github/ci/build-constraints.txt --out-dir dist worker && python scripts/build_app_bundle.py --version X.Y.Z --wheel dist/fleet_worker-X.Y.Z-py3-none-any.whl --out dist && cat dist/fleet-worker-app-X.Y.Z.zip.sha256'`.
   It prints the bundle's SHA-256, which must equal the release's. Build on Linux from `git archive`, as here: a
   wheel built on Windows, or from a folder mounted into the container, holds different zip metadata and never
   matches (checked 2026-12-08 against the worker-v0.0.12 wheel: only this way matched). A mismatch means the
   release is not what the tag builds: don't announce it. The image's digest stays as it is on purpose: the image
   only runs the build, whose backend the build constraints pin by hash, and a fixed image keeps rebuilds
   comparable. Dependabot can't see it here. Change it only when a rebuild of a release that matched before stops
   matching, or the image is withdrawn; then re-check against the last release before announcing a new one.
4. Put the version and that SHA-256 in `worker_release` in the git-ignored tfvars of `infra/gcp/fleet` (the
   `app_url` is `https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/worker-vX.Y.Z/fleet-worker-app-X.Y.Z.zip`;
   Terraform refuses any other).
5. `terraform plan`, review it with the `infra-reviewer` agent, and the maintainer applies. The broker now answers
   `GET /worker-release` with that release.
6. Workers update on their next start: an installed worker downloads the bundle (GitHub's release hosts only), checks
   the SHA-256, builds `venv-X.Y.Z` beside the running version, then switches `current.txt`. The notebook installs
   the announced bundle in its last cell. A running worker is never interrupted: restart it to update now.

**Rollback.** The same steps with the older version's values: the launcher allows downgrades, and a version still
kept on the machine (the last two) switches without a download. Bundles start with 0.0.13, so 0.0.13 is the oldest
version that can be announced. **Nothing announced:** `worker_release = null`; the broker answers 204 and every
machine keeps what it has.

**Reading `logs\update.log`.** One line per start, newest last, `<date> <message>`:
- `Updated from 0.0.13 to 0.0.14.`: the new version installed (or a kept one switched to) and runs.
- `Up to date (0.0.13).`, `No update announced; starting 0.0.13.`: nothing to do.
- `Update to X.Y.Z failed (<reason>); starting <v>.`: the download, the hash or the venv failed; the half-made
  version was deleted and the installed one runs. A hash mismatch means the announced hash and the release's bytes
  differ: check step 2.
- `Could not check for updates (<reason>)`, `Update skipped (<reason>)`: the broker was unreachable or its answer
  was malformed; the installed version runs.
- `Could not read current.txt`: run `install.cmd` again; the launcher never reinstalls on its own.

**Expected.** The laptop's window shows `Updated from <old> to <new>.` once, then the usual start; the broker's
worker list shows it leasing jobs.

**Last drilled.** Never. The maintainer's first real update fills this in: install 0.0.13 on the laptop with the
last manual installer, announce 0.0.13 (`Up to date (0.0.13).`) and let it lease a render job; later announce 0.0.14, then 0.0.13 again, and it rolls back (0.0.11 has no app bundle, so it
can't be the rollback target).

## Testing the installer in Windows Sandbox

**When.** Before the first invite of a new worker release, or after any change to `installer/windows/`. CI's `windows-console`
job runs `worker/tests/test_windows_console.py` (real console events, both PowerShells) on every PR and fails if
they are skipped; a person's keypress still needs this drill. Windows
Sandbox is a disposable Windows VM (wiped on close): it shows what a stranger's clean PC does with the zip, which
unit tests on a developer PC cannot (no Python, no Ollama, no settings of yours).

**Steps.**
1. Once per PC: `dism /online /enable-feature /featurename:Containers-DisposableClientVM /all` in an admin
   terminal, then reboot (Windows 10/11 Pro; `Enable-WindowsOptionalFeature` fails with "Class not registered" in
   pwsh 7).
2. A throwaway contributor `sandbox`: "Adding a contributor" steps 2-4, with `-BrokerUrl` read from
   `gcloud run services describe fleet-broker --region us-central1 --format='value(status.url)'` for both the
   invite and the zip. The registry entry is `open` only with `"max_leases": 1`.
3. A `.wsb` file: networking on, vGPU off, 6144 MB, and one writable mapped folder holding the zip and the invite.
   Writable: the installer deletes the invite after importing it.
4. Queue 5 open smoke jobs for the Sandbox's tiny model: `fleet-enqueue --demo 5 --data-class open --prompt-version
   smoke-v1 --model qwen3:0.6b --batch sandbox-drill --upload-inputs <bucket>` with the **cloud** admin token
   (`FLEET_CLOUD_ADMIN_TOKEN` in the vault; `FLEET_ADMIN_TOKEN` is the local stack's and gets a 401).
5. In the Sandbox: extract the zip, move the invite next to `install.cmd`, run `install.cmd -TestMode` from a
   Command Prompt (`-TestMode`: no GPU check, the smoke runner on `qwen3:0.6b`). Then start with
   `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%LOCALAPPDATA%\FleetWorker\app\start.ps1" -TestMode`.
6. The checks: no `.fleetinvite` left; `dir %USERPROFILE%\.local\bin` and `reg query HKCU\Software\Python` find
   nothing; 5 jobs done; Ctrl+C once shows "Finishing the shot in hand" within a second and stops; Ctrl+C twice,
   and Ctrl+Break, print "Stopped now"; `tasklist /fi "imagename eq ollama.exe"` finds none after each stop. Then a
   junction trap: `mklink /J "%LOCALAPPDATA%\FleetWorker\logs\trap" "%USERPROFILE%\canary"` (with a file in
   `canary`), "Fleet - uninstall" from the Start menu: FleetWorker is gone and the canary file is not.
7. Revoke `sandbox` ("Revoking a contributor"): with ADR 0045, every registry change is a pinned version and a
   reviewed plan, so there is no drift to clear afterwards.

**Last drilled.** 2026-12-02 with worker 0.0.6: passed for install (every pin, invite deleted, nothing outside
`FleetWorker`), 5/5 jobs on the live broker (2.6 s cold, then 0.7 s), Ollama stopped after every exit, and an
uninstall that did not follow the junction. Failed on Ctrl+C: an idle worker took up to a minute to notice it, the
window never showed "Finishing the shot", and Ctrl+Break opened PowerShell's debugger. Fixed in worker 0.0.7
(`Stopper.sleep` waits in 0.5 s slices; `Register-FleetCtrlHandler`); `worker/tests/test_windows_console.py` now
sends console events on Windows (`GenerateConsoleCtrlEvent`, not a keypress: only a person at a real window can
press one).

Re-drilled 2026-12-02 with worker 0.0.7: passed. Install on 5.1 with native stderr (the ADR's stderr check), 5/5
jobs (1.8 s cold, then 0.6-0.8 s); Ctrl+C once shows "Finishing the shot in hand" and stops, twice prints "Stopped
now", Ctrl+Break stops with no debugger. One trap, Windows' own: with text selected in the window (as after copying
output), Ctrl+C copies it and does not stop Fleet; a second Ctrl+C does. It cost an hour of bisecting here, so step
5 of "Adding a contributor" now says so.

## Revoking a contributor

**When.** They leave, their invite was forwarded or leaked, or their results look wrong.

**Steps.**
1. Delete their entry and roll: "Revoking a worker token" above. Then `Remove-Secret -Vault fleet -Name FLEET_WORKER_TOKEN_<NAME>`.
2. If their results look wrong: list their jobs with `fleet-timeline <batch>` (the bars are per worker) and do not
   use those results. `fleet-enqueue --requeue JOB_ID` takes back only their dead jobs: a done job's result cannot
   be replaced yet (first-stored-wins, ADR 0025). There is no quarantine yet (ADR 0044): if this happens, the
   quarantine work starts (spec section 6).

**Expected.** Within seconds of the new revision serving, their worker exits with status 4 and their window says
"This invite is no longer valid; ask for a new one." Uninstalling does not revoke: the entry stays live until
removed.

**Last drilled.** Never with a contributor; the roll itself is drilled under "Revoking a worker token".

## Rotating admin and worker tokens

**When.** Routine (notebook tokens after each run, per [secrets.md](secrets.md) "Notebooks"), or a suspected exposure.

**Steps.**
- *Named worker token (the normal case now):* make a second entry (`new-worker-token.ps1 -Name pc2 ...`), add it to the
  registry, move the worker to it, then revoke the old one (section above).
- *Admin token:* the `-previous` overlap, *Rotation with the overlap* below: put the current value in
  `fleet-admin-token-previous`, add the new value to `fleet-admin-token`, then in one plan set `admin_token_version`
  (and `worker_token_version` in the legacy setup) to the new number together with
  `TF_VAR_rotation_in_progress=true`, switch the callers, set the flag back to false and apply, then disable and
  destroy the superseded versions (the free tier holds 6 active versions). The numbered list below is the one source.
- *Leaked, not routine:* skip the overlap and replace at once ([secrets.md](secrets.md) "Rotating broker tokens").
- *Grafana tokens* (90-day expiry): GCP README "Rotating the Grafana tokens": add the version, bump
  `grafana_token_version` in `$LiveVars`, plan, review, apply.

**Expected.** During the overlap both tokens work; afterwards only the new one does. Check stored secret bytes as in
step 4 of the GCP README (`44 True`): a stray newline makes the broker reject its own workers.

**Admin token pinned to a version (ADR 0126).** The broker reads `fleet-admin-token` at the version in
`admin_token_version` (the Grafana token and the legacy worker token have `grafana_token_version` and
`worker_token_version`, rotated the same way), so a new secret version reaches a revision only through a plan. The
variable defaults to `latest`; the live stack pins `admin_token_version=2` and `grafana_token_version=1` in
`$LiveVars` in `scripts/tf-fleet.ps1` (2026-12-20). `worker_token_version` is unused while the worker token registry
is on. The rotation procedure is the one below, *Rotation with the overlap*; there is no other.

*First-time pinning* (done 2026-12-20; the procedure for any newly pinned secret). Run `gcloud secrets versions
describe latest --secret=<secret> --format="value(name.basename())"` and pin that number (it is exactly what `latest`
serves now; a text sort of version names would put 9 after 10). The plan must show only the version strings and one
new revision; anything else, stop.

*Rotation with the overlap (one procedure).*
1. Put the old value into `fleet-admin-token-previous` (a new version; the legacy worker token likewise into
   `fleet-worker-token-previous`).
2. Add the new value as a new version of `fleet-admin-token` (32 random bytes from the vault, no newline, via stdin).
   Note the version number.
3. Only after step 1 (with no `-previous` version the new revision cannot start): in `$LiveVars` in
   `scripts/tf-fleet.ps1` set `admin_token_version=<n>` (and `worker_token_version` in legacy mode), set
   `TF_VAR_rotation_in_progress=true` in the shell, then `tf plan "-out=tfplan"`: one plan, showing the version
   strings, the `-previous` env refs and one new revision.
4. Review: `infra-reviewer`, then the maintainer; `tf apply tfplan`.
5. Move the callers (`FLEET_ADMIN_TOKEN` in the vault, then each tool that uses it); an authenticated admin call works
   with the new value and still with the old one through `-previous`.
6. Turn `rotation_in_progress` off; plan and apply (the `-previous` refs go); an admin call with the old value gives 401. The broker has no read-only admin
   endpoint (all are POST), and auth runs before the handler, so use `POST /jobs/rotation-check/cancel` (any unknown id of 1-200 characters from `A-Za-z0-9._:/+@-`, or a valid token gets 422): 401 means the
   old token is rejected, a 404 means it still works. `/lease` proves nothing for admin tokens (it never accepts them);
   use it only for the old legacy worker token.
7. Disable the old version, wait one day, destroy it, never the pinned one. Ship the pin change in a PR the same day.

*Rollback.* Before the old version is disabled, roll back by setting the pin back to the old number, then plan and
apply. Disabling the old version ends rollback: earlier revisions that reference it cannot start. If a pin points at
a disabled version and the revision fails, `gcloud secrets versions enable N --secret=<secret>` and re-apply.

**Last drilled.** Never against the live broker; the overlap logic is unit tested. Local rotation steps are in
[secrets.md](secrets.md) and were not drilled either. Admin token pinned to a version: the pin variable is
written and tested, and the live stack pins admin 2 and Grafana 1 (applied 2026-12-20 with broker image dbbed33,
revision fleet-broker-00043); the rotation drill has not been done.

## Cloud Run rollback

**When.** A new revision misbehaves.

**Before rolling back past ADR 0130** (broker image dbbed33; the previous image was 5b58422, digest 08c1d4...):
older images ignore the `after_jobs` and `not_before` columns, so they would lease a waiting dependent job at once,
out of order. Check `fleet-agent list` for queued jobs with `after`, and cancel or wait them out first. The old code
reads rows as dicts and names its columns, so it starts and serves normally on the newer schema.

**Steps.** Roll forward to the old image, do not route traffic to an old revision:
1. List the previous images in the registry (`gcloud artifacts docker images list <registry path>`; the path is
   `tf output -raw registry_path`) and pick the last good digest.
2. Read the live digest first (next section) so the plan shows exactly the line you mean to change.
3. `$env:TF_VAR_broker_image = "<registry path>/broker@sha256:<old digest>"`, then `tf plan "-out=tfplan"`, review, `tf apply tfplan`
   (README step 8). Terraform makes a new revision from the old image.
4. Smoke test (README step 9): `/health` 204, `/nope` 404 JSON, `/lease` without a token 401.

**Since PR #58 (applied 2026-11-29).** With `worker_token_registry` true, Terraform destroyed the legacy single-token
secrets, so pre-registry revisions cannot start (their environment references destroyed secrets). Going back then means a
new revision with the flag set to false and the legacy secrets and their versions re-created first, not routing traffic to an
old revision. The text is in that PR's `infra/gcp/fleet/README.md`. Also never roll an image under a mismatched startup
probe (the old image has no `/health`, the new one no `/healthz`); both change in one apply (ADR 0029).

**Secret pins.** A revision also reads pinned secret versions (ADR 0126). To roll back a token, set the pin back to
the old number and apply, only while the old version is still enabled; see "Rotating admin and worker tokens",
*Rollback*. A disabled version cannot be read, so earlier revisions that reference it cannot start.

**Expected.** `tf plan` shows only the image (and its revision); the smoke test passes.

**Fast path: route traffic back to a previous revision (stop the bleeding first).** Only for a revision that still
starts (see the PR #58 caveat above), and Terraform will undo it at the next apply, so follow it with the roll-forward:
1. `gcloud run revisions list --service fleet-broker --region us-central1 --limit 5` and pick the last good one.
2. `gcloud run services update-traffic fleet-broker --region us-central1 --to-revisions <good-revision>=100`
3. Smoke test as above. Then do the roll-forward steps 1 to 4 so the state matches reality.
4. Undo by `--to-latest`.
Check first that the stack does not pin traffic (`tf plan` after step 2 should show the traffic block as the only drift).

**Last drilled.** Never (neither the roll-forward nor the traffic path). Phase 9 close-out: drill the traffic path
once on a harmless revision, and write the time to recover here.

## Cloud SQL point-in-time restore (into a scratch instance)

**When.** Never into the live instance first: a restore is drilled into a throwaway clone, and a real recovery clones
too, then switches the broker over deliberately. Drill after a schema migration lands, and once before relying on it.

**Steps.** The instance is `fleet` (backups daily, 7 retained, point-in-time recovery on, ADR 0021). Set the scratch
name once in the shell and use only the variable below, so a typo cannot patch or delete `fleet`:
`$scratch = 'fleet-scratch'`.
1. Pick a time in the last few days, in UTC, after the WAL covers it
   (`gcloud sql instances describe fleet --format="value(settings.backupConfiguration.transactionLogRetentionDays)"`).
2. `gcloud sql instances clone fleet $scratch --point-in-time "<UTC time, RFC 3339>"`. This makes a new
   instance; the live one is untouched. Takes about 10 to 20 minutes.
3. Set a password for a scratch user with gcloud (never in a file), connect with the Cloud SQL Auth Proxy
   (`connector_enforcement` is on, so a plain IP will not work) and compare row counts with the live database:
   `select count(*) from jobs;` and the same for each table the migrations created (`\dt`). They should match to the
   second you picked; check the latest `created_at` too.
4. **Delete the scratch instance at once:** `gcloud sql instances delete $scratch`. It is not in Terraform state,
   so nothing else will remove it. If the clone carries the API deletion protection flag, turn it off on the clone first
   (`gcloud sql instances patch $scratch --no-deletion-protection`). [NEEDS VERIFICATION on the first drill]

**Cost.** The clone is another db-f1-micro with 10 GB SSD: about $7.30/month, so $0.25/day, plus disk (about $1.70/month
for 10 GB, $0.06/day). A one-hour drill is a few cents; forgetting it for a month is about $9. Set a calendar reminder
for the delete.

**Expected.** The clone starts, row counts match, the delete succeeds. Record the clone time and the instance's size.

**Last drilled.** Never.

## Back up the Terraform state

**When.** Before every `apply` in a remote stack, and weekly until AWS is settled on the paid plan (ADR 0062). The
state lives in an S3 bucket in the account whose free plan ends about late January 2027.

**Steps.** `./scripts/backup-tf-state.ps1 -OutDir <folder outside the repo>` (or set `FLEET_STATE_BACKUP_DIR`). It runs
`terraform state pull` (read-only) for each remote stack, encrypts the output with age to the public recipient in
`.sops.yaml` (the private key is never touched), and writes `<stack>-<UTC timestamp>.tfstate.age`. It refuses a folder
inside the repository and never writes a plaintext file. It prints the size and SHA-256 of each file: note them, and copy
the folder to a second place (a USB drive or the cloud drive: the files are encrypted).

**Old backups.** Backups made with Windows PowerShell 5.1 from a UTF-8 console before the BOM fix start with a byte
order mark (`EF BB BF`); restore now strips it.

**Not covered.** `infra/aws/bootstrap` keeps its state in a local file (it creates the state bucket, so it cannot
use it) and is not backed up. Its few resources (the bucket and its settings) are recoverable by `terraform import`,
so a lost file costs an hour, not data.

**Restore (a last resort; drill it on a scratch backend first).** The script decrypts to a temp file outside any git
working tree, runs `terraform state push`, and deletes the temp file. Bytes are copied raw, so non-ASCII values survive.
1. Drill, in a scratch copy that cannot reach the live backend. Make a scratch folder outside the repo with
   `<scratch>/infra/<stack>` and `<scratch>/infra/modules`: copy the stack's `.tf` files and `.terraform.lock.hcl`
   but **not** its `.terraform/` folder (it still points at the live S3 backend), and copy `infra/modules/`
   alongside (stacks such as `infra/aws/fleet` use `../modules/private-bucket`, so a lone copy will not init).
   In the copy, delete the `backend "s3" { ... }` block (a local backend is then the default), then
   `terraform -chdir=<copy> init`. (Alternative: keep the block and run `init -reconfigure -backend-config="bucket=<a
   scratch bucket>" -backend-config="key=scratch.tfstate"`. Do not use `init -backend=false`: it keeps the saved
   backend and does not write local state while a `backend` block remains.) **Gate: `terraform -chdir=<copy> state list`
   must be empty before the push.** If it lists anything, stop: you are not on a scratch backend. Never the live backend.
2. `./scripts/backup-tf-state.ps1 -Restore -File <file>.tfstate.age -Stack <the copy> -Identity <your age key file>`.
   Then `terraform -chdir=<copy> state list` should list the stack's resources.
3. **Never push to the live backend unless the live state is lost.** `state push` overwrites it, and Terraform refuses
   a lower serial or different lineage unless forced (do not force it without reading why). If it is lost, run the
   same command with `-Stack` pointing at the real stack folder (initialised against the live backend), then `plan`:
   it should show no changes.

**Expected.** One line per stack with a size in the tens of KB.

**Last drilled.** Never (script written 2026-12-04, tests use stand-ins for terraform and age).

## Dated reminders

| Date | What |
|---|---|
| 2026-12-25 | The Google welcome credit ends: re-drill the kill switch (above), check the GCP budget numbers |
| 2027-01-15 | AWS decision deadline: upgrade in early January per [ADR 0062](adr/0062-keep-aws-on-the-paid-plan.md) |
| about 2027-02-24 | Grafana tokens expire (90 days): GCP README "Rotating the Grafana tokens" |

## Reading live image digests before an apply

**When.** Before any apply that is not about an image, so the plan does not roll an image back by accident.

**Automatic since Q16 (ADR 0058).** `./scripts/tf-fleet.ps1 plan ...` reads the three live digests itself
(`scripts/live-images.ps1`) and refuses to plan if any cannot be read or is empty. Set `TF_VAR_broker_image`,
`TF_VAR_killswitch_image` or `TF_VAR_job_image` (or pass `-var <name>_image=...`) only when you mean to change that image:
a variable you set is kept and not read. `apply tfplan` applies the saved plan and reads nothing. The manual reads below
remain for a plain `terraform` outside the wrapper.

**Steps.** Read the digest from the running service, never from a file you saved earlier:

```powershell
$live = gcloud run services describe fleet-broker --region us-central1 --format='value(spec.template.spec.containers[0].image)'
$env:TF_VAR_broker_image = $live
```

Do the same for the kill switch's own service (`fleet-killswitch`) and `TF_VAR_killswitch_image`. Then read `tf plan` for
any image line it changes. The passage is in the GCP README under step 8 in PR #58.

**Expected.** The plan shows no image change.

**Last drilled.** 2026-11-28: a stale saved digest file would have rolled the kill switch back to its pre-flood image; plan
review caught it (PR #58, `docs/research/phase-5.md`).

## Restoring a file after a killed `mutate.py`

**When.** `scripts/mutate.py` was killed or crashed (Ctrl+C, closed terminal, a hung or runaway mutant). It restores the
file in a `finally` block, which a hard kill skips, so the mutant can stay on disk.

**Steps.**
1. `git status --short` and `git diff --stat`: the file you mutated shows as modified.
2. `git checkout -- <the file>` (this discards every uncommitted change in that file, so commit or stash real work first).
3. Check nothing is left running: a mutant can leave a test process loop (`Get-Process python,uv` in PowerShell).

**Expected.** `git status --short` is clean for that file. A per-run `--timeout` (default 300 s) that kills the process tree
arrives with PR #58.

**Last drilled.** Never as a drill; see [ADR 0013](adr/0013-dev-tooling-scripts.md) for the script's contract.

## A Colab run, start to finish

**When.** A batch of jobs should run on a Colab GPU. It is an attended batch: keep the tab open.

**Steps.** The notebook's first cell and [ADR 0030](adr/0030-colab-notebook-workers.md) are the source of truth.
1. Open the current notebook:
   `https://colab.research.google.com/github/Sour-Dev-Home/gpu-fleet/blob/main/notebooks/fleet-worker.ipynb` (a copy
   saved earlier keeps its old code: the maintainer's had drifted to worker 0.0.5). Save it to your Drive as a private
   copy only to keep `RESULTS_HOST`.
2. In Colab (Pro, positive unit balance): runtime type GPU (T4).
3. Secrets panel: `FLEET_WORKER_TOKEN` (the `colab2` named token) and `FLEET_BROKER_URL`, Notebook access on for both
   ([workstation.md](workstation.md)).
4. Enqueue jobs from the PC with the admin token: `fleet-enqueue` against the cloud broker, `--data-class` given
   (`fleet-enqueue --upload-inputs <bucket>` puts the inputs there first, ADR 0031).
5. Set `RESULTS_HOST`, run the cells in order; the last cell prints `worker <version> installed (announced)`. Watch the
   worker's start line and its lease lines.
6. It exits by itself after 15 minutes without a job (`--idle-exit`) and stops claiming after 11 hours. Then disconnect the
   runtime and rotate the notebook token if the session was shared or long-lived.

**To pin a wheel instead.** On the PC: confirm there is a release wheel (`gh release list -R <repo>`), then
`gh attestation verify <wheel> -R Sour-Dev-Home/gpu-fleet --source-ref refs/tags/worker-vX.Y.Z --source-digest "$(git rev-parse 'worker-vX.Y.Z^{commit}')" --signer-workflow Sour-Dev-Home/gpu-fleet/.github/workflows/release-worker.yml`
(the same pins as announcing a release: only the release workflow on that tag can vouch for the wheel) and
`sha256sum <wheel>` (and of `requirements-colab.txt`); paste all four
`WHEEL_*` and `REQUIREMENTS_*` values into the config cell (not copied from the release page). They win over the
broker's announcement. A pasted wheel older than 0.0.13 does not know `FLEET_RUNNER=auto`: set `RUNNER` explicitly
(for example `"pass1,render"`), not `"auto"`.

**Expected.** The start line states the worker's declared capabilities and models; jobs go leased to done in seconds
(about 1.5-3 s warm for `smoke-v1`); results appear under `results/<data class>/` in the bucket; the worker ends with
"idle for 15m" and status 0. Jobs sitting queued with no lease means no worker declares their model or prompt version
(ADR 0015, the `fleet.jobs.unclaimable` gauge).

**Last drilled.** 2026-11-29: a T4 worker ran 5 `smoke-v1` jobs from the Cloud Run broker, passed; it waited about 2.5 minutes
at the start for an earlier killed session's leases to expire, and idle exit took 15m07s. Four defects found are fixed in
PR #58, `docs/research/phase-5.md`.

## PC worker on demand

**When.** Only for a test or a batch that needs the PC (`pc`, RX 9070): it is the maintainer's everyday machine and its
compute is needed for other work. The logon task stays installed but disabled. [ADR 0063](adr/0063-pc-worker-on-demand.md)
(supersedes [0059](adr/0059-pc-worker-at-logon.md), which ran it at every logon).

**On and off.**
- On: `Enable-ScheduledTask -TaskName 'Fleet PC worker'; Start-ScheduledTask -TaskName 'Fleet PC worker'` (type the vault
  password in its console).
- Off when the batch is done: `Stop-ScheduledTask -TaskName 'Fleet PC worker'; Disable-ScheduledTask -TaskName 'Fleet PC worker'`,
  then check `./scripts/pc-worker-autostart.ps1 -Status` shows no worker process (stopping the task can leave `fleet-worker`
  running; stop that process too). A job stopped mid-run is taken again by another worker when its lease expires.

**Steps.**
1. Once: Ollama running natively with `qwen3-vl:8b-instruct` pulled; `FLEET_WORKER_TOKEN_PC` in the `fleet` vault;
   `FLEET_BROKER_URL` and `FLEET_RESULTS_HOST` as environment variables or vault entries of the same names; `uv` on PATH.
2. Install once: `./scripts/pc-worker-autostart.ps1 -Install` (no admin), then `Disable-ScheduledTask -TaskName 'Fleet PC worker'`
   so it does not start at logon (ADR 0063).
3. Check: `./scripts/pc-worker-autostart.ps1 -Status` (task state, last run, worker process), and the minimized console in the
   taskbar. If the vault is locked, the console pops up and asks for its password: type it (once per logon). "Task running but
   the worker has not started" in `-Status` means it is waiting there. The task runs whatever the main checkout has at logon
   (`uv run --frozen`), so a branch switch or a pull changes the worker.
4. Stop it at once: close the console window (or "Off" above). Remove for good: `./scripts/pc-worker-autostart.ps1 -Uninstall`.

**Expected.** The console prints "Fleet PC worker: pass 1" and its JSON log lines; `fleet-progress` shows `pc` taking jobs.
**What it costs.** An idle worker sends one poll when the queue is empty, backing off to one every 60 s (at most about
1,440 a day, a few hundred bytes each); the GPU holds nothing until a job loads the model, and Ollama unloads it after its
keep-alive. It does not run before logon, after logoff, or while the console is closed.

**Last drilled.** Not yet: written 2026-12-03 without registering the task. The first `-Install` is the drill.

## Watching a batch

**When.** You enqueued a large run and want to know how far along it is, who is doing it and whether anything is stuck
(ADR 0038).

**Steps.**
1. Make a viewer token once (clearance: the data classes you want counted; jobs outside it are invisible to the viewer):
   `./scripts/new-worker-token.ps1 -Name viewer -Clearance open,derived -Role viewer`. Add the printed entry to the registry
   JSON like any other token (docs/secrets.md, "Named worker tokens") and roll the broker's secret version.
2. Enqueue with a label: `fleet-enqueue --demo 500 --data-class open --batch run-1` (`--run` only changes job ids).
   Job ids must not contain content (scene names, file names, titles): the view lists dead job ids, and an id carries
   no data class. Build ids from a hash or a counter (`run-1-000042`).
3. Watch it, with the token read from the vault (the script stored it as `FLEET_WORKER_TOKEN_VIEWER`; the tool reads
   `FLEET_VIEWER_TOKEN` and `FLEET_BROKER_URL`, the broker's address):
   `./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN_VIEWER -- pwsh -NoProfile -Command '$env:FLEET_VIEWER_TOKEN = $env:FLEET_WORKER_TOKEN_VIEWER; uv run --directory broker fleet-progress run-1 --watch'`.
   `fleet-progress` alone lists recent batches. `--watch` redraws every 10 s and exits 0 when done + dead + cancelled equals the total.

**Expected.** A table of states, the completion rate, an ETA (unknown until something finished in the last 15 minutes),
jobs and last activity per worker, and stuck signals. A "dead" line reads "N attempts, last held by X, failed:
<reason>: <detail>" when the worker reported it with `/fail` (ADR 0039; the detail is kept only from a footage-cleared
worker), or "..., lease expired" for a job whose worker crashed without a word. Then follow "A stuck or dead job" below.

## Watching a batch on a page (fleet-dash)

**When.** A batch runs and you want to watch it in the browser, or it has finished and you want one picture of it
for the portfolio (ADR 0057). `fleet-progress` and `fleet-timeline` stay for the terminal and the plain SVG.

**Steps.**
1. Live page. The token is read from the vault and stays in the local fleet-dash process; the browser gets only the
   trimmed view. **Name mismatch:** the vault holds the viewer token as `FLEET_WORKER_TOKEN_VIEWER`, while fleet-dash
   (like fleet-progress) reads `FLEET_VIEWER_TOKEN`; the command maps one to the other until the live-secret-reads
   change (ADR pending) settles one name. Set `FLEET_BROKER_URL` as in "Watching a batch".
   `./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN_VIEWER -- pwsh -NoProfile -Command '$env:FLEET_VIEWER_TOKEN = $env:FLEET_WORKER_TOKEN_VIEWER; uv run --directory broker fleet-dash serve ch1-s007-pass1 --label pc="Main PC"'`
   It prints `fleet-dash: http://127.0.0.1:<port>/?t=<key>` and opens it; the address works only for this run.
   Ctrl+C stops it; the batch finishing does not.
2. If the page says "the viewer token was refused": the vault copy is likely stale (a rolled registry entry).
   Check the registry entry and the vault copy (docs/secrets.md, "Named worker tokens"). "No such batch": the name is
   wrong, or none of its jobs is within the viewer's clearance. "The broker did not answer": the page keeps the last
   data and shows its age.
3. Snapshot of a finished batch, while the broker still has it (same token wrapper as step 1):
   `uv run --directory broker fleet-dash snapshot ch1-s007-pass1 -o <a folder outside the repo> --title "..." --caption "..."`.
   Later, offline and without a token, from the JSON `fleet-timeline --save-json` wrote:
   `uv run --directory broker fleet-dash snapshot --from-json <saved>.json -o <folder>` (`--directory broker` runs
   from `broker/`, so give absolute paths or paths relative to it). It writes `<folder>/index.html`, one file.
   Worker names become "GPU 1", "GPU 2"... unless labelled; it holds scene ids, shot numbers, states and relative
   times only. It refuses an existing file and any folder inside a git working tree unless `--force`.
   Do not label a worker "GPU <n>" (for example `--label x="GPU 1"`): it would merge with the anonymized lane of
   that number.
4. Before the snapshot goes to the portfolio: open it, check the title, caption and labels, and that no worker name
   you would not publish shows. The maintainer (or the portfolio-updater agent) copies it into the portfolio
   repository; fleet-dash never writes there.
5. Check the page itself after changing it: `node broker/tools/dash-check.mjs` (needs uv, Node 22+ and Edge; prints
   `ALL PASS (n)`); `--shots <dir>` writes light and dark PNGs.

**Expected.** The live page refreshes every 5 s: shots done of total, elapsed, shots per minute over the last 10
minutes, time left; one lane per worker; a race chart; a per-worker table. The snapshot opens on the finished
picture; Play replays the batch in about 15 s.

## Running a pass 1 batch

**When.** You have cut one cutscene into shot clips (`scripts/cut-clip.ps1`) and want the pass 1 descriptions (ADR 0039).
Footage goes only to `pc` and `colab2`; nothing else is cleared for it. Both need worker 0.0.5 or later and the model
`qwen3-vl:8b-instruct` pulled (`ollama pull qwen3-vl:8b-instruct`; the Colab notebook pulls it): 0.0.3 runs only the
`pass1-v1` draft, and 0.0.4 pins the Thinking edition `qwen3-vl:8b` (ADR 0042), so neither claims a
`qwen3-vl:8b-instruct` / `pass1-v2` job, and the job sits as unclaimable.

**Steps.**
1. Check the clips: one mp4 per shot, in shot order in the file list (the position becomes `shot`), each under 200 MB.
   Name the scene with a counter id (`ch1-s007`), never a title; the batch the same way (`ch1-s007-pass1`). For a
   chapter run, use "From confirmed borders to pass 1 results" instead: `--manifest` numbers shots from 1, as the
   manifest and the result files do; `--files` counts from 0 and stays for ad-hoc runs.
2. Enqueue with your own AWS login (the clips are uploaded to the inputs bucket under `inputs/footage/`, which expires after
   14 days; set `FLEET_INPUTS_BUCKET` or pass `--upload-inputs BUCKET`), and the admin token from the vault:
   `fleet-enqueue --files clips/s007-01.mp4 clips/s007-02.mp4 ... --model qwen3-vl:8b-instruct --prompt-version pass1-v2 --data-class footage --batch ch1-s007-pass1 --scene ch1-s007`.
   The order of `--files` is the shot order. Job ids are `<batch>-<16 hex of a hash of the clip, model and prompt version>`, never
   the file name, so keep your own list of which clip is which shot. Jobs enqueued before this id scheme have other ids:
   cancel them before enqueueing the same clips again, or the shot runs twice. Enqueue again after the 14 days: the clips are uploaded again, finished
   results are reused.
3. Watch it: `fleet-progress ch1-s007-pass1 --watch` (see "Watching a batch" for the viewer token; the viewer's clearance
   must include `footage`, or the batch shows as missing). The scene line reads `done/total`.
4. A dead job shows why (`failed: bad_output`, `oom`, ...). Fix the cause, then put it back with
   `fleet-enqueue --requeue JOB_ID` (attempts reset to 0); re-enqueueing the same files under a new `--prompt-version` makes new jobs.

**Expected.** Every job done, or dead with a reason. One job is a shot, so a 15-shot cutscene is 15 jobs.

**Last drilled.** 2026-12-01, passed on the second try. `ch1-s001-pass1` (89 shots) ran on `pc` and `colab2` in 11 min 59 s,
all done on the first attempt after a requeue. The first attempt died with `input not available (HTTP 403)` on every job
(the broker role could not sign footage links; fixed in [ADR 0043](adr/0043-broker-role-signs-footage.md)).

## Drawing a batch timeline

**When.** A batch has run (or is running) and you want a picture of which worker did which shot and when, for the
portfolio site or the learning log. Do it before Grafana Cloud's 14-day metric retention drops the data (ADR 0041).

**Steps.**
1. Use the viewer token as for "Watching a batch" (its clearance must include the batch's data class).
2. `fleet-timeline ch1-s007-pass1 -o ch1-s007-pass1.svg --save-json ch1-s007-pass1.json`
   Add `--label pc="RX 9070 (local)" --label colab2="Colab T4"` for friendlier row names and `--title "..."` for the heading.
   It refuses to overwrite an existing file unless you add `--force`.
3. Keep the JSON: the broker only holds the batch while its jobs exist, so save it within the batch's lifetime. Redraw
   any time, offline and without a token: `fleet-timeline --from-json ch1-s007-pass1.json -o again.svg`
   The saved file is the broker's answer plus a top-level `drawn_at` (the fetch time). A redraw uses `drawn_at` as "now", so a
   running or stalled bar looks exactly as it did when you fetched it (same bytes). A file without `drawn_at` (an older save,
   or one made by hand) falls back to the latest time in the file. `-o` and `--save-json` must be different files.
4. The JSON holds, per job: id, state, attempts, scene and shot numbers, model, prompt version, data class, worker names and
   times. Treat it like the batch's data class (footage or derived): keep it out of git and off the public site.

**Expected.** One row per worker with its job count and median seconds per job; bars for done, running, stalled and dead
jobs, each with its own pattern. Durations are clock style everywhere (`m:ss`, `h:mm:ss` from an hour). A `×N` after a bar
means the job took N attempts. A dead or stalled bar ends at the lease expiry or now, whichever is earlier: it shows the
lease, not how long the work ran (the tooltip says so). The footer counts jobs not drawn (queued, cancelled, leased before
ADR 0041 recorded the lease start, or with times that do not add up) and says `truncated` if the broker cut the list.

**Last drilled.** Unit tests and a synthetic sample only.

## PC capacity: how much memory a step costs (ADR 0120)

Several agents at once run short of memory on the desktop. Measure what each step costs before limiting anything.

**Measure a step (the primary source).** In PowerShell:
`./scripts/measure-step.ps1 -Label check-full -- "$env:ProgramFiles\Git\bin\bash.exe" scripts/check.sh full`. It samples every 2 s (`-IntervalSeconds`)
the step's process tree, the whole PC's private working set (physical RAM) by program family, CPU, available and total memory, writes
`.measure/<label>-<timestamp>.csv` (git-ignored) and prints one line: duration, peak tree MB, lowest available MB, exit
code. It exits with the command's exit code. Give Git's bash by full path: on this PC WSL's `C:\Windows\System32\bash.exe`
can come first on PATH, `check.sh` would run inside WSL, and its memory would sit in `vmmemWSL`, outside the measured
tree; the script refuses that bash. A sample that fails is skipped and counted in the summary, never stops the command. Type it at a PowerShell prompt; a bare `--` after `pwsh -File` is not parsed
the same way. Run a step alone first (a clean number), then with 2 and 3 agents going.

**Draw it (portfolio images).** `node review/tools/measure-chart.mjs (Get-ChildItem .measure/check-full-*.csv).FullName` (PowerShell does not expand
wildcards for native commands; in bash the plain `.measure/check-full-*.csv` works) writes
`.measure/charts/<label>-light|dark.html` and `.png` (1440 px wide; needs Edge): private working set (physical RAM) stacked by program, the PC's
available memory, a dashed reserve (`--reserve 4`). `--compare a.csv b.csv ...` draws one bar per step ("what each step
costs"). `--no-png` writes the HTML only.

**Grafana Cloud (the trend view, after Alloy is updated).** The process metrics need the new config: in an elevated
`pwsh`, run `./scripts/setup-alloy.ps1` (it copies `observability/alloy/config.alloy` and restarts the service). Then
Dashboards, New, Import, upload `observability/grafana/dashboards/capacity.json`, pick the Prometheus data source. The
`reserve_gb` box on the dashboard sets the reserve line (default 4). A 60 s scrape misses a 4-minute check's peak: use
the sampler for peaks, Grafana for the day's trend.

## Heavy steps go through the gate (ADR 0122)

A heavy step runs only when the PC has room: `scripts/heavy <step> [--max-wait-min N] -- <command...>` (PowerShell:
`scripts/heavy.ps1 <step> [--max-wait-min N] -- <command...>`; PowerShell drops the first `--`, so the gate does not
need it). Steps: `check-full` (`scripts/check.sh`, any args) and `dotnet` (`dotnet build|test|restore`), for example
`scripts/heavy dotnet -- dotnet build Metaphor.slnx`. It admits the step when `free - reserve - warming >= cost`
(free = available physical memory, warming = the cost of every step admitted under 3 minutes ago), polls every 5 s and
prints `waiting: <free> MB free, <reserve> MB reserve, <warming> MB warming, needs <cost> MB` once a minute. The
command's exit code passes through. Unknown step names exit 2.

- **Exit 75** after `--max-wait-min` (default 20): no room. It prints the laptop overflow command (ADR 0117):
  `uv run --project broker fleet-agent submit brief.md --profile <profile> --base <40-hex commit>`, then
  `fleet-agent wait <job id>` (see "Agent jobs on the laptop"). It is suggested, not automatic: the job needs a brief.
- **C# builds** get `-m:4 -nodeReuse:false` when the command names no `-m`; the shared compiler stays on. After a
  `dotnet` step, `dotnet build-server shutdown` runs only if no other `dotnet` step is left in the ledger. It runs
  under the ledger lock (so no gated dotnet step can start meanwhile) and is capped at 30 s; a gate waiting for that
  lock still honours `--max-wait-min` and says so. The shutdown also stops the shared compiler of an ungated build (from
  an IDE, say), which then restarts on its next build; that is why it runs only when no gated dotnet step is left.
- **A `.sh` step on Windows** (`scripts/heavy check-full -- scripts/check.sh`) is run with Git Bash; the gate skips
  System32's WSL `bash.exe` and Store stubs and says so if no Git Bash is found. A bare `bash`/`sh` first word
  (`-- bash scripts/check.sh`) is mapped to Git Bash too: Windows resolves it to System32's bash, which is WSL and
  silently tests nothing. An explicit path to a bash is left alone.
- **`heavy.ps1` needs pwsh 7+.** Windows PowerShell 5.1 mangles quoted arguments, so the script refuses to run there
  (exit 2). From Git Bash use `scripts/heavy`.
- **Environment:** `FLEET_GATE_RESERVE_GB` (default 4), `FLEET_GATE_DIR` (ledger folder; default
  `%LOCALAPPDATA%\fleet\gate`, file `admitted.json`: pid, step, cost_mb, admitted_at, started; entries of exited
  processes are dropped, and so are entries whose pid now belongs to a process with another creation time `started`).
  Tests only, and only with `FLEET_GATE_TEST=1` also set (the gate warns on stderr when they are active):
  `FLEET_GATE_TEST_FREE_MB`, `FLEET_GATE_TEST_POLL_S`, `FLEET_GATE_TEST_HOLD_MS`, `FLEET_GATE_TEST_SHUTDOWN_LOG`.
- **A wait outlives a tool call's 2-minute timeout.** An agent runs a gated step in the background (`run_in_background`)
  and waits for its notice; a foreground call would be cut off while the gate is still queueing.
- **Add a step:** measure it with `measure-step.ps1` (above, on the machine and alone first), then add a row to
  `observability/step-costs.json`: `measured_mb` (the CSV's drop in free memory), `cost_mb` (`measured_mb` x 1.2,
  rounded up to 100), `source` (CSV name and machine) and `patterns` (regexes the guard tries on one command with
  wrappers removed). `scripts/tests/test_heavy.py` checks the rule. Not yet measured, so refused: Ghidra.
- **Per-repo check steps.** `check.sh` is the same command in gpu-fleet (`check-full`) and the Metaphor mod
  (`mod-check-full`, 5000 MB). The guard picks by each step's `repo_marker` file at the repo root (found from the hook's
  `cwd`, moved by a leading `cd <dir> &&`); when it cannot tell, it suggests `mod-check-full`. It denies either way.
- **The guard hook** `scripts/hooks/heavy_guard.py` denies a Bash or PowerShell command that matches a step pattern and
  does not start with the gate (after any `cd ... &&`). It fails open (an error allows the command and prints one line to
  stderr). Known misses, by design (a borderline case is allowed, not blocked): a heredoc body is not scanned, so a
  heavy command after a heredoc in the same call passes; `sudo` and `xargs` wrappers pass; a heavy command built by
  a variable or `eval` passes. It lives in the user-level `~/.claude/settings.json`, so it covers every project; add, with the path of
  this repo's checkout:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash|PowerShell",
        "hooks": [{ "type": "command", "command": "python <path to gpu-fleet>/scripts/hooks/heavy_guard.py" }]
      }
    ]
  }
}
```

## Alerts and who gets them

All alerts email the maintainer (ADR 0061). Cloud alerts use `TF_VAR_alert_email`; Grafana uses `FLEET_ALERT_EMAIL`.

| Alert | Where | What to do first |
|---|---|---|
| `/health` not answering 10 min | Cloud Monitoring | `gcloud run services describe fleet-broker`, then Cloud Run logs. The kill switch is not this alert. |
| More than 5 5xx in 5 min | Cloud Monitoring | Cloud Run error logs, then Cloud SQL health |
| Cloud SQL down / CPU above 80% for 15 min | Cloud Monitoring | Instance page in the console (maintenance, restart); what is polling hard |
| 4xx flood, kill switch IAM change | Cloud Monitoring | The kill switch section above |
| Queued jobs nobody has asked for (15 min), oldest queued over 10 min, dead letters | Grafana | "A stuck or dead job" below |

**Kill switch vs outage.** The uptime check is authenticated and accepts only 2xx, and the kill switch removes only
`allUsers`, so a fired switch sends no outage email. A budget-triggered kill sends the budget email and the IAM-change
email; a flood-triggered one sends the 4xx email and the IAM-change email. An outage email means a timeout, a 5xx, or a
403 (the monitoring agent's own invoker binding removed). Removing public access (`allUsers`) does not fail the check,
since it signs as the agent; the IAM-change alert reports it when the kill switch removes it (that alert filters on
the switch's own account, `monitoring.tf`), and nothing emails when someone removes it by hand.

**One-time setup (console, not Terraform).** Grafana Cloud: Alerting, Contact points, add an Email contact point, then
Notification policies, set it as the default. Reason: provisioning it by API needs an alerting-write token (ADR 0061).
Local Grafana sends email only when started with `FLEET_ALERT_EMAIL=... docker compose -f compose.yaml -f compose.obs.yaml
-f compose.obs.email.yaml up` and an SMTP server; without the third file there is no contact point (and it starts). Not covered: no worker heartbeat during a batch
(the broker has no metric for it yet).

**Last drilled.** Not yet: text tests and `terraform validate` only. Applied and passing since 2026-12-04, but only
while `allUsers` is on, so the agent's token is not yet proven.

**Uptime drill: the check passes without public access, and fails without its own binding.** About 45 minutes,
mostly waiting. Workers get 403 while `allUsers` is off (they send the broker's bearer token, not a Google identity
token), so stop every worker first (PC task disabled, laptop and Colab stopped) and pick a quiet time. Set
`$SERVICE` (`fleet-broker`), `$REGION` and `$PROJECT` in the shell; nothing here prints secrets.

1. **Baseline.** Console, Monitoring, Uptime checks: the broker check is green in all regions.
2. **Public access off.**
   `gcloud run services remove-iam-policy-binding $SERVICE --region=$REGION --project=$PROJECT --member=allUsers --role=roles/run.invoker`
   Then `curl -s -o /dev/null -w "%{http_code}\n" <broker URL>/health` answers 403 (proves public access is off).
3. **Wait 15 minutes** (three 5-minute check periods). Expected: the check stays green and no outage email arrives.
   That proves the check signs as the monitoring agent. If it goes red, the request log's caller says which identity
   it used: fix `local.uptime_agent` in `alerting.tf` (its comment asks for exactly this).
4. **Negative half (optional, proves the alert fires).** Also remove the agent's binding:
   `gcloud run services remove-iam-policy-binding $SERVICE --region=$REGION --project=$PROJECT --member=serviceAccount:service-<project number>@gcp-sa-monitoring-notification.iam.gserviceaccount.com --role=roles/run.invoker`
   Expected: the check goes red within one period, and the "broker down" email arrives about 10 minutes later.
5. **Restore** with Terraform, not by hand: `scripts/tf-fleet.ps1 plan -out=tfplan`. The plan must show only
   `google_cloud_run_v2_service_iam_member.public` (and `.uptime_invokes_broker[0]` if step 4 ran) "to add"; anything
   else, stop. Review it, apply the saved plan, then plan again for 0 to add, 0 to change, 0 to destroy, and `curl`
   `/health` answers 204. The broker_down incident closes on its own once the check is green.
6. **Record** the date, the minutes to red and to email, here under "Last drilled", and in docs/learning-log.md.

Rollback at any point is step 5. Expect no IAM-change email for steps 2 and 4: that alert filters on the kill switch's
own account (`monitoring.tf`, "SetIamPolicy on the broker by the kill switch account"), not on removals by hand.

## A stuck or dead job

**When.** The "Oldest queued job waiting over 10 minutes", "Queued jobs nobody has asked for" or "Dead letters" alert fires
(`observability/grafana/alerts.yaml`), or a job never finishes.

**Steps.**
1. Tell the three states apart in Grafana (`fleet.jobs{state=...}`): *queued but unclaimable* (no worker declares its model
   or prompt version: start the right worker, or cancel), *leased* (a worker is on it, or died: the lease expires on its own
   and the job is re-offered, up to 3 attempts), *dead* (3 attempts used).
2. A dead job comes back with `fleet-enqueue --requeue JOB_ID` (admin token; attempts reset to 0, `last_error` cleared; 409
   if the job is not dead). The id is in `fleet-progress BATCH` (up to 20 dead jobs listed). For a demo job you can also
   enqueue it again under a new `--run` label. Finished work is reused because results are content addressed.
3. Cancel a queued or leased job (admin token, in a Python call so the token stays off the command line):

```powershell
../../../scripts/with-secrets.ps1 -Names FLEET_CLOUD_ADMIN_TOKEN -- python -c "import http.client,os,sys,urllib.parse as p; u=p.urlparse(sys.argv[1]); c=http.client.HTTPSConnection(u.netloc); c.request('POST','/jobs/'+sys.argv[2]+'/cancel',headers={'Authorization':'Bearer '+os.environ['FLEET_CLOUD_ADMIN_TOKEN']}); r=c.getresponse(); print(r.status, r.read().decode())" $url <job_id>
```

**Expected.** `200 {"job_id": ..., "state": "cancelled"}`, the same again on a repeat; `409 job_finished` for a done or dead
job; `404 job_not_found` for an unknown ID. A job cancelled while leased may still finish on its worker (ADR 0026).

**Last drilled.** Dead-letter alert: fired on its first evaluation in the local stack, 2026-11-25
([learning-log.md](learning-log.md) phase 3b). Cancel: unit tests only, never against the live broker. Lease expiry
recovering a dead worker: live on 2026-11-29 (Colab run above).

## Reviewing scenes (fleet-review, ADR 0046)
**When:** after a segmenter run or a card job, or to fix a border. All data stays in the footage folder.
1. Start: `uv run --project review fleet-review serve --data <footage folder>`. It opens the browser at a
   one-run address (`http://127.0.0.1:<port>/?t=...`); another tab or a restart needs the new address.
   The first start with a chapter builds its 540p preview proxy in the background (about 1 min, then cached; ADR 0056);
   until then previews use the slower path.
2. The queue's card opens the most urgent item (see "Fixing a border" below); its reason is shown on the card
   (conflict, neighbour changed, stale, low confidence, not reviewed). Borders: drag the sliders (snap to the tick
   marks of shot cuts and game events), `,` and `.` step the video one frame, "Set start here" / "Set end here" put
   the border at the video's time (a browser extension with video shortcuts can steal `,` and `.`: turn it off for
   127.0.0.1), "Go to saved start/end" moves the video to the saved border's frame (it does not start or stop
   playback). **Looks right** confirms both;
   **Save** records what moved (it is enabled only when a border moved, and never for an end before the start).
   The dashed lines on the track are the machine's borders. Card: fix the fields, **Accept as is** or **Save**.
3. Every decision is a row in `<footage folder>\review\corrections.db`; **History** groups them by border, newest
   first, and offers Revert on the row in effect. Nothing is ever deleted.
4. **Chapter view** (ADR 0051): the queue links each chapter (`/chapter/<chapter>`). Three rows share one time axis:
   the scenes in their queue colours (a block opens its scene), the acceptance row (at the segmenter run: how many
   frames each confirmed scene's start and end moved, against a shaded ±2-frame band; red outside it) and the
   alignment plot (video time against table order; a dot is filled at a score of 0.6 or more). Drag across the scenes
   to zoom (a click opens a block; a drag shorter than half a second does nothing), **Whole chapter** resets. Click a dot, or focus the plot and
   use the arrow keys and Enter: the panel shows the score, a frame, the script line, what was heard and **Open scene
   at this moment**. The script line needs `serve --table <the folder fleet-segment reads>`; heard text needs the run's
   `heard.json`. A note says when the chapter has no run yet, or when `heard.json`/`report.json` come from a run on
   another video (their hash differs from `borders.json`'s); those files are then ignored. A failed chapter load shows
   an error toast; rows redraw when their width changes.
5. For the pipeline: `uv run --project review fleet-review export --data <footage folder>` writes
   `<chapter>\borders.confirmed.json` and `<scene>\card.json`.
6. First use on a chapter cut before the segmenter existed: `uv run --project review fleet-review import-manifests --data <footage folder>
   --chapter ch1 --source <longplay file> --confirmed`.
7. **Listen to a scene (ADR 0054):** the **Listen** button by the scene page's title, a **Listen** link on any row of
   the queue, the scene table or the chapter view's scene list, or the chapter view's panel, opens
   `/scene/<id>/listen` (pressing F or A on the scene page shows a hint pointing here; **← Review** comes back). It plays the scene and speaks what the mod would say through the browser's speech voices
   (Windows Settings, Time and language, Speech adds one). Keys: F detail, A or Enter next box, Space play or pause;
   R3 and A on a pad. It plays the scene's preview clip, which starts at the scene start snapped down to the proxy's
   grid, so a time on the page is clip time, not source time.
   - Start with `--table <dir>` to hear speaker names and unvoiced lines, and to save text (the script-run check
     needs the table). `--cues <dir>` serves a local folder of the mod's own cue sounds; never commit it.
   - The room plays a scene's draft, `pass2.json` or hand-made file; it no longer starts or edits drafts. Edits to
     `pass2.json`'s texts made in the room go to the corrections log; the room never writes the file.
   - **Edit a movie or in-engine scene by hand (ADR 0100, 0136):** the same for both kinds (an in-engine draft is
     checked with the in-engine rules; its quiet-moment "Play span" plays the whole scene). **Edit in the scene editor** (the room) or **Edit by hand** (the
     queue's pass 2 card; a scene pass 2 could not write shows "Pass 2 could not write this scene.") opens
     `/scene/<id>/edit`. Start a draft from the model's answer, the failed answer (`pass2.failed.json`) or blank; it
     is `<scene>/pass2-draft.json`. **Save** keeps it; **Use as the scene's pass 2** writes a hand-made `pass2.json`
     (`producer: "hand"`) once no entry has a hard problem, keeping the file it replaced (`pass2.before-hand.json`
     for a model's, `pass2.hand.json` for an earlier hand-made one); Undo in its toast puts that file back. Use needs
     `--table` unless the draft carries its own checks (one started from the model's answer does). **Stop using** moves the hand-made file aside to
     `pass2.hand.json`, so the next `fleet-pass2 run` writes the scene again. While a hand-made `pass2.json` is in
     place, `fleet-pass2 run` leaves the scene alone (run log `status: "hand"`). Use records a hash of the scene's
     inputs (`inputs_sha256`: its skeleton from the borders, shots and lines, and its script and names checks; ADR
     0102). When they change, the scene's queue card says "Your hand-made pass 2 may be out of date." and opens the
     editor: check the texts and Use again, or Stop using and run pass 2. A new speech rate does not count, and a
     bible change is not noticed. No card without `--table`, or for a file made before ADR 0102 (Use it again to
     start tracking it).
   - **The scene changed since the draft (ADR 0147):** when `pass2.json` was written some other way (a script, pass 2
     again, **Put back**, an Undo), or its Pass 2 page saved something, the editor says "This scene changed since this
     draft". When it has no record of what this draft saw (one made before this, renamed back or restored), it says
     "This draft may be missing changes made to this scene", or that its texts are the same. **Start again from the scene's pass 2** makes a new draft
     from that file with what its page saved, keeping the old one as `pass2-draft.old.json` (then `-2`, `-3`); it is not
     offered when it would only make the same draft. **Use this draft anyway** puts the draft in place and sets the file
     aside. A scene whose entries are not today's (split by hand) cannot start again: change its texts on its Pass 2
     page. Hand-made files the editor takes out of place are kept (`pass2.hand.json`, `pass2.hand-2.json`), and so is a
     model's file with something saved on it (`pass2.before-hand.json`, then `-2`); a model's file with nothing saved
     on it may be replaced by the next one. **Earlier versions** puts a kept one back. A `pass2.json` that does not
     parse: fix or delete it. Every draft made before this asks once. After a change by script, **Save** on the Pass 2
     page, or the export prints `<scene>: changed since its review: save it on its Pass 2 page` and removes the scene's
     card. A listening-room tab opened before a change can still save its older texts over it: reload it first.
   - **Save speech rate** writes `<data>/review/speech-rate.json`; **Save T** writes `snap_t` to
     `<data>/review/pass2-config.json`. Pass 2 reads `speech-rate.json` and `pass2-config.json` on its next run.
     Delete `speech-rate.json` to go back to the provisional rate (`fallback_cps`, 15 characters a second), or
     `pass2-config.json` to go back to the package defaults (T = 1.0 s).
   - Speaker names come from the chapter's `names.json` (pass 2's names page) only; without it no names are said (the
     box's cue still plays; the log shows the line key).
   - **Pacing and where a description plays (ADR 0055, amended 2026-12-04):** **Wait at boxes** is the default
     pacing (**As recorded** stays selectable). Descriptions are **on demand (F)** by default (player-model switch
     `description_placement`): nothing plays by itself, the cue still sounds as a box opens, F reads the open box's
     description, a second F repeats it, and A just advances. The page's placement switch (this visit only) compares
     the other choices. Before the box: A on box N-1 holds its press, speaks box N's description (cue first), and box N opens
     when it ends; a second A cuts it and opens the box at once. The first box's description plays before line 1.
     As recorded, the video pauses at the box's start less the lead until the description ends. The other choices:
     `reading pause` (the description right after the previous voice) and `after the box` (A on box N speaks box N's
     own description, then opens N+1). Holding A depends on the mod's PressWait hook (mod issue #1413), which is
     unverified; the room page says so.
   - **Copy settings** copies the switch values and the measured rate, for the Metaphor session.
   - Box close times are estimates (the next line's start), so window-close cuts are the worst case.

### Fixing a border: the queue and leftovers (ADR 0090, 0092)
**When:** every review session; the queue at `/` replaces **Next**.
1. The queue shows one card, the first open item in stage order: Disagree, Borders, Leftovers, Describe, Check. A
   stage line on top counts the current stage ("Borders 3 of 8"); when a stage empties since the last visit, a line
   says so ("✓ Borders done · 2 leftovers appeared"). `/?view=all` lists every item under its stage.
2. **Skip for now** (or `s`) moves the card to the end of its own stage; it never jumps a stage. A skip lasts until
   the app restarts.
3. A border card opens the scene page. **Looks right** or **Save** goes straight back to the queue, whose toast says
   what was recorded ("Saved the borders of ch1-s004.") with **Undo**.
4. **Leftovers:** any stretch of 2 s or more that no scene covers (a shortened scene leaves one) is queued at once, at
   `/leftover/<chapter>/<start>-<end>`. The card plays it with about 2 s each side, names the scene before and after
   (with their nearest line when `serve` has `--table`) and has five choices, none pre-selected:
   - **Add to the scene before** / **after**: the neighbour's end (or start) moves over the whole leftover, one border
     row under that neighbour's History. To give a neighbour only part, move its border on its scene page instead.
   - **Make it a scene**: a new scene `<chapter>-x<NNN>` with its borders confirmed. On the leftover page, trim it
     with the sliders first; what is trimmed off comes back as a smaller leftover.
   - **Nothing to describe here**: the stretch is recorded as skipped (the chapter view shows it muted).
   - **Skip for now**, as in step 2.
5. **Undo:** the toast's **Undo** (or `u`) reverts what the choice recorded, newest row first, and the leftover is
   back at the same address. Later, **History** (`/history/<chapter>-x<NNN>`, or the neighbour's) has Revert on the
   row in effect. If a leftover changed under you (another tab, a reverted border), the choice says "This stretch
   changed" and the queue reloads.
6. A chapter is done when every scene is confirmed and nothing is left over: the chapter view says "all confirmed"
   and "covered 100%", and the queue says "Nothing is waiting ✓".

### Demo, browser check and portfolio images (ADR 0047)
Made-up data only: a 60 fps ffmpeg test pattern and invented scenes, so nothing from the game can appear. The demo also serves an invented segmenter run and script table.
- `uv run --project review fleet-review demo` serves it (folder `<temp>\fleet-review-demo`; it refuses any folder
  that is not a demo, and resets the demo's log on each start).
- `node review/tools/browser-check.mjs` checks the page in headless Edge (frame keys, Set and Go-to buttons, Save,
  the timeline, History, `?at=`, the chapter view's rows, zoom, panel and keyboard path, no off-site requests), and
  last the whole queue walk: the leftover card's choices, a mouse click on Undo, Make it a scene after a trim, History
  Revert, coverage and the all-clear page. Run it after any change to `review.js`, `queue.js`, `leftover.js`,
  `chapter.js`, `review.css` or `pages.py`.
- `node review/tools/listen-check.mjs` checks the listening room with the speech API stubbed (both pacing modes, F,
  A, the window-close rule, the movie switches, a gamepad, no voices, the strip, a cap refusal, saves, the T
  preview). Run it after any change to a `listen*.js` file, `pass2join.js` or the room's routes. The demo video
  carries a tone at every invented voice, so the room can be heard.
- `node review/tools/capture.mjs [out dir]` writes light and dark PNGs (the chapter view included; the queue, its list
  view, the leftover page, the leftover card and the chapter view also at 1280 and 390 px) and `fix-a-border.gif`/`.mp4` to
  `<temp>\fleet-review-captures`. Both tools start their own demo and a throwaway Edge profile (no sign-in, sync
  or extensions). They need uv, ffmpeg, Node 22+ and Edge.

## Review backups (ADR 0060)
**What:** the review work (`review\corrections.db`, every `borders.confirmed.json`, the cut manifests, `pass1-jobs.json`,
the fetched pass 1 results, the card files) is backed up with restic, encrypted on the PC, to a small SFTP-only container
on the homelab (`tank`) and, as a second copy, to a private GCS bucket. The longplay video goes once, to `tank` only.
**Last drilled: never.** Do the restore drill below before trusting any of this. **Last firewall drill: never** (see "Firewall drill").

### One-time setup
1. **Console, Proxmox (as root, the only manual host step).** Create the dataset and let the container's root own it.
   The container is unprivileged, so its uid N is the host's 100000+N. `<tank>` is your data pool's name.
   - Shell: `zfs create -o quota=120G -o compression=lz4 <tank>/backup` (about 43 GB of video plus a few hundred MB of
     small files and their history; raise the quota if the video is ever re-backed up).
   - Shell: `chown 100000:100000 /<tank>/backup` (root inside the container; sshd requires a root-owned chroot). The backup user is uid/gid 1000 in the container, so the `restic` folder Ansible creates shows as `101000:101000` on the host: a restore from the host side needs that mapping in mind.
   - Console: Datacenter, Storage, **Container templates**: on `local`, download the Debian 13 standard template; compare
     its file name with `lxc_template_file_id` (`pveam list local`).
   - Console: Datacenter, **Firewall, Options**: "Firewall" must be Yes, or NO container rule is enforced and the container
     answers the whole LAN, workers included. Check that your own management access (the API on 8006, SSH) is allowed
     before switching it on.
   - Shell: a read-only token so the check below can ask the API (the Terraform token has no grant on `/`, by design):
     `pveum role add FleetFirewallRead --privs Sys.Audit`, `pveum user add audit@pve`,
     `pveum user token add audit@pve fw --privsep 1` (it prints the secret once), then
     `pveum acl modify / --roles FleetFirewallRead --tokens 'audit@pve!fw' --propagate 0`. The ACL is on the token (privsep 1), not the user, and not
     inherited: Sys.Audit on `/` propagates to /access, the nodes and the cluster firewall by default. Then `Set-Secret -Vault fleet -Name PVE_AUDIT_TOKEN -Secret 'audit@pve!fw=<secret>'`.
   - PC: `./scripts/check-homelab-firewall.ps1` must print "the datacenter firewall is on". Run it again before any apply
     that touches `backup.tf`, and after a Proxmox upgrade or restore.
2. **Vault** (names only here; values are yours): `TF_VAR_backup_ipv4` (`<a.b.c.d>/24`, free, outside DHCP) and
   `TF_VAR_backup_allowed_source`: ONE address, bare or `/32` (a range is refused: the workers share the bridge), the
   address the PC's connections arrive from. **Prefer a direct LAN source**: the PC on the LAN (or a LAN-side address you
   control). Through a Tailscale subnet router the source is the router's LAN address, and allowing it admits every tailnet
   device the router SNATs (ADR 0060, trade-offs); only accept that knowingly, or run the router with SNAT off. After the
   first connection, `ss -tn sport = :22` inside the container shows the real source; correct the variable if it differs.
3. **Terraform** (reviewed first, as always: `infra-reviewer`, then the maintainer):
   first, once the vault values exist and `check-homelab-firewall.ps1` passes, set `backup_enabled = true` in
   `variables.tf` in a committed one-line PR; its plan must show only creates. Then
   `./scripts/tf-homelab.ps1 plan -out tfplan`, then `apply tfplan`. It creates the container and its firewall. The
   container exists while the committed `backup_enabled` (default false until that PR, `variables.tf`) is true, so a plain
   plan never proposes to destroy it; the wrapper then always reads the two backup values from the vault and stops if one
   is missing (a failed plan, never a destroy). With the flag false, no vault value is needed and worker plans are unaffected.
   Once the flag is true on main, a branch cut before that PR still has it false: rebase onto main before planning the
   homelab from any older branch, and never apply a plan that destroys the backup container unless you are retiring it.
4. **Bind mount** (Proxmox shell, root; Terraform cannot): `pct set 820 -mp0 /<tank>/backup,mp=/srv/backup,backup=0`,
   then `pct reboot 820` (`820` is `backup_ct_id`). `backup=0` keeps the dataset out of Proxmox's own container backups.
5. **The PC's backup key** (PowerShell; a passphrase-less key is what lets the weekly task run, so it is dedicated and
   can only do SFTP in the chroot): `ssh-keygen -t ed25519 -f $HOME\.ssh\fleet_backup_ed25519 -C fleet-backup -N '""'`.
6. **Ansible** (WSL Debian, from `ansible/`; the fleet key logs in as root; address from
   `./scripts/tf-homelab.ps1 output -raw backup`):
   `FLEET_BACKUP_HOST=<address> FLEET_BACKUP_PUBKEY="$(cat /mnt/<drive>/<path to the .pub file>)" ansible-playbook -i inventory/backup.py backup.yml`.
   Run it twice: the second must report `changed=0`. Not covered by the CI converge test (ADR 0037) yet.
7. **GCS bucket and its writer:** `gcloud auth application-default login` (your own login, to apply), then in
   `infra/gcp/backup` with the vault names `TF_VAR_project_id`, `TF_VAR_backup_bucket_name` (pick a random suffix) and
   `TF_VAR_maintainer_member` (`user:<your Google account>`):
   `./scripts/with-secrets.ps1 -Names TF_VAR_project_id,TF_VAR_backup_bucket_name,TF_VAR_maintainer_member -- terraform plan -out tfplan`,
   reviewed, then apply. `terraform output -raw restic_repository` prints the repository string and
   `terraform output -raw writer_service_account` the service account `fleet-backup-writer`. It holds object access on this
   bucket only. Create the repository with your own login first (`./scripts/backup-review.ps1 -Init -Target gcs`: creating
   needs a bucket metadata read the writer lacks), THEN switch the PC to the writer, with no key anywhere:
   `gcloud auth application-default login --impersonate-service-account=<that address>`. The weekly task then runs on
   short-lived tokens for that account, never on your Owner login. If the first `-Check` under impersonation fails with a
   403 naming `storage.buckets.get`, say so in the ADR and add `roles/storage.legacyBucketReader` for the writer.
8. **restic and the password:** `winget install restic.restic`. Make the password straight into the vault, never seen:
   `Set-Secret -Vault fleet -Name RESTIC_PASSWORD -Secret ([Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))`.
   **Add it to the paper copy that already holds the vault password, today:** with the PC dead the vault is gone, and
   without this password the backups cannot be opened. (Do not write where the paper is, in any file.)
9. **User-level environment variables** (a Scheduled Task does not read your profile):
   `[Environment]::SetEnvironmentVariable('FLEET_BACKUP_TANK_REPO','sftp:restic-sftp@<container address>:/restic','User')`,
   `FLEET_BACKUP_GCS_REPO` (the Terraform output), `FLEET_BACKUP_SSH_KEY` (the private key's path, no spaces in it),
   `FLEET_REVIEW_DATA` (the footage folder). Open a new terminal. restic's SFTP backend asks ssh to trust the host key on
   the first run: `ssh -i <key> restic-sftp@<address>` once, accepting it, and let it close (SFTP only: no shell is the proof).
10. **Create the repositories:** `./scripts/backup-review.ps1 -Init -Target all`, then
    `./scripts/backup-review.ps1 -Target all` and `./scripts/backup-review.ps1 -Check -Target all`.
11. **Weekly task:** `./scripts/backup-review-task.ps1 -Install -Data <footage folder>`, `-Status` to check it. Optional hook:
    set the user variable `FLEET_REVIEW_BACKUP_SCRIPT` to the full path of `scripts\backup-review.ps1`; `fleet-review
    export` then backs up to the tank after a successful export and only warns if that fails.
12. **The video, once** (about 43 GB; the hash printed before, after and of a restored copy must match; only the hash goes
    in notes, never the title): `./scripts/backup-review.ps1 -Video <path to the file>`. It needs 43 GB free in
    `%LOCALAPPDATA%\fleet-backup` for the restore check (`-SkipRestoreCheck` skips it, and then nothing proves the copy).
    Record the hash in `docs/learning-log.md` with the date.

### Daily use
Nothing: the export hook and the weekly task run it. `./scripts/backup-review.ps1` backs up now; `-Check` shows the
latest snapshot and verifies the repository. Exit codes: 3 restic missing (prints the winget line), 4 a target is
unreachable (the PC off the network, the container down, a wrong key, or no gcloud login), 2 a missing setting or the
vault locked. The weekly task fails with the same codes: read them with `backup-review-task.ps1 -Status`.

### Firewall drill (once after the apply, then after any Proxmox change)
The container's rules are only worth what this proves. **Last firewall drill: never.**
1. `./scripts/check-homelab-firewall.ps1` prints that the datacenter firewall is on.
2. From a worker VM (`ssh` to `fleet-hl-1`, then `fleet-hl-2`): `nc -zw3 <container address> 22` must FAIL (time out). If it
   connects, the firewall is not enforcing: stop, fix, repeat.
3. From the PC: the `-Check` run of `backup-review.ps1` works. From any other LAN machine, port 22 must also time out.
4. Change "Last firewall drill" above to the date.

### Restore drill (do it once now, then every quarter)
1. `restic -r <the repository string> snapshots` (set `RESTIC_REPOSITORY` and `RESTIC_PASSWORD` in the shell for the drill
   via `./scripts/with-secrets.ps1 -Names RESTIC_PASSWORD -- pwsh`, and the sftp `-o sftp.args=...` as in the script).
2. `restic restore latest --tag review --target $env:TEMP\restore-drill`.
3. Compare: in a fresh `fleet-review backup-stage --data <footage folder> --out $env:TEMP\now`, `fc`/`diff` each
   `borders.confirmed.json`; for the log, open the restored `review\corrections.db` with
   `uv run --project review python -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(c.execute('select count(*) from sqlite_master').fetchone(), c.execute('pragma integrity_check').fetchone())" <restored db>`
   and compare the row count of the corrections table with the live one.
4. Delete `restore-drill`. Repeat steps 1-3 against the GCS repository. Then change "Last drilled" above to the date.

### Losing the password or the key
No password, no restore: restic cannot be opened by anyone, by design. Rotating it: `restic key add` then `restic key remove`
on each repository, then `Set-Secret` in the vault and the paper copy. A lost backup key is replaced by
`ssh-keygen`, a new `FLEET_BACKUP_PUBKEY` and the Ansible run in step 6.

## Segmenter: scene borders for a chapter
**When:** a chapter's scene borders are needed for the description pipeline (ADR 0048). Everything it writes stays in the
footage folder; the script table comes from the mod repo's export.
**A new chapter has no confirmed scenes:** do steps 2 and 4 only. `run` borrows the nearest chapter's calibration and
says so in the report (ADR 0109). Once you have confirmed scenes, do all the steps to measure this chapter's own.
1. In fleet-review, confirm the borders you have, then export them: `uv run --project review fleet-review export --data <footage folder>`.
2. Install the transcription extra once: `uv sync --project segmenter --extra transcribe`.
3. Calibrate **before** the first run: `uv run --project segmenter fleet-segment calibrate --data <footage folder> --chapter ch1 --source <footage folder>\<video> --table <mod repo>\out\script-table`.
   It measures the voice delay from the confirmed scenes (the median, once there are three) and writes `<chapter>\calibration.json`.
4. Run: `uv run --project segmenter fleet-segment run --data <footage folder> --chapter ch1 --source <footage folder>\<video> --table <mod repo>\out\script-table --plot`.
   It writes `<chapter>\borders.json`, `<chapter>\lines.json` (times and scores, no text), `<chapter>\heard.json` (what
   the transcriber heard per matched line: derived text, it stays in the footage folder), `<chapter>\report.json` (the
   printed report, for fleet-review's chapter view) and, with `--plot`, `<chapter>\alignment.svg` (a dot plot of the
   matches; no game text). The table folder's format is in [script-table.md](script-table.md).
   Then review the queue in fleet-review. The video must be inside `--data` (`borders.json` records its path relative
   to it). The printed report gives `minutes_transcribed` (fresh) and `minutes_cached` separately, and `vs_confirmed`:
   for each confirmed EVT scene the run also placed, how many EVT frames its start and end moved (placed minus confirmed).
- Optional on both commands: `--from <seconds>` starts at that video time, `--max-hours` (default 6) limits how far past it
  to go, `--model` (default `small`). Transcription stops one chunk after most of the chapter's last scene has been heard
  (60% of its voiced lines, at least 2). If that scene is badly heard it runs on to `--max-hours`, so set `--max-hours`
  near the chapter's length.
- **Failed transcription (ADR 0152):** a stretch over 40 s with almost no words is transcribed again in short pieces, also
  when its chunk is cached, so a cached run can take longer and needs the extra from step 2. Without it the run goes on,
  and `notes` in the report names each stretch. Stretches with nothing more to hear are listed in
  `transcript\*.quiet`; delete that file to try them again.
- **Missed scenes (ADR 0153):** every run also writes `<chapter>\missed.json`, where each event's lines are heard (ids,
  orders, times and scores). fleet-review offers the places no scene covers, on the leftover's page. For a chapter found
  before this, or after `transcript` changed, run it alone (the cache only, no Whisper):
  `uv run --project segmenter fleet-segment missed --data <footage folder> --chapter ch1 --table <mod repo>\out\script-table`.
  Add `--dry-run` to print and write nothing. `covered_by` in the output goes by `borders.confirmed.json`, else
  `borders.json`; the app goes by the borders as they stand.
- **Moved scenes (ADR 0153):** fleet-review writes `<chapter>\lines.moved.json`, the line times of the scenes you moved.
  It is made from `corrections.db` (export writes it again), so do not edit it. Pass 2 reads it over `lines.json`: run a
  pass 2 that has it, or a moved scene is timed at its old place.
- **Stale scenes:** fleet-review hashes only a scene's border fields (scene, event, kind, start, end; ADR 0050), so a
  confirmation goes stale only where the segmenter moved a border or changed the event or kind. New cuts, reasons or
  confidence do not. Re-confirm the stale ones. Stale scenes also leave
  `borders.confirmed.json`, which is why calibration must come first.
- **Leftover scenes (ADR 0090):** scenes made from leftovers (`<chapter>-x<NNN>`, kind `leftover`) are kept by the
  review app, in `corrections.db`, not in `borders.json`; a re-run never removes them. The segmenter skips kind
  `leftover` when it maps blank scenes to events and when it calibrates. Never run a segmenter older than that change
  (commit "never map or calibrate on leftover scenes") on a chapter with leftover scenes: it would map an event onto
  one, or calibrate from a stretch that has no event. Skipped stretches go to `borders.confirmed.json`'s `skipped`
  list, which the segmenter ignores.
- **Check:** errors start with `fleet-segment:`. Exit code 2 means the input was rejected, a fixable
  problem (a bad `--chapter`, a non-positive `--max-hours`, a negative `--from`, or a missing prerequisite the message names); fix it and rerun. `--chapter` must look like
  `ch1` (`ch` and a number; the prologue would be `ch0`). Any other exit code is a bug: report it with the output.

## From confirmed borders to pass 1 results (ADR 0052)
**When:** a chapter's borders are confirmed and exported (`borders.confirmed.json`) and you want every shot's pass 1
description on this machine. Everything below writes only into the footage folder.
1. Cut the shots: `uv run --project segmenter fleet-segment shots --data <footage folder> --chapter ch1` (add
   `--scene ch1-s007` to cut one scene; repeatable). For each confirmed scene it re-detects cuts inside the confirmed
   window, writes `<scene>\shots\<sha256>.mp4` (H.264 crf 23, 720 px high, no audio) and `<scene>\manifest.tsv`
   (`shot piece start length file sha256`; shots from 1, a shot over 30 s in 30 s pieces with 1 s overlap). A scene
   that isn't confirmed is listed under `skipped` with the reason. The video is the one `<chapter>\borders.json`
   names.
   - Rerun freely. Unchanged windows reuse their clips. A clip that is already there and healthy is kept (it may be
     open in a player). Clips the manifest doesn't name are removed on every rerun. A changed window cuts the scene
     again and deletes its old clips, `pass1-jobs.json` and `pass1\`.
   - A scene folder, `shots\` or `pass1\` that is a link or a cloud placeholder is skipped, not followed.
   - A hand-cut manifest (the old `shot start length sha256 file` header) is never overwritten: move it aside to cut
     that scene.
2. Enqueue each scene with your AWS login and the admin token from the vault:
   `fleet-enqueue --manifest <footage folder>\ch1-s007\manifest.tsv --model qwen3-vl:8b-instruct --prompt-version pass1-v2 --data-class footage --batch ch1-s007-pass1 --upload-inputs <bucket>`.
   `scene` is the folder name and `shot` the manifest's number (from 1). It writes `<scene>\pass1-jobs.json` (job id,
   result key and data class per row); a rerun merges by job id. A job the broker already has is still recorded.
   Rows whose clips are identical share one job, and every row is recorded.
   Watch the batch as in "Watching a batch". Without an AWS login: add `--via-broker` and drop `--upload-inputs` (the
   admin token only; see "Running pass 1 from fleet-review").
3. Fetch: without an AWS login, `--via-broker` instead of the bucket; add `--scene ch1-s007` for one scene. With one: `uv run --project broker fleet-results fetch --data <footage folder> --chapter ch1` (bucket from `--bucket`,
   `FLEET_RESULTS_BUCKET` or `FLEET_INPUTS_BUCKET`; your own `aws login --profile fleet` session). It writes
   `<scene>\pass1\<shot>-<piece>.json` (e.g. `001-1.json`) and prints `done, pending, mismatched` per scene; the line
   ends `, N not enqueued` when rows have no job yet (a recut clip: enqueue the scene again). Pending means not
   finished yet (the result answers 404): rerun later. Mismatched results are not written; the error lines say which
   shot and why.
   - `pass1\` only ever holds the current clips' results: a file from an older clip, another model or prompt
     version, a row without a job, or a shot the manifest no longer has is removed (then downloaded again if its
     result exists). Only plain `<shot>-<piece>.json` files directly in `pass1\` are removed; a scene or `pass1\`
     that is a link is reported `not fetched`.
   - A scene with `manifest.tsv` but no `pass1-jobs.json` prints `<scene>: not enqueued`. That is a normal pending
     state (exit 0): run step 2 for it.
   - A scene never enqueued whose manifest isn't in the `fleet-segment shots` format (a hand-cut drill scene)
     prints `<scene>: skipped (not a fleet-segment manifest)`; its files are left alone.
- **Check:** `fleet-segment:` errors exit 2 (a fixable input, including a file problem: the message is one sentence).
  `fleet-results` exits 0 (pending and not enqueued are fine), 1 (a mismatch, a link, or S3 refused: a 403 asks
  whether your login is in the bucket's data-plane allow list), 2 (usage, no `pass1-jobs.json` in the whole chapter,
  or no valid AWS login: an expired `aws login`, bad keys or an unknown profile all say "aws login"; run
  `aws login --profile fleet`).

## Running pass 1 from fleet-review (ADR 0069)
**When:** a scene's borders are confirmed in fleet-review and you want its pass 1 results on this PC, without an AWS
login, the vault password or a bucket name. Scenes and movies both run (maintainer, 2026-12-06).

**Once per PC:**
1. `gcloud auth login` and `gcloud config set project <project>` (the one Terraform uses); your account needs
   Secret Manager Secret Accessor on `fleet-admin-token`.
2. Set `FLEET_BROKER_URL` (the broker's https address) in the environment fleet-review starts from: the admin token
   goes there and nowhere else. `runner.json` cannot set it; a `broker_url` key is refused with "set
   FLEET_BROKER_URL instead", because the file sits in the footage folder.
3. Optional `<footage folder>\review\runner.json`: `{"types": {"pass1": {"prompt_version": "pass1-v2"}}}` (also
   `model`, and `gcp_project`). Without it: model `qwen3-vl:8b-instruct`, prompt `pass1-v2`, data class `footage`.
   Pass 1 is `footage` only, fixed in code: `"data_class": "open"` is refused, so game footage never becomes a
   volunteer job. Any other key is refused with a message: it cannot name a command. After a prompt-version or model
   change, scenes whose results came from the old one show "pass 1 not run" again.

**A whole chapter (ADR 0110):** `fleet-review serve` with `--table` also runs a chapter's steps from its Pipeline page,
with the same setup as above: **New chapter** on the queue page, or **Pipeline** on a chapter's page. One step runs at a
time.
- A scene Find scenes could not hear is placed as one second after the scene before it. A few chance matches can instead
  stretch it over minutes, marked low confidence. Move or skip it in the borders.
- Put the video at the top of the footage folder. Optional, for the cast draft: the event files in `evt\` and the
  glossary in `lore\tribes.json`.
- Pass 1 only queues: start a worker yourself. The PC one asks for the vault password, so nothing can start it unattended.
- The cast draft waits until every speaker in the chapter has a name decided on the names page.
- A step that failed shows its last error line; the full output is `review\runs\<chapter>.<step>.log`.
- Stopping pass 1 leaves its queued jobs in the queue, so a worker keeps taking them. Start waits for them again.
- To run a finished step again (a new cast draft, say), use its command: the site starts only open steps. A moved border
  or a changed cast reopens the steps it affects by itself.
- A cancelled job needs a new batch: enqueue that scene by hand with another `--batch`, then wait and fetch it.

**First live run: one `open` clip, before any footage.** The urllib PUT and GET have never run against real S3 (the
tests use a fake broker). Prove them on one non-copyrighted clip first (data class `open`, a clip you may share), by
hand, through the vault (`./scripts/with-secrets.ps1 -Names FLEET_ADMIN_TOKEN,FLEET_BROKER_URL -- <command>`).
Before it: `git pull` the checkout you run from (an old `main` has no `--via-broker`), and check the vault's token is
the broker's. The broker reads Secret Manager's latest `fleet-admin-token`; after a rotation the vault keeps the old one
and the broker answers 401. Compare and refresh without printing it:

```powershell
$sm = ((gcloud secrets versions access latest --secret fleet-admin-token) -join "").Trim()
if ($sm -eq (Get-Secret -Name FLEET_ADMIN_TOKEN -Vault fleet -AsPlainText).Trim()) { "match" } else {
  Set-Secret -Name FLEET_ADMIN_TOKEN -Vault fleet -Secret $sm; "refreshed" }
Remove-Variable sm
```
The ids must be `ch<N>` for the chapter and `ch<N>-s<NNN>` for the scene, the scene prefixed by its chapter (such as
`ch9` and `ch9-s001`): `fleet-results` refuses any other form. Write the manifest by hand (`fleet-segment run`
places scenes by matching speech against the game's script, so it finds nothing in a non-game clip). For one short
clip (30 s or less, so one piece; `MAX_PIECE` in `fleet_segment/shots.py`):

```powershell
$scene = "<open folder>\ch9-s001"
New-Item -ItemType Directory -Force "$scene\shots" | Out-Null
$sha = (Get-FileHash <clip>.mp4 -Algorithm SHA256).Hash.ToLower()
Copy-Item <clip>.mp4 "$scene\shots\$sha.mp4"
# tab-separated; the header must match exactly; length in seconds
"shot`tpiece`tstart`tlength`tfile`tsha256", "001`t1`t0.000`t<seconds>.000`tshots/$sha.mp4`t$sha" |
  Set-Content -Encoding utf8NoBOM "$scene\manifest.tsv"
```

Don't press Run pass 1 on it: the panel sends pass 1 as `footage`. Then:

```powershell
uv run --project broker fleet-enqueue --manifest <open folder>\<scene>\manifest.tsv --model qwen3-vl:8b-instruct --prompt-version pass1-v2 --data-class open --batch <scene>-pass1-open --via-broker
uv run --project broker fleet-results wait --data <open folder> --chapter <chapter> --scene <scene>
uv run --project broker fleet-results fetch --via-broker --data <open folder> --chapter <chapter> --scene <scene>
```

Only when that works, run a footage scene from the panel.

**Steps:**
1. Start a footage worker (the laptop, or `colab2`; the PC worker stays off unless you choose it, ADR 0063).
2. `uv run --project review fleet-review serve --data <footage folder>`; open a confirmed scene.
3. Press **Run pass 1** under the border review. The panel shows: Signed in (Secret Manager), Cut shots (it runs
   `fleet-review export`, then `fleet-segment shots --scene`), Enqueued (jobs, uploaded, already there), Running
   (done, leased, queued, dead; polled every 15 s), Fetch ("N of N fetched", results in `<scene>\pass1\`).
4. The chapter view shows a dot per scene: hollow not run, filled dark (light in the dark theme) running, green
   done, red failed. The queue lists
   confirmed scenes as "pass 1 not run" after every review reason.

**If it stops:**
| The panel says | Do |
|---|---|
| Install the Google Cloud CLI | install it, then press Run again |
| Run `gcloud auth login`, then press Run again | log in, press Run again |
| Your account needs Secret Manager Secret Accessor on fleet-admin-token | grant it (console or Terraform) |
| Cut shots: no manifest rows ... | the scene is not confirmed or not exported; the output lines say why |
| Enqueued: ... PUT file N: HTTP 400 | that clip's bytes do not match the manifest: run Cut shots again (Run again) |
| Nothing leased for 5 min: is a footage worker running? | start one; the run keeps waiting |
| N job(s) dead | read why in fleet-progress, fix the cause, press Requeue next to each, then Run again |
| Running: N job(s) cancelled ... | a cancelled job keeps its id, and Run again uses the same batch, so it stays cancelled: enqueue the scene by hand with a new `--batch` such as `<scene>-pass1-2` (the by-hand steps below), then press Run again |

- One run per scene: a second press or tab gets "already running". A fleet-review restart loses the live view only;
  press Run again: shots reuse their clips, enqueue merges by job id (the broker keeps one job per id), fetch keeps
  what it has.
- Upload URLs live 300 s (`s3.PUT_SECONDS`). A scene's clips go up in chunks, so the client re-signs the clips not yet
  uploaded when their URL is older than `s3.PUT_SECONDS - 60`, which is 240 s; S3 checks a URL when the PUT starts,
  so a slow uplink does not hit a 403 halfway through a 43-clip scene.
- Footage inputs expire after 14 days. When it signs an upload, the broker checks the clip in `inputs/footage/`:
  under 7 days old, it is kept and not uploaded again; older, it is deleted and uploaded anew, which restarts its
  clock (ADR 0069). A job whose input expired before a worker read it ends dead and keeps its id. Press Run again
  (the clip goes up anew), press **Requeue** next to the dead job, then press Run again to wait and fetch.
- `fleet-results wait --max-minutes 0` checks once and does not wait (default 720 minutes). The panel does not pass
  `--max-minutes`, so Running waits as long as it takes.
- By hand, the same steps as the first live run above, with `--data-class footage`, `--data <footage folder>`, the
  scene's own manifest and `--batch <scene>-pass1`, the panel's batch: another batch name makes new job ids for the
  same clips, so each clip runs twice. Run each through
  `./scripts/with-secrets.ps1 -Names FLEET_ADMIN_TOKEN,FLEET_BROKER_URL --`.
- **Shutdown:** stopping fleet-review (Ctrl+C or closing it) kills every running step's process tree, so no
  `fleet-results wait` is left polling with the admin token in its environment, and no step starts once shutdown
  begins. Press Run again after the restart.

**Parked follow-ups (not built; none blocks the first run):**
- A Stop button on the panel (today: close fleet-review).
- Step timeouts: a step that hangs has none, including `wait`, which the panel could start with `--max-minutes`.
- `run_tree` ignores its args (found in review, not yet fixed).
- Ctrl+C under the POSIX process group (the child group does not get the signal the way a Windows console does).
- Cleanup after `atexit` or a hard kill (power loss, Task Manager): children can outlive fleet-review.
- The POSIX reap race: a PID could be reused between a child's exit and the kill (Windows is PID-reuse safe).

**Expected:** "N of N fetched" with N the scene's shot count; every result in `<scene>\pass1\`.

**Last drilled:** 2026-12-06, the first live run by hand: one 10 s CC-BY clip (Big Buck Bunny sample) as `open`,
`ch9-s001`, worker `colab2`. Enqueue (real presigned PUT), lease, worker GET, result, fetch: "1 done, 0 pending, 0
mismatched", one `pass1/001-1.json` (5 frames, a correct description). Two stops before it worked: a stale checkout
and a stale vault token (see above). The same day, the panel's first footage run: `ch1-s004` from Run pass 1 (no
vault; the token from Secret Manager), worker `colab2`: "3 done, 0 pending, 0 mismatched", 3 well-formed results. Its
clips were "already there" (an earlier run under 7 days old), so it did not upload; the open run above proved the PUT.

## Rendering on the fleet (ADR 0094)

Renders a `.blend` animation (Cycles) across whichever of your machines run a worker with `render` in its runner
list. Data class `open`: only the scene's own files leave the PC.

**Before the first render (the maintainer, once).**
- Nothing to fill in: the Blender 5.2.3 pins (`PINS` in `worker/src/fleet_worker/render/blender.py`) hold the real
  sha256 of both official builds. The Windows zip was downloaded, hash-checked and rendered by the opt-in smoke run;
  the Linux archive's hash and its link pre-check (79 symlinks, all inside, no hard links) were verified too. Builds
  download from two mirrors first (Berkeley OCF, NLUUG) and download.blender.org last, because download.blender.org
  answers automated clients with HTTP 403; only the pinned sha256 is trusted.
- The notebook's Ubuntu library list (`RENDER_PACKAGES`) is the likely set, not a verified one. Check it once with
  the Linux archive extracted in its own empty folder `$X`:
  `docker run --rm -v "$X:/b:ro" ubuntu:22.04 sh -c 'ldd /b/blender-5.2.3-linux-x64/blender | grep "not found"'`,
  then install the list in the container and expect no `not found`. Correct the list in the notebook if it differs.

**Workers.** Each machine downloads the pinned Blender (about 400 MB per version, sha256-checked) into its cache on
first use: `FLEET_CACHE`, else `%LOCALAPPDATA%\fleet` (Windows) or `~/.cache/fleet`. Inputs are cached there too
(`FLEET_INPUT_CACHE_GB`, default 5), so a machine downloads each scene once. Needs worker 0.0.10 or later (the
`worker-v0.0.10` release; the Colab notebook installs a release wheel).
- Laptop (Windows, installed with the installer): update it once with the 0.0.13 installer (build it as in "Adding a
  contributor" step 4 and run `install.cmd` on the laptop: an update keeps the token and the model, no invite
  needed). That is the last manual update: from then on it installs the release the broker announces when it starts
  ("Releasing a worker update"). The Start-menu shortcut offers every kind (`-Runner auto`: pass 1 and render);
  to restrict it, start from a terminal:
  `powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\FleetWorker\app\start.ps1" -Runner pass1`
  (or `render`, `pass1,render`). Setting `FLEET_RUNNER` has no effect: `start.ps1` sets it for the worker.
- Colab: set `RUNNER = "pass1,render"` (or `"render"`) in the notebook's config cell. Blender downloads again each
  session.
- The PC: the same as the laptop, when the maintainer turns it on (`scripts/pc-worker.ps1`; ADR 0063: on demand only).
- Homelab: rendering there is a later follow-up (a VM resize, a memory cap, a worker-v0.0.10 pin bump).

**Submit** (on the PC, from the repo root: `--project broker` and `./scripts/` are relative):

```powershell
./scripts/with-secrets.ps1 -Names FLEET_ADMIN_TOKEN,FLEET_BROKER_URL -- uv run --project broker fleet-render submit <path>\shot.blend --frames 1-240 --chunk 10
```

The batch record (`jobs.json`) and later the frames go to `renders\<batch>\` under the repo root, which git ignores;
pass `--out <folder>` to both submit and fetch to keep them elsewhere.

`--blender VERSION` picks a pinned Blender (default and only pin today: 5.2.3; another version is refused);
`--scene NAME` for a scene other than the active one; `--batch NAME` for a label (default `render-<12 hex>`). It
packs the file with the same Blender; any missing file is listed and nothing is uploaded. Image, clip, volume and
cache sequences are refused for now, and so are simulation caches kept in folders on disk (a fluid domain's cache,
a geometry-nodes bake set to disk, a cloth, soft-body, particle or rigid-body point cache with disk cache on):
without them Blender would render the frames without the simulation and no error. Bake geometry nodes into the
file (packed) or remove the simulation. A movie clip, volume or cache that cannot be packed is sent beside the `.blend`
if it sits under the `.blend`'s folder. The archive may be at most 200 MiB. The last line printed is the batch name.

**Watch:** `fleet-dash` or `fleet-progress` with the batch name.

**Fetch:**

```powershell
./scripts/with-secrets.ps1 -Names FLEET_ADMIN_TOKEN,FLEET_BROKER_URL -- uv run --project broker fleet-render fetch <batch> --mp4
```

From the repo root again. Frames land in `renders\<batch>\frames\` in order, each checked against its manifest hash. Exit 3 while frames are
missing (it lists them); a script can poll it. `--mp4` encodes `renders\<batch>\<batch>.mp4` with ffmpeg (on PATH)
once every frame is there, at the file's frame rate.

**Re-submit.** The same file, Blender and range queue nothing new: finished chunks are reused. A dead chunk:
`uv run --project broker fleet-enqueue --requeue <job id>` (fetch prints the id).

**Sizes.** A chunk's zip may be at most 512 MiB (`max_result_bytes`, infra/gcp/fleet; the broker needs the Terraform
apply before it signs that much): for 4K EXR use `--chunk 2` or smaller. A job is given up after 6 hours. Results never expire (only
`inputs/footage/` has a 14-day lifecycle): full chunks cost about $11.5 a month per 1,000 and $115 per 10,000 at
$0.023 per GB-month, so delete old render results by hand; an expiry rule and an S3 budget alert are follow-ups. The
cap is one number for every job kind (any open-cleared token may sign 512 MiB), and `fleet-results` (the results
sync) still uses the 10 MB cap, so fetch renders with `fleet-render fetch`.

**When it fails.** `model_error: blender exit N`: the worker log holds Blender's last 20 lines. A GPU failure is
retried on the CPU by itself, once, in the time left: a nonzero exit, or an exit 0 with a frame missing or empty
(Cycles can log out of GPU memory and still exit 0); the manifest records the device. `bad_input: ... movie file`:
set an image format in the file's output settings (no CPU run for that).

**Stopping a worker mid-render.** One Ctrl+C finishes the chunk in hand. A second Ctrl+C (or Ctrl+Break, or closing
the console) exits at once and kills the Blender it started, by PID. On Windows Blender also sits in a Job Object
that ends it when the worker process ends in any way, even from Task Manager. On Linux a SIGKILL of the worker
(`kill -9`, an out-of-memory kill) can still leave Blender running: stop it by its PID (`ps -o pid,cmd --ppid
<worker pid>` before the kill, or find the `blender` under the worker's session).

## Agent jobs on the laptop (ADR 0117)

A Claude Code brief from the desktop runs on the laptop as a fleet job: the laptop copies the brief from the desktop
over SSH, runs `claude -p` in auto mode in its own worktree, and copies the hand-back back. The broker holds only
hashes. The desktop must be on (and reachable from the laptop over the tailnet) to hand a job over and to receive the
hand-back.

### One-time setup on the laptop

1. Quit ProtonVPN, check `ssh <desktop alias> "echo ok"` works with keys only (the remote-access setup; the laptop's
   alias for the desktop is `home`).
2. Register a worker token for the laptop, made on the laptop so it never leaves it (ADR 0118): there, set up the
   `fleet` vault if it doesn't exist (`docs/secrets.md`) and run `./scripts/new-worker-token.ps1 -Name laptop -Clearance derived`.
   Send only the printed entry to the desktop, which runs
   `./scripts/registry.ps1 add laptop -Clearance derived -Sha256 <its sha256>` and deploys the plan. With `derived`
   only, a `bad_input` failure is retried up to 3 times instead of ending at once (Q161); it fails fast, so that costs little.
3. Install the project's tools. The Metaphor profile needs Git for Windows, `gh`, `uv`/Python, PowerShell 7 (`pwsh`),
   Claude Code, and the .NET SDK version its `global.json` pins (plus Ghidra and the JDK it needs, only when the profile's `ghidra` build is used) (`winget install Microsoft.DotNet.SDK.<major>`, then `dotnet --version` inside the
   clone). Clone the project (for Metaphor, the mod repo) and make a Claude config folder of its own for the agent, e.g.
   `$env:LOCALAPPDATA\fleet\agent\claude-metaphor` (Metaphor's `scripts/setup/claude.ps1` takes no folder: create it
   by hand; the project's settings come from the repo's own `.claude/` in each worktree). Sign that folder in to Claude
   Code once: `$env:CLAUDE_CONFIG_DIR = '<that folder>'; claude` and `/login`. `gh auth login` too: the agent opens PRs.
4. Add the worker's guards and this machine's folder denies, from inside `pwsh` (Windows PowerShell 5.1's
   `pwsh -File` turns the `-DenyDir` list into one string):
   `./scripts/agent-worker/setup.ps1 -ConfigDir <that folder> -DenyDir '<game folder>', '<save folder>' -Python (Get-Command python).Source`.
   It is safe to run again; it keeps every other setting.
5. Write the profile file, e.g. `$env:LOCALAPPDATA\fleet\agent\profiles.json` (it holds this machine's paths: never
   commit it):

   ```json
   {"profiles": {"metaphor": {
     "repo": "<the clone>", "worktrees": "<a folder beside it>", "claude_config_dir": "<that folder>",
     "hooks_path": "<the repo's hooks folder>", "check": "scripts/check.sh full",
     "handback_checks": [["bash", "scripts/dev/require-stamp-before-handback.sh"]],
     "preflight": [["dotnet", "--version"], ["pwsh", "--version"]],
     "time_limit_minutes": 120, "usage_pause_minutes": 60, "usage_max_wait_minutes": 360,
     "builds": [
       {"name": "game", "dir": "<builds folder>", "files": ["<game folder>\\METAPHOR.exe"]},
       {"name": "ghidra", "dir": "<builds folder>", "files": ["<game folder>\\METAPHOR.exe"],
        "repo_paths": ["hook-signatures.json", "tools/ghidra/MetaphorBuild.java"],
        "command": ["pwsh", "-File", "scripts/ghidra.ps1", "build"],
        "rebuild_command": ["pwsh", "-File", "scripts/ghidra.ps1", "build", "-Rebuild"],
        "rebuild_paths": ["tools/ghidra/MetaphorBuild.java"]}
     ]}}}
   ```

   `preflight` commands run in the new worktree before claude starts (60 s each): `dotnet --version` fails inside a
   repo with a `global.json` when the pinned .NET SDK is missing, so a laptop without it stops in seconds with
   `reason: setup` and the failed command named in the report, instead of after a 22-minute check that never ends.
   The same commands also run once in the profile's `repo` at worker start and after a profile edit changes the
   version (ADR 0123): read the start-up output for `preflight failed at start`; a `did not start` there usually
   means the shell's PATH is stale, so open a fresh window and restart the worker.
   `after_job` (optional, ADR 0124) is a list of commands run after every job, 30 s each, in its worktree, for
   clean-up that must not outlive the job: `"after_job": [["dotnet", "build-server", "shutdown"]]` stops the compiler
   server a build leaves behind. A failure only warns (`after-job:` in the log, no output) and never changes the
   job's outcome; it is skipped while another agent job is running.
   The worker runs `handback_checks` as a plain command: where `bash` on PATH is WSL's `C:\Windows\system32\bash.exe`
   (as on the laptop), give Git Bash's full path instead, `"C:\\Program Files\\Git\\bin\\bash.exe"`. The `check` line is
   only text in the agent's prompt; Claude Code runs it through its own Bash tool (pin it with
   `CLAUDE_CODE_GIT_BASH_PATH` if needed).

6. Start the worker (up to 3 jobs at once by predicted memory, ADR 0130; `--max-agent-jobs 1` or
   `FLEET_MAX_AGENT_JOBS=1` is one at a time, and the most is 8). On the laptop also set `FLEET_MACHINE = 'laptop'`
   (its key in `observability/step-costs.json`; the agent's own environment passes `FLEET_MACHINE` and
   `FLEET_GATE_RESERVE_GB` on, which the gate inside its checks needs) and add `"peak_step": "mod-check-full"` to the
   Metaphor profile; see "Several jobs at once" below:
   `$env:FLEET_RUNNER = 'agent'; $env:FLEET_AGENT_PROFILES = '<profiles.json>'; $env:FLEET_AGENT_SUBMITTER = 'home'`
   (the laptop's SSH alias for the desktop), plus `FLEET_BROKER_URL` and `FLEET_RESULTS_HOST` as for any worker, then
   `./scripts/with-secrets.ps1 -Map @{ FLEET_WORKER_TOKEN = 'FLEET_WORKER_TOKEN_LAPTOP' } -- uv run --project worker fleet-worker`.
   Its start line lists `prompt_versions=agent-v1,agent-v2,agent-v3` (new jobs are `agent-v3`; `agent-v1` and `agent-v2` jobs still drain).
   Update every worker before anything posts `agent-v3` jobs (the relay, `fleet-agent`): the broker hands a worker only
   jobs whose prompt version it lists, so a worker without `agent-v3` never claims them and they wait queued.
   While a job runs it copies a progress report to the desktop every 5 minutes (below). At start it removes the worktrees whose PR is merged or closed,
   and those of attempts that failed (or never handed back) without a PR more than 7 days ago, `done` report-only ones
   included (ADR 0148); branches stay.

### Submitting from the desktop

```powershell
$game = (Get-FileHash '<game folder>\METAPHOR.exe').Hash.Substring(0, 16).ToLower()
$id = uv run --project broker fleet-agent submit brief.md --profile metaphor --base (git rev-parse origin/main) `
    --requires "game:$game" ghidra --serial-group geometry
uv run --project broker fleet-agent wait $id          # prints the hand-back JSON; exit 4 failed, 5 needs a decision
uv run --project broker fleet-agent watch $id         # progress every 30 s until the hand-back; no token needed
uv run --project broker fleet-agent follow-up $id "The merge queue reports a conflict in tools/Metaphor.FieldGeometry"
```

Both need `FLEET_BROKER_URL` and `FLEET_ADMIN_TOKEN` (`./scripts/with-secrets.ps1`). Briefs go to
`%LOCALAPPDATA%\fleet\agent\outbox`, hand-backs arrive in `...\inbox` (override with `FLEET_AGENT_OUTBOX`,
`FLEET_AGENT_INBOX`; on the laptop, `FLEET_AGENT_REMOTE_OUTBOX` / `_INBOX` name the same folders relative to the
desktop user's home).

**Report-only jobs (ADR 0148).** For a job that measures or researches and should open no PR, add `--report-only` to
`submit`. The agent is told to deliver a report and push nothing. It is `done` only with a non-blank report, a passed
check (here: everything the brief asked for was done) and no PR for any branch of the first job (`agent/<id>` and a
rerun's `agent/<id>-N`). Its hand-back also has `pr_state`: `none` (`gh` confirmed it), `found` or `unknown`, on every
ending, so a time limit or an error does not hide a PR; `watch` prints a line for the last two. The worker pushes nothing for it, not
at a decision stop and not at the time limit (`pushed: false`). Follow-ups stay report-only. The profile's
`handback_checks` run as for any job. A job `--after` it with `--base after` is blocked (it has no PR); give a 40-hex
`--base` instead. Its worktree goes 7 days after its newest attempt, at a worker start: the branch stays, uncommitted
files do not, so ask for what matters in the report. It is kept while its `HEAD` is on no branch (commits on a detached
`HEAD` exist nowhere else) or `git` cannot say; the worker then logs a warning with the job id at each start.

**Rollout order:** update and restart the laptop's worker first, then restart the relay (and use `--report-only`). A
worker without this change ignores the flag: the agent is told to open a PR, and no PR reads `not_delivered`.

`fleet-agent list [--limit N] [--offline] [--json]` shows the outbox's jobs, newest first (default 20): time, id,
profile, base, broker state (`?` if the broker is unreachable; `blocked by <id>` for a queued job whose predecessor is
not done, see below), and the hand-back's outcome, reason, check, PR, worker and elapsed time (`1h02m`, `5m03s`). For a
job still running it adds its latest progress (minutes elapsed, last tool, commits, current to-do). It
prints ids, codes and that one to-do line only, never the brief or the hand-back text. It lists this desktop's outbox,
so jobs submitted from another machine do not appear.

#### Chains: `--after` (ADR 0130)

A job can come after others, so a session queues a whole chain at once instead of waiting for each PR:

```powershell
$a = uv run --project broker fleet-agent submit part1.md --profile metaphor --base (git rev-parse origin/main)
$b = uv run --project broker fleet-agent submit part2.md --profile metaphor --after $a    # base defaults to "after"
```

`--after <job id>` is repeatable (up to 10 existing jobs; the broker refuses an unknown id and a repeat, and an id can
never point forward, so there are no cycles). The broker leases the job only once every `--after` job is `done`.
`--base after` (the default when `--after` is given) means the base is the profile repo's `origin/main` once each
predecessor's PR (branch `agent/<id>`, or `agent/<id>-N` after a rerun) is **merged**; with a 40-hex `--base` the job
starts from that commit as before and only waits for the predecessors to be done.

At lease the worker checks the PRs with `gh`: all merged, it fetches and starts from `origin/main`; one still open, it
gives the lease back (`POST /release`: no attempt counted, the broker will not offer the job for a minute, the worker
log says `job given back to the queue`); `gh` failing is not "unmerged": it gives the lease back too. A predecessor
that has no PR (it failed, or stopped for a decision) or whose PR was closed unmerged blocks the job for good: it
ends `dead` with `blocked_by_predecessor`, so it never loops. Nothing is cancelled for you: cancel or submit the chain
again. `fleet-agent list` shows a waiting job as `blocked by <id>` (the first predecessor not done). Each predecessor's
PRs are searched by branch name, so an old one is found; "no PR" blocks only when that search worked.

#### Several jobs at once on one worker (ADR 0130)

The agent worker takes as many jobs as memory allows, up to `--max-agent-jobs` (or `FLEET_MAX_AGENT_JOBS`, default
3), each on its own thread with its own lease and heartbeat. Before each lease it checks that `free memory - reserve -
the unreached peaks of its running jobs` covers the next job's predicted peak, and otherwise logs one line
(`holding: <free> MB free, needs <n> MB ...`) and asks again 5 s later. A job's peak is its profile's `peak_step`
cost from `observability/step-costs.json` plus 250 MB for the agent's own process tree; it counts in full until the
job's hand-back checks have run, then free memory already shows it. Settings (worker environment):
`FLEET_GATE_RESERVE_GB` (default 4), `FLEET_STEP_COSTS` (path of `step-costs.json`; default the one of the checkout the
worker runs from), `FLEET_MACHINE` (this machine's key in its `machines` map; default the host name; the laptop's
entry is `laptop`: set `FLEET_MACHINE=laptop` there). Add `"peak_step": "mod-check-full"` to the Metaphor profile.
Without a `peak_step`, or with a step missing from the costs file, or with no costs file, the worker runs one agent job
at a time and says why in one warning. A hold with nothing running for 10 minutes is a warning too, and at start a
warning says if the machine's memory less the reserve could never fit a job. `--max-agent-jobs` is at most 8;
`FLEET_MAX_AGENT_JOBS=1` is the way back to one at a time. A job whose hand-back checks fail and are re-run holds its
peak again until they have run again. A running job counts as activity for `--idle-exit`. The first Ctrl+C takes no new lease and
waits for every running job; the second kills every agent process and exits. While another job runs, a job's
`after_job` clean-up is skipped (ADR 0124). Other runner types, and a worker with several runners in `FLEET_RUNNER`,
keep one job at a time.

The hand-back also carries `started` and `finished` (UTC, ISO) and `elapsed_seconds` (from the job's start on the
worker to the hand-back, usage-limit waits included).

#### The relay: sessions submit without the token (ADR 0128)

Start it once per sitting; the token stays in its memory and it stops by itself after `--hours`:

```powershell
./scripts/with-secrets.ps1 -Names FLEET_BROKER_URL,FLEET_ADMIN_TOKEN -- uv run --project broker fleet-agent relay --profile metaphor
```

`--profile` is required and repeatable (the allowlist), `--max-jobs` (default 10, post attempts: submits and
follow-ups together, counted before the post, so an unanswered post counts), `--hours` (default 12), `--poll` (queue
scan, default 2 s), `--status-interval` (default 60 s). It fails at start without the token and exits 0 on Ctrl+C.
Each request prints one line (`<file>: <job id>`, `<file>: refused: <reason>` or `<file>: unconfirmed: <job id>`),
never the brief. It exits 2 if `queue`, `queue/done`, `queue/status` or `queue/work` is a symlink or junction (any
reparse point), at start or later: it would redirect where the relay writes. Request files that are links are skipped.

A session writes `<name>.tmp` into `FLEET_AGENT_QUEUE` (default `%LOCALAPPDATA%\fleet\agent\queue`), then renames it
to `<name>.json`; `.tmp` files are ignored. The name must be unique (use a uuid): 1-100 of `A-Z a-z 0-9 . _ -`,
starting with a letter or digit, not ending in `.result`. A name already served is refused and its result kept; a bad
name gets `rejected-<8 hex>.result.json`. Two kinds, and any other key or type is refused:

```json
{"kind": "submit", "brief": "<text>", "base": "<40 hex>", "profile": "metaphor",
 "requires": ["ghidra"], "serial_group": "geometry", "model": "claude-sonnet",
 "after": ["agent-<20 hex>"], "report_only": true}
{"kind": "follow_up", "job_id": "agent-...", "message": "<text>"}
```

(`requires`, `serial_group`, `model`, `after` and `report_only` are optional. `report_only` is `true` or `false` and
nothing else (ADR 0148); a follow-up takes it from the first job, so a follow-up request has no such key. `after` is a list of 1-10 different job ids of the form
`agent-<20 hex>` that this relay submitted in this run (like a follow-up; after a relay restart, chain with
`fleet-agent submit --after` by hand), and `"base": "after"` is accepted instead of 40 hex only when `after` is given,
ADR 0130; a chain is posted by writing the second request with the first's job id once its result file shows it. A bad
`after` is refused with nothing posted. The relay's `--max-jobs` counts every post.) A follow-up is accepted only for a job this relay submitted in
this run, and its hand-back's profile must be in the allowlist too. The relay first claims each request by renaming it
into `queue/work/<uuid>--<name>.json` and serves that file once; then it writes `queue/done/<name>.result.json`
(`{"job_id": ...}` or `{"error": ...}`, plus `in_reply_to`) and moves the request into `queue/done/`. Errors name a
fixed reason or an exception type, never a path or the brief; an unexpected failure before any post is
`internal error: <Type>`. Every result has `in_reply_to`, the sha256 of the request file's bytes: compute the sha256
of what you wrote and compare it, so you know the result is for your request and not a file someone else planted.

If the broker did not answer the post, or the post raised, the job may still exist: the result is `{"job_id": ...,
"error": "unconfirmed: ..."}`. That is not a refusal. Check `queue/status/<id>.json` (or `fleet-agent list`) before
resubmitting; the relay polls that job like any other. An unconfirmed job whose status stays `unknown` was not queued
and can be resubmitted under a new name. Every 60 s it writes `queue/status/<job_id>.json` (`state`, `updated`) for its
own jobs, and stops writing one once the job is final (`done`, `dead` or `cancelled`). A failed poll prints
`fleet-agent: status poll failed: <ExceptionType>` on stderr, once per job and type. Hand-backs still arrive in the
inbox. When a job it polls is done and its hand-back says `needs_decision`, it prints `<job id>: needs a decision`
once (never the question: answer with `fleet-agent follow-up` or `watch`). Its posts, like the CLI's, are `agent-v3`.

If the relay dies, or filing a result fails, the claim stays in `queue/work/`. At the next start each leftover claim
is filed as `{"error": "interrupted: it may have been posted; check queue/status or fleet-agent list --offline",
"job_id": ...}` (the job id only if it was recorded before the post) and is never posted again. A recovered job id is
polled for status only (at most `--max-jobs` of them); to follow it up, use `fleet-agent follow-up` by hand, because the
relay accepts follow-ups only for jobs it posted in this run. Result and status
files are written under a random temp name and renamed over the target, and a target that is a link is refused.
Accepted residual: a loop running as the same user that swaps a folder for a junction between the relay's link check
and its write can still win a tiny window. Such a process can already write those files directly; the relay only has to
be no easier a path.

**Progress and watching (ADR 0129).** While a job runs, the worker copies `<job id>.progress.json` to the inbox every
5 minutes, over the same SSH path as the hand-back. It holds: `schema`, `job_id`, `attempt`, `elapsed_seconds`,
`updated`, `tool_calls`, `last_tool` (the tool's name only), `todo` (the in-progress to-do's title, 200 characters),
`commits` since the base, and `changed` (up to 50 `{file, added, removed}`). It never holds file contents, tool inputs or
outputs, the brief, or model text beyond the to-do title, and it never reaches the broker. A failed copy is logged once
at WARNING and skipped; the job is unaffected. `fleet-agent watch <id> [--interval 30] [--timeout MIN]` prints it
every `--interval` seconds until the hand-back is in the inbox, then the outcome (for `needs_decision`: the question,
the options and the recommendation). It reads the inbox only, so it needs no broker token, and it does not check the
hand-back against the broker's hash (`wait` does). A report up to 5 minutes old, or none yet on a new job, is normal.
`watch` gives up after 24 hours by default (exit 3) and cannot see a dead or cancelled job, which never gets a
hand-back: use `wait` to see those. An outcome it does not know exits 1. The worker's git calls for the report take no
index lock, so they cannot collide with the agent's commits. Progress files are small and are not deleted: they pile up
in the inbox beside the hand-backs (`list` and `watch` ignore one once the hand-back is there); clear them by hand.

**A job that needs a decision.** An agent that meets something outside its brief's bounds (or options that differ in
cost, data class, scope or a hard-to-undo step) stops with a `decision`: the hand-back has `outcome: needs_decision`,
`reason: null`, `decision` (`question`, `options` of 1 to 6, `recommendation`, `context`) and `pushed`. For a
report-only job (ADR 0148) the worker commits and pushes nothing: `pushed` is always `false`, the work stays in the
worktree, and `pr_state` says `none` or `unknown`. One that has a PR is `failed: unexpected_pr` instead, with the
`decision` still in the hand-back. For any other job the worker has
committed what was uncommitted (`chore(agent): work so far, stopped for a decision`) and pushed the job's branch, with
no PR, no check and no resume loop. The profile's git hooks (private-info, secret and key scans) run on that commit;
a hook that edits files and fails it gets one retry. The job is `done` at the broker and is not rerun. Answer it with
`fleet-agent follow-up <id> "Go with option 2, because ..."`: that resumes the same session in the same worktree, which
the worker keeps 7 days like a failed attempt's. `pushed: true` means the work is committed and on the remote branch.
`pushed: false` means nothing was pushed (a hook refused the commit, or there is no network or remote): the work is
still in the laptop's worktree and the follow-up resumes there. If such a job already has a PR, a `decision` is ignored
(the normal path runs, and the worker logs `agent decision ignored`); a `decision` while the hand-back checks are being
resumed is `failed: bad_output`. An `agent-v1` job (queued before the upgrade) gets the old preamble and its `decision`,
if any, is ignored. An `agent-v2` job gets ADR 0129's preamble ("adapt"); `agent-v3` (ADR 0141) says a denied call
is not to be reached another way. A job that hits its time limit is still `failed: timeout`, and (ADR 0142) its
hand-back now has `pushed`: `true` when the branch's existing commits were pushed (no PR; uncommitted edits stay in the
worktree, uncommitted), `false` when there was nothing to push (no commit past the base), the push failed, or the
branch has a PR (any state) or gh could not say (half-done commits must not land on a PR with auto-merge on), so the
commits are only on the laptop and a follow-up resumes them. A report-only job (ADR 0148) is never pushed at the time
limit, so its `pushed` is always `false`, whatever `gh` says. The branch is resolved once to a commit, and that commit is
scanned for seeds and pushed. A branch with a seed file is not pushed and ends as `bad_input`; one whose seed check cannot run is
not pushed either and ends with the check's own reason (`model_error` when git failed). Neither has `pushed`. A
follow-up of an `agent-v3` job carries the same sentence as the preamble. A malformed `decision` (wrong type, over a
length cap, 0 or more than 6 options) comes back as `failed: bad_output`. To see whether the policy line needs tightening, count `needs_decision` hand-backs per
profile: `fleet-agent list --json` and filter on `outcome`.

The hand-back is `derived` text and stays on the two machines. Besides the report it carries `outcome` (`done`,
`failed` or `needs_decision`) and `reason` (a failure code when failed), the PR and head commit, the check result, the stamp,
`denied_calls` and `denied_tools`, the session id, the worker, and `usage_wait_minutes`: how long the job sat at the
usage limit (0 when it never did). Once the agent has run, a failure comes back as a hand-back with `outcome: failed`
(the job is `done` at the broker and is not rerun); `wait` prints `job <id> failed: <reason>` on stderr and exits 4.
Exit codes of `wait`: 0 done, 4 outcome failed, 5 outcome `needs_decision`, 1 dead, cancelled, unknown or a hand-back
that does not match, 3 its `--timeout`. `watch` exits 0, 4 and 5 the same way, 1 for an unknown outcome, 3 at its `--timeout` (default 24 h), and 2 for a bad
job id.

### Editing the profile file (ADR 0121)

Edit `profiles.json` while the worker runs: the next job uses the new version, with no restart (so no vault
password). The worker checks the file's modified time and size when a job starts and re-reads it only if they
changed. A job already running keeps the version it started with.

- Which version a job used: the worker logs `agent profiles reloaded: version <12 hex>, profiles [...]` (and
  `loaded` at start); that is the first 12 characters of the file's SHA-256. The newest such line before a job's
  start is its version.
- A bad edit (invalid JSON, a rejected key, no profile) is ignored: the worker keeps the last good version and logs
  one warning with the error, `agent profiles file ... changed but is not usable`. Fix the file and save; the next
  job loads it. A deleted or moved file is the same (one warning, last good kept).
- Which version a job used: each job logs `job <id> uses agent profiles version <12 hex>`. While the file has
  changed but is unusable, each job also logs a warning `running stale profile version X; the file changed at <time>
  but can't be used: <error>`: fix the file.
- Adding, removing or renaming a profile, or changing its worktrees, needs a restart: the broker routes by the holds
  advertised at start, so a new profile gets no jobs, and a removed one is still leased and its jobs fail retryable
  ("the profile file changed") and the worker pauses 10 minutes; after the broker's 3 attempts the job is
  dead and needs requeueing. The reload logs a warning when the names or a worktrees path differ from the start.
  The same goes for a build's holds and the worker token. A bad file at start still stops the worker.

### When it goes wrong

| Symptom | What to do |
|---|---|
| `wait` exits 4: `job <id> failed: setup` | A profile `preflight` command failed on the laptop (the report names it and its exit code); claude never ran and no worktree was kept. Fix the machine (install the tool), then submit again. |
| `wait` exits 4: `job <id> failed: not_delivered` or `check_failed` | The agent ended with no PR (`not_delivered`), or opened one whose check did not pass (`check_failed`). Read the report; send a `follow-up` or resume by hand as below. A job that was meant to open no PR: submit it with `--report-only`. |
| `wait` exits 4: `job <id> failed: no_report` | A report-only job (ADR 0148) ended with a blank report. Send a `follow-up` asking for it: the session and worktree are kept. |
| `wait` exits 4: `job <id> failed: unexpected_pr` | A report-only job has a PR (open, merged or closed) on one of its branches, from this attempt or an earlier one. The hand-back carries its number. A follow-up cannot recover it: closed and merged PRs count too. Close the PR if it is unwanted (auto-merge off), read the report, and submit a new job. |
| `wait` exits 4: `job <id> failed: pr_unknown` | `gh` on the laptop could not say whether a report-only job's branch has a PR (offline, not logged in). The report is there. Check `gh auth status` on the laptop and look for a PR of `agent/<id>` and of every `agent/<id>-N` (for a follow-up, `<id>` is the first job's); a `follow-up` checks again. |
| `wait` exits 4: `job <id> failed: bad_output` | The agent ran, but the hand-back check still failed after two resumes. The job is done at the broker (not rerun); the hand-back carries the PR if one was opened and the session id. Send the fix with `fleet-agent follow-up <id> "..."`, or resume by hand on the laptop with `claude --resume <session id>` in its worktree (`<worktrees>\registry.json` lists each attempt). |
| `wait` exits 4: `failed: timeout` or `failed: model_error` | The time limit, or claude exited with an error, after the agent had started. As above: a follow-up resumes the same session in the same worktree. A failed attempt without a PR keeps its worktree 7 days, then the worker removes it at start (the branch stays). |
| `wait` or `watch` exits 5: `needs a decision` | Not a failure: the agent asked. Read `decision` in the hand-back (`watch` prints it), answer with `fleet-agent follow-up <id> "..."`. The branch is pushed without a PR, except for a report-only job, where nothing is pushed; `pushed` says which happened. |
| `wait` says the job is `dead` (or `cancelled`) | `wait` shows no reason: read it with `fleet-progress agent` (every agent job is in batch `agent`; the viewer token needs `derived` in its clearance), which lists dead jobs with their reason codes. The cases below. |
| `dead` with `model_error` | Most likely the usage limit (the detail `usage limit` is also in the worker's log), or claude could not start on the laptop. A job waits at the limit with its lease held and resumes its session; it fails only after `usage_max_wait_minutes` (6 h) of waiting, and the broker retries it up to 3 attempts, each in a new worktree (the old one is kept, recorded as its own attempt). After the window resets: `fleet-enqueue --requeue <id>`. |
| `dead` with `bad_input` | The brief did not match its hash, names a profile or base commit the laptop lacks, or a local build failed: the build's log is `<builds folder>\<name>.log` on the laptop. A build failure removes the fresh worktree and branch (nothing ran in them). A `derived` token is retried up to 3 times first (Q161). |
| `wait` says the hand-back does not match | Another attempt overwrote `<inbox>\<id>.json` (a lease expired mid-job and a rerun finished too). The broker's hash is the accepted one: look at the laptop's branch for the attempt that won. |
| The job never leases | The laptop does not hold every requirement: compare `--requires` with the worker's start line, and check `--serial-group` (one job per group at a time), `--after` (`fleet-agent list` says `blocked by <id>`), and the worker log's `holding:` line (not enough free memory, or `--max-agent-jobs` reached). |
| `dead` with `blocked_by_predecessor` | A job `--after` another ran when the predecessor had no PR (it failed or stopped for a decision) or its PR was closed unmerged. Fix or follow up the predecessor, merge it, then submit the dependent job again. |

## A chapter through pass 2 v2 (ADR 0067)
**When:** a chapter's pass 1 results are fetched and you want the mod's `scene-card.json` per scene. Order:
1. Export the borders (movies included): `fleet-review export --data <footage folder>`.
2. Cut the shots, then run pass 1 (the section above).
3. `fleet-pass2 bible` writes the chapter's story bible draft; confirm it on the bible page (start `fleet-review`
   with `--table`: Save and Confirm need the script table). After placing speakers, `fleet-pass2 bible --placed`
   describes them. A plain re-run refuses while `bible.draft.json` exists, because a new draft leaves every review
   edit and click behind; `--replace` makes a new draft anyway and keeps the old one as
   `bible.draft.<first 12 hex of its sha256>.json`. To get "Seen without speaking" suggestions (ADR 0097) for a
   draft made without `--evt-dir` or before ADR 0097, run `fleet-pass2 bible --data <footage folder> --chapter <id>
   --table <table folder> --evt-dir <extracted events> --seen`: no model call; it writes `bible.seen.json` beside the
   draft (keyed by the draft's hash) and never touches the draft, so the review and its confirmation stay. Reload
   the bible page to answer them; a confirmed bible stays confirmed until you answer one.
4. Mark choices on the choices page, then run pass 2 (the next section).
5. Open the pass 2 page: confirm the texts per scene, confirm importance on the reference scenes, give verdicts on
   the sample.
6. Export again. A scene gets `scene-card.json` only when its texts are reviewed on the current `pass2.json`, its
   importance is confirmed (required for a reference scene or while the model's agreement is not yet trusted;
   otherwise the model's importance is used; a scene with only an opening description has none to confirm), and no entry is marked wrong; otherwise the export prints
   `<scene>: scene card refused: <reason>` and writes nothing. A rerun of pass 2 makes earlier reviews stale.
   The mod's copies are in `<chapter>/scene-cards/` (ADR 0113): delete `data/scene-cards` in the mod's folder, then copy
   this one there. Copying over it would leave the cards of renamed scenes behind.

7. **Movie scenes need a cue check** before their card goes to `<chapter>/scene-cards/` (ADR 0146). Export, then:
   ```bash
   fleet-pass2 check --data <data> --chapter ch1 --table <table> [--scene ch1-s001 ...]
   fleet-review export --data <footage folder>                          # again
   ```
   It **sends frames (which can show burned-in subtitles), cue texts and the looks of the people they name to
   Anthropic**, on the subscription, and, when a card's texts differ from the last exported one's, the scene's old and new
   texts. It changes neither the card nor `pass2.json`.
   - Verdict lines are `<scene> <cue> fail cut|judged` or `unchecked`; passed cues are only counted. `cut` means the frames around
     the time are in two shots. Fix the cue on the pass 2 page (or in the scene editor), export and check again.
   - `<scene> <cue> warning: stops the movie inside a spoken line`: an essential cue sits inside a line (by
     `lines.json`). It never blocks. Listen to it: if it cuts a word, move the cue or make it a detail.
   - The check is wrong about a cue: `fleet-pass2 check --data <data> --accept ch1-s001:silent:3`. It holds until that
     cue's time, short text or shots change, or the scene's footage or start does (check again after that).
   - `borders not settled`: confirm the scene's borders on the chapter page first; no check can run on it until then.
   - `<scene>/cue-check-answers.json` says what the judge saw for each thing; delete it to ask afresh.
   - `<scene> dropped: N (M important) <cue ids>`: read `<scene>/cue-dropped.json`. It never blocks.
   - `dropped: not checked` (or an export line `what its card dropped is not compared yet`): run `check` again. The old
     texts are kept until it has compared them.
   - Exit 3 is the usage limit: run it again later. Exit 1: a scene or a cue could not be checked.

## Pass 2 v2: the runner (`fleet-pass2 run`, ADR 0067, 0068, 0106)
**The default writer is Sonnet** through Claude Code, on the subscription (ADR 0106). It runs on the PC with no GPU load,
and **sends each scene's derived text to Anthropic** (shot descriptions, notes, bible), with the game's lines filtered out.
Sign in to Claude Code first. One chapter takes a few minutes and roughly 0.6 million tokens.
```bash
fleet-pass2 run --data <data> --chapter ch1 --table <table> --out <folder to try it in>   # then without --out
```
- `--out` writes the scenes and the run log there and nothing under `<data>`. A scene made by hand is kept either way.
  A run without `--scene` is refused until the reference gate passes, `--out` or not (see "Reference set").
- Exit 3 means the usage limit was reached: run the same command later, and finished scenes are skipped.
- The run log also holds `tokens` and `resolved_model` (what `sonnet` meant that day).

### Cue timing (`fleet-pass2 timing`, ADR 0145)
Movies only. Run it after `run` and **before reviewing**: it changes `pass2.json`, so a review saved on the old file goes
stale. The Pipeline page's Pass 2 step runs it by itself after writing, only for scenes that need it and have no saved
review. A run by hand checks no review: it can make one stale. It **sends frames (which can show burned-in subtitles),
cue texts, the looks of the people they name and, for a rewording, shot descriptions to Anthropic**, on the
subscription.
```bash
fleet-pass2 timing --data <data> --chapter ch1 --table <table> --report        # writes nothing, prints ids and times
fleet-pass2 timing --data <data> --chapter ch1 --table <table> [--scene ch1-s001 ...]
```
- Every cue it handles ends at least 0.2 s after the cut before it (`margin` on its line), or is flagged. A cue in a
  very short shot, or on a line that ends just before a cut, is flagged too: its frames are in two shots.
- A scene made by hand is skipped; `--report` shows what it would get. `--report` makes the frame calls but asks for no
  rewording, and it skips a scene whose record still matches.
- Finished looks are kept in `<scene>/timing-looks.json` (derived text) and reused. Delete it to look afresh.
- Each line is `<scene> <cue> moved|margin|reworded|unresolved|reword <old> -> <new>`, in seconds from the scene's start. Kept
  cues are only counted. An `unresolved` cue is unchanged and the pass 2 page shows the `cue-early` note on it.
- Exit 3 is the usage limit: run it again later, finished scenes and looks are not asked again. Exit 1 means a scene
  failed (its file is unchanged) or a `--scene` id is not in the chapter.
- `(a call failed)` on a line: a look or rewording timed out or was refused. Run the command again for that cue.

### Reference set (ADR 0134)
Every `fleet-pass2 run` without `--scene` (with or without `--out`) is refused until the reference gate passes. The
gate also fails when the reference has a newer version than the latest score run. A chapter with no score run of its own
uses the newest scored chapter's gate while the writer (model and prompt) is the one scored there (ADR 0149), so the steps are
needed once per writer, not once per chapter:
1. Approve the scenes in the scene editor with Use (they become hand-made).
2. `fleet-pass2 reference freeze --data D:/fleet-footage --chapter ch1 --scene ch1-s001 --scene ch1-s002 ...`
3. A draft run: `fleet-pass2 run ... --scene ch1-s001 ... --out <dir>` for the frozen scenes. Naming them with `--scene` is what
   lets the run draft scenes that are hand-made in `--data`; nothing under `--data` is written.
4. `fleet-pass2 reference score --data D:/fleet-footage --chapter ch1 --draft <dir>` (one Sonnet judge call per scene).
   A scene passes with coverage of at least 90% (or one partly covered cue and none missing), no false claim, no gap
   problem, concise at least 3 and timely at least 4 (ADR 0143).
5. **You** run `fleet-pass2 reference spot --data D:/fleet-footage --chapter ch1`. It reads the draft folder the run
   scored, refuses a draft that changed since, prints scene text and asks y/n for each spot check, so never run it
   through an agent. After a no, type the right verdict (its first letter is enough): it replaces the judge's when the
   gate adds up the scene (ADR 0144). Every claim judged false is asked, plus two random checks per scene. A no saved
   without a verdict is asked again.
6. `fleet-pass2 reference gate --data D:/fleet-footage --chapter ch1` exits 0 when the latest run passed with your
   verdicts in place, every spot check is answered and the judge agrees with you on at least 80%.

### The local writer (`--writer local`)
**Where:** the laptop, or `colab2` (copy the chapter's inputs to `/tmp` and delete them after, ADR 0039). **Never the
PC**: the PC worker is off by default and takes no heavy local load without asking (ADR 0063). The model is the one
`pass2/models.lock` pins (the 8B Instruct, provisionally until the ADR 0068 spike); the run refuses another build or a
Thinking edition. The model URL must be a loopback or private-network host unless `--allow-remote-model` (ADR 0082).
```bash
fleet-pass2 run --data <data> --chapter ch1 --table <table> --writer local [--scene ch1-s002 ...] [--ollama-url http://<laptop>:11434]
```
- One `<scene>/pass2.json` per scene, written atomically. A rerun skips a scene whose key (bundle, skeleton, checks,
  model digest, prompt version) matches, so a Colab disconnect or a sleeping laptop costs only the scene in flight.
- A scene too big for one call runs as windows (ADR 0099): each window, then the recap, is its own cached call in
  `<scene>/pass2.windows/`, joined into one `pass2.json` with `windows: N`.
- Each scene: `written`, `cached`, `skipped` or `failed` (still invalid after one repair; the old file stays).
  `skipped` for size happens only when no split plan fits: a single entry's window, or the recap call, is too large
  even for the largest `num_ctx`; the reason names the entry, the opening call (`open`) or the recap. The console
  prints codes and numbers only, never dialogue or model text.
- Run log `<data>/review/pass2-runs.jsonl`: one line per scene `{chapter, scene, model, prompt_version, status,
  first_codes, seconds, num_ctx, windows, failed_call}`; `first_codes` give the per-model rule 5 and rule 7 counts.
  `num_ctx` is the largest context the scene's calls asked for (`null` when none ran); a split scene logs
  `prompt_version` `pass2-v8w`, `windows` (its shot-window count, without the opening and recap calls; `null` for a
  single-call scene) and, when it failed, `failed_call` (`open`, `w3`, `recap` or `joined`; else `null`).
  `entries_asked` and `entries_returned` count the entries a single-call scene's repair asked for and got back (ADR
  0096 amendment: the repair keeps the clean entries and re-asks only the failed ones; the whole scene when the
  answer was not JSON or malformed); both `null` when there was no repair, and for split scenes.
  `swapped` counts the entries whose brief and full the code swapped because the brief was the longer (ADR 0096
  amendment 2; any scene, windows included; `0` when none; no text). `entries_missing_reasked` counts the asked ids the
  repair left out and one more small call asked for (single-call scenes only; `null` when there was no such call).
- **Prompt v8 (ADR 0115)** is the current prompt (`pass2-v8`; `pass2-v8w` for a split scene). No flag changed: the
  commands above are the same. What a movie scene's `pass2.json` and run log now hold:
  - A movie cue (`silent` entry) carries `at`, `shot_at` and `silence_after`, and no longer `room`, `gap`, `fits_chars`
    or `merged_from`. `shot_at` is the start of its first shot; `at` is that instant, or the end of the spoken line playing
    then; `silence_after` runs from `at` to the next spoken line (or the scene's end). There is one cue per moment and no
    gap limit, so the v7 merge no longer runs. In-engine scenes keep `room` and `fits_chars`.
  - The card and an event's orientation are the setup only: more than two sentences is a `setup` problem; a cue brief of
    more than two sentences is a `cue-sentences` problem. Each gets one repair, then the scene is flagged (`setup`,
    `cue-sentences`), not failed. A `fragment` is handled the same way. Messages hold ids and numbers only.
  - `cue-over-speech`: a movie cue whose shot starts while lines overlap until the next shot; its `at` is capped to a
    line boundary inside its own shot, so it plays over speech. Soft: listen to it.
  - Other flags you can see in a scene: `join-low`, `over-cap` (a text over its character cap, soft) and
    `choice-unknown`. `pause-needed` and `gap-overflow` no longer apply to a movie cue.
  - The run log's `cue_gaps` lists each cue of a written movie scene as numbers only: `id`, `at`, `silence_after`,
    `chars`, `spoken_s` and `slack_s` (silence after less the seconds to speak it; information, nothing fails from it).
  - A scene run under v7 or earlier is stale. Run it again before exporting: its cards run past two sentences and its
    cues lack `shot_at` and `silence_after`.
  - Command options: `fleet-pass2 run --help`; the review page that shows these flags: `fleet-review serve --help`.
- Exit code 1 when any scene failed or the chapter's inputs are missing.
- An all-skipped run exits 0 (a skipped scene is logged with `status` "skipped" but is not a failure), so count the
  `skipped` lines in the console output or the run log before trusting the chapter.
