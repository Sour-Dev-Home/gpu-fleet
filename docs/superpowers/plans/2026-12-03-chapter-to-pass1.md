# Chapter to Pass 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Three rerunnable commands take a chapter with confirmed borders to local pass 1 results:
`fleet-segment shots` (cut + `manifest.tsv`), `fleet-enqueue --manifest` (+ `pass1-jobs.json`) and
`fleet-results fetch` (results into `<scene>/pass1/`), with one 1-based shot number everywhere.

**Architecture:** The segmenter gets a pure shot-contract module (`shots.py`: spans, 30 s pieces, the manifest
format) and a cutting module (`cutting.py`: re-detect cuts in the confirmed window, cut clips with the
`cut-clip.ps1` encoding, rerun logic), wired as a `shots` subcommand. The broker package gets `manifest.py`
(reads the same manifest, keeps the job record) used by a new `--manifest` mode in `enqueue.py`, and `results.py`,
a new `fleet-results` console script that downloads with the caller's own AWS credentials. The packages share no
code: one golden manifest file (`segmenter/tests/golden/manifest.tsv`) pins the format for the segmenter writer,
the review importer and the broker reader.

**Tech Stack:** Python >= 3.11; stdlib only in the segmenter (ffmpeg/ffprobe as subprocesses); boto3 in the broker
(already a dependency); pytest; uv.

**Spec:** `docs/superpowers/specs/2026-12-03-chapter-to-pass1-design.md` (binding) and
`docs/adr/0052-chapter-to-pass1-shots-enqueue-results.md` (Accepted). Read both before Task 1.

## Global Constraints

- Shot numbers start at 1 within each scene, in time order: manifest, broker `shot` field, result file names.
- A shot over 30 s is cut in pieces of at most 30 s with 1 s overlap; pieces keep the shot number and add `piece`
  (1, 2, ...); an unsplit shot has piece 1.
- A span shorter than one frame at the video's fps is merged into the shot before it.
- `<data>/<scene>/manifest.tsv`: tab-separated, header exactly `shot	piece	start	length	file	sha256`; `start` is
  seconds in the source video; `file` is `shots/<sha256>.mp4` (relative to the scene folder); shot written as three
  digits (`001`). Written atomically (`fleet_segment.table.write_atomic`).
- Clip encoding, as `scripts/cut-clip.ps1`: `-an -vf scale=-2:720 -c:v libx264 -crf 23 -preset veryfast
  -pix_fmt yuv420p -movflags +faststart`; clip named `<sha256>.mp4`.
- Cuts are re-detected inside the **confirmed** window with `fleet_segment.edges.detect` (same `FILTERS`).
- `fleet-segment` errors: one sentence, prefixed `fleet-segment: `, exit 2.
- `fleet-enqueue --manifest`: `scene` = the manifest's folder name, `shot` = the manifest's shot number; `--batch`,
  `--model`, `--upload-inputs` work as with `--files`; `--files` is unchanged (0-based).
- `<data>/<scene>/pass1-jobs.json` entries: `{shot, piece, job_id, input_sha256, model, prompt_version,
  data_class, result_key}` (see Deviations for `data_class`); `result_key` from `fleet_broker.addressing.result_key`;
  a rerun merges by `job_id`.
- `fleet-results fetch` downloads `results/footage/<result_key>` (the entry's data class) with the caller's own AWS
  credentials; writes `<data>/<scene>/pass1/<shot>-<piece>.json` (shot three digits, e.g. `001-1.json`); missing =
  pending, not an error; a file that doesn't parse or whose `input_sha256`/`prompt_version` differ from the entry is
  not written and is reported; ends with a count per scene: done, pending, mismatched.
- No broker API change, no IAM change, no Terraform/Docker/`.github` change. If Task 1 finds read is not allowed,
  STOP: an IAM grant needs the `infra-reviewer` agent and the maintainer.
- Clips, manifests, job records and results stay in the footage folder; never in the repo. Tests use a generated
  test pattern, invented borders and invented bytes only. Never print or commit game text, absolute user paths,
  account ids or personal information.
- Commits: conventional subject; body ends with exactly these two lines:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- Every behaviour change has a test that fails without it; narrow tests first, `scripts/check.sh` last.
- Line length 100 (`ruff.toml`); ruff and the other pre-commit hooks run in `scripts/check.sh`.

## Deviations from the spec (resolved here; confirm with the maintainer at review)

1. **Where the video comes from.** The spec's `fleet-segment shots` has no `--source`. The video is read from
   `<data>/<chapter>/borders.json` `source` (relative to `--data`; `fleet-segment run` and `import-manifests` both
   write it). Missing `borders.json` or `source` is a one-sentence exit 2.
2. **How the manifest "records the window".** The header is fixed to six columns, and the old importer
   (`csv.DictReader`) breaks on a comment line. The shots tile the window exactly, so the window is the first row's
   `start` to the last row's `start + length`; `same_window` compares with a 1-2 ms tolerance (times are kept to
   the millisecond).
3. **`data_class` in `pass1-jobs.json` entries.** Added beside the spec's fields so fetch builds
   `results/<data class>/<key>` from the record, not from an assumption (it is `footage` for chapter runs).
4. **Stale state after a recut.** When the confirmed window changed, `shots` also deletes the scene's
   `pass1-jobs.json`, `pass1/` and clips no row names: they describe shots that no longer exist, and pass 2 must not
   read them. Fetch also uses only the job entry matching each current manifest row (same shot, piece and clip
   hash; the last one enqueued wins), so an old entry never writes over a current shot's file.
5. **A hand-cut manifest** (the pre-segmenter header `shot start length sha256 file`) is never overwritten: that
   scene is skipped with the reason "move manifest.tsv aside".
6. **Exit codes of `fleet-results`:** 0 (pending is fine), 1 (something mismatched or S3 refused), 2 (usage, no
   record, or missing/expired AWS credentials).

These are implementation choices inside ADR 0052; Task 6 records them in an "Implementation notes (Proposed)"
section of the ADR for the maintainer's approval.

## Review Focus

1. **A scene not confirmed** (in `borders.json`, not in `borders.confirmed.json`, or named with `--scene` but
   unknown): skipped with the reason printed, no folder created, other scenes still cut. Test: Task 3
   `test_an_unconfirmed_scene_is_skipped_with_the_reason`, `test_an_unknown_scene_flag_is_skipped`.
2. **A confirmed window outside the machine window:** cuts are detected over the confirmed window, so a cut outside
   the placed window but inside the confirmed one becomes a shot border. Test: Task 3
   `test_cuts_come_from_the_confirmed_window_not_the_machine_one`.
3. **Sub-frame spans** (first, middle, last; and exactly one frame after ms rounding, which must be kept):
   Task 2 `test_a_sub_frame_span_joins_the_shot_before`, `..._first_span_joins_the_next`,
   `..._last_span_joins_the_shot_before`, `test_a_span_of_exactly_one_frame_is_kept`.
4. **A 30 s+ shot:** exactly 30 s is one piece; 31 s is two with 1 s overlap; numbering keeps the shot. Task 2
   `test_pieces_*`, `test_rows_number_shots_and_pieces_from_1`; mutation checks in Task 2.
5. **Rerun with an unchanged vs changed window:** unchanged reuses every clip (no ffmpeg); a damaged clip alone is
   recut; a changed window re-detects, replaces the manifest and drops stale state. Task 3
   `test_rerun_with_an_unchanged_window_reuses_every_clip`, `test_a_missing_or_damaged_clip_alone_is_recut`,
   `test_a_changed_window_cuts_again_and_drops_stale_state`.
6. **A manifest the old importer must still read:** the golden file is read by `import_manifests`. Task 2
   `review/tests/test_sources.py::test_import_reads_a_segmenter_manifest`; and an old hand-cut manifest is left
   alone (Task 3 `test_a_hand_cut_manifest_is_left_alone`) and refused by `--manifest` (Task 4).
7. **Pending vs mismatched results:** missing key = pending (exit 0); bad JSON, other `input_sha256` or
   `prompt_version` = mismatched, not written (exit 1); a tampered record key = mismatched with no GET. Task 5
   `test_done_pending_and_mismatched_per_scene` and neighbours; mutation check in Task 5.
8. **Credentials missing:** no credentials at all (real boto3 chain, no network) and an expired session both give
   one sentence naming `aws login`, exit 2; a 403 gives the allow-list hint, exit 1. Task 5
   `test_no_aws_credentials_is_one_sentence_and_exit_2`, `test_an_expired_session_is_exit_2`,
   `test_a_403_names_the_allow_list_and_exits_1`.

---

### Task 1: Verify the maintainer's AWS identity can read `results/footage/` (read-only; may STOP the plan)

**Recommended model:** sonnet (commands plus a judgement on 403 vs 404).

**Files:** none changed. Nothing is committed in this task.

**Interfaces:**
- Consumes: the maintainer's `aws login --profile fleet` session (ADR 0017); the results bucket name.
- Produces: a finding for the coordinator: READ OK (continue) or READ DENIED / CANNOT TELL (STOP).

What the repo already says (read, don't change): `infra/aws/fleet/main.tf:20` sets
`data_allowed_principal_arns = [aws_iam_role.broker.arn, var.admin_principal_arn]`, and
`infra/aws/modules/private-bucket/main.tf:159-179` denies `s3:*Object*` on `inputs/*` and `results/*` to every other
principal. So the bucket policy allows the admin role; whether the session the maintainer logs in with **is** that
role, and whether its IAM policy allows `s3:GetObject` and `s3:ListBucket`, can only be seen by asking S3.
`fetch` needs both: without `s3:ListBucket`, S3 answers 403 instead of 404 for a result that isn't there yet, and
every pending result would look like "access denied".

- [ ] **Step 1: Check the login (the maintainer may need to run `aws login --profile fleet` first, via the
  permission prompt; never ask for a key)**

Run (PowerShell):
```powershell
$env:AWS_PROFILE = 'fleet'
aws sts get-caller-identity --query Arn --output text
```
Expected: an `arn:aws:sts::<account>:assumed-role/<role>/<session>` line. Report only the `<role>` part (never the
account id or session name). An error saying the session expired or no credentials: ask the maintainer to run
`aws login --profile fleet`, then rerun.

- [ ] **Step 2: Get the bucket name**

Run:
```powershell
$B = $env:FLEET_INPUTS_BUCKET
if (-not $B) { $B = terraform -chdir=infra/aws/fleet output -raw results_bucket }
if (-not $B) { 'no bucket name: ask the maintainer for FLEET_INPUTS_BUCKET' } else { 'bucket name found' }
```
(`terraform output` only reads state. If `terraform -chdir` needs `init`, use `scripts/tf-fleet.ps1` the way the
runbook does, or ask the maintainer for the name.) Don't print the bucket name into the report.

- [ ] **Step 3: HEAD a key that cannot exist (proves GetObject AND ListBucket)**

Run:
```powershell
aws s3api head-object --bucket $B --key results/footage/0000000000000000000000000000000000000000000000000000000000000000
"exit=$LASTEXITCODE"
```
Expected: `An error occurred (404) when calling the HeadObject operation: Not Found`. A 404 means the bucket
policy's Deny did not apply (it would answer 403 before looking) and the identity may list the bucket, so a pending
result will read as pending. A `(403) Forbidden` means READ DENIED.

- [ ] **Step 4: HEAD a real footage result (if any exist)**

Run:
```powershell
$K = aws s3api list-objects-v2 --bucket $B --prefix results/footage/ --max-keys 1 --query "Contents[0].Key" --output text
if ($K -and $K -ne 'None') { aws s3api head-object --bucket $B --key $K --query ContentLength; "exit=$LASTEXITCODE" } else { 'no footage results yet' }
```
Expected: a byte count and `exit=0` (the ch1-s001 drill of 2026-12-01 left results). Don't download the body:
it holds derived text. `no footage results yet` is fine if Step 3 gave 404.

- [ ] **Step 5: The same check through boto3 (the path `fleet-results` takes; `aws login` needs `botocore[crt]`, which
  the broker's dev group has)**

Run:
```powershell
$env:CHECK_BUCKET = $B
@'
import os
import boto3
from botocore.exceptions import ClientError

try:
    boto3.client("s3").head_object(Bucket=os.environ["CHECK_BUCKET"], Key="results/footage/" + "0" * 64)
    print("200 (unexpected: that key should not exist)")
except ClientError as e:
    print(e.response["ResponseMetadata"]["HTTPStatusCode"])
'@ | uv run --project broker python -
Remove-Item Env:CHECK_BUCKET
```
Expected: `404`. `403` = READ DENIED; a `MissingDependencyException` means `uv sync --project broker` was not run
(run it and retry).

- [ ] **Step 6: Report and decide**

Report to the coordinator: role name, Step 3 status, Step 4 result, Step 5 status. Then:
- Steps 3 and 5 gave 404 (and Step 4 gave a size or "no results yet"): **READ OK**, continue with Task 2.
- Any 403, or a result you cannot interpret: **STOP the plan here.** Do not change IAM, the bucket policy or
  Terraform. Granting read is an IAM change that needs the `infra-reviewer` agent and the maintainer's sign-off
  (spec, "Commands" 3; ADR 0052 "Decision"). Tasks 2-4 don't depend on the finding, but don't start them without
  the coordinator's go-ahead.

---

### Task 2: The shot contract (pure functions) and the golden manifest

**Recommended model:** sonnet.

**Files:**
- Create: `segmenter/src/fleet_segment/shots.py`
- Create: `segmenter/tests/golden/manifest.tsv`
- Create: `segmenter/tests/test_shots.py`
- Modify: `review/tests/test_sources.py` (add one test and the `Path` import)

**Interfaces:**
- Consumes: `fleet_segment.table.SegmentError`.
- Produces (used by Task 3):
  - `MAX_PIECE: float = 30.0`, `OVERLAP: float = 1.0`, `COLUMNS: tuple[str, ...]`, `ROUNDING: float = 0.001`
  - `@dataclass(frozen=True) class Row: shot: int; piece: int; start: float; length: float; file: str = ""; sha256: str = ""`
  - `spans(start: float, end: float, cuts: Iterable[float], fps: float) -> list[tuple[float, float]]`
  - `pieces(start: float, end: float) -> list[tuple[float, float]]` (start, length)
  - `plan_rows(shot_spans: list[tuple[float, float]]) -> list[Row]` (file and sha256 empty)
  - `format_manifest(rows: list[Row]) -> str`
  - `parse_manifest(text: str, name: str = "manifest.tsv") -> list[Row]` (raises `SegmentError`)
  - `window(rows: list[Row]) -> tuple[float, float]`, `same_window(rows: list[Row], start: float, end: float) -> bool`
  - The golden file `segmenter/tests/golden/manifest.tsv`, also read by Task 4 and Task 5 tests and by review.

- [ ] **Step 1: Write the golden manifest**

Create `segmenter/tests/golden/manifest.tsv` with exactly these four lines (TAB-separated, LF, final newline). The
hashes are SHA-256 of the invented bytes `invented clip 001-1`, `invented clip 002-1`, `invented clip 002-2`
(Task 4's tests write those bytes as the clips). Window 10.0-45.5 s; shot 2 is 31 s, so it has two pieces.

```
shot	piece	start	length	file	sha256
001	1	10.000	4.500	shots/20a8b134f1266dc7ad0158f7205817ff07eb5f09ec74f67e7c0f65bc63e2e875.mp4	20a8b134f1266dc7ad0158f7205817ff07eb5f09ec74f67e7c0f65bc63e2e875
002	1	14.500	30.000	shots/88a1380467f4856c86dfb5859c330e47b333d47faf1fef9f7338556423645e46.mp4	88a1380467f4856c86dfb5859c330e47b333d47faf1fef9f7338556423645e46
002	2	43.500	2.000	shots/9d573bf6744be3c38ea8a964b428d69e80510eede9be6891fd2287c24f86dd03.mp4	9d573bf6744be3c38ea8a964b428d69e80510eede9be6891fd2287c24f86dd03
```

Check the tabs survived: `python -c "import pathlib;t=pathlib.Path('segmenter/tests/golden/manifest.tsv').read_bytes();print(t.count(b'\t'), b'\r' in t)"`
Expected: `20 False`. Also `git check-ignore -v segmenter/tests/golden/manifest.tsv` must print nothing (`data/`
is ignored; `golden/` is not).

- [ ] **Step 2: Write the failing tests**

Create `segmenter/tests/test_shots.py`:

```python
from pathlib import Path

import pytest
from fleet_segment.shots import (
    MAX_PIECE,
    OVERLAP,
    Row,
    format_manifest,
    parse_manifest,
    pieces,
    plan_rows,
    same_window,
    spans,
    window,
)
from fleet_segment.table import SegmentError

GOLDEN = Path(__file__).parent / "golden" / "manifest.tsv"
SHAS = [
    "20a8b134f1266dc7ad0158f7205817ff07eb5f09ec74f67e7c0f65bc63e2e875",
    "88a1380467f4856c86dfb5859c330e47b333d47faf1fef9f7338556423645e46",
    "9d573bf6744be3c38ea8a964b428d69e80510eede9be6891fd2287c24f86dd03",
]


def golden_rows() -> list[Row]:
    planned = plan_rows([(10.0, 14.5), (14.5, 45.5)])
    return [
        Row(r.shot, r.piece, r.start, r.length, f"shots/{sha}.mp4", sha)
        for r, sha in zip(planned, SHAS, strict=True)
    ]


def test_spans_split_the_window_at_cuts_inside_it():
    assert spans(10.0, 20.0, [15.0, 12.0, 25.0, 5.0], 30.0) == [
        (10.0, 12.0),
        (12.0, 15.0),
        (15.0, 20.0),
    ]


def test_a_cut_on_the_window_edge_is_not_a_shot():
    assert spans(10.0, 20.0, [10.0, 20.0], 30.0) == [(10.0, 20.0)]


def test_a_sub_frame_span_joins_the_shot_before():
    # 12.0-12.02 is shorter than 1/30 s: it joins 10-12, so the shot before ends at 12.02
    assert spans(10.0, 20.0, [12.0, 12.02], 30.0) == [(10.0, 12.02), (12.02, 20.0)]


def test_a_sub_frame_first_span_joins_the_next():
    # nothing comes before the first span, so its cut is dropped and it joins the next shot
    assert spans(10.0, 20.0, [10.01, 14.0], 30.0) == [(10.0, 14.0), (14.0, 20.0)]


def test_a_sub_frame_last_span_joins_the_shot_before():
    assert spans(10.0, 20.0, [15.0, 19.99], 30.0) == [(10.0, 15.0), (15.0, 20.0)]


def test_a_span_of_exactly_one_frame_is_kept():
    # scdet times are rounded to the ms: one frame at 30 fps reads 0.033 s, not 0.0333...
    assert spans(10.0, 20.0, [12.0, 12.033], 30.0) == [(10.0, 12.0), (12.0, 12.033), (12.033, 20.0)]


@pytest.mark.parametrize(
    ("start", "end", "fps"), [(10.0, 10.0, 30.0), (10.0, 10.01, 30.0), (10.0, 20.0, 0.0)]
)
def test_an_empty_window_or_a_bad_frame_rate_is_refused(start, end, fps):
    with pytest.raises(SegmentError):
        spans(start, end, [], fps)


def test_pieces_a_shot_of_30_s_is_one_piece():
    assert MAX_PIECE == 30.0 and OVERLAP == 1.0
    assert pieces(100.0, 130.0) == [(100.0, 30.0)]


def test_pieces_a_shot_over_30_s_overlaps_by_1_s():
    assert pieces(14.5, 45.5) == [(14.5, 30.0), (43.5, 2.0)]


def test_pieces_a_long_shot_has_at_most_30_s_per_piece():
    assert pieces(0.0, 59.5) == [(0.0, 30.0), (29.0, 30.0), (58.0, 1.5)]


def test_rows_number_shots_and_pieces_from_1():
    rows = plan_rows([(10.0, 14.5), (14.5, 45.5)])
    assert [(r.shot, r.piece, r.start, r.length) for r in rows] == [
        (1, 1, 10.0, 4.5),
        (2, 1, 14.5, 30.0),
        (2, 2, 43.5, 2.0),
    ]


def test_the_manifest_text_is_the_golden_file():
    assert format_manifest(golden_rows()) == GOLDEN.read_text(encoding="utf-8")


def test_the_manifest_round_trips():
    assert parse_manifest(format_manifest(golden_rows())) == golden_rows()


@pytest.mark.parametrize(
    "text",
    [
        "shot\tstart\tlength\tsha256\tfile\n001\t1.000\t2.000\tx\ty\n",  # the hand-cut header
        "shot\tpiece\tstart\tlength\tfile\tsha256\n",  # no rows
        "shot\tpiece\tstart\tlength\tfile\tsha256\n000\t1\t1.000\t2.000\tshots/"
        + SHAS[0]
        + ".mp4\t"
        + SHAS[0]
        + "\n",  # shot 0
        "shot\tpiece\tstart\tlength\tfile\tsha256\n001\t1\t1.000\t2.000\t../x.mp4\t"
        + SHAS[0]
        + "\n",
        "shot\tpiece\tstart\tlength\tfile\tsha256\n001\t1\tnan\t2.000\tshots/"
        + SHAS[0]
        + ".mp4\t"
        + SHAS[0]
        + "\n",
    ],
)
def test_a_manifest_this_tool_did_not_write_is_refused(text):
    with pytest.raises(SegmentError):
        parse_manifest(text)


def test_the_manifest_records_its_window():
    rows = golden_rows()
    assert window(rows) == (10.0, 45.5)
    assert same_window(rows, 10.0005, 45.501)
    assert not same_window(rows, 10.0, 46.0)
    assert not same_window(rows, 9.0, 45.5)
```

Add to `review/tests/test_sources.py` (add `from pathlib import Path` to the imports):

```python
GOLDEN = Path(__file__).resolve().parents[2] / "segmenter" / "tests" / "golden" / "manifest.tsv"


def test_import_reads_a_segmenter_manifest(tmp_path):
    # ADR 0052: fleet-segment shots writes `shot piece start length file sha256`; the old importer reads only
    # start and length, so it must keep working on the new file
    (tmp_path / "src.mkv").write_bytes(b"video")
    d = tmp_path / "ch1-s001"
    d.mkdir()
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    doc = json.loads(import_manifests(tmp_path, "ch1", "src.mkv", None).read_text(encoding="utf-8"))
    (scene,) = doc["scenes"]
    assert (scene["scene"], scene["start"], scene["end"]) == ("ch1-s001", 10.0, 45.5)
```

- [ ] **Step 3: Run the tests to see them fail**

Run: `uv run --project segmenter pytest segmenter/tests/test_shots.py -q -p no:cacheprovider`
Expected: collection error, `ModuleNotFoundError: No module named 'fleet_segment.shots'`.

Run: `uv run --project review pytest review/tests/test_sources.py -q -p no:cacheprovider -k segmenter_manifest`
Expected: PASS now that the golden file exists (it is the existing importer); it would fail with
`FileNotFoundError` without Step 1. Confirm by renaming the golden file for one run, then put it back.

- [ ] **Step 4: Write the implementation**

Create `segmenter/src/fleet_segment/shots.py`:

```python
"""The shot contract (ADR 0052): spans between cuts, 30 s pieces, and the scene's manifest.tsv.

Shot numbers start at 1 within a scene, in time order; the manifest, the broker's `shot` field and the
result files all use them. A shot over 30 s is cut in pieces of at most 30 s that overlap by 1 s (as
scripts/cut-clip.ps1 does, ADR 0039); every piece keeps its shot's number and adds `piece` from 1.
The rows tile the window they were cut from, so the manifest records that window without a column.
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

from .table import SegmentError

MAX_PIECE = 30.0  # seconds
OVERLAP = 1.0  # seconds shared by neighbouring pieces of one shot
COLUMNS = ("shot", "piece", "start", "length", "file", "sha256")
ROUNDING = 0.001  # times are kept to the millisecond
_HEX = re.compile(r"[0-9a-f]{64}")
_NUMBER = re.compile(r"[0-9]{1,4}")  # the broker takes shots up to 9999


@dataclass(frozen=True)
class Row:
    shot: int  # from 1, per scene
    piece: int  # from 1, per shot
    start: float  # seconds in the source video
    length: float  # seconds
    file: str = ""  # relative to the scene folder: shots/<sha256>.mp4
    sha256: str = ""


def spans(start: float, end: float, cuts: Iterable[float], fps: float) -> list[tuple[float, float]]:
    """(start, end) of each shot: the window split at every cut strictly inside it. A span shorter than
    one frame joins the shot before it; the first span, having none before it, joins the next."""
    if not fps > 0:
        raise SegmentError("the video's frame rate must be above 0")
    # a span of exactly one frame, its ends rounded to the ms, is still a shot
    short = 1.0 / fps - ROUNDING
    if end - start < short:
        raise SegmentError(f"the window {start:.3f}-{end:.3f} s is shorter than one frame")
    bounds = [start]
    for c in sorted(set(cuts)):
        if not start < c < end:
            continue
        if c - bounds[-1] >= short:
            bounds.append(c)
        elif len(bounds) > 1:
            bounds[-1] = c  # the short span joins the shot before
    if len(bounds) > 1 and end - bounds[-1] < short:
        bounds.pop()  # the last span joins the shot before
    bounds.append(end)
    return [(round(a, 3), round(b, 3)) for a, b in zip(bounds, bounds[1:])]


def pieces(start: float, end: float) -> list[tuple[float, float]]:
    """(start, length) of each piece of the shot: at most MAX_PIECE seconds, neighbours sharing OVERLAP."""
    total = end - start
    out: list[tuple[float, float]] = []
    offset = 0.0
    while True:
        length = min(MAX_PIECE, total - offset)
        out.append((round(start + offset, 3), round(length, 3)))
        if offset + length >= total - ROUNDING / 2:
            return out
        offset += MAX_PIECE - OVERLAP


def plan_rows(shot_spans: list[tuple[float, float]]) -> list[Row]:
    """The rows to cut, before their clips exist (file and sha256 empty)."""
    return [
        Row(shot, piece, s, length)
        for shot, (a, b) in enumerate(shot_spans, 1)
        for piece, (s, length) in enumerate(pieces(a, b), 1)
    ]


def format_manifest(rows: list[Row]) -> str:
    lines = ["\t".join(COLUMNS)]
    lines += [
        f"{r.shot:03d}\t{r.piece}\t{r.start:.3f}\t{r.length:.3f}\t{r.file}\t{r.sha256}"
        for r in rows
    ]
    return "\n".join(lines) + "\n"


def parse_manifest(text: str, name: str = "manifest.tsv") -> list[Row]:
    """The rows of a manifest this tool wrote; SegmentError for anything else (such as a hand-cut one)."""
    reader = csv.reader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE)
    header = next(reader, None)
    if header is None or tuple(header) != COLUMNS:
        raise SegmentError(f"{name} does not start with the header {' '.join(COLUMNS)}")
    rows: list[Row] = []
    for n, fields in enumerate(reader, 2):
        if not fields:
            continue
        if len(fields) != len(COLUMNS):
            raise SegmentError(f"{name} line {n} has {len(fields)} fields, not {len(COLUMNS)}")
        shot, piece, start, length, file, sha = fields
        try:
            row = Row(int(shot), int(piece), float(start), float(length), file, sha)
        except ValueError:
            raise SegmentError(f"{name} line {n} has a field that is not a number") from None
        if not (
            _NUMBER.fullmatch(shot)
            and _NUMBER.fullmatch(piece)
            and row.shot >= 1
            and row.piece >= 1
            and math.isfinite(row.start)
            and row.length > 0
            and math.isfinite(row.length)
            and _HEX.fullmatch(sha)
            and file == f"shots/{sha}.mp4"
        ):
            raise SegmentError(
                f"{name} line {n} is not a shot row (numbers from 1, a length above 0, shots/<sha256>.mp4)"
            )
        rows.append(row)
    if not rows:
        raise SegmentError(f"{name} has no rows")
    return rows


def window(rows: list[Row]) -> tuple[float, float]:
    """The window the rows were cut from: they tile it, first start to last end."""
    return min(r.start for r in rows), max(r.start + r.length for r in rows)


def same_window(rows: list[Row], start: float, end: float) -> bool:
    a, b = window(rows)
    # start is written as is; the end is a sum of two rounded numbers, so it may be 1 ms further off
    return abs(a - start) <= ROUNDING and abs(b - end) <= 2 * ROUNDING
```

- [ ] **Step 5: Run the tests to see them pass**

Run: `uv run --project segmenter pytest segmenter/tests/test_shots.py -q -p no:cacheprovider`
Expected: all pass. Run the review test from Step 3 again: PASS.

- [ ] **Step 6: Mutation checks (1-based numbering and the 30 s split)**

Run each; every one must print `CAUGHT`:
```bash
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/shots.py "enumerate(shot_spans, 1)" "enumerate(shot_spans, 0)" --pkg segmenter
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/shots.py "enumerate(pieces(a, b), 1)" "enumerate(pieces(a, b), 0)" --pkg segmenter
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/shots.py "MAX_PIECE = 30.0" "MAX_PIECE = 31.0" --pkg segmenter
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/shots.py "offset += MAX_PIECE - OVERLAP" "offset += MAX_PIECE" --pkg segmenter
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/shots.py "bounds[-1] = c  # the short" "pass  # the short" --pkg segmenter
```
A `SURVIVED` is a gap: add the test that catches it before going on.

- [ ] **Step 7: Commit**

```bash
git add segmenter/src/fleet_segment/shots.py segmenter/tests/test_shots.py segmenter/tests/golden/manifest.tsv review/tests/test_sources.py
git commit -F - <<'EOF'
feat(segmenter): shot contract: 1-based shots, 30 s pieces, manifest.tsv (ADR 0052)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

---

### Task 3: `fleet-segment shots`: cut confirmed scenes, rerun safely

**Recommended model:** opus (rerun and clean-up logic, file deletion).

**Files:**
- Modify: `segmenter/src/fleet_segment/edges.py` (add `fps`)
- Create: `segmenter/src/fleet_segment/cutting.py`
- Modify: `segmenter/src/fleet_segment/cli.py` (add the `shots` subcommand)
- Modify: `segmenter/tests/conftest.py` (add `write_chapter`, `fake_cut`)
- Modify: `segmenter/tests/test_edges.py` (fps tests)
- Create: `segmenter/tests/test_cutting.py`
- Modify: `segmenter/tests/test_cli.py` (shots tests)
- Modify: `segmenter/README.md` (one line under "Commands")

**Interfaces:**
- Consumes (Task 2): `Row`, `spans`, `plan_rows`, `format_manifest`, `parse_manifest`, `same_window` from
  `fleet_segment.shots`; existing `fleet_segment.edges.detect(video, lo, hi, run=...) -> Edges`,
  `fleet_segment.pipeline._read_json(path) -> dict | None`, `_scenes_of(doc, name) -> list[dict]`,
  `sha256_file(path) -> str`, `fleet_segment.table.write_atomic(path, text)`, `SegmentError`.
- Produces:
  - `fleet_segment.edges.fps(video: Path, run=subprocess.run) -> float`
  - `fleet_segment.cutting.ShotTools(edges, fps, cut, sha256)` (frozen dataclass of callables:
    `edges(video, lo, hi) -> Edges`, `fps(video) -> float`, `cut(video, start, length, out_dir) -> str` (sha256;
    the clip is `<out_dir>/<sha256>.mp4`), `sha256(path) -> str`)
  - `cut_clip(video: Path, start: float, length: float, out_dir: Path, run=subprocess.run) -> str`
  - `cut_scene(folder: Path, video: Path, start: float, end: float, tools: ShotTools) -> dict`
    (`{shots, pieces, cut, reused, recut}`)
  - `cut_chapter(data: Path, chapter: str, only: list[str], tools: ShotTools) -> dict`
    (`{chapter, scenes: [{scene, shots, pieces, cut, reused, recut}], skipped: [{scene, reason}]}`)
  - CLI: `fleet-segment shots --data D --chapter chN [--scene ID ...]`, prints the report JSON plus `runtime_s`.
  - On disk: `<data>/<scene>/manifest.tsv`, `<data>/<scene>/shots/<sha256>.mp4` (read by Task 4).

- [ ] **Step 1: Write the failing fps tests**

Append to `segmenter/tests/test_edges.py` (and add `fps` to its `from fleet_segment.edges import ...` line):

```python
def test_fps_reads_ffprobe_fraction():
    run = lambda *a, **k: SimpleNamespace(returncode=0, stdout="30000/1001\n", stderr="")
    assert fps("v.mkv", run=run) == pytest.approx(29.97, abs=0.01)


@pytest.mark.parametrize("out", ["0/0\n", "\n", "N/A\n"])
def test_fps_unreadable_is_a_segment_error(out):
    run = lambda *a, **k: SimpleNamespace(returncode=0, stdout=out, stderr="")
    with pytest.raises(SegmentError, match="frame rate"):
        fps("v.mkv", run=run)


def test_fps_missing_ffprobe_is_a_segment_error():
    with pytest.raises(SegmentError, match="ffprobe is not on PATH"):
        fps("v.mkv", run=_missing)


def test_real_clip_fps(clip):
    assert fps(clip) == FPS
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --project segmenter pytest segmenter/tests/test_edges.py -q -p no:cacheprovider`
Expected: `ImportError: cannot import name 'fps'`.

- [ ] **Step 3: Implement `fps` in `edges.py`**

Add `import math` to the imports and, after `duration`:

```python
def fps(video: Path, run=subprocess.run) -> float:
    """The first video stream's average frame rate (frames per second)."""
    argv = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=avg_frame_rate",
        "-of",
        "default=nw=1:nk=1",
        str(video),
    ]
    try:
        p = run(argv, capture_output=True, text=True)
    except FileNotFoundError as e:
        raise SegmentError("ffprobe is not on PATH") from e
    num, _, den = p.stdout.strip().partition("/")
    try:
        value = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        value = 0.0
    if not (math.isfinite(value) and value > 0):
        raise SegmentError("ffprobe could not read the frame rate of the video")
    return value
```

Run Step 2's command: all pass (the real-clip test skips without ffmpeg).

- [ ] **Step 4: Add the shared test helpers**

Append to `segmenter/tests/conftest.py` (add `import hashlib` at the top):

```python
CONFIRMED = [{"scene": "ch1-s001", "event": "e01_004_001", "start": 10.0, "end": 45.5}]
PLACED = [
    {"scene": "ch1-s001", "start": 12.0, "end": 40.0},
    {"scene": "ch1-s002", "start": 50.0, "end": 60.0},
]


def write_chapter(data: Path, confirmed=CONFIRMED, placed=PLACED, source="v.mkv") -> None:
    """Invented borders: borders.json (with the video) and borders.confirmed.json for ch1."""
    (data / "v.mkv").write_bytes(b"not a real video")
    ch = data / "ch1"
    ch.mkdir(parents=True, exist_ok=True)
    doc = {"chapter": "ch1", "scenes": placed, **({"source": source} if source else {})}
    (ch / "borders.json").write_text(json.dumps(doc), encoding="utf-8")
    (ch / "borders.confirmed.json").write_text(
        json.dumps({"chapter": "ch1", "scenes": confirmed}), encoding="utf-8"
    )


def fake_cut(calls: list):
    """A cut that writes invented bytes named by their hash, as cut_clip does with real ffmpeg."""

    def cut(video, start, length, out_dir):
        out_dir.mkdir(parents=True, exist_ok=True)
        body = f"clip {start:.3f} {length:.3f}".encode()
        sha = hashlib.sha256(body).hexdigest()
        (out_dir / f"{sha}.mp4").write_bytes(body)
        calls.append(("cut", start, length))
        return sha

    return cut
```

- [ ] **Step 5: Write the failing cutting tests**

Create `segmenter/tests/test_cutting.py`:

```python
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import CONFIRMED, fake_cut, write_chapter
from fleet_segment.cutting import ShotTools, cut_chapter, cut_clip
from fleet_segment.edges import Edges
from fleet_segment.pipeline import sha256_file
from fleet_segment.shots import parse_manifest, window
from fleet_segment.table import SegmentError


def tools(calls, cuts=(14.5,), fps=30.0):
    def edges(video, lo, hi):
        calls.append(("edges", lo, hi))
        return Edges((), tuple(cuts))

    return ShotTools(edges, lambda v: fps, fake_cut(calls), sha256_file)


def rows_of(data, scene="ch1-s001"):
    return parse_manifest((data / scene / "manifest.tsv").read_text(encoding="utf-8"))


def test_a_confirmed_scene_is_cut_into_numbered_shots(tmp_path):
    write_chapter(tmp_path)
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert report["scenes"] == [
        {"scene": "ch1-s001", "shots": 2, "pieces": 3, "cut": 3, "reused": 0, "recut": False}
    ]
    rows = rows_of(tmp_path)
    assert [(r.shot, r.piece, r.start, r.length) for r in rows] == [
        (1, 1, 10.0, 4.5),
        (2, 1, 14.5, 30.0),
        (2, 2, 43.5, 2.0),
    ]
    for r in rows:
        assert sha256_file(tmp_path / "ch1-s001" / r.file) == r.sha256


def test_an_unconfirmed_scene_is_skipped_with_the_reason(tmp_path):
    write_chapter(tmp_path)
    report = cut_chapter(tmp_path, "ch1", [], tools([]))
    assert report["skipped"] == [{"scene": "ch1-s002", "reason": "not confirmed in fleet-review"}]
    assert not (tmp_path / "ch1-s002").exists()


def test_an_unknown_scene_flag_is_skipped(tmp_path):
    write_chapter(tmp_path)
    report = cut_chapter(tmp_path, "ch1", ["ch1-s009"], tools([]))
    assert report["scenes"] == []
    assert report["skipped"] == [{"scene": "ch1-s009", "reason": "not confirmed in fleet-review"}]


def test_a_scene_id_that_is_not_a_counter_id_is_skipped(tmp_path):
    write_chapter(tmp_path)
    report = cut_chapter(tmp_path, "ch1", ["../escape"], tools([]))
    assert report["skipped"][0]["reason"] == "not a counter id such as ch1-s007"
    assert not (tmp_path.parent / "escape").exists()


def test_cuts_come_from_the_confirmed_window_not_the_machine_one(tmp_path):
    # placed 12-40, confirmed 10-45.5; a cut at 11 lies outside the machine window
    write_chapter(tmp_path)
    calls = []
    cut_chapter(tmp_path, "ch1", [], tools(calls, cuts=(11.0,)))
    assert ("edges", 10.0, 45.5) in calls
    assert [(r.shot, r.start) for r in rows_of(tmp_path) if r.piece == 1] == [(1, 10.0), (2, 11.0)]


def test_rerun_with_an_unchanged_window_reuses_every_clip(tmp_path):
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    before = (tmp_path / "ch1-s001" / "manifest.tsv").read_text(encoding="utf-8")
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert calls == []  # no scdet, no ffmpeg
    assert report["scenes"] == [
        {"scene": "ch1-s001", "shots": 2, "pieces": 3, "cut": 0, "reused": 3, "recut": False}
    ]
    assert (tmp_path / "ch1-s001" / "manifest.tsv").read_text(encoding="utf-8") == before


def test_a_missing_or_damaged_clip_alone_is_recut(tmp_path):
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    first, second, _ = rows_of(tmp_path)
    (tmp_path / "ch1-s001" / first.file).unlink()
    (tmp_path / "ch1-s001" / second.file).write_bytes(b"damaged")
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert [c for c in calls if c[0] == "cut"] == [("cut", 10.0, 4.5), ("cut", 14.5, 30.0)]
    assert report["scenes"][0]["cut"] == 2 and report["scenes"][0]["reused"] == 1


def test_a_changed_window_cuts_again_and_drops_stale_state(tmp_path):
    write_chapter(tmp_path)
    cut_chapter(tmp_path, "ch1", [], tools([]))
    folder = tmp_path / "ch1-s001"
    old_last = rows_of(tmp_path)[-1]
    (folder / "pass1-jobs.json").write_text('{"scene": "ch1-s001", "jobs": []}', encoding="utf-8")
    (folder / "pass1").mkdir()
    (folder / "pass1" / "001-1.json").write_text("{}", encoding="utf-8")
    write_chapter(tmp_path, confirmed=[{**CONFIRMED[0], "end": 40.0}])
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert report["scenes"][0]["recut"] is True
    assert ("edges", 10.0, 40.0) in calls
    assert window(rows_of(tmp_path)) == (10.0, 40.0)
    assert not (folder / old_last.file).exists()  # a clip no row names
    assert not (folder / "pass1-jobs.json").exists() and not (folder / "pass1").exists()
    assert sorted(p.name for p in (folder / "shots").iterdir()) == sorted(
        r.file.removeprefix("shots/") for r in rows_of(tmp_path)
    )


def test_a_hand_cut_manifest_is_left_alone(tmp_path):
    write_chapter(tmp_path)
    folder = tmp_path / "ch1-s001"
    folder.mkdir()
    old = "shot\tstart\tlength\tsha256\tfile\n001\t10.000\t35.500\tx\ty\n"
    (folder / "manifest.tsv").write_text(old, encoding="utf-8")
    calls = []
    report = cut_chapter(tmp_path, "ch1", [], tools(calls))
    assert report["scenes"] == [] and calls == []
    assert "move manifest.tsv aside" in report["skipped"][0]["reason"]
    assert (folder / "manifest.tsv").read_text(encoding="utf-8") == old


def test_no_confirmed_borders_is_a_segment_error(tmp_path):
    write_chapter(tmp_path)
    (tmp_path / "ch1" / "borders.confirmed.json").unlink()
    with pytest.raises(SegmentError, match="fleet-review export"):
        cut_chapter(tmp_path, "ch1", [], tools([]))


def test_borders_without_a_video_is_a_segment_error(tmp_path):
    write_chapter(tmp_path, source=None)
    with pytest.raises(SegmentError, match="source"):
        cut_chapter(tmp_path, "ch1", [], tools([]))


def test_a_bad_window_names_the_scene(tmp_path):
    write_chapter(tmp_path, confirmed=[{**CONFIRMED[0], "end": 10.0}])
    with pytest.raises(SegmentError, match="^ch1-s001: "):
        cut_chapter(tmp_path, "ch1", [], tools([]))


def test_cut_clip_runs_ffmpeg_with_the_cut_clip_ps1_encoding(tmp_path):
    seen = []

    def run(argv, **kw):
        seen.append(argv)
        Path(argv[-1]).write_bytes(b"encoded")
        return SimpleNamespace(returncode=0, stderr="")

    sha = cut_clip(tmp_path / "v.mkv", 83.5, 12.0, tmp_path / "shots", run=run)
    argv = seen[0]
    assert argv[argv.index("-ss") + 1] == "83.500" and argv[argv.index("-t") + 1] == "12.000"
    joined = " ".join(argv)
    for part in (
        "-an",
        "-vf scale=-2:720",
        "-c:v libx264",
        "-crf 23",
        "-preset veryfast",
        "-pix_fmt yuv420p",
        "-movflags +faststart",
    ):
        assert part in joined
    assert (tmp_path / "shots" / f"{sha}.mp4").read_bytes() == b"encoded"
    assert [p.name for p in (tmp_path / "shots").iterdir()] == [f"{sha}.mp4"]


def test_cut_clip_failure_leaves_no_temp_file_and_names_no_file(tmp_path):
    def run(argv, **kw):
        Path(argv[-1]).write_bytes(b"half")
        return SimpleNamespace(returncode=1, stderr="boom")

    with pytest.raises(SegmentError) as e:
        cut_clip(tmp_path / "Secret Title.mkv", 1.0, 1.0, tmp_path / "shots", run=run)
    assert "Secret" not in str(e.value)
    assert list((tmp_path / "shots").iterdir()) == []


@pytest.fixture(scope="module")
def pattern(tmp_path_factory):
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("ffmpeg is not on PATH")
    out = tmp_path_factory.mktemp("pattern") / "pattern.mkv"
    argv = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=3"]
    argv += [
        "-f",
        "lavfi",
        "-i",
        "sine=d=3",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        "-shortest",
        str(out),
    ]
    subprocess.run(argv, check=True)
    return out


def test_real_cut_is_h264_720p_yuv420p_without_audio(pattern, tmp_path):
    sha = cut_clip(pattern, 1.0, 1.0, tmp_path / "shots")
    clip = tmp_path / "shots" / f"{sha}.mp4"
    assert sha256_file(clip) == sha
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,height,pix_fmt"]
        + ["-of", "json", str(clip)],
        capture_output=True,
        text=True,
        check=True,
    )
    streams = json.loads(probe.stdout)["streams"]
    assert [(s["codec_type"], s["codec_name"], s["height"], s["pix_fmt"]) for s in streams] == [
        ("video", "h264", 720, "yuv420p")
    ]
```

- [ ] **Step 6: Run them to see them fail**

Run: `uv run --project segmenter pytest segmenter/tests/test_cutting.py -q -p no:cacheprovider`
Expected: `ModuleNotFoundError: No module named 'fleet_segment.cutting'`.

- [ ] **Step 7: Implement `cutting.py`**

Create `segmenter/src/fleet_segment/cutting.py`:

```python
"""`fleet-segment shots` (ADR 0052): cut each confirmed scene into shot clips and write manifest.tsv.

Everything it writes stays in the footage folder (<data>/<scene>/): copyrighted footage never enters the
repository. A clip is named by its SHA-256, so the source's title never reaches a file name or a message.
Reruns reuse clips whose file still has the manifest's hash; a changed confirmed window cuts the scene
again and removes what described the old shots (clips no row names, pass1-jobs.json, pass1/).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .edges import Edges
from .pipeline import _read_json, _scenes_of, sha256_file
from .shots import Row, format_manifest, parse_manifest, plan_rows, same_window, spans
from .table import SegmentError, write_atomic

SCENE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")  # the broker's rule for a scene id (ADR 0039)
MANIFEST = "manifest.tsv"


class ForeignManifest(SegmentError):
    """The scene already has a manifest this tool did not write (a hand-cut one): never overwritten."""


@dataclass(frozen=True)
class ShotTools:
    edges: Callable[[Path, float, float], Edges]
    fps: Callable[[Path], float]
    cut: Callable[[Path, float, float, Path], str]  # -> sha256; the clip is <out_dir>/<sha256>.mp4
    sha256: Callable[[Path], str]


def cut_clip(video: Path, start: float, length: float, out_dir: Path, run=subprocess.run) -> str:
    """One clip with scripts/cut-clip.ps1's encoding; returns its SHA-256 (the file's name)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / f".cut-{uuid.uuid4().hex}.mp4"
    argv = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-i", str(video), "-t", f"{length:.3f}",
        "-an", "-vf", "scale=-2:720",
        "-c:v", "libx264", "-crf", "23", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(tmp),
    ]  # fmt: skip
    try:
        p = run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except FileNotFoundError as e:
        raise SegmentError("ffmpeg is not on PATH") from e
    if p.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise SegmentError(f"ffmpeg could not cut the video at {start:.1f} s")
    sha = sha256_file(tmp)
    final = out_dir / f"{sha}.mp4"
    if final.exists():
        tmp.unlink()
    else:
        os.replace(tmp, final)
    return sha


def _drop_stale(folder: Path, keep: set[str]) -> None:
    """After a recut: clips no row names, and the pass 1 record and results of the old shots."""
    for clip in (folder / "shots").glob("*.mp4"):
        if f"shots/{clip.name}" not in keep:
            clip.unlink()
    (folder / "pass1-jobs.json").unlink(missing_ok=True)
    shutil.rmtree(folder / "pass1", ignore_errors=True)


def cut_scene(folder: Path, video: Path, start: float, end: float, tools: ShotTools) -> dict:
    """Cut one scene's window; returns counts only (no game text)."""
    path = folder / MANIFEST
    old: list[Row] | None = None
    if path.is_file():
        try:
            old = parse_manifest(path.read_text(encoding="utf-8"), MANIFEST)
        except SegmentError as e:
            raise ForeignManifest(str(e)) from None
    recut = old is not None and not same_window(old, start, end)
    if old is not None and not recut:
        rows = old
    else:
        cuts = tools.edges(video, start, end).cuts
        rows = plan_rows(spans(start, end, cuts, tools.fps(video)))
    done: list[Row] = []
    reused = 0
    for r in rows:
        if r.file and (folder / r.file).is_file() and tools.sha256(folder / r.file) == r.sha256:
            done.append(r)
            reused += 1
            continue
        sha = tools.cut(video, r.start, r.length, folder / "shots")
        done.append(replace(r, file=f"shots/{sha}.mp4", sha256=sha))
    write_atomic(path, format_manifest(done))
    if recut:
        _drop_stale(folder, {r.file for r in done})
    return {
        "shots": len({r.shot for r in done}),
        "pieces": len(done),
        "cut": len(done) - reused,
        "reused": reused,
        "recut": recut,
    }


def cut_chapter(data: Path, chapter: str, only: list[str], tools: ShotTools) -> dict:
    """Cut every confirmed scene of the chapter (or the `only` ones); a scene that isn't confirmed is
    skipped with the reason."""
    ch = data / chapter
    confirmed_doc = _read_json(ch / "borders.confirmed.json")
    if confirmed_doc is None:
        raise SegmentError(
            f"no {chapter}/borders.confirmed.json: confirm scenes and run fleet-review export first"
        )
    confirmed = {s["scene"]: s for s in _scenes_of(confirmed_doc, "borders.confirmed.json")}
    placed_doc = _read_json(ch / "borders.json")
    if placed_doc is None:
        raise SegmentError(
            f"no {chapter}/borders.json: run fleet-segment run first (it names the video)"
        )
    source = placed_doc.get("source")
    if not isinstance(source, str) or not source:
        raise SegmentError("borders.json does not name its video (source)")
    video = data / source
    if not video.is_file():
        raise SegmentError("the video borders.json names (source) is not in the --data folder")
    placed = [s["scene"] for s in _scenes_of(placed_doc, "borders.json")]
    ids = list(dict.fromkeys(only or [*placed, *confirmed]))
    report: dict = {"chapter": chapter, "scenes": [], "skipped": []}
    for sid in ids:
        if not SCENE_ID.fullmatch(sid):
            report["skipped"].append({"scene": sid, "reason": "not a counter id such as ch1-s007"})
            continue
        c = confirmed.get(sid)
        if c is None:
            report["skipped"].append({"scene": sid, "reason": "not confirmed in fleet-review"})
            continue
        try:
            counts = cut_scene(data / sid, video, float(c["start"]), float(c["end"]), tools)
        except ForeignManifest as e:
            reason = f"{e}: move manifest.tsv aside to cut this scene"
            report["skipped"].append({"scene": sid, "reason": reason})
            continue
        except SegmentError as e:
            raise SegmentError(f"{sid}: {e}") from None
        report["scenes"].append({"scene": sid, **counts})
    return report
```

Note `ForeignManifest` is caught before `SegmentError` (it is a subclass). A `SegmentError` from ffmpeg
(missing, a failed cut) stops the run with exit 2, naming the scene.

- [ ] **Step 8: Run the cutting tests to see them pass**

Run: `uv run --project segmenter pytest segmenter/tests/test_cutting.py -q -p no:cacheprovider`
Expected: all pass (the real-ffmpeg test runs here: ffmpeg is on this machine's PATH).

- [ ] **Step 9: Write the failing CLI tests**

Append to `segmenter/tests/test_cli.py` (add `from conftest import fake_cut, write_chapter` to the imports):

```python
def _shots_tools(monkeypatch, calls):
    monkeypatch.setattr(cli, "detect", lambda v, lo, hi: Edges((), (14.5,)))
    monkeypatch.setattr(cli, "fps", lambda v: 30.0)
    monkeypatch.setattr(cli, "cut_clip", fake_cut(calls))


def test_shots_prints_counts_and_skips_unconfirmed(tmp_path, capsys, monkeypatch):
    write_chapter(tmp_path)
    _shots_tools(monkeypatch, [])
    assert cli.main(["shots", "--data", str(tmp_path), "--chapter", "ch1"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["scenes"][0]["scene"] == "ch1-s001" and report["scenes"][0]["pieces"] == 3
    assert report["skipped"] == [{"scene": "ch1-s002", "reason": "not confirmed in fleet-review"}]
    assert "runtime_s" in report
    assert (tmp_path / "ch1-s001" / "manifest.tsv").is_file()


def test_shots_scene_flag_limits_the_run(tmp_path, capsys, monkeypatch):
    write_chapter(tmp_path)
    _shots_tools(monkeypatch, [])
    args = ["shots", "--data", str(tmp_path), "--chapter", "ch1", "--scene", "ch1-s002"]
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["scenes"] == []
    assert not (tmp_path / "ch1-s001").exists()


@pytest.mark.parametrize("chapter", ["one", "ch1"])
def test_shots_input_problems_exit_2_with_one_sentence(tmp_path, capsys, monkeypatch, chapter):
    _shots_tools(monkeypatch, [])  # ch1 has no borders files here
    assert cli.main(["shots", "--data", str(tmp_path), "--chapter", chapter]) == 2
    err = capsys.readouterr().err
    assert err.startswith("fleet-segment: ") and err.count("\n") == 1
```

- [ ] **Step 10: Run them to see them fail**

Run: `uv run --project segmenter pytest segmenter/tests/test_cli.py -q -p no:cacheprovider`
Expected: the three new tests fail (`argument cmd: invalid choice: 'shots'` / `AttributeError: ... 'fps'`).

- [ ] **Step 11: Wire the subcommand in `cli.py`**

Change the imports:

```python
from .cutting import ShotTools, cut_chapter, cut_clip
from .edges import detect, duration, fps
```

In `main`, after the `for name in ("calibrate", "run"):` loop and before `a = ap.parse_args(argv)`, add:

```python
    p = sub.add_parser("shots", help="cut confirmed scenes into shot clips and write manifest.tsv")
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--chapter", required=True)
    p.add_argument("--scene", action="append", default=[], help="only this scene (repeatable)")
```

Right after `a = ap.parse_args(argv)`, add:

```python
    if a.cmd == "shots":
        return _shots(a)
```

And add this function above `main`:

```python
def _shots(a: argparse.Namespace) -> int:
    t0 = time.monotonic()
    try:
        chapter_prefix(a.chapter)
        report = cut_chapter(
            a.data, a.chapter, a.scene, ShotTools(detect, fps, cut_clip, sha256_file)
        )
    except SegmentError as e:
        print(f"fleet-segment: {e}", file=sys.stderr)
        return 2
    report["runtime_s"] = round(time.monotonic() - t0, 1)
    sys.stdout.write(json.dumps(report, indent=1) + "\n")
    return 0
```

Also change the module docstring's first line to `"""fleet-segment calibrate | run | shots. Prints counts and
seconds only, never words from the game."""`.

Note: `ShotTools(detect, fps, cut_clip, sha256_file)` reads the module-level names at call time, so the tests'
`monkeypatch.setattr(cli, ...)` takes effect.

- [ ] **Step 12: Run the segmenter suite**

Run: `uv run --project segmenter pytest segmenter/tests -q -p no:cacheprovider`
Expected: all pass.

- [ ] **Step 13: README line**

In `segmenter/README.md` under `## Commands`, after the `fleet-segment run` bullet, add:

```markdown
- `fleet-segment shots`: cuts each confirmed scene into shot clips (`<scene>\shots\<sha256>.mp4`) and writes
  `<scene>\manifest.tsv` (`shot piece start length file sha256`, shots from 1; ADR 0052). Reruns reuse clips; a changed
  confirmed window cuts the scene again.
```

- [ ] **Step 14: Mutation checks (rerun logic)**

Each must print `CAUGHT`:
```bash
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/cutting.py "recut = old is not None and not same_window(old, start, end)" "recut = False" --pkg segmenter
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/cutting.py "and tools.sha256(folder / r.file) == r.sha256" "" --pkg segmenter
uv run --no-project scripts/mutate.py segmenter/src/fleet_segment/cutting.py "cuts = tools.edges(video, start, end).cuts" "cuts = tools.edges(video, start + 2, end - 2).cuts" --pkg segmenter
```

- [ ] **Step 15: Commit**

```bash
git add segmenter/src/fleet_segment/edges.py segmenter/src/fleet_segment/cutting.py segmenter/src/fleet_segment/cli.py segmenter/tests/conftest.py segmenter/tests/test_edges.py segmenter/tests/test_cutting.py segmenter/tests/test_cli.py segmenter/README.md
git commit -F - <<'EOF'
feat(segmenter): fleet-segment shots cuts confirmed scenes into clips and a manifest (ADR 0052)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

---

### Task 4: `fleet-enqueue --manifest` and `pass1-jobs.json`

**Recommended model:** sonnet.

**Files:**
- Create: `broker/src/fleet_broker/manifest.py`
- Modify: `broker/src/fleet_broker/enqueue.py` (docstring, imports, `manifest_jobs`, `main`)
- Create: `broker/tests/test_enqueue_manifest.py`

**Interfaces:**
- Consumes: the on-disk manifest and clips from Task 3 (format pinned by `segmenter/tests/golden/manifest.tsv`);
  existing `enqueue._id_hash`, `InputFile`, `upload_files`, `post_job_with_retries`, `SCENE`, `MAX_FOOTAGE_BYTES`,
  `_s3_client`; `fleet_broker.addressing.result_key(input_sha256, model, prompt_version, context_sha256=None) -> str`.
- Produces (used by Task 5):
  - `fleet_broker.manifest.COLUMNS`, `JOB_RECORD = "pass1-jobs.json"`
  - `@dataclass(frozen=True) class ManifestRow: shot: int; piece: int; path: Path; sha256: str`
  - `parse_manifest(path: Path) -> list[ManifestRow]` (ValueError; reads only the manifest)
  - `check_clips(rows: list[ManifestRow], data_class: str, max_bytes: int) -> None` (ValueError)
  - `read_job_record(path: Path) -> list[dict]` (`[]` when absent; ValueError when unreadable)
  - `merge_job_record(old: list[dict], new: list[dict]) -> list[dict]`
  - `write_job_record(path: Path, scene: str, jobs: list[dict]) -> None` (atomic; `{"scene", "jobs"}`)
  - `fleet_broker.enqueue.manifest_jobs(rows, scene, model, prompt_version, *, data_class, batch=None)
    -> tuple[list[dict], list[dict]]` (jobs to POST, one per distinct clip; record entries, one per row)
  - Entry shape: `{"shot", "piece", "job_id", "input_sha256", "model", "prompt_version", "data_class", "result_key"}`

- [ ] **Step 1: Write the failing tests**

Create `broker/tests/test_enqueue_manifest.py`:

```python
"""fleet-enqueue --manifest (ADR 0052): one job per row of a scene's manifest.tsv, scene = the folder,
shot = the manifest's 1-based number; the accepted jobs are recorded in pass1-jobs.json with their
result keys."""

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fleet_broker import addressing, enqueue, s3
from fleet_broker.app import create_app
from fleet_broker.enqueue import main
from fleet_broker.manifest import parse_manifest
from test_enqueue_transport import _FakeS3, _setup
from tokens import ADMIN, WORKER

GOLDEN = Path(__file__).resolve().parents[2] / "segmenter" / "tests" / "golden" / "manifest.tsv"
BODIES = [b"invented clip 001-1", b"invented clip 002-1", b"invented clip 002-2"]
MODEL, VERSION = "qwen3-vl:8b-instruct", "pass1-v2"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Reading(_FakeS3):
    def put_object(self, Bucket, Key, Body, **kw):
        super().put_object(Bucket, Key, Body.read())


@pytest.fixture
def scene(tmp_path) -> Path:
    d = tmp_path / "ch1-s007"
    (d / "shots").mkdir(parents=True)
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    for body in BODIES:
        (d / "shots" / f"{sha(body)}.mp4").write_bytes(body)
    return d


def argv(manifest: Path, *extra):
    return [
        "--manifest", str(manifest), "--model", MODEL, "--prompt-version", VERSION,
        "--data-class", "footage", "--upload-inputs", "b", *extra,
    ]  # fmt: skip


def run(monkeypatch, args):
    log = []
    fake = Reading(log)
    env = _setup(monkeypatch, fake)
    return main(args, env=env), log, fake.posted


def record(scene: Path) -> list[dict]:
    return json.loads((scene / "pass1-jobs.json").read_text(encoding="utf-8"))["jobs"]


def test_each_row_is_a_job_with_the_folder_as_scene_and_the_manifest_shot(monkeypatch, scene):
    code, _, posted = run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "ch1-s007-pass1"))
    assert code == 0
    assert [(j["scene"], j["shot"], j["input_sha256"]) for j in posted] == [
        ("ch1-s007", 1, sha(BODIES[0])),
        ("ch1-s007", 2, sha(BODIES[1])),
        ("ch1-s007", 2, sha(BODIES[2])),
    ]
    assert posted[0] == {
        "job_id": "ch1-s007-pass1-dacb9e6b3445a390",
        "input_sha256": sha(BODIES[0]),
        "model": MODEL,
        "prompt_version": VERSION,
        "data_class": "footage",
        "shot": 1,
        "batch": "ch1-s007-pass1",
        "scene": "ch1-s007",
    }


def test_clips_are_uploaded_under_the_input_key_before_any_job(monkeypatch, scene):
    _, log, _ = run(monkeypatch, argv(scene / "manifest.tsv"))
    assert [e[1] for e in log if e[0] == "put"] == [s3.input_key("footage", sha(b)) for b in BODIES]
    kinds = [e[0] for e in log]
    assert kinds.index("post") > max(i for i, k in enumerate(kinds) if k == "put")


def test_the_record_holds_one_entry_per_row_with_the_broker_result_key(monkeypatch, scene):
    run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "ch1-s007-pass1"))
    jobs = record(scene)
    assert [(e["shot"], e["piece"]) for e in jobs] == [(1, 1), (2, 1), (2, 2)]
    # pinned: the same digest the worker stores the result under (ADR 0003/0012)
    assert (
        jobs[0]["result_key"] == "bfafbacf234b2f10f09af1e762bbde95e22447a274326b8d53e9e05d3ea6f539"
    )
    for e, body in zip(jobs, BODIES, strict=True):
        assert e == {
            "shot": e["shot"],
            "piece": e["piece"],
            "job_id": f"ch1-s007-pass1-{enqueue._id_hash(sha(body), MODEL, VERSION)}",
            "input_sha256": sha(body),
            "model": MODEL,
            "prompt_version": VERSION,
            "data_class": "footage",
            "result_key": addressing.result_key(sha(body), MODEL, VERSION),
        }


def test_the_result_key_comes_from_the_broker_function(monkeypatch, scene):
    monkeypatch.setattr(addressing, "result_key", lambda *a, **k: "f" * 64)
    run(monkeypatch, argv(scene / "manifest.tsv"))
    assert {e["result_key"] for e in record(scene)} == {"f" * 64}


def test_a_rerun_merges_by_job_id(monkeypatch, scene):
    run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "a"))
    run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "a"))
    assert len(record(scene)) == 3  # the same jobs again replace their entries
    run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "b"))
    jobs = record(scene)
    assert len(jobs) == 6 and [e["job_id"][:2] for e in jobs] == ["a-"] * 3 + ["b-"] * 3


def test_a_refused_job_is_not_recorded(monkeypatch, scene, capsys):
    _setup(monkeypatch, Reading([]))
    first = f"file-{enqueue._id_hash(sha(BODIES[0]), MODEL, VERSION)}"
    monkeypatch.setattr(
        enqueue,
        "post_job_with_retries",
        lambda url, tok, job, h: 201 if job["job_id"] == first else 422,
    )
    env = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": "https://example.com"}
    assert main(argv(scene / "manifest.tsv"), env=env) == 1
    assert [e["job_id"] for e in record(scene)] == [first]


def test_a_damaged_clip_refuses_the_whole_run(monkeypatch, scene, capsys):
    (scene / "shots" / f"{sha(BODIES[1])}.mp4").write_bytes(b"damaged")
    code, log, posted = run(monkeypatch, argv(scene / "manifest.tsv"))
    assert code == 2 and log == [] and posted == []
    assert "run fleet-segment shots again" in capsys.readouterr().err
    assert not (scene / "pass1-jobs.json").exists()


def test_a_hand_cut_manifest_is_refused(monkeypatch, scene, capsys):
    (scene / "manifest.tsv").write_text("shot\tstart\tlength\tsha256\tfile\n001\t1\t2\tx\ty\n")
    code, log, posted = run(monkeypatch, argv(scene / "manifest.tsv"))
    assert code == 2 and log == [] and posted == []
    assert "header" in capsys.readouterr().err


def test_a_folder_that_is_not_a_scene_id_is_refused_without_naming_it(monkeypatch, scene, capsys):
    titled = scene.parent / "Secret Title"
    scene.rename(titled)
    code, log, posted = run(monkeypatch, argv(titled / "manifest.tsv"))
    assert code == 2 and posted == []
    assert "Secret" not in capsys.readouterr().err


def test_an_unreadable_record_refuses_before_any_upload(monkeypatch, scene, capsys):
    (scene / "pass1-jobs.json").write_text("not json", encoding="utf-8")
    code, log, posted = run(monkeypatch, argv(scene / "manifest.tsv"))
    assert code == 2 and log == [] and posted == []
    assert "move it aside" in capsys.readouterr().err


def test_scene_flag_is_refused_with_manifest(monkeypatch, scene):
    code, log, posted = run(monkeypatch, argv(scene / "manifest.tsv", "--scene", "ch1-s001"))
    assert code == 2 and posted == []


@pytest.mark.parametrize("drop", ["--model", "--prompt-version", "--upload-inputs"])
def test_manifest_needs_model_prompt_version_and_bucket(monkeypatch, scene, drop):
    args = argv(scene / "manifest.tsv")
    i = args.index(drop)
    del args[i : i + 2]
    code, log, posted = run(monkeypatch, args)
    assert code == 2 and log == [] and posted == []


def test_manifest_and_files_are_mutually_exclusive(scene):
    with pytest.raises(SystemExit):
        main([*argv(scene / "manifest.tsv"), "--files", "x"], env={"FLEET_ADMIN_TOKEN": ADMIN})


def test_manifest_jobs_are_accepted_by_the_real_api(db_url, scene):
    app = create_app(db_url, WORKER, ADMIN, {"footage", "derived", "open"})
    admin = TestClient(app, headers={"Authorization": f"Bearer {ADMIN}"})
    rows = parse_manifest(scene / "manifest.tsv")
    jobs, _ = enqueue.manifest_jobs(
        rows, "ch1-s007", MODEL, VERSION, data_class="footage", batch="b"
    )
    for job in jobs:
        assert admin.post("/jobs", json=job).status_code == 201
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --project broker pytest broker/tests/test_enqueue_manifest.py -q -p no:cacheprovider`
Expected: `ModuleNotFoundError: No module named 'fleet_broker.manifest'`. (The `db_url` test needs
`FLEET_TEST_DATABASE_URL`; without it, it skips or errors at setup: `scripts/check.sh` provides one in Task 6.)

- [ ] **Step 3: Implement `manifest.py`**

Create `broker/src/fleet_broker/manifest.py`:

```python
"""A scene's shot manifest and its pass 1 job record (ADR 0052). Standard library only.

manifest.tsv is written by `fleet-segment shots` (columns `shot piece start length file sha256`, shots
from 1 per scene, file = shots/<sha256>.mp4). The packages share no code, so it is read again here; the
tests pin both sides to segmenter/tests/golden/manifest.tsv. pass1-jobs.json, beside it, links each row
to its broker job and result key; `fleet-results fetch` reads it.
"""

import csv
import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

COLUMNS = ("shot", "piece", "start", "length", "file", "sha256")
JOB_RECORD = "pass1-jobs.json"
_HEX = re.compile(r"[0-9a-f]{64}")
_NUMBER = re.compile(r"[0-9]{1,4}")  # the broker's shot is 0-9999


@dataclass(frozen=True)
class ManifestRow:
    shot: int  # from 1, per scene
    piece: int  # from 1, per shot
    path: Path  # the clip: <scene folder>/shots/<sha256>.mp4
    sha256: str


def parse_manifest(path: Path) -> list[ManifestRow]:
    """The manifest's rows, checked. ValueError messages name the line, never file content."""
    try:
        with path.open(encoding="utf-8", newline="") as f:
            lines = list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    except (OSError, UnicodeDecodeError):
        raise ValueError(f"cannot read {path.name}") from None
    if not lines or tuple(lines[0]) != COLUMNS:
        raise ValueError(
            f"{path.name} does not start with the header {' '.join(COLUMNS)} "
            "(write it with fleet-segment shots)"
        )
    rows = []
    for n, fields in enumerate(lines[1:], 2):
        if not fields:
            continue
        if len(fields) != len(COLUMNS):
            raise ValueError(f"{path.name} line {n} has {len(fields)} fields, not {len(COLUMNS)}")
        shot, piece, _start, _length, file, sha = fields
        if not (
            _NUMBER.fullmatch(shot)
            and _NUMBER.fullmatch(piece)
            and int(shot) >= 1
            and int(piece) >= 1
            and _HEX.fullmatch(sha)
            and file == f"shots/{sha}.mp4"
        ):
            raise ValueError(
                f"{path.name} line {n} is not a shot row (shot and piece from 1, shots/<sha256>.mp4)"
            )
        rows.append(ManifestRow(int(shot), int(piece), path.parent / file, sha))
    if not rows:
        raise ValueError(f"{path.name} has no rows")
    return rows


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_clips(rows: list[ManifestRow], data_class: str, max_bytes: int) -> None:
    """Every clip exists, is under the cap (footage) and still has its manifest hash."""
    for i, r in enumerate(rows, 1):
        if not r.path.is_file():
            raise ValueError(
                f"manifest row {i}: the clip is missing (run fleet-segment shots again)"
            )
        if data_class == "footage" and r.path.stat().st_size > max_bytes:
            raise ValueError(f"manifest row {i}: the clip is over {max_bytes // 1024**2} MB")
        if _sha256(r.path) != r.sha256:
            raise ValueError(
                f"manifest row {i}: the clip does not match its sha256 (run fleet-segment shots again)"
            )


def read_job_record(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(f"{path.name} is not valid JSON: move it aside") from None
    jobs = doc.get("jobs") if isinstance(doc, dict) else None
    if not isinstance(jobs, list) or not all(isinstance(j, dict) for j in jobs):
        raise ValueError(f"{path.name} has no list of jobs: move it aside")
    return jobs


def merge_job_record(old: list[dict], new: list[dict]) -> list[dict]:
    """By job_id: a job enqueued again replaces its old entries; other old entries stay, before the new."""
    ids = {e["job_id"] for e in new}
    return [e for e in old if e.get("job_id") not in ids] + new


def write_job_record(path: Path, scene: str, jobs: list[dict]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes((json.dumps({"scene": scene, "jobs": jobs}, indent=1) + "\n").encode("utf-8"))
    os.replace(tmp, path)
```

- [ ] **Step 4: Add `manifest_jobs` and the `--manifest` mode to `enqueue.py`**

Imports (after `from pathlib import Path`):

```python
from . import addressing
from .manifest import (
    JOB_RECORD,
    ManifestRow,
    check_clips,
    merge_job_record,
    parse_manifest,
    read_job_record,
    write_job_record,
)
```

After `file_jobs`, add:

```python
def manifest_jobs(
    rows: list[ManifestRow],
    scene: str,
    model: str,
    prompt_version: str,
    *,
    data_class: str,
    batch: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """--manifest (ADR 0052): the jobs to POST, one per distinct clip, with the manifest's 1-based shot;
    and one pass1-jobs.json entry per row, with the result key the worker will store under (the
    broker's own addressing.result_key, so the two cannot drift)."""
    jobs: dict[str, dict] = {}
    entries = []
    for r in rows:
        job_id = f"{batch or 'file'}-{_id_hash(r.sha256, model, prompt_version)}"
        jobs.setdefault(
            job_id,
            {
                "job_id": job_id,
                "input_sha256": r.sha256,
                "model": model,
                "prompt_version": prompt_version,
                "data_class": data_class,
                "shot": r.shot,  # 1-based, from the manifest
                **({"batch": batch} if batch else {}),
                "scene": scene,
            },
        )
        entries.append(
            {
                "shot": r.shot,
                "piece": r.piece,
                "job_id": job_id,
                "input_sha256": r.sha256,
                "model": model,
                "prompt_version": prompt_version,
                "data_class": data_class,
                "result_key": addressing.result_key(r.sha256, model, prompt_version),
            }
        )
    return list(jobs.values()), entries
```

In `main`:

1. Add to the `what` group, after `--files`:

```python
    what.add_argument(
        "--manifest",
        type=Path,
        metavar="PATH",
        help="add one job per row of a scene's manifest.tsv (fleet-segment shots): scene = its folder, "
        "shot = its 1-based shot number; writes pass1-jobs.json beside it; needs --model, "
        "--prompt-version and an inputs bucket. Use this for chapter runs",
    )
```

2. After the existing `if args.files and not (args.model and args.prompt_version):` block, add:

```python
    if args.manifest and not (args.model and args.prompt_version):
        print("fleet-enqueue: --manifest needs --model and --prompt-version", file=sys.stderr)
        return 2
```

(The existing `--scene` check already refuses `--scene` without `--files`, so `--scene` with `--manifest` exits 2.)

3. Replace `        if args.files:` (the line right after `bucket = ...`) with:

```python
        if args.manifest:
            scene = args.manifest.parent.name
            if not SCENE.fullmatch(scene):
                raise ValueError(
                    "the manifest's folder must be a scene id such as ch1-s007 "
                    "(lowercase letters, digits, '-')"
                )
            rows = parse_manifest(args.manifest)
            check_clips(rows, args.data_class, MAX_FOOTAGE_BYTES)
            record_path = args.manifest.parent / JOB_RECORD
            old_record = read_job_record(record_path)  # refuse a broken record before any upload
            if not bucket:
                raise ValueError(
                    "--manifest needs an inputs bucket (--upload-inputs or FLEET_INPUTS_BUCKET)"
                )
            jobs, entries = manifest_jobs(
                rows, scene, model, prompt_version, data_class=args.data_class, batch=args.batch
            )
            clips = list({r.sha256: InputFile(r.path, r.sha256, r.shot) for r in rows}.values())
            uploaded = upload_files(_s3_client(), bucket, clips, args.data_class)
            print(f"fleet-enqueue: {uploaded} clips uploaded")
        elif args.files:
```

4. Right after `        statuses = [post_job_with_retries(base_url, token, job, allow_http) for job in jobs]`
   (still inside the `try`), add:

```python
        if args.manifest:
            accepted = {j["job_id"] for j, s in zip(jobs, statuses, strict=True) if s == 201}
            kept = [e for e in entries if e["job_id"] in accepted]
            write_job_record(record_path, scene, merge_job_record(old_record, kept))
            print(f"fleet-enqueue: {len(kept)}/{len(entries)} rows recorded in {JOB_RECORD}")
```

5. Change `    label = "" if args.files else f" (run {args.run})"` to
   `    label = "" if (args.files or args.manifest) else f" (run {args.run})"`.

6. In the module docstring, after the "Files mode" paragraph, add:

```
Manifest mode (chapter runs, ADR 0052): fleet-enqueue --manifest <data>/ch1-s007/manifest.tsv --model M
  --prompt-version V --data-class footage --batch ch1-s007-pass1 --upload-inputs BUCKET
  One job per manifest row (fleet-segment shots writes it): scene = the folder name, shot = the row's
  1-based shot number (--files counts from 0; use --manifest for chapter runs). Each clip is checked
  against its hash, then uploaded as in files mode. After the broker accepts the jobs, pass1-jobs.json
  beside the manifest gets one entry per row {shot, piece, job_id, input_sha256, model, prompt_version,
  data_class, result_key}; a rerun merges by job_id. fleet-results fetch reads it.
```

- [ ] **Step 5: Run the new tests and the existing enqueue tests**

Run: `uv run --project broker pytest broker/tests/test_enqueue_manifest.py broker/tests/test_enqueue_files.py broker/tests/test_enqueue.py broker/tests/test_enqueue_transport.py -q -p no:cacheprovider`
Expected: all pass (database tests need `FLEET_TEST_DATABASE_URL`; see Step 2).

- [ ] **Step 6: Mutation checks**

Each must print `CAUGHT`:
```bash
uv run --no-project scripts/mutate.py broker/src/fleet_broker/enqueue.py '"shot": r.shot,  # 1-based' '"shot": r.shot - 1,  # 1-based' --pkg broker -- tests/test_enqueue_manifest.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/enqueue.py 'if s == 201}' 'if s}' --pkg broker -- tests/test_enqueue_manifest.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/manifest.py 'return [e for e in old if e.get("job_id") not in ids] + new' 'return old + new' --pkg broker -- tests/test_enqueue_manifest.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/manifest.py 'if _sha256(r.path) != r.sha256:' 'if False:' --pkg broker -- tests/test_enqueue_manifest.py
```
(The job's line carries the comment `# 1-based, from the manifest`, which makes the first FROM string unique; the
record entry's `"shot": r.shot,` has no comment.)

- [ ] **Step 7: Commit**

```bash
git add broker/src/fleet_broker/manifest.py broker/src/fleet_broker/enqueue.py broker/tests/test_enqueue_manifest.py
git commit -F - <<'EOF'
feat(broker): fleet-enqueue --manifest with 1-based shots and pass1-jobs.json (ADR 0052)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

---

### Task 5: `fleet-results fetch`

**Recommended model:** opus (credentials, error mapping, writes only verified data).

**Files:**
- Create: `broker/src/fleet_broker/results.py`
- Modify: `broker/pyproject.toml` (`[project.scripts]`)
- Create: `broker/tests/test_results.py`

**Interfaces:**
- Consumes (Task 4): `fleet_broker.manifest.parse_manifest`, `read_job_record`, `write_job_record`, `JOB_RECORD`,
  `ManifestRow`; `fleet_broker.enqueue.manifest_jobs`, `SCENE`, `_s3_error`, `_MISSING`;
  `fleet_broker.addressing.result_key`; `fleet_broker.s3.result_object_key(data_class, result_key) -> str`,
  `s3.DEFAULT_MAX_RESULT_BYTES`.
- Produces:
  - `fleet_broker.results.main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int`
  - `fetch_scene(client, bucket: str, folder: Path) -> Counts` (`done, pending, mismatched, not_enqueued,
    problems: list[str]`)
  - Console script `fleet-results = "fleet_broker.results:main"`.
  - On disk: `<data>/<scene>/pass1/<shot:03d>-<piece>.json` (the result's exact bytes), read by pass 2 (Spec B).

- [ ] **Step 1: Write the failing tests**

Create `broker/tests/test_results.py`:

```python
"""fleet-results fetch (ADR 0052): results home with the caller's own credentials; pending is not an
error; a result that doesn't belong to its job is never written."""

import io
import json
import tomllib
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from fleet_broker import results
from fleet_broker.enqueue import manifest_jobs
from fleet_broker.manifest import parse_manifest, write_job_record
from fleet_broker.results import main

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "segmenter" / "tests" / "golden" / "manifest.tsv"
MODEL, VERSION = "qwen3-vl:8b-instruct", "pass1-v2"


def error(status: int, code: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "GetObject"
    )


class FakeS3:
    def __init__(self, objects=None, fail=None):
        self.objects, self.fail, self.gets = dict(objects or {}), fail, []

    def get_object(self, Bucket, Key):
        self.gets.append(Key)
        if self.fail is not None:
            raise self.fail
        if Key not in self.objects:
            raise error(404, "NoSuchKey")
        return {"Body": io.BytesIO(self.objects[Key])}


@pytest.fixture
def data(tmp_path) -> Path:
    """ch1-s007 with the golden manifest and a record from --manifest (clips are not needed to fetch)."""
    d = tmp_path / "ch1-s007"
    d.mkdir()
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    _, entries = manifest_jobs(
        parse_manifest(d / "manifest.tsv"),
        "ch1-s007",
        MODEL,
        VERSION,
        data_class="footage",
        batch="b",
    )
    write_job_record(d / "pass1-jobs.json", "ch1-s007", entries)
    return tmp_path


def entries(data: Path) -> list[dict]:
    return json.loads((data / "ch1-s007" / "pass1-jobs.json").read_text(encoding="utf-8"))["jobs"]


def key(entry: dict) -> str:
    return f"results/footage/{entry['result_key']}"


def body(entry: dict, **over) -> bytes:
    doc = {
        "prompt_version": entry["prompt_version"],
        "model": entry["model"],
        "input_sha256": entry["input_sha256"],
        "observation": {"invented": True},
        **over,
    }
    return (json.dumps(doc, sort_keys=True) + "\n").encode()


def fetch(monkeypatch, data, client, *extra):
    monkeypatch.setattr(results, "_s3_client", lambda: client)
    return main(["fetch", "--data", str(data), "--chapter", "ch1", "--bucket", "b", *extra], env={})


def test_done_pending_and_mismatched_per_scene(monkeypatch, data, capsys):
    e1, e2, e3 = entries(data)
    client = FakeS3({key(e1): body(e1), key(e3): body(e3, input_sha256="0" * 64)})
    assert fetch(monkeypatch, data, client) == 1
    out = capsys.readouterr()
    assert "ch1-s007: 1 done, 1 pending, 1 mismatched" in out.out
    assert "002-2.json: input_sha256 differs" in out.err
    folder = data / "ch1-s007" / "pass1"
    assert (folder / "001-1.json").read_bytes() == body(e1)
    assert not (folder / "002-1.json").exists() and not (folder / "002-2.json").exists()
    assert client.gets == [key(e1), key(e2), key(e3)]


def test_only_pending_is_exit_0(monkeypatch, data, capsys):
    assert fetch(monkeypatch, data, FakeS3()) == 0
    assert "0 done, 3 pending, 0 mismatched" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("make", "problem"),
    [
        (lambda e: body(e, prompt_version="pass1-v1"), "prompt_version differs"),
        (lambda e: b"not json", "not JSON"),
        (lambda e: b"[1]", "not a JSON object"),
    ],
)
def test_a_result_that_is_not_this_jobs_is_not_written(monkeypatch, data, capsys, make, problem):
    e1 = entries(data)[0]
    assert fetch(monkeypatch, data, FakeS3({key(e1): make(e1)})) == 1
    assert problem in capsys.readouterr().err
    assert not (data / "ch1-s007" / "pass1" / "001-1.json").exists()


def test_a_rerun_downloads_only_what_is_missing(monkeypatch, data):
    e1, e2, _ = entries(data)
    fetch(monkeypatch, data, FakeS3({key(e1): body(e1)}))
    client = FakeS3({key(e1): body(e1), key(e2): body(e2)})
    fetch(monkeypatch, data, client)
    assert key(e1) not in client.gets and key(e2) in client.gets


def test_a_local_result_of_another_job_is_removed(monkeypatch, data):
    e1 = entries(data)[0]
    stale = data / "ch1-s007" / "pass1" / "001-1.json"
    stale.parent.mkdir()
    stale.write_bytes(body(e1, prompt_version="pass1-v1"))
    fetch(monkeypatch, data, FakeS3())
    assert not stale.exists()


def test_a_tampered_record_key_is_mismatched_and_not_fetched(monkeypatch, data, capsys):
    jobs = entries(data)
    jobs[0]["result_key"] = "e" * 64
    write_job_record(data / "ch1-s007" / "pass1-jobs.json", "ch1-s007", jobs)
    client = FakeS3()
    assert fetch(monkeypatch, data, client) == 1
    assert f"results/footage/{'e' * 64}" not in client.gets
    assert "001-1.json: the job record's result key is not this job's" in capsys.readouterr().err


def test_entries_of_old_clips_are_ignored(monkeypatch, data, capsys):
    jobs = entries(data)
    jobs[0]["input_sha256"] = "1" * 64  # a clip from before a recut
    write_job_record(data / "ch1-s007" / "pass1-jobs.json", "ch1-s007", jobs)
    fetch(monkeypatch, data, FakeS3())
    assert "0 done, 2 pending, 0 mismatched, 1 not enqueued" in capsys.readouterr().out


def test_the_last_entry_for_a_row_wins(monkeypatch, data):
    jobs = entries(data)
    newer = {**jobs[0], "prompt_version": "pass1-v3", "job_id": "c-x"}
    newer["result_key"] = results.addressing.result_key(newer["input_sha256"], MODEL, "pass1-v3")
    write_job_record(data / "ch1-s007" / "pass1-jobs.json", "ch1-s007", [*jobs, newer])
    client = FakeS3()
    fetch(monkeypatch, data, client)
    assert key(newer) in client.gets and key(jobs[0]) not in client.gets


def test_a_403_names_the_allow_list_and_exits_1(monkeypatch, data, capsys):
    assert fetch(monkeypatch, data, FakeS3(fail=error(403, "AccessDenied"))) == 1
    err = capsys.readouterr().err
    assert "403" in err and "allow list" in err and err.count("\n") == 1


def test_an_expired_session_is_exit_2(monkeypatch, data, capsys):
    assert fetch(monkeypatch, data, FakeS3(fail=error(400, "ExpiredToken"))) == 2
    assert "aws login" in capsys.readouterr().err


def test_no_aws_credentials_is_one_sentence_and_exit_2(monkeypatch, data, capsys):
    # the real boto3 client: conftest points the config files at nothing; no instance metadata either
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    for name in (
        "AWS_CONTAINER_CREDENTIALS_FULL_URI",
        "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
        "AWS_WEB_IDENTITY_TOKEN_FILE",
        "AWS_ROLE_ARN",
    ):
        monkeypatch.delenv(name, raising=False)
    code = main(["fetch", "--data", str(data), "--chapter", "ch1", "--bucket", "b"], env={})
    err = capsys.readouterr().err
    assert code == 2 and "aws login" in err and err.count("\n") == 1


@pytest.mark.parametrize(
    ("args", "env", "word"),
    [
        (["--chapter", "one", "--bucket", "b"], {}, "chapter"),
        (["--chapter", "ch1"], {}, "bucket"),
        (["--chapter", "ch2", "--bucket", "b"], {}, "fleet-enqueue --manifest"),
    ],
)
def test_usage_problems_exit_2(monkeypatch, data, capsys, args, env, word):
    monkeypatch.setattr(results, "_s3_client", lambda: pytest.fail("no S3 call expected"))
    assert main(["fetch", "--data", str(data), *args], env=env) == 2
    assert word in capsys.readouterr().err


def test_the_bucket_falls_back_to_the_inputs_bucket(monkeypatch, data):
    seen = []

    class Client(FakeS3):
        def get_object(self, Bucket, Key):
            seen.append(Bucket)
            return super().get_object(Bucket, Key)

    monkeypatch.setattr(results, "_s3_client", lambda: Client())
    main(["fetch", "--data", str(data), "--chapter", "ch1"], env={"FLEET_INPUTS_BUCKET": "in"})
    assert set(seen) == {"in"}


def test_the_console_script_is_installed():
    doc = tomllib.loads((ROOT / "broker" / "pyproject.toml").read_text(encoding="utf-8"))
    assert doc["project"]["scripts"]["fleet-results"] == "fleet_broker.results:main"
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --project broker pytest broker/tests/test_results.py -q -p no:cacheprovider`
Expected: `ImportError: cannot import name 'results' from 'fleet_broker'`.

- [ ] **Step 3: Implement `results.py`**

Create `broker/src/fleet_broker/results.py`:

```python
"""`fleet-results fetch`: bring a chapter's finished pass 1 results home (ADR 0052).

  fleet-results fetch --data <footage folder> --chapter ch1 [--bucket BUCKET]

For each <data>/<chapter>-s###/pass1-jobs.json (written by `fleet-enqueue --manifest`) it takes, per row of
the scene's manifest.tsv, the last job entry for that shot, piece and clip, and downloads
results/<data class>/<result key> with the caller's OWN AWS credentials (`aws login --profile fleet`; the
rule of --upload-inputs, ADR 0031): no broker route, no new role. The result is written, byte for byte, to
<scene>/pass1/<shot>-<piece>.json only if it parses and its input_sha256 and prompt_version are the
entry's. A missing result is pending, not an error: rerun later. A file already there that belongs to the
entry is kept without a download; one that doesn't is removed. One line per scene: done, pending,
mismatched (and rows not enqueued, if any).

The bucket: --bucket, else FLEET_RESULTS_BUCKET, else FLEET_INPUTS_BUCKET (one bucket holds both prefixes).
Exit 0 when nothing mismatched (pending is fine), 1 when something mismatched or S3 refused, 2 for a
usage problem, no job record, or missing or expired AWS credentials. Messages never hold result text.
"""

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import botocore.exceptions

from . import addressing
from .enqueue import _MISSING, SCENE, _s3_error
from .manifest import JOB_RECORD, ManifestRow, parse_manifest, read_job_record
from .s3 import DEFAULT_MAX_RESULT_BYTES, result_object_key

CHAPTER = re.compile(r"ch[0-9]+")
_CREDENTIAL_ERRORS = tuple(
    getattr(botocore.exceptions, name)
    for name in (
        "NoCredentialsError",
        "PartialCredentialsError",
        "CredentialRetrievalError",
        "TokenRetrievalError",
        "UnauthorizedSSOTokenError",
    )
    if hasattr(botocore.exceptions, name)
)
_EXPIRED = ("ExpiredToken", "ExpiredTokenException", "InvalidToken", "InvalidClientTokenId")


class CredentialsMissing(Exception):
    """No usable AWS credentials: the caller must log in."""


class BucketRefused(Exception):
    """S3 answered with an error other than "not there yet"."""


def _s3_client():  # patched in tests; the caller's own AWS credentials
    import boto3

    return boto3.client("s3")


@dataclass
class Counts:
    done: int = 0
    pending: int = 0
    mismatched: int = 0
    not_enqueued: int = 0
    problems: list[str] = field(default_factory=list)


def _entry_for(row: ManifestRow, jobs: list[dict]) -> dict | None:
    """The last entry for this row's shot, piece and clip: a later enqueue wins."""
    found = None
    for e in jobs:
        if (e.get("shot"), e.get("piece"), e.get("input_sha256")) == (
            row.shot,
            row.piece,
            row.sha256,
        ):
            found = e
    return found


def _problem(raw: bytes, entry: dict) -> str | None:
    """None when the result belongs to the entry; otherwise what is wrong (never the result's text)."""
    if len(raw) > DEFAULT_MAX_RESULT_BYTES:
        return "the result is over the size cap"
    try:
        doc = json.loads(raw)
    except ValueError:
        return "the result is not JSON"
    if not isinstance(doc, dict):
        return "the result is not a JSON object"
    if doc.get("input_sha256") != entry["input_sha256"]:
        return "input_sha256 differs"
    if doc.get("prompt_version") != entry["prompt_version"]:
        return "prompt_version differs"
    return None


def _get(client, bucket: str, key: str) -> bytes | None:
    """The object's bytes (at most the cap + 1), or None when it isn't there yet."""
    try:
        return client.get_object(Bucket=bucket, Key=key)["Body"].read(DEFAULT_MAX_RESULT_BYTES + 1)
    except _CREDENTIAL_ERRORS:
        raise CredentialsMissing from None
    except Exception as e:  # noqa: BLE001
        status, code = _s3_error(e)
        if status == "404" or code in _MISSING:
            return None
        if code in _EXPIRED:
            raise CredentialsMissing from None
        what = " ".join(dict.fromkeys(p for p in (status, code) if p)) or type(e).__name__
        hint = (
            " (is your principal in the bucket's data-plane allow list?)" if status == "403" else ""
        )
        raise BucketRefused(f"GET a result: {what}{hint}") from None


def _write_atomic(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, path)


def fetch_scene(client, bucket: str, folder: Path) -> Counts:
    counts = Counts()
    rows = parse_manifest(folder / "manifest.tsv")
    jobs = read_job_record(folder / JOB_RECORD)
    for row in rows:
        name = f"{row.shot:03d}-{row.piece}.json"
        entry = _entry_for(row, jobs)
        if entry is None:
            counts.not_enqueued += 1
            continue
        try:
            computed = addressing.result_key(row.sha256, entry["model"], entry["prompt_version"])
            object_key = result_object_key(entry["data_class"], computed)
        except (KeyError, TypeError, ValueError):
            computed, object_key = None, None
        if computed is None or computed != entry.get("result_key"):
            counts.mismatched += 1
            counts.problems.append(f"{name}: the job record's result key is not this job's")
            continue
        target = folder / "pass1" / name
        if target.is_file():
            if _problem(target.read_bytes(), entry) is None:
                counts.done += 1
                continue
            target.unlink()  # another job's result: pass 2 must not read it
        raw = _get(client, bucket, object_key)
        if raw is None:
            counts.pending += 1
            continue
        problem = _problem(raw, entry)
        if problem is not None:
            counts.mismatched += 1
            counts.problems.append(f"{name}: {problem}")
            continue
        _write_atomic(target, raw)
        counts.done += 1
    return counts


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    p = argparse.ArgumentParser(prog="fleet-results", description="Bring pass 1 results home.")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download a chapter's finished pass 1 results (ADR 0052)")
    f.add_argument("--data", type=Path, required=True, help="the footage folder")
    f.add_argument("--chapter", required=True, help="such as ch1")
    f.add_argument(
        "--bucket", help="default: FLEET_RESULTS_BUCKET, else FLEET_INPUTS_BUCKET (the same bucket)"
    )
    a = p.parse_args(argv)
    if not CHAPTER.fullmatch(a.chapter):
        print("fleet-results: the chapter must look like ch1", file=sys.stderr)
        return 2
    bucket = (
        a.bucket or env.get("FLEET_RESULTS_BUCKET", "") or env.get("FLEET_INPUTS_BUCKET", "")
    ).strip()
    if not bucket:
        print("fleet-results: no bucket: pass --bucket or set FLEET_INPUTS_BUCKET", file=sys.stderr)
        return 2
    folders = sorted(
        r.parent
        for r in a.data.glob(f"{a.chapter}-s*/{JOB_RECORD}")
        if SCENE.fullmatch(r.parent.name)
    )
    if not folders:
        print(
            f"fleet-results: no scene of {a.chapter} has {JOB_RECORD}: "
            "enqueue it with fleet-enqueue --manifest first",
            file=sys.stderr,
        )
        return 2
    client = _s3_client()
    mismatched = 0
    try:
        for folder in folders:
            c = fetch_scene(client, bucket, folder)
            for problem in c.problems:
                print(f"fleet-results: {folder.name} {problem}", file=sys.stderr)
            extra = f", {c.not_enqueued} not enqueued" if c.not_enqueued else ""
            print(
                f"{folder.name}: {c.done} done, {c.pending} pending, {c.mismatched} mismatched{extra}"
            )
            mismatched += c.mismatched
    except CredentialsMissing:
        print(
            "fleet-results: no valid AWS credentials: log in with aws login --profile fleet and rerun",
            file=sys.stderr,
        )
        return 2
    except BucketRefused as e:
        print(f"fleet-results: {e}", file=sys.stderr)
        return 1
    except ValueError as e:  # a broken manifest or record; messages hold no content
        print(f"fleet-results: {e}", file=sys.stderr)
        return 2
    return 1 if mismatched else 0


if __name__ == "__main__":
    sys.exit(main())
```

Note: `fetch_scene` recomputes the key from the **manifest row's** hash (`row.sha256`), not from the entry's
`input_sha256` (they are equal by `_entry_for`), and refuses any entry whose stored key differs, so a damaged
record can never make it download another object.

- [ ] **Step 4: Register the console script**

In `broker/pyproject.toml` `[project.scripts]`, after `fleet-enqueue = ...`, add:

```toml
fleet-results = "fleet_broker.results:main"
```

Then run `uv lock --check --project broker` (a script entry should not change the lock; if it reports a change,
run `uv lock --project broker` and add `broker/uv.lock` to the commit).

- [ ] **Step 5: Run the tests to see them pass**

Run: `uv run --project broker pytest broker/tests/test_results.py -q -p no:cacheprovider`
Expected: all pass.

- [ ] **Step 6: Mutation checks (the fetch hash check)**

Each must print `CAUGHT`:
```bash
uv run --no-project scripts/mutate.py broker/src/fleet_broker/results.py 'if doc.get("input_sha256") != entry["input_sha256"]:' 'if False:' --pkg broker -- tests/test_results.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/results.py 'if doc.get("prompt_version") != entry["prompt_version"]:' 'if False:' --pkg broker -- tests/test_results.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/results.py 'if computed is None or computed != entry.get("result_key"):' 'if computed is None:' --pkg broker -- tests/test_results.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/results.py 'if status == "404" or code in _MISSING:' 'if False:' --pkg broker -- tests/test_results.py
```

- [ ] **Step 7: Commit**

```bash
git add broker/src/fleet_broker/results.py broker/pyproject.toml broker/tests/test_results.py
git commit -F - <<'EOF'
feat(broker): fleet-results fetch brings checked pass 1 results home (ADR 0052)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

---

### Task 6: Runbook, glossary, learning-log open item, ADR notes, full check

**Recommended model:** sonnet.

**Files:**
- Modify: `docs/runbook.md` (new section after "Segmenter: scene borders for a chapter"; one sentence in
  "Running a pass 1 batch")
- Modify: `docs/learning-log.md:550-551` (close the open item)
- Modify: `GLOSSARY.md:23-25` (Shot) and add **Piece**
- Modify: `docs/adr/0052-chapter-to-pass1-shots-enqueue-results.md` (append "Implementation notes (Proposed)")

**Interfaces:**
- Consumes: the commands from Tasks 3-5 exactly as built.
- Produces: docs only; a green `scripts/check.sh`.

- [ ] **Step 1: Runbook section**

Append after the "Segmenter: scene borders for a chapter" section (before the next `## ` heading, or at the end):

```markdown
## From confirmed borders to pass 1 results (ADR 0052)
**When:** a chapter's borders are confirmed and exported (`borders.confirmed.json`) and you want every shot's pass 1
description on this machine. Everything below writes only into the footage folder.
1. Cut the shots: `uv run --project segmenter fleet-segment shots --data <footage folder> --chapter ch1` (add
   `--scene ch1-s007` to cut one scene; repeatable). For each confirmed scene it re-detects cuts inside the confirmed
   window, writes `<scene>\shots\<sha256>.mp4` (H.264 crf 23, 720 px high, no audio) and `<scene>\manifest.tsv`
   (`shot piece start length file sha256`; shots from 1, a shot over 30 s in 30 s pieces with 1 s overlap). A scene
   that isn't confirmed is listed under `skipped` with the reason. The video is the one `<chapter>\borders.json`
   names. Rerun freely: unchanged windows reuse their clips; a changed window cuts the scene again and deletes its old
   clips, `pass1-jobs.json` and `pass1\`. A hand-cut manifest (the old `shot start length sha256 file` header) is never
   overwritten: move it aside to cut that scene.
2. Enqueue each scene with your AWS login and the admin token from the vault:
   `fleet-enqueue --manifest <footage folder>\ch1-s007\manifest.tsv --model qwen3-vl:8b-instruct --prompt-version pass1-v2 --data-class footage --batch ch1-s007-pass1 --upload-inputs <bucket>`.
   `scene` is the folder name and `shot` the manifest's number (from 1). It writes `<scene>\pass1-jobs.json` (job id
   and result key per row); a rerun merges by job id. Watch the batch as in "Watching a batch".
3. Fetch: `uv run --project broker fleet-results fetch --data <footage folder> --chapter ch1` (bucket from `--bucket`,
   `FLEET_RESULTS_BUCKET` or `FLEET_INPUTS_BUCKET`; your own `aws login --profile fleet` session). It writes
   `<scene>\pass1\<shot>-<piece>.json` (e.g. `001-1.json`) and prints `done, pending, mismatched` per scene. Pending
   means not finished yet: rerun later. Mismatched results are not written; the error lines say which shot and why.
- **Check:** `fleet-segment:` errors exit 2 (a fixable input). `fleet-results` exits 0 (pending is fine), 1 (a
  mismatch, or S3 refused: a 403 asks whether your role is in the bucket's data-plane allow list), 2 (usage, no
  `pass1-jobs.json`, or no valid AWS login: run `aws login --profile fleet`).
```

In "Running a pass 1 batch", Step 1, append this sentence to the end of the step: `For a chapter run, use
"From confirmed borders to pass 1 results" instead: \`--manifest\` numbers shots from 1, as the manifest and the result
files do; \`--files\` counts from 0 and stays for ad-hoc runs.`

- [ ] **Step 2: Close the learning-log open item**

Replace lines 550-551 of `docs/learning-log.md`:

```markdown
- Broker shot numbers are 0-based (`enqueue` uses `f.position`) while the local cut manifest is 001-based. Settle which
  one is the contract before pass 2 reads both.
```

with:

```markdown
- ~~Broker shot numbers are 0-based while the local cut manifest is 001-based.~~ Settled 2026-12-03 by ADR 0052: shots
  are 1-based per scene in the manifest, the broker's `shot` (`fleet-enqueue --manifest`) and the result files;
  `--files` keeps 0-based numbering for ad-hoc runs.
```

- [ ] **Step 3: Glossary**

Replace the **Shot** entry's definition line in `GLOSSARY.md`:

```markdown
One continuous take of a cutscene, between two cuts. A **Job** may carry its number in its **Scene**: from 1 in a
chapter run (`manifest.tsv`, `fleet-enqueue --manifest`, ADR 0052); `fleet-enqueue --files` counts from 0.
```

and add after the **Shot** entry (keep the file's entry format):

```markdown
**Piece**:
A part of a **Shot** longer than 30 s, cut so a pass 1 job stays small: at most 30 s, overlapping the next piece by
1 s. Pieces keep the shot's number and count from 1; a shot that isn't split is piece 1.
_Avoid_: Segment, chunk
```

- [ ] **Step 4: ADR implementation notes**

Append to `docs/adr/0052-chapter-to-pass1-shots-enqueue-results.md`:

```markdown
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
```

Then update the row for 0052 in `docs/adr/README.md` only if its status column needs to mention the notes: change
`Accepted (...)` to `Accepted (...); implementation notes Proposed`. Check with
`uv run --no-project --with pytest==9.2.0 pytest scripts/tests/test_adr_index.py -q` (it must pass).

- [ ] **Step 5: Privacy scan of the branch**

Run: `git diff main...HEAD --stat` and `git diff main...HEAD | grep -nE "[A-Za-z]:[\\\\/]Users|/home/|@gmail|arn:aws:(iam|sts)::[0-9]"`
Expected: no matches (only invented data and repo-relative paths). `scripts/check.sh` also runs the private-pattern
hook.

- [ ] **Step 6: Full check**

Run: `bash scripts/check.sh`
Expected: `pre-commit: ok` and one ok line per package (`broker`, `killswitch`, `review`, `segmenter`, `worker`) and
`scripts`. Read each summary line; do not trust the exit code of a piped command. Fix anything that fails and rerun.

- [ ] **Step 7: Commit**

```bash
git add docs/runbook.md docs/learning-log.md GLOSSARY.md docs/adr/0052-chapter-to-pass1-shots-enqueue-results.md docs/adr/README.md
git commit -F - <<'EOF'
docs: chapter-to-pass-1 runbook, 1-based shot contract settled (ADR 0052)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
```

Shipping (`scripts/ship-pr.sh`, or `--hold` while the ADR notes await the maintainer) is the coordinator's call.
No task touches IAM, Terraform, Dockerfiles, Kubernetes or `.github/`, so no `infra-reviewer` run is needed; if
Task 1 stops the plan, the IAM change it needs gets its own infra-reviewed PR.
