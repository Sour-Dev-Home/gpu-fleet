"""ADR 0142: a job stopped at its time limit pushes the branch's existing commits (no PR, no new commit), and still
ends as a failed hand-back with reason timeout. The seed check of ADR 0140 comes first."""

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git
from fleet_worker.agent import worktree
from test_agent_decision import make_runner, seeded, with_remote
from test_agent_followup import follow_up
from test_agent_runner import run

LIMIT = 0.15  # minutes: long enough for the fake to commit before the process tree is stopped


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "calls.jsonl"))
    return tmp_path


def timed_out(env, monkeypatch, mode="commit-then-hang", **profile):
    runner, repo, base = make_runner(
        env, monkeypatch, mode=mode, time_limit_minutes=LIMIT, **profile
    )
    return runner, repo, base, with_remote(env, repo)


def test_commits_are_pushed_with_no_pr_and_no_new_commit(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"], hb["pushed"], hb["pr"]) == (
        "failed",
        "timeout",
        True,
        None,
    )
    assert git("rev-parse", "agent/agent-q", cwd=remote) == hb["head_commit"]
    wt = env / "wt" / "agent-q"
    assert (
        git("rev-list", "--count", f"{base}..HEAD", cwd=wt) == "1"
    )  # the agent's own; the worker made none
    assert git("log", "-1", "--format=%s", cwd=wt) == "wip: fake agent work"


def test_uncommitted_edits_are_not_pushed_and_stay_in_the_worktree(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch)
    run(runner, brief_bytes(base), job_id="agent-q")
    wt = env / "wt" / "agent-q"
    assert git("status", "--porcelain", cwd=wt) == "?? notes.md"
    assert (wt / "notes.md").read_text(encoding="utf-8") == "found something\n"
    assert "notes.md" not in git("ls-tree", "-r", "--name-only", "agent/agent-q", cwd=remote)


def test_a_failing_push_still_ends_as_a_timeout(env, monkeypatch):
    runner, repo, base, _remote = timed_out(env, monkeypatch)
    git("remote", "set-url", "origin", str(env / "no-such-origin.git"), cwd=repo)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"], hb["pushed"]) == ("failed", "timeout", False)


def test_a_branch_with_no_new_commits_has_nothing_to_push(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch, mode="hang")
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"], hb["pushed"]) == ("failed", "timeout", False)
    assert git("branch", "--list", cwd=remote) == ""  # no empty branch is created either


def test_a_committed_seed_is_not_pushed(env, monkeypatch):
    runner, base, remote = seeded(env, monkeypatch, "commit-then-hang", time_limit_minutes=LIMIT)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"], hb["pr_stopped"]) == ("failed", "bad_input", None)
    assert "pushed" not in hb
    assert git("branch", "--list", cwd=remote) == ""


def test_a_seed_check_that_cannot_run_pushes_nothing(env, monkeypatch):
    runner, base, remote = seeded(env, monkeypatch, "ok", time_limit_minutes=LIMIT)
    monkeypatch.delenv("FAKE_CLAUDE_FORCE_ADD")
    run(runner, brief_bytes(base), job_id="agent-q")
    reg = worktree.Registry(env / "wt" / "registry.json")
    jobs = reg._read()  # an entry from before the base was recorded: the scan cannot run
    del jobs["agent-q"][0]["base"]
    reg._write(jobs)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "commit-then-hang")
    hb = run(runner, follow_up("agent-q", "more"), job_id="agent-r")
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_input")
    assert "pushed" not in hb
    assert git("branch", "--list", cwd=remote) == ""


def test_a_normal_finish_is_unchanged(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch, mode="ok")
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"]) == ("done", None)
    assert "pushed" not in hb
    assert git("branch", "--list", cwd=remote) == ""


def test_a_failure_that_is_not_a_time_limit_pushes_nothing(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch, mode="crash")
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert hb["reason"] == "model_error" and "pushed" not in hb
    assert git("branch", "--list", cwd=remote) == ""
