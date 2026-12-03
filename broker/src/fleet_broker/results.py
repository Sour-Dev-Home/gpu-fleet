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
        "LoginError",  # `aws login`: LoginRefreshRequired (expired session), LoginTokenLoadError, ...
        "SSOError",  # SSOTokenLoadError and the other SSO session failures
        "ProfileNotFound",  # AWS_PROFILE names a profile that isn't configured (raised at client creation)
    )
    if hasattr(botocore.exceptions, name)
)
# S3 codes that mean "your credentials are bad", whatever the status (often 403): log in, not the allow list.
_EXPIRED = (
    "ExpiredToken",
    "ExpiredTokenException",
    "InvalidToken",
    "InvalidClientTokenId",
    "InvalidAccessKeyId",
    "SignatureDoesNotMatch",
)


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
    mismatched = 0
    folder = None
    try:
        try:
            client = _s3_client()
        except _CREDENTIAL_ERRORS:
            raise CredentialsMissing from None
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
    except OSError as e:  # pass1/ unreadable or unwritable (locked, disk full): no path
        where = folder.name if folder is not None else a.chapter
        print(
            f"fleet-results: {where}: cannot read or write its pass1 folder ({type(e).__name__})",
            file=sys.stderr,
        )
        return 2
    return 1 if mismatched else 0


if __name__ == "__main__":
    sys.exit(main())
