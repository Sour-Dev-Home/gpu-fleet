"""--idle-exit and --stop-claiming-after (Q105): generic exit flags, an injected clock."""

import logging

import pytest
from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker import cli
from fleet_worker.backoff import Backoff
from fleet_worker.exit_policy import ExitPolicy, parse_duration
from fleet_worker.loop import Worker
from fleet_worker.protocol import Job, Lease

TOKEN = "test-worker-token-0123456789abcdefghij"  # a test value, not a secret
ENV = {"FLEET_BROKER_URL": "http://127.0.0.1:8000", "FLEET_WORKER_TOKEN": TOKEN}


def lease_for(n: int) -> Lease:
    return Lease(Job(f"j{n}", f"{n:064x}", "m", "v1"), "t", 60, 1000.0)


# --- parse_duration ---


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("90s", 90), ("15m", 900), ("11h", 39600), (" 2m ", 120), ("1.5h", 5400)],
)
def test_parse_duration(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "15", "m", "0s", "-5m", "1d", "15 min", "abc"])
def test_parse_duration_rejects_the_rest(text):
    with pytest.raises(ValueError, match="duration"):
        parse_duration(text)


# --- ExitPolicy ---


def test_off_by_default():
    clock = FakeClock()
    policy = ExitPolicy(clock=clock)
    clock.advance(10**7)
    assert not policy.should_stop()
    assert policy.reason is None


def test_idle_exit_after_no_lease():
    clock = FakeClock()
    policy = ExitPolicy(idle_exit=900, clock=clock)
    clock.advance(899)
    assert not policy.should_stop()
    clock.advance(1)
    assert policy.should_stop()
    assert policy.reason == "idle for 15m"


def test_a_lease_resets_the_idle_clock():
    clock = FakeClock()
    policy = ExitPolicy(idle_exit=900, clock=clock)
    clock.advance(800)
    policy.record("ran")
    clock.advance(800)
    assert not policy.should_stop()
    clock.advance(100)
    assert policy.should_stop()


def test_empty_polls_do_not_reset_the_idle_clock():
    clock = FakeClock()
    policy = ExitPolicy(idle_exit=900, clock=clock)
    clock.advance(899)
    policy.record(None)
    clock.advance(1)
    assert policy.should_stop()


def test_stop_claiming_after_uptime_even_when_busy():
    clock = FakeClock()
    policy = ExitPolicy(stop_claiming_after=39600, idle_exit=900, clock=clock)
    for _ in range(11):
        clock.advance(3599)
        policy.record("ran")  # busy: never idle
        assert not policy.should_stop()
    clock.advance(39600 - 11 * 3599)
    policy.record("ran")
    assert policy.should_stop()
    assert policy.reason == "stop-claiming-after 11h reached"


# --- through the worker loop ---


def make(leases, runner, policy_kwargs):
    clock, store = FakeClock(), FakeStore()
    broker = FakeBroker(leases, store, clock)
    worker = Worker(broker, store, declares(runner, "v1"), clock)
    policy = ExitPolicy(clock=clock, **policy_kwargs)
    return worker, broker, clock, policy


def run(worker, policy, clock, sleeps):
    def sleep(seconds):
        sleeps.append(seconds)
        clock.advance(seconds)
        assert len(sleeps) < 1000, "the worker never exited"  # a broken policy must not hang

    worker.run(
        should_stop=policy.should_stop,
        sleep=sleep,
        backoff=Backoff(base=60, cap=60, rng=lambda: 1.0),
        on_outcome=policy.record,
    )


def test_idle_exit_ends_the_loop_after_the_queue_stays_empty():
    worker, _, clock, policy = make([], lambda j, k: b"ok", {"idle_exit": 900})
    sleeps: list[float] = []
    run(worker, policy, clock, sleeps)
    assert policy.reason == "idle for 15m"
    assert sum(sleeps) == 900  # 15 empty polls of 60 s


def test_job_in_progress_at_the_deadline_completes_and_is_reported():
    clock_box = {}

    def runner(job, keepalive):
        clock_box["clock"].advance(7200)  # the job runs past the deadline
        return b"result"

    worker, broker, clock, policy = make(
        [lease_for(1), lease_for(2)], runner, {"stop_claiming_after": 3600}
    )
    clock_box["clock"] = clock
    run(worker, policy, clock, [])
    assert [le.job.job_id for le, _ in broker.completed] == ["j1"]  # reported
    assert len(worker.store.data) == 1
    assert [le.job.job_id for le in broker.leases] == ["j2"]  # j2 never claimed
    assert policy.reason == "stop-claiming-after 1h reached"


@pytest.mark.parametrize("failure", ["invalid_result", "lease_lost", "invalid_input"])
def test_a_long_job_that_fails_does_not_make_the_worker_idle(failure):
    from fleet_worker.loop import InvalidInput, LeaseLost

    clock_box = {}

    def runner(job, keepalive):
        clock_box["clock"].advance(1800)  # longer than --idle-exit
        if failure == "lease_lost":
            raise LeaseLost(job.job_id)
        if failure == "invalid_input":
            raise InvalidInput(job.job_id)
        return b""  # InvalidResult: empty output

    worker, broker, clock, policy = make([lease_for(1)], runner, {"idle_exit": 900})
    clock_box["clock"] = clock
    sleeps: list[float] = []
    run(worker, policy, clock, sleeps)
    assert broker.completed == []
    # a lease arrived: idle counts from then on, not from before the job
    assert sum(sleeps) >= 900 - 60
    assert policy.reason == "idle for 15m"
    assert clock.now - 1000.0 >= 1800 + 900 - 60


def test_a_long_job_does_not_count_as_idle():
    clock_box = {}

    def runner(job, keepalive):
        clock_box["clock"].advance(1800)  # longer than --idle-exit
        return b"result"

    worker, broker, clock, policy = make([lease_for(1)], runner, {"idle_exit": 900})
    clock_box["clock"] = clock
    sleeps: list[float] = []
    run(worker, policy, clock, sleeps)
    assert len(broker.completed) == 1
    assert sum(sleeps) == 900  # idle counted from the job's end, not from the start


# --- cli ---


def test_cli_flags_and_env(monkeypatch):
    cfg = cli.Config(ENV | {"FLEET_IDLE_EXIT": "5m"}, ["--stop-claiming-after", "11h"])
    assert (cfg.idle_exit, cfg.stop_claiming_after) == (300, 39600)
    cfg = cli.Config(ENV | {"FLEET_IDLE_EXIT": "5m"}, ["--idle-exit", "90s"])
    assert cfg.idle_exit == 90  # the flag wins over the env
    cfg = cli.Config(ENV, [])
    assert (cfg.idle_exit, cfg.stop_claiming_after) == (None, None)  # off by default


def test_cli_rejects_a_bad_duration():
    with pytest.raises(SystemExit, match="idle-exit"):
        cli.Config(ENV, ["--idle-exit", "soon"])


def test_main_logs_the_exit_reason(monkeypatch, caplog):
    from types import SimpleNamespace

    class Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

    seen = {}
    runner = SimpleNamespace(prompt_versions={"echo-v1"}, models={"echo"})

    def fake_run(should_stop, sleep, on_outcome):
        seen["stop_at_start"] = should_stop()

    fake = SimpleNamespace(runner=runner, run=fake_run)
    monkeypatch.setattr(cli.jsonlog, "setup", lambda: None)
    monkeypatch.setattr(cli.Stopper, "install", lambda self: None)
    monkeypatch.setattr(cli, "build", lambda config, metrics: (fake, Ctx()))
    monkeypatch.setattr(cli.telemetry, "setup_metrics", lambda e, i: (object(), lambda: None))
    monkeypatch.setattr(cli.telemetry, "setup", lambda e, i: lambda: None)

    def stop_now(self):
        self.reason = "idle for 1m"
        return True

    monkeypatch.setattr(cli.ExitPolicy, "should_stop", stop_now)
    with caplog.at_level(logging.INFO, logger="fleet_worker"):
        assert cli.main(ENV, ["--idle-exit", "1m"]) == 0
    assert seen["stop_at_start"] is True
    assert any("exiting: idle for 1m" in r.getMessage() for r in caplog.records)


def test_entry_passes_sys_argv_flags_to_main(monkeypatch):
    seen = {}

    def fake_main(env, argv):
        seen["argv"] = list(argv)
        seen["cfg"] = cli.Config(ENV, argv)
        return 0

    monkeypatch.setattr(cli, "main", fake_main)
    monkeypatch.setattr(cli.sys, "argv", ["fleet-worker", "--idle-exit", "15m"])
    assert cli.entry() == 0
    assert seen["argv"] == ["--idle-exit", "15m"]
    assert seen["cfg"].idle_exit == 900
