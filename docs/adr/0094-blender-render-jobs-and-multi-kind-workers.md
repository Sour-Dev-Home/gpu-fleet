# 0094: Blender render jobs, a worker-downloaded Blender, and workers that take several job kinds

**Status:** Accepted (2026-12-08)
**Date:** 2026-12-07

**Builds on:** [0003](0003-content-addressed-results.md) (content-addressed results),
[0012](0012-context-hash-in-result-key.md) (context in the key), [0015](0015-data-class-clearance-capabilities.md)
(data class and capabilities), [0030](0030-colab-notebook-workers.md) (Colab Pro with units),
[0069](0069-runner-broker-signed-admin-transfers.md) (per-job-type step runner).
Design: [2026-12-07-blender-render-jobs-design.md](../superpowers/specs/2026-12-07-blender-render-jobs-design.md).

## Context

The maintainer makes Blender animations and wants them rendered across their own machines (homelab, Colab, laptop;
the PC later). They also want the fleet generalized beyond video description. Until now every worker process ran
exactly one kind of job, and nothing in the fleet runs a third-party binary.

## Decision

Approved in conversation by the maintainer on 2026-12-07; the ADR as written waits for their review.
1. **A new job kind, `blender-v1`.** Data class `open`. The packed .blend archive is the input, the frame range is
   the context, and a zip of the frames with a manifest is the result. The model field carries the Blender version,
   so the result key changes when the pin changes.
2. **The worker downloads Blender itself.** It uses a pinned 5.2 LTS build per platform, checks its sha256 and
   caches it. One install path serves Colab, the laptop, homelab, the PC and future volunteers.
3. **One worker, several kinds.** `FLEET_RUNNER` takes a list. The worker offers the union of its runners' kinds and
   sends each leased job to the matching runner. A runner that can't set up is dropped with a log line.
4. **No broker code change.** The result size cap rises to 512 MB by configuration.
5. **Scripts in a .blend never run on a worker** (`-Y`). Archive extraction refuses paths outside its folder.
6. **Volunteers are phase two.** No spot-check re-renders (maintainer: not worth it).

## Consequences

- Any machine with the `[render]` extra and a supported OS can render. Machines without it simply don't take
  `blender-v1` jobs.
- Chunks rendered on different GPUs can differ by sampling noise.
- Each machine downloads about 400 MB once; each Colab session downloads it again.
- Renders and pass 1 share machines with no priority between them.
- Colab render time spends the same unit balance as pass 1.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Worker downloads a pinned Blender | Per-backend installs (Ansible, notebook, by hand); a container image | A download per machine and per Colab session | Colab download time dominates short batches |
| One worker offers several kinds | One kind per process; priorities in the broker | No control over which kind a machine takes next | Renders crowd out pass 1 |
| Frame-range chunks, default 10 | Tiles or sample chunks for stills | Heavy stills don't parallelize | The maintainer renders heavy stills |
| `open` data, own machines first | A new "own machines only" class; volunteers now | Nothing private about the scenes | Volunteers join (phase two) |
| Accept noise differences across devices | One device class per batch | Barely visible noise seams between chunks | A seam is visible in a real render |
| No spot-check re-renders | Re-render a sample on a trusted machine | Trust in each worker's output | Volunteers join |

## Alternatives considered

- **A Blender worker image** (homelab and GKE only): rejected for the first version. Colab and the Windows laptop
  can't run it.
- **A priority field on jobs:** deferred. It is a broker schema change, and there is no crowding yet.

## Amendment, 2026-12-07 (planning and build; Accepted with the rest)

Rulings made while planning (docs/superpowers/plans/2026-12-07-blender-render-jobs.md):
1. `fleet-render` is a console script of the broker package, run with `uv run --project broker`: the admin
   transfer clients it reuses live there. The worker's `[render]` extra is empty.
2. A runner that downloads its own input can declare `wants_context` and gets `fetch_context()`.
3. `/fail` carries `blender exit N`; Blender's last 20 lines go to the worker log (JobFailed details are codes only).
4. Render job ids are `render-<start>-<16 hex of the result key>`, independent of the batch, so a re-submit reuses
   finished chunks; a job keeps its first batch label.
5. Render inputs are cached by sha256 (FLEET_INPUT_CACHE_GB, default 5), re-hashed on reuse. Footage never is.
6. The pin table is keyed by version, with one row: 5.2.3 (the official portable builds). The job's model selects
   the build, so a second version is one more row; `submit --blender` defaults to 5.2.3 and refuses others.
7. The chunk context may name a scene (`-S`, placed before `-o`/`-s`/`-e`).
8. `fleet-render fetch` exits 3 while frames are missing.
9. The homelab is out of the first version (maintainer, 2026-12-07). Rendering there is a later follow-up that needs
   a VM resize (the VMs have 1 GB and 1 core), a memory cap on the unit, and a worker-v0.0.10 pin bump.
10. The homelab pins worker wheel 0.0.2, so rendering there needs a `worker-v0.0.10` release (the maintainer tags
    it; tags are restricted) and a pin bump; the Colab notebook also installs a release wheel.

The result cap: a `max_result_bytes` Terraform variable (default 512 MiB, at most S3's 5 GiB single PUT) feeds the
broker's existing `FLEET_MAX_RESULT_BYTES`. 512 MiB is about 10 frames of 4K PNG. Accepted trade-offs:
- **Results never expire.** Only `inputs/footage/` has a 14-day lifecycle (infra/aws/fleet/main.tf). At about
  $0.023 per GB-month, full 512 MiB chunks cost about $11.5 a month per 1,000 chunks and about $115 a month per
  10,000. No expiry is added: results are content-addressed and re-submit reuse depends on them. Follow-ups for the
  maintainer: a render-results expiry and an S3 budget alert.
- **One global cap for every job kind.** Any open-cleared worker token can now sign a 512 MiB result instead of
  10 MB. A per-kind cap needs a broker service change, which this plan excludes; S3 enforces the signed size.
- **The Terraform default differs from the broker's built-in one** (536870912 against 10_000_000), so applying
  without setting the variable raises the cap. That is intended.
- **The admin results-sync CLI** (`broker/src/fleet_broker/results.py`) still reads with the 10 MB
  `DEFAULT_MAX_RESULT_BYTES`, so a render batch through it reports "over the size cap". `fleet-render fetch` is the
  render path.

Controller rulings made while building, for the maintainer to approve:
- **a. Download source.** The pin entry holds an ordered URL list: the Berkeley OCF mirror
  (`mirrors.ocf.berkeley.edu/blender/release/Blender5.2/<file>`), then the NLUUG mirror
  (`ftp.nluug.nl/pub/graphics/blender/release/Blender5.2/<file>`), then download.blender.org last, because
  download.blender.org answers automated clients with a Cloudflare challenge (HTTP 403), even from the maintainer's
  own shell. `ensure_blender` tries them in order and moves on after an HTTP error or a hash mismatch; the pinned
  sha256 (from the official `blender-5.2.3.sha256`, identical on both mirrors) stays the only trust anchor. This
  replaces the earlier wording "official archives from download.blender.org only". Both hashes are filled: the
  Windows zip was downloaded, verified and rendered by the opt-in smoke run, and the Linux archive's hash and link
  pre-check (79 symlinks, all inside, no hard links) were verified. Trade-off: two third-party mirrors join the supply path; a compromised mirror can only cause a refusal, never a
  wrong build.
- **b. Sequences refused.** `submit` refuses image, clip, volume and cache sequences. The spec is silent; it fails
  closed with a clear message. Trade-off: scenes that use sequences can't render yet; the alternative, sending whole
  folders, risks uploading far more than the scene.
- **c. The broker package imports the worker package.** Only the admin `fleet-render` CLI imports `fleet_worker`; the
  broker service never does. This departs from ADR 0012's "share no code". Trade-off: the two packages now version
  together for that CLI; the alternative, copying the pack and chunk code, would let the two drift apart.
- **d. "No broker code change" means no broker service code change.** The admin CLI is new code in the broker
  package. Trade-off: the package grows; the running service is untouched and needs no redeploy for the CLI.
- **e. Timeout kills the process tree.** A render timeout kills Blender's whole process tree while it runs (its own
  process group or session; `taskkill /T` on Windows). Helpers that outlive a clean exit are not killed; the output
  reader is bounded at 5 s instead. Trade-off: a stray helper can survive a clean exit; the alternative, killing
  by name, could hit unrelated processes.
- **f. Commits written by an agent name the writing model in their trailer** (a process note). Trade-off: none for
  the product; it keeps history honest about who wrote what.

Final-review rulings (same day, for the maintainer to approve with the rest):
- **g. The lease heartbeat runs until the completion is accepted**, through the result upload, for every runner.
  A 512 MiB chunk on a home uplink outlasts the 60 s lease. Trade-off: one more background thread per job for the
  upload's length; the alternative, a longer TTL, would slow the recovery of every crashed worker's jobs.
- **h. No Blender outlives the worker.** The runner registers each live Blender; the exit-now path (second Ctrl+C,
  SIGBREAK) and the interpreter's exit kill their trees by PID, only while they run. On Windows each Blender also
  joins one Job Object per worker with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, so a worker killed from outside
  (Task Manager, TerminateProcess) takes Blender with it. Trade-offs: a helper Blender starts in the instant before
  it is assigned to the job stays outside it; on POSIX a SIGKILL of the worker can still orphan Blender (no
  `PR_SET_PDEATHSIG`: it needs a `preexec_fn`, unsafe with threads); helpers left after a clean exit (e) now end
  with the worker on Windows.
- **i. A GPU run that exits 0 with a frame missing or empty is re-run on the CPU**, like a nonzero exit (once, in
  the time left). A movie output stays `bad_input`. Trade-off: a scene that is broken on every device renders twice
  before failing.
- **j. Simulation caches on disk are refused at submit**: fluid domain caches, geometry-nodes bakes set to disk,
  and point caches with disk cache on (cloth, soft body, particles, rigid body world). Fails closed like (b). The
  survey guards every `bpy` access, so an API difference in another Blender version skips that one item (printed),
  never the packing. Trade-off: those scenes can't render yet, and a skipped survey item could let one through;
  simulation zones that are not baked at all are not detected (they also render wrong per chunk).

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Content-derived render job ids | Batch-scoped ids | A job shows under its first batch only | Two batches share chunks often |
| Input cache for render only | Cache every input | Nothing for pass 1 (footage must not persist) | Another `open` kind reuses inputs |
| Lazy download of non-default Blender versions | Provision every pin at startup | A first job on a new version starts slower | A version's download fails often mid-job |
| Homelab out of the first version | Render on the 1 GB VMs | No render capacity there until a resize | The laptop, Colab and PC are not enough |
