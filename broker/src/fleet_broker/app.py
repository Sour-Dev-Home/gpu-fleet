"""The broker's HTTP API: lease, heartbeat, complete (workers) and add or cancel jobs (admin).

Status codes carry the store's answers (ADR 0007):
- 200 with a body: done.
- 204 from /lease: no work right now (normal; the worker backs off).
- 409 from /heartbeat, /complete or /fail: the caller no longer owns this job (stale token).
- 401: missing or wrong bearer token. 413: request body too large. 422: malformed fields.

Two tokens (ADR 0011): workers can only lease, heartbeat and complete; only the admin token
can add jobs. Both come from the fleet vault, never from a file:
  ./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN,FLEET_ADMIN_TOKEN,FLEET_DATABASE_URL -- \
      uv run --directory broker uvicorn fleet_broker.app:app
(or the image, with Compose: see compose.yaml).
The job store is PostgreSQL (ADR 0020): FLEET_DATABASE_URL is required and holds the password,
so it is never logged. Set FLEET_DOCS=1 to serve /docs locally.
"""

import hmac
import logging
import os
import re
import time
from collections.abc import Callable, Collection, Sequence
from contextlib import asynccontextmanager
from typing import Annotated, Literal, get_args

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import jsonlog, s3, telemetry
from .auth import bearer_matches
from .bodylimit import BodyLimit
from .claimability import Claimability
from .limits import FOOTAGE_REFRESH_DAYS, MAX_FOOTAGE_BYTES, MAX_TRANSFER_ITEMS
from .oidc import OidcVerifier
from .ratelimit import PerTokenBuckets, TokenBucket, retry_after
from .registry import (
    SCALER,
    VIEWER,
    WORKER,
    Registry,
    WorkerToken,
    digest_of,
    legacy_entries,
    parse_registry,
)
from .release import WorkerRelease, worker_release_from_env
from .s3 import ResultBucket
from .store import (
    POOL_TIMEOUT,
    JobStore,
    ResultKeyMismatch,
    is_unavailable,
    make_pool,
    result_key_for,
)
from .telemetry import Metrics

log = logging.getLogger("fleet_broker")

MIN_TOKEN_LENGTH = 32  # e.g. secrets.token_urlsafe(32) gives 43 characters
FLUSH_TIMEOUT_MS = (
    10_000  # POST /telemetry/flush: all providers together; Cloud Run's limit is 30 s
)
MAX_BODY_BYTES = 16 * 1024  # every request here is a few hundred bytes of JSON

Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
# Covers Ollama tags ("llama3.1:8b-instruct-q4_K_M"), registry paths and digest pins ("m@sha256:...")
NAME = r"^[A-Za-z0-9._:/+@-]+$"
Name = Annotated[str, Field(min_length=1, max_length=200, pattern=NAME)]
Token = Annotated[str, Field(min_length=1, max_length=128)]
BATCH = r"^[a-z0-9][a-z0-9-]{0,62}$"  # a label, in a URL path and on a command line (ADR 0038)
Batch = Annotated[str, Field(pattern=BATCH)]
# A counter id such as "ch1-s007", never a title; same rule as a batch (ADR 0039, GLOSSARY "Scene")
Scene = Annotated[str, Field(pattern=BATCH)]
Shot = Annotated[int, Field(ge=0, le=9999, strict=True)]  # an int, not "3" or true
FailReason = Literal[
    "bad_output", "bad_input", "model_error", "oom", "timeout", "blocked_by_predecessor"
]
MAX_AFTER = 10  # ADR 0130: jobs one job may come after
RELEASE_DELAY_SECONDS = 60.0  # ADR 0130: a released job is not offered again for this long
# Printable ASCII only (space to tilde), at most 200 characters, may be empty
FailDetail = Annotated[str, Field(max_length=200, pattern=r"^[ -~]*$")]


DataClass = Literal["footage", "derived", "open"]  # GLOSSARY.md "Data class"
DATA_CLASSES = frozenset(get_args(DataClass))
MAX_LIST = 32  # capabilities and models a worker may declare in one lease request


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unknown fields are an error, not ignored


class NewJob(Strict):
    job_id: Name
    input_sha256: Sha256Hex
    model: Name
    prompt_version: Name
    context_sha256: Sha256Hex | None = None  # pass 2: hash of the story context (ADR 0012)
    data_class: DataClass  # required: who may see this input (ADR 0015)
    batch: Batch | None = None  # optional label for the progress view (ADR 0038)
    scene: Scene | None = None  # optional ordering metadata, any data class (ADR 0039)
    shot: Shot | None = None
    # ADR 0117 (agent jobs): all optional; a job without them is matched exactly as before
    transport: Literal["tailnet"] | None = (
        None  # the input and result move over the tailnet, never the bucket
    )
    requires: Annotated[list[Name], Field(max_length=MAX_LIST)] | None = None
    pinned_to: Name | None = None  # a registry token name: only that worker may lease it
    serial_group: Name | None = None
    # ADR 0130: leased only once every one of these jobs is done. 1 to MAX_AFTER existing ids, checked in add_job.
    after: Annotated[list[Name], Field(min_length=1, max_length=MAX_AFTER)] | None = None

    @model_validator(mode="after")
    def _after_makes_sense(self) -> "NewJob":
        if self.after is not None:
            if len(set(self.after)) != len(self.after):
                raise ValueError("after lists a job twice")
            if self.job_id in self.after:
                raise ValueError("a job cannot come after itself")
        return self

    @model_validator(mode="after")
    def _requires_make_sense(self) -> "NewJob":
        # Each name already has the Name shape and the list at most MAX_LIST items (above). Here: a repeated
        # name is a typo, and a tailnet job (an agent with a checkout and a shell) with no requirement could be
        # leased by any worker, so it must name the profile it needs: a `profile:` item (ADR 0117, 0127). This is a
        # routing guard, not a security boundary: a worker declares what it holds itself.
        if self.requires is not None and len(set(self.requires)) != len(self.requires):
            raise ValueError("requires lists a name twice")
        if self.transport == "tailnet" and not any(
            PROFILE_ITEM.fullmatch(r) for r in self.requires or []
        ):
            raise ValueError("a tailnet job needs a profile: item in requires")
        return self


class LeaseIn(Strict):
    """What the worker can run. Its clearance is NOT here: the broker's config sets that."""

    capabilities: Annotated[list[Name], Field(min_length=1, max_length=MAX_LIST)]
    models: Annotated[list[Name], Field(min_length=1, max_length=MAX_LIST)]
    # The requirement names this worker meets (ADR 0117): project profiles, local builds. Optional, so an older
    # worker's request is unchanged.
    holds: Annotated[list[Name], Field(default_factory=list, max_length=MAX_LIST)]


class LeaseOut(BaseModel):
    job_id: str
    input_sha256: str
    model: str
    prompt_version: str
    context_sha256: str | None
    lease_token: str
    # a duration, never a deadline: workers time it on their own clock
    ttl_seconds: float
    attempts: int


class S3LeaseOut(LeaseOut):
    """The lease in S3 mode (ADR 0025): the same fields plus presigned download URLs. A separate
    model, so a local-mode lease has exactly the old fields and no nulls for the new ones."""

    input_url: str
    context_url: str | None = None


class LeaseRef(Strict):
    job_id: Name
    lease_token: Token


class UploadIn(LeaseRef):
    result_key: Sha256Hex  # only checked against the job's own key, never used to build a URL
    sha256: Sha256Hex  # of the result bytes (hex); S3 refuses a PUT whose bytes hash differently
    size: Annotated[int, Field(ge=1, le=2**53)]  # over the cap is a clean 413, not a schema 422


class UploadOut(BaseModel):
    url: str
    headers: dict[str, str]
    expires_in: int


class HeartbeatOut(BaseModel):
    ttl_seconds: float


class Completion(LeaseRef):
    result_key: Sha256Hex
    # ADR 0117: a tailnet job's result never reaches the bucket, so the worker declares it here.
    sha256: Sha256Hex | None = None
    size: Annotated[int, Field(ge=1, le=2**53)] | None = None


class FailIn(LeaseRef):
    reason: FailReason
    detail: FailDetail
    retryable: bool


class TransferItem(Strict):
    """One input to upload (ADR 0069). Loose types, checked in the route: a bad value is a 400 naming the
    item's index; a body of the wrong shape is FastAPI's 422."""

    sha256: str
    size: Annotated[int, Field(strict=True)]


class UploadUrlsIn(Strict):
    data_class: str
    items: list[TransferItem]


class DownloadUrlsIn(Strict):
    job_ids: list[str]
    sign: Annotated[bool, Field(strict=True)] = True


SIGNABLE = s3.SIGNABLE  # open and footage; never derived (ADR 0043, 0069)
_SHA256 = re.compile(r"[0-9a-f]{64}")
# A `profile:<name>` requires item. The name part is a copy of `_NAME` in worker/src/fleet_worker/agent/profile.py
# (the broker does not import the worker): a name that cannot match it is a job no worker could ever lease.
PROFILE_ITEM = re.compile(r"profile:[a-z0-9][a-z0-9-]{0,39}")
_JOB_ID = re.compile(NAME)  # the same job-id rule as the path routes; length is checked beside it


def _bearer_checker(
    tokens: Collection[str],
    role: str,
    bucket: TokenBucket | None = None,
    on_limited: Callable[[], None] = lambda: None,
) -> Callable[..., None]:
    def check(authorization: Annotated[str, Header()] = "") -> None:
        if not bearer_matches(authorization, tokens):
            raise HTTPException(status_code=401, detail=f"bad or missing {role} token")
        # After authentication, so strangers can't use up the workers' allowance.
        wait = bucket.take() if bucket else 0.0
        if wait:
            on_limited()
            raise HTTPException(
                status_code=429, detail="rate limited", headers={"Retry-After": retry_after(wait)}
            )

    return check


def _worker_checker(
    registry: Registry,
    buckets: PerTokenBuckets,
    on_limited: Callable[[str], None],
    role: str = WORKER,
) -> Callable[..., None]:
    """Identify the registry token (ADR 0029) and leave its entry on the request: the route reads the
    clearance from there, not from any global. 401 for no match, an unknown name never leaks.

    `role`: a scaler token is refused on the worker routes and a worker token on GET /queue, with
    the same 401 as an unknown token (Q116)."""

    def check(request: Request, authorization: Annotated[str, Header()] = "") -> None:
        entry = registry.identify(authorization)
        if entry is None or entry.role != role:
            raise HTTPException(status_code=401, detail=f"bad or missing {role} token")
        request.state.worker = entry
        telemetry.tag_span(entry.name)
        # After authentication, so strangers can't use up the workers' allowance.
        wait = buckets.take(entry.name)
        if wait:
            on_limited(entry.name)
            log.warning("rate limited", extra={"token": entry.name})
            raise HTTPException(
                status_code=429, detail="rate limited", headers={"Retry-After": retry_after(wait)}
            )

    return check


def _flush_checker(
    admin_tokens: Collection[str], verify: Callable[[str], bool] | None
) -> Callable[..., None]:
    """POST /telemetry/flush: the admin bearer token, OR a Google-signed ID token that `verify`
    accepts (Cloud Scheduler's, ADR 0027). Nothing from the header is ever logged or echoed."""

    def check(authorization: Annotated[str, Header()] = "") -> None:
        if bearer_matches(authorization, admin_tokens):
            return
        scheme, _, token = authorization.partition(" ")
        if verify is not None and scheme == "Bearer" and token and verify(token):
            return
        raise HTTPException(status_code=401, detail="bad or missing admin or scheduler token")

    return check


def _token_sets(
    worker_token: str, admin_token: str, previous_worker: str, previous_admin: str
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The tokens each role accepts: the current one, plus the previous one during a rotation
    (docs/secrets.md). Every token gets the same checks, and no token may serve both roles."""
    workers = tuple(t for t in (worker_token, previous_worker) if t)
    admins = tuple(t for t in (admin_token, previous_admin) if t)
    for role, tokens in (("worker", workers), ("admin", admins)):
        for token in tokens:
            if not token.isascii():  # headers arrive latin-1 decoded: keep tokens plain ASCII
                raise ValueError(f"{role} token must be ASCII")
            if len(token) < MIN_TOKEN_LENGTH:
                raise ValueError(f"{role} token must be at least {MIN_TOKEN_LENGTH} characters")
    if any(hmac.compare_digest(w.encode(), a.encode()) for w in workers for a in admins):
        raise ValueError("worker and admin tokens must differ")
    return workers, admins


def create_app(
    database: str | ConnectionPool,
    worker_token: str,
    admin_token: str,
    clearance: Collection[str],
    ttl_seconds: float = 60.0,
    max_attempts: int = 3,
    clock: Callable[[], float] = time.time,
    docs: bool = False,
    pool_timeout: float = POOL_TIMEOUT,
    metrics: Metrics | None = None,
    tracing: Callable[[FastAPI], Callable[[], None]] | None = None,
    previous_worker_token: str = "",
    previous_admin_token: str = "",
    worker_rate: float = 20.0,
    worker_burst: int = 100,
    bucket: ResultBucket | None = None,
    max_result_bytes: int = s3.DEFAULT_MAX_RESULT_BYTES,
    claimability: Claimability | None = None,
    flush_oidc: Callable[[str], bool] | None = None,
    registry: Sequence[WorkerToken] | None = None,
    worker_release: WorkerRelease | None = None,
) -> FastAPI:
    """`database`: the PostgreSQL URL, or an open pool made by store.make_pool. The app owns the
    pool either way: its lifespan closes it, so shutdown (SIGTERM) releases the connections.
    `pool_timeout`: how long a request waits for a free connection before it gets a 503.
    `tracing` instruments the finished app and returns its flush (telemetry.trace_app).
    `previous_*_token`: also accepted while a rotation is under way (docs/secrets.md).
    `worker_rate`/`worker_burst`: the worker endpoints' token bucket (ratelimit.py). 20/s is
    far above a GPU fleet's need (a few requests per job, jobs take seconds) and far below a
    hot loop's.
    `bucket`: the results bucket (S3 mode, ADR 0025): leases carry presigned URLs, /upload-url
    exists, and /complete checks the stored object. None is local mode, exactly as before.
    `max_result_bytes`: the largest result /upload-url will sign for.
    `claimability`: remembers what lease requests declared, for fleet.jobs.unclaimable; pass the
    same object to telemetry.setup so the gauge reads what /lease records (ADR 0026).
    `flush_oidc`: accepts a Google ID token (oidc.OidcVerifier) on POST /telemetry/flush as well as
    the admin token; None means the admin token only (ADR 0027).
    `worker_release`: what GET /worker-release announces (ADR 0095); None answers 204.
    `registry`: named worker tokens, each with its own clearance (registry.parse_registry, ADR 0029).
    Then `worker_token`, `previous_worker_token` and `clearance` must be empty: setting both is an
    error. Without it, the legacy tokens plus the one global clearance are a single entry
    named "default"."""
    worker_tokens, admin_tokens = _token_sets(
        worker_token, admin_token, previous_worker_token, previous_admin_token
    )
    clearance = frozenset(clearance)
    if registry is not None:
        if worker_tokens or clearance:
            raise ValueError("a token registry and legacy worker tokens or clearance are both set")
        if not registry:
            raise ValueError("the worker token registry is empty")
        entries = list(registry)
        # The union: Claimability's default for a record() without a clearance (never used here).
        clearance = frozenset().union(*(e.clearance for e in entries))
        if any(hmac.compare_digest(digest_of(a), e.digest) for a in admin_tokens for e in entries):
            raise ValueError("worker and admin tokens must differ")
    else:
        if not clearance or not clearance <= DATA_CLASSES:
            raise ValueError(
                f"worker clearance must be a non-empty subset of {sorted(DATA_CLASSES)}, "
                f"got {sorted(clearance)}"
            )
        entries = legacy_entries(worker_tokens, clearance)
    worker_registry = Registry(entries)
    metrics = metrics or Metrics()
    claimability = claimability or Claimability(clock, clearance)

    # Opened here, at startup (a bad URL or an unreachable database stops the broker before it
    # takes traffic); closed by the lifespan below. Created after the checks above, so a refused
    # configuration leaves nothing open.
    pool = make_pool(database, timeout=pool_timeout) if isinstance(database, str) else database

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            # Metrics first: the last collection calls gauge callbacks that query the pool.
            try:
                metrics.shutdown()  # flush the last metrics window on SIGTERM
                stop_tracing()
            finally:
                pool.close()  # on SIGTERM too: connections end cleanly, not by a dropped socket

    # No public API description unless asked for (local development only).
    app = FastAPI(
        lifespan=lifespan,
        title="fleet broker",
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.pool = pool  # tests look at it; nothing else should
    app.state.worker_registry = worker_registry  # the tracing propagator asks it who is a worker
    # Create the schema once at startup (under an advisory lock: instances starting together
    # take turns). If it fails the broker doesn't start, and the pool doesn't leak.
    try:
        store = JobStore(pool, max_attempts)
    except BaseException:
        pool.close()
        raise

    @app.exception_handler(psycopg.Error)
    async def unavailable(request: Request, exc: psycopg.Error) -> Response:
        # A database that can't answer right now is transient: tell the caller to retry
        # (ADR 0020, ADR 0016). Anything else (a missing table, a bad query) is a real fault
        # and stays a 500. Logs the error's class and SQLSTATE only: connection errors can
        # quote the host and user, and the URL holds the password.
        if not is_unavailable(exc):
            raise exc
        log.warning(
            "database unavailable on %s %s: %s %s",
            request.method,
            request.url.path,
            type(exc).__name__,
            getattr(exc, "sqlstate", None),
        )
        metrics.busy()
        return Response(status_code=503, headers={"Retry-After": "1"})

    @app.exception_handler(s3.BucketUnavailable)
    async def bucket_unavailable(request: Request, exc: s3.BucketUnavailable) -> Response:
        # No credentials, no presign, or S3 would not answer (a 403 from HEAD included: loud, not
        # "missing"): transient from the worker's side, so it retries (like a 503 from the
        # database). The exception's type or S3 code only; nothing from the request.
        log.warning("results bucket unavailable on %s: %s", request.url.path, exc)
        metrics.busy()
        return JSONResponse(
            status_code=503,
            content={"detail": "storage unavailable", "code": "storage_unavailable"},
            headers={"Retry-After": "1"},
        )

    # Bodies without a Content-Length (chunked) are counted as they arrive (bodylimit.py).
    app.add_middleware(BodyLimit, limit=MAX_BODY_BYTES)

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        # Rejects declared oversize bodies before they're read; BodyLimit catches undeclared
        # (chunked) ones while reading, and the field limits below catch the rest.
        length = request.headers.get("content-length")
        if length is not None and (
            # isascii: str.isdigit() also accepts "²", which int() can't parse
            not (length.isascii() and length.isdigit()) or int(length) > MAX_BODY_BYTES
        ):
            return Response(status_code=413)
        return await call_next(request)

    def get_store() -> JobStore:
        # One store for the app: it holds no connection, each method borrows one from the pool.
        return store

    Store = Annotated[JobStore, Depends(get_store)]
    # One bucket per token in each group (ADR 0044): a /lease hot loop or a leaked token spends only
    # its own allowance. Heartbeats keep a group of their own, so polling as fast as possible can't
    # cost a worker's running jobs their heartbeats.
    names = [e.name for e in entries]
    polls = PerTokenBuckets(names, worker_rate, worker_burst, clock)
    beats = PerTokenBuckets(names, worker_rate, worker_burst, clock)
    worker = [Depends(_worker_checker(worker_registry, polls, metrics.limited))]
    heartbeater = [Depends(_worker_checker(worker_registry, beats, metrics.limited))]
    # KEDA polls every 30 s; 1 a second with a burst of 10 is plenty (Q116).
    reads = PerTokenBuckets(names, 1.0, 10, clock)
    scaler = [Depends(_worker_checker(worker_registry, reads, metrics.limited, role=SCALER))]
    # The progress view: `fleet-progress --watch` asks every 10 s (ADR 0038).
    views = PerTokenBuckets(names, 1.0, 10, clock)
    viewer = [Depends(_worker_checker(worker_registry, views, metrics.limited, role=VIEWER))]
    admin = [Depends(_bearer_checker(admin_tokens, "admin"))]
    flusher = [Depends(_flush_checker(admin_tokens, flush_oidc))]

    @app.post("/telemetry/flush", status_code=204, dependencies=flusher, response_model=None)
    def telemetry_flush():
        """Export the metrics, spans and log records now (ADR 0027). Cloud Run (request-based billing)
        gives the SDK's background threads no CPU between requests, so Cloud Scheduler calls this
        every minute. One shared deadline: each provider gets what is left of FLUSH_TIMEOUT_MS."""
        deadline = time.monotonic() + FLUSH_TIMEOUT_MS / 1000

        def left() -> int:
            return max(1, int((deadline - time.monotonic()) * 1000))

        ok = metrics.flush(left())  # collects the gauges once, then exports
        tracer = getattr(app.state, "tracer_provider", None)
        if tracer is not None:
            ok = bool(tracer.force_flush(left())) and ok
        for handler in list(logging.getLogger().handlers):
            force_flush = getattr(handler, "force_flush", None)  # the OTLP log handler (jsonlog)
            if force_flush is not None:
                ok = bool(force_flush(left())) and ok
        if not ok:
            return JSONResponse(
                status_code=503,
                content={"detail": "telemetry export incomplete", "code": "flush_incomplete"},
            )
        return Response(status_code=204)

    @app.get("/health", status_code=204)
    def health() -> Response:
        # For Compose, Cloud Run and Kubernetes probes: "the process is up", nothing more.
        # No auth, so it must reveal nothing: no body, no version, no database status (ADR 0014).
        # Not /healthz: Cloud Run's front end reserves paths ending in "z" on run.app URLs (Q106).
        return Response(status_code=204)

    @app.get("/worker-release", dependencies=worker, response_model=None)
    def get_worker_release() -> Response | dict:
        """The release installed workers update to on start (ADR 0095). The worker routes' token check and rate
        limit; 204 when nothing is announced, and workers keep what they have."""
        if worker_release is None:
            return Response(status_code=204)
        return {
            "version": worker_release.version,
            "app_url": worker_release.app_url,
            "app_sha256": worker_release.app_sha256,
        }

    @app.get("/queue", dependencies=scaler)
    def queue(
        request: Request,
        s: Store,
        capability: Annotated[list[Name], Query(min_length=1, max_length=MAX_LIST)],
        model: Annotated[list[Name], Query(min_length=1, max_length=MAX_LIST)],
    ) -> dict[str, int]:
        """How many jobs a worker running these prompt versions and models could lease now (Q119).
        The clearance is the scaler token's own: a scaler cannot ask about any other data class."""
        who: WorkerToken = request.state.worker
        return {"claimable": s.claimable(clock(), who.clearance, capability, model)}

    @app.get("/batches", dependencies=viewer)
    def batches(request: Request, s: Store) -> dict:
        """The 50 most recently active batches (activity in the last 30 days; older ones are not
        listed, ask for them by name) with their jobs counted by state, within the viewer token's
        own clearance (ADR 0038). Counts, names and times only."""
        who: WorkerToken = request.state.worker
        return {"batches": s.batch_list(who.clearance, ttl_seconds, clock())}

    @app.get("/batches/{batch}", dependencies=viewer)
    def batch_progress(request: Request, s: Store, batch: Annotated[str, Path(pattern=BATCH)]):
        """Progress of one batch: states, rate, ETA, workers, stuck signals. 404 for a batch that
        does not exist or has no job the viewer is cleared for (the same answer for both)."""
        who: WorkerToken = request.state.worker
        found = s.batch_detail(batch, clock(), who.clearance, ttl_seconds)
        if found is None:
            return JSONResponse(
                status_code=404, content={"detail": "no such batch", "code": "batch_not_found"}
            )
        return found

    @app.get("/batches/{batch}/timeline", dependencies=viewer)
    def batch_timeline(request: Request, s: Store, batch: Annotated[str, Path(pattern=BATCH)]):
        """One row per job (scene, shot, state, who leased and finished it, when) for a swimlane
        view, within the viewer's clearance. 404 exactly like GET /batches/{batch}."""
        who: WorkerToken = request.state.worker
        found = s.batch_timeline(batch, clock(), who.clearance)
        if found is None:
            return JSONResponse(
                status_code=404, content={"detail": "no such batch", "code": "batch_not_found"}
            )
        return found

    @app.post("/jobs", status_code=201, dependencies=admin)
    def add_job(job: NewJob, s: Store):
        if job.after:
            # ADR 0130: only jobs that exist, and a re-post changes nothing (ON CONFLICT DO NOTHING), so an id never
            # refers forward and a cycle cannot be made. The ids are named in the answer: they are job ids, not text.
            missing = sorted(set(job.after) - s.existing(job.after))
            if missing:
                return JSONResponse(
                    status_code=422,
                    content={
                        "detail": f"after names jobs that do not exist: {', '.join(missing)}",
                        "code": "after_unknown",
                    },
                )
        s.add(
            job.job_id,
            job.input_sha256,
            job.model,
            job.prompt_version,
            job.context_sha256,
            job.data_class,
            now=clock(),
            batch=job.batch,
            scene=job.scene,
            shot=job.shot,
            transport=job.transport,
            requires=job.requires,
            pinned_to=job.pinned_to,
            serial_group=job.serial_group,
            after=job.after,
        )
        return None

    @app.post("/jobs/{job_id}/requeue", dependencies=admin)
    def requeue_job(
        job_id: Annotated[str, Path(min_length=1, max_length=200, pattern=NAME)], s: Store
    ):
        """Admin only (ADR 0039, Q161): a dead job, or one dead only by its expired last lease,
        goes back to 'queued' with attempts 0 and last_error cleared. 200 {"job_id", "state":
        "queued"}; 404 job_not_found; 409 job_not_dead for any other state."""
        outcome = s.requeue(job_id, clock())
        if outcome is None:
            return JSONResponse(
                status_code=404, content={"detail": "no such job", "code": "job_not_found"}
            )
        if outcome == "not_dead":
            return JSONResponse(
                status_code=409, content={"detail": "the job is not dead", "code": "job_not_dead"}
            )
        return {"job_id": job_id, "state": "queued"}

    @app.post("/jobs/{job_id}/cancel", dependencies=admin)
    def cancel_job(
        job_id: Annotated[str, Path(min_length=1, max_length=200, pattern=NAME)], s: Store
    ):
        """200 {"job_id", "state": "cancelled"}, also when it already was (idempotent: the same
        answer, so a retry after a lost response needs no special case). 409 job_finished for a
        done or dead job, 404 job_not_found (ADR 0026). A worker holding its lease gets the usual
        409 "lease lost" (ADR 0007) on its next heartbeat or completion."""
        outcome = s.cancel(job_id)
        if outcome is None:
            return JSONResponse(
                status_code=404, content={"detail": "no such job", "code": "job_not_found"}
            )
        if outcome == "finished":
            return JSONResponse(
                status_code=409,
                content={"detail": "the job is already done or dead", "code": "job_finished"},
            )
        return {"job_id": job_id, "state": "cancelled"}

    def _bad(code: str, detail: str) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": detail, "code": code})

    def _no_presign() -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"detail": "this broker issues no presigned URLs", "code": s3.DISABLED},
        )

    @app.post("/inputs/upload-urls", dependencies=admin)
    def input_upload_urls(body: UploadUrlsIn):
        """Admin only (ADR 0069): a PUT URL per input at inputs/<data class>/<sha256>, signed for its exact
        size, SHA-256 and If-None-Match, valid PUT_SECONDS. Job-type neutral. An input is keyed by its own
        hash, so no URL can replace another input. A `footage` input expires 14 days after its write, and a
        conditional PUT keeps an old object's clock, so per footage item the broker HEADs the key: written under
        FOOTAGE_REFRESH_DAYS ago -> {"sha256", "present": true} (no URL, the client skips the upload); older ->
        deleted, then signed (the new PUT restarts the clock); absent -> signed. `open` inputs never expire:
        always signed (a 412 on the PUT means already there). A HEAD or delete failure is a 503."""
        if bucket is None:
            return _no_presign()
        if body.data_class not in SIGNABLE:
            return _bad("bad_data_class", "data_class must be open or footage")
        if not 1 <= len(body.items) <= MAX_TRANSFER_ITEMS:
            return _bad("item_count", f"send 1 to {MAX_TRANSFER_ITEMS} items")
        for i, item in enumerate(body.items):
            if not (_SHA256.fullmatch(item.sha256) and 1 <= item.size <= MAX_FOOTAGE_BYTES):
                return _bad(
                    "bad_item",
                    f"item {i}: sha256 is 64 lowercase hex, size 1 to {MAX_FOOTAGE_BYTES} bytes",
                )
        bucket.check()  # credentials first: an STS outage is a 503 before anything is signed
        out = []
        for item in body.items:
            key = s3.input_key(body.data_class, item.sha256)
            if body.data_class == "footage":
                info = bucket.head(key)
                if info is not None:
                    # an unknown age counts as fresh: a delete needs evidence the input is stale
                    written = info.last_modified.timestamp() if info.last_modified else clock()
                    if clock() - written < FOOTAGE_REFRESH_DAYS * 86400:
                        out.append({"sha256": item.sha256, "present": True})
                        continue
                    bucket.delete(key)
            target = bucket.put_target(key, item.sha256, item.size)
            out.append({"sha256": item.sha256, "url": target.url, "headers": target.headers})
        return {"items": out}

    @app.post("/results/download-urls", dependencies=admin)
    def result_download_urls(body: DownloadUrlsIn, s: Store):
        """Admin only (ADR 0069): each job's state and attempts, in the body's order ("unknown" for an id the
        broker does not have), and with `sign` a GET URL for a done job's result, valid GET_SECONDS. Pending
        comes from the job's state, never from S3. Job-type neutral."""
        if not 1 <= len(body.job_ids) <= MAX_TRANSFER_ITEMS:
            return _bad("item_count", f"send 1 to {MAX_TRANSFER_ITEMS} job ids")
        if not all(1 <= len(j) <= 200 and _JOB_ID.fullmatch(j) for j in body.job_ids):
            return _bad("bad_job_id", "a job id is 1 to 200 of A-Z a-z 0-9 . _ : / + @ -")
        if body.sign and bucket is None:
            return _no_presign()
        if body.sign:
            bucket.check()
        found = s.job_states(body.job_ids, clock())
        jobs = []
        for job_id in body.job_ids:
            job = found.get(job_id)
            if job is None:
                jobs.append({"job_id": job_id, "state": "unknown", "attempts": 0})
                continue
            out = {"job_id": job_id, "state": job["state"], "attempts": job["attempts"]}
            if job["transport"] == "tailnet":
                # ADR 0117: nothing to sign; the hash lets the submitter check the hand-back it holds.
                if job["state"] == "done":
                    out["result_sha256"] = job["result_sha256"]
                    out["done_by"] = job["done_by"]
            elif body.sign and job["state"] == "done" and job["data_class"] in SIGNABLE:
                key = s3.result_object_key(job["data_class"], job["result_key"])
                out["url"] = bucket.get_url(key)
            jobs.append(out)
        return {"jobs": jobs}

    # response_model=None: one declared model would cut the S3 lease's extra fields; both are
    # built as models (validated) and sent as their dicts.
    @app.post("/lease", response_model=None, dependencies=worker)
    def lease(want: LeaseIn, request: Request, s: Store):
        who: WorkerToken = request.state.worker
        # First, before anything can fail: even a request answered 204 or 503 shows a worker is
        # there and what it runs (fleet.jobs.unclaimable). Only requests that passed the token.
        claimability.record(want.models, want.capabilities, who.clearance)
        if bucket is not None:
            # Before the claim, which counts an attempt: an STS or metadata outage must not
            # walk every job toward the dead-letter limit.
            bucket.check()
        claim = s.claim(
            clock(),
            ttl_seconds,
            who.clearance,
            want.capabilities,
            want.models,
            leased_by=who.name,
            max_leases=who.max_leases,
            holds=want.holds,
        )
        if claim is None:
            return Response(status_code=204)
        metrics.leased(claim, who.name)
        fields = {
            "job_id": claim.job_id,
            "input_sha256": claim.input_sha256,
            "model": claim.model,
            "prompt_version": claim.prompt_version,
            "context_sha256": claim.context_sha256,
            "lease_token": claim.lease_token,
            "ttl_seconds": ttl_seconds,
            "attempts": claim.attempts,
        }
        if claim.transport == "tailnet":
            # ADR 0117: the brief and the hand-back move over the tailnet; the broker signs nothing for this job.
            return JSONResponse({**LeaseOut(**fields).model_dump(), "transport": "tailnet"})
        if bucket is None:
            return JSONResponse(LeaseOut(**fields).model_dump())
        # Signed locally, for this job's own objects only. The claim's clearance filter already
        # decided that this worker may hold the lease; the key's class is the job's own (Q82).
        if not _signable(claim.data_class, who):
            return _not_signable(claim.job_id, who)
        out = S3LeaseOut(
            **fields,
            input_url=bucket.get_url(s3.input_key(claim.data_class, claim.input_sha256)),
            context_url=(
                bucket.get_url(s3.input_key(claim.data_class, claim.context_sha256))
                if claim.context_sha256 is not None
                else None
            ),
        )
        return JSONResponse(out.model_dump(exclude_none=False))

    @app.post("/upload-url", dependencies=worker)
    def upload_url(up: UploadIn, request: Request, s: Store):
        who: WorkerToken = request.state.worker
        if bucket is None:
            # 404, not 409: 409 means "lease lost" to a worker (ADR 0007) and it would move on to
            # the next job; this broker simply has no such endpoint, which is a configuration fact.
            return JSONResponse(
                status_code=404,
                content={"detail": "this broker issues no presigned URLs", "code": s3.DISABLED},
            )
        if up.size > max_result_bytes:
            return JSONResponse(
                status_code=413,
                content={"detail": "result too large", "code": "result_too_large"},
            )
        bucket.check()  # credentials first: an outage is a 503 here, before anything is written
        facts = s.upload_facts(up.job_id, up.lease_token)
        if facts is not None and facts["transport"] == "tailnet":
            return _refuse(
                "tailnet_job", "a tailnet job's result never goes to the bucket", up, who
            )
        try:
            held = s.holder_key(up.job_id, up.lease_token, up.result_key)
        except ResultKeyMismatch:
            return _refuse(
                "result_key_mismatch", "result_key is not this job's content address", up, who
            )
        if held is None:
            raise HTTPException(status_code=409, detail="lease lost")
        key, data_class = held
        if not _signable(data_class, who):
            return _not_signable(up.job_id, who)
        # The key is the one the broker recomputed from the job's row, not the caller's string.
        object_key = s3.result_object_key(data_class, key)
        # A result is already stored (an earlier attempt of this job, or a rerun after a crash):
        # the first valid one wins. Results are content-addressed by input, model and prompt, so
        # any valid output for them is acceptable (ADR 0007). Declare IT, so /complete passes, and
        # sign nothing: a PUT would be refused (If-None-Match) or replace a good result.
        stored = bucket.head(object_key)
        if stored is not None and stored.checksum_sha256 and 0 < stored.size <= max_result_bytes:
            declared = s.declare_result(
                up.job_id, up.lease_token, s3.hex_digest(stored.checksum_sha256), stored.size
            )
            if not declared:
                raise HTTPException(status_code=409, detail="lease lost")
            return JSONResponse({"already_stored": True})
        if not s.declare_result(up.job_id, up.lease_token, up.sha256, up.size):
            raise HTTPException(status_code=409, detail="lease lost")
        target = bucket.put_target(object_key, up.sha256, up.size)
        return UploadOut(url=target.url, headers=target.headers, expires_in=target.expires_in)

    @app.post("/heartbeat", dependencies=heartbeater)
    def heartbeat(ref: LeaseRef, s: Store) -> HeartbeatOut:
        if s.heartbeat(ref.job_id, ref.lease_token, clock(), ttl_seconds) is None:
            raise HTTPException(status_code=409, detail="lease lost")
        return HeartbeatOut(ttl_seconds=ttl_seconds)

    @app.post("/complete", status_code=204, dependencies=worker)
    def complete(done: Completion, request: Request, s: Store):
        who: WorkerToken = request.state.worker
        facts = s.upload_facts(done.job_id, done.lease_token)
        if facts is not None and facts["transport"] == "tailnet":
            refused = _declare_tailnet(done, facts, s, who)
            if refused is not None:
                return refused
        elif bucket is not None:
            refused = _check_stored_result(done, s, who)
            if refused is not None:
                return refused
        try:
            accepted = s.complete(
                done.job_id, done.lease_token, done.result_key, now=clock(), done_by=who.name
            )
        except ResultKeyMismatch:
            # Not the job's content address (ADR 0023). 422, not the 409 of a lost lease: the
            # worker must not read this as "someone else has it", and it is not transient.
            # The job id only: the key is the client's claim, not ours to log.
            return _refuse(
                "result_key_mismatch", "result_key is not this job's content address", done, who
            )
        if accepted is None:
            raise HTTPException(status_code=409, detail="lease lost")
        metrics.completed(accepted, who.name)
        return None

    @app.post("/fail", status_code=204, dependencies=worker)
    def fail(failed: FailIn, request: Request, s: Store):
        """A worker reports that its attempt failed (ADR 0039). Worker role only, like /complete.

        `reason` is one of bad_output, bad_input, model_error, oom, timeout (422 otherwise).
        `detail` is a code-plus-counts message such as "json parse failed at char 412": printable
        ASCII, at most 200 characters, may be empty. It is NEVER model text, a file name or a
        title; the broker cannot check that beyond length and charset, so the worker must not send
        any. It is stored as `last_error` = "<reason>: <detail>" and shown next to a dead job.

        `retryable` true ends the lease now: the job returns to 'queued' while attempts <
        max_attempts, else it is 'dead'. false makes it 'dead' now, but only for reason bad_input
        from a token with footage clearance (Q161): a machine we do not fully control must not be
        able to kill jobs, so any other `retryable: false` is treated as true. The claim already
        counted this attempt, so a fail does not count again. The detail is kept only from a token
        with footage clearance (Q162); from any other, last_error is the reason code alone.

        204 on success. 409 "lease lost" (the same answer as /heartbeat and /complete) when the
        lease is stale, unknown, cancelled or finished; that includes a repeat of a /fail that
        already took effect, so a retry after a lost response gets 409, and the worker, which
        has nothing left to do for this job, moves on."""
        who: WorkerToken = request.state.worker
        trusted = "footage" in who.clearance
        detail = failed.detail if trusted else ""  # Q162
        error = f"{failed.reason}: {detail}" if detail else failed.reason
        if failed.reason == "blocked_by_predecessor":
            # ADR 0130, an exception to Q161: a worker token with derived or footage clearance, holding the lease, may
            # end a job that has an `after` list at once. A token cleared for `open` only (a volunteer) may not:
            # 422. A job without `after` is untouched: 422 too.
            if not ({"derived", "footage"} & set(who.clearance)):
                return JSONResponse(
                    status_code=422,
                    content={
                        "detail": "blocked_by_predecessor needs a token cleared for derived or footage",
                        "code": "blocked_needs_clearance",
                    },
                )
            outcome = s.block(failed.job_id, failed.lease_token, error)
            if outcome is None:
                raise HTTPException(status_code=409, detail="lease lost")
            if outcome == "no_predecessor":
                return JSONResponse(
                    status_code=422,
                    content={"detail": "the job has no predecessor", "code": "no_predecessor"},
                )
            log.info(
                "job failed: %s, dead",
                failed.reason,
                extra={"token": who.name, "job_id": failed.job_id},
            )
            metrics.failed(failed.reason, "dead", who.name)
            return
        # Q161: only a trusted token's bad_input may end a job at once
        retryable = failed.retryable or not (trusted and failed.reason == "bad_input")
        outcome = s.fail(failed.job_id, failed.lease_token, error, retryable)
        if outcome is None:
            raise HTTPException(status_code=409, detail="lease lost")
        # The reason and outcome only: the detail is the worker's text, never put in a log line.
        log.info(
            "job failed: %s, %s",
            failed.reason,
            outcome,
            extra={"token": who.name, "job_id": failed.job_id},
        )
        metrics.failed(failed.reason, outcome, who.name)

    @app.post("/release", status_code=204, dependencies=worker)
    def release(ref: LeaseRef, s: Store):
        """ADR 0130: the lease holder gives the job back without a fault (it waits on a predecessor's merge). The job
        is queued again, the attempt the lease counted is taken off, and it is not offered for
        RELEASE_DELAY_SECONDS. 204; 409 "lease lost" (the usual answer) when the lease is stale or gone."""
        if not s.release(ref.job_id, ref.lease_token, clock(), RELEASE_DELAY_SECONDS):
            raise HTTPException(status_code=409, detail="lease lost")

    def _signable(data_class: str, who: WorkerToken) -> bool:
        # Second guard (Q82), behind the AWS role's own scope: a token not cleared for a class
        # touches none of its objects, even for a lease it somehow holds.
        return data_class in who.clearance

    def _not_signable(job_id: str, who: WorkerToken) -> Response:
        log.error("data_class_not_signable for job %s", job_id, extra={"token": who.name})
        return JSONResponse(
            status_code=403,
            content={
                "detail": "this broker may not sign for this job",
                "code": "data_class_not_signable",
            },
        )

    def _refuse(code: str, detail: str, ref: LeaseRef, who: WorkerToken) -> Response:
        # The job id only: the key and the hashes are the client's claims, not ours to log.
        log.warning("%s for job %s", code, ref.job_id, extra={"token": who.name})
        metrics.result_rejected()
        # "code" is for the worker: FastAPI's own 422s (a malformed body) carry none.
        return JSONResponse(status_code=422, content={"detail": detail, "code": code})

    def _check_stored_result(done: Completion, s: JobStore, who: WorkerToken) -> Response | None:
        """S3 mode: before the job is recorded done, the object must be there and be what
        /upload-url signed for (ADR 0025). None means "go on to the store's own checks"."""
        facts = s.upload_facts(done.job_id, done.lease_token)
        if facts is None or facts["state"] == "done":
            return None  # not the holder (409 below), or a repeat of an already verified result
        if result_key_for(facts) != done.result_key:
            return None  # the store refuses it with the ADR 0023 code, before S3 is asked
        if not _signable(facts["data_class"], who):
            return _not_signable(done.job_id, who)
        head = bucket.head(s3.result_object_key(facts["data_class"], done.result_key))
        if head is None:
            return _refuse("result_missing", "no result object is stored for this job", done, who)
        declared = (facts["result_sha256"], facts["result_size"])
        if (
            declared[0] is None
            or head.size > max_result_bytes
            or head.size != declared[1]
            or head.checksum_sha256 != s3.b64_digest(declared[0])
        ):
            return _refuse(
                "result_mismatch", "the stored result is not what was declared", done, who
            )
        return None

    def _declare_tailnet(
        done: Completion, facts: dict, s: JobStore, who: WorkerToken
    ) -> Response | None:
        """ADR 0117: a tailnet result is on the submitter, not in the bucket. Record the hash and size the
        lease holder declares, so `fleet-agent wait` can check the copy it finds. None: go on to the
        store's checks."""
        if done.sha256 is None or done.size is None:
            return _refuse(
                "result_undeclared", "a tailnet result needs its sha256 and size", done, who
            )
        if done.size > max_result_bytes:
            return JSONResponse(
                status_code=413, content={"detail": "result too large", "code": "result_too_large"}
            )
        declare = facts["state"] == "leased" and result_key_for(facts) == done.result_key
        if declare and not s.declare_result(done.job_id, done.lease_token, done.sha256, done.size):
            raise HTTPException(status_code=409, detail="lease lost")
        return None  # a wrong key is refused by s.complete with the ADR 0023 code

    stop_tracing = tracing(app) if tracing else (lambda: None)
    return app


def _from_env() -> FastAPI | None:
    # Stripped: a secret store often returns "token\n", which no HTTP header can carry.
    worker_token = os.environ.get("FLEET_WORKER_TOKEN", "").strip()
    admin_token = os.environ.get("FLEET_ADMIN_TOKEN", "").strip()
    # The named-token registry (ADR 0029): JSON of hashes, from a secret store.
    raw_registry = os.environ.get("FLEET_WORKER_TOKENS", "").strip()
    if not ((worker_token or raw_registry) and admin_token):
        return None  # imported by tests or tools: no app without both tokens
    # A real broker process: uvicorn has set up its loggers by now, so replace them with JSON.
    jsonlog.setup()
    # uvicorn's access log is one line per request with the caller's IP: personal data for every
    # volunteer, and nothing the request spans and metrics don't already say (ADR 0018).
    logging.getLogger("uvicorn.access").disabled = True
    registry: list[WorkerToken] | None = None
    clearance: set[str] = set()
    if raw_registry:
        legacy = ("FLEET_WORKER_TOKEN", "FLEET_WORKER_TOKEN_PREVIOUS", "FLEET_WORKER_CLEARANCE")
        if any(os.environ.get(name, "").strip() for name in legacy):
            raise ValueError(
                "FLEET_WORKER_TOKENS and the legacy worker token settings are both set"
            )
        registry = parse_registry(raw_registry, DATA_CLASSES)
    else:
        # Required, no default: a forgotten setting must stop the broker, not widen access (ADR 0015).
        raw = os.environ.get("FLEET_WORKER_CLEARANCE", "")
        clearance = {c.strip() for c in raw.split(",") if c.strip()}
        if not clearance or not clearance <= DATA_CLASSES:
            raise ValueError(
                f"FLEET_WORKER_CLEARANCE must be a comma list from {sorted(DATA_CLASSES)}, "
                f"got {raw!r}"
            )
    # Required too (ADR 0020). Never echoed: it holds the database password.
    database_url = os.environ.get("FLEET_DATABASE_URL", "")
    if not database_url:
        raise ValueError("FLEET_DATABASE_URL is required (a postgresql:// URL)")
    # S3 mode (ADR 0025) is all-or-nothing; a half-set deployment stops here, before any pool.
    bucket = s3.bucket_from_env(os.environ)
    max_result_bytes = s3.max_result_bytes_from_env(os.environ)
    # The announced worker release (ADR 0095): a malformed one stops the broker here, before any pool.
    worker_release = worker_release_from_env(os.environ)
    # Grafana Cloud auth (ADR 0027): built here, before any exporter exists, and never logged. A
    # half-set pair, or a half-set scheduler identity, stops the broker before the pool opens.
    telemetry.apply_grafana_auth(os.environ)
    flush_oidc = None
    oidc_audience = os.environ.get("FLEET_FLUSH_OIDC_AUDIENCE", "").strip()
    oidc_email = os.environ.get("FLEET_FLUSH_OIDC_EMAIL", "").strip()
    if oidc_audience or oidc_email:
        flush_oidc = OidcVerifier(oidc_audience, oidc_email)  # raises unless both are set
    pool = make_pool(database_url)
    flush_logs = telemetry.export_logs()  # a no-op without the [otel] extra and an endpoint
    # Set only while a rotation is under way (docs/secrets.md "Rotating broker tokens").
    previous_worker = os.environ.get("FLEET_WORKER_TOKEN_PREVIOUS", "").strip()
    previous_admin = os.environ.get("FLEET_ADMIN_TOKEN_PREVIOUS", "").strip()

    def tracing(a: FastAPI) -> Callable[[], None]:
        # The app's own registry decides who is a worker: no plaintext token is kept for this.
        stop_traces = telemetry.trace_app(
            a, is_worker=lambda auth: a.state.worker_registry.is_worker(auth)
        )

        def stop() -> None:  # on shutdown: the last spans, then the last log records
            stop_traces()
            flush_logs()

        return stop

    # shared: /lease records, the gauge reads (each declaration with its token's clearance)
    claimability = Claimability(
        time.time, clearance or frozenset().union(*(e.clearance for e in registry or ()))
    )
    try:
        return create_app(
            pool,
            "" if registry else worker_token,
            admin_token,
            clearance,
            registry=registry,
            docs=os.environ.get("FLEET_DOCS") == "1",
            # The metrics thread reads the gauges through the app's own pool (the schema is made
            # by create_app before the first export).
            metrics=telemetry.setup(
                JobStore(pool, migrate=False), time.time, claimability=claimability
            ),
            claimability=claimability,
            flush_oidc=flush_oidc,
            tracing=tracing,
            previous_worker_token=previous_worker,
            previous_admin_token=previous_admin,
            # Optional overrides of the worker rate limit; TokenBucket refuses non-positive values.
            worker_rate=float(os.environ.get("FLEET_WORKER_RATE", "20")),
            worker_burst=int(os.environ.get("FLEET_WORKER_BURST", "100")),
            bucket=bucket,
            max_result_bytes=max_result_bytes,
            worker_release=worker_release,
        )
    except BaseException:
        pool.close()  # a refused configuration (weak token, bad rate) leaves no pool or threads
        raise


app = _from_env()
