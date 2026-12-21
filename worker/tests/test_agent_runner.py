"""The agent runner (agent-v1, ADR 0117) against a fake `claude` and a throwaway git repo."""

import json
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git, make_repo, sha, write_profiles
from fakes import DeclaringBroker, FakeClock, FakeStore
from fleet_worker.agent import proc as agent_proc
from fleet_worker.agent import runner as agent_runner
from fleet_worker.agent import worktree
from fleet_worker.agent.profile import Profile, load_profiles
from fleet_worker.agent.runner import make_agent
from fleet_worker.agent.tailnet import FolderTailnet, TailnetStore
from fleet_worker.loop import JobFailed, Worker
from fleet_worker.protocol import Job, Lease

PR = {"number": 7, "url": "https://github.invalid/o/r/pull/7", "auto_merge": True}


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("FLEET_WORKER_TOKEN", "not-for-the-agent-0123456789abcdef")
    return tmp_path


def make_runner(
    tmp_path, monkeypatch, mode="ok", clock=time.monotonic, pr_lookup=lambda wt, branch: PR, wall=None,
    pr_stop=lambda wt, branch, message: None, pr_list=lambda repo, job_id: [], **profile
):  # not `setup`: pytest reserves that name  # fmt: skip
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    repo, base = make_repo(tmp_path)
    profiles = load_profiles(write_profiles(tmp_path / "profiles.json", repo, tmp_path, **profile))
    extra = {"wall": wall} if wall else {}
    # no test asks the real gh: the job's PR list is empty unless a test says otherwise
    extra["pr_list"] = pr_list
    # nor the real gh stopping a PR (ADR 0140): a test of that passes its own `pr_stop`
    runner = make_agent(profiles, pr_lookup=pr_lookup, pr_stop=pr_stop, worker_name="laptop", clock=clock,
                        **extra)  # fmt: skip
    return runner, repo, base


class RunClock:
    """A clock the test moves: each claude call takes `claude_seconds`, each usage-limit sleep its full step. It
    records the time limit every run_command call was given."""

    def __init__(self, monkeypatch, claude_seconds: float) -> None:
        self.now, self.claude_seconds, self.given = 0.0, claude_seconds, []
        real = agent_runner.run_command

        def timed(cmd, stdin_text, cwd, env, seconds):
            self.given.append(seconds)
            ran = real(cmd, stdin_text, cwd, env, seconds)
            if stdin_text:  # claude gets the prompt on stdin; the hand-back checks get none
                self.now += self.claude_seconds
            return ran

        def sleep(step):
            self.now += step

        monkeypatch.setattr(agent_runner, "run_command", timed)
        monkeypatch.setattr(agent_runner, "_sleep", sleep)

    def __call__(self) -> float:
        return self.now


def run(runner, raw: bytes, job_id="agent-0123", model="claude-sonnet", prompt_version="agent-v2"):
    def fetch(dest):
        dest.write_bytes(raw)

    return json.loads(
        runner(Job(job_id, sha(raw), model, prompt_version), lambda: None, fetch_input=fetch)
    )


def calls(tmp_path):
    return [
        json.loads(line)
        for line in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    ]


def test_a_brief_runs_in_its_own_worktree_and_hands_back(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    hb = run(runner, brief_bytes(base))
    wt = env / "wt" / "agent-0123"
    assert git("rev-parse", "--abbrev-ref", "HEAD", cwd=wt) == "agent/agent-0123"
    assert {"started", "finished", "elapsed_seconds", "timeline"} <= set(
        hb
    )  # ADR 0130, ADR 0139; exact values in their own tests
    for key in ("started", "finished", "elapsed_seconds", "timeline"):
        del hb[key]
    assert hb == {
        "schema": "agent-handback-v1", "job_id": "agent-0123", "follow_up_of": None, "profile": "demo",
        "model": "claude-sonnet", "pr": {"number": 7, "url": PR["url"]}, "head_commit": git("rev-parse", "HEAD", cwd=wt),
        "auto_merge": True, "check": {"passed": True, "summary": "all green"},
        "stamp": {"needed": False, "stamped": True, "resumes": 0}, "denied_calls": [], "denied_tools": [],
        "report": "did the work", "session_id": hb["session_id"], "worker": "laptop", "usage_wait_minutes": 0,
        "outcome": "done", "reason": None,
    }  # fmt: skip
    (attempt,) = worktree.Registry(env / "wt" / "registry.json").attempts("agent-0123")
    assert (attempt["outcome"], attempt["pr"], attempt["session_id"]) == (
        "done",
        7,
        hb["session_id"],
    )
    uuid.UUID(hb["session_id"])
    assert hb["head_commit"] != base  # the agent's commit is on the worktree's branch


def test_the_hand_back_says_when_the_job_began_ended_and_how_long_it_took(env, monkeypatch):
    clock = RunClock(monkeypatch, claude_seconds=125)  # one claude call: 125 s on the job's clock
    wall = iter([1_800_000_000.0, 1_800_000_127.0, 1_800_000_127.0, 1_800_000_127.0])
    runner, _repo, base = make_runner(env, monkeypatch, clock=clock, wall=lambda: next(wall))
    hb = run(runner, brief_bytes(base))
    assert (hb["started"], hb["finished"], hb["elapsed_seconds"]) == (
        "2027-01-15T08:00:00+00:00",
        "2027-01-15T08:02:07+00:00",
        125.0,
    )


def test_the_hand_back_carries_the_timeline_with_the_workers_own_overhead(env, monkeypatch):
    lines = [
        {"type": "user", "timestamp": "2026-12-21T10:00:00.000Z", "message": {"content": [{"type": "text", "text": "x"}]}},
        {"type": "assistant", "timestamp": "2026-12-21T10:00:05.000Z",
         "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "dotnet build SECRET-MARKER"}}]}},
        {"type": "user", "timestamp": "2026-12-21T10:00:35.000Z",
         "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "SECRET-MARKER"}]}},
        {"type": "assistant", "timestamp": "2026-12-21T10:00:40.000Z", "message": {"content": [{"type": "text", "text": "done"}]}},
    ]  # fmt: skip
    log = env / "transcript.jsonl"
    log.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    monkeypatch.setenv("FAKE_CLAUDE_TRANSCRIPT", str(log))
    clock = RunClock(monkeypatch, claude_seconds=60)
    monkeypatch.setattr(
        agent_runner,
        "run_preflight",
        lambda profile, cwd: clock.__setattr__("now", clock.now + 3) or None,
    )
    monkeypatch.setattr(agent_runner, "run_checks", lambda profile, cwd, seconds=0: clock.__setattr__("now", clock.now + 7) or (True, ""))  # fmt: skip
    # the job began at 09:59:00 on the log's day; a follow-up's session log also holds the day before's job
    began = datetime(2026, 12, 21, 9, 59, tzinfo=UTC).timestamp()
    earlier = [
        {**x, "timestamp": x["timestamp"].replace("2026-12-21", "2026-12-20")} for x in lines
    ]
    log.write_text("\n".join(json.dumps(x) for x in [*earlier, *lines]) + "\n", encoding="utf-8")
    runner, _repo, base = make_runner(env, monkeypatch, clock=clock, wall=lambda: began)
    hb = run(runner, brief_bytes(base))
    assert hb["timeline"] == {
        "model_seconds": 10.0, "tool_seconds": 30.0,
        "by_kind": {"build": {"calls": 1, "seconds": 30.0}}, "slowest": [{"kind": "build", "seconds": 30.0}],
        "overhead": {"to_first_claude_seconds": 3.0, "checks_seconds": 7.0},
    }  # fmt: skip
    assert "SECRET-MARKER" not in json.dumps(hb["timeline"])


def test_a_missing_session_log_gives_a_null_timeline_and_leaves_the_outcome(
    env, monkeypatch, caplog
):
    runner, _repo, base = make_runner(env, monkeypatch)
    with caplog.at_level("WARNING"):
        hb = run(runner, brief_bytes(base))
    assert hb["timeline"] is None and hb["outcome"] == "done"
    assert sum("timeline skipped" in r.getMessage() for r in caplog.records) == 1


def test_a_failure_hand_back_has_the_times_too(env, monkeypatch):
    clock = RunClock(monkeypatch, claude_seconds=10)
    runner, _repo, base = make_runner(env, monkeypatch, mode="crash", clock=clock)
    hb = run(runner, brief_bytes(base))
    assert hb["outcome"] == "failed" and hb["elapsed_seconds"] == 10.0


def test_a_preflight_failure_hand_back_has_the_times_too(env, monkeypatch):
    runner, _repo, base = make_runner(
        env, monkeypatch, preflight=[[sys.executable, "-c", "raise SystemExit(3)"]]
    )
    hb = run(runner, brief_bytes(base))
    assert (hb["reason"], hb["started"] <= hb["finished"]) == ("setup", True)
    assert hb["elapsed_seconds"] >= 0


def test_claude_gets_auto_mode_the_alias_the_config_dir_and_no_fleet_variables(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    hb = run(runner, brief_bytes(base, text="THE BRIEF TEXT"), model="claude-opus")
    (call,) = calls(env)
    args = call["args"]
    assert args[:8] == [
        "-p",
        "--permission-mode",
        "auto",
        "--model",
        "opus",
        "--output-format",
        "json",
        "--json-schema",
    ]
    assert args[args.index("--session-id") + 1] == hb["session_id"]
    assert call["config_dir"] == str(env / "cfg")
    assert call["fleet_env"] == []  # the worker token never reaches the agent
    assert "THE BRIEF TEXT" in call["stdin"] and "THE BRIEF TEXT" not in json.dumps(args)
    assert call["cwd"] == str(env / "wt" / "agent-0123")


def test_the_worktree_alone_gets_the_profiles_hooks_path(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base))
    assert (
        git("config", "--worktree", "--get", "core.hooksPath", cwd=env / "wt" / "agent-0123")
        == "githooks"
    )
    with pytest.raises(subprocess.CalledProcessError):
        git("config", "--get", "core.hooksPath", cwd=repo)  # exit 1: not set for the main checkout


def test_a_denied_call_is_listed_in_the_hand_back(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="denied-call")
    hb = run(runner, brief_bytes(base))
    assert hb["denied_calls"] == ["Bash: start the game (denied)"] and hb["denied_tools"] == [
        "Bash"
    ]


def test_a_usage_limit_waits_then_resumes_the_same_session(env, monkeypatch):
    # the fake hits the limit once, then succeeds on `--resume` (mode "usage-limit-once")
    runner, _repo, base = make_runner(
        env, monkeypatch, mode="usage-limit-once", usage_pause_minutes=30
    )
    slept = []
    monkeypatch.setattr(agent_runner, "_sleep", slept.append)
    hb = run(runner, brief_bytes(base))
    assert (
        slept == [1800] and hb["pr"]["number"] == 7
    )  # no JobFailed: the lease was held, no attempt spent
    assert hb["usage_wait_minutes"] == 30  # the spec: a job that waited at the limit says so
    first, second = (c["args"] for c in calls(env))
    assert (
        second[second.index("--resume") + 1]
        == first[first.index("--session-id") + 1]
        == hb["session_id"]
    )


def test_a_usage_limit_past_the_max_wait_fails_retryable_with_the_pause(env, monkeypatch):
    runner, _repo, base = make_runner(
        env, monkeypatch, mode="usage-limit", usage_pause_minutes=30, usage_max_wait_minutes=60
    )
    slept = []
    monkeypatch.setattr(agent_runner, "_sleep", slept.append)
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert slept == [1800, 1800]
    assert (e.value.reason, e.value.detail, e.value.retryable, e.value.pause_seconds) == (
        "model_error", "usage limit", True, 1800,
    )  # fmt: skip
    # a capacity problem, not the brief's: /fail and a rerun, but the attempt stays recorded with its worktree
    reg = worktree.Registry(env / "wt" / "registry.json")
    (first,) = reg.attempts("agent-0123")
    assert "outcome" not in first and (env / "wt" / "agent-0123").is_dir()
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    run(runner, brief_bytes(base))  # the rerun: a new attempt beside it, never merged into it
    assert [a["path"] for a in reg.attempts("agent-0123")] == [
        str(env / "wt" / "agent-0123"), str(env / "wt" / "agent-0123-2"),
    ]  # fmt: skip


def failed(hb: dict, reason: str) -> None:
    """A failure hand-back (ADR 0117): the job completes with outcome failed and a reason code, never a /fail."""
    assert (hb["outcome"], hb["reason"]) == ("failed", reason)
    uuid.UUID(hb["session_id"])  # a follow-up can resume it
    assert hb["pr"] == {"number": 7, "url": PR["url"]}


def test_a_crash_after_claude_started_hands_back_a_failure(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="crash")
    hb = run(runner, brief_bytes(base))
    failed(hb, "model_error")
    assert hb["usage_wait_minutes"] == 0 and hb["stamp"] is None  # the checks never ran
    (attempt,) = worktree.Registry(env / "wt" / "registry.json").attempts("agent-0123")
    assert (attempt["outcome"], attempt["pr"]) == ("failed", 7)
    assert (env / "wt" / "agent-0123").is_dir()  # kept: claude ran in it


def test_the_time_limit_kills_claude_and_hands_back_a_failure(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="hang", time_limit_minutes=0.02)
    started = time.monotonic()
    hb = run(runner, brief_bytes(base))
    failed(hb, "timeout")
    assert time.monotonic() - started < 30


def test_every_command_a_job_launches_runs_with_its_job_bound_for_admission(env, monkeypatch):
    # ADR 0137: the runner binds the job id, so agent.proc can record the launched processes under it
    runner, _repo, base = make_runner(env, monkeypatch)
    real, seen = agent_runner.run_command, []

    def recording(cmd, stdin_text, cwd, env_, seconds):
        seen.append(agent_runner.jobmem.current_job())
        return real(cmd, stdin_text, cwd, env_, seconds)

    monkeypatch.setattr(agent_runner, "run_command", recording)
    run(runner, brief_bytes(base), job_id="agent-0123")
    assert seen and set(seen) == {"agent-0123"}


def test_a_time_limit_after_a_usage_wait_hands_back_the_wait(env, monkeypatch):
    # 300 s limit: claude runs 200 s, waits 1800 s at the limit, the resume gets 100 s and runs 200: out of time
    clock = RunClock(monkeypatch, claude_seconds=200)
    runner, _repo, base = make_runner(
        env, monkeypatch, mode="usage-limit-once", clock=clock, usage_pause_minutes=30
    )
    hb = run(runner, brief_bytes(base))
    failed(hb, "timeout")
    assert hb["usage_wait_minutes"] == 30 and clock.given == [300, 100]


def test_a_resume_after_the_usage_limit_gets_only_the_run_time_left(env, monkeypatch):
    # waits are excluded, run time counts: 300 s limit, claude runs 100 s, waits 1800 s, runs 100 s more
    clock = RunClock(monkeypatch, claude_seconds=100)
    runner, _repo, base = make_runner(
        env, monkeypatch, mode="usage-limit-once", clock=clock, usage_pause_minutes=30
    )
    run(runner, brief_bytes(base))
    assert clock.given == [300, 200, 100]  # first try, the resume, the hand-back check


def test_the_hand_back_checks_get_only_the_time_left(env, monkeypatch):
    clock = RunClock(monkeypatch, claude_seconds=290)
    runner, _repo, base = make_runner(env, monkeypatch, clock=clock)
    run(runner, brief_bytes(base))
    assert clock.given == [300, 10]


def test_no_time_left_for_the_checks_hands_back_a_timeout(env, monkeypatch):
    clock = RunClock(monkeypatch, claude_seconds=300)
    runner, _repo, base = make_runner(env, monkeypatch, clock=clock)
    hb = run(runner, brief_bytes(base))
    failed(hb, "timeout")
    assert hb["report"] == "did the work" and clock.given == [300]  # claude's last answer is kept


def test_a_check_past_its_time_fails_as_timed_out(tmp_path):
    slow = (sys.executable, "-c", "import time; time.sleep(60)")
    profile = Profile("demo", tmp_path, tmp_path, tmp_path, handback_checks=(slow,))
    started = time.monotonic()
    passed, said = agent_runner.run_checks(profile, tmp_path, seconds=1)
    assert not passed and "(timed out)" in said and time.monotonic() - started < 30


def no_attempt_left(env, repo) -> None:
    """A failure before claude started: the fresh worktree, its branch and its record are gone (no work to lose)."""
    assert not (env / "wt" / "agent-0123").exists()
    assert git("for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=repo) == ""
    assert worktree.Registry(env / "wt" / "registry.json").attempts("agent-0123") == []


def test_claude_missing_on_path_fails_retryable_and_pauses_the_worker(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, claude=["no-such-claude-0b1c"])
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert (e.value.reason, e.value.retryable) == ("model_error", True)
    assert (
        e.value.pause_seconds > 0
    )  # a config fault on this worker must not burn the job elsewhere
    no_attempt_left(env, repo)


def test_claude_that_cannot_start_fails_retryable(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)

    def refuse(*a, **k):
        raise PermissionError("not executable")

    monkeypatch.setattr(agent_runner, "run_command", refuse)
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert (e.value.reason, e.value.detail, e.value.retryable) == (
        "model_error", "claude did not start (PermissionError)", True,
    )  # fmt: skip
    no_attempt_left(env, repo)


def test_claude_that_cannot_start_after_a_usage_wait_keeps_the_work(env, monkeypatch):
    # claude ran before the wait, so the worktree may hold work: a failure hand-back, not a discard
    runner, _repo, base = make_runner(env, monkeypatch, mode="usage-limit-once")
    monkeypatch.setattr(agent_runner, "_sleep", lambda s: None)
    real = agent_runner.run_command

    def second_refused(cmd, stdin_text, cwd, env_, seconds):
        if "--resume" in cmd:
            raise PermissionError("not executable")
        return real(cmd, stdin_text, cwd, env_, seconds)

    monkeypatch.setattr(agent_runner, "run_command", second_refused)
    hb = run(runner, brief_bytes(base))
    failed(hb, "model_error")
    assert (env / "wt" / "agent-0123").is_dir()


def test_no_time_left_after_the_builds_fails_before_claude(env, monkeypatch):
    clock = RunClock(monkeypatch, claude_seconds=0)
    runner, repo, base = make_runner(env, monkeypatch, clock=clock)
    real_add = worktree.add

    def slow_add(*a, **k):
        made = real_add(*a, **k)
        clock.now += 301  # the worktree (and its builds) used the whole time limit
        return made

    monkeypatch.setattr(worktree, "add", slow_add)
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert (e.value.reason, e.value.retryable) == ("timeout", True) and clock.given == []
    no_attempt_left(env, repo)


def test_a_git_timeout_fails_retryable(tmp_path, monkeypatch):
    def hang(cmd, stdin_text, cwd, env_, seconds):
        return agent_proc.Ran(None, "", "", True)  # killed at its time limit

    monkeypatch.setattr(worktree, "run_command", hang)
    with pytest.raises(JobFailed) as e:
        worktree.head(tmp_path)
    assert (e.value.reason, e.value.detail, e.value.retryable) == (
        "model_error", "git timed out", True,
    )  # fmt: skip


def test_a_failed_hand_back_check_hands_back_a_failure(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="no-stamp")
    hb = run(runner, brief_bytes(base))
    failed(hb, "bad_output")
    assert hb["stamp"] == {"needed": True, "stamped": False, "resumes": 2}


def test_a_rerun_keeps_the_old_branch_and_its_own_record(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    first = run(runner, brief_bytes(base))
    second = run(runner, brief_bytes(base))
    assert (env / "wt" / "agent-0123-2").is_dir()
    branches = git(
        "for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=repo
    ).split()
    assert branches == ["agent/agent-0123", "agent/agent-0123-2"]
    a1, a2 = worktree.Registry(env / "wt" / "registry.json").attempts("agent-0123")
    assert (a1["branch"], a1["session_id"]) == ("agent/agent-0123", first["session_id"])
    assert (a2["branch"], a2["session_id"]) == ("agent/agent-0123-2", second["session_id"])


@pytest.mark.parametrize("job_id", ["../x", "a/b", "a:b"])
def test_an_unsafe_job_id_is_bad_input(env, monkeypatch, job_id):
    runner, _repo, base = make_runner(env, monkeypatch)
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base), job_id=job_id)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert not (env / "wt").exists()


@pytest.mark.parametrize(
    "raw_of, detail",
    [
        (lambda base: b"not json", "brief: not_json"),
        (
            lambda base: brief_bytes(base).replace(b'"demo"', b'"other"'),
            "brief names a profile this worker lacks",
        ),
        (lambda base: brief_bytes("d" * 40), "base commit not found"),
    ],
)
def test_a_brief_this_worker_cannot_run_is_bad_input(env, monkeypatch, raw_of, detail):
    runner, _repo, base = make_runner(env, monkeypatch)
    with pytest.raises(JobFailed) as e:
        run(runner, raw_of(base))
    assert (e.value.reason, e.value.detail, e.value.retryable) == ("bad_input", detail, False)


def test_the_runner_declares_what_the_broker_matches_on(env, monkeypatch):
    runner, _repo, _base = make_runner(env, monkeypatch)
    assert runner.prompt_versions == frozenset({"agent-v1", "agent-v2", "agent-v3"})  # v1, v2 drain
    assert runner.models == frozenset({"claude-sonnet", "claude-opus"})
    assert runner.holds == frozenset({"profile:demo"}) and runner.wants_input is True


def test_end_to_end_through_the_worker_loop(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    raw = brief_bytes(base)
    (env / "out").mkdir()
    (env / "out" / f"{sha(raw)}.json").write_bytes(raw)
    clock = FakeClock()
    lease = Lease(
        Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1"),
        "tok",
        600,
        clock(),
        transport="tailnet",
    )
    broker = DeclaringBroker([lease], clock)
    tailnet = FolderTailnet(env / "out", env / "in")
    w = Worker(
        broker, FakeStore(), runner, clock=clock, tailnet_store=lambda l: TailnetStore(l, tailnet)
    )
    assert w.run_once() == "ran"
    out = (env / "in" / "agent-0123.json").read_bytes()
    assert json.loads(out)["job_id"] == "agent-0123"
    assert broker.declared_completions[0][2] == (sha(out), len(out))


def test_done_needs_a_pr_and_a_passed_check(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"], hb["check"]["passed"]) == ("done", None, True)


def test_no_pr_is_not_delivered(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    prs = []
    runner = make_agent(
        load_profiles(env / "profiles.json"),
        pr_lookup=lambda wt, branch: prs.append(wt) or None,
        worker_name="laptop",
    )
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"], hb["pr"]) == ("failed", "not_delivered", None)
    assert len(prs) == 1  # one gh lookup, not two
    (attempt,) = worktree.Registry(env / "wt" / "registry.json").attempts("agent-0123")
    assert attempt["outcome"] == "failed"


def test_a_pr_with_a_failed_check_is_check_failed(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="check-failed")
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "check_failed")
    assert hb["pr"] == {"number": 7, "url": PR["url"]}


def test_no_pr_and_a_failed_check_is_not_delivered(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="check-failed")
    runner = make_agent(load_profiles(env / "profiles.json"), pr_lookup=lambda wt, branch: None)
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "not_delivered")


def test_a_failed_preflight_stops_before_claude(env, monkeypatch):
    bad = [sys.executable, "-c", "import sys; sys.exit(7)"]
    runner, repo, base = make_runner(
        env, monkeypatch, preflight=[[sys.executable, "-c", "pass"], bad]
    )
    started = time.monotonic()
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "setup")
    assert "exit 7" in hb["report"] and "sys.exit(7)" in hb["report"]
    assert not (env / "calls.jsonl").exists()  # claude never ran
    assert time.monotonic() - started < 30
    no_attempt_left(env, repo)  # nothing of the agent's to keep


def test_a_preflight_runs_in_the_new_worktree(env, monkeypatch):
    code = "import os,sys; sys.exit(0 if os.path.exists('README.md') and os.getcwd().endswith('agent-0123') else 9)"
    runner, _repo, base = make_runner(env, monkeypatch, preflight=[[sys.executable, "-c", code]])
    assert run(runner, brief_bytes(base))["outcome"] == "done"


def test_a_missing_preflight_executable_is_a_setup_failure(env, monkeypatch):
    runner, _repo, base = make_runner(
        env, monkeypatch, preflight=[["no-such-tool-0b1c", "--version"]]
    )
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "setup")
    assert "no-such-tool-0b1c --version" in hb["report"] and "did not start" in hb["report"]
    assert not (env / "calls.jsonl").exists()


def test_a_slow_preflight_times_out_as_a_setup_failure(env, monkeypatch):
    monkeypatch.setattr(agent_runner, "PREFLIGHT_SECONDS", 0.5)
    runner, _repo, base = make_runner(
        env, monkeypatch, preflight=[[sys.executable, "-c", "import time; time.sleep(60)"]]
    )
    started = time.monotonic()
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "setup") and "timed out" in hb["report"]
    assert time.monotonic() - started < 30


def test_a_preflight_that_raises_not_oserror_still_abandons_the_worktree(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, preflight=[[sys.executable, "-c", "pass"]])

    def boom(*args, **kwargs):
        raise ValueError("embedded null")

    monkeypatch.setattr(agent_runner, "run_command", boom)
    with pytest.raises(ValueError):
        run(runner, brief_bytes(base))
    no_attempt_left(env, repo)


def test_the_profiles_seed_files_reach_worktree_add(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, seed_files=["secret.txt", "a/b.txt"])
    seen = []
    real_add = worktree.add

    def spy(*a, **k):
        seen.append((a, k))
        return real_add(*a, **k)

    monkeypatch.setattr(worktree, "add", spy)
    with pytest.raises(
        JobFailed
    ):  # the seeds are missing here; this test is only about what add was given
        run(runner, brief_bytes(base))
    ((a, k),) = seen
    assert ("secret.txt", "a/b.txt") in (*a, *k.values())


def test_a_missing_seed_file_fails_before_claude_and_leaves_nothing(env, monkeypatch):
    clock = RunClock(monkeypatch, claude_seconds=0)
    runner, repo, base = make_runner(env, monkeypatch, clock=clock, seed_files=["secret.txt"])
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "seed file missing: secret.txt" in str(e.value) and clock.given == []
    no_attempt_left(env, repo)
