"""ADR 0140: reading a branch's PRs for the seed-file stop never turns doubt into "nothing open"."""

import subprocess
from pathlib import Path

from fleet_worker.agent import github


def pr(number, state, auto=False):
    return {
        "number": number,
        "url": f"u{number}",
        "state": state,
        "autoMergeRequest": {} if auto else None,
    }


def test_a_malformed_row_makes_the_list_unknown_not_shorter(monkeypatch):
    # dropping the row would hide the one open PR and read as "nothing open"
    monkeypatch.setattr(
        github, "_gh_json", lambda args, cwd: [pr(1, "CLOSED"), {"number": "7", "state": "OPEN"}]
    )
    assert github._branch_prs(Path("."), "agent/x") is None


def test_a_list_that_reaches_the_limit_is_unknown(monkeypatch):
    # a full page may have more PRs beyond it, one of them open
    seen = {}

    def full(args, cwd):
        seen["limit"] = int(args[args.index("--limit") + 1])
        return [pr(n, "CLOSED") for n in range(seen["limit"])]

    monkeypatch.setattr(github, "_gh_json", full)
    assert github._branch_prs(Path("."), "agent/x") is None
    assert seen["limit"] >= 100


def test_the_stop_names_the_pr_it_closed_not_an_older_merged_one(monkeypatch):
    # a follow-up reuses the first job's branch: its old merged PR must not be named as this job's PR
    reads = iter([[pr(3, "MERGED"), pr(9, "OPEN", auto=True)], [pr(3, "MERGED"), pr(9, "CLOSED")]])
    monkeypatch.setattr(github, "_gh_json", lambda args, cwd: next(reads))
    monkeypatch.setattr(
        github.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 0, "", "")
    )
    got = github.gh_stop_pr(Path("."), "agent/x", "closed")
    assert (got["number"], got["stopped"]) == (
        9,
        False,
    )  # still False: a merged PR is on the branch
