"""ADR 0117: the worker runs the hand-back checks and resumes the session with their output up to twice; a follow-up
resumes the same session in the kept worktree; a worktree goes once its PR is merged or closed."""

import json
import logging

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git
from fleet_worker.agent import runner as agent_runner
from fleet_worker.agent import worktree
from fleet_worker.loop import JobFailed
from test_agent_runner import RunClock, calls, make_runner, run


@pytest.fixture
def env(
    tmp_path, monkeypatch
):  # as in test_agent_runner: git identity, the fake's record, a token to keep out
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("FLEET_WORKER_TOKEN", "not-for-the-agent-0123456789abcdef")
    return tmp_path


def follow_up(job_id: str, message: str) -> bytes:
    return json.dumps({"schema": "agent-brief-v1", "profile": "demo", "follow_up_of": job_id,
                       "message": message, "nonce": "1" * 16}).encode()  # fmt: skip


def test_a_missing_stamp_resumes_the_session_with_the_check_output(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="stamp-on-resume")

    hb = run(runner, brief_bytes(base))
    assert hb["stamp"] == {"needed": True, "stamped": True, "resumes": 1}
    _first, second = calls(env)
    assert second["args"][second["args"].index("--resume") + 1] == hb["session_id"]
    assert "(exit 1)" in second["stdin"]  # the check's output went back to the agent


def test_a_stamp_still_missing_after_two_resumes_hands_back_a_failure(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="no-stamp")

    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_output")
    assert hb["stamp"] == {"needed": True, "stamped": False, "resumes": 2}
    assert len(calls(env)) == 3


def test_the_check_output_is_never_logged(env, monkeypatch, caplog):
    runner, _repo, base = make_runner(env, monkeypatch, mode="stamp-on-resume")
    with caplog.at_level(logging.DEBUG):
        run(runner, brief_bytes(base))
    assert "(exit 1)" not in caplog.text and "pathlib" not in caplog.text


def test_a_stamp_resume_gets_only_the_run_time_left(env, monkeypatch):
    # 300 s limit, claude runs 100 s each time: claude, check, the resume, the check again
    clock = RunClock(monkeypatch, claude_seconds=100)
    runner, _repo, base = make_runner(env, monkeypatch, mode="stamp-on-resume", clock=clock)
    run(runner, brief_bytes(base))
    assert clock.given == [300, 200, 200, 100]


def test_usage_waits_add_up_across_stamp_resumes(env, monkeypatch):
    real = agent_runner._claude

    def waits_a_minute(*a, **k):
        doc = real(*a, **k)
        k["waited"][0] += 60
        return doc

    monkeypatch.setattr(agent_runner, "_claude", waits_a_minute)
    runner, _repo, base = make_runner(env, monkeypatch, mode="stamp-on-resume")
    hb = run(runner, brief_bytes(base))
    assert (hb["stamp"]["resumes"], hb["usage_wait_minutes"]) == (1, 2)


def test_a_follow_up_resumes_the_same_session_in_the_kept_worktree(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)

    first = run(runner, brief_bytes(base), job_id="agent-a")
    again = run(runner, follow_up("agent-a", "MERGE CONFLICT NOTE"), job_id="agent-b")
    last = calls(env)[-1]
    assert last["args"][last["args"].index("--resume") + 1] == first["session_id"]
    assert last["cwd"] == str(env / "wt" / "agent-a") and "MERGE CONFLICT NOTE" in last["stdin"]
    assert (again["session_id"], again["follow_up_of"]) == (first["session_id"], "agent-a")
    reg = worktree.Registry(env / "wt" / "registry.json")
    assert reg.latest("agent-b")["path"] == reg.latest("agent-a")["path"]


def test_a_follow_up_after_a_failed_outcome_resumes_its_session(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="no-stamp")
    first = run(runner, brief_bytes(base), job_id="agent-a")
    assert first["outcome"] == "failed"
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    again = run(runner, follow_up("agent-a", "stamp it the project's way"), job_id="agent-b")
    last = calls(env)[-1]
    assert last["args"][last["args"].index("--resume") + 1] == first["session_id"]
    assert (again["outcome"], again["reason"]) == ("done", None)


def test_a_follow_up_resumes_the_newest_attempt_of_a_rerun_job(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base), job_id="agent-a")
    second = run(runner, brief_bytes(base), job_id="agent-a")  # the lease expired; a rerun
    run(runner, follow_up("agent-a", "note"), job_id="agent-b")
    last = calls(env)[-1]
    assert last["cwd"] == str(env / "wt" / "agent-a-2")
    assert last["args"][last["args"].index("--resume") + 1] == second["session_id"]


def test_a_follow_up_without_a_kept_worktree_is_bad_input(env, monkeypatch):
    runner, _repo, _base = make_runner(env, monkeypatch)
    with pytest.raises(JobFailed) as e:
        run(runner, follow_up("agent-gone", "hello"), job_id="agent-b")
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert not (env / "calls.jsonl").exists()  # no session was started


def test_a_follow_up_of_another_profiles_job_is_bad_input(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base), job_id="agent-a")
    reg = worktree.Registry(env / "wt" / "registry.json")
    reg.update("agent-a", reg.latest("agent-a")["attempt"], profile="other")
    with pytest.raises(JobFailed) as e:
        run(runner, follow_up("agent-a", "hello"), job_id="agent-b")
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert len(calls(env)) == 1


def test_cleanup_removes_worktrees_whose_pr_is_merged_or_closed_and_keeps_branches(
    env, monkeypatch
):
    runner, repo, base = make_runner(env, monkeypatch)

    for job_id in ("agent-m", "agent-c", "agent-o"):
        run(runner, brief_bytes(base), job_id=job_id)
    reg = worktree.Registry(env / "wt" / "registry.json")
    for job_id, pr in (("agent-m", 1), ("agent-c", 2), ("agent-o", 3)):
        reg.update(job_id, reg.latest(job_id)["attempt"], pr=pr)
    reg.add(
        "agent-n", path=str(env / "wt" / "agent-n"), repo=str(repo), outcome="done"
    )  # no PR: kept for a human
    states = {1: "MERGED", 2: "CLOSED", 3: "OPEN"}
    removed = worktree.cleanup(reg, lambda path, number: states[number])
    assert sorted(removed) == ["agent-c", "agent-m"]
    assert not (env / "wt" / "agent-m").exists() and (env / "wt" / "agent-o").is_dir()
    assert (
        "agent/agent-m"
        in git("for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=repo).split()
    )
    assert {j for j, _ in reg.items()} == {"agent-o", "agent-n"}


def test_cleanup_drops_a_job_and_its_follow_ups_together(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base), job_id="agent-a")
    run(runner, follow_up("agent-a", "again"), job_id="agent-b")
    reg = worktree.Registry(env / "wt" / "registry.json")
    assert worktree.cleanup(reg, lambda path, number: "MERGED") == ["agent-a", "agent-b"]
    assert reg.items() == [] and not (env / "wt" / "agent-a").exists()


def test_cleanup_carries_on_past_a_worktree_it_cannot_remove(env, monkeypatch, caplog):
    runner, _repo, base = make_runner(env, monkeypatch)
    for job_id in ("agent-x", "agent-y"):
        run(runner, brief_bytes(base), job_id=job_id)
    reg = worktree.Registry(env / "wt" / "registry.json")
    real = worktree.remove

    def stuck(repo_path, path):
        if path.name == "agent-x":
            raise JobFailed("model_error", "git timed out", retryable=True)
        return real(repo_path, path)

    monkeypatch.setattr(worktree, "remove", stuck)
    caplog.clear()  # the runs above warn of their missing session logs (ADR 0139): only cleanup's warnings count
    with caplog.at_level(logging.INFO):
        removed = worktree.cleanup(reg, lambda path, number: "MERGED")
    assert removed == ["agent-y"] and (env / "wt" / "agent-x").is_dir()
    assert {j for j, _ in reg.items()} == {"agent-x"}
    assert [getattr(r, "job_id", None) for r in caplog.records if r.levelno >= logging.WARNING] == [
        "agent-x"
    ]
    assert str(env) not in caplog.text  # the job id, never a path


@pytest.mark.parametrize("version", ["agent-v1", "agent-v2"])
def test_a_follow_up_of_an_older_version_keeps_its_prompt_byte_for_byte(env, monkeypatch, version):
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base), job_id="agent-q", prompt_version=version)
    run(runner, follow_up("agent-q", "more"), job_id="agent-r", prompt_version=version)
    assert calls(env)[1]["stdin"] == agent_runner.FOLLOW_UP_NOTE + "more"


def test_a_follow_up_of_an_agent_v3_job_carries_the_refusal_rule(env, monkeypatch):
    # ADR 0141: its session may have started under the old "adapt" wording
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base), job_id="agent-q", prompt_version="agent-v3")
    run(runner, follow_up("agent-q", "more"), job_id="agent-r", prompt_version="agent-v3")
    stdin = calls(env)[1]["stdin"]
    assert "do not reach it another way" in stdin
    assert stdin == agent_runner.FOLLOW_UP_NOTE + agent_runner.REFUSAL_RULE + "\n\n" + "more"
    assert agent_runner.REFUSAL_RULE in agent_runner.PREAMBLE  # one sentence, one constant
