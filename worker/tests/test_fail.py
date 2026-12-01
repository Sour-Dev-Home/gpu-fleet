"""A runner reports a failure it understands (Q151): JobFailed -> POST /fail, and the worker moves on."""

import json
import logging

import httpx
import pytest
from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker.backoff import Backoff
from fleet_worker.http_broker import HttpBroker
from fleet_worker.loop import JobFailed, LeaseLost, TransientError, Worker
from fleet_worker.protocol import Job, Lease

JOB = Job("j0", "a" * 64, "m", "v1")


def lease(clock: float = 1000.0) -> Lease:
    return Lease(JOB, "tok", 60, clock)


# --- JobFailed ---


def test_job_failed_keeps_reason_detail_and_retryable():
    e = JobFailed("oom", "code=500", retryable=True)
    assert (e.reason, e.detail, e.retryable) == ("oom", "code=500", True)


def test_job_failed_refuses_an_unknown_reason():
    with pytest.raises(ValueError):
        JobFailed("because", "x", retryable=True)


def test_job_failed_detail_is_printable_ascii_and_at_most_200_chars():
    e = JobFailed("bad_output", "café\nline " + "x" * 500, retryable=True)
    assert len(e.detail) == 200
    assert all(" " <= c <= "~" for c in e.detail)


# --- HttpBroker.fail ---


def http_broker(handler) -> HttpBroker:
    client = httpx.Client(base_url="http://broker", transport=httpx.MockTransport(handler))
    return HttpBroker(client, {"v1"}, {"m"}, allow_http=True)


def test_fail_posts_the_contract_body_and_accepts_204():
    seen = []

    def handler(request):
        seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(204)

    http_broker(handler).fail(lease(), "bad_input", "frames=0", False)
    assert seen == [
        (
            "/fail",
            {
                "job_id": "j0",
                "lease_token": "tok",
                "reason": "bad_input",
                "detail": "frames=0",
                "retryable": False,
            },
        )
    ]


def test_fail_409_is_lease_lost_like_heartbeat_and_complete():
    b = http_broker(lambda r: httpx.Response(409))
    with pytest.raises(LeaseLost):
        b.fail(lease(), "oom", "x", True)


def test_fail_5xx_is_transient():
    b = http_broker(lambda r: httpx.Response(503))
    with pytest.raises(TransientError):
        b.fail(lease(), "oom", "x", True)


def test_fail_404_from_an_older_broker_is_logged_and_the_lease_left_to_expire(caplog):
    b = http_broker(lambda r: httpx.Response(404))
    with caplog.at_level(logging.WARNING):
        b.fail(lease(), "oom", "x", True)  # does not raise
    assert "lease will expire" in caplog.text


def test_fail_other_4xx_is_an_error():
    b = http_broker(lambda r: httpx.Response(422))
    with pytest.raises(httpx.HTTPStatusError):
        b.fail(lease(), "oom", "x", True)


# --- the loop ---


def failing(exc: Exception):
    def runner(job, keepalive):
        raise exc

    return declares(runner, "v1")


def worker_for(runner):
    clock, store = FakeClock(), FakeStore()
    broker = FakeBroker([lease(clock())], store, clock)
    return Worker(broker, store, runner, clock, sleep=lambda s: None), broker, store


def test_a_failing_runner_gets_a_fail_call_with_its_reason_and_nothing_is_stored():
    worker, broker, store = worker_for(failing(JobFailed("oom", "n=3", retryable=True)))
    with pytest.raises(JobFailed):
        worker.run_once()
    assert [(r, d, t) for _, r, d, t in broker.failed] == [("oom", "n=3", True)]
    assert broker.failed[0][0].lease_token == "tok"
    assert store.puts == 0 and broker.completed == []


def test_run_moves_on_after_a_failed_job_and_does_not_crash():
    runs = []

    def runner(job, keepalive):
        runs.append(job.job_id)
        raise JobFailed("bad_input", "frames=0", retryable=False)

    declares(runner, "v1")
    clock, store = FakeClock(), FakeStore()
    broker = FakeBroker([lease(), lease()], store, clock)
    worker = Worker(broker, store, runner, clock, sleep=lambda s: None)
    polls = iter([False, False, False, True])
    worker.run(should_stop=lambda: next(polls), sleep=lambda s: None, backoff=Backoff())
    assert len(runs) == 2 and len(broker.failed) == 2


def test_a_refused_fail_is_lease_lost_and_the_worker_still_moves_on():
    runner = failing(JobFailed("oom", "x", retryable=True))
    worker, broker, _ = worker_for(runner)
    broker.refuse_fail = True
    polls = iter([False, True])
    worker.run(should_stop=lambda: next(polls), sleep=lambda s: None)  # no exception
    assert broker.failed == []


def test_the_fail_call_is_retried_when_the_broker_is_briefly_down():
    runner = failing(JobFailed("timeout", "x", retryable=True))
    worker, broker, _ = worker_for(runner)
    real, calls = broker.fail, []

    def flaky(*a):
        calls.append(1)
        if len(calls) == 1:
            raise TransientError("blip")
        real(*a)

    broker.fail = flaky
    with pytest.raises(JobFailed):
        worker.run_once()
    assert len(calls) == 2 and len(broker.failed) == 1
