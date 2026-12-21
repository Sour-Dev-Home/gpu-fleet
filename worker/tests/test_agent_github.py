"""gh_pr looks the attempt's PR up by its branch name, never by gh's current-branch resolution (job
agent-d337db21edf602601042: `gh pr view` with no argument answered nothing for a branch with an open PR)."""

from pathlib import Path

from fleet_worker.agent import github


def fake_gh(monkeypatch, answer):
    seen = []
    monkeypatch.setattr(github, "_gh", lambda args, cwd: seen.append((args, cwd)) or answer)
    return seen


def test_the_pr_is_looked_up_by_the_attempts_branch(monkeypatch):
    seen = fake_gh(
        monkeypatch, {"number": 5, "url": "https://x.invalid/pull/5", "autoMergeRequest": {}}
    )
    got = github.gh_pr(Path("wt"), "agent/agent-q-2")
    assert seen == [
        (["pr", "view", "agent/agent-q-2", "--json", "number,url,autoMergeRequest"], Path("wt"))
    ]
    assert got == {"number": 5, "url": "https://x.invalid/pull/5", "auto_merge": True}


def test_an_attempt_without_a_recorded_branch_falls_back_to_the_current_branch(monkeypatch):
    seen = fake_gh(monkeypatch, None)
    assert github.gh_pr(Path("wt"), None) is None
    assert seen[0][0] == ["pr", "view", "--json", "number,url,autoMergeRequest"]
