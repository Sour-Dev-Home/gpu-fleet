# 0039. Pass 1 footage jobs

**Status:** Accepted (maintainer, 2026-12-01; decisions Q149-Q162)
**Date:** 2026-12-01
**Builds on:** [0006](0006-lease-lifecycle.md) (leases, lazy expiry), [0012](0012-context-hash-in-result-key.md) (add-only
schema), [0015](0015-data-class-clearance-capabilities.md) (data class, clearance), [0025](0025-presigned-urls-and-aws-federation.md) (S3
inputs), [0026](0026-telemetry-signals.md) (telemetry), [0038](0038-batches-and-progress-view.md) (batches, the progress view).

## Context
Phase 9 reads the game's footage (Metaphor #1013): pass 1 describes each shot by itself, pass 2 (first appearance, order,
names) works on the cached descriptions. Pass 1 is the first job that sends copyrighted video to a worker, and the first that
can fail in a way the worker can name (the model answered, but not in the schema). Today a failed attempt is only a lease
that runs out: three attempts and 3 x the lease time are spent before a human sees "dead", with no reason.

## Decision
- **Footage inputs expire (Q149).** Objects under `inputs/footage/` in the results bucket expire after 14 days, through an
  optional `expire_prefix_days` map on the `private-bucket` module (`{"inputs/footage/" = 14}`). The module's two existing
  rules keep their empty filter; the new rule adds a third action on a narrower filter, which S3 accepts. Results are the
  cache and are kept; `derived` and `open` inputs are not expired. On a versioned bucket the prefix rule also removes
  noncurrent versions one day after they stop being current (an expiry alone only adds a delete marker); prefix keys must
  match `^[a-z0-9-]+(/[a-z0-9-]+)*/$`. The results bucket is unversioned today, so this is for the module's other users.
- **Who may receive footage (Q150).** Footage jobs go only to `pc` and to the maintainer's own Colab, `colab2`. The rule is
  who *controls the machine*, not who owns the hardware: a rented GPU or a volunteer's machine gets none, a notebook session
  the maintainer signs in to does.
- **`POST /fail` (Q151).** Worker role only, like `/complete`. Body `{job_id, lease_token, reason, detail, retryable}`.
  - `reason` is one of `bad_output`, `bad_input`, `model_error`, `oom`, `timeout` (422 otherwise).
  - `detail` is printable ASCII, at most 200 characters, may be empty. It is a **code-plus-counts message**
    (`json parse failed at char 412`, `frames=8 tokens=9120`), never model text, a file name or a title. The broker can
    enforce only the length and the charset (422 otherwise); keeping content out is the worker's job, so the route says so.
  - A stale, unknown, cancelled or finished lease is refused with **409 `{"detail": "lease lost"}`**, exactly as
    `/heartbeat` and `/complete` refuse it. A repeat of a `/fail` that already took effect finds no leased row either, so it
    is the same 409 (a worker whose first answer was lost learns the job is no longer its own, and moves on).
  - `retryable: true` ends the lease now: the job goes back to `queued` while `attempts < max_attempts`, else `dead`.
    `retryable: false` makes it `dead` now, **but only when the reason is `bad_input` and the calling token has `footage`
    clearance (Q161)**; any other non-retryable fail is treated as retryable (requeued if `attempts < max_attempts`, and the
    attempt still counts). A worker on a machine the maintainer does not fully control must not be able to kill a job, and
    only a bad input is a verdict no second try can change. The claim already counted this attempt (`attempts + 1` when it
    leased), so a fail adds nothing: three retryable fails kill a job at max 3, the same as three expired leases.
    `leased_by` is unchanged. A fail that arrives after the lease expired but before anyone re-claimed the job is still
    accepted, like `/heartbeat` (the token still matches); after a re-claim it is the 409.
  - Both store `last_error` = `"<reason>: <detail>"` (or just the reason when the detail is empty): a new add-only `TEXT`
    column (ADR 0012). **The detail is kept only when the failing token has `footage` clearance (Q162)**; from any other
    token `last_error` is the reason code alone, so a machine outside the maintainer's control never puts its text in the
    database or on the terminal. `last_error` is kept when the job later completes; the view shows it only for dead jobs
    (`fleet-progress` prints `failed: <last_error>` for a job that died by `/fail` and `lease expired` only for one that
    ran out of leases without a word).
  - **`POST /jobs/{id}/requeue` (Q161), admin only.** A dead job (or one dead only because its last lease ran out at max
    attempts and no claim has written that yet) goes to `queued` with `attempts` 0, `last_error`, `lease_token` and
    `lease_expires_at` cleared (`leased_by` stays as history). 200 `{"job_id", "state": "queued"}`; 404 `job_not_found`; 409
    `job_not_dead` for any other state. `fleet-enqueue --requeue ID` (repeatable) calls it.
  - Success is 204. The one UPDATE is conditional on the lease token and `state = 'leased'`, so a fail racing a completion or
    a cancel has exactly one winner.
  - Telemetry: counter `fleet.jobs.failed` with labels `reason` (5), `outcome` (`requeued` or `dead`) and `token` (one per
    registry entry), all low-cardinality; and one log line with the reason and outcome, never the detail.
  - The progress view lists `last_error` next to each dead job; `fleet-progress` prints it through its existing
    control-character `clean()`.
- **One schema-checked pass1 JSON (Q152).** The worker's output must parse and match the schema. Prompt, schema and sampling
  settings are versioned together as `pass1-v1`, which is the `prompt_version` and so part of the result key. One repair
  retry in the worker; if that fails too, `/fail` with `bad_output`. The repair re-asks with the same images and a note of
  what was invalid (not the bad answer, which would only add context). Two guards come before any answer is read, because
  a prompt that outgrows `num_ctx` makes Ollama drop the images and the model then invents a description that can pass
  the schema: `done_reason: "length"` fails the job (`bad_output`, no repair), and so does a `prompt_eval_count` below a
  floor of one token per 2048 pixels of frame (half the real cost) or missing (`model_error`). The result envelope, written
  by code, carries `input_sha256` beside the model digest and frame times.
- **The shot is the input (Q153).** The input is the shot's mp4; the worker samples frames with PyAV. The file is
  untrusted bytes for FFmpeg: it is opened as `mp4` only with `protocol_whitelist=file`, headers are checked before any
  frame is decoded (at most 3840 x 2160, 120 s, 4 streams, else `bad_input`), the job deadline also covers the decode loop,
  and the download stops at 200 MiB (the broker's footage cap) and is `bad_input`; so is a 404 on the input (expired
  footage), which is not retryable. PyAV is pinned `>=18.1.1,<19`: 18 is a new major (it ships its own FFmpeg build, so
  results do not depend on a system ffmpeg), and a major bump can change decoding or frame times, which would change
  cached results; a move to 19 needs a new prompt version, or a check that frames are bit-identical.
- **Sampling (Q154).** 1 frame per 2 s, at least 2 and at most 8, long side at most 1280 px, `num_ctx` 12288. Times count
  from the stream's own start time; a shot under 0.8 s pulls its edge margin in to a quarter of its length, so it still
  gets 2 distinct times; a file with no duration header uses frames over frame rate.
- **Model (Q155).** (superseded by [0042](0042-pass-1-instruct-model.md)) `qwen3-vl:8b`, pinned by Ollama digest in the worker's `models.lock`; the runner refuses a mismatch.
- **Trial clips (Q156).** Cut at shot boundaries, at most 30 s (a longer shot is split with 1 s of overlap), audio removed,
  720p, by `scripts/cut-clip.ps1`.
- **Colab (Q157).** Clips go to `/tmp` only, are deleted after each job and never go to Drive. `colab2` gains `footage` and
  `derived` clearance by a registry roll. On the worker, the clip is unlinked in a `finally`, the temp dir ignores cleanup
  errors (a Windows file lock must not crash the worker), and the start sweeps stale `fleet-pass1-*` dirs older than 30
  minutes. The container `/tmp` is sized for one clip: Compose tmpfs 512m, the Kubernetes ScaledJob a memory-backed
  `emptyDir` of 256Mi (which counts against the container's memory limit: a pass1 worker there needs that limit raised).
- **`scene` and `shot` (Q158).** Optional `scene` (same rule as a batch, `^[a-z0-9][a-z0-9-]{0,62}$`, a counter id such as
  `ch1-s007`, never a title) and `shot` (an integer 0 to 9999) on `POST /jobs`, any data class; nullable add-only columns.
  They are **not** part of the result key. The batch view adds `scenes`: `{scene, done, total}` per scene, at most 200,
  sorted by scene, within the viewer's clearance. A job's first enqueue keeps its scene and shot (the insert is idempotent).
- **`fleet-enqueue --files PATH...`.** One job per file, in the given order, `shot` = the file's 0-based position, with
  `--model`, `--prompt-version` (both required), `--data-class`, `--batch`, `--scene`. Each file is uploaded under the
  existing input key (the `--upload-inputs` code; a bucket is required). The job id is `<batch>-<first 16 hex of the
  input's SHA-256>`, never the file name (ADR 0038, "job ids carry no content"). A footage file over 200 MB (200 x 1024 x
  1024 bytes) is refused before anything is uploaded. The same content twice in one list (any names) is one job: the
  repeat is left out and counted in the output.
  - **The id hash covers the whole content address**: `first 16 hex of SHA-256("<input sha256>|<model>|<prompt
    version>")`, not the input hash alone. Otherwise a re-enqueue of the same shots as `pass1-v2` would meet the existing
    ids and the idempotent insert would silently drop the new jobs.
  - **Every file is PUT, even when the object exists.** The 14-day expiry counts from the object's write time; a HEAD that
    skipped the upload would leave an old clock running under the new job.
- **The trial (Q159).** One complete chapter 1 cutscene, then a pass 2 dry run by hand, judged against the guides.
- **Guides (Q160).** Copies of the guides and a cited checklist go into the Metaphor repo before the pass1 prompt is final.
- **Order does not matter in pass 1.** Jobs run in any order, results are cached, and a description records appearance only.
  First appearance, ordering and names are pass 2 (Metaphor #1013).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One shot per job | A whole cutscene of 15 shots as one request (about 120K tokens, about 18 GB of KV cache, over 16 GB of VRAM) | More jobs to enqueue and track | [NEEDS VERIFICATION] |
| Footage inputs expire after 14 days (a prefix lifecycle rule) | Expiring by an S3 tag or a separate footage bucket | A re-run after 14 days needs the clips uploaded again (`fleet-enqueue --files`; stored results are reused) | [NEEDS VERIFICATION] |
| `POST /fail` with a bounded, coded `detail` | Free text in `detail`; a second error code for a repeated `/fail` | A `bad_output` costs seconds instead of 3 x the lease TTL, but nothing in the broker stops a worker putting model text in `detail` (a rule for the worker's code) | [NEEDS VERIFICATION] |
| Retryable fails count toward `max_attempts` | Fails that do not count | A truly bad input from a volunteer's machine burns all its attempts before it is dead | [NEEDS VERIFICATION] |

## Napkin math (why one shot per job)
A shot of 8 frames is about 8 x 1000 = 8K tokens of image input, which is about 1.2 GB of KV cache at the model's size. A
whole cutscene of 15 shots as one request is about 120K tokens, about 18 GB of KV cache on top of the weights, which does not
fit in 16 GB of VRAM. One shot per job also makes each result independently cacheable and each failure small.

## Consequences
- A worker that can name a failure frees the job at once instead of after the lease runs out: a `bad_output` costs seconds,
  not 3 x the lease TTL. A worker that cannot report (a crash) is unchanged: the lease expires.
- `detail` is the worker's text in the broker's database and, through the viewer, on the maintainer's terminal. It is bounded
  and ASCII-only and goes through `clean()`, but nothing stops a worker from putting model text in it: this is a rule for the
  worker's code, checked in its tests, not enforced here.
- A footage input older than 14 days is gone from S3; a re-run after that needs the clips uploaded again (`fleet-enqueue
  --files` does it; results already stored are reused).
- Retryable fails count toward `max_attempts`: a systematic `bad_output` makes every job dead after 3 tries, which is the
  point (poison jobs stop), and `last_error` says why. So does a non-retryable fail that Q161 treats as retryable.
- A dead job is not final: `fleet-enqueue --requeue ID` puts it back with a fresh count. A volunteer's machine cannot
  kill a job and leaves only the reason code in `last_error`; the cost is that a truly bad input from such a machine burns
  all its attempts before it is dead (and footage never goes to such machines anyway, Q150).

## Noted during the build (not decided by the maintainer)
- **A second error code for a repeated `/fail`.** Rejected: the lease is gone either way; the same 409 keeps the worker's
  handling of `/heartbeat`, `/complete` and `/fail` identical.
- **Free text in `detail`, truncated.** Rejected: the view would print model output about copyrighted footage on a terminal.
- **Expiring footage inputs by an S3 tag or a bucket for footage.** Rejected: a prefix rule needs no change to the keys or
  the broker, and the data lock already covers the prefix.
