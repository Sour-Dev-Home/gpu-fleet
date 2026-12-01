"""A runner that declares wants_input gets a way to download the verified input into a file of its own
(pass 1 decodes an mp4; echo and smoke never see the input, as before)."""

from pathlib import Path

import httpx
import pytest
from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker import url_store
from fleet_worker.loop import InputMismatch, InputMissing, JobFailed, Worker
from fleet_worker.protocol import Lease
from fleet_worker.url_store import UrlStore
from test_url_store import HOST, IN_URL, INPUT, JOB, FakeS3, FakeUploadBroker, lease, store


class UrlAndMemory:
    """The real UrlStore's fetch methods, with the in-memory result store behind it."""

    def __init__(self, url_store, mem):
        self.fetch_input_to, self.fetch_inputs = url_store.fetch_input_to, url_store.fetch_inputs
        self.exists, self.put = mem.exists, mem.put


def test_fetch_input_to_writes_the_verified_bytes_to_the_path(tmp_path):
    s3 = FakeS3()
    dest = tmp_path / "shot.mp4"
    store(s3).fetch_input_to(dest)
    assert dest.read_bytes() == INPUT
    assert [str(r.url) for r in s3.requests] == [IN_URL]


def test_fetch_input_to_refuses_bytes_with_the_wrong_hash(tmp_path):
    s3 = FakeS3(objects={IN_URL: b"something else"})
    with pytest.raises(InputMismatch):
        store(s3).fetch_input_to(tmp_path / "shot.mp4")


def test_a_runner_that_wants_input_downloads_it_once_through_fetch_input(tmp_path):
    s3 = FakeS3()
    seen = []

    def runner(job, keepalive, fetch_input=None):
        dest = tmp_path / "in.bin"
        fetch_input(dest)
        seen.append(dest.read_bytes())
        return b"result"

    runner.wants_input = True
    declares(runner, "v1")
    clock, mem = FakeClock(), FakeStore()
    lse = lease()
    broker = FakeBroker([lse], mem, clock)
    worker = Worker(
        broker, mem, runner, clock, url_store=lambda l: UrlAndMemory(store(s3, lse=l), mem)
    )
    assert worker.run_once() == "ran"
    assert seen == [INPUT]
    assert len(s3.requests) == 1  # not once for the check and again for the runner


def test_a_runner_without_wants_input_is_called_as_before():
    calls = []

    def runner(job, keepalive):
        calls.append(1)
        return b"r"

    declares(runner, "v1")
    clock, mem = FakeClock(), FakeStore()
    broker = FakeBroker([Lease(JOB, "t", 60, clock())], mem, clock)
    Worker(broker, mem, runner, clock).run_once()
    assert calls == [1]


def test_without_a_url_store_the_runner_gets_none_and_can_refuse():
    seen = []

    def runner(job, keepalive, fetch_input=None):
        seen.append(fetch_input)
        return b"r"

    runner.wants_input = True
    declares(runner, "v1")
    clock, mem = FakeClock(), FakeStore()
    broker = FakeBroker([Lease(JOB, "t", 60, clock())], mem, clock)
    Worker(broker, mem, runner, clock).run_once()
    assert seen == [None]


# --- an input that cannot be used is reported (bad_input), not left to expire ---


def test_an_input_gone_from_s3_is_bad_input_and_not_retryable(tmp_path):
    s3 = FakeS3(objects={})
    s3.objects.pop(IN_URL)  # 404: the 14-day footage expiry took it
    with pytest.raises(JobFailed) as e:
        store(s3).fetch_input_to(tmp_path / "shot.mp4")
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "404" in e.value.detail


def test_a_403_is_not_reported_as_a_gone_input(tmp_path):
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    with pytest.raises(InputMissing):  # an expired URL: the lease path, not a verdict on the file
        UrlStore(FakeUploadBroker(), lease(), http, HOST, sleep=lambda s: None).fetch_input_to(
            tmp_path / "shot.mp4"
        )


def test_a_download_over_the_byte_cap_stops_and_is_bad_input(tmp_path, monkeypatch):
    monkeypatch.setattr(url_store, "MAX_INPUT_BYTES", 10)
    s3 = FakeS3(objects={IN_URL: b"x" * 11})
    dest = tmp_path / "shot.mp4"
    with pytest.raises(JobFailed) as e:
        store(s3).fetch_input_to(dest)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert dest.stat().st_size <= 10  # stopped at the cap, not after the whole body


def test_a_download_exactly_at_the_cap_is_fine(tmp_path, monkeypatch):
    monkeypatch.setattr(url_store, "MAX_INPUT_BYTES", len(INPUT))
    store(FakeS3()).fetch_input_to(tmp_path / "shot.mp4")


def test_the_cap_matches_the_brokers_footage_limit():
    assert url_store.MAX_INPUT_BYTES == 200 * 1024 * 1024


def test_a_gone_input_makes_the_worker_report_bad_input_to_the_broker():
    s3 = FakeS3()
    s3.objects.pop(IN_URL)

    def runner(job, keepalive, fetch_input=None):
        fetch_input(Path("never-written.mp4"))
        return b"result"

    runner.wants_input = True
    declares(runner, "v1")
    clock, mem = FakeClock(), FakeStore()
    lse = lease()
    broker = FakeBroker([lse], mem, clock)
    worker = Worker(
        broker, mem, runner, clock, url_store=lambda l: UrlAndMemory(store(s3, lse=l), mem)
    )
    with pytest.raises(JobFailed):
        worker.run_once()
    assert [(r, rt) for _, r, _, rt in broker.failed] == [("bad_input", False)]
