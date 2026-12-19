"""What gh says about an agent's PR (ADR 0117). Any failure (no PR, gh missing, offline) is None: the hand-back says
"no PR" rather than the job failing after the work is done."""

import json
import subprocess
from pathlib import Path


def _gh(args: list[str], cwd: Path) -> dict | None:
    try:
        r = subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", check=False, timeout=60)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    try:
        doc = json.loads(r.stdout)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def gh_pr(worktree: Path) -> dict | None:
    """The PR of the worktree's branch: {"number", "url", "auto_merge"}, or None."""
    d = _gh(["pr", "view", "--json", "number,url,autoMergeRequest"], worktree)
    if d is None or not isinstance(d.get("number"), int) or not isinstance(d.get("url"), str):
        return None
    return {
        "number": d["number"],
        "url": d["url"],
        "auto_merge": d.get("autoMergeRequest") is not None,
    }


def gh_pr_state(worktree: Path, number: int) -> str | None:
    """OPEN, MERGED or CLOSED, or None when gh cannot say."""
    d = _gh(["pr", "view", str(number), "--json", "state"], worktree)
    state = d.get("state") if d else None
    return state if isinstance(state, str) else None
