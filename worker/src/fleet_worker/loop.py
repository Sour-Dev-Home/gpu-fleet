"""The worker loop: lease a job, keep the lease alive while working, store the result, complete.

The loop only talks to small interfaces (Broker, ResultStore, a clock), so tests use in-memory
fakes, phase 1 plugs in the HTTP broker client and phase 3 an S3 store behind presigned URLs.
"""

import logging
import queue
import random
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Literal, Protocol, TypeVar

from . import telemetry
from .backoff import Backoff
from .protocol import Job, Lease

log = logging.getLogger(__name__)
T = TypeVar("T")


class LeaseLost(Exception):
    """The broker refused a heartbeat: the job may now belong to another worker. Stop, don't complete."""


class TransientError(Exception):
    """The broker is unreachable or failing (network error, 5xx). Wait and try again."""


POOL_POLL_SECONDS = (
    5.0  # a worker that holds, or waits out a pause, asks again this often (ADR 0130)
)


class Admission(Protocol):
    """What the pool needs of a runner's admission (fleet_worker.agent.admission.Admission, ADR 0130)."""

    def admit(self) -> bool:
        """May another job be leased now?"""

    def begin(self, job_id: str) -> None:
        """A lease arrived."""

    def end(self, job_id: str) -> None:
        """The job's thread is done."""


RETRIES = 3  # after the first try: waits of 1, 2 and 4 seconds, each up to 50% longer


def retry_transient(
    fn: Callable[[], T],
    sleep: Callable[[float], None] = time.sleep,
    rng: Callable[[], float] = random.random,
    between: Callable[[], None] = lambda: None,
) -> T:
    """Call fn, retrying a TransientError up to RETRIES times with exponential backoff and jitter.

    A blip at S3 or a 503 from the broker should not cost the job its attempt (3 attempts
    dead-letter it). `between` runs after each wait, before the retry: the Worker passes its
    keepalive so the lease is renewed while it waits. Anything but TransientError, and the last
    TransientError, propagate."""
    for attempt in range(RETRIES + 1):
        try:
            return fn()
        except TransientError as e:
            if attempt == RETRIES:
                raise
            delay = 2.0**attempt * (1 + rng() * 0.5)
            log.warning("transient failure, retrying in %.1fs: %s", delay, e)
            sleep(delay)
            between()
    raise AssertionError("unreachable")


class ResultRejected(SystemExit):
    """The broker refused the result key (422, code result_key_mismatch, ADR 0023): it is not
    the job's content address. Not LeaseLost (the lease is fine) and not transient (a retry
    sends the same key). It means this worker's key formula differs from the broker's, so every
    job would fail the same way: the worker stops, like on an unsupported prompt version, and
    the lease expires. The result object it already stored is harmless (nothing points to it)."""

    def __init__(self, job_id: str):
        super().__init__(
            f"the broker refused the result key for job {job_id}: the worker's key "
            "formula differs from the broker's; stopping"
        )
        self.job_id = job_id


class ResultNotAccepted(Exception):
    """/complete answered 422 with code result_missing or result_mismatch (ADR 0025): the broker
    looked at the stored object and it is not there or not what was declared. The lease is fine
    and this worker's key formula is fine, so unlike ResultRejected it does not stop the worker:
    the lease expires, the job is retried and the failures count toward the dead-letter limit."""

    def __init__(self, job_id: str, code: str):
        super().__init__(f"the broker refused the stored result of job {job_id}: {code}")
        self.job_id = job_id
        self.code = code


class InvalidInput(Exception):
    """The job's input cannot be used: it is missing, or its bytes are not the ones the job names.
    Nothing is run or stored. Like InvalidResult, the lease is left to expire (ADR 0025)."""


class InputMismatch(InvalidInput):
    """Downloaded bytes whose SHA-256 differs from the job's input_sha256 or context_sha256."""


class InputMissing(InvalidInput):
    """No object at the presigned URL (S3 answers 403 or 404), or no URL for a named context."""


class UploadRefused(Exception):
    """S3 refused the result upload (expired URL, wrong length or checksum). Not stored, so not
    completed; the lease expires and the job is retried, as for an invalid result."""


class InvalidResult(Exception):
    """The runner's output failed validation. It is never stored, so it never gets a content
    address and can never be served from the cache. The lease is left to expire: the job is
    retried and the failure counts toward the dead-letter limit (ADR 0006)."""


FAIL_REASONS = frozenset(
    {"bad_output", "bad_input", "model_error", "oom", "timeout", "blocked_by_predecessor"}
)
_DETAIL_MAX = 200


class JobFailed(Exception):
    """A runner's way to say "this job failed, and here is why" (Q151). The loop reports it to the
    broker (POST /fail) and moves on, instead of letting the lease expire in silence.

    reason is one of FAIL_REASONS. detail goes to the broker and its logs: codes and counts only,
    NEVER text the model wrote or the input held (it is cut to printable ASCII, 200 chars, as a
    backstop). retryable: whether another attempt could succeed (a corrupt input cannot).
    pause_seconds: wait at least this long before the next lease (the subscription's usage limit, ADR 0117)."""

    def __init__(
        self, reason: str, detail: str, retryable: bool, pause_seconds: float = 0.0
    ) -> None:
        if reason not in FAIL_REASONS:
            raise ValueError(f"unknown failure reason {reason!r}; have {sorted(FAIL_REASONS)}")
        detail = "".join(c if " " <= c <= "~" else "?" for c in detail)[:_DETAIL_MAX]
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail, self.retryable = reason, detail, retryable
        self.pause_seconds = max(0.0, float(pause_seconds))


class ReleaseLease(Exception):
    """A runner's way to say "not yet" (ADR 0130): the job waits on something outside this worker (a predecessor's PR
    to merge). The loop gives the lease back (POST /release): the broker queues the job again, counts no attempt, and
    does not offer it for a minute. Neither a failure nor an outcome: no exit-policy activity."""


class UnsupportedPromptVersion(SystemExit):
    """A job asks for a prompt version this worker's runner doesn't implement.

    That is misconfiguration (the wrong FLEET_RUNNER, or jobs enqueued for another runner), not
    a bad job: the worker stops with this message instead of burning the job's attempts, and
    stores and completes nothing. The lease simply expires (ADR 0014 amendment).
    """


def require_nonempty(job: Job, data: bytes) -> None:
    """The default validator. Real runners pass a stricter one (schema, IDs, lengths)."""
    if not isinstance(data, bytes) or not data.strip():
        raise InvalidResult(f"{job.job_id}: empty or non-bytes output")


class Broker(Protocol):
    def lease(self) -> Lease | None:
        """Lease the next job, or None when there is no work."""

    def heartbeat(self, lease: Lease) -> Lease:
        """Renew the lease and return the renewed one (new received_at); raise LeaseLost if refused."""

    def complete(self, lease: Lease, result_key: str) -> None:
        """Report the job done; its result is stored under result_key."""

    def fail(self, lease: Lease, reason: str, detail: str, retryable: bool) -> None:
        """Report that the runner could not do the job (Q151); raise LeaseLost if refused."""

    def release(self, lease: Lease) -> None:
        """Give the lease back without a fault (ADR 0130); raise LeaseLost if refused."""


class ResultStore(Protocol):
    def exists(self, key: str) -> bool: ...

    def put(self, key: str, data: bytes) -> None: ...


class UrlResultStore(ResultStore, Protocol):
    """A store bound to one lease whose input arrives by presigned URL (fleet_worker.url_store)."""

    def fetch_inputs(self) -> None:
        """Download the input (and context) and check their hashes; raise InvalidInput if wrong."""


class Runner(Protocol):
    """Does the actual work (a model call, a transcription) and returns the result bytes.

    A plain function with a prompt_versions attribute: the prompt versions it implements.
    The prompt version is part of the Result key, so only the runner that implements a
    version may write results under it. keepalive() is optional (see Worker.keepalive).
    """

    prompt_versions: frozenset[str]
    # The model names it can run; declared to the broker in every lease request (ADR 0015).
    models: frozenset[str]

    def __call__(self, job: Job, keepalive: Callable[[], None], /) -> bytes: ...


Outcome = Literal["ran", "cached"]

# What on_outcome sees after each poll (exit_policy): a finished job, a leased job this worker gave
# up on ("failed", ADR 0044), or None for an empty poll (or a broker outage before any lease).
Polled = Literal["ran", "cached", "failed"] | None

# The failures that are this worker's own: the runner failed the job (JobFailed) or returned output
# that fails validation (InvalidResult: e.g. empty bytes from a broken model), or the input could
# not be fetched or checked (InvalidInput: e.g. HTTP 403, the 2026-12-01 case). They count towards
# --max-consecutive-failures. Every other failure after a lease (a lost lease, a broker outage, a
# refused upload or result) is reported as "ran": activity, not a fault of this PC (maintainer
# decision 1 of the contributor installer plan, 2026-12-01).
GAVE_UP = (JobFailed, InvalidResult, InvalidInput)

# The `outcome` label of fleet.worker.job.duration for a job that did not finish: one value per
# kind of failure the loop already tells apart. Anything else is "error".
_FAILURES = {
    LeaseLost: "lease_lost",
    InvalidResult: "invalid_result",
    InvalidInput: "invalid_input",
    InputMismatch: "invalid_input",
    InputMissing: "invalid_input",
    UploadRefused: "upload_refused",
    ResultNotAccepted: "result_not_accepted",
    TransientError: "transient",
    JobFailed: "job_failed",
    ReleaseLease: "released",
}


class Worker:
    def __init__(
        self,
        broker: Broker,
        store: ResultStore,
        runner: Runner,
        clock: Callable[[], float] = time.monotonic,
        validate: Callable[[Job, bytes], None] = require_nonempty,
        heartbeat_poll_seconds: float = 1.0,
        url_store: Callable[[Lease], UrlResultStore] | None = None,
        tailnet_store: Callable[[Lease], ResultStore] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
        metrics: telemetry.Metrics | None = None,
    ) -> None:
        self.metrics = metrics or telemetry.Metrics()
        if not isinstance(getattr(runner, "prompt_versions", None), frozenset):
            raise TypeError(f"runner {runner!r} must declare prompt_versions (a frozenset)")
        if not isinstance(getattr(runner, "models", None), frozenset):
            raise TypeError(f"runner {runner!r} must declare models (a frozenset)")
        self.broker = broker
        self.store = store
        # Builds the store for a lease that carries presigned URLs (S3 mode, ADR 0025); the
        # `store` above serves every other lease, exactly as before.
        self.url_store = url_store
        self.tailnet_store = (
            tailnet_store  # agent jobs (ADR 0117): input and result over the tailnet
        )
        # Used to wait between retries of an upload or a completion (retry_transient).
        self._retry_sleep, self._retry_rng = sleep, rng
        self.runner = runner
        self.clock = clock
        self.validate = validate
        # How often the background heartbeat checks whether the lease is due. Renewal happens
        # at 2/3 of the TTL; polling every second is free and far finer than any real TTL.
        self.heartbeat_poll_seconds = heartbeat_poll_seconds
        # the current lease; keepalive() replaces it on renewal
        self.lease: Lease | None = None
        self.leased = False  # did the last run_once() get a lease (even one that then failed)?
        # keepalive() runs on two threads (the runner's and the heartbeat's): one at a time
        self._lease_lock = threading.Lock()

    def keepalive(self) -> None:
        """Heartbeat if the current lease is due for renewal. Raises LeaseLost if the broker refuses.

        Runners may still call it, but don't need to: process() also renews from a background
        thread while the runner works (ADR 0014), so a runner can block for as long as it likes.
        """
        with self._lease_lock:
            assert self.lease is not None
            if self.lease.needs_renewal(self.clock()):
                self.lease = self.broker.heartbeat(self.lease)

    def _complete(self, store: ResultStore, key: str) -> None:
        """A store that keeps the result where the broker cannot look (the tailnet store) declares its hash."""
        declared = getattr(store, "declared", None)
        if declared is None:
            self.broker.complete(self.lease, key)
        else:
            self.broker.complete(self.lease, key, declared=declared)

    def _store_for(self, lease: Lease) -> ResultStore:
        if lease.transport == "tailnet":
            if self.tailnet_store is None:
                raise RuntimeError(
                    "the broker sent a tailnet job but this worker has no tailnet transport"
                )
            return self.tailnet_store(lease)
        if lease.input_url is None:
            return self.store
        if self.url_store is None:
            # Falling back to the local store would skip the input check and write where the
            # broker will never look.
            raise RuntimeError("the broker sent presigned URLs but this worker has no URL store")
        return self.url_store(lease)

    def _target(self, job: Job) -> Runner:
        """The runner that does this job: a MultiRunner picks one by prompt version (ADR 0094), and that runner's
        own flags (wants_input, wants_context) decide how its input arrives."""
        route = getattr(self.runner, "route", None)
        return route(job) if route is not None else self.runner

    @contextmanager
    def _heartbeat(self) -> Iterator[list[Exception]]:
        """Keep the lease alive from a background thread for the duration of the block.

        Yields a list that holds the first fatal error the heartbeat hit (LeaseLost, a 401, a
        bug), for the caller to act on after the block. A TransientError (broker briefly
        unreachable) is retried at the next poll: the lease usually has a third of its TTL left.
        """
        done = threading.Event()
        problem: list[Exception] = []

        def beat() -> None:
            while not done.wait(self.heartbeat_poll_seconds):
                try:
                    self.keepalive()
                except TransientError as e:
                    log.warning("heartbeat failed, retrying: %s", e)
                # LeaseLost, 401, bugs: stop beating and hand the error to the main thread,
                # which re-raises it. Uncaught, it would die silently with this thread.
                except Exception as e:  # noqa: BLE001
                    problem.append(e)
                    return

        thread = threading.Thread(target=beat, name="heartbeat", daemon=True)
        thread.start()
        try:
            yield problem
        finally:
            done.set()
            thread.join()

    def _run_with_heartbeat(self, job: Job, store: ResultStore) -> bytes:
        """Fetch and check the input if it comes by URL, then run the runner, while a background
        thread keeps the lease alive (a large download can outlast the lease TTL).

        Raises LeaseLost (after the runner returns) if the broker refused a renewal, and
        re-raises anything fatal the heartbeat hit.
        """
        target = self._target(job)
        with self._heartbeat() as problem:
            if getattr(target, "wants_input", False):
                # The runner needs the input as a file (pass 1 decodes an mp4) and owns its
                # lifetime: it asks for the download, which still checks the hash. None when the
                # store has no input to give (the local DirStore): the runner then refuses.
                extra = {"fetch_input": getattr(store, "fetch_input_to", None)}
                if getattr(target, "wants_progress", False):
                    # ADR 0129: the agent runner reports progress through the store (a tailnet store has it)
                    extra["send_progress"] = getattr(store, "send_progress", None)
                if getattr(target, "wants_context", False):
                    # Such a runner reads the job's context through the store too (a render chunk,
                    # ADR 0094). Pass 1 has none and is called exactly as before.
                    extra["fetch_context"] = getattr(store, "fetch_context", None)
                result = target(job, self.keepalive, **extra)
            else:
                fetch = getattr(store, "fetch_inputs", None)
                if fetch is not None:
                    fetch()  # raises InvalidInput: the runner never sees unverified bytes
                result = target(job, self.keepalive)
        if problem:
            if isinstance(problem[0], LeaseLost):
                # The work is done and valid bytes are content-addressed: keep them, so whoever
                # holds the job now finds the result and completes without running it again.
                self.validate(job, result)
                store.put(job.result_key, result)
            raise problem[0]
        return result

    def _retry(self, fn: Callable[[], T]) -> T:
        """fn with retry_transient, renewing the lease between attempts (a LeaseLost from that
        renewal ends the retries: the job is no longer ours to finish)."""
        return retry_transient(fn, self._retry_sleep, self._retry_rng, between=self.keepalive)

    def _report_failure(self, e: JobFailed) -> None:
        """POST /fail for the lease in hand. A refused call (LeaseLost) propagates: the job is no
        longer ours, and run() handles it like any lost lease."""
        assert self.lease is not None
        # IDs and labels only (jsonlog.ALLOWED_EXTRAS): the detail is codes and counts by contract.
        log.warning(
            "job failed: %s",
            e.reason,
            extra={"job_id": self.lease.job.job_id, "status": e.reason},
        )
        self._retry(lambda: self.broker.fail(self.lease, e.reason, e.detail, e.retryable))

    def run_once(self) -> Outcome | None:
        """Lease and process one job. Returns None when the broker has no work."""
        asked = time.time_ns()
        self.leased = False
        self.lease = self.broker.lease()
        if self.lease is None:
            return None  # no trace for an empty poll: an idle fleet would bury the real ones
        return self._run_leased(asked)

    def _run_leased(self, asked: int) -> Outcome:
        """Process the job in self.lease (set by run_once, or by the pool for a lease it took itself)."""
        assert self.lease is not None
        self.leased = True  # a lease arrived, whatever happens to the job (read by run())
        job = self.lease.job
        # One line per lease, so a console can time each job (start.ps1, ADR 0044). Labels only.
        log.info(
            "job leased",
            extra={"job_id": job.job_id, "model": job.model, "prompt_version": job.prompt_version},
        )
        started, outcome = self.clock(), "error"  # error: anything not named below
        try:
            # One trace per attempt, backdated to when the lease was asked for (ADR 0018).
            with telemetry.span(
                "job",
                start_time=asked,
                **{
                    "fleet.job_id": job.job_id,
                    "fleet.model": job.model,
                    "fleet.prompt_version": job.prompt_version,
                },
            ):
                with telemetry.span("lease", start_time=asked):
                    pass  # ends now: the time the broker took to hand the job out
                outcome = self.process()
                return outcome
        except BaseException as e:
            outcome = _FAILURES.get(type(e), "error")
            raise
        finally:
            # Labels only, never the job ID (ADR 0018, 0026): one series per outcome, not per job.
            self.metrics.job(
                max(0.0, self.clock() - started), job.model, job.prompt_version, outcome
            )
            self.lease = None
            self._after_delivery(job)

    def _after_delivery(self, job: Job) -> None:
        """ADR 0124: the result is delivered (complete or fail was called, or delivery itself failed): let a runner
        that has a clean-up hook run it. Logs and never raises: nothing here may mask the job's own result."""
        try:
            hook = getattr(self._target(job), "after_delivery", None)
            if hook is not None:
                hook(job)
        except Exception as e:  # noqa: BLE001 - clean-up must never change the job's outcome
            log.warning("after-delivery clean-up failed: %s", type(e).__name__)

    def process(self) -> Outcome:
        """Process the job in self.lease: reuse a stored result, or run, store and complete it.

        Returns "cached" if the result already existed, "ran" if the runner produced it.
        """
        assert self.lease is not None
        job = self.lease.job
        # Before the store: a misrouted job must not even reuse a result someone else wrote.
        if job.prompt_version not in self.runner.prompt_versions:
            name = getattr(self.runner, "__name__", repr(self.runner))
            raise UnsupportedPromptVersion(
                f"fleet-worker: job {job.job_id} has prompt_version {job.prompt_version!r}, but "
                f"runner {name!r} implements {sorted(self.runner.prompt_versions)}. Stopping: "
                "enqueue jobs for this runner or start the worker with the matching FLEET_RUNNER."
            )
        key = job.result_key
        store = self._store_for(self.lease)
        # IDs and labels only (jsonlog.ALLOWED_EXTRAS): never the input or the result.
        fields = {"job_id": job.job_id, "model": job.model, "prompt_version": job.prompt_version}
        if store.exists(key):
            with telemetry.span("complete", **{"fleet.cached": True}):
                self._retry(lambda: self.broker.complete(self.lease, key))
            log.info("job completed from a stored result", extra={**fields, "status": "cached"})
            return "cached"
        with telemetry.span("run"):  # the model call: where a slow job spends its time
            try:
                result = self._run_with_heartbeat(self.lease.job, store)
            except JobFailed as e:
                self._report_failure(e)
                raise
            except ReleaseLease:
                # ADR 0130: not yet (the job waits on a merge): the broker queues it again and counts no attempt
                self._retry(lambda: self.broker.release(self.lease))
                log.info("job given back to the queue", extra={"job_id": job.job_id})
                raise
        self.validate(self.lease.job, result)  # raises InvalidResult: nothing stored or completed
        # The upload can outlast the lease too (a render chunk is up to 512 MiB, the TTL 60 s):
        # keep beating until the broker has the completion (ADR 0094).
        with self._heartbeat() as problem:
            with telemetry.span("store"):
                self._retry(lambda: store.put(key, result))
            with telemetry.span(
                "complete"
            ):  # its POST carries traceparent: the broker's span nests here
                self._retry(lambda: self._complete(store, key))
        if problem:
            # The broker accepted the completion, so the job is done; whatever the heartbeat hit
            # (a renewal refused just before the completion landed) shows again on the next call.
            log.warning(
                "heartbeat failed during the upload; the job completed anyway: %s", problem[0]
            )
        log.info("job completed", extra={**fields, "status": "ran"})
        return "ran"

    def run(
        self,
        should_stop: Callable[[], bool] = lambda: False,
        sleep: Callable[[float], None] = time.sleep,
        backoff: Backoff | None = None,
        on_outcome: Callable[[Polled], None] = lambda outcome: None,
        on_activity: Callable[[], None] = lambda: None,
    ) -> None:
        """Process jobs until should_stop() is true. Back off with jitter while the queue is
        empty or the broker is failing (ADR 0008); ask again at once after real work.

        Anything else (a 401, a bug) propagates: a misconfigured worker should stop loudly,
        not retry forever. on_outcome(outcome) runs after every poll that did not raise:
        "ran" or "cached" for a finished job, "failed" for a leased job this worker gave up on
        (GAVE_UP), "ran" for any other leased job that did not finish, None for an empty poll.
        """
        backoff = backoff or Backoff()
        admission = getattr(self.runner, "admission", None)
        if admission is not None:
            # ADR 0130: an agent runner with admission takes as many jobs as memory allows, each on its own thread.
            # Any other runner (and a MultiRunner, which has none) keeps the one job at a time below.
            self._run_pool(admission, should_stop, sleep, backoff, on_outcome, on_activity)
            return
        while not should_stop():
            # A lease that arrived is activity even when the job then fails: "idle" means no lease
            # (Q105), so a long job that ends in an error must not look like an idle worker.
            def leased(e: Exception) -> None:
                if self.leased:
                    on_outcome("failed" if isinstance(e, GAVE_UP) else "ran")

            try:
                outcome = self.run_once()
            except LeaseLost as e:
                log.warning("lease lost on %s; moving on", e)
                leased(e)
                backoff.reset()
                continue
            except ResultRejected as e:
                log.error("broker refused the result key for job %s; stopping", e.job_id)
                raise  # not retried and not skipped: see the class docstring
            except (InvalidResult, InvalidInput, UploadRefused, ResultNotAccepted) as e:
                log.warning("job not completed, lease left to expire: %s", e)
                leased(e)
                sleep(backoff.next_delay())  # a runner that always fails must not spin
                continue
            except JobFailed as e:
                # Already reported to the broker (process). Back off: a model server that is down
                # fails every job, and must not drain the queue's attempts at full speed.
                log.warning("job reported failed (%s); moving on", e.reason)
                leased(e)
                sleep(max(backoff.next_delay(), e.pause_seconds))
                continue
            except ReleaseLease:
                # ADR 0130: given back, not a job outcome. The broker holds the job off for a minute; wait here too
                sleep(backoff.next_delay())
                continue
            except TransientError as e:
                log.warning("broker unavailable: %s", e)
                leased(e)
                sleep(backoff.next_delay())
                continue
            on_outcome(outcome)  # e.g. the idle clock (exit_policy)
            if outcome is None:
                sleep(backoff.next_delay())
            else:
                backoff.reset()

    def _sibling(self) -> "Worker":
        """Another Worker with the same broker, stores, runner and settings, for one more job at once: it has its own
        lease, its own heartbeat thread and its own `leased` flag (ADR 0130)."""
        return Worker(
            self.broker,
            self.store,
            self.runner,
            clock=self.clock,
            validate=self.validate,
            heartbeat_poll_seconds=self.heartbeat_poll_seconds,
            url_store=self.url_store,
            tailnet_store=self.tailnet_store,
            sleep=self._retry_sleep,
            rng=self._retry_rng,
            metrics=self.metrics,
        )

    def _run_pool(
        self,
        admission: Admission,
        should_stop: Callable[[], bool],
        sleep: Callable[[float], None],
        backoff: Backoff,
        on_outcome: Callable[[Polled], None],
        on_activity: Callable[[], None],
    ) -> None:
        """ADR 0130: lease while the runner's admission says there is room, and run each job on its own thread, with
        its own Worker (lease, heartbeat). The main thread leases, reaps the finished jobs and applies what run() does
        for each kind of failure; it never runs a job itself. A stop (should_stop) takes no new lease and waits for
        every running job, as it waits for the one job in hand otherwise. A fatal error (a refused result key, an
        unsupported prompt version, a bug, a 401) stops leasing, lets the other jobs finish, then is raised."""
        done: queue.SimpleQueue[tuple[str, str, Worker, Outcome | BaseException]] = (
            queue.SimpleQueue()
        )
        # Keyed by lease token, not job id: a lease lost to a sleep or a stall leaves its thread running while the
        # broker may hand the same job out again, and that second lease must never be mistaken for the first.
        threads: dict[str, threading.Thread] = {}
        job_ids: dict[str, str] = {}  # lease token -> job id, for the threads in `threads`
        fatal: list[BaseException] = []
        pause_until = (
            0.0  # no lease before this (clock time): a failing job's backoff, a setup fault's pause
        )

        def run_job(w: Worker, asked: int) -> None:
            assert w.lease is not None
            token, job_id = w.lease.lease_token, w.lease.job.job_id
            try:
                result: Outcome | BaseException = w._run_leased(asked)
            except BaseException as e:  # noqa: BLE001 - handed to the main thread, which decides
                result = e
            done.put((token, job_id, w, result))

        def pause(seconds: float) -> None:
            nonlocal pause_until
            pause_until = max(pause_until, self.clock() + seconds)

        def reap() -> None:
            while True:
                try:
                    token, job_id, w, res = done.get_nowait()
                except queue.Empty:
                    return
                threads.pop(token, None)
                job_ids.pop(token, None)
                admission.end(
                    job_id
                )  # a job id runs once at a time here (a duplicate lease is given back)
                if not isinstance(res, BaseException):
                    on_outcome(res)
                    backoff.reset()
                    continue

                def leased(e: BaseException, w: Worker = w) -> None:
                    if w.leased:
                        on_outcome("failed" if isinstance(e, GAVE_UP) else "ran")

                if isinstance(res, LeaseLost):
                    log.warning("lease lost on %s; moving on", res)
                    leased(res)
                    backoff.reset()
                elif isinstance(res, ResultRejected):
                    log.error("broker refused the result key for job %s; stopping", res.job_id)
                    fatal.append(res)
                elif isinstance(res, JobFailed):
                    log.warning("job reported failed (%s); moving on", res.reason)
                    leased(res)
                    pause(max(backoff.next_delay(), res.pause_seconds))
                elif isinstance(
                    res, InvalidResult | InvalidInput | UploadRefused | ResultNotAccepted
                ):
                    log.warning("job not completed, lease left to expire: %s", res)
                    leased(res)
                    pause(backoff.next_delay())
                elif isinstance(res, ReleaseLease):
                    pause(backoff.next_delay())  # given back, not an outcome
                elif isinstance(res, TransientError):
                    log.warning("broker unavailable: %s", res)
                    leased(res)
                    pause(backoff.next_delay())
                else:
                    fatal.append(res)  # a SystemExit, a bug: stop loudly, once the others are done

        try:
            while not should_stop() and not fatal:
                reap()
                if fatal or should_stop():
                    break
                if threads:
                    on_activity()  # a running job is activity: --idle-exit must not count it as idle
                if self.clock() < pause_until:
                    sleep(POOL_POLL_SECONDS)
                    continue
                if not admission.admit():
                    on_outcome(None)
                    sleep(POOL_POLL_SECONDS)
                    continue
                w = self._sibling()
                asked = time.time_ns()
                try:
                    w.lease = self.broker.lease()
                except TransientError as e:
                    log.warning("broker unavailable: %s", e)
                    sleep(backoff.next_delay())
                    continue
                if w.lease is None:
                    on_outcome(None)
                    sleep(backoff.next_delay())
                    continue
                backoff.reset()
                on_activity()  # a lease arrived
                job_id, token = w.lease.job.job_id, w.lease.lease_token
                if job_id in job_ids.values():
                    # The same job again while this worker still runs the first lease of it (that lease was lost, say
                    # after the laptop slept, and its thread has not noticed yet). Never run it twice: give it back.
                    log.warning(
                        "job leased again while still running here; giving it back",
                        extra={"job_id": job_id},
                    )
                    try:
                        self.broker.release(w.lease)
                    except (LeaseLost, TransientError) as e:
                        log.warning("could not give the duplicate lease back: %s", type(e).__name__)
                    sleep(POOL_POLL_SECONDS)
                    continue
                admission.begin(job_id)
                t = threading.Thread(
                    target=run_job, args=(w, asked), name=f"job-{job_id}", daemon=True
                )
                threads[token] = t
                job_ids[token] = job_id
                t.start()
        finally:
            if threads:  # an agent job can run 20+ minutes: say what the stop waits for, so it does not look hung
                log.warning(
                    "stopping: waiting for %d running job(s) to finish (%s); a second Ctrl+C abandons them and "
                    "their leases expire",
                    len(threads),
                    ", ".join(sorted(job_ids[t] for t in threads)),
                )
            while threads:  # a stop, or a fatal error: the jobs in hand finish first
                for t in list(threads.values()):
                    t.join(timeout=0.2)
                reap()
        if fatal:
            raise fatal[0]
