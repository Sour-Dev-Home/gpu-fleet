"""A job that comes `after` others (ADR 0130): its base is the profile repo's origin/main once the predecessors' PRs are
merged. The broker leased it because every predecessor is `done`; whether their work is merged is the worker's check, by
`gh`, on the predecessors' branches agent/<id> (and agent/<id>-N, the branches of a rerun):

- every predecessor merged: the base is origin/main after a fetch;
- one still open: the lease is given back (ReleaseLease): no attempt, and the job comes round again later;
- one that never will merge (no PR, as after a failure or a decision stop, or a PR closed unmerged): the job fails
  `blocked_by_predecessor`, not retryable, so it never loops. A human cancels it or submits it again;
- `gh` could not say (offline, not logged in, an error): neither merged nor not: the lease is given back, and the
  check runs again at the next lease."""

import re
from collections.abc import Callable, Sequence
from pathlib import Path

from ..loop import JobFailed, ReleaseLease
from . import worktree
from .github import gh_agent_prs


def of_job(prs: Sequence[dict], job_id: str) -> list[dict]:
    """The PRs of one job's own branches, agent/<id> and a rerun's agent/<id>-N: not those of a longer id."""
    branch = re.compile(rf"agent/{re.escape(job_id)}(-[0-9]+)?")
    return [p for p in prs if branch.fullmatch(p["head"])]


def verdict(prs: Sequence[dict], job_id: str) -> str:
    """`merged`, `open` or `blocked` for one predecessor, from the repo's PR list (gh_agent_prs)."""
    mine = of_job(prs, job_id)
    if any(p["state"] == "MERGED" for p in mine):
        return "merged"
    if any(p["state"] == "OPEN" for p in mine):
        return "open"
    return "blocked"


def resolve_base(
    repo: Path,
    after: Sequence[str],
    *,
    prs: Callable[[Path, str], list[dict] | None] = gh_agent_prs,
    fetch_main: Callable[[Path], str | None] = worktree.fetch_origin_main,
) -> str:
    """The commit a job after `after` starts from, or ReleaseLease (not yet), or JobFailed blocked_by_predecessor.
    Each predecessor is looked up by its own branch name: "no PR" blocks only when that query itself worked."""
    verdicts = {}
    for pre in after:
        listed = prs(repo, pre)
        if listed is None:
            raise ReleaseLease  # gh could not say: not "unmerged", just unknown
        verdicts[pre] = verdict(listed, pre)
    for pre, v in verdicts.items():
        if v == "blocked":
            # the id only: a job id is not text of the brief or the work
            raise JobFailed("blocked_by_predecessor", pre, retryable=False)
    if "open" in verdicts.values():
        raise ReleaseLease
    base = fetch_main(repo)
    if base is None:
        raise ReleaseLease  # the fetch failed (offline): try again at the next lease
    return base
