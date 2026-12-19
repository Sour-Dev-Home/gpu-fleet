"""Worktrees for agent jobs (ADR 0117): one per job, at the job's base commit, on branch agent/<job id>; a rerun of
the same job gets agent/<job id>-2 and so on, so an old branch is never overwritten. The registry (registry.json beside
the worktrees) maps each job id to its worktree, branch, session and PR, so a follow-up resumes the same session in
the same worktree. It names paths on this machine and never leaves it. One job at a time per worker: no locking."""

import json
import logging
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from ..loop import JobFailed

log = logging.getLogger(__name__)


def _git(*args: str) -> subprocess.CompletedProcess:
    """git, bounded at 10 minutes. A timeout (a stuck fetch, a locked index) is this machine's trouble, not the
    job's: retryable. The detail names no path."""
    try:
        return subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=600,
        )
    except subprocess.TimeoutExpired:
        raise JobFailed("model_error", "git timed out", retryable=True) from None


def has_commit(repo: Path, rev: str) -> bool:
    return _git("-C", str(repo), "cat-file", "-e", f"{rev}^{{commit}}").returncode == 0


def _branch_exists(repo: Path, branch: str) -> bool:
    return (
        _git("-C", str(repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode
        == 0
    )


def add(repo: Path, root: Path, job_id: str, base: str, hooks_path: str | None) -> tuple[Path, str]:
    """A new worktree for the job at `base`; (its path, its branch). Fetches origin once if `base` is unknown."""
    if not has_commit(repo, base):
        _git("-C", str(repo), "fetch", "--quiet", "origin")
        if not has_commit(repo, base):
            raise JobFailed("bad_input", "base commit not found", retryable=False)
    root.mkdir(parents=True, exist_ok=True)
    n, branch, path = 1, f"agent/{job_id}", root / job_id
    while _branch_exists(repo, branch) or path.exists():
        n += 1
        branch, path = f"agent/{job_id}-{n}", root / f"{job_id}-{n}"
    made = _git("-C", str(repo), "worktree", "add", "--quiet", "-b", branch, str(path), base)
    if made.returncode != 0:
        raise JobFailed("model_error", f"git worktree add exit {made.returncode}", retryable=True)
    if hooks_path:
        # --worktree: this worktree's own config, so the main checkout keeps its hooks
        _git("-C", str(repo), "config", "extensions.worktreeConfig", "true")
        set_hooks = _git("-C", str(path), "config", "--worktree", "core.hooksPath", hooks_path)
        if set_hooks.returncode != 0:
            raise JobFailed(
                "model_error",
                f"git config core.hooksPath exit {set_hooks.returncode}",
                retryable=True,
            )
    return path, branch


def head(path: Path) -> str:
    r = _git("-C", str(path), "rev-parse", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def remove(repo: Path, path: Path) -> bool:
    """Remove a worktree; its branch stays."""
    return _git("-C", str(repo), "worktree", "remove", "--force", str(path)).returncode == 0


def cleanup(registry: "Registry", pr_state: Callable[[Path, int], str | None]) -> list[str]:
    """Remove the worktree of every job whose PR is merged or closed (spec decision 11); branches stay. A job and its
    follow-ups share a worktree and go together. A job without a PR keeps its worktree for a human. Runs outside a
    job, so one worktree's failure (a git timeout, gh trouble) is logged by job id and the rest carry on. The ids
    dropped."""
    entries = registry.items()
    gone: set[str] = set()
    for job_id, e in entries:
        pr, path, repo = e.get("pr"), e.get("path"), e.get("repo")
        if not isinstance(pr, int) or not isinstance(path, str) or not isinstance(repo, str):
            continue
        if path in gone:
            continue
        try:
            if pr_state(Path(path), pr) in ("MERGED", "CLOSED") and remove(Path(repo), Path(path)):
                gone.add(path)
        except Exception as ex:  # noqa: BLE001 - one stuck worktree must not stop the worker or the others
            log.warning(
                "agent worktree cleanup failed (%s)", type(ex).__name__, extra={"job_id": job_id}
            )
    removed = [job_id for job_id, e in entries if e.get("path") in gone]
    if removed:
        registry.drop(removed)
    return removed


class Registry:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, dict]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        return doc if isinstance(doc, dict) else {}

    def _write(self, doc: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, job_id: str) -> dict | None:
        return self._read().get(job_id)

    def put(self, job_id: str, **fields) -> None:
        doc = self._read()
        doc[job_id] = {**doc.get(job_id, {}), **fields}
        self._write(doc)

    def drop(self, job_ids) -> None:
        doc = self._read()
        for j in job_ids:
            doc.pop(j, None)
        self._write(doc)

    def items(self) -> list[tuple[str, dict]]:
        return list(self._read().items())
