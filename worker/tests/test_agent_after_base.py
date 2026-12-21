"""ADR 0130: a job with base "after" starts from the profile repo's origin/main once its predecessors' PRs are merged;
while one is open the lease goes back; a predecessor that will never merge blocks it; a gh error is not "unmerged"."""

import json
import os
import subprocess

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git, make_repo, sha, write_profiles
from fakes import DeclaringBroker, FakeClock, FakeStore
from fleet_worker.agent import after, worktree
from fleet_worker.agent.profile import load_profiles
from fleet_worker.agent.runner import make_agent
from fleet_worker.agent.tailnet import FolderTailnet, TailnetStore
from fleet_worker.loop import JobFailed, ReleaseLease, Worker
from fleet_worker.protocol import Job, Lease
from test_agent_runner import PR

PRE = "agent-aaaaaaaaaaaaaaaaaaaa"
PRE2 = "agent-bbbbbbbbbbbbbbbbbbbb"


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "calls.jsonl"))
    return tmp_path


def pr(job_id, state, n=1, suffix=""):
    return {"number": n, "state": state, "head": f"agent/{job_id}{suffix}"}


# ---- the verdict on one predecessor ----


@pytest.mark.parametrize(
    ("prs", "want"),
    [
        ([pr(PRE, "MERGED")], "merged"),
        ([pr(PRE, "OPEN")], "open"),
        ([pr(PRE, "CLOSED")], "blocked"),  # closed without merging
        ([], "blocked"),  # no PR at all: it failed, or stopped for a decision
        ([pr(PRE2, "MERGED")], "blocked"),  # someone else's
        ([pr(PRE, "CLOSED"), pr(PRE, "MERGED", 2, "-2")], "merged"),  # the rerun's branch merged
        ([pr(PRE, "CLOSED"), pr(PRE, "OPEN", 2, "-3")], "open"),
        ([pr(PRE, "MERGED", 1, "x")], "blocked"),  # agent/<id>x is another job's branch
        ([{"number": 1, "state": "MERGED", "head": f"other/{PRE}"}], "blocked"),
    ],
)
def test_the_verdict_on_a_predecessor(prs, want):
    assert after.verdict(prs, PRE) == want


# ---- resolving the base ----

NEW = "d" * 40


def resolve(prs, fetched=NEW, ids=(PRE,)):
    return after.resolve_base(
        None, ids, prs=lambda repo, pre: prs if prs is None else [p for p in prs if pre in p["head"]],
        fetch_main=lambda repo: fetched,
    )  # fmt: skip


def test_every_predecessor_merged_takes_origin_main():
    assert resolve([pr(PRE, "MERGED"), pr(PRE2, "MERGED")], ids=(PRE, PRE2)) == NEW


def test_an_open_predecessor_gives_the_lease_back():
    with pytest.raises(ReleaseLease):
        resolve([pr(PRE, "MERGED"), pr(PRE2, "OPEN")], ids=(PRE, PRE2))


@pytest.mark.parametrize("prs", [[], [pr(PRE, "CLOSED")]])
def test_a_predecessor_that_will_never_merge_blocks_the_job(prs):
    with pytest.raises(JobFailed) as e:
        resolve(prs)
    assert (e.value.reason, e.value.retryable, e.value.detail) == (
        "blocked_by_predecessor",
        False,
        PRE,
    )


def test_blocked_wins_over_open():
    with pytest.raises(JobFailed):
        resolve([pr(PRE, "OPEN")], ids=(PRE, PRE2))  # PRE2 has no PR


def test_a_gh_error_is_not_unmerged_it_releases():
    with pytest.raises(ReleaseLease):
        after.resolve_base(None, (PRE,), prs=lambda repo, pre: None, fetch_main=lambda repo: NEW)


def test_a_gh_error_on_any_one_predecessor_releases_even_if_another_is_blocked():
    def prs(repo, pre):
        return None if pre == PRE2 else []  # PRE has no PR (would block), PRE2's query failed

    with pytest.raises(ReleaseLease):
        after.resolve_base(None, (PRE2, PRE), prs=prs, fetch_main=lambda repo: NEW)


def test_each_predecessor_is_looked_up_by_its_own_branch_however_old_it_is():
    asked = []

    def prs(repo, pre):
        asked.append(pre)
        return [
            pr(pre, "MERGED")
        ]  # a predecessor from months ago: found because the query names it

    assert after.resolve_base(None, (PRE, PRE2), prs=prs, fetch_main=lambda repo: NEW) == NEW
    assert asked == [PRE, PRE2]


def test_the_gh_query_names_the_branch_and_has_no_recency_window(monkeypatch):
    from fleet_worker.agent import github

    seen = []
    monkeypatch.setattr(github, "_gh_json", lambda args, cwd: seen.append(args) or [
        {"number": 4, "state": "MERGED", "headRefName": f"agent/{PRE}-2"}])  # fmt: skip
    got = github.gh_agent_prs("repo", PRE)
    assert got == [{"number": 4, "state": "MERGED", "head": f"agent/{PRE}-2"}]
    (args,) = seen
    assert args[args.index("--search") + 1] == f"head:agent/{PRE}"
    assert "all" == args[args.index("--state") + 1]


@pytest.mark.parametrize("answer", [None, {"message": "x"}, "text"])
def test_the_gh_query_failing_is_none_not_an_empty_list(monkeypatch, answer):
    from fleet_worker.agent import github

    monkeypatch.setattr(github, "_gh_json", lambda args, cwd: answer)
    assert github.gh_agent_prs("repo", PRE) is None


def test_the_gh_query_finding_nothing_is_an_empty_list(monkeypatch):
    from fleet_worker.agent import github

    monkeypatch.setattr(github, "_gh_json", lambda args, cwd: [])
    assert github.gh_agent_prs("repo", PRE) == []


def _fake_gh(monkeypatch, search, exact):
    """search and exact: what the two queries answer (None: gh failed). Returns the argument lists asked."""
    from fleet_worker.agent import github

    asked = []

    def fake(args, cwd):
        asked.append(args)
        return search if "--search" in args else exact

    monkeypatch.setattr(github, "_gh_json", fake)
    return github, asked


ROW = [{"number": 9, "state": "OPEN", "headRefName": f"agent/{PRE}"}]


def test_an_empty_search_is_confirmed_by_the_exact_branch_query(monkeypatch):
    """The search index lags a new PR by seconds: empty there must not mean "no PR" (it would block for good)."""
    github, asked = _fake_gh(monkeypatch, [], ROW)
    assert github.gh_agent_prs("repo", PRE) == [
        {"number": 9, "state": "OPEN", "head": f"agent/{PRE}"}
    ]
    exact = asked[1]
    assert exact[exact.index("--head") + 1] == f"agent/{PRE}" and "--search" not in exact
    # and through the resolver: the job waits for the merge, it is not blocked
    with pytest.raises(ReleaseLease):
        after.resolve_base(None, (PRE,), prs=github.gh_agent_prs, fetch_main=lambda r: NEW)


def test_both_queries_empty_is_no_pr(monkeypatch):
    github, asked = _fake_gh(monkeypatch, [], [])
    assert github.gh_agent_prs("repo", PRE) == [] and len(asked) == 2


def test_a_found_search_needs_no_confirmation(monkeypatch):
    github, asked = _fake_gh(monkeypatch, ROW, None)
    assert len(github.gh_agent_prs("repo", PRE)) == 1 and len(asked) == 1


@pytest.mark.parametrize(("search", "exact"), [(None, ROW), (None, []), ([], None), ([], "text")])
def test_a_failure_on_either_query_releases(monkeypatch, search, exact):
    github, _ = _fake_gh(monkeypatch, search, exact)
    assert github.gh_agent_prs("repo", PRE) is None  # never [] (which would block)


def test_a_failed_fetch_releases():
    with pytest.raises(ReleaseLease):
        resolve([pr(PRE, "MERGED")], fetched=None)


# ---- through the runner, with a real repo and an origin ----


def origin_for(repo, tmp_path):
    """A bare origin that `repo` pushes main to, and a second clone that can move origin/main on."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    git("remote", "add", "origin", str(bare), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    other = tmp_path / "other"
    subprocess.run(
        ["git", "clone", "-q", str(bare), str(other)], check=True, env={**os.environ, **GIT_ENV}
    )
    return other


def advance(other):
    (other / "merged.txt").write_text("the predecessor's work\n", encoding="utf-8")
    git("add", "-A", cwd=other)
    git("commit", "-q", "-m", "predecessor merged", cwd=other)
    git("push", "-q", "origin", "main", cwd=other)
    return git("rev-parse", "HEAD", cwd=other)


def runner_for(tmp_path, monkeypatch, prs):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(tmp_path)
    other = origin_for(repo, tmp_path)
    profiles = load_profiles(write_profiles(tmp_path / "profiles.json", repo, tmp_path))
    runner = make_agent(
        profiles, pr_lookup=lambda wt, branch: PR, worker_name="laptop", pr_list=lambda r, pre: prs
    )
    return runner, repo, base, other


def run(runner, raw, job_id="agent-0123"):
    def fetch(dest):
        dest.write_bytes(raw)

    return json.loads(
        runner(Job(job_id, sha(raw), "claude-sonnet", "agent-v2"), lambda: None, fetch_input=fetch)
    )


def after_brief(**extra):
    return brief_bytes("after", after=[PRE], **extra)


def test_merged_predecessors_start_the_job_on_the_new_origin_main(env, monkeypatch):
    runner, repo, _base, other = runner_for(env, monkeypatch, [pr(PRE, "MERGED")])
    new = advance(other)
    assert git("rev-parse", "origin/main", cwd=repo) != new  # the checkout has not fetched yet
    hb = run(runner, after_brief())
    assert hb["outcome"] == "done"
    wt = env / "wt" / "agent-0123"
    assert git("merge-base", "HEAD", new, cwd=wt) == new  # the worktree started on it
    assert (wt / "merged.txt").exists()
    (attempt,) = worktree.Registry(env / "wt" / "registry.json").attempts("agent-0123")
    assert attempt["base"] == new


def test_an_open_predecessor_releases_and_makes_nothing(env, monkeypatch):
    runner, _repo, _base, other = runner_for(env, monkeypatch, [pr(PRE, "OPEN")])
    advance(other)
    with pytest.raises(ReleaseLease):
        run(runner, after_brief())
    assert not (env / "wt").exists() or not list((env / "wt").iterdir())
    assert not (env / "calls.jsonl").exists()  # claude never ran


def test_a_blocked_job_fails_before_any_worktree(env, monkeypatch):
    runner, _repo, _base, _other = runner_for(env, monkeypatch, [])
    with pytest.raises(JobFailed) as e:
        run(runner, after_brief())
    assert (e.value.reason, e.value.retryable) == ("blocked_by_predecessor", False)
    assert not (env / "wt").exists() or not list((env / "wt").iterdir())


def test_a_gh_error_releases(env, monkeypatch):
    runner, _repo, _base, _other = runner_for(env, monkeypatch, None)
    with pytest.raises(ReleaseLease):
        run(runner, after_brief())


def test_a_job_with_a_commit_base_ignores_after_and_asks_gh_nothing(env, monkeypatch):
    runner, _repo, base, _other = runner_for(env, monkeypatch, None)  # gh would "error"
    assert run(runner, brief_bytes(base, after=[PRE]))["outcome"] == "done"


# ---- through the loop: release without an attempt, block without a retry ----


def through_the_loop(env, monkeypatch, prs):
    runner, _repo, _base, other = runner_for(env, monkeypatch, prs)
    advance(other)
    raw = after_brief()
    (env / "out").mkdir()
    (env / "out" / f"{sha(raw)}.json").write_bytes(raw)
    clock = FakeClock()
    lease = Lease(
        Job("agent-0123", sha(raw), "claude-sonnet", "agent-v2"),
        "tok",
        600,
        clock(),
        transport="tailnet",
    )
    broker = DeclaringBroker([lease], clock)
    tailnet = FolderTailnet(env / "out", env / "in")
    w = Worker(
        broker,
        FakeStore(),
        runner,
        clock=clock,
        tailnet_store=lambda lease: TailnetStore(lease, tailnet),
    )
    return w, broker


def test_the_loop_gives_an_unmerged_lease_back_without_failing_it(env, monkeypatch):
    w, broker = through_the_loop(env, monkeypatch, [pr(PRE, "OPEN")])
    with pytest.raises(ReleaseLease):
        w.run_once()
    assert [lease.job.job_id for lease in broker.released] == ["agent-0123"]
    assert broker.failed == [] and broker.declared_completions == []


def test_the_loop_fails_a_blocked_job_not_retryable(env, monkeypatch):
    w, broker = through_the_loop(env, monkeypatch, [pr(PRE, "CLOSED")])
    with pytest.raises(JobFailed):
        w.run_once()
    ((_, reason, detail, retryable),) = broker.failed
    assert (reason, detail, retryable) == ("blocked_by_predecessor", PRE, False)
    assert broker.released == []


def test_the_loop_gives_back_on_a_gh_error(env, monkeypatch):
    w, broker = through_the_loop(env, monkeypatch, None)
    with pytest.raises(ReleaseLease):
        w.run_once()
    assert len(broker.released) == 1 and broker.failed == []


def test_fetch_origin_main_is_none_without_an_origin(tmp_path):
    repo, _ = make_repo(tmp_path)
    assert worktree.fetch_origin_main(repo) is None
