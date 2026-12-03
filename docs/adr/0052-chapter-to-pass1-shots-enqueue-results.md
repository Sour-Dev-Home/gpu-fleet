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
  1-2 ms tolerance. The six-column header stays exactly as decided, so the old importer keeps reading it.
- A changed window also deletes the scene's clips no row names, `pass1-jobs.json` and `pass1/`, so pass 2 never
  reads results of shots that no longer exist. A hand-cut manifest is never overwritten (the scene is skipped).
- `pass1-jobs.json` is `{scene, jobs: [...]}`; each entry also holds `data_class`, so fetch builds the object key
  from the record. Fetch uses, per manifest row, the last entry with the same shot, piece and clip hash, and
  refuses an entry whose stored result key differs from the recomputed one.
- Result files are `pass1/<shot, 3 digits>-<piece>.json`, the result's exact bytes. `fleet-results` exits 0 with
  only pending results, 1 on a mismatch or an S3 refusal, 2 on usage problems or missing/expired credentials.

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Window implied by the rows | A window column or a comment line | An explicit field; a 1-2 ms tolerance instead | The manifest gets a version field |
| Delete stale pass 1 state on a recut | Keep it beside the new shots | Old results must be fetched again (they stay in S3) | Never: they describe other shots |
