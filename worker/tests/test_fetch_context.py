"""A runner that downloads its own input can read the job's context too (render chunks, ADR 0094). Pass 1, which
has no context, is called exactly as before."""

import httpx
import pytest
from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker import url_store
from fleet_worker.loop import InputMismatch, InputMissing, JobFailed, Worker
from fleet_worker.url_store import UrlStore
from test_url_store import CONTEXT, CTX_URL, HOST, JOB_CTX, FakeS3, FakeUploadBroker, lease, store


class UrlAndMemory:
    """The real UrlStore's fetch methods, with the in-memory result store behind it."""

    def __init__(self, url, mem):
        self.fetch_input_to, self.fetch_inputs = url.fetch_input_to, url.fetch_inputs
        self.fetch_context = url.fetch_context
        self.exists, self.put = mem.exists, mem.put


def ctx_store(s3):
    return store(s3, lse=lease(JOB_CTX, context_url=CTX_URL))


def test_fetch_context_returns_the_verified_bytes():
    s3 = FakeS3()
    assert ctx_store(s3).fetch_context() == CONTEXT
    assert [str(r.url) for r in s3.requests] == [CTX_URL]


def test_fetch_context_refuses_bytes_with_the_wrong_hash():
    with pytest.raises(InputMismatch):
        ctx_store(FakeS3(objects={CTX_URL: b"another story"})).fetch_context()


def test_a_job_without_a_context_has_none_to_fetch():
    with pytest.raises(InputMissing):
        store(FakeS3()).fetch_context()


def test_a_job_with_a_context_but_no_context_url_has_none_to_fetch():
    s3 = FakeS3()
    with pytest.raises(InputMissing):
        store(s3, lse=lease(JOB_CTX)).fetch_context()  # context_sha256 set, the lease has no URL
    assert s3.requests == []


def test_a_context_that_is_gone_is_bad_input_and_not_retried():
    class Gone(FakeS3):
        def __call__(self, request):
            self.requests.append(request)
            return httpx.Response(404)

    s3 = Gone()
    with pytest.raises(JobFailed) as e:
        ctx_store(s3).fetch_context()
    assert (e.value.reason, e.value.detail, e.value.retryable) == (
        "bad_input",
        "context gone (HTTP 404)",
        False,
    )
    assert len(s3.requests) == 1  # a 404 is not retried


def test_a_context_over_its_cap_is_bad_input(monkeypatch):
    monkeypatch.setattr(url_store, "MAX_CONTEXT_BYTES", 4)
    with pytest.raises(JobFailed) as e:
        ctx_store(FakeS3()).fetch_context()
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


class Cut(httpx.SyncByteStream):
    def __iter__(self):
        yield CONTEXT[:5]
        raise httpx.ReadError("cut")


def test_a_retried_context_download_starts_its_bytes_again():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, stream=Cut())
        return httpx.Response(200, content=CONTEXT)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    s = UrlStore(
        FakeUploadBroker(), lease(JOB_CTX, context_url=CTX_URL), http, HOST,
        sleep=lambda s: None, rng=lambda: 0.0,
    )  # fmt: skip
    assert s.fetch_context() == CONTEXT


def test_a_runner_that_wants_context_gets_fetch_context():
    s3, seen = FakeS3(), []

    def runner(job, keepalive, fetch_input=None, fetch_context=None):
        seen.append(fetch_context())
        return b"r"

    runner.wants_input = runner.wants_context = True
    declares(runner, "v1")
    clock, mem = FakeClock(), FakeStore()
    lse = lease(JOB_CTX, context_url=CTX_URL)
    worker = Worker(
        FakeBroker([lse], mem, clock), mem, runner, clock,
        url_store=lambda l: UrlAndMemory(store(s3, lse=l), mem),
    )  # fmt: skip
    assert worker.run_once() == "ran"
    assert seen == [CONTEXT]


def test_a_runner_that_wants_input_only_is_called_without_fetch_context():
    def runner(
        job, keepalive, fetch_input=None
    ):  # pass 1's signature: an extra keyword would be a TypeError
        return b"r"

    runner.wants_input = True
    declares(runner, "v1")
    clock, mem = FakeClock(), FakeStore()
    lse = lease(JOB_CTX, context_url=CTX_URL)
    worker = Worker(
        FakeBroker([lse], mem, clock), mem, runner, clock,
        url_store=lambda l: UrlAndMemory(store(FakeS3(), lse=l), mem),
    )  # fmt: skip
    assert worker.run_once() == "ran"
