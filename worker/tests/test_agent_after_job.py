"""ADR 0124: a profile's after_job commands run after each job, once, and never change its outcome."""

import json
import logging
import sys
import threading

import pytest
from agent_fixtures import brief_bytes, make_repo, sha, write_profiles
from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker.agent import runner as agent_runner
from fleet_worker.agent.profile import BadProfiles, ProfileSource, load_profiles_from_bytes
from fleet_worker.agent.runner import make_agent
from fleet_worker.loop import JobFailed, LeaseLost, Worker
from fleet_worker.protocol import Job, Lease
from test_agent_profile_reload import doc_of, rewrite
from test_agent_runner import PR, env, make_runner  # noqa: F401 - env is a fixture
from test_agent_runner import run as run_job

OK = [sys.executable, "-c", "pass"]
EXIT3 = [sys.executable, "-c", "import sys; sys.exit(3)"]
NOPE = ["no-such-tool-0b1c", "--version"]
SLOW = [sys.executable, "-c", "import time; time.sleep(60)"]
SECRET_OUT = [sys.executable, "-c", "print('SECRET-' + 'OUTPUT'); import sys; sys.exit(4)"]


def run(runner, raw: bytes, job_id="agent-0123"):
    """The job, then what the loop does once the result is delivered (ADR 0124)."""
    try:
        return run_job(runner, raw, job_id)
    finally:
        runner.after_delivery(Job(job_id, sha(raw), "claude-sonnet", "agent-v1"))


def doc(after_job) -> bytes:
    prof = {"repo": "r", "worktrees": "w", "claude_config_dir": "c"}
    if after_job is not ...:
        prof["after_job"] = after_job
    return json.dumps({"profiles": {"demo": prof}}).encode()


def test_after_job_parses_and_defaults_to_empty():
    assert load_profiles_from_bytes(doc(...))["demo"].after_job == ()
    got = load_profiles_from_bytes(doc([["dotnet", "build-server", "shutdown"], ["a"]]))
    assert got["demo"].after_job == (("dotnet", "build-server", "shutdown"), ("a",))


@pytest.mark.parametrize("bad", ["dotnet", [["ok"], "x"], [[]], [[1]], [[""]], {"a": 1}])
def test_a_bad_after_job_names_the_profile_and_field(bad):
    with pytest.raises(BadProfiles, match=r"profile demo: after_job"):
        load_profiles_from_bytes(doc(bad))


class Spy:
    """Records, in order, the hand-back being written and each run_command call."""

    def __init__(self, monkeypatch) -> None:
        self.events: list = []
        real_run, real_hand = agent_runner.run_command, agent_runner._handback

        def run_command(cmd, stdin, cwd, env_, seconds):
            self.events.append(("run", list(cmd), cwd, seconds))
            return real_run(cmd, stdin, cwd, env_, seconds)

        def handback(*a, **k):
            self.events.append(("handback",))
            return real_hand(*a, **k)

        monkeypatch.setattr(agent_runner, "run_command", run_command)
        monkeypatch.setattr(agent_runner, "_handback", handback)

    def after(self, argv):
        i = self.events.index(("handback",))
        return [e for e in self.events[i + 1 :] if e[0] == "run" and e[1] == list(argv)]


def infos(caplog):
    return [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.INFO and "after-job" in r.getMessage()
    ]


def warns(caplog):
    return [
        r.getMessage()
        for r in caplog.records
        if r.levelno == logging.WARNING and "after-job" in r.getMessage()
    ]


def test_commands_run_in_order_after_a_done_hand_back_in_the_worktree(env, monkeypatch, caplog):  # noqa: F811
    one, two = [*OK, "one"], [*OK, "two"]
    runner, _repo, base = make_runner(env, monkeypatch, after_job=[one, two])
    spy = Spy(monkeypatch)
    with caplog.at_level(logging.INFO):
        hb = run(runner, brief_bytes(base))
    assert hb["outcome"] == "done"
    first, second = spy.after(one), spy.after(two)
    assert len(first) == len(second) == 1
    assert spy.events.index(first[0]) < spy.events.index(second[0])
    assert first[0][2] == env / "wt" / "agent-0123" and first[0][3] == 30.0
    assert infos(caplog) == ["after-job: profile demo: 2 of 2 commands ran ok"]


def test_commands_run_after_a_failed_job(env, monkeypatch):  # noqa: F811
    runner, _repo, base = make_runner(env, monkeypatch, mode="crash", after_job=[OK])
    spy = Spy(monkeypatch)
    assert run(runner, brief_bytes(base))["outcome"] == "failed"
    assert len(spy.after(OK)) == 1


def test_commands_run_after_a_setup_failure_though_the_worktree_is_gone(env, monkeypatch, caplog):  # noqa: F811
    runner, repo, base = make_runner(env, monkeypatch, preflight=[EXIT3], after_job=[OK])
    spy = Spy(monkeypatch)
    with caplog.at_level(logging.INFO):
        hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "setup")
    (ran,) = spy.after(OK)
    assert ran[2] == repo  # the discarded worktree is not the cwd: the repo is
    assert infos(caplog) == ["after-job: profile demo: 1 of 1 commands ran ok"]


@pytest.mark.parametrize("bad", [EXIT3, NOPE, SECRET_OUT])
def test_a_failing_command_warns_without_output_and_changes_nothing(env, monkeypatch, caplog, bad):  # noqa: F811
    runner, _repo, base = make_runner(env, monkeypatch, after_job=[bad, OK])
    spy = Spy(monkeypatch)
    with caplog.at_level(logging.INFO):
        hb = run(runner, brief_bytes(base))
    assert hb["outcome"] == "done" and hb["reason"] is None
    assert len(spy.after(OK)) == 1  # the next command still ran
    (w,) = warns(caplog)
    assert bad[0] in w and "SECRET-OUTPUT" not in w
    assert infos(caplog) == ["after-job: profile demo: 1 of 2 commands ran ok"]
    assert "SECRET-OUTPUT" not in caplog.text


def test_a_timeout_warns_and_is_bounded(env, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(agent_runner, "AFTER_JOB_SECONDS", 0.5)
    runner, _repo, base = make_runner(env, monkeypatch, after_job=[SLOW])
    with caplog.at_level(logging.INFO):
        hb = run(runner, brief_bytes(base))
    assert hb["outcome"] == "done"
    (w,) = warns(caplog)
    assert "timed out" in w


def test_the_limit_is_thirty_seconds():
    assert agent_runner.AFTER_JOB_SECONDS == 30.0


def test_a_hot_reload_mid_job_does_not_change_that_jobs_commands(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(env)
    path = write_profiles(env / "profiles.json", repo, env, after_job=[[*OK, "old"]])
    runner = make_agent(ProfileSource(path), pr_lookup=lambda wt, branch: PR, worker_name="laptop")
    spy = Spy(monkeypatch)
    real_hand = agent_runner._handback

    def edit_then_handback(*a, **k):
        d = doc_of(path)
        d["profiles"]["demo"]["after_job"] = [[*OK, "new"]]
        rewrite(path, d)
        return real_hand(*a, **k)

    monkeypatch.setattr(agent_runner, "_handback", edit_then_handback)
    run(runner, brief_bytes(base), "agent-0001")
    assert [
        e[1][-1]
        for e in spy.events
        if e[0] == "run" and e[1][:3] == OK[:3] and e[1][-1] in ("old", "new")
    ] == ["old"]


def test_it_is_skipped_while_another_agent_job_is_running(env, monkeypatch, caplog):  # noqa: F811
    runner, _repo, base = make_runner(env, monkeypatch, after_job=[OK])
    spy = Spy(monkeypatch)
    raw = brief_bytes(base)
    inside, release = threading.Event(), threading.Event()

    def slow_fetch(dest):
        inside.set()
        assert release.wait(30)
        dest.write_bytes(raw)

    other_job = Job("agent-0002", sha(raw), "claude-sonnet", "agent-v1")
    other = threading.Thread(target=lambda: runner(other_job, lambda: None, fetch_input=slow_fetch))
    other.start()
    try:
        assert inside.wait(30)
        with caplog.at_level(logging.INFO):
            assert run(runner, raw)["outcome"] == "done"
        assert spy.after(OK) == []
        assert infos(caplog) == ["after-job: profile demo: skipped, another agent job is running"]
    finally:
        release.set()
        other.join(60)
    # skipped clean-ups are not replayed; the job that is delivered last runs its own
    assert spy.after(OK) == []
    runner.after_delivery(other_job)
    assert len(spy.after(OK)) == 1


def test_a_bad_brief_that_never_reached_a_worktree_runs_nothing(env, monkeypatch):  # noqa: F811
    runner, _repo, _base = make_runner(env, monkeypatch, after_job=[OK])
    spy = Spy(monkeypatch)
    with pytest.raises(Exception):  # noqa: B017 - JobFailed bad_input
        run(runner, b"{}")
    assert [e for e in spy.events if e[0] == "run"] == []


# --- through the loop: the clean-up comes after delivery (ADR 0124) ---


class AgentStore(FakeStore):
    def __init__(self, raw: bytes) -> None:
        super().__init__()
        self.raw = raw

    def fetch_input_to(self, dest) -> None:
        dest.write_bytes(self.raw)


class OrderBroker(FakeBroker):
    def __init__(self, leases, store, clock, events: list) -> None:
        super().__init__(leases, store, clock)
        self.events = events

    def complete(self, lease, result_key) -> None:
        super().complete(lease, result_key)
        self.events.append(("complete",))

    def fail(self, lease, reason, detail, retryable) -> None:
        super().fail(lease, reason, detail, retryable)
        self.events.append(("fail", reason))


def worker_for(runner, base, spy_events: list, *, broker_cls=OrderBroker):
    raw = brief_bytes(base)
    job = Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1")
    clock, store = FakeClock(), AgentStore(raw)
    lease = Lease(job=job, lease_token="t", ttl_seconds=3600.0, received_at=clock())
    broker = broker_cls([lease], store, clock, spy_events)
    return Worker(broker, store, runner, clock), broker


def after_events(spy, argv):
    return [i for i, e in enumerate(spy.events) if e[0] == "run" and e[1] == list(argv)]


def test_the_commands_run_after_complete_has_been_called(env, monkeypatch):  # noqa: F811
    runner, _repo, base = make_runner(env, monkeypatch, after_job=[OK])
    spy = Spy(monkeypatch)
    worker, broker = worker_for(runner, base, spy.events)
    assert worker.run_once() == "ran"
    (ran,) = after_events(spy, OK)
    assert spy.events.index(("complete",)) < ran
    assert len(broker.completed) == 1


def test_a_hung_command_cannot_hold_back_the_delivery(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(agent_runner, "AFTER_JOB_SECONDS", 0.5)
    runner, _repo, base = make_runner(env, monkeypatch, after_job=[SLOW])
    spy = Spy(monkeypatch)
    seen_at_start: list = []
    real_run = agent_runner.run_command

    def watching(cmd, stdin, cwd, env_, seconds):
        if (
            list(cmd) == SLOW
        ):  # the moment the clean-up starts, the result must already be delivered
            seen_at_start.append(list(spy.events))
        return real_run(cmd, stdin, cwd, env_, seconds)

    monkeypatch.setattr(agent_runner, "run_command", watching)
    worker, broker = worker_for(runner, base, spy.events)
    assert worker.run_once() == "ran"
    assert ("complete",) in seen_at_start[0] and len(broker.completed) == 1


@pytest.mark.parametrize("mode", ["usage-limit", "not-started"])
def test_a_raising_job_is_reported_then_cleaned_up_and_still_raises(env, monkeypatch, mode):  # noqa: F811
    runner, _repo, base = make_runner(
        env, monkeypatch, mode="usage-limit" if mode == "usage-limit" else "ok",
        usage_pause_minutes=30, usage_max_wait_minutes=60, after_job=[OK],
    )  # fmt: skip
    monkeypatch.setattr(agent_runner, "_sleep", lambda s: None)
    spy = Spy(monkeypatch)
    if mode == "not-started":
        real = agent_runner.run_command

        def refuse_claude(cmd, stdin, cwd, env_, seconds):
            if stdin:  # only claude gets a prompt on stdin
                raise PermissionError("not executable")
            return real(cmd, stdin, cwd, env_, seconds)

        monkeypatch.setattr(agent_runner, "run_command", refuse_claude)
    worker, broker = worker_for(runner, base, spy.events)
    with pytest.raises(JobFailed):
        worker.run_once()
    assert len(broker.failed) == 1 and broker.completed == []
    (ran,) = after_events(spy, OK)
    assert spy.events.index(("fail", broker.failed[0][1])) < ran


def test_delivery_that_fails_still_gets_its_clean_up(env, monkeypatch):  # noqa: F811
    runner, _repo, base = make_runner(env, monkeypatch, after_job=[OK])
    spy = Spy(monkeypatch)
    worker, broker = worker_for(runner, base, spy.events)

    def refused(lease, key):
        raise LeaseLost("agent-0123")

    broker.complete = refused
    with pytest.raises(LeaseLost):
        worker.run_once()
    assert len(after_events(spy, OK)) == 1


def test_a_target_without_the_hook_is_unaffected():
    clock, store = FakeClock(), FakeStore()
    job = Job("j1", "a" * 64, "m", "v1")
    lease = Lease(job=job, lease_token="t", ttl_seconds=60.0, received_at=clock())
    broker = FakeBroker([lease], store, clock)
    plain = declares(lambda job, keepalive: b"ok", "v1")
    assert Worker(broker, store, plain, clock).run_once() == "ran"


def test_a_clean_up_that_raises_is_logged_and_changes_nothing(env, monkeypatch, caplog):  # noqa: F811
    runner, _repo, base = make_runner(env, monkeypatch, after_job=[OK])
    spy = Spy(monkeypatch)
    worker, broker = worker_for(runner, base, spy.events)

    def boom(*a, **k):
        raise RuntimeError("SECRET-DETAIL")

    monkeypatch.setattr(agent_runner, "run_after_job", boom)
    with caplog.at_level(logging.WARNING):
        assert worker.run_once() == "ran"
    assert len(broker.completed) == 1
    assert len([r for r in caplog.records if "clean-up failed" in r.getMessage()]) == 1
    assert "SECRET-DETAIL" not in caplog.text
