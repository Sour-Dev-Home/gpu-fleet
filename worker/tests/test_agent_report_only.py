"""ADR 0148: a report-only job delivers a report and no PR. It is `done` only with a non-blank report, a passed check
and a confirmed "no PR"; the worker pushes nothing for it; its follow-ups stay report-only."""

import hashlib

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git
from fleet_worker.agent import github, worktree
from fleet_worker.agent import runner as agent_runner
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


# a PR from any attempt of the job


def test_a_rerun_sees_the_pr_of_its_first_attempt(env, monkeypatch):
    found, asked = [], []

    def listed(repo, job_id):
        asked.append(job_id)
        return list(found)

    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr, pr_list=listed)
    assert run(runner, report_only(base), job_id="agent-a")["outcome"] == "done"
    found.extend(rows()(None, None))  # the first attempt's branch has a PR
    for hb in (
        run(runner, report_only(base), job_id="agent-a"),  # the rerun, on agent/agent-a-2
        run(runner, follow_up("agent-a", "again"), job_id="agent-b"),
        run(runner, follow_up("agent-b", "once more"), job_id="agent-c"),
    ):
        assert (hb["outcome"], hb["reason"]) == ("failed", "unexpected_pr")
        assert hb["pr"] == {"number": 9, "url": ""} and hb["pr_state"] == "found"
    assert attempts(env, "agent-a")[1]["branch"] == "agent/agent-a-2"
    # the first job's id, and by name the -N branches its attempts were on
    assert set(asked) == {"agent-a", "agent-a-2"}


def test_a_pr_of_a_similar_id_is_not_the_jobs(env, monkeypatch):
    heads = ["agent/agent-ab", "agent/agent-a-x", "agent/agent-a-2-3", "agent/agent"]
    listed = [{"number": 9, "state": "OPEN", "head": h} for h in heads]
    runner, _repo, base = make_runner(
        env, monkeypatch, pr_lookup=no_pr, pr_list=lambda repo, job_id: listed
    )
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["outcome"], hb["pr"], hb["pr_state"]) == ("done", None, "none")


def test_a_normal_jobs_hand_back_has_no_pr_state(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch)
    assert "pr_state" not in run(runner, brief_bytes(base))


# the endings before delivery say what gh says about a PR


@pytest.mark.parametrize("mode, reason", [("crash", "model_error"), ("no-stamp", "bad_output")])
@pytest.mark.parametrize("listed, state", [(rows(), "found"), (rows(head="x"), "none")])
def test_an_early_failure_carries_the_pr(env, monkeypatch, mode, reason, listed, state):
    runner, _repo, base = make_runner(env, monkeypatch, mode=mode, pr_lookup=no_pr, pr_list=listed)
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["outcome"], hb["reason"], hb["pr_state"]) == ("failed", reason, state)
    assert (hb["pr"] or {}).get("number") == (9 if state == "found" else None)


@pytest.mark.parametrize(
    "listed, state", [(rows(), "found"), (lambda repo, job_id: None, "unknown")]
)
def test_a_time_limit_says_what_gh_says_about_a_pr(env, monkeypatch, listed, state):
    runner, _repo, base, _remote = timed_out(env, monkeypatch, pr_lookup=no_pr, pr_list=listed)
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["reason"], hb["pushed"], hb["pr_state"]) == ("timeout", False, state)
    assert (hb["pr"] or {}).get("number") == (9 if state == "found" else None)


def test_a_preflight_failure_of_a_rerun_carries_the_pr(env, monkeypatch):
    runner, _repo, base = make_runner(
        env, monkeypatch, pr_lookup=no_pr, pr_list=rows(), preflight=[["git", "no-such-command"]]
    )
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["reason"], hb["pr_state"], hb["pr"]["number"]) == ("setup", "found", 9)


@pytest.mark.parametrize(
    "listed, state",
    [(lambda repo, job_id: [], "none"), (lambda repo, job_id: None, "unknown")],
)
def test_a_decision_stop_says_whether_gh_confirmed_no_pr(env, monkeypatch, listed, state):
    runner, _repo, base = make_runner(
        env, monkeypatch, mode="decision", pr_lookup=no_pr, pr_list=listed
    )
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["outcome"], hb["pushed"], hb["pr"], hb["pr_state"]) == (
        "needs_decision",
        False,
        None,
        state,
    )
    assert hb["decision"]["question"]


def test_a_decision_with_a_pr_is_unexpected_and_keeps_the_question(env, monkeypatch):
    runner, _repo, base = make_runner(
        env, monkeypatch, mode="decision", pr_lookup=no_pr, pr_list=rows()
    )
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["outcome"], hb["reason"], hb["pr_state"]) == ("failed", "unexpected_pr", "found")
    assert hb["decision"]["question"] == "Use the cheap or the exact method?"
    assert hb["pr"]["number"] == 9 and hb["report"] == "stopped to ask"
    assert len(calls(env)) == 1  # it asked: the hand-back checks do not resume it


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


@pytest.mark.parametrize("first", ["timeout", "model_error"])
def test_follow_ups_after_a_failure_stay_report_only(env, monkeypatch, first):
    if first == "timeout":
        runner, _repo, base, remote = timed_out(env, monkeypatch, pr_lookup=no_pr)
    else:
        runner, repo, base = make_runner(env, monkeypatch, mode="crash", pr_lookup=no_pr)
        remote = with_remote(env, repo)
    assert run(runner, report_only(base), job_id="agent-a")["reason"] == first
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    hb = run(runner, follow_up("agent-a", "finish it"), job_id="agent-b")
    assert (hb["outcome"], hb["reason"], hb["pr_state"]) == ("done", None, "none")
    assert "push nothing and open no PR" in calls(env)[-1]["stdin"]
    assert attempts(env, "agent-b")[0]["report_only"] is True
    assert remote_branches(remote) == ""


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


def detached_commit(wt) -> str:
    git("checkout", "-q", "--detach", cwd=wt)
    (wt / "elsewhere.txt").write_text("work\n", encoding="utf-8")
    git("add", "elsewhere.txt", cwd=wt)
    git("commit", "-q", "-m", "wip: on a detached HEAD", cwd=wt)
    return git("rev-parse", "HEAD", cwd=wt)


def stale(env):
    reg = worktree.Registry(env / "wt" / "registry.json")
    return worktree.Registry(reg.path, now=lambda: reg.now() + worktree.STALE_SECONDS + 1)


def kept_warnings(caplog):
    return [r for r in caplog.records if "not on any branch" in r.getMessage()]


def test_cleanup_keeps_a_report_only_worktree_whose_commits_are_on_no_branch(
    env, monkeypatch, caplog
):
    runner, repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    run(runner, report_only(base), job_id="agent-a")
    run(runner, follow_up("agent-a", "again"), job_id="agent-b")
    wt = env / "wt" / "agent-a"
    sha = detached_commit(wt)
    with caplog.at_level("WARNING"):
        assert worktree.cleanup(stale(env), lambda path, number: None) == []
    assert wt.exists()
    (warning,) = kept_warnings(caplog)
    assert warning.job_id == "agent-a"
    git("branch", "rescued", sha, cwd=repo)  # now a branch holds it
    assert worktree.cleanup(stale(env), lambda path, number: None) == ["agent-a", "agent-b"]
    assert not wt.exists()


def test_cleanup_keeps_a_report_only_worktree_when_git_cannot_say(env, monkeypatch, caplog):
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    run(runner, report_only(base), job_id="agent-a")
    real = worktree._git

    def broken(*args):
        ran = real(*args)
        if "for-each-ref" in args:
            ran.returncode = 128
        return ran

    monkeypatch.setattr(worktree, "_git", broken)
    with caplog.at_level("WARNING"):
        assert worktree.cleanup(stale(env), lambda path, number: None) == []
    assert (env / "wt" / "agent-a").exists() and len(kept_warnings(caplog)) == 1


def test_cleanup_of_a_normal_job_does_not_look_at_head(env, monkeypatch):
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    run(runner, brief_bytes(base), job_id="agent-a")  # failed: not_delivered
    detached_commit(env / "wt" / "agent-a")
    assert worktree.cleanup(stale(env), lambda path, number: None) == ["agent-a"]


# the branches of a rerun, when the search index lags


def lagging_gh(monkeypatch, exact):
    """The real gh_agent_prs over a gh whose search has not caught up: `exact` maps a --head branch to its answer
    (a list of rows, or None for a failed query); a branch not in it has no PR."""

    def answer(args, cwd):
        if "--search" in args:
            return []
        return exact.get(args[args.index("--head") + 1], [])

    monkeypatch.setattr(github, "_gh_json", answer)
    return github.gh_agent_prs


def test_a_rerun_asks_exactly_about_its_own_and_earlier_branches(env, monkeypatch):
    exact = {}
    pr_list = lagging_gh(monkeypatch, exact)
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr, pr_list=pr_list)
    assert run(runner, report_only(base), job_id="agent-a")["outcome"] == "done"
    # the rerun's own PR, which the search does not show yet
    exact["agent/agent-a-2"] = [{"number": 9, "state": "OPEN", "headRefName": "agent/agent-a-2"}]
    for hb in (
        run(runner, report_only(base), job_id="agent-a"),  # on agent/agent-a-2
        run(runner, report_only(base), job_id="agent-a"),  # on -3: -2 is an earlier attempt's
    ):
        assert (hb["outcome"], hb["reason"], hb["pr_state"]) == ("failed", "unexpected_pr", "found")
        assert hb["pr"]["number"] == 9


def test_a_failed_query_for_its_own_branch_is_pr_unknown(env, monkeypatch):
    pr_list = lagging_gh(monkeypatch, {"agent/agent-a-2": None})
    runner, _repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr, pr_list=pr_list)
    assert run(runner, report_only(base), job_id="agent-a")["outcome"] == "done"
    hb = run(runner, report_only(base), job_id="agent-a")
    assert (hb["reason"], hb["pr_state"]) == ("pr_unknown", "unknown")


# a lookup that raises


def boom(*_args):
    raise RuntimeError("secret text of the error")


@pytest.mark.parametrize("broken", ["pr_lookup", "pr_list"])
@pytest.mark.parametrize(
    "mode, preflight, outcome, reason",
    [
        ("ok", None, "failed", "pr_unknown"),
        ("crash", None, "failed", "model_error"),
        ("decision", None, "needs_decision", None),
        ("ok", [["git", "no-such-command"]], "failed", "setup"),
    ],
)
def test_a_lookup_that_raises_is_unknown_and_keeps_the_hand_back(
    env, monkeypatch, caplog, broken, mode, preflight, outcome, reason
):
    lookups = {"pr_lookup": no_pr, "pr_list": lambda repo, job_id: [], broken: boom}
    extra = {"preflight": preflight} if preflight else {}
    runner, _repo, base = make_runner(env, monkeypatch, mode=mode, **lookups, **extra)
    with caplog.at_level("WARNING"):
        hb = run(runner, report_only(base), job_id="agent-a", prompt_version="agent-v3")
    assert (hb["outcome"], hb["reason"], hb["pr_state"]) == (outcome, reason, "unknown")
    warning = next(r for r in caplog.records if "PR lookup failed" in r.getMessage())
    assert warning.job_id == "agent-a" and "RuntimeError" in warning.getMessage()
    assert "secret text" not in caplog.text


# the worker's PR stop and another attempt's PR


def stopped_job(env, monkeypatch, named, listed, stopped=True):
    """A report-only job that commits a seed: the stop is about PR `named` (None: none) and says `stopped`."""
    stop = {"number": named, "url": "u" if named else None, "auto_merge": False, "stopped": stopped}
    own = {"number": named, "url": "u", "auto_merge": False} if named else None
    runner, base, _remote = seeded(
        env,
        monkeypatch,
        mode="ok",
        stop=lambda wt, branch, message: dict(stop),
        pr_lookup=lambda wt, branch: own and dict(own),
        pr_list=lambda repo, job_id: listed,
    )
    return run(runner, report_only(base), job_id="agent-q")


@pytest.mark.parametrize("named", [None, 5])
def test_an_open_pr_the_stop_did_not_name_is_not_stopped(env, monkeypatch, named):
    listed = [{"number": 9, "state": "OPEN", "head": "agent/agent-q-2"}]
    if named:  # this branch's, closed by the stop: gh pr view still shows it
        listed.append({"number": named, "state": "CLOSED", "head": "agent/agent-q"})
    hb = stopped_job(env, monkeypatch, named, listed)
    assert (hb["reason"], hb["pr_stopped"], hb["pr"]["number"]) == ("bad_input", False, 9)
    assert hb["auto_merge"] is True and "pr" not in attempts(env, "agent-q")[0]


def test_a_stop_stays_stopped_when_no_other_pr_is_open(env, monkeypatch):
    listed = [
        {"number": 5, "state": "OPEN", "head": "agent/agent-q"},  # the search index lags the close
        {"number": 3, "state": "CLOSED", "head": "agent/agent-q-2"},
    ]
    hb = stopped_job(env, monkeypatch, 5, listed)
    assert (hb["pr_stopped"], hb["pr"]["number"]) == (True, 5)
    assert attempts(env, "agent-q")[0]["pr"] == 5


@pytest.mark.parametrize("stopped", [False, None])
def test_a_pr_that_could_not_be_stopped_stays_the_one_named(env, monkeypatch, stopped):
    """It holds the seed: another attempt's open PR must not hide it, here or from cleanup."""
    listed = [
        {"number": 9, "state": "OPEN", "head": "agent/agent-q-2"},
        {"number": 5, "state": "OPEN", "head": "agent/agent-q"},
    ]
    hb = stopped_job(env, monkeypatch, 5, listed, stopped=stopped)
    assert (hb["pr_stopped"], hb["pr"]["number"]) == (False, 5)
    assert attempts(env, "agent-q")[0]["pr"] == 5


@pytest.mark.parametrize("named", [None, 5])
def test_a_stop_is_not_trusted_when_the_other_branches_could_not_be_asked(env, monkeypatch, named):
    hb = stopped_job(env, monkeypatch, named, None)
    assert hb["pr_stopped"] is None and hb["pr_state"] == ("found" if named else "unknown")


# which PR the registry records, and what cleanup does with it


@pytest.mark.parametrize("state", ["CLOSED", "MERGED"])
def test_an_earlier_attempts_pr_is_not_recorded_on_a_later_one(env, monkeypatch, state):
    found = []
    runner, _repo, base = make_runner(
        env, monkeypatch, pr_lookup=no_pr, pr_list=lambda repo, job_id: list(found)
    )
    run(runner, report_only(base), job_id="agent-a")
    found.extend(rows(state)(None, None))  # of agent/agent-a
    hb = run(runner, report_only(base), job_id="agent-a")
    assert hb["reason"] == "unexpected_pr" and hb["pr"]["number"] == 9
    assert "pr" not in attempts(env, "agent-a")[1]
    reg = worktree.Registry(env / "wt" / "registry.json")
    assert worktree.cleanup(reg, lambda path, number: state) == []


@pytest.mark.parametrize("state", ["CLOSED", "MERGED"])
def test_a_report_only_worktree_waits_7_days_even_with_its_pr_closed(env, monkeypatch, state):
    runner, _repo, base = make_runner(env, monkeypatch)  # pr_lookup: this branch's PR 7
    run(runner, report_only(base), job_id="agent-a")
    assert attempts(env, "agent-a")[0]["pr"] == 7
    reg = worktree.Registry(env / "wt" / "registry.json")
    assert worktree.cleanup(reg, lambda path, number: state) == []
    for unsure in ("OPEN", None):
        assert worktree.cleanup(stale(env), lambda path, number, said=unsure: said) == []
    assert worktree.cleanup(stale(env), lambda path, number: state) == ["agent-a"]


def test_cleanup_drops_a_report_only_entry_whose_folder_is_gone(env, monkeypatch, caplog):
    runner, repo, base = make_runner(env, monkeypatch, pr_lookup=no_pr)
    run(runner, report_only(base), job_id="agent-a")
    wt = env / "wt" / "agent-a"
    wt.rename(env / "deleted-by-hand")  # gone from where git and the registry look for it
    with caplog.at_level("WARNING"):
        assert worktree.cleanup(stale(env), lambda path, number: None) == ["agent-a"]
    assert not kept_warnings(caplog) and attempts(env, "agent-a") == []
    assert "/wt/agent-a " not in git("worktree", "list", cwd=repo)
