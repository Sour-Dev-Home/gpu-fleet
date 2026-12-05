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
    """By job_id: a job enqueued again replaces its old entries; other old entries stay, before the new.
    A recut clip has a new sha256 and so a new job_id: its old entry stays, and a reader pairs a
    manifest row with the entry whose input_sha256 equals the row's sha256, never by (shot, piece)."""
    ids = {e["job_id"] for e in new}
    return [e for e in old if e.get("job_id") not in ids] + new


def write_job_record(path: Path, scene: str, jobs: list[dict]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes((json.dumps({"scene": scene, "jobs": jobs}, indent=1) + "\n").encode("utf-8"))
    os.replace(tmp, path)
