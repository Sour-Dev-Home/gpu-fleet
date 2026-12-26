"""The worktree registry (ADR 0117): every attempt of a job is its own record, so a rerun never hides an older
worktree from cleanup or inherits its PR; cleanup goes by PR, and by age for a failed attempt without one."""

import json
import os
import sys
import threading

import pytest
from agent_fixtures import GIT_ENV, git, make_repo
from fleet_worker.agent import worktree

DAY = 86400.0


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    return make_repo(tmp_path)


class Now:
    def __init__(self, t: float = 1_000_000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def attempt(reg, repo, root, job_id, **fields):
    """A real worktree for the job, recorded as a new attempt; (attempt id, its path)."""
    repo_path, base = repo
    path, branch = worktree.add(repo_path, root, job_id, base, None)
    a = reg.add(job_id, path=str(path), branch=branch, session_id=f"s-{path.name}", profile="demo",
                repo=str(repo_path), **fields)  # fmt: skip
    return a, path


def test_a_rerun_is_a_new_attempt_that_never_merges_into_the_old_one(tmp_path, repo):
    reg = worktree.Registry(tmp_path / "wt" / "registry.json")
    first, p1 = attempt(reg, repo, tmp_path / "wt", "agent-a")
    reg.update("agent-a", first, pr=4, outcome="done")
    second, p2 = attempt(reg, repo, tmp_path / "wt", "agent-a")
    a1, a2 = reg.attempts("agent-a")
    assert (a1["attempt"], a1["path"], a1["pr"]) == (first, str(p1), 4)
    assert (
        (a2["attempt"], a2["path"]) == (second, str(p2)) and "pr" not in a2 and "outcome" not in a2
    )
    assert reg.latest("agent-a")["path"] == str(p2)  # a follow-up resumes the newest session


def test_latest_skips_an_attempt_without_a_session(tmp_path):
    reg = worktree.Registry(tmp_path / "registry.json")
    reg.add("agent-a", path="/srv/a", session_id="s1")
    reg.add("agent-a", path="/srv/a-2")
    assert reg.latest("agent-a")["session_id"] == "s1" and reg.latest("agent-b") is None


def test_forget_drops_one_attempt_only(tmp_path):
    reg = worktree.Registry(tmp_path / "registry.json")
    a = reg.add("agent-a", path="/srv/a", session_id="s1")
    reg.add("agent-a", path="/srv/a-2", session_id="s2")
    reg.forget("agent-a", a)
    assert [x["session_id"] for x in reg.attempts("agent-a")] == ["s2"]


def test_an_old_registry_is_migrated_on_read(tmp_path):
    path = tmp_path / "registry.json"
    old = {"agent-a": {"path": "/srv/a", "branch": "agent/agent-a", "session_id": "s1", "pr": 3},
           "agent-b": {"path": "/srv/a", "session_id": "s1", "follow_up": True}}  # fmt: skip
    path.write_text(json.dumps(old), encoding="utf-8")
    reg = worktree.Registry(path, now=Now())
    (a,) = reg.attempts("agent-a")
    assert (a["path"], a["pr"], a["migrated"], a["created"]) == ("/srv/a", 3, True, 1_000_000.0)
    assert reg.latest("agent-b")["session_id"] == "s1"
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["schema"] == worktree.REGISTRY_SCHEMA and set(doc["jobs"]) == {"agent-a", "agent-b"}
    reg.update("agent-a", a["attempt"], outcome="done")  # its id is stable across reads
    assert worktree.Registry(path).attempts("agent-a")[0]["outcome"] == "done"


def refuse_renames(monkeypatch, times, error=PermissionError):
    """The next `times` renames fail, as on Windows while a scanner or the indexer has the file open."""
    real, calls, naps = os.replace, [], []

    def replace(src, dst):
        calls.append(1)
        if len(calls) <= times:
            raise error("held")
        real(src, dst)

    monkeypatch.setattr(worktree.os, "replace", replace)
    monkeypatch.setattr(worktree.time, "sleep", naps.append)
    return calls, naps


def test_a_registry_save_outlasts_a_short_hold_on_the_file(tmp_path, monkeypatch):
    reg = worktree.Registry(tmp_path / "registry.json")
    reg.add("agent-a", path="/srv/a", session_id="s1")
    calls, naps = refuse_renames(monkeypatch, 4)
    reg.add("agent-a", path="/srv/a-2", session_id="s2")
    assert [x["session_id"] for x in reg.attempts("agent-a")] == ["s1", "s2"]
    # Long enough to help, and short: every other job waits for the registry meanwhile.
    assert len(calls) == 5 and 0.5 <= sum(naps) <= 1.5


def test_a_hold_that_stays_is_an_error_and_keeps_the_old_registry(tmp_path, monkeypatch):
    reg = worktree.Registry(tmp_path / "registry.json")
    reg.add("agent-a", path="/srv/a", session_id="s1")
    calls, _ = refuse_renames(monkeypatch, 99)
    with pytest.raises(PermissionError):
        reg.add("agent-a", path="/srv/a-2", session_id="s2")
    assert len(calls) == 5
    assert [x["session_id"] for x in reg.attempts("agent-a")] == ["s1"]


def test_another_save_error_is_not_retried(tmp_path, monkeypatch):
    calls, naps = refuse_renames(monkeypatch, 99, error=FileNotFoundError)
    with pytest.raises(FileNotFoundError):
        worktree.Registry(tmp_path / "registry.json").add("agent-a", path="/srv/a")
    assert len(calls) == 1 and not naps


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
def test_a_registry_open_in_another_program_is_still_saved(tmp_path):
    reg = worktree.Registry(tmp_path / "registry.json")
    reg.add("agent-a", path="/srv/a", session_id="s1")
    held = reg.path.open(encoding="utf-8")
    release = threading.Timer(0.2, held.close)
    release.start()
    try:
        reg.add("agent-a", path="/srv/a-2", session_id="s2")
    finally:
        release.join()
    assert len(reg.attempts("agent-a")) == 2


def test_a_registry_that_is_not_an_object_is_refused(tmp_path):
    (tmp_path / "registry.json").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(TypeError):
        worktree.Registry(tmp_path / "registry.json").items()


def test_cleanup_reaches_an_older_attempt_of_a_rerun_job(tmp_path, repo):
    # the old bug: a rerun overwrote the job's one entry, so the first worktree was never cleaned up
    reg = worktree.Registry(tmp_path / "wt" / "registry.json")
    first, p1 = attempt(reg, repo, tmp_path / "wt", "agent-a")
    reg.update("agent-a", first, pr=4, outcome="done")
    second, p2 = attempt(reg, repo, tmp_path / "wt", "agent-a")
    reg.update("agent-a", second, pr=5, outcome="done")
    states = {4: "MERGED", 5: "OPEN"}
    assert worktree.cleanup(reg, lambda path, n: states[n]) == ["agent-a"]
    assert not p1.exists() and p2.is_dir()
    assert [x["attempt"] for x in reg.attempts("agent-a")] == [second]


def test_a_stale_pr_of_an_older_attempt_never_removes_the_new_worktree(tmp_path, repo):
    reg = worktree.Registry(tmp_path / "wt" / "registry.json")
    first, _ = attempt(reg, repo, tmp_path / "wt", "agent-a")
    reg.update("agent-a", first, pr=4, outcome="done")
    _second, p2 = attempt(reg, repo, tmp_path / "wt", "agent-a")  # still running: no PR yet
    worktree.cleanup(reg, lambda path, n: "CLOSED")
    assert p2.is_dir()


def test_cleanup_removes_a_failed_attempt_without_a_pr_after_seven_days(tmp_path, repo):
    now = Now()
    reg = worktree.Registry(tmp_path / "wt" / "registry.json", now=now)
    failed, p_failed = attempt(reg, repo, tmp_path / "wt", "agent-f")
    reg.update("agent-f", failed, outcome="failed")
    _crashed, p_crashed = attempt(reg, repo, tmp_path / "wt", "agent-c")  # no hand-back at all
    done, p_done = attempt(reg, repo, tmp_path / "wt", "agent-d")
    reg.update("agent-d", done, outcome="done")  # done without a PR: kept for a human
    never = lambda path, n: pytest.fail("no PR to ask about")

    now.t += 7 * DAY - 1
    assert worktree.cleanup(reg, never) == []
    now.t += 1
    assert sorted(worktree.cleanup(reg, never)) == ["agent-c", "agent-f"]
    assert not p_failed.exists() and not p_crashed.exists() and p_done.is_dir()
    assert {j for j, _ in reg.items()} == {"agent-d"}
    branches = git(
        "for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=repo[0]
    ).split()
    assert "agent/agent-f" in branches  # branches stay


def test_a_follow_up_keeps_a_shared_worktree_younger_than_seven_days(tmp_path, repo):
    now = Now()
    reg = worktree.Registry(tmp_path / "wt" / "registry.json", now=now)
    first, path = attempt(reg, repo, tmp_path / "wt", "agent-a")
    reg.update("agent-a", first, outcome="failed")
    now.t += 6 * DAY
    reg.add("agent-b", path=str(path), session_id="s", repo=str(repo[0]), follow_up_of="agent-a")
    now.t += 2 * DAY  # 8 days after the first, 2 after the follow-up
    assert worktree.cleanup(reg, lambda path, n: None) == [] and path.is_dir()


def test_a_migrated_attempt_without_a_pr_is_never_removed_by_age(tmp_path, repo):
    repo_path, base = repo
    path, _ = worktree.add(repo_path, tmp_path / "wt", "agent-a", base, None)
    (tmp_path / "wt" / "registry.json").write_text(
        json.dumps({"agent-a": {"path": str(path), "repo": str(repo_path), "session_id": "s"}}),
        encoding="utf-8",
    )
    now = Now()
    reg = worktree.Registry(tmp_path / "wt" / "registry.json", now=now)
    now.t += 30 * DAY
    assert worktree.cleanup(reg, lambda path, n: None) == [] and path.is_dir()


def test_discard_removes_the_worktree_and_its_branch(tmp_path, repo):
    repo_path, base = repo
    path, branch = worktree.add(repo_path, tmp_path / "wt", "agent-a", base, None)
    worktree.discard(repo_path, path, branch)
    assert not path.exists()
    assert (
        git("for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=repo_path) == ""
    )
