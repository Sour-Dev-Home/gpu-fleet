# 0052. From confirmed borders to local pass 1 results: shots, `--manifest` enqueue, `fleet-results fetch`

**Status:** Accepted (maintainer, 2026-12-03)
**Date:** 2026-12-03
**Builds on:** [0031](0031-fleet-enqueue-upload-inputs.md), [0039](0039-pass-1-footage-jobs.md),
[0048](0048-segmenter-voice-anchors-evt-timing-picture-snap.md), [0050](0050-review-staleness-from-border-fields.md).
Design: `docs/superpowers/specs/2026-12-03-chapter-to-pass1-design.md`.

## Context
Scene borders are confirmed in fleet-review, and pass 1 describes one shot per fleet job, but nothing joins them:
- shots are cut by hand (`cut-clip.ps1`);
- no tool writes the shot manifest;
- `fleet-enqueue --files` numbers shots from 0 while manifests use 1;
- no command brings results back.

Pass 2 (next ADR) needs each scene's shot list and every shot's pass 1 result on the maintainer's machine.

## Decision
- **Shots.** `fleet-segment shots` cuts each confirmed scene into shots. It re-detects cuts inside the confirmed
  window, numbers shots from 1 per scene, splits shots over 30 s into 30 s pieces with 1 s overlap, and writes
  `<scene>/manifest.tsv` (`shot piece start length file sha256`) and the clips under `<scene>/shots/`.
- **Numbering contract.** Shot numbers are 1-based per scene in the manifest, the broker's `shot` field and the result
  file names.
- **Enqueue.** `fleet-enqueue --manifest` enqueues one job per manifest row, with `scene` and `shot` taken from the
  manifest. It writes `<scene>/pass1-jobs.json`, holding each job's computed result key. `--files` is unchanged.
- **Fetch.** `fleet-results fetch` downloads finished results with the caller's own AWS credentials and checks each
  one against its job record. It writes `<scene>/pass1/<shot>-<piece>.json` and reports what is pending.
- No broker API or IAM change. If the maintainer's identity can't read `results/footage/`, that grant gets its own
  infra-reviewed change.

## Consequences
- A chapter goes from borders to local pass 1 results in three rerunnable commands. Clips, manifests and results
  stay in the footage folder.
- The 0-based versus 1-based question is closed for chapter runs; `--files` keeps 0-based numbering for ad-hoc
  use.
- The job record beside the clips is what links a shot to its result. Losing it means re-enqueueing, which costs
  nothing, because results are content addressed.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Re-detect cuts in the confirmed window | Reuse `borders.json` cuts | One more scdet pass per scene | - |
| 1-based numbers and a `--manifest` mode | Make `--files` 1-based | Two numbering rules in one CLI | `--files` is retired |
| Local job record with computed result keys | A broker endpoint listing result keys | The record must stay with the clips | Results are fetched elsewhere |
| The caller's credentials for fetch | A broker download route or a new role | The maintainer must be logged in to AWS | Someone else fetches |

## Alternatives considered
- **A broker route serving result bodies:** simplest for the client, but it puts the broker on the data path and
  needs new auth. Rejected.
- **Keep cutting by hand:** no build, but about 15 shots per scene times 10 scenes, by hand, with error-prone
  numbering. Rejected.

## Implementation notes (Proposed, 2026-12-03; for the maintainer's approval)
Choices made while building, inside this decision:
- `fleet-segment shots` takes the video from `<chapter>/borders.json` `source` (no `--source` flag).
- The manifest records its window implicitly: the rows tile it (first start to last end); a rerun compares with a
  1-2 ms tolerance. The six-column header stays exactly as decided, so the old importer keeps reading it. The
  segmenter refuses a manifest whose rows don't tile in order: a repeated or skipped shot or piece, a start before
  0 s, or a gap or overlap between rows beyond 1 ms (the pieces of one shot overlap by exactly 1 s).
- Every rerun of `fleet-segment shots` on a scene with one of its manifests removes the clips no row names (not only
  after a changed window). A changed window also deletes `pass1-jobs.json` and `pass1/`, so pass 2 never reads
  results of shots that no longer exist. A hand-cut manifest is never overwritten (the scene is skipped), and so is
  a scene whose folder, `shots/` or `pass1/` is a link or a cloud placeholder (reparse point): never followed.
- `pass1-jobs.json` is `{scene, jobs: [...]}`; each entry also holds `data_class`, so fetch builds the object key
  from the record. Fetch uses, per manifest row, the last entry with the same shot, piece and clip hash, and
  refuses an entry whose stored result key differs from the recomputed one.
- Rows whose clips have the same content (two identical pieces) share one job: one POST, one result, and an entry
  per row with the same `job_id` and result key.
- Result files are `pass1/<shot, 3 digits>-<piece>.json`, the result's exact bytes. Fetch keeps a local file only if
  its `input_sha256`, `model` and `prompt_version` are the row's current entry's; it removes one that isn't (an
  older clip, another model, a row with no entry or a bad record key) and result files no row names. It deletes only
  plain files directly in `pass1/` and doesn't fetch a scene whose folder or `pass1/` is a link. A scene with a
  manifest but no `pass1-jobs.json` prints `<scene>: not enqueued`.
- `fleet-results` exits 0 with only pending or not-enqueued work, 1 on a mismatch, a link, or an S3 refusal, 2 on
  usage problems (or no record in the whole chapter) or missing/expired credentials.
- Accepted limitation: job ids hash the clip, model and prompt version, not the scene. The same clip in two scenes is
  one broker job, whose `scene` and `shot` are the first scene's (the broker keeps a job's first fields). Results
  are content-addressed, so fetch is right for both scenes; only the timeline shows the first scene.
- The broker job has no `piece` field: the pieces of one shot share `shot`, and the timeline orders them by
  `job_id`. Cosmetic; the record keeps the piece.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Window implied by the rows | A window column or a comment line | An explicit field; a 1-2 ms tolerance instead | The manifest gets a version field |
| Delete stale pass 1 state on a recut | Keep it beside the new shots | Old results must be fetched again (they stay in S3) | Never: they describe other shots |
