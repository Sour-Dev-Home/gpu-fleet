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

DEMO_MODEL = "qwen3:8b"
# echo-v1: matches Compose's default runner (echo), so the default demo just works.
DEMO_PROMPT_VERSION = "echo-v1"
# The echo runner declares this placeholder model; jobs for it must name it (ADR 0015).
ECHO_MODEL = "echo"
DATA_CLASSES = ("footage", "derived", "open")
BATCH = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")  # the broker's rule for a batch label (ADR 0038)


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
        try:
            client.head_object(Bucket=bucket, Key=key)
            continue
        except Exception as e:  # noqa: BLE001
            # Only "not found" means "upload it": a 403 says nothing about whether it exists.
            if _s3_error(e)[1] not in _MISSING:
                raise UploadFailed(_failure("HEAD", i, e)) from None
        try:
            client.put_object(Bucket=bucket, Key=key, Body=body)
        except Exception as e:  # noqa: BLE001
            raise UploadFailed(_failure("PUT", i, e)) from None
        uploaded += 1
    return uploaded


_MISSING = ("404", "NoSuchKey", "NotFound")


def _s3_error(e: Exception) -> tuple[str, str]:
    """(HTTP status, error code) of a botocore ClientError, empty strings otherwise."""
    response = getattr(e, "response", None) or {}
    status = str(response.get("ResponseMetadata", {}).get("HTTPStatusCode", ""))
    return status, str(response.get("Error", {}).get("Code", ""))


def _failure(step: str, i: int, e: Exception) -> str:
    """The failing step and the S3 error code; never the exception text (it may hold credentials)."""
    status, code = _s3_error(e)
    what = " ".join(dict.fromkeys(p for p in (status, code) if p)) or type(e).__name__
    hint = ""
    if status == "403" or code in ("AccessDenied", "403"):
        hint = " (is your principal in the bucket's data-plane allow list?)"
    return f"{step} input {i}: {what}{hint}"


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
    p.add_argument("--demo", type=int, required=True, metavar="N", help="add N demo jobs")
    p.add_argument("--run", default=time.strftime("%Y%m%d-%H%M%S"), help="job id label")
    p.add_argument(
        "--prompt-version",
        default=DEMO_PROMPT_VERSION,
        help="must be one the workers' runner implements: echo-v1 (default) or smoke-v1",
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
    model = args.model or default_model(args.prompt_version)
    if args.batch is not None and not BATCH.fullmatch(args.batch):
        print(
            "fleet-enqueue: --batch is lowercase letters, digits and '-', up to 63", file=sys.stderr
        )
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
        if bucket:  # before registering: a job whose input is missing would only fail with a 404
            uploaded = upload_inputs(_s3_client(), bucket, args.demo, args.data_class)
            print(f"fleet-enqueue: {uploaded}/{args.demo} inputs uploaded, the rest already there")
        statuses = [
            post_job_with_retries(base_url, token, job, allow_http)
            for job in demo_jobs(
                args.demo,
                args.run,
                model,
                args.prompt_version,
                data_class=args.data_class,
                batch=args.batch,
            )
        ]
    except UploadFailed as e:
        print(f"fleet-enqueue: upload failed, no job registered: {e}", file=sys.stderr)
        return 1
    except ValueError as e:  # messages here never contain the token
        print(f"fleet-enqueue: {e}", file=sys.stderr)
        return 2
    added = statuses.count(201)
    print(f"fleet-enqueue: {added}/{len(statuses)} jobs added (run {args.run})")
    if added != len(statuses):
        print(f"fleet-enqueue: unexpected statuses {sorted(set(statuses))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
