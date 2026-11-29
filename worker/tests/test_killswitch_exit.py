"""The kill switch stops every worker (ADR 0033, Q113).

When the switch trips it removes public access from the broker, and Google's front end then answers every request
with a 403 before the broker sees it. The worker must treat that as fatal and exit: that exit is what ends a Cloud
Run job task (and its bill), a Colab batch or a PC run. If a 403 were ever retried like a 503, a cut-off worker would
back off and poll until its timeout instead.
"""

import time

import httpx
import pytest
from fakes import FakeStore, declares
from fleet_worker.backoff import Backoff
from fleet_worker.http_broker import HttpBroker
from fleet_worker.loop import Worker


def forbidden(request: httpx.Request) -> httpx.Response:
    # The shape of Google's front-end refusal: HTML, not the broker's JSON error body.
    return httpx.Response(
        403, headers={"content-type": "text/html"}, text="<html>Error: Forbidden</html>"
    )


def lease_body(ttl: float) -> dict:
    return {
        "job_id": "j0",
        "input_sha256": "a" * 64,
        "model": "m",
        "prompt_version": "v1",
        "lease_token": "t",
        "ttl_seconds": ttl,
        "attempts": 1,
    }


def worker_for(routes, runner, poll=1.0):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return routes[request.url.path](request)

    client = httpx.Client(base_url="http://broker", transport=httpx.MockTransport(handler))
    broker = HttpBroker(client, {"v1"}, {"m"}, clock=time.monotonic, allow_http=True)
    store = FakeStore()
    worker = Worker(
        broker, store, declares(runner, "v1", models=("m",)), heartbeat_poll_seconds=poll
    )
    return worker, store, calls


def run_bounded(worker, max_sleeps=5):
    """Run as a live worker would; stop after max_sleeps back-offs so a retried 403 ends the test, not CI."""
    sleeps: list[float] = []
    worker.run(
        should_stop=lambda: len(sleeps) >= max_sleeps,
        sleep=sleeps.append,
        backoff=Backoff(base=1, cap=60, rng=lambda: 1.0),
    )
    return sleeps


def test_an_idle_worker_exits_on_the_first_403():
    worker, _, calls = worker_for({"/lease": forbidden}, lambda job, keepalive: b"ok")
    with pytest.raises(httpx.HTTPStatusError) as e:
        run_bounded(worker)
    assert e.value.response.status_code == 403
    assert calls == ["/lease"]  # no back-off and retry: one refusal is enough


def test_a_403_on_the_heartbeat_stops_the_worker_after_the_current_job():
    ran = []

    def runner(job, keepalive):  # one long model call that never calls keepalive
        time.sleep(0.5)
        ran.append(job.job_id)
        return b"done"

    # One lease (renewal due after 0.2 s), then an empty queue.
    leases = [httpx.Response(200, json=lease_body(ttl=0.3))]
    routes = {
        "/lease": lambda r: leases.pop() if leases else httpx.Response(204),
        "/heartbeat": forbidden,
        "/complete": lambda r: httpx.Response(200),  # reachable only if the 403 were swallowed
    }
    worker, store, calls = worker_for(routes, runner, poll=0.02)
    with pytest.raises(httpx.HTTPStatusError) as e:
        run_bounded(worker)
    assert e.value.response.status_code == 403
    assert ran == ["j0"]  # the job in hand finished
    assert calls.count("/lease") == 1  # and no second job was claimed
    assert "/complete" not in calls
    assert store.data == {}  # a 403 is not a lost lease: no result is kept for another holder


def test_a_403_on_complete_is_not_retried():
    routes = {
        "/lease": lambda r: httpx.Response(200, json=lease_body(ttl=60)),
        "/complete": forbidden,
    }
    worker, _, calls = worker_for(routes, lambda job, keepalive: b"ok")
    with pytest.raises(httpx.HTTPStatusError) as e:
        run_bounded(worker)
    assert e.value.response.status_code == 403
    assert calls.count("/complete") == 1
