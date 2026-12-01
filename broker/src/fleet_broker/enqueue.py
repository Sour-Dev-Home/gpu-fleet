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
  the same input key as a demo input, and its job id is <batch>-<first 16 hex of its SHA-256>: ids are
  listed by the progress view, so they never carry a file name. A footage file over 200 MB is refused.
  Without --batch the id prefix is "file". The same file twice in one list is one job (same id).

S3 mode: --upload-inputs BUCKET (or FLEET_INPUTS_BUCKET) first puts each demo input at
inputs/<data class>/<sha256> with boto3 and the caller's own AWS credentials (HEAD first: an
existing object is skipped). If any upload fails, no job is registered. Without it the
HTTP path stays standard library only.

Demo inputs are numbered, so input i always hashes the same: a second run under a new label
gets new jobs whose Results already exist, and workers complete them as "cached".
Standard library only, so the broker image needs no HTTP client for it.
"""

import argparse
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

DEMO_MODEL = "qwen3:8b"
# echo-v1: matches Compose's default runner (echo), so the default demo just works.
DEMO_PROMPT_VERSION = "echo-v1"
# The echo runner declares this placeholder model; jobs for it must name it (ADR 0015).
ECHO_MODEL = "echo"
DATA_CLASSES = ("footage", "derived", "open")
BATCH = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")  # the broker's rule for a batch label (ADR 0038)
SCENE = BATCH  # and for a scene id (ADR 0039)
MAX_FOOTAGE_BYTES = 200 * 1024 * 1024  # --files refuses a larger footage file (ADR 0039)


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


def _upload_one(client, bucket: str, key: str, i: int, what: str, body: bytes | Path) -> int:
    """Put one object unless it exists (HEAD first): 1 if uploaded, 0 if it was already there.
    `body` is bytes, or a file path streamed by the client. Raises UploadFailed on any other error."""
    try:
        client.head_object(Bucket=bucket, Key=key)
        return 0
    except Exception as e:  # noqa: BLE001
        # Only "not found" means "upload it": a 403 says nothing about whether it exists.
        if _s3_error(e)[1] not in _MISSING:
            raise UploadFailed(_failure("HEAD", what, i, e)) from None
    try:
        if isinstance(body, Path):
            with body.open("rb") as handle:
                client.put_object(Bucket=bucket, Key=key, Body=handle)
        else:
            client.put_object(Bucket=bucket, Key=key, Body=body)
    except Exception as e:  # noqa: BLE001
        raise UploadFailed(_failure("PUT", what, i, e)) from None
    return 1


@dataclass(frozen=True)
class InputFile:
    path: Path
    sha256: str  # of the file's bytes: the input key and the job id come from this, never the name
    position: int  # 0-based place in the --files list: the job's shot


def read_files(paths: list[str], data_class: str) -> list[InputFile]:
    """Hash each file, in the given order. ValueError (a message without file content) for a path
    that is not a file, and for a footage file over MAX_FOOTAGE_BYTES (a clip is seconds long: a
    larger file is the wrong one, such as a whole episode). Nothing is uploaded or registered by this."""
    files = []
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
        files.append(InputFile(path, digest.hexdigest(), i))
    return files


def file_jobs(
    files: list[InputFile],
    model: str,
    prompt_version: str,
    *,
    data_class: str,
    batch: str | None = None,
    scene: str | None = None,
) -> list[dict[str, str | int]]:
    """One job per file. The id is `<batch>-<first 16 hex of the input hash>`: ids are listed by the
    progress view, so they carry no content, and never a file name (ADR 0038). `shot` is the file's
    position in the list."""
    return [
        {
            "job_id": f"{batch or 'file'}-{f.sha256[:16]}",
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


def upload_files(client, bucket: str, files: list[InputFile], data_class: str) -> int:
    """Like upload_inputs, for real files: each at s3.input_key(data_class, its hash), skipping
    objects that exist. Returns how many were uploaded; UploadFailed on any other error."""
    from . import s3

    return sum(
        _upload_one(client, bucket, s3.input_key(data_class, f.sha256), f.position, "file", f.path)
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


def parse_retry_after(header: str) -> float | None:
    """Seconds from a Retry-After header, clamped to [0, BACKOFF_CAP]; None when absent,
    an HTTP-date (not parsed: plain backoff applies), or not finite ("inf" would crash sleep)."""
    try:
        v = float(header)
    except ValueError:
        return None
    return min(max(v, 0.0), BACKOFF_CAP) if math.isfinite(v) else None


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    p = argparse.ArgumentParser(prog="fleet-enqueue", description="Add jobs to the broker.")
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--demo", type=int, metavar="N", help="add N demo jobs")
    what.add_argument(
        "--files",
        nargs="+",
        metavar="PATH",
        help="add one job per real input file, in the given order (shot = position, from 0); "
        "needs --model, --prompt-version and an inputs bucket; job ids come from the file's hash, "
        "never its name; a footage file over 200 MB is refused",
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
        required=True,  # no default: a forgotten flag must not publish footage as "open" (fail closed)
        help="who may see the inputs (required); the demo's made-up numbers are safe as open",
    )
    p.add_argument(
        "--upload-inputs",
        metavar="BUCKET",
        help="S3 mode: first put each demo input at inputs/<data class>/<sha256> in BUCKET "
        "(default: FLEET_INPUTS_BUCKET), with your own AWS credentials; existing objects are "
        "skipped; if an upload fails no job is registered",
    )
    p.add_argument(
        "--batch",
        metavar="NAME",
        help="label the jobs as one batch for fleet-progress (lowercase letters, digits, '-'; at "
        "most 63); --run still only prefixes the job ids",
    )
    args = p.parse_args(argv)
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

    token = env.get("FLEET_ADMIN_TOKEN", "").strip()  # a secret store may add "\n"
    if not token:
        print("fleet-enqueue: missing FLEET_ADMIN_TOKEN", file=sys.stderr)
        return 2
    if not (token.isascii() and token.isprintable() and " " not in token):
        # Never echoed: it is a secret, and an HTTP header cannot carry these characters.
        print("fleet-enqueue: FLEET_ADMIN_TOKEN has spaces or control characters", file=sys.stderr)
        return 2
    base_url = env.get("FLEET_BROKER_URL", "http://127.0.0.1:8000")
    allow_http = env.get("FLEET_ALLOW_HTTP") == "1"  # the one place the opt-in is read
    try:
        check_url(base_url, allow_http)
        bucket = args.upload_inputs or env.get("FLEET_INPUTS_BUCKET", "").strip()
        if args.files:
            # Every file is checked and hashed before anything is uploaded or registered.
            files = read_files(args.files, args.data_class)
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
            print(f"fleet-enqueue: {uploaded}/{len(files)} files uploaded, the rest already there")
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
    except UploadFailed as e:
        print(f"fleet-enqueue: upload failed, no job registered: {e}", file=sys.stderr)
        return 1
    except ValueError as e:  # messages here never contain the token
        print(f"fleet-enqueue: {e}", file=sys.stderr)
        return 2
    added = statuses.count(201)
    label = "" if args.files else f" (run {args.run})"
    print(f"fleet-enqueue: {added}/{len(statuses)} jobs added{label}")
    if added != len(statuses):
        print(f"fleet-enqueue: unexpected statuses {sorted(set(statuses))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
