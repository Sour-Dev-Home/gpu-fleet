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
from fleet_worker.loop import JobFailed
from test_agent_followup import follow_up
from test_agent_runner import PR, calls, run
from test_agent_runner import make_runner as _make_runner


def delivered(wt, branch):
    """The PR exists once the agent has delivered (the fake writes .stamp then); a decision stops before that."""
    return PR if (wt / ".stamp").exists() else None


def make_runner(tmp_path, monkeypatch, mode="ok", **profile):
    profile.setdefault("pr_lookup", delivered)
    return _make_runner(tmp_path, monkeypatch, mode=mode, **profile)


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


def decision_runner(env, monkeypatch, lookup, prs=lambda repo, job_id: [], **profile):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "decision")
    repo, base = make_repo(env)
    remote = with_remote(env, repo)
    profiles = load_profiles(write_profiles(env / "profiles.json", repo, env, **profile))
    agent = make_agent(profiles, pr_lookup=lookup, pr_list=prs, worker_name="laptop")
    return agent, base, remote


def test_a_decision_is_asked_but_nothing_pushed_when_gh_cannot_say_whether_a_pr_exists(
    env, monkeypatch, caplog
):
    # gh failed: a PR with auto-merge on may exist, and a WIP push onto its branch could merge half-done work
    runner, base, remote = decision_runner(
        env, monkeypatch, lambda wt, branch: None, prs=lambda repo, job_id: None
    )
    with caplog.at_level("WARNING"):
        hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["pushed"]) == ("needs_decision", False)
    assert hb["decision"] == DECISION
    assert git("branch", "--list", cwd=remote) == ""
    assert any("could not check for a PR" in r.getMessage() for r in caplog.records)


def test_a_decision_is_ignored_when_the_job_list_shows_a_pr_the_branch_lookup_missed(
    env, monkeypatch
):
    rows = [{"number": 9, "state": "OPEN", "head": "agent/agent-q"}]
    runner, base, remote = decision_runner(
        env, monkeypatch, lambda wt, branch: None, prs=lambda repo, job_id: rows
    )
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert hb["outcome"] != "needs_decision" and "decision" not in hb
    assert git("branch", "--list", cwd=remote) == ""


def test_a_pr_on_another_attempts_branch_does_not_stop_this_attempts_push(env, monkeypatch):
    rows = [{"number": 8, "state": "CLOSED", "head": "agent/agent-q-1"}]
    runner, base, remote = decision_runner(
        env, monkeypatch, lambda wt, branch: None, prs=lambda repo, job_id: rows
    )
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["pushed"]) == ("needs_decision", True)
    assert "agent/agent-q" in git("branch", "--list", cwd=remote)


def test_a_decision_hands_back_no_pr_when_the_lookup_finds_none(env, monkeypatch):
    seen = []
    runner, base, _ = decision_runner(env, monkeypatch, lambda wt, branch: seen.append(wt))
    hb = run(runner, brief_bytes(base))
    assert seen != []  # M3: the PR is always looked up
    assert (hb["outcome"], hb["pr"]) == ("needs_decision", None)


def test_a_decision_is_ignored_when_a_pr_already_exists(env, monkeypatch, caplog):
    # a PR exists: the agent is delivering, so the decision is dropped and the normal path runs (and fails its check here)
    pr = {"number": 9, "url": "https://github.invalid/o/r/pull/9", "auto_merge": False}
    runner, base, remote = decision_runner(env, monkeypatch, lambda wt, branch: pr)
    with caplog.at_level("WARNING"):
        hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert hb["outcome"] != "needs_decision" and "decision" not in hb
    assert any("decision ignored" in r.getMessage() for r in caplog.records)
    assert git("branch", "--list", cwd=remote) == ""  # nothing pushed on the decision's behalf


def test_a_decision_during_a_check_resume_is_failed_bad_output(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="decision-on-resume")
    with_remote(env, repo)
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_output")
    assert len(calls(env)) == 2  # the run, one resume: the decision ended it


def test_an_agent_v1_job_ignores_a_decision_and_takes_the_old_path(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    remote = with_remote(env, repo)
    hb = run(runner, brief_bytes(base), job_id="agent-q", prompt_version="agent-v1")
    # no .stamp: the old checks-and-PR path ran, resumed twice, and failed; nothing was pushed
    assert hb["outcome"] == "failed" and "decision" not in hb
    assert len(calls(env)) == 3  # the run and both hand-back-check resumes
    assert git("branch", "--list", cwd=remote) == ""
    assert "decision" not in calls(env)[0]["stdin"]  # the v1 preamble does not mention the stop


def test_an_agent_v2_job_gets_the_decision_policy_and_a_v1_job_does_not(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base), job_id="agent-a", prompt_version="agent-v1")
    run(runner, brief_bytes(base), job_id="agent-b")
    v1, v2 = calls(env)
    assert "hard-to-undo" not in v1["stdin"] and "hard-to-undo" in v2["stdin"]


def test_work_that_cannot_be_pushed_hands_back_pushed_false(env, monkeypatch):
    # I1: a bad remote URL. A hand-back must never claim a push that did not happen.
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    git("remote", "add", "origin", str(env / "no-such-remote.git"), cwd=repo)
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["pushed"]) == ("needs_decision", False)


def test_a_pushed_decision_says_pushed_true(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    with_remote(env, repo)
    assert run(runner, brief_bytes(base))["pushed"] is True


def test_a_rejecting_pre_commit_hook_stops_the_push(env, monkeypatch):
    # C1: the profile's hooks guard the snapshot commit: when they refuse it, nothing is pushed
    monkeypatch.setenv("FAKE_CLAUDE_HOOK", "reject")
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    remote = with_remote(env, repo)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert (hb["outcome"], hb["pushed"]) == ("needs_decision", False)
    assert git("branch", "--list", cwd=remote) == ""  # the remote has no branch at all
    assert (env / "wt" / "agent-q" / "notes.md").exists()  # the work is still on the laptop


def test_a_hook_that_fixes_files_and_fails_once_is_retried_once(env, monkeypatch):
    mark = (env / "hook-ran").as_posix()
    monkeypatch.setenv("FAKE_CLAUDE_HOOK", "flaky")
    monkeypatch.setenv("FAKE_CLAUDE_HOOK_MARK", mark)
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    remote = with_remote(env, repo)
    hb = run(runner, brief_bytes(base), job_id="agent-q")
    assert hb["pushed"] is True
    assert "notes.md" in git("ls-tree", "-r", "--name-only", "agent/agent-q", cwd=remote)
    subject = git("log", "-1", "--format=%s", "agent/agent-q", cwd=remote)
    assert subject == "chore(agent): work so far, stopped for a decision"


def test_the_follow_up_to_a_decision_gets_neutral_wording(env, monkeypatch):
    runner, repo, base = make_runner(env, monkeypatch, mode="decision")
    with_remote(env, repo)
    run(runner, brief_bytes(base), job_id="agent-q")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    run(runner, follow_up("agent-q", "go with exact"), job_id="agent-r")
    stdin = calls(env)[-1]["stdin"]
    assert "go with exact" in stdin and "about your PR" not in stdin
    run(
        runner, follow_up("agent-r", "second note"), job_id="agent-s"
    )  # after a normal outcome: the PR wording
    assert "about your PR" in calls(env)[-1]["stdin"]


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


def test_agent_v3_is_current_and_v2_and_v1_jobs_are_still_accepted(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    assert agent_runner.PROMPT_VERSION == "agent-v3"
    assert runner.prompt_versions == frozenset({"agent-v1", "agent-v2", "agent-v3"})
    assert run(runner, brief_bytes(base), prompt_version="agent-v1")["outcome"] == "done"
    assert run(runner, brief_bytes(base), prompt_version="agent-v2")["outcome"] == "done"


def test_the_preamble_says_a_denied_call_is_not_reached_another_way(env, monkeypatch):
    # ADR 0141: "adapt" invited a job to redo a refused action by another route
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base), prompt_version="agent-v3")
    (call,) = calls(env)
    assert "do not reach it another way" in call["stdin"]
    assert "adapt" not in call["stdin"]
    assert "List each denied call in denied_calls." in call["stdin"]


def test_a_queued_agent_v2_job_keeps_the_v2_preamble(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    run(runner, brief_bytes(base), prompt_version="agent-v2")
    (call,) = calls(env)
    assert "adapt" in call["stdin"] and "hard-to-undo" in call["stdin"]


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


def by_branch(branch_with_pr):
    """gh as it answers a lookup by branch name: the PR only for its own branch, once delivered (as `delivered`). A
    lookup that names no branch is the current-branch resolution that missed PR #2398 (job agent-d337db21edf602601042),
    so it finds nothing."""
    return lambda wt, branch=None: delivered(wt, branch) if branch == branch_with_pr else None


def gh_search(rows):
    """gh_agent_prs as gh answers it: `head:agent/<id>` matches the branch name as a prefix."""
    return lambda repo, job_id: [r for r in rows if r["head"].startswith(f"agent/{job_id}")]


def test_a_follow_up_that_answers_a_decision_finds_its_pr_by_the_first_jobs_branch(
    env, monkeypatch
):
    # the follow-up has its own job id, but it resumes on agent/agent-q, pushed by the decision stop with no upstream
    runner, base, _remote = decision_runner(env, monkeypatch, by_branch("agent/agent-q"))
    assert run(runner, brief_bytes(base), job_id="agent-q")["pushed"] is True
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    hb = run(runner, follow_up("agent-q", "go with exact"), job_id="agent-r")
    assert (hb["outcome"], hb["reason"], hb["pr"]) == (
        "done",
        None,
        {"number": 7, "url": PR["url"]},
    )
    assert worktree.Registry(env / "wt" / "registry.json").latest("agent-r")["pr"] == 7


def test_a_follow_ups_decision_is_ignored_when_the_first_jobs_branch_has_a_pr(env, monkeypatch):
    # the follow-up asks again; its PR sits on agent/agent-q, which a list by the follow-up's own id never names
    rows = [{"number": 9, "state": "OPEN", "head": "agent/agent-q"}]
    runner, base, remote = decision_runner(
        env, monkeypatch, lambda wt, branch=None: None, prs=lambda repo, job_id: []
    )
    run(runner, brief_bytes(base), job_id="agent-q")
    pushed = git("rev-parse", "agent/agent-q", cwd=remote)
    runner = make_agent(
        load_profiles(env / "profiles.json"),
        pr_lookup=lambda wt, branch=None: None,
        pr_list=gh_search(rows),
        worker_name="laptop",
    )
    hb = run(runner, follow_up("agent-q", "go with exact"), job_id="agent-r")
    assert hb["outcome"] != "needs_decision" and "decision" not in hb
    assert (
        git("rev-parse", "agent/agent-q", cwd=remote) == pushed
    )  # no WIP commit on the PR's branch


def test_a_follow_ups_decision_guard_looks_the_pr_up_by_the_first_jobs_branch(env, monkeypatch):
    # the PR answers only to its branch by name; the search finds nothing (index lag), so only the named lookup
    # can see it. Without the branch, the guard would push a WIP commit onto the PR's branch.
    runner, base, remote = decision_runner(
        env, monkeypatch, lambda wt, branch=None: None, prs=lambda repo, job_id: []
    )
    run(runner, brief_bytes(base), job_id="agent-q")
    pushed = git("rev-parse", "agent/agent-q", cwd=remote)
    runner = make_agent(
        load_profiles(env / "profiles.json"),
        pr_lookup=lambda wt, branch=None: PR if branch == "agent/agent-q" else None,
        pr_list=lambda repo, job_id: [],
        worker_name="laptop",
    )
    hb = run(runner, follow_up("agent-q", "go with exact"), job_id="agent-r")
    assert hb["outcome"] != "needs_decision" and "decision" not in hb
    assert git("rev-parse", "agent/agent-q", cwd=remote) == pushed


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


def seeded(env, monkeypatch, mode, gh=None, stop=None, **profile):
    """A profile with one seed file the fake agent force-adds to its commit (ADR 0140); a bare origin to push to.
    The PR stop is a stub that asks nothing (never the real gh, which depends on GH_REPO and the login); a test of
    the stop itself passes `gh`, a subprocess.run stand-in the real gh_stop_pr then runs through."""
    from fleet_worker.agent import github

    monkeypatch.setenv("FAKE_CLAUDE_FORCE_ADD", "secret.txt")
    stop = stop or (lambda wt, branch, message: None)
    if gh is not None:
        monkeypatch.setattr(github.subprocess, "run", gh)
        stop = github.gh_stop_pr
    runner, repo, _ = make_runner(
        env, monkeypatch, mode=mode, seed_files=["secret.txt"], pr_stop=stop, **profile
    )
    remote = with_remote(env, repo)
    (repo / ".gitignore").write_text("secret.txt\n", encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "ignore", cwd=repo)
    (repo / "secret.txt").write_text("private", encoding="utf-8")
    return runner, git("rev-parse", "HEAD", cwd=repo), remote


@pytest.mark.parametrize("mode", ["ok", "decision"])
def test_a_job_that_commits_a_seed_file_fails_and_pushes_nothing(env, monkeypatch, mode):
    runner, base, remote = seeded(env, monkeypatch, mode)
    hb = run(
        runner, brief_bytes(base)
    )  # a hand-back, not a /fail: the job is not rerun on a new branch
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_input")
    assert "private" not in json.dumps(hb)
    assert git("branch", "--list", cwd=remote) == ""


@pytest.mark.parametrize("mode", ["ok", "decision"])
def test_a_seed_committed_and_removed_again_is_still_found(env, monkeypatch, mode):
    # base..HEAD compares trees and sees nothing; the history that would be pushed still carries the seed
    monkeypatch.setenv("FAKE_CLAUDE_ADD_THEN_REMOVE", "secret.txt")
    runner, base, remote = seeded(env, monkeypatch, mode)
    monkeypatch.delenv("FAKE_CLAUDE_FORCE_ADD")
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_input")
    assert git("branch", "--list", cwd=remote) == ""


def test_the_worker_commit_that_sweeps_a_seed_in_is_not_pushed(env, monkeypatch):
    # the agent leaves .gitignore edited and uncommitted, so the worker's own `git add -A` takes the seed in
    monkeypatch.setenv("FAKE_CLAUDE_DROP_IGNORE", "1")
    runner, base, remote = seeded(env, monkeypatch, "decision")
    monkeypatch.delenv("FAKE_CLAUDE_FORCE_ADD")
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_input")
    assert git("branch", "--list", cwd=remote) == ""


CANNOT_CHECK = (
    "Closed by the fleet worker: the seed-file check could not run. Its contents must not merge until a person "
    "checks the branch."
)


def test_a_follow_up_with_no_recorded_base_cannot_check_seeds_and_fails_bad_input(env, monkeypatch):
    runner, base, _ = seeded(env, monkeypatch, "ok")
    monkeypatch.delenv("FAKE_CLAUDE_FORCE_ADD")
    run(runner, brief_bytes(base), job_id="agent-q")
    reg = worktree.Registry(env / "wt" / "registry.json")
    jobs = reg._read()  # an entry from before the base was recorded
    del jobs["agent-q"][0]["base"]
    reg._write(jobs)
    hb = run(runner, follow_up("agent-q", "more"), job_id="agent-r")
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_input")


def test_a_follow_up_with_no_recorded_base_stops_the_pr(env, monkeypatch):
    gh = StubGh()
    runner, base, _ = seeded(env, monkeypatch, "ok", gh=gh)
    monkeypatch.delenv("FAKE_CLAUDE_FORCE_ADD")
    run(runner, brief_bytes(base), job_id="agent-q")
    gh.calls.clear()
    reg = worktree.Registry(env / "wt" / "registry.json")
    jobs = reg._read()
    del jobs["agent-q"][0]["base"]
    reg._write(jobs)
    hb = run(runner, follow_up("agent-q", "more"), job_id="agent-r")
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_input")
    assert hb["pr_stopped"] is True
    close = next(c for c in gh.calls if c[:2] == ["pr", "close"])
    assert close[close.index("--comment") + 1] == CANNOT_CHECK


def test_a_scan_that_cannot_run_stops_the_pr_and_keeps_its_own_reason(env, monkeypatch):
    gh = StubGh()
    runner, base, _ = seeded(env, monkeypatch, "ok", gh=gh)

    def broken(path, base, seeds):
        raise JobFailed("model_error", "git log exit 128", retryable=True)

    monkeypatch.setattr(worktree, "committed_seed", broken)
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "model_error")
    assert hb["pr_stopped"] is True
    close = next(c for c in gh.calls if c[:2] == ["pr", "close"])
    assert close[close.index("--comment") + 1] == CANNOT_CHECK


class StubGh:
    """subprocess.run for the gh helpers: records each call; `fail` is a gh subcommand that exits 1 (`fail_call`:
    only on its Nth call). One PR (#9): open with auto-merge on until a merge --disable-auto / close succeeds.
    `no_pr`: the branch has none."""

    real = staticmethod(subprocess.run)  # git and the fake claude go through the same module
    URL = "https://github.invalid/o/r/pull/9"

    def __init__(self, fail=None, fail_call=None, no_pr=False):
        self.calls, self.fail, self.fail_call, self.no_pr = [], fail, fail_call, no_pr
        self.open, self.auto, self.seen = True, True, {}

    def __call__(self, cmd, **kw):
        if cmd[0] != "gh":
            return self.real(cmd, **kw)
        self.calls.append(cmd[1:])
        sub = " ".join(cmd[1:3])
        self.seen[sub] = self.seen.get(sub, 0) + 1
        if sub == self.fail and self.fail_call in (None, self.seen[sub]):
            return subprocess.CompletedProcess(cmd, 1, "", "")
        if sub == "pr list":
            rows = [] if self.no_pr else [{"number": 9, "url": self.URL, "state": "OPEN" if self.open else "CLOSED",
                                           "autoMergeRequest": {"mergeMethod": "SQUASH"} if self.auto else None}]  # fmt: skip
            return subprocess.CompletedProcess(cmd, 0, json.dumps(rows), "")
        if sub == "pr merge":
            self.auto = False
        if sub == "pr close":
            self.open = False
        return subprocess.CompletedProcess(cmd, 0, "", "")


def test_a_seed_hit_turns_auto_merge_off_closes_the_pr_and_records_it(env, monkeypatch):
    gh = StubGh()
    runner, base, _ = seeded(env, monkeypatch, "ok", gh=gh)
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == ("failed", "bad_input")
    assert hb["pr"]["number"] == 9 and hb["auto_merge"] is False
    assert hb["pr_stopped"] is True
    merge = next(c for c in gh.calls if c[:2] == ["pr", "merge"])
    assert merge[2:] == ["9", "--disable-auto"]
    close = next(c for c in gh.calls if c[:2] == ["pr", "close"])
    assert close[2] == "9" and "--comment" in close
    comment = close[close.index("--comment") + 1]
    assert comment == (
        "Closed by the fleet worker: a seed file was committed (path: secret.txt). "
        "Its contents must not merge."
    )
    assert gh.calls.index(merge) < gh.calls.index(close)
    (attempt,) = worktree.Registry(env / "wt" / "registry.json").attempts("agent-0123")
    assert attempt["pr"] == 9


@pytest.mark.parametrize(
    "fail, fail_call, pr_number, stopped, auto_merge",
    [
        # cannot even find the PR: "could not tell", never "stopped" (the PR is the lookup stub's #7, found as usual)
        ("pr list", 1, 7, None, True),
        ("pr merge", None, 9, False, True),  # auto-merge is still on
        ("pr close", None, 9, False, False),  # still open
        (
            "pr list",
            2,
            9,
            None,
            True,
        ),  # the re-read fails: what it knew before the stop, "could not tell"
    ],
)
def test_a_gh_step_that_fails_while_stopping_the_pr_never_claims_stopped(
    env, monkeypatch, fail, fail_call, pr_number, stopped, auto_merge
):
    runner, base, _ = seeded(env, monkeypatch, "ok", gh=StubGh(fail=fail, fail_call=fail_call))
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"]) == (
        "failed",
        "bad_input",
    )  # the real reason is never hidden
    assert (hb["pr"] and hb["pr"]["number"], hb["pr_stopped"], hb["auto_merge"]) == (
        pr_number,
        stopped,
        auto_merge,
    )


def test_the_hand_back_reports_the_prs_state_as_gh_reads_it_again(env, monkeypatch):
    class Merged(StubGh):  # the PR merged between the two reads: auto-merge was not stopped in time
        def __call__(self, cmd, **kw):
            r = super().__call__(cmd, **kw)
            if cmd[0] == "gh" and cmd[1:3] == ["pr", "list"] and self.seen["pr list"] == 2:
                r.stdout = json.dumps(
                    [{"number": 9, "url": self.URL, "state": "MERGED", "autoMergeRequest": None}]
                )
            return r

    runner, base, _ = seeded(env, monkeypatch, "ok", gh=Merged())
    hb = run(runner, brief_bytes(base))
    assert (hb["pr"]["number"], hb["pr_stopped"]) == (9, False)


def test_a_branch_with_no_pr_has_nothing_open_to_stop(env, monkeypatch):
    gh = StubGh(no_pr=True)
    runner, base, _ = seeded(env, monkeypatch, "ok", gh=gh)
    hb = run(runner, brief_bytes(base))
    assert (hb["reason"], hb["pr_stopped"]) == ("bad_input", True)
    assert not [c for c in gh.calls if c[:2] in (["pr", "merge"], ["pr", "close"])]


def test_a_gh_that_raises_never_hides_bad_input_and_is_not_stopped(env, monkeypatch):
    real = subprocess.run

    def boom(cmd, **k):
        if cmd[0] != "gh":
            return real(cmd, **k)
        raise FileNotFoundError("gh")

    runner, base, _ = seeded(env, monkeypatch, "ok", gh=boom)
    hb = run(runner, brief_bytes(base))
    assert (hb["outcome"], hb["reason"], hb["pr_stopped"]) == ("failed", "bad_input", None)


@pytest.mark.parametrize("value", [1, 0, 0.0, "yes"])
def test_a_stop_answer_that_is_not_a_real_bool_is_reported_as_unknown(env, monkeypatch, value):
    # 1 == True, so `in (True, False)` let 1, 0 and 0.0 through as if gh had said stopped or not
    stop = lambda wt, branch, message: {
        "number": 9,
        "url": "u",
        "auto_merge": False,
        "stopped": value,
    }
    runner, base, _ = seeded(env, monkeypatch, "ok", stop=stop)
    assert run(runner, brief_bytes(base))["pr_stopped"] is None


def test_a_job_that_hands_back_without_a_seed_has_no_pr_stopped_field(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, mode="ok")
    assert "pr_stopped" not in run(runner, brief_bytes(base))
