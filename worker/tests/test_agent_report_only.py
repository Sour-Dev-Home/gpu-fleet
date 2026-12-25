"""ADR 0148: a report-only job delivers a report and no PR. It is `done` only with a non-blank report, a passed check
and a confirmed "no PR"; the worker pushes nothing for it; its follow-ups stay report-only."""

import hashlib

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git
from fleet_worker.agent import runner as agent_runner
from fleet_worker.agent import worktree
from test_agent_decision import make_runner as decision_runner
from test_agent_decision import seeded, with_remote
from test_agent_followup import follow_up
from test_agent_runner import PR, calls, make_runner, run
from test_agent_time_limit_push import remote_branches, timed_out


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_MARKER", str(tmp_path / "committed.flag"))
    return tmp_path


def no_pr(wt, branch):
    return None


def report_only(base: str) -> bytes:
    return brief_bytes(base, report_only=True)


def rows(state="OPEN", head="agent/agent-a"):
    return lambda repo, job_id: [{"number": 9, "state": state, "head": head}]


def attempts(env, job_id):
    return worktree.Registry(env / "wt" / "registry.json").attempts(job_id)


# the prompt


def test_the_preambles_of_a_normal_job_are_byte_identical():
    # no prompt version bump (ADR 0148): a change here needs one
    pinned = {
        "PREAMBLE_V1": "238a41afc1ce61d5e01aeab62692f93e49ae98fb963372d42fb12fc3c16decd0",
        "PREAMBLE_V2": "3ff263fa0b8ee4557c87a2d9a94e59df0b2e4981b7a5ba010df5147690687655",
        "PREAMBLE": "e204ee8a45035f6b56b1bf0a31f47618dafa362cb9dc0edd0f2cd471055fd83c",
    }
    for name, sha in pinned.items():
        assert hashlib.sha256(getattr(agent_runner, name).encode()).hexdigest() == sha, name


def test_a_report_only_job_is_told_to_report_push_nothing_and_open_no_pr(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    run(runner, report_only(base), job_id="agent-a", prompt_version="agent-v3")
    stdin = calls(env)[0]["stdin"]
    assert "push nothing and open no PR" in stdin
    assert "everything the brief asked for was done" in stdin
    assert agent_runner.REFUSAL_RULE in stdin and "hard-to-undo" in stdin
    assert "open the PR" not in stdin and "is pushed" not in stdin
    assert "agent/agent-a" in stdin and stdin.endswith("do the thing")


# the outcome


def test_a_report_only_job_with_a_report_a_passed_check_and_no_pr_is_done(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    remote = with_remote(env, repo)
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["outcome"], hb["reason"], hb["pr"], hb["report"]) == (
        "done",
        None,
        None,
        "did the work",
    )
    assert hb["auto_merge"] is False and "pushed" not in hb
    assert remote_branches(remote) == ""
    (attempt,) = attempts(env, "agent-a")
    assert attempt["outcome"] == "done" and attempt["report_only"] is True


@pytest.mark.parametrize("report", ["", "  \n\t"])
def test_a_blank_report_is_no_report(env, monkeypatch, report):
    monkeypatch.setenv("FAKE_CLAUDE_REPORT", report)
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    hb = run(runner, report_only(base))
    assert (hb["outcome"], hb["reason"], hb["report"]) == ("failed", "no_report", report)


def test_a_failed_check_is_check_failed_and_the_report_comes_back(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="check-failed", pr_lookup=no_pr)
    hb = run(runner, report_only(base))
    assert (hb["outcome"], hb["reason"], hb["report"]) == ("failed", "check_failed", "did the work")


def test_no_report_wins_over_check_failed(env, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_REPORT", " ")
    runner, _repo, base = make_runner(env, monkeypatch, mode="check-failed", pr_lookup=no_pr)
    assert run(runner, report_only(base))["reason"] == "no_report"


def test_a_pr_is_unexpected_and_the_hand_back_carries_it(env, monkeypatch):
    # it wins over a failed check and a blank report
    monkeypatch.setenv("FAKE_CLAUDE_REPORT", " ")
    runner, _repo, base = make_runner(env, monkeypatch, mode="check-failed")
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["outcome"], hb["reason"]) == ("failed", "unexpected_pr")
    assert hb["pr"] == {"number": 7, "url": PR["url"]} and hb["auto_merge"] is True
    assert attempts(env, "agent-a")[0]["pr"] == 7


@pytest.mark.parametrize("state", ["OPEN", "MERGED", "CLOSED"])
def test_a_pr_found_only_by_the_job_list_is_unexpected_too(env, monkeypatch, state):
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr, pr_list=rows(state))
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["outcome"], hb["reason"], hb["report"]) == (
        "failed",
        "unexpected_pr",
        "did the work",
    )
    assert hb["pr"] == {"number": 9, "url": ""}
    # the list does not say whether auto-merge is on: an open PR counts as on
    assert hb["auto_merge"] is (state == "OPEN")


def test_a_gh_that_cannot_say_is_pr_unknown(env, monkeypatch):
    # it wins over a failed check: whether something was published comes first
    runner, _repo, base = make_runner(
        env, monkeypatch, mode="check-failed", pr_lookup=no_pr, pr_list=lambda repo, job_id: None
    )
    hb = run(runner, report_only(base))
    assert (hb["outcome"], hb["reason"], hb["pr"], hb["report"]) == (
        "failed",
        "pr_unknown",
        None,
        "did the work",
    )


def test_the_profiles_hand_back_checks_still_run_for_a_report_only_job(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="no-stamp", pr_lookup=no_pr)
    hb = run(runner, report_only(base))
    assert (hb["outcome"], hb["reason"], hb["stamp"]["resumes"]) == ("failed", "bad_output", 2)


# follow-ups


def test_follow_ups_of_a_report_only_job_stay_report_only(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    run(runner, report_only(base), job_id="agent-a", prompt_version="agent-v3")
    for job_id, of in (("agent-b", "agent-a"), ("agent-c", "agent-b")):
        hb = run(
            runner, follow_up(of, "measure once more"), job_id=job_id, prompt_version="agent-v3"
        )
        assert (hb["outcome"], hb["reason"], hb["pr"]) == ("done", None, None)
        assert attempts(env, job_id)[0]["report_only"] is True
        stdin = calls(env)[-1]["stdin"]
        assert "push nothing and open no PR" in stdin and stdin.endswith("measure once more")
        assert "about your PR" not in stdin and "open the PR" not in stdin
        assert agent_runner.REFUSAL_RULE in stdin


def test_a_registry_entry_from_before_report_only_is_a_normal_job(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    run(runner, brief_bytes(base), job_id="agent-a")
    assert "report_only" not in attempts(env, "agent-a")[0]  # the same record as before
    hb = run(runner, follow_up("agent-a", "note"), job_id="agent-b")
    assert (hb["outcome"], hb["reason"]) == ("failed", "not_delivered")
    assert calls(env)[-1]["stdin"] == agent_runner.FOLLOW_UP_NOTE + "note"


def test_the_submitter_of_a_follow_up_cannot_make_it_report_only(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    run(runner, brief_bytes(base), job_id="agent-a")
    raw = follow_up("agent-a", "note").replace(b'"profile"', b'"report_only": true, "profile"')
    assert run(runner, raw, job_id="agent-b")["reason"] == "not_delivered"


# the worker pushes nothing


def test_a_decision_stop_pushes_nothing_and_keeps_the_commits(env, monkeypatch):
    runner, repo, base = decision_runner(env, monkeypatch, mode="decision")
    remote = with_remote(env, repo)
    hb = run(runner, report_only(base), job_id="agent-q")
    assert (hb["outcome"], hb["pushed"], hb["pr"]) == ("needs_decision", False, None)
    assert remote_branches(remote) == ""
    wt = env / "wt" / "agent-q"
    # the agent's one commit; the worker made none, and left its uncommitted file alone
    assert git("rev-list", "--count", f"{base}..HEAD", cwd=wt) == "1"
    assert git("status", "--porcelain", cwd=wt) == "?? notes.md"

    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    run(runner, follow_up("agent-q", "go with exact"), job_id="agent-r", prompt_version="agent-v3")
    stdin = calls(env)[-1]["stdin"]
    assert "The maintainer's answer" in stdin and "push nothing and open no PR" in stdin


def test_a_time_limit_pushes_nothing_and_keeps_the_commits(env, monkeypatch):
    runner, _repo, base, remote = timed_out(env, monkeypatch, pr_lookup=no_pr)
    hb = run(runner, report_only(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"], hb["pushed"]) == ("failed", "timeout", False)
    assert remote_branches(remote) == ""
    assert git("rev-list", "--count", f"{base}..HEAD", cwd=env / "wt" / "agent-q") == "1"


def test_the_seed_scan_still_applies(env, monkeypatch):
    runner, base, remote = seeded(env, monkeypatch, mode="ok", pr_lookup=no_pr)
    hb = run(runner, report_only(base), job_id="agent-q")
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_input")
    assert remote_branches(remote) == ""


# the worktree does not stay for ever


def test_cleanup_takes_a_done_report_only_worktree_like_a_failed_one(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    run(runner, report_only(base), job_id="agent-a")
    run(runner, follow_up("agent-a", "again"), job_id="agent-b")
    reg = worktree.Registry(env / "wt" / "registry.json")
    head = git("rev-parse", "HEAD", cwd=env / "wt" / "agent-a")
    assert worktree.cleanup(reg, lambda path, number: None) == []  # young: a person may look
    later = worktree.Registry(reg.path, now=lambda: reg.now() + worktree.STALE_SECONDS + 1)
    assert worktree.cleanup(later, lambda path, number: None) == ["agent-a", "agent-b"]
    assert not (env / "wt" / "agent-a").exists()
    assert git("rev-parse", "agent/agent-a", cwd=repo) == head  # the commits stay on the branch
