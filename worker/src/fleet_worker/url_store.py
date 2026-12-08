"""A ResultStore for one lease whose objects live in S3, reached by presigned URLs (ADR 0025).

The worker holds no cloud credentials: the broker signs a GET for the input (and context) in the
lease, and a PUT for the result on request (/upload-url). This module uses them with plain HTTPS.

  fetch_inputs()  download, hash while streaming, and compare with the job's input_sha256 (and
                  context_sha256). Bytes that differ are never run: the broker's bucket is not
                  trusted blindly, the job's content address is.
  put(key, data)  ask the broker for a PUT URL signed for these bytes' SHA-256 and length, send
                  the bytes with the headers it returns. If a result is already stored, the
                  broker says so instead and nothing is sent: the first valid result wins.

Every URL must be https and point at exactly FLEET_RESULTS_HOST, the bucket's own host, configured
on the worker and never taken from the broker. A compromised or spoofed broker could otherwise send
the worker to an internal address (the cloud metadata server, a router) with a "presigned URL".
Nothing loosens this, FLEET_ALLOW_HTTP included.

The HTTP client given here must NOT carry the broker's bearer token: presigned URLs are for S3,
and the token must never leave for another host (cli.build makes a separate client).
"""

import contextlib
import hashlib
import logging
import random
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from . import telemetry
from .loop import (
    InputMismatch,
    InputMissing,
    InvalidInput,
    JobFailed,
    TransientError,
    UploadRefused,
    retry_transient,
)
from .protocol import Lease, UploadTarget

log = logging.getLogger(__name__)


# The most an input download may be: the broker's MAX_FOOTAGE_BYTES (it refuses bigger footage at
# enqueue). A bucket object that is bigger was not put there by the maintainer's tools.
MAX_INPUT_BYTES = 200 * 1024 * 1024

# A render chunk's context is a few hundred bytes of JSON; anything near this is not one (ADR 0094).
MAX_CONTEXT_BYTES = 64 * 1024


class InputGone(InputMissing):
    """The input's key does not exist (HTTP 404), as opposed to a URL that no longer works (403)."""


class InputTooLarge(InvalidInput):
    """The input is bigger than MAX_INPUT_BYTES."""


class UploadBroker(Protocol):
    def upload_url(
        self, lease: Lease, result_key: str, sha256: str, size: int
    ) -> UploadTarget | None:
        """A PUT target, or None when the broker found a result already stored."""


def check_url(url: str, results_host: str) -> None:
    """Refuse anything but https to exactly `results_host` on the default port, without
    credentials in the URL. Raises ValueError (a misconfiguration or an attack, not a retry)."""
    if not results_host:
        raise ValueError("refusing a presigned URL: FLEET_RESULTS_HOST is not set")
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = -1
    if (
        parts.scheme != "https"
        or (parts.hostname or "") != results_host.lower()  # hostname is already lower-cased
        or port not in (None, 443)
        or parts.username is not None
        or parts.password is not None
    ):
        # The URL itself is a credential: say what was wrong, never what it was.
        raise ValueError(
            "refusing a presigned URL that is not https to the configured bucket host "
            "(FLEET_RESULTS_HOST)"
        )


def _unusable(r: httpx.Response, what: str) -> None:
    if r.status_code >= 500 or r.status_code in (409, 429):
        raise TransientError(f"{what}: HTTP {r.status_code}")


class UrlStore:
    def __init__(
        self,
        broker: UploadBroker,
        lease: Lease,
        http: httpx.Client,
        results_host: str,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
        metrics: telemetry.Metrics | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.metrics = metrics or telemetry.Metrics()
        self._clock = clock
        self.broker = broker
        self.lease = lease
        self.http = http
        self.results_host = results_host.strip().lower()
        self._sleep, self._rng = sleep, rng

    def _download_and_hash(
        self,
        url: str,
        what: str,
        dest: Path | None = None,
        max_bytes: int | None = None,
        keep: list[bytes] | None = None,
    ) -> str:
        """Stream the object and return its SHA-256; with `dest`, also write it there (restarted
        from empty on every attempt); with `keep`, also collect its bytes there (emptied first, for the
        same reason). With `max_bytes`, stop at the first byte over it."""
        check_url(url, self.results_host)
        if keep is not None:
            keep.clear()
        digest = hashlib.sha256()
        started = self._clock()
        total = 0
        try:
            with self.http.stream("GET", url) as r, contextlib.ExitStack() as files:
                _unusable(r, what)
                if r.status_code != 200:
                    # 404 (the role may list the bucket, so a missing key is a real 404) or 403
                    # (an expired URL): not something a retry fixes
                    gone = InputGone if r.status_code == 404 else InputMissing
                    raise gone(
                        f"{self.lease.job.job_id}: {what} not available (HTTP {r.status_code})"
                    )
                out = files.enter_context(dest.open("wb")) if dest is not None else None
                for chunk in r.iter_bytes():
                    total += len(chunk)
                    if max_bytes is not None and total > max_bytes:
                        raise InputTooLarge(f"{self.lease.job.job_id}: {what} is over the cap")
                    digest.update(chunk)
                    if keep is not None:
                        keep.append(chunk)
                    if out is not None:
                        out.write(chunk)
        except httpx.TransportError as e:
            # The type only: an httpx error can quote the URL, which is a credential.
            raise TransientError(f"{what}: {type(e).__name__}") from None
        self.metrics.transfer(self._clock() - started, "download")  # successes only
        return digest.hexdigest()

    def fetch_input_to(self, dest: Path) -> None:
        """Download the job's input into `dest` and check its hash, for a runner that needs the
        bytes as a file (it owns `dest` and deletes it). Raises InputMismatch / InputMissing."""
        job, url = self.lease.job, self.lease.input_url
        if url is None:
            raise InputMissing(f"{job.job_id}: the lease has no input URL")
        try:
            got = retry_transient(
                lambda: self._download_and_hash(url, "input", dest, MAX_INPUT_BYTES),
                self._sleep,
                self._rng,
            )
        except InputGone:
            # Expired footage (the bucket drops it after 14 days): no retry can bring it back, so
            # say so now instead of leaving the lease to expire three times.
            raise JobFailed("bad_input", "input gone (HTTP 404)", retryable=False) from None
        except InputTooLarge:
            raise JobFailed("bad_input", "input over the size cap", retryable=False) from None
        if got != job.input_sha256:
            raise InputMismatch(
                f"{job.job_id}: the downloaded input does not hash to the job's input_sha256"
            )

    def fetch_context(self) -> bytes:
        """Download the job's context, check its hash and return it, for a runner that fetches its own input
        and also needs the context (a render chunk, ADR 0094). Raises InputMissing / InputMismatch, or JobFailed
        bad_input for a context that is gone or over MAX_CONTEXT_BYTES."""
        job, url = self.lease.job, self.lease.context_url
        if job.context_sha256 is None or url is None:
            raise InputMissing(f"{job.job_id}: the job has no context to fetch")
        held: list[bytes] = []
        try:
            got = retry_transient(
                lambda: self._download_and_hash(url, "context", None, MAX_CONTEXT_BYTES, held),
                self._sleep,
                self._rng,
            )
        except InputGone:
            raise JobFailed("bad_input", "context gone (HTTP 404)", retryable=False) from None
        except InputTooLarge:
            raise JobFailed("bad_input", "context over the size cap", retryable=False) from None
        if got != job.context_sha256:
            raise InputMismatch(
                f"{job.job_id}: the downloaded context does not hash to the job's context_sha256"
            )
        return b"".join(held)

    def fetch_inputs(self) -> None:
        job = self.lease.job
        expected = [("input", self.lease.input_url, job.input_sha256)]
        if job.context_sha256 is not None:
            expected.append(("context", self.lease.context_url, job.context_sha256))
        for what, url, sha256 in expected:
            if url is None:
                raise InputMissing(f"{job.job_id}: the job has a {what} but the lease has no URL")
            # Retried here, not by the Worker: this runs inside its heartbeat thread, which keeps
            # the lease alive through the waits.
            got = retry_transient(
                lambda url=url, what=what: self._download_and_hash(url, what),
                self._sleep,
                self._rng,
            )
            if got != sha256:
                raise InputMismatch(
                    f"{job.job_id}: the downloaded {what} does not hash to the job's {what}_sha256"
                )

    def exists(self, key: str) -> bool:
        # No presigned GET for results, so a stored result cannot be seen from here. put() asks
        # the broker, which can: run again, and the broker adopts what is already stored.
        return False

    def _target(self, key: str, sha256: str, size: int) -> UploadTarget | None:
        target = self.broker.upload_url(self.lease, key, sha256, size)
        if target is not None:
            check_url(target.url, self.results_host)
        return target

    def put(self, key: str, data: bytes) -> None:
        sha256 = hashlib.sha256(data).hexdigest()
        target = self._target(key, sha256, len(data))
        if target is None:
            # A result is already stored (an earlier attempt). The first valid one wins: results
            # are content-addressed, so it is as good as ours, and /complete verifies it.
            log.info("result already stored", extra={"job_id": self.lease.job.job_id})
            return
        started = self._clock()
        try:
            r = self.http.put(target.url, content=data, headers=target.headers)
        except httpx.TransportError as e:
            raise TransientError(f"result upload: {type(e).__name__}") from None
        if r.is_success:
            self.metrics.transfer(self._clock() - started, "upload")
        if r.status_code == 412:
            # If-None-Match: * and the object appeared since the broker looked. Ask again: it
            # adopts the stored object, or says it cannot (no checksum, over the cap).
            if self._target(key, sha256, len(data)) is None:
                return
            raise UploadRefused(
                f"{self.lease.job.job_id}: a result is stored that the broker will not accept"
            )
        _unusable(r, "result upload")
        if not r.is_success:
            raise UploadRefused(
                f"{self.lease.job.job_id}: S3 refused the result upload (HTTP {r.status_code})"
            )
