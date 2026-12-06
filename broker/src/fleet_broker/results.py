"""`fleet-results fetch`: bring a chapter's finished results home (ADR 0052, 0069).

  fleet-results fetch --data <footage folder> --chapter ch1 [--scene ch1-s007] [--job-type T] [--bucket BUCKET]

For each <data>/<chapter>-s###/<record> (pass 1: pass1-jobs.json, written by `fleet-enqueue --manifest`; another
job type T: T-jobs.json) it takes, per item of the scene's manifest, the last job entry for that item and its input,
and downloads results/<data class>/<result key> with the caller's OWN AWS credentials (`aws login --profile fleet`;
the rule of --upload-inputs, ADR 0031). The result is written, byte for byte, to <scene>/<results>/<id>.json (pass
1: pass1/<shot>-<piece>.json) only if it parses and its input_sha256, model and prompt_version are the entry's. A
missing result is pending, not an error: rerun later. A file already there that belongs to the entry is kept without
a download; one that doesn't (another input, model or prompt version, or an item with no entry) is removed, and so
are result files no item names: the next pass reads every file in the folder. Only plain files directly in the
results folder are removed; a scene or results folder that is a link is not fetched.
One line per scene: done, pending, mismatched (and items not enqueued, if any); a scene with a manifest
but no record is "<scene>: not enqueued".

Broker mode (ADR 0069): --via-broker reads each scene's job states, and signed GET URLs for the done jobs, from the
broker's admin route POST /results/download-urls with FLEET_ADMIN_TOKEN: no AWS login. A job that is not done is
pending (a dead one is counted as dead), whatever S3 would answer. `fleet-results wait --scene S` polls the same
route without signing every 15 s until the scene's jobs are done or dead, printing one progress line per poll and one
"dead: <job id> attempts=<n>" line per dead job.

The bucket: --bucket, else FLEET_RESULTS_BUCKET, else FLEET_INPUTS_BUCKET (one bucket holds both prefixes).
Exit 0 when nothing mismatched (pending and not enqueued are fine), 1 when something mismatched, a file
or folder is a link, or S3 refused, 2 for a usage problem, no job record in the chapter, or missing or
expired AWS credentials. Messages never hold result text.
"""

import argparse
import json
import math
import os
import re
import stat
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import botocore.exceptions

from . import addressing, transfer
from .enqueue import _MISSING, SCENE, _s3_error
from .jobtypes import PASS1, Item, Layout, Pass1, layout_for
from .limits import MAX_TRANSFER_ITEMS
from .manifest import parse_manifest, read_job_record
from .s3 import DEFAULT_MAX_RESULT_BYTES, SIGNABLE, result_object_key

CHAPTER = re.compile(r"ch[0-9]+")
MANIFEST = PASS1.manifest  # pass 1's names, kept for callers
RESULT_FILE = PASS1.result_file
WAIT_SECONDS = 15.0  # how often `wait` asks the broker (spec section 5)
WAIT_STATES = ("done", "leased", "queued", "dead", "cancelled", "unknown")
_sleep = time.sleep  # replaced in tests
_monotonic = time.monotonic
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
    dead: int = 0  # --via-broker: the job is dead (requeue it)
    derived: int = 0  # --via-broker: the result is derived text, which the broker never signs
    refused: bool = False  # the scene or its pass1 folder is a link: nothing was read or written
    problems: list[str] = field(default_factory=list)


def _entry_for(item: Item, jobs: list[dict]) -> dict | None:
    """The last entry for this item (its key fields and its input): a later enqueue wins."""
    found = None
    for e in jobs:
        if e.get("input_sha256") == item.sha256 and all(e.get(k) == v for k, v in item.key.items()):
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


def _discard(path: Path, counts: Counts, results: str = "pass1") -> None:
    """Remove a result file that the next pass must not read. Only a plain file: a link is never followed
    or removed (its name is reported instead)."""
    st = _lstat(path)
    if st is None:
        return
    if _plain(st):
        path.unlink()
    else:
        counts.problems.append(_not_plain(path.name, results))


def _not_plain(name: str, results: str = "pass1") -> str:
    return f"{results}/{name} is not a plain file (a link or a folder): move it aside"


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


class S3Source:
    """Results read with the caller's own AWS login (ADR 0052): a missing object is pending."""

    def __init__(self, client, bucket: str) -> None:
        self.client, self.bucket = client, bucket

    def load(self, job_ids: list[str]) -> None:
        """Nothing to ask first: each GET answers for itself."""

    def get(self, entry: dict, object_key: str) -> bytes | None:
        return _get(self.client, self.bucket, object_key)

    def dead(self, entry: dict) -> bool:
        return False

    def refuses(self, entry: dict) -> bool:
        return False  # the caller's own login may read any class its policy allows


class BrokerSource:
    """Results through the broker's admin route (ADR 0069): one states request per 100 jobs, with signed GET
    URLs for the done ones. Pending is the job's state, never an S3 answer: a done job whose object is refused
    is an error. Only the jobs the caller still needs are asked for (`load` gets no job whose result is on disk,
    nor a derived one: the broker signs no derived result, ADR 0043). A result URL lives s3.GET_SECONDS; each
    chunk's signing time is taken before its request, and a URL older than transfer.RESIGN_GET_AFTER when its
    download starts is replaced first, for every job not yet downloaded. The first download after an ask is never
    checked (transfer.expiring, n == 0): a slow ask must not be answered with another ask for ever."""

    def __init__(self, base_url: str, token: str, allow_http: bool) -> None:
        self.base_url, self.token, self.allow_http = base_url, token, allow_http
        self.states: dict[str, dict] = {}
        self.signed_at: dict[
            str, float
        ] = {}  # job id -> the clock just before the request that signed it
        self.todo: dict[str, None] = {}  # done jobs not downloaded yet, in order
        self.fresh = False  # the next download follows an ask

    def _ask(self, ids: list[str]) -> None:
        # Last chunk first: the first download after an ask is not age-checked (n == 0) and takes the first ids,
        # so those must be the newest URLs.
        for start in reversed(range(0, len(ids), MAX_TRANSFER_ITEMS)):
            part = ids[start : start + MAX_TRANSFER_ITEMS]
            asked_at = transfer._clock()
            found = transfer.job_states(
                self.base_url, self.token, part, sign=True, allow_http=self.allow_http
            )
            for j in found:
                self.states[j["job_id"]] = j
                self.signed_at[j["job_id"]] = asked_at
        self.fresh = True

    def load(self, job_ids: list[str]) -> None:
        self.states, self.signed_at = {}, {}
        self._ask(list(dict.fromkeys(job_ids)))
        self.todo = {
            i: None for i in dict.fromkeys(job_ids) if self.states.get(i, {}).get("state") == "done"
        }

    def refuses(self, entry: dict) -> bool:
        """The broker signs no result of this class (derived): it stays on the broker side."""
        return entry.get("data_class") not in SIGNABLE

    def get(self, entry: dict, object_key: str) -> bytes | None:
        job_id = entry.get("job_id")
        if self.states.get(job_id, {}).get("state") != "done":
            return None
        n = 0 if self.fresh else 1
        if transfer.expiring(self.signed_at.get(job_id, 0.0), transfer.RESIGN_GET_AFTER, n):
            self._ask(list(self.todo))  # this job and the rest: their URLs are about to expire
        self.fresh = False
        url = self.states[job_id].get("url")
        if not isinstance(url, str):
            raise BucketRefused("the broker gave no URL for a done job")
        try:
            raw = transfer.download(url, DEFAULT_MAX_RESULT_BYTES + 1)
        except transfer.TransferError as e:
            raise BucketRefused(str(e)) from None
        self.todo.pop(job_id, None)
        return raw

    def dead(self, entry: dict) -> bool:
        return self.states.get(entry.get("job_id"), {}).get("state") == "dead"


def _items(layout: Layout, path: Path) -> list[Item]:
    """The manifest's items. Pass 1's rows are read through this module's parse_manifest (tests replace it)."""
    if isinstance(layout, Pass1):
        return [layout.item(r) for r in parse_manifest(path)]
    return layout.read(path)


def fetch_scene(client, bucket: str, folder: Path) -> Counts:
    """Pass 1 with the caller's own AWS login: fetch_items with S3Source and the pass 1 preset."""
    return fetch_items(S3Source(client, bucket), folder, PASS1)


def fetch_items(source, folder: Path, layout: Layout) -> Counts:
    """Per manifest item: keep, download or remove <scene>/<results>/<id>.json so that a file there is always
    the current input's result for the item's entry (the next pass reads every file it finds). Result files no
    item names are removed too. Deletes only plain files directly in the results folder; never follows a link."""
    counts = Counts()
    items = _items(layout, folder / layout.manifest)
    jobs = read_job_record(folder / layout.record)
    out = folder / layout.results
    if _is_link(folder) or _is_link(out):
        counts.refused = True
        counts.problems.append(
            f"the scene folder or its {layout.results} folder is a link or a cloud placeholder "
            "(reparse point): results are only written into real folders"
        )
        return counts
    pairs = [(item, _entry_for(item, jobs)) for item in items]
    # Ask only for what is still to be read: not a result already on disk, not one the source refuses.
    source.load(
        [
            e["job_id"]
            for item, e in pairs
            if e is not None
            and isinstance(e.get("job_id"), str)
            and not source.refuses(e)
            and not _kept(out / f"{item.id}.json", e)
        ]
    )
    names = set()
    for item, entry in pairs:
        name = f"{item.id}.json"
        names.add(name)
        target = out / name
        if entry is None:
            counts.not_enqueued += 1
            _discard(target, counts, layout.results)  # an older input's result: never read again
            continue
        try:
            computed = addressing.result_key(item.sha256, entry["model"], entry["prompt_version"])
            object_key = result_object_key(entry["data_class"], computed)
        except (KeyError, TypeError, ValueError):
            computed, object_key = None, None
        if computed is None or computed != entry.get("result_key"):
            counts.mismatched += 1
            counts.problems.append(f"{name}: the job record's result key is not this job's")
            _discard(target, counts, layout.results)
            continue
        st = _lstat(target)
        if st is not None:
            if not _plain(st):
                counts.mismatched += 1
                counts.problems.append(_not_plain(name, layout.results))
                continue
            if _problem(target.read_bytes(), entry) is None:
                counts.done += 1
                continue
            target.unlink()  # another job's result: the next pass must not read it
        if source.refuses(entry):
            counts.derived += 1
            continue
        raw = source.get(entry, object_key)
        if raw is None:
            if source.dead(entry):
                counts.dead += 1
            else:
                counts.pending += 1
            continue
        problem = _problem(raw, entry)
        if problem is not None:
            counts.mismatched += 1
            counts.problems.append(f"{name}: {problem}")
            continue
        _write_atomic(target, raw)
        counts.done += 1
    if out.is_dir():  # not a link: checked above
        for p in sorted(out.iterdir()):
            if layout.result_file.fullmatch(p.name) and p.name not in names:
                _discard(p, counts, layout.results)  # an item the manifest no longer has
    if counts.derived:  # a per-scene problem: the rest of the chapter is still fetched
        counts.problems.append(
            f"{counts.derived} derived result(s) stay on the broker side (ADR 0043): "
            "fetch them with your AWS login (--bucket)"
        )
    return counts


def _kept(target: Path, entry: dict) -> bool:
    """A plain file already there that is this entry's result: it is kept without a download."""
    st = _lstat(target)
    if st is None or not _plain(st):
        return False
    try:
        return _problem(target.read_bytes(), entry) is None
    except (KeyError, TypeError, ValueError):
        return False


def _folders(data: Path, chapter: str, scene: str | None, layout: Layout) -> list[Path]:
    """The scene folders to fetch: every <chapter>-s### with the type's manifest or record (a recut scene has a
    manifest but no record: it is listed too), or only --scene."""
    pattern = scene or f"{chapter}-s*"
    return sorted(
        {
            r.parent
            for name in (layout.record, layout.manifest)
            for r in data.glob(f"{pattern}/{name}")
            if SCENE.fullmatch(r.parent.name)
        }
    )


def _scope_args(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--data", type=Path, required=True, help="the footage folder")
    sp.add_argument("--chapter", required=True, help="such as ch1")
    sp.add_argument("--scene", help="only this scene of the chapter, such as ch1-s007")
    sp.add_argument(
        "--job-type", default="pass1", help="pass1 (default, today's names) or another type's name"
    )


def _wait(a: argparse.Namespace, layout: Layout, env: dict[str, str]) -> int:
    """Poll the broker (sign: false) until the scene's jobs are all done or dead; one progress line per poll,
    then one line per dead job. Exit 0 when nothing is queued or leased (dead jobs included), 1 on a timeout, a
    broker that does not answer, or jobs the broker does not know or has cancelled."""
    folder = a.data / a.scene
    try:
        base_url, token, allow_http = transfer.broker_from_env(env)
        items = _items(layout, folder / layout.manifest)
        jobs = read_job_record(folder / layout.record)
    except ValueError as e:
        print(f"fleet-results: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(
            f"fleet-results: {a.scene}: cannot read {_kind(e, layout)} ({type(e).__name__})",
            file=sys.stderr,
        )
        return 2
    ids = list(
        dict.fromkeys(
            e["job_id"] for it in items if (e := _entry_for(it, jobs)) is not None and "job_id" in e
        )
    )
    if not ids:
        print(
            f"fleet-results: {a.scene} has no job in {layout.record}: enqueue it first",
            file=sys.stderr,
        )
        return 2
    deadline = _monotonic() + a.max_minutes * 60
    try:
        while True:
            states = transfer.job_states(base_url, token, ids, sign=False, allow_http=allow_http)
            n = Counter(s.get("state") for s in states)
            print("progress: " + " ".join(f"{k}={n[k]}" for k in WAIT_STATES), flush=True)
            if n["queued"] + n["leased"] == 0:
                break
            if _monotonic() >= deadline:
                print(
                    f"fleet-results: {a.scene}: still waiting after {a.max_minutes:g} min",
                    file=sys.stderr,
                )
                return 1
            _sleep(a.every)
    except transfer.TransferError as e:
        print(f"fleet-results: {e}", file=sys.stderr)
        return 1
    for s in states:
        if s.get("state") == "dead":
            print(f"dead: {s['job_id']} attempts={s.get('attempts', 0)}", flush=True)
    if n["unknown"]:  # the broker lost them (a reset store): the same batch makes them again
        print(
            f"fleet-results: {n['unknown']} job(s) unknown to the broker: enqueue the scene again",
            file=sys.stderr,
        )
    if n["cancelled"]:
        # the job id is {batch}-{hash}: the same batch is the same id, which POST /jobs keeps cancelled
        # (final review M4); a new batch makes new jobs, and wait and fetch follow an item's last record entry
        print(
            f"fleet-results: {n['cancelled']} job(s) cancelled: a cancelled job keeps its id, so enqueuing "
            "the same batch again changes nothing; enqueue the scene by hand with a new --batch (such as "
            f"{a.scene}-{layout.name}-2), then wait and fetch again",
            file=sys.stderr,
        )
    return 1 if n["unknown"] or n["cancelled"] else 0


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    p = argparse.ArgumentParser(prog="fleet-results", description="Bring finished results home.")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download a chapter's finished results (ADR 0052, 0069)")
    _scope_args(f)
    f.add_argument(
        "--bucket", help="default: FLEET_RESULTS_BUCKET, else FLEET_INPUTS_BUCKET (the same bucket)"
    )
    f.add_argument(
        "--via-broker",
        action="store_true",
        help="job states and signed GET URLs from the broker with FLEET_ADMIN_TOKEN, instead of "
        "your own AWS login (ADR 0069)",
    )
    w = sub.add_parser(
        "wait", help="poll the broker until a scene's jobs are done or dead (ADR 0069)"
    )
    _scope_args(w)
    w.add_argument("--every", type=float, default=WAIT_SECONDS, help="seconds between polls")
    w.add_argument("--max-minutes", type=float, default=720.0, help="give up after this long")
    a = p.parse_args(argv)
    if not CHAPTER.fullmatch(a.chapter):
        print("fleet-results: the chapter must look like ch1", file=sys.stderr)
        return 2
    try:
        layout = layout_for(a.job_type)
    except ValueError as e:
        print(f"fleet-results: {e}", file=sys.stderr)
        return 2
    if a.scene is not None and not (
        SCENE.fullmatch(a.scene) and a.scene.startswith(f"{a.chapter}-")
    ):
        print("fleet-results: --scene is one scene of --chapter, such as ch1-s007", file=sys.stderr)
        return 2
    if a.cmd == "wait":
        if a.scene is None:
            print("fleet-results: wait needs --scene", file=sys.stderr)
            return 2
        if not (math.isfinite(a.every) and a.every > 0):
            print("fleet-results: --every is a number of seconds above 0", file=sys.stderr)
            return 2
        if not (math.isfinite(a.max_minutes) and a.max_minutes >= 0):
            print("fleet-results: --max-minutes is a number of minutes, 0 or more", file=sys.stderr)
            return 2
        return _wait(a, layout, env)
    if a.via_broker and a.bucket:
        print(
            "fleet-results: --via-broker and --bucket are two ways to read results: pick one",
            file=sys.stderr,
        )
        return 2
    source = None
    bucket = ""
    if a.via_broker:
        try:
            source = BrokerSource(*transfer.broker_from_env(env))
        except ValueError as e:
            print(f"fleet-results: {e}", file=sys.stderr)
            return 2
    else:
        bucket = (
            a.bucket or env.get("FLEET_RESULTS_BUCKET", "") or env.get("FLEET_INPUTS_BUCKET", "")
        ).strip()
        if not bucket:
            print(
                "fleet-results: no bucket: pass --bucket or set FLEET_INPUTS_BUCKET",
                file=sys.stderr,
            )
            return 2
    folders = _folders(a.data, a.chapter, a.scene, layout)
    if not any((f / layout.record).is_file() for f in folders):
        print(
            f"fleet-results: no scene of {a.scene or a.chapter} has {layout.record}: "
            "enqueue it with fleet-enqueue --manifest first",
            file=sys.stderr,
        )
        return 2
    failed = 0
    not_enqueued = 0
    folder = None
    try:
        if source is None:
            try:
                source = S3Source(_s3_client(), bucket)
            except _CREDENTIAL_ERRORS:
                raise CredentialsMissing from None
        for folder in folders:
            enqueued = (folder / layout.record).is_file()
            try:
                c = fetch_items(
                    source, folder, layout
                )  # without a record: no GET, stale files removed
            except ValueError as e:
                if enqueued:  # an enqueued scene whose manifest or record broke: name it, stop
                    raise ValueError(f"{folder.name}: {e}") from None
                # never enqueued, e.g. a hand-cut drill manifest: skip it whole, touch nothing
                print(f"{folder.name}: skipped (not a {layout.maker} manifest)")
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
                extra = (f", {c.dead} dead" if c.dead else "") + (
                    f", {c.not_enqueued} not enqueued" if c.not_enqueued else ""
                )
                print(
                    f"{folder.name}: {c.done} done, {c.pending} pending, "
                    f"{c.mismatched} mismatched{extra}",
                    flush=True,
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
    except (BucketRefused, transfer.TransferError) as e:
        print(f"fleet-results: {e}", file=sys.stderr)
        return 1
    except ValueError as e:  # a broken manifest or record; messages hold no content
        print(f"fleet-results: {e}", file=sys.stderr)
        return 2
    except OSError as e:  # unreadable or unwritable (locked, disk full): the kind of file, no path
        where = folder.name if folder is not None else a.chapter
        print(
            f"fleet-results: {where}: cannot read or write {_kind(e, layout)} ({type(e).__name__})",
            file=sys.stderr,
        )
        return 2
    return 1 if failed else 0


def _kind(e: OSError, layout: Layout = PASS1) -> str:
    name = Path(str(e.filename)).name if e.filename else ""
    return {layout.manifest: "its manifest", layout.record: "its job record"}.get(
        name, f"its {layout.results} folder"
    )


if __name__ == "__main__":
    sys.exit(main())
