"""What gh says about an agent's PR (ADR 0117). Any failure (no PR, gh missing, offline) is None: the hand-back says
"no PR" rather than the job failing after the work is done."""

import json
import logging
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)


def _gh_json(args: list[str], cwd: Path) -> object | None:
    try:
        r = subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", check=False, timeout=60)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def _gh(args: list[str], cwd: Path) -> dict | None:
    doc = _gh_json(args, cwd)
    return doc if isinstance(doc, dict) else None


def gh_agent_prs(repo: Path, job_id: str) -> list[dict] | None:
    """The PRs of one agent job's branches (agent/<id> and the rerun branches agent/<id>-N) in any state, as
    [{"number", "state", "head"}]; [] when the query worked and found none; None when gh cannot say (ADR 0130: a gh
    error is never "not merged"). One search by branch name, so a job's age does not matter: GitHub's `head:` qualifier
    matches the branch name as a prefix, and the caller keeps only the exact agent/<id>(-N) names. A branch name after
    "agent/" works as the id too: a follow-up's branch is named after the first job, not after the follow-up."""
    found = _pr_rows(_gh_json(
        ["pr", "list", "--state", "all", "--limit", "50", "--search", f"head:agent/{job_id}",
         "--json", "number,state,headRefName"], repo))  # fmt: skip
    if found is None:
        return None  # a failure on either query releases
    if found:
        return found
    # The search index can lag seconds behind a new PR, and an empty answer blocks a job for good, so an empty (or
    # failed) search is confirmed by the exact-branch query, which does not use the index. The -N rerun branches are
    # covered by the search alone. Both must have worked and found nothing for "no PR".
    exact = _pr_rows(_gh_json(
        ["pr", "list", "--state", "all", "--head", f"agent/{job_id}",
         "--json", "number,state,headRefName"], repo))  # fmt: skip
    return exact  # None (failed), [] (both empty: no PR) or the PR the index had not caught up with


def _pr_rows(doc: object) -> list[dict] | None:
    """gh's JSON list as [{"number", "state", "head"}]; None if gh failed or answered something else."""
    if not isinstance(doc, list):
        return None
    return [
        {"number": d["number"], "state": d["state"], "head": d["headRefName"]}
        for d in doc
        if isinstance(d, dict)
        and isinstance(d.get("number"), int)
        and isinstance(d.get("state"), str)
        and isinstance(d.get("headRefName"), str)
    ]


def gh_pr(worktree: Path, branch: str | None) -> dict | None:
    """The PR of the attempt's branch: {"number", "url", "auto_merge"}, or None. The branch is named: gh's own
    current-branch resolution once answered nothing for a follow-up's branch with an open PR, and the job was handed
    back not_delivered. Only an attempt recorded without a branch falls back to it."""
    target = [branch] if branch else []
    d = _gh(["pr", "view", *target, "--json", "number,url,autoMergeRequest"], worktree)
    if d is None or not isinstance(d.get("number"), int) or not isinstance(d.get("url"), str):
        return None
    return {
        "number": d["number"],
        "url": d["url"],
        "auto_merge": d.get("autoMergeRequest") is not None,
    }


def _branch_prs(worktree: Path, branch: str) -> list[dict] | None:
    """Every PR (any state) whose head is `branch`, as [{"number", "url", "state", "auto_merge"}]; [] when gh worked
    and found none; None when gh cannot say. Not the search index: `--head` is exact and does not lag."""
    doc = _gh_json(["pr", "list", "--head", branch, "--state", "all", "--limit", str(_PR_LIMIT),
                    "--json", "number,url,state,autoMergeRequest"], worktree)  # fmt: skip
    # doubt is None, never a shorter list: a full page may hide more PRs, a dropped row may be the open one
    if not isinstance(doc, list) or len(doc) >= _PR_LIMIT:
        return None
    if not all(
        isinstance(d, dict) and type(d.get("number")) is int and isinstance(d.get("state"), str)
        for d in doc
    ):
        return None
    return [
        {"number": d["number"], "url": d.get("url") if isinstance(d.get("url"), str) else "",
         "state": d["state"], "auto_merge": d.get("autoMergeRequest") is not None}
        for d in doc
    ]  # fmt: skip


_PR_LIMIT = 100  # PRs read per branch; reaching it means "cannot tell"


def gh_stop_pr(worktree: Path, branch: str | None, message: str) -> dict:
    """ADR 0140: stop the job branch's open PRs: auto-merge off, then closed with `message`. Each step is tried
    whatever the one before did; a failure is logged by type name and never raised. A step's exit code proves
    nothing, so the PRs are read again afterwards and the answer is what gh then says.
    {"number", "url", "auto_merge", "stopped"}: the PR (number None when there is none to name), and `stopped`:
      True   gh says no PR of the branch is open or merged, and none has auto-merge on (all closed, or none exist);
      False  a PR is still open, has auto-merge on, or has merged;
      None   gh could not tell. On any doubt it is None or False, never True."""
    unknown = {"number": None, "url": None, "auto_merge": False, "stopped": None}
    if not branch:
        return unknown
    try:
        before = _branch_prs(worktree, branch)
        if before is None:
            return unknown
        opened = [p for p in before if p["state"] == "OPEN"]
        for p in opened:
            n = str(p["number"])
            for step in (
                ["pr", "merge", n, "--disable-auto"],
                ["pr", "close", n, "--comment", message],
            ):
                try:
                    r = subprocess.run(["gh", *step], cwd=worktree, capture_output=True, text=True, encoding="utf-8",
                                       errors="replace", check=False, timeout=60)  # fmt: skip
                    if r.returncode != 0:
                        log.warning(
                            "agent PR stop: gh %s %s failed (exit %s)",
                            step[0],
                            step[1],
                            r.returncode,
                        )
                except (OSError, subprocess.TimeoutExpired) as e:
                    log.warning(
                        "agent PR stop: gh %s %s failed (%s)", step[0], step[1], type(e).__name__
                    )
        after = _branch_prs(worktree, branch)
        if after is None:  # the PRs as they were before the stop: still possibly open
            p = opened[0] if opened else None
            return {"number": p and p["number"], "url": p and p["url"],
                    "auto_merge": bool(p and p["auto_merge"]), "stopped": None}  # fmt: skip
        # name the PR this stop acted on first (a follow-up's branch can also hold the first job's merged PR)
        bad = [p for p in after if p["state"] != "CLOSED" or p["auto_merge"]]
        acted_on = [p for p in after if p["number"] in {o["number"] for o in opened}]
        named = (acted_on or bad or [None])[0]
        return {"number": named and named["number"], "url": named and named["url"],
                "auto_merge": bool(named and named["auto_merge"]), "stopped": not bad}  # fmt: skip
    except Exception as e:  # noqa: BLE001 - never hides the job's own bad_input
        log.warning("agent PR stop failed (%s)", type(e).__name__)
        return unknown


def gh_pr_state(worktree: Path, number: int) -> str | None:
    """OPEN, MERGED or CLOSED, or None when gh cannot say."""
    d = _gh(["pr", "view", str(number), "--json", "state"], worktree)
    state = d.get("state") if d else None
    return state if isinstance(state, str) else None
