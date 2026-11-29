# Phase 5 research (2026-11-28 and 2026-11-29)

Phase 5 puts workers on free or cheap notebook GPUs. Gathered by the `researcher` agent and measured by hand in
a browser on 2026-11-28; the first real Colab run was 2026-11-29. Rows marked UNVERIFIED rest on third-party or
unfetchable pages; re-check the live page before spending money. Identifiers of the live deployment (project,
bucket, service URLs) are left out on purpose.

## Colab: what the rules say

| Topic | Finding | Source | Notes |
|---|---|---|---|
| FAQ worker rule | Free runtimes without a compute-unit balance disallow "running distributed computing workers" and SSH or remote desktops. All tiers disallow proxies, multiple accounts and containerization used to get around anti-abuse measures. | Colab FAQ (research.google.com/colaboratory/faq.html) | This is why Q101 gates the notebook on a positive unit balance. |
| Session length | Free sessions last at most 12 h; Pro+ up to 24 h. The idle timeout applies only while no code is running. | Colab FAQ | The notebook stops claiming after 11 h, one hour inside the 12 h cap. |
| Background execution | Google's announcement (pasted by the maintainer, 2026-11-28): Google AI subscribers get priority access to faster accelerators; ONLY the AI Ultra tier gets uninterrupted background execution and premium GPUs. On Pro the browser tab must stay open. | Google announcement | So a Colab run is an attended batch, not a service. Whether Pro counts as a "positive compute-unit balance" for the worker rule: UNVERIFIED; the runtime's resources panel shows the balance. |
| Unit prices | T4 about 1.19 units/h, L4 about 1.71, A100 about 5.40 (third party, March 2026); AI Pro 200 units a month. | third-party | UNVERIFIED. Measured below: 1.87 units/h for the T4. |

## Colab: measured (2026-11-28, Colab Pro)

- Balance: **600 compute units** available. Q101's gate (a positive balance is shown) passed.
- Runtime: T4 (L4 was unavailable at the time) at about **1.87 units/h**, 51 GB RAM, **15 GB GPU RAM**, 235 GB disk.
  Napkin math: 600 units / 1.87 per hour is about 320 T4-hours; a 12 h session costs about 22 units.
- GPU menu then: G4, A100, L4, T4, H100, TPU v6e-1 and v5e-1.
- Ollama: its `install.sh` needs `zstd` on the Colab image (`apt-get install zstd`); then it installs in about
  **27 s** (client 0.40.19). The notebook does not run `curl | sh`: it downloads a pinned release archive and checks its
  SHA-256 first (Q104).
- First model request (qwen3-vl:8b, `num_ctx` 4096, cold): model **pull 37 s**; wall 128.0 s for 411 tokens at
  **37.7 tok/s**, load 55.1 s, GPU memory 6815 MiB. Generation itself about 10.9 s; about 62 s of the wall time is
  unaccounted for on the first request (CUDA initialisation and prompt evaluation, cold). 411 tokens for a
  two-sentence ask suggests qwen3 thinking tokens, so set `think: false` for real work. The smoke test passed 5/5.

## Colab: the first real run (2026-11-29)

- A Colab T4 worker (wheel `worker-v0.0.1`, its own named token) ran 5 `smoke-v1` jobs from the Cloud Run broker;
  results went to S3 `results/open` through presigned URLs (5 objects, 12 bytes each). Warm jobs took about
  **1.5 to 3 s** each.
- The jobs waited about **2.5 min** at the start: the leases of an earlier, killed session had to expire, and then
  they were re-offered. The lease safety net worked as designed.
- Idle exit verified: last job at 04:42:03, worker exit at 04:57:10 with "idle for 15m" and status 0 (**15m07s**).
- What broke, and where it is fixed (follow-ups a to d of the run):
  1. Every job failed "input not available (HTTP 404)": `fleet-enqueue --demo` registered jobs but never put the
     inputs at `inputs/<data class>/<sha256>`. Fix: `--upload-inputs BUCKET`.
  2. Colab's Python 3.13 has no `ensurepip`, so `python3 -m venv` failed. Fix: `venv --without-pip` and
     `python3 -m pip --python <venv>`.
  3. Under "Run all" the secrets pop-up (Grant access) timed out. Fix: a specific message.
  4. The legacy single-token secrets are unused once the registry is live. Fix: removed by Terraform when
     `worker_token_registry` is true.

## Kaggle (dropped)

All of this was UNVERIFIED (the docs render with JavaScript): about 30 GPU hours a week, 2xT4 or a P100, 12 h
sessions, an internet toggle, secrets, and unknown ToS on workers. Decision (2026-11-28): **Kaggle is dropped**. GPU
accelerators there need photo-ID verification and the maintainer declines to provide it. Phase 5 is Colab only
(attended batches); unattended runs stay on the local PC. Recorded in ADR 0030.

## Finding: `/healthz` on a public Cloud Run URL

`GET /healthz` on the public URL of a Cloud Run service returns Google's own HTML 404: Cloud Run reserves some paths
ending in "z". The container's internal startup probe is unaffected, and `POST /lease` without a token reaches the
app (JSON 401), so the app was fine and only the external check failed. The fix is a `/health` route (no trailing
"z") for outside checks, and a test that no route ends in "z" (Q106; ADR 0029). Reserved-path rule: UNVERIFIED in
Cloud Run's own docs, measured 2026-11-28.

## Decisions

Maintainer, 2026-11-28, "yes to all":

- **Q96** One full-clearance token per backend, private notebooks only.
- **Q97** The token comes from the platform's secret store into the worker's environment; never printed, never written.
- **Q98** A CI-built wheel on a GitHub release, installed by URL with `--hash` (PyPI and Trusted Publishing in phase 10).
- **Q99** A stop-claiming deadline plus a 15 minute idle exit. Colab is an attended batch with the tab open.
- **Q100** `notebooks/fleet-worker.ipynb`, committed clean with `nbstripout`.
- **Q101** Colab only with a unit balance shown. (Kaggle: only after reading its ToS; then dropped, above.)
- **Q102** A broker token registry: named tokens, SHA-256 hashes and a per-token clearance in one Secret Manager
  secret; a database table in phase 10; its own ADR (0029).
- **Q103** Phase 5 proves the path with the smoke runner.
- **Q104** Ollama from a pinned release archive with its SHA-256, `zstd` through apt, never `curl | sh`.
- **Q105** The worker's `--idle-exit 15m` and `--stop-claiming-after 11h`, generic flags.
- **Q106** `/healthz` renamed `/health` everywhere, with a test that no route ends in "z".

## Follow-ups raised by phase 5

- `scripts/mutate.py` needed a per-run timeout: a mutant made an unbounded test loop that grew to about 12 GB on
  2026-11-28, and an earlier one hung once. Now `--timeout` (default 300 s) kills the process tree.
- The `fleet-worker-tokens` secret gets `deletion_protection = true`.
- Image digests are read from the live service, not from files in a temp folder: a stale file nearly rolled the kill
  switch back to the pre-flood image (caught in plan review, 2026-11-28).
- Users of the old single cloud worker token switch to their own named token, and the unused legacy secrets go.
