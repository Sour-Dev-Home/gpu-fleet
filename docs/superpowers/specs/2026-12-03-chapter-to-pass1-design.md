# Chapter to pass 1: shots, enqueue and results (design)

**Status:** approved by the maintainer 2026-12-03; ADR 0052 (Accepted).
**Builds on:** ADR 0031 (`--upload-inputs`, the caller's own credentials), 0039 (pass 1 footage jobs, `scene`/`shot`),
0048 (segmenter), 0046/0050 (fleet-review, confirmed borders). Spec B (pass 2) reads what this produces.

## Why

The segmenter places scene borders and fleet-review confirms them, and pass 1 describes one shot per job. Nothing in
between exists today:
- `scripts/cut-clip.ps1` cuts one shot by hand.
- No tool writes the shot manifest; `manifest.tsv` exists only in test fixtures.
- `fleet-enqueue --files` numbers shots from 0, while manifests number them from 1 (learning log, "settle which one is
  the contract").
- No command brings results back from S3.

Pass 2 needs, per scene, the shot list with times and every shot's pass 1 result on the maintainer's machine.

## Success

For a chapter with confirmed borders, three commands take it from borders to local pass 1 results:
1. cut the shots;
2. enqueue them;
3. fetch the results once the workers finish.

Each step can be rerun safely, and every shot keeps one number (1-based, per scene) everywhere: manifest, broker job,
result file.

## The shot contract

- A scene's shots come from its **confirmed** window (`borders.confirmed.json`; a scene that isn't confirmed is
  skipped, with the reason printed). Cuts are detected again inside that window with the segmenter's own scdet
  settings (`fleet_segment.edges`), because a confirmed border can lie outside the machine window whose cuts
  `borders.json` holds.
- Shots are the spans between the window's start, each cut, and its end. A span shorter than one frame at the
  video's fps is merged into the shot before it.
- **Shot numbers start at 1** within each scene, in time order. This is the contract for the manifest, the broker's
  `shot` field and the result files.
- A shot over 30 s is cut in pieces of at most 30 s with 1 s overlap (as `cut-clip.ps1` does, ADR 0039). Pieces keep
  the shot's number and add `piece` (1, 2, ...). A shot that isn't split has piece 1.

### `<data>/<scene>/manifest.tsv`

A tab-separated file with the header `shot  piece  start  length  file  sha256`.
- `start` is seconds in the source video (as the existing reader, `fleet_review.sources.import_manifests`, expects).
- `file` is relative to the scene folder (`shots/<sha256>.mp4`).
- Shot numbers are written as three digits (`001`).
- The existing reader uses only `start` and `length`, so it keeps working.

## Commands

### 1. `fleet-segment shots --data <footage> --chapter ch1 [--scene <id>...]`

For each confirmed scene (or the listed ones), it:
- detects cuts in the window;
- writes the clips to `<data>/<scene>/shots/`, with the same encoding as `cut-clip.ps1`: H.264 crf 23, yuv420p,
  720 px high, no audio;
- writes `manifest.tsv` atomically.

Reruns:
- A rerun reuses clips whose file already exists with the right hash.
- If the confirmed window changed since the last cut, the scene is cut again and the old manifest is replaced. The
  manifest records the window it was cut from.

Errors are one sentence each, exit 2 (as the segmenter's other commands). Clips and manifests stay in the footage
folder: copyrighted footage never enters the repo.

### 2. `fleet-enqueue --manifest <data>/<scene>/manifest.tsv --prompt-version pass1-v2 --data-class footage ...`

A new input mode beside `--files`. It enqueues one job per manifest row:
- `scene` = the folder name;
- `shot` = the manifest's shot number (1-based);
- the input is the clip.

The other flags work as with `--files` (`--batch`, `--model`, `--upload-inputs`). `--files` is unchanged. Its 0-based
`shot` stays as it is for ad-hoc runs, with a sentence in the runbook: use `--manifest` for chapter runs.

After the broker accepts the jobs, it writes `<data>/<scene>/pass1-jobs.json`, holding one entry per row:
`{shot, piece, job_id, input_sha256, model, prompt_version, data_class, result_key}`. The result key is computed with the same
function the broker uses (`fleet_broker.addressing`, ADR 0003/0012). A rerun merges by `job_id`.

### 3. `fleet-results fetch --data <footage> --chapter ch1`

For each scene's `pass1-jobs.json` it downloads `results/footage/<result_key>` with the **caller's own AWS
credentials** (the same rule as `--upload-inputs`, ADR 0031; no new role, no broker change). It writes
`<data>/<scene>/pass1/<shot>-<piece>.json`.

- A result that isn't there yet is reported as pending, not as an error. Rerun later.
- A downloaded file must parse, and its `input_sha256` and `prompt_version` must match the job entry. If not, the
  file is not written and the mismatch is reported.
- The command ends with a count per scene: done, pending, mismatched.
- It is a new console script in the broker package, beside `fleet-enqueue`, which already holds the S3 and
  addressing code.
- [NEEDS VERIFICATION, task 1 of the plan] Whether the maintainer's own AWS identity can read `results/footage/`
  today. If it can't, the plan stops and asks: granting read is an IAM change, which needs the infra review and the
  maintainer's sign-off.

## What it does not do

It doesn't start workers or watch the batch; `fleet-progress` and `fleet-timeline` already do that. It doesn't change
the broker's API or IAM. It doesn't run pass 2 (Spec B).

## Checks

- **Tests:**
  - **Shot splitting:** cut lists, sub-frame merges, over-30 s pieces with overlap, 1-based numbering.
  - **Manifest:** round-trips, and the existing importer still reads it.
  - **Rerun:** an unchanged window reuses its clips; a changed window cuts again.
  - **`--manifest` enqueue:** scene and shot are taken from the manifest; the request is built against a fake broker.
  - **`pass1-jobs.json`:** written and merged across reruns.
  - **The result-key function:** shared with the broker, and pinned by a test.
  - **Fetch:** done, pending and mismatched results, against a fake S3 client.
- **Mutation checks:** on the 1-based numbering, the 30 s split and the fetch hash check.
- **Invented data only:** a generated test-pattern video and invented borders.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Re-detect cuts in the confirmed window | Reuse `borders.json` cuts | One more scdet pass per scene (seconds) | Never; it's cheap |
| 1-based shot numbers as the contract, `--manifest` mode | Change `--files` to 1-based | Two numbering rules in `fleet-enqueue` (documented) | `--files` gets retired |
| A local job record (`pass1-jobs.json`) with computed result keys | A new broker endpoint listing result keys | The record must stay beside the clips | Results are needed from another machine |
| The caller's own AWS credentials for fetch | A broker download route or a new role | The maintainer must be logged in to AWS | Someone other than the maintainer fetches |
| `shots` in the segmenter package | A new package | The segmenter grows a cutting command | The cutting grows past one module |

## Out of scope

Pass 2 (Spec B). The `derived` signing path for the cloud broker (ADR 0043; pass 2 runs locally first). The card
runner (pass1-v3).
