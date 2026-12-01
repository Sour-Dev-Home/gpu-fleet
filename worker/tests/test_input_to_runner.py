"""A runner that declares wants_input gets a way to download the verified input into a file of its own
(pass 1 decodes an mp4; echo and smoke never see the input, as before)."""

import pytest
from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker.loop import InputMismatch, Worker
from fleet_worker.protocol import Lease
from test_url_store import IN_URL, INPUT, JOB, FakeS3, lease, store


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
