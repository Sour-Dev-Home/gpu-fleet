"""ADR 0129: an agent job can end with needs_decision (work pushed, no PR, no resume loop), the prompt moves to
agent-v2 while agent-v1 jobs still drain, and the worktree of such a job is kept like a failed attempt's."""

import json
import subprocess

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git, make_repo, write_profiles
from fleet_worker.agent import runner as agent_runner
from fleet_worker.agent import worktree
from fleet_worker.agent.profile import load_profiles
from fleet_worker.agent.runner import make_agent
from test_agent_followup import follow_up
from test_agent_runner import calls, make_runner, run

DECISION = {
    "question": "Use the cheap or the exact method?",
    "options": ["cheap", "exact"],
    "recommendation": "exact",
    "context": "exact costs two more hours",
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "calls.jsonl"))
    return tmp_path


def with_remote(env, repo):
    """A bare origin for the repo, so the worker's push has somewhere to go."""
    remote = env / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git("remote", "add", "origin", str(remote), cwd=repo)
    return remote


def test_a_valid_decision_hands_back_needs_decision_with_work_pushed_and_no_pr(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    remote = with_remote(env, repo)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"], hb["pr"], hb["auto_merge"]) == (
        "needs_decision",
        None,
        None,
        False,
    )
    assert hb["decision"] == DECISION
    # the agent left notes.md uncommitted: the worker committed it, and both commits are on the remote branch
    pushed = git("ls-tree", "-r", "--name-only", "agent/agent-q", cwd=remote)
    assert "agent-0.txt" in pushed and "notes.md" in pushed
    assert git("rev-parse", "agent/agent-q", cwd=remote) == hb["head_commit"]
    assert git("status", "--porcelain", cwd=env / "wt" / "agent-q") == ""
    (attempt,) = worktree.Registry(env / "wt" / "registry.json").attempts("agent-q")
    assert attempt["outcome"] == "needs_decision" and "pr" not in attempt


def test_the_pr_lookup_is_never_made_for_a_decision(env, monkeypatch):
    seen = []
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "decision")
    repo, base = make_repo(env)
    with_remote(env, repo)
    profiles = load_profiles(write_profiles(env / "profiles.json", repo, env))
    runner = make_agent(profiles, pr_lookup=lambda wt: seen.append(wt), worker_name="laptop")
    run(runner, brief_bytes(base))
    assert seen == []


def test_a_decision_skips_the_checks_and_the_resume_loop(env, monkeypatch):
    # no .stamp is written, so the hand-back checks would fail and resume the session twice
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    with_remote(env, repo)
    hb = run(runner, brief_bytes(base))
    assert hb["outcome"] == "needs_decision" and hb["stamp"] is None
    assert len(calls(env)) == 1


@pytest.mark.parametrize("mode", ["bad-decision"])
def test_a_malformed_decision_is_failed_bad_output(env, monkeypatch, mode):
    runner, repo, base = make_runner(env, monkeypatch, mode=mode)
    with_remote(env, repo)
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_output")
    assert "decision" not in hb or hb["decision"] is None


@pytest.mark.parametrize(
    "bad",
    [
        "a string",
        {"question": "q", "options": ["a"], "recommendation": "r"},  # no context
        {"question": "q", "options": [], "recommendation": "r", "context": "c"},
        {"question": "q", "options": ["a"] * 7, "recommendation": "r", "context": "c"},
        {"question": 5, "options": ["a"], "recommendation": "r", "context": "c"},
        {"question": "q", "options": ["a", 2], "recommendation": "r", "context": "c"},
        {"question": "q" * 5000, "options": ["a"], "recommendation": "r", "context": "c"},
        {"question": "q", "options": ["a" * 5000], "recommendation": "r", "context": "c"},
    ],
)
def test_the_decision_validator_rejects_broken_caps_and_types(bad):
    assert agent_runner.parse_decision(bad) is None


def test_the_decision_validator_keeps_only_the_four_fields():
    assert agent_runner.parse_decision({**DECISION, "extra": "x"}) == DECISION


def test_the_schema_given_to_claude_describes_the_decision(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base))
    (call,) = calls(env)
    schema = json.loads(call["args"][call["args"].index("--json-schema") + 1])
    decision = schema["properties"]["decision"]
    assert set(decision["properties"]) == set(DECISION) and "decision" not in schema["required"]
    assert (
        decision["properties"]["options"]["minItems"],
        decision["properties"]["options"]["maxItems"],
    ) == (1, 6)


def test_the_preamble_carries_the_decision_policy(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base))
    (call,) = calls(env)
    assert "decision" in call["stdin"] and "hard-to-undo" in call["stdin"]


def test_agent_v2_is_current_and_agent_v1_jobs_are_still_accepted(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    assert agent_runner.PROMPT_VERSION == "agent-v2"
    assert runner.prompt_versions == frozenset({"agent-v1", "agent-v2"})
    assert run(runner, brief_bytes(base))["outcome"] == "done"  # run() sends an agent-v1 job


def test_a_follow_up_answers_a_decision_in_the_same_session_and_worktree(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    with_remote(env, repo)
    first = run(runner, brief_bytes(base), job_id="agent-q")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    again = run(runner, follow_up("agent-q", "go with exact"), job_id="agent-r")
    last = calls(env)[-1]
    assert last["args"][last["args"].index("--resume") + 1] == first["session_id"]
    assert last["cwd"] == str(env / "wt" / "agent-q") and "go with exact" in last["stdin"]
    assert (again["outcome"], again["follow_up_of"]) == ("done", "agent-q")


def test_cleanup_keeps_a_decision_worktree_for_seven_days_like_a_failed_attempt(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    with_remote(env, repo)
    run(runner, brief_bytes(base), job_id="agent-q")
    reg = worktree.Registry(env / "wt" / "registry.json")
    assert worktree.cleanup(reg, lambda p, n: None) == []  # fresh: kept
    attempt = reg.latest("agent-q")
    reg.update("agent-q", attempt["attempt"], created=attempt["created"] - 8 * 86400)
    assert worktree.cleanup(reg, lambda p, n: None) == [
        "agent-q"
    ]  # a week on: removed, the branch stays
    assert not (env / "wt" / "agent-q").exists()
