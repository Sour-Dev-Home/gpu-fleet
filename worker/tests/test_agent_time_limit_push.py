"""ADR 0142: a job stopped at its time limit pushes the branch's existing commits (no PR, no new commit), and still
ends as a failed hand-back with reason timeout. The seed check of ADR 0140 comes first, a branch with an open PR (or
one gh cannot tell about) is not pushed, and one commit is scanned and pushed. git runs bounded and without the
worker's FLEET_* variables.

The time limit is not a wait: the fake agent writes a marker once it has committed, and the clock these tests give
the runner (and the process helper) jumps past the limit from then on."""

import os
import subprocess
import time
from types import SimpleNamespace

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git
from fleet_worker.agent import proc, worktree
from test_agent_decision import make_runner, seeded, with_remote
from test_agent_followup import follow_up
from test_agent_runner import PR, RunClock, run

JUMP = 100_000.0  # seconds: far past any limit


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_MARKER", str(tmp_path / "committed.flag"))
    return tmp_path


class JumpClock:
    """Real time until the fake agent has written its marker, then JUMP seconds later."""

    def __init__(self, marker) -> None:
        self.marker = marker

    def __call__(self) -> float:
        return time.monotonic() + (JUMP if self.marker.exists() else 0.0)


def jump_clock(env, monkeypatch) -> JumpClock:
    clock = JumpClock(env / "committed.flag")
    # run_command's own deadline reads proc.time: the claude run is stopped at the jump, within one wait slice
    monkeypatch.setattr(proc, "time", SimpleNamespace(monotonic=clock))
    return clock


def timed_out(env, monkeypatch, mode="commit-then-hang", **profile):
    runner, repo, base = make_runner(
        env, monkeypatch, mode=mode, clock=jump_clock(env, monkeypatch), **profile
    )
    return runner, repo, base, with_remote(env, repo)


def remote_branches(remote) -> str:
    return git("branch", "--list", cwd=remote)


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
    assert remote_branches(remote) == ""  # no empty branch is created either


def test_a_committed_seed_is_not_pushed(env, monkeypatch):
    runner, base, remote = seeded(
        env, monkeypatch, "commit-then-hang", clock=jump_clock(env, monkeypatch)
    )
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"], hb["pr_stopped"]) == ("failed", "bad_input", None)
    assert "pushed" not in hb
    assert remote_branches(remote) == ""


def test_a_seed_check_that_cannot_run_pushes_nothing(env, monkeypatch):
    runner, base, remote = seeded(env, monkeypatch, "ok", clock=jump_clock(env, monkeypatch))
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
    assert remote_branches(remote) == ""


def test_a_normal_finish_is_unchanged(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch, mode="ok")
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"]) == ("done", None)
    assert "pushed" not in hb
    assert remote_branches(remote) == ""


def test_a_failure_that_is_not_a_time_limit_pushes_nothing(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch, mode="crash")
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert hb["reason"] == "model_error" and "pushed" not in hb
    assert remote_branches(remote) == ""


# F1: a branch with an open PR may have auto-merge on, and half-done commits must not land on it


def test_a_branch_with_an_open_pr_is_not_pushed(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch, pr_lookup=lambda wt, branch: PR)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"], hb["pushed"]) == ("failed", "timeout", False)
    assert remote_branches(remote) == ""
    wt = env / "wt" / "agent-q"  # the commit stays for the follow-up
    assert git("log", "-1", "--format=%s", cwd=wt) == "wip: fake agent work"


def test_a_pr_found_only_by_the_job_list_is_not_pushed_either(env, monkeypatch):
    rows = lambda repo, job_id: [{"head": "agent/agent-q", "number": 7}]
    runner, _repo, base, remote = timed_out(env, monkeypatch, pr_list=rows)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["reason"], hb["pushed"]) == ("timeout", False)
    assert remote_branches(remote) == ""


def test_a_gh_that_cannot_tell_is_not_pushed(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch, pr_list=lambda repo, job_id: None)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["reason"], hb["pushed"]) == ("timeout", False)
    assert remote_branches(remote) == ""


# F2: git runs through the tree-killing helper, so a hook that hangs, with a child holding the pipes, is bounded


def install_hook(repo, name: str, body: str) -> str:
    """Commit githooks/<name> (the profile's hooks_path) in the repo; the new base commit."""
    hook = repo / "githooks" / name
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    git("add", "-A", cwd=repo)
    git("update-index", "--chmod=+x", f"githooks/{name}", cwd=repo)
    git("commit", "-q", "-m", "hook", cwd=repo)
    return git("rev-parse", "HEAD", cwd=repo)


def test_a_push_whose_hook_hangs_with_a_child_on_the_pipes_is_bounded(env, monkeypatch):
    monkeypatch.setattr(worktree, "GIT_SECONDS", 6.0)  # every git call here, `worktree add` too
    monkeypatch.setattr(proc, "DRAIN_SECONDS", 2.0)
    runner, repo, _base, remote = timed_out(env, monkeypatch)
    base = install_hook(
        repo, "pre-push", "sleep 120 &\nsleep 120"
    )  # a child that outlives the hook
    began = time.monotonic()
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    took = time.monotonic() - began
    assert (hb["outcome"], hb["reason"], hb["pushed"]) == ("failed", "timeout", False)
    assert took < 30
    assert remote_branches(remote) == ""


# F8: a hook is code, and the worker's token is not in its reach


def test_a_git_hook_does_not_see_the_workers_fleet_variables(env, monkeypatch):
    monkeypatch.setenv("FLEET_WORKER_TOKEN", "not-for-a-hook-0123456789")
    mark = env / "hook-saw.txt"
    runner, repo, _base, _remote = timed_out(env, monkeypatch)
    body = f'if [ -n "${{FLEET_WORKER_TOKEN+x}}" ]; then echo set; else echo unset; fi > "{mark.as_posix()}"'
    base = install_hook(repo, "pre-push", body)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert hb["pushed"] is True  # the hook ran on this very push
    assert mark.read_text(encoding="utf-8").strip() == "unset"
    assert os.environ["FLEET_WORKER_TOKEN"]  # still the worker's own


# F3: the second place a timeout is handled: the checks, and a resume for them


@pytest.mark.parametrize(
    "claude_seconds", [300, 150], ids=["out of time at the checks", "out of time in a resume"]
)
def test_a_time_limit_in_the_checks_or_a_resume_pushes_the_commit(env, monkeypatch, claude_seconds):
    clock = RunClock(monkeypatch, claude_seconds=claude_seconds)  # a 300 s limit
    runner, repo, base = make_runner(env, monkeypatch, mode="no-stamp", clock=clock)
    remote = with_remote(env, repo)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"], hb["pushed"], hb["pr"]) == (
        "failed",
        "timeout",
        True,
        None,
    )
    assert git("rev-parse", "agent/agent-q", cwd=remote) == hb["head_commit"] != base


# F7: the limit reached inside the last check run is a timeout, not bad output


def test_a_limit_reached_in_the_last_check_run_is_a_timeout(env, monkeypatch):
    from fleet_worker.agent import runner as agent_runner

    clock = RunClock(monkeypatch, claude_seconds=10)
    runner, repo, base = make_runner(env, monkeypatch, mode="no-stamp", clock=clock)
    remote = with_remote(env, repo)
    inner, checks = agent_runner.run_command, []

    def counting(cmd, stdin_text, cwd, env_, seconds):
        ran = inner(cmd, stdin_text, cwd, env_, seconds)
        if not stdin_text:  # a check, not claude
            checks.append(1)
            if len(checks) == 3:  # the check after the last resume: it uses the time that was left
                clock.now += 1000
        return ran

    monkeypatch.setattr(agent_runner, "run_command", counting)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert len(checks) == 3
    assert (hb["outcome"], hb["reason"], hb["pushed"]) == ("failed", "timeout", True)
    assert git("rev-parse", "agent/agent-q", cwd=remote) == hb["head_commit"]


# F4 and F6: one commit is resolved, scanned and pushed


def test_a_commit_that_appears_between_the_scan_and_the_push_is_not_pushed(env, monkeypatch):
    wt = env / "wt" / "agent-q"
    seen = []

    def late_commit(repo, job_id):  # asked after the seed scan and before the push
        git("commit", "-q", "--allow-empty", "-m", "late", cwd=wt)
        seen.append(git("rev-parse", "HEAD", cwd=wt))
        return []

    runner, _repo, base, remote = timed_out(env, monkeypatch, pr_list=late_commit)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    (late,) = seen
    assert (hb["reason"], hb["pushed"]) == ("timeout", True)
    assert git("rev-parse", "agent/agent-q", cwd=remote) == git("rev-parse", f"{late}~1", cwd=wt)


def test_a_seed_committed_between_the_scan_and_the_push_is_not_pushed(env, monkeypatch):
    wt = env / "wt" / "agent-q"
    asked = []

    def late_seed(repo, job_id):
        asked.append(1)
        git("add", "-f", "secret.txt", cwd=wt)
        git("commit", "-q", "-m", "late seed", cwd=wt)
        return []

    runner, base, remote = seeded(
        env, monkeypatch, "commit-then-hang", clock=jump_clock(env, monkeypatch), pr_list=late_seed
    )
    monkeypatch.delenv("FAKE_CLAUDE_FORCE_ADD")  # the agent's own commit carries none
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert asked and (hb["reason"], hb["pushed"]) == ("timeout", True)
    assert "secret.txt" not in git("ls-tree", "-r", "--name-only", "agent/agent-q", cwd=remote)


def test_a_detached_head_does_not_change_what_is_pushed(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch, mode="commit-detached-then-hang")
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    wt = env / "wt" / "agent-q"
    on_branch = git("rev-parse", "refs/heads/agent/agent-q", cwd=wt)
    assert (hb["reason"], hb["pushed"]) == ("timeout", True)
    assert (
        git("rev-parse", "agent/agent-q", cwd=remote)
        == on_branch
        != git("rev-parse", "HEAD", cwd=wt)
    )
    assert "detached.txt" not in git("ls-tree", "-r", "--name-only", "agent/agent-q", cwd=remote)


def test_a_seed_on_a_detached_head_still_stops_the_job(env, monkeypatch):
    # nothing the final HEAD scan caught before stops being caught
    runner, base, remote = seeded(
        env, monkeypatch, "commit-detached-then-hang", clock=jump_clock(env, monkeypatch)
    )
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_input")
    assert "pushed" not in hb
    assert remote_branches(remote) == ""


def test_a_branch_that_cannot_be_resolved_is_not_pushed(env, monkeypatch):
    monkeypatch.setattr(worktree, "branch_sha", lambda path, branch: None)
    runner, _repo, base, remote = timed_out(env, monkeypatch)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["reason"], hb["pushed"]) == ("timeout", False)
    assert remote_branches(remote) == ""


def test_the_decision_stop_scans_and_pushes_the_commit_it_made(env, monkeypatch):
    # save_and_push resolves HEAD once after its own commit: what is scanned is what is pushed
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    remote = with_remote(env, repo)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    wt = env / "wt" / "agent-q"
    assert hb["pushed"] is True
    assert git("rev-parse", "agent/agent-q", cwd=remote) == git("rev-parse", "HEAD", cwd=wt)
    assert (
        subprocess.run(
            ["git", "-C", str(wt), "status", "--porcelain"], capture_output=True, check=True
        ).stdout
        == b""
    )
