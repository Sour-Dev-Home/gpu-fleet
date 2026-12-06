"""`fleet-enqueue`: add jobs to the broker through its own API, with the admin token.

  fleet-enqueue --demo 20 --data-class open         20 demo jobs for the echo runner (echo-v1)
  fleet-enqueue --demo 20 --data-class open --prompt-version smoke-v1   for the smoke runner
  fleet-enqueue --demo 20 --data-class open --run b  the same 20 inputs under new job ids ("b")
  --batch NAME labels the jobs as one batch; watch it with fleet-progress NAME (ADR 0038).
  --model picks the jobs' model (default "echo" for echo-v1, else qwen3:8b).
  --data-class footage|derived|open is REQUIRED, with no default: who may see the inputs (ADR 0015).
  A job is leased only to a worker whose clearance covers its class and which declared its
  prompt version and model; others stay queued.

Reads FLEET_ADMIN_TOKEN and FLEET_BROKER_URL (default http://127.0.0.1:8000). Plain http is
refused unless the host is loopback or FLEET_ALLOW_HTTP=1; redirects are never followed. In Compose it
runs inside the broker container, which already holds the admin token (ADR 0014):
  docker compose run --rm broker fleet-enqueue --demo 20 --data-class open

Files mode (real inputs, ADR 0039): fleet-enqueue --files clip1.mp4 clip2.mp4 --model M --prompt-version V
  --data-class footage --batch ch1-cutscene-3 --scene ch1-s007 --upload-inputs BUCKET
  One job per file, in the given order (shot = the file's position, from 0). Each file is uploaded under
  the same input key as a demo input (always PUT, which restarts the footage prefix's 14-day expiry),
  and its job id is <batch>-<first 16 hex of SHA-256("<input hash>|<model>|<prompt version>")>: ids
  are listed by the progress view, so they never carry a file name, and the same file under another
  model or prompt version is a new job. A footage file over 200 MB is refused. Without --batch the
  id prefix is "file". The same content twice in one list is one job (the repeat is left out).

Manifest mode (chapter runs, ADR 0052): fleet-enqueue --manifest <data>/ch1-s007/manifest.tsv --model M
  --prompt-version V --data-class footage --batch ch1-s007-pass1 --upload-inputs BUCKET
  One job per manifest row (fleet-segment shots writes it): scene = the folder name, shot = the row's
  1-based shot number (--files counts from 0; use --manifest for chapter runs). Each clip is checked
  against its hash, then uploaded as in files mode. After the broker accepts the jobs, pass1-jobs.json
  beside the manifest gets one entry per row {shot, piece, job_id, input_sha256, model, prompt_version,
  data_class, result_key}; a rerun merges by job_id. fleet-results fetch reads it.
  --job-type T (ADR 0069) reads T.manifest.tsv (columns id, file, sha256 in any order) and writes T-jobs.json
  (entries keyed by id); pass1, the default, keeps manifest.tsv and pass1-jobs.json.

Broker mode (ADR 0069): --manifest ... --via-broker uploads each clip through a broker-signed PUT URL (the admin
route POST /inputs/upload-urls, up to 100 per request, asked for just before the uploads), so the PC needs only
FLEET_ADMIN_TOKEN. A clip already stored (the broker answers present, or the PUT answers 412) counts as already
there; any other refused PUT registers no job.

  fleet-enqueue --requeue ID [--requeue ID ...]   admin: a dead job goes back to queued, attempts 0.

S3 mode: --upload-inputs BUCKET (or FLEET_INPUTS_BUCKET) first puts each demo input at
inputs/<data class>/<sha256> with boto3 and the caller's own AWS credentials (HEAD first: an
existing object is skipped). If any upload fails, no job is registered. Without it the
HTTP path stays standard library only.

Demo inputs are numbered, so input i always hashes the same: a second run under a new label
gets new jobs whose Results already exist, and workers complete them as "cached".
Standard library only, so the broker image needs no HTTP client for it.
"""

import argparse
import base64
import hashlib
import ipaddress
import json
import math
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import addressing
from .jobtypes import PASS1, Item, Layout, layout_for
from .limits import MAX_FOOTAGE_BYTES
from .manifest import (
    ManifestRow,
    check_clips,
    merge_job_record,
    read_job_record,
    write_job_record,
)

DEMO_MODEL = "qwen3:8b"
# echo-v1: matches Compose's default runner (echo), so the default demo just works.
DEMO_PROMPT_VERSION = "echo-v1"
# The echo runner declares this placeholder model; jobs for it must name it (ADR 0015).
ECHO_MODEL = "echo"
DATA_CLASSES = ("footage", "derived", "open")
BATCH = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")  # the broker's rule for a batch label (ADR 0038)
SCENE = BATCH  # and for a scene id (ADR 0039)


def default_model(prompt_version: str) -> str:
    return ECHO_MODEL if prompt_version == DEMO_PROMPT_VERSION else DEMO_MODEL


def demo_jobs(
    count: int,
    run: str,
    model: str | None = None,
    prompt_version: str = DEMO_PROMPT_VERSION,
    *,
    data_class: str,
    batch: str | None = None,
) -> list[dict[str, str]]:
    model = model or default_model(prompt_version)
    return [
        {
            "job_id": f"demo-{run}-{i}",
            "input_sha256": hashlib.sha256(demo_input(i)).hexdigest(),
            "model": model,
            "prompt_version": prompt_version,
            "data_class": data_class,
            **({"batch": batch} if batch else {}),  # absent, not null, as before ADR 0038
        }
        for i in range(count)
    ]


def demo_input(i: int) -> bytes:
    """The bytes input i hashes to (see demo_jobs)."""
    return f"demo-input-{i}".encode()


def _s3_client():  # patched in tests; boto3 is imported here so the HTTP path stays stdlib-only
    import boto3

    return boto3.client("s3")  # the caller's own AWS credentials


class UploadFailed(Exception):
    """An input could not be stored; no job may be registered."""


def upload_inputs(client, bucket: str, count: int, data_class: str) -> int:
    """Put each demo input at s3.input_key(data_class, sha256), skipping objects that exist
    (HEAD). Returns how many were uploaded. Raises UploadFailed on any other error, so the
    caller registers nothing (fail closed)."""
    from . import s3

    uploaded = 0
    for i in range(count):
        body = demo_input(i)
        key = s3.input_key(data_class, hashlib.sha256(body).hexdigest())
        uploaded += _upload_one(client, bucket, key, i, "input", body)
    return uploaded


def _upload_one(
    client, bucket: str, key: str, i: int, what: str, body: bytes | Path, overwrite: bool = False
) -> int:
    """Put one object unless it exists (HEAD first): 1 if uploaded, 0 if it was already there.
    With `overwrite`, no HEAD: always put. `body` is bytes, or a file path streamed by the client.
    Raises UploadFailed on any other error."""
    if not overwrite:
        try:
            client.head_object(Bucket=bucket, Key=key)
            return 0
        except Exception as e:  # noqa: BLE001
            # Only "not found" means "upload it": a 403 says nothing about whether it exists.
            if _s3_error(e)[1] not in _MISSING:
                raise UploadFailed(_failure("HEAD", what, i, e)) from None
    try:
        # ChecksumSHA256: S3 verifies the bytes it stored, as it does on the presigned path.
        if isinstance(body, Path):
            digest = hashlib.sha256()
            with body.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            checksum = base64.b64encode(digest.digest()).decode()
            with body.open("rb") as handle:
                client.put_object(
                    Bucket=bucket, Key=key, Body=handle, IfNoneMatch="*", ChecksumSHA256=checksum
                )
        else:
            checksum = base64.b64encode(hashlib.sha256(body).digest()).decode()
            client.put_object(
                Bucket=bucket, Key=key, Body=body, IfNoneMatch="*", ChecksumSHA256=checksum
            )
    except Exception as e:  # noqa: BLE001
        # The bucket policy refuses an unconditional PutObject (ADR 0069), so every PUT carries
        # If-None-Match: *. 412 (or a 409 race) means the key exists: same as the HEAD-found case.
        if _s3_error(e) in (("412", "PreconditionFailed"), ("409", "ConditionalRequestConflict")):
            return 0
        raise UploadFailed(_failure("PUT", what, i, e)) from None
    return 1


@dataclass(frozen=True)
class InputFile:
    path: Path
    sha256: str  # of the file's bytes: the input key and the job id come from this, never the name
    position: int  # 0-based place in the --files list: the job's shot


class DedupedFiles(list):
    """The files to enqueue, with how many repeats of the same content were left out."""

    duplicates = 0


def read_files(paths: list[str], data_class: str) -> DedupedFiles:
    """Hash each file, in the given order. ValueError (a message without file content) for a path
    that is not a file, and for a footage file over MAX_FOOTAGE_BYTES (a clip is seconds long: a
    larger file is the wrong one, such as a whole episode). Nothing is uploaded or registered by this.

    The same content twice (under any names) is one file: the first keeps its position, the repeat is
    dropped (`duplicates` on the returned list says how many), so one job and one upload result."""
    files = DedupedFiles()
    seen: set[str] = set()
    for i, name in enumerate(paths):
        path = Path(name)
        if not path.is_file():
            raise ValueError(f"--files item {i} is not a file")
        if data_class == "footage" and path.stat().st_size > MAX_FOOTAGE_BYTES:
            raise ValueError(
                f"--files item {i} is over {MAX_FOOTAGE_BYTES // 1024**2} MB: "
                "cut it to a clip first (scripts/cut-clip.ps1)"
            )
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() in seen:
            files.duplicates += 1
            continue
        seen.add(digest.hexdigest())
        files.append(InputFile(path, digest.hexdigest(), i))
    return files


def _id_hash(input_sha256: str, model: str, prompt_version: str) -> str:
    return hashlib.sha256(f"{input_sha256}|{model}|{prompt_version}".encode()).hexdigest()[:16]


def file_jobs(
    files: list[InputFile],
    model: str,
    prompt_version: str,
    *,
    data_class: str,
    batch: str | None = None,
    scene: str | None = None,
) -> list[dict[str, str | int]]:
    """One job per file. The id is `<batch>-<first 16 hex of sha256("<input hash>|<model>|<prompt
    version>")>`: it names the whole content address, so the same shot under another model or prompt
    version is a new job (an id that was only the input hash would make that insert a silent no-op),
    and, as ids are listed by the progress view, it carries no file name (ADR 0038). `shot` is the
    file's position in the list."""
    return [
        {
            "job_id": f"{batch or 'file'}-{_id_hash(f.sha256, model, prompt_version)}",
            "input_sha256": f.sha256,
            "model": model,
            "prompt_version": prompt_version,
            "data_class": data_class,
            "shot": f.position,
            **({"batch": batch} if batch else {}),
            **({"scene": scene} if scene else {}),
        }
        for f in files
    ]


def layout_jobs(
    items: list[Item],
    layout: Layout,
    scene: str,
    model: str,
    prompt_version: str,
    *,
    data_class: str,
    batch: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """--manifest (ADR 0052, 0069): the jobs to POST, one per distinct input, with the type's own job fields
    (pass 1: the manifest's 1-based shot); and one record entry per item: the item's key fields (pass 1: shot
    and piece; any other type: id), then the job and the result key the worker will store under (the broker's
    own addressing.result_key, so the two cannot drift)."""
    jobs: dict[str, dict] = {}
    entries = []
    for it in items:
        job_id = f"{batch or 'file'}-{_id_hash(it.sha256, model, prompt_version)}"
        jobs.setdefault(
            job_id,
            {
                "job_id": job_id,
                "input_sha256": it.sha256,
                "model": model,
                "prompt_version": prompt_version,
                "data_class": data_class,
                **layout.job_fields(it),
                **({"batch": batch} if batch else {}),
                "scene": scene,
            },
        )
        entries.append(
            {
                **it.key,
                "job_id": job_id,
                "input_sha256": it.sha256,
                "model": model,
                "prompt_version": prompt_version,
                "data_class": data_class,
                "result_key": addressing.result_key(it.sha256, model, prompt_version),
            }
        )
    return list(jobs.values()), entries


def manifest_jobs(
    rows: list[ManifestRow],
    scene: str,
    model: str,
    prompt_version: str,
    *,
    data_class: str,
    batch: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """Pass 1's rows (ADR 0052): layout_jobs with the pass 1 preset."""
    items = [PASS1.item(r) for r in rows]
    return layout_jobs(
        items, PASS1, scene, model, prompt_version, data_class=data_class, batch=batch
    )


def upload_files(client, bucket: str, files: list[InputFile], data_class: str) -> int:
    """Like upload_inputs, for real files: each at s3.input_key(data_class, its hash). Every file is
    PUT without a HEAD first; since ADR 0069 the PUT is conditional, so an existing object answers 412
    and is not rewritten (its 14-day footage clock, ADR 0039, is no longer restarted by a re-enqueue).
    Returns how many were newly uploaded; UploadFailed on any other error."""
    from . import s3

    return sum(
        _upload_one(
            client,
            bucket,
            s3.input_key(data_class, f.sha256),
            f.position,
            "file",
            f.path,
            overwrite=True,
        )
        for f in files
    )


_MISSING = ("404", "NoSuchKey", "NotFound")


def _s3_error(e: Exception) -> tuple[str, str]:
    """(HTTP status, error code) of a botocore ClientError, empty strings otherwise."""
    response = getattr(e, "response", None) or {}
    status = str(response.get("ResponseMetadata", {}).get("HTTPStatusCode", ""))
    return status, str(response.get("Error", {}).get("Code", ""))


def _failure(step: str, noun: str, i: int, e: Exception) -> str:
    """The failing step and the S3 error code; never the exception text (it may hold credentials)."""
    status, code = _s3_error(e)
    what = " ".join(dict.fromkeys(p for p in (status, code) if p)) or type(e).__name__
    hint = ""
    if status == "403" or code in ("AccessDenied", "403"):
        hint = " (is your principal in the bucket's data-plane allow list?)"
    return f"{step} {noun} {i}: {what}{hint}"


MAX_ATTEMPTS = 5
BACKOFF_BASE = 0.5  # seconds; doubles per attempt
BACKOFF_CAP = 8.0
_sleep = time.sleep  # injectable for tests
_random = random.random


class Status(int):
    """An HTTP status that also remembers the response's Retry-After seconds, if any."""

    retry_after: float | None = None


def backoff(attempt: int, retry_after: float | None, rand=None) -> float:
    """Seconds to wait after failed attempt number `attempt` (1-based): full jitter, so
    concurrent clients spread out, but never less than the server's Retry-After."""
    rand = rand or _random
    wait = rand() * min(BACKOFF_CAP, BACKOFF_BASE * 2 ** (attempt - 1))
    return max(wait, retry_after or 0.0)


def post_job_with_retries(
    base_url: str, token: str, job: dict[str, str], allow_http: bool = False
) -> int:
    """POST /jobs, retrying 503 and connection errors. Safe: the endpoint is INSERT OR IGNORE.
    4xx is never retried. Returns the last status, or 0 if no attempt got an answer."""
    status = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            status = post_job(base_url, token, job, allow_http)
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            status = 0
        if status not in (0, 503):
            return status
        if attempt < MAX_ATTEMPTS:
            _sleep(backoff(attempt, getattr(status, "retry_after", None)))
    return status


def _is_loopback_ip(host: str) -> bool:
    """127.0.0.0/8 and ::1 in any spelling; hostnames like 127.0.0.1.evil.com are not IPs."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


_SERVICE_NAME = re.compile(r"[a-z][a-z0-9-]*")  # one DNS label, not an IP in any spelling


def check_url(base_url: str, allow_http: bool, token_role: str = "admin") -> None:
    """The admin token (or the `token_role` named) rides on every request: never in cleartext to a remote host.
    Plain http is fine for loopback, or, with the opt-in, for a single-label name such as
    Compose's http://broker:8000. Userinfo, backslashes and %-escapes are refused: urllib and
    urlsplit disagree about the host in `http://evil.com\\@127.0.0.1`, and the guard must see
    the host urllib connects to."""
    url = urllib.parse.urlsplit(base_url)
    if any(c in url.netloc for c in "@\\%"):
        raise ValueError(
            "refusing a broker URL with userinfo, a backslash or a %-escape in its host"
        )
    host = (url.hostname or "").lower()
    loopback = host == "localhost" or _is_loopback_ip(host)
    service = _SERVICE_NAME.fullmatch(host) is not None
    if url.scheme == "https" or (url.scheme == "http" and (loopback or (allow_http and service))):
        return
    raise ValueError(
        f"refusing to send the {token_role} token over {url.scheme}://{host} "
        "(use https, or set FLEET_ALLOW_HTTP=1 for a trusted private network)"
    )


def admin_env(env: dict[str, str]) -> tuple[str, str, bool]:
    """(admin token, broker URL, allow plain http) from an environment, checked: the one place every admin
    client (fleet-enqueue, fleet-results) validates them. ValueError messages never hold the token."""
    token = env.get("FLEET_ADMIN_TOKEN", "").strip()  # a secret store may add "\n"
    if not token:
        raise ValueError("missing FLEET_ADMIN_TOKEN")
    if not (token.isascii() and token.isprintable() and " " not in token):
        # Never echoed: it is a secret, and an HTTP header cannot carry these characters.
        raise ValueError("FLEET_ADMIN_TOKEN has spaces or control characters")
    base_url = env.get("FLEET_BROKER_URL", "http://127.0.0.1:8000")
    allow_http = env.get("FLEET_ALLOW_HTTP") == "1"  # the one place the opt-in is read
    check_url(base_url, allow_http)
    return token, base_url, allow_http


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A 3xx is an error, never followed: urllib would resend the Authorization header."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _open(req: urllib.request.Request, timeout: float):  # patched in tests
    return _opener.open(req, timeout=timeout)


def post_job(base_url: str, token: str, job: dict[str, str], allow_http: bool = False) -> int:
    check_url(base_url, allow_http)
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/jobs",
        data=json.dumps(job).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _open(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        status = Status(e.code)
        status.retry_after = parse_retry_after(e.headers.get("Retry-After", ""))
        return status
    except ValueError:
        # http.client's "Invalid header value b'Bearer <token>'" would put the token in a traceback.
        raise ValueError("the request could not be sent (invalid header or URL)") from None


def post_requeue(base_url: str, token: str, job_id: str, allow_http: bool = False) -> int:
    """POST /jobs/{id}/requeue (admin): the HTTP status. 200 requeued, 404 unknown job, 409 not
    dead (ADR 0039, Q161). The id is percent-encoded, so it can never change the path."""
    check_url(base_url, allow_http)
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/jobs/{urllib.parse.quote(job_id, safe='')}/requeue",
        headers={"Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with _open(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except ValueError:
        raise ValueError("the request could not be sent (invalid header or URL)") from None


def parse_retry_after(header: str) -> float | None:
    """Seconds from a Retry-After header, clamped to [0, BACKOFF_CAP]; None when absent,
    an HTTP-date (not parsed: plain backoff applies), or not finite ("inf" would crash sleep)."""
    try:
        v = float(header)
    except ValueError:
        return None
    return min(max(v, 0.0), BACKOFF_CAP) if math.isfinite(v) else None


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    from . import transfer  # here: transfer imports this module

    env = dict(os.environ) if env is None else env
    p = argparse.ArgumentParser(prog="fleet-enqueue", description="Add jobs to the broker.")
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--demo", type=int, metavar="N", help="add N demo jobs")
    what.add_argument(
        "--requeue",
        action="append",
        metavar="ID",
        help="put a dead job back in the queue with attempts 0 and no last error (admin; repeat "
        "the flag for more than one); 409 means the job is not dead",
    )
    what.add_argument(
        "--files",
        nargs="+",
        metavar="PATH",
        help="add one job per real input file, in the given order (shot = position, from 0); "
        "needs --model, --prompt-version and an inputs bucket; job ids come from the file's hash, "
        "never its name; a footage file over 200 MB is refused",
    )
    what.add_argument(
        "--manifest",
        type=Path,
        metavar="PATH",
        help="add one job per row of a scene's manifest.tsv (fleet-segment shots): scene = its folder, "
        "shot = its 1-based shot number; writes pass1-jobs.json beside it; needs --model, "
        "--prompt-version and an inputs bucket. Use this for chapter runs",
    )
    p.add_argument(
        "--job-type",
        default="pass1",
        help="with --manifest: pass1 (default: manifest.tsv, pass1-jobs.json) or another job type T "
        "(T.manifest.tsv with columns id, file, sha256; writes T-jobs.json) (ADR 0069)",
    )
    p.add_argument(
        "--scene",
        metavar="ID",
        help="with --files: the scene the files belong to, a counter id such as ch1-s007 "
        "(lowercase letters, digits, '-'; never a title)",
    )
    p.add_argument("--run", default=time.strftime("%Y%m%d-%H%M%S"), help="job id label")
    p.add_argument(
        "--prompt-version",
        help="must be one the workers' runner implements: echo-v1 (default for --demo) or smoke-v1; "
        "required with --files",
    )
    p.add_argument(
        "--model",
        help=f"model for the jobs (default {ECHO_MODEL} for echo-v1, else {DEMO_MODEL})",
    )
    p.add_argument(
        "--data-class",
        choices=DATA_CLASSES,
        # No default: a forgotten flag must not publish footage as "open" (fail closed). Required
        # with --demo and --files, checked below; --requeue adds no job and has no class.
        help="who may see the inputs (required with --demo and --files); the demo's made-up "
        "numbers are safe as open",
    )
    p.add_argument(
        "--upload-inputs",
        metavar="BUCKET",
        help="S3 mode: first put each demo input at inputs/<data class>/<sha256> in BUCKET "
        "(default: FLEET_INPUTS_BUCKET), with your own AWS credentials; existing objects are "
        "skipped; if an upload fails no job is registered",
    )
    p.add_argument(
        "--via-broker",
        action="store_true",
        help="with --manifest: upload through broker-signed PUT URLs with FLEET_ADMIN_TOKEN only, no AWS "
        "login or bucket name (ADR 0069); an input already there is kept (If-None-Match)",
    )
    p.add_argument(
        "--batch",
        metavar="NAME",
        help="label the jobs as one batch for fleet-progress (lowercase letters, digits, '-'; at "
        "most 63); --run still only prefixes the job ids",
    )
    args = p.parse_args(argv)
    if args.requeue is None and args.data_class is None:
        p.error("the following arguments are required: --data-class")
    prompt_version = args.prompt_version or DEMO_PROMPT_VERSION
    model = args.model or default_model(prompt_version)
    if args.batch is not None and not BATCH.fullmatch(args.batch):
        print(
            "fleet-enqueue: --batch is lowercase letters, digits and '-', up to 63", file=sys.stderr
        )
        return 2
    if args.scene is not None and not (args.files and SCENE.fullmatch(args.scene)):
        print(
            "fleet-enqueue: --scene goes with --files and is lowercase letters, digits and '-', "
            "up to 63 (a counter id such as ch1-s007, not a title)",
            file=sys.stderr,
        )
        return 2
    if args.files and not (args.model and args.prompt_version):
        print("fleet-enqueue: --files needs --model and --prompt-version", file=sys.stderr)
        return 2
    if args.manifest and not (args.model and args.prompt_version):
        print("fleet-enqueue: --manifest needs --model and --prompt-version", file=sys.stderr)
        return 2
    if args.job_type != "pass1" and not args.manifest:
        print("fleet-enqueue: --job-type goes with --manifest", file=sys.stderr)
        return 2
    if args.via_broker and not args.manifest:
        print("fleet-enqueue: --via-broker goes with --manifest", file=sys.stderr)
        return 2
    if args.via_broker and args.data_class == "derived":
        print(
            "fleet-enqueue: --via-broker takes open or footage (derived stays on the maintainer's backends)",
            file=sys.stderr,
        )
        return 2
    if args.via_broker and args.upload_inputs:
        print(
            "fleet-enqueue: --via-broker and --upload-inputs are two ways to upload: pick one",
            file=sys.stderr,
        )
        return 2

    try:
        token, base_url, allow_http = admin_env(env)
    except ValueError as e:  # messages here never contain the token
        print(f"fleet-enqueue: {e}", file=sys.stderr)
        return 2
    try:
        if args.requeue:
            statuses = [post_requeue(base_url, token, i, allow_http) for i in args.requeue]
            for job_id, status in zip(args.requeue, statuses, strict=True):
                if status != 200:
                    print(
                        f"fleet-enqueue: requeue {job_id}: HTTP {status}"
                        + (
                            " (no such job)"
                            if status == 404
                            else " (not dead)"
                            if status == 409
                            else ""
                        ),
                        file=sys.stderr,
                    )
            ok = statuses.count(200)
            print(f"fleet-enqueue: {ok}/{len(statuses)} requeued")
            return 0 if ok == len(statuses) else 1
        bucket = args.upload_inputs or env.get("FLEET_INPUTS_BUCKET", "").strip()
        if args.manifest:
            layout = layout_for(args.job_type)
            scene = args.manifest.parent.name
            if not SCENE.fullmatch(scene):
                raise ValueError(
                    "the manifest's folder must be a scene id such as ch1-s007 "
                    "(lowercase letters, digits, '-')"
                )
            items = layout.read(args.manifest)
            check_clips(items, args.data_class, MAX_FOOTAGE_BYTES)
            record_path = args.manifest.parent / layout.record
            old_record = read_job_record(record_path)  # refuse a broken record before any upload
            if not bucket and not args.via_broker:
                raise ValueError(
                    "--manifest needs an inputs bucket (--upload-inputs or FLEET_INPUTS_BUCKET) "
                    "or --via-broker"
                )
            jobs, entries = layout_jobs(
                items,
                layout,
                scene,
                model,
                prompt_version,
                data_class=args.data_class,
                batch=args.batch,
            )
            clips = list(
                {
                    it.sha256: InputFile(it.path, it.sha256, it.key.get("shot", n))
                    for n, it in enumerate(items)
                }.values()
            )
            if args.via_broker:
                uploaded, already = transfer.upload_via_broker(
                    base_url, token, args.data_class, clips, allow_http
                )
                print(f"fleet-enqueue: {uploaded} uploaded, {already} already there", flush=True)
            else:
                uploaded = upload_files(_s3_client(), bucket, clips, args.data_class)
                print(f"fleet-enqueue: {uploaded} clips uploaded")
        elif args.files:
            # Every file is checked and hashed before anything is uploaded or registered.
            files = read_files(args.files, args.data_class)
            if files.duplicates:
                print(
                    f"fleet-enqueue: {files.duplicates} duplicate file(s) left out (same content)"
                )
            if not bucket:
                raise ValueError(
                    "--files needs an inputs bucket (--upload-inputs or FLEET_INPUTS_BUCKET)"
                )
            jobs = file_jobs(
                files,
                model,
                prompt_version,
                data_class=args.data_class,
                batch=args.batch,
                scene=args.scene,
            )
            uploaded = upload_files(_s3_client(), bucket, files, args.data_class)
            print(f"fleet-enqueue: {uploaded} files uploaded")
        else:
            jobs = demo_jobs(
                args.demo,
                args.run,
                model,
                prompt_version,
                data_class=args.data_class,
                batch=args.batch,
            )
            if (
                bucket
            ):  # before registering: a job whose input is missing would only fail with a 404
                uploaded = upload_inputs(_s3_client(), bucket, args.demo, args.data_class)
                print(
                    f"fleet-enqueue: {uploaded}/{args.demo} inputs uploaded, the rest already there"
                )
        statuses = [post_job_with_retries(base_url, token, job, allow_http) for job in jobs]
        if args.manifest:
            accepted = {j["job_id"] for j, s in zip(jobs, statuses, strict=True) if s == 201}
            kept = [e for e in entries if e["job_id"] in accepted]
            write_job_record(record_path, scene, merge_job_record(old_record, kept))
            print(f"fleet-enqueue: {len(kept)}/{len(entries)} rows recorded in {layout.record}")
    except (UploadFailed, transfer.TransferError) as e:
        print(f"fleet-enqueue: upload failed, no job registered: {e}", file=sys.stderr)
        return 1
    except ValueError as e:  # messages here never contain the token
        print(f"fleet-enqueue: {e}", file=sys.stderr)
        return 2
    added = statuses.count(201)
    label = "" if (args.files or args.manifest) else f" (run {args.run})"
    print(f"fleet-enqueue: {added}/{len(statuses)} jobs added{label}")
    if added != len(statuses):
        print(f"fleet-enqueue: unexpected statuses {sorted(set(statuses))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
