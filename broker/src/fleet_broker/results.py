"""`fleet-results fetch`: bring a chapter's finished pass 1 results home (ADR 0052).

  fleet-results fetch --data <footage folder> --chapter ch1 [--bucket BUCKET]

For each <data>/<chapter>-s###/pass1-jobs.json (written by `fleet-enqueue --manifest`) it takes, per row of
the scene's manifest.tsv, the last job entry for that shot, piece and clip, and downloads
results/<data class>/<result key> with the caller's OWN AWS credentials (`aws login --profile fleet`; the
rule of --upload-inputs, ADR 0031): no broker route, no new role. The result is written, byte for byte, to
<scene>/pass1/<shot>-<piece>.json only if it parses and its input_sha256, model and prompt_version are
the entry's. A missing result is pending, not an error: rerun later. A file already there that belongs to
the entry is kept without a download; one that doesn't (another clip, model or prompt version, or a row
with no entry) is removed, and so are result files no row names: pass 2 reads every file in pass1/. Only
plain files directly in pass1/ are removed; a scene or pass1 folder that is a link is not fetched.
One line per scene: done, pending, mismatched (and rows not enqueued, if any); a scene with a manifest
but no pass1-jobs.json is "<scene>: not enqueued".

The bucket: --bucket, else FLEET_RESULTS_BUCKET, else FLEET_INPUTS_BUCKET (one bucket holds both prefixes).
Exit 0 when nothing mismatched (pending and not enqueued are fine), 1 when something mismatched, a file
or folder is a link, or S3 refused, 2 for a usage problem, no job record in the chapter, or missing or
expired AWS credentials. Messages never hold result text.
"""

import argparse
import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

import botocore.exceptions

from . import addressing
from .enqueue import _MISSING, SCENE, _s3_error
from .manifest import JOB_RECORD, ManifestRow, parse_manifest, read_job_record
from .s3 import DEFAULT_MAX_RESULT_BYTES, result_object_key

CHAPTER = re.compile(r"ch[0-9]+")
MANIFEST = "manifest.tsv"
RESULT_FILE = re.compile(r"[0-9]{3,4}-[0-9]{1,4}\.json")  # <shot, 3 digits>-<piece>.json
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
    refused: bool = False  # the scene or its pass1 folder is a link: nothing was read or written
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
    for name in ("input_sha256", "model", "prompt_version"):
        if doc.get(name) != entry[name]:
            return f"{name} differs"
    return None


def _lstat(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _reparse(st: os.stat_result) -> bool:
    """A symlink, or on Windows any reparse point (a junction, a cloud placeholder)."""
    attrs = getattr(st, "st_file_attributes", 0)
    return stat.S_ISLNK(st.st_mode) or bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _is_link(path: Path) -> bool:
    st = _lstat(path)
    return st is not None and _reparse(st)


def _plain(st: os.stat_result) -> bool:
    return stat.S_ISREG(st.st_mode) and not _reparse(st)


def _discard(path: Path, counts: Counts) -> None:
    """Remove a result file that pass 2 must not read. Only a plain file: a link is never followed or
    removed (its name is reported instead)."""
    st = _lstat(path)
    if st is None:
        return
    if _plain(st):
        path.unlink()
    else:
        counts.problems.append(_not_plain(path.name))


def _not_plain(name: str) -> str:
    return f"pass1/{name} is not a plain file (a link or a folder): move it aside"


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
    """Per manifest row: keep, download or remove <scene>/pass1/<shot>-<piece>.json so that a file there
    is always the current clip's result for the row's entry (pass 2 reads every file it finds). Result
    files no row names are removed too. Deletes only plain files directly in pass1/; never follows a link."""
    counts = Counts()
    rows = parse_manifest(folder / MANIFEST)
    jobs = read_job_record(folder / JOB_RECORD)
    pass1 = folder / "pass1"
    if _is_link(folder) or _is_link(pass1):
        counts.refused = True
        counts.problems.append(
            "the scene folder or its pass1 folder is a link or a cloud placeholder (reparse point): "
            "results are only written into real folders"
        )
        return counts
    names = set()
    for row in rows:
        name = f"{row.shot:03d}-{row.piece}.json"
        names.add(name)
        target = pass1 / name
        entry = _entry_for(row, jobs)
        if entry is None:
            counts.not_enqueued += 1
            _discard(target, counts)  # a result of an older clip: pass 2 must not read it
            continue
        try:
            computed = addressing.result_key(row.sha256, entry["model"], entry["prompt_version"])
            object_key = result_object_key(entry["data_class"], computed)
        except (KeyError, TypeError, ValueError):
            computed, object_key = None, None
        if computed is None or computed != entry.get("result_key"):
            counts.mismatched += 1
            counts.problems.append(f"{name}: the job record's result key is not this job's")
            _discard(target, counts)
            continue
        st = _lstat(target)
        if st is not None:
            if not _plain(st):
                counts.mismatched += 1
                counts.problems.append(_not_plain(name))
                continue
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
    if pass1.is_dir():  # not a link: checked above
        for p in sorted(pass1.iterdir()):
            if RESULT_FILE.fullmatch(p.name) and p.name not in names:
                _discard(p, counts)  # a shot or piece the manifest no longer has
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
    # A scene with a manifest but no record (a recut deleted it, or it was never enqueued) is listed too.
    folders = sorted(
        {
            r.parent
            for name in (JOB_RECORD, MANIFEST)
            for r in a.data.glob(f"{a.chapter}-s*/{name}")
            if SCENE.fullmatch(r.parent.name)
        }
    )
    if not any((f / JOB_RECORD).is_file() for f in folders):
        print(
            f"fleet-results: no scene of {a.chapter} has {JOB_RECORD}: "
            "enqueue it with fleet-enqueue --manifest first",
            file=sys.stderr,
        )
        return 2
    failed = 0
    not_enqueued = 0
    folder = None
    try:
        try:
            client = _s3_client()
        except _CREDENTIAL_ERRORS:
            raise CredentialsMissing from None
        for folder in folders:
            enqueued = (folder / JOB_RECORD).is_file()
            try:
                c = fetch_scene(
                    client, bucket, folder
                )  # without a record: no GET, stale files removed
            except ValueError as e:
                if enqueued:  # an enqueued scene whose manifest or record broke: name it, stop
                    raise ValueError(f"{folder.name}: {e}") from None
                # never enqueued, e.g. a hand-cut drill manifest: skip it whole, touch nothing
                print(f"{folder.name}: skipped (not a fleet-segment manifest)")
                continue
            for problem in c.problems:
                print(f"fleet-results: {folder.name} {problem}", file=sys.stderr)
            failed += c.mismatched + len(c.problems) + c.refused
            if c.refused:
                print(f"{folder.name}: not fetched")
            elif not enqueued:  # a normal pending state, not a failure
                not_enqueued += 1
                print(f"{folder.name}: not enqueued")
            else:
                extra = f", {c.not_enqueued} not enqueued" if c.not_enqueued else ""
                print(
                    f"{folder.name}: {c.done} done, {c.pending} pending, "
                    f"{c.mismatched} mismatched{extra}"
                )
        if not_enqueued:
            print(
                f"fleet-results: {not_enqueued} scene(s) not enqueued: run fleet-enqueue --manifest"
            )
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
    except OSError as e:  # unreadable or unwritable (locked, disk full): the kind of file, no path
        where = folder.name if folder is not None else a.chapter
        print(
            f"fleet-results: {where}: cannot read or write {_kind(e)} ({type(e).__name__})",
            file=sys.stderr,
        )
        return 2
    return 1 if failed else 0


def _kind(e: OSError) -> str:
    name = Path(str(e.filename)).name if e.filename else ""
    return {MANIFEST: "its manifest", JOB_RECORD: "its job record"}.get(name, "its pass1 folder")


if __name__ == "__main__":
    sys.exit(main())
