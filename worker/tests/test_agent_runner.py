"""The agent runner (agent-v1, ADR 0117) against a fake `claude` and a throwaway git repo."""

import json
import subprocess
import time
import uuid

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git, make_repo, sha, write_profiles
from fakes import DeclaringBroker, FakeClock, FakeStore
from fleet_worker.agent import runner as agent_runner
from fleet_worker.agent.profile import load_profiles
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
    tmp_path, monkeypatch, mode="ok", **profile
):  # not `setup`: pytest reserves that name
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    repo, base = make_repo(tmp_path)
    profiles = load_profiles(write_profiles(tmp_path / "profiles.json", repo, tmp_path, **profile))
    return make_agent(profiles, pr_lookup=lambda wt: PR, worker_name="laptop"), repo, base


def run(runner, raw: bytes, job_id="agent-0123", model="claude-sonnet"):
    def fetch(dest):
        dest.write_bytes(raw)

    return json.loads(
        runner(Job(job_id, sha(raw), model, "agent-v1"), lambda: None, fetch_input=fetch)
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
    assert hb == {
        "schema": "agent-handback-v1", "job_id": "agent-0123", "follow_up_of": None, "profile": "demo",
        "model": "claude-sonnet", "pr": {"number": 7, "url": PR["url"]}, "head_commit": git("rev-parse", "HEAD", cwd=wt),
        "auto_merge": True, "check": {"passed": True, "summary": "all green"},
        "stamp": {"needed": False, "stamped": True, "resumes": 0}, "denied_calls": [], "denied_tools": [],
        "report": "did the work", "session_id": hb["session_id"], "worker": "laptop",
    }  # fmt: skip
    uuid.UUID(hb["session_id"])
    assert hb["head_commit"] != base  # the agent's commit is on the worktree's branch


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


def test_a_crash_fails_retryable_with_its_exit_code(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="crash")
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert (e.value.reason, e.value.detail, e.value.retryable) == (
        "model_error",
        "claude exit 3",
        True,
    )


def test_the_time_limit_kills_claude(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="hang", time_limit_minutes=0.02)
    started = time.monotonic()
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert e.value.reason == "timeout" and time.monotonic() - started < 30


def test_a_failed_hand_back_check_fails_the_job(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="no-stamp")
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base))
    assert (e.value.reason, e.value.retryable) == ("bad_output", False)


def test_a_rerun_keeps_the_old_branch(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base))
    run(runner, brief_bytes(base))
    assert (env / "wt" / "agent-0123-2").is_dir()
    branches = git(
        "for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=repo
    ).split()
    assert branches == ["agent/agent-0123", "agent/agent-0123-2"]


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
    assert runner.prompt_versions == frozenset({"agent-v1"})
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
