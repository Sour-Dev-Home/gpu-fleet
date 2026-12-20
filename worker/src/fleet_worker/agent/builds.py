"""Local builds (ADR 0117): a build is refreshed before a job that requires it when its key changed. The key covers
its private files' SHA-256 and the git blob ids of its repo paths at the job's base commit. Nothing built here leaves
the machine; the log stays in the build's folder. A failure names the build, never a path (the /fail detail rule)."""

import hashlib
import json
import threading
from pathlib import Path

from ..loop import JobFailed
from .proc import run_to_file
from .profile import Build
from .worktree import _git

BUILD_SECONDS = (
    3 * 3600.0
)  # the most a build may take; the runner passes less when the job has less time left


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _blob(repo: Path, base: str, path: str) -> str:
    r = _git(
        "-C", str(repo), "rev-parse", f"{base}:{path}"
    )  # a git timeout is a retryable JobFailed
    return r.stdout.strip() if r.returncode == 0 else "missing"


def key_parts(build: Build, repo: Path, base: str) -> list[list[str]]:
    try:
        parts = [["file", f.name, _sha256_file(f)] for f in build.files]
    except OSError:
        raise JobFailed(
            "bad_input", f"local build {build.name}: an input file is missing", retryable=False
        ) from None
    return parts + [["repo", p, _blob(repo, base, p)] for p in build.repo_paths]


def build_key(parts: list[list[str]]) -> str:
    if len(parts) == 1 and parts[0][0] == "file":
        return parts[0][2]  # one file alone: its own SHA-256, which the submitter can compute too
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


def static_holds(build: Build) -> set[str]:
    """What the worker reports for this build at start. A build with repo paths is refreshed per job, so its name
    alone; one of private files only also reports its key, so a job can ask for that exact build."""
    if build.repo_paths:
        return {build.name}
    return {build.name, f"{build.name}:{build_key(key_parts(build, Path('.'), ''))[:16]}"}


def _state_path(build: Build) -> Path:
    return build.dir / f"{build.name}.key.json"


_BUILD_LOCKS: dict[str, threading.Lock] = {}
_BUILD_LOCKS_GUARD = threading.Lock()


def refresh(
    build: Build,
    worktree_path: Path,
    base: str,
    env: dict[str, str],
    seconds: float = BUILD_SECONDS,
) -> None:
    """One build at a time per Local build, across the jobs of this worker (ADR 0130): a second job that needs the
    same build waits, then finds its key already built. Its wait counts against `seconds` only through the caller's
    deadline, as the build itself does."""
    with _BUILD_LOCKS_GUARD:
        lock = _BUILD_LOCKS.setdefault(f"{build.dir}|{build.name}", threading.Lock())
    with lock:
        _refresh(build, worktree_path, base, env, seconds)


def _refresh(
    build: Build,
    worktree_path: Path,
    base: str,
    env: dict[str, str],
    seconds: float,
) -> None:
    """Rebuild when the key changed. `seconds` is the job's time left (at most BUILD_SECONDS): a build that runs out
    fails the job retryable, since a slower machine or a shorter queue may fit it; a build that exits non-zero is
    the inputs' fault, not retryable."""
    parts = key_parts(build, worktree_path, base)
    key = build_key(parts)
    try:
        old = json.loads(_state_path(build).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = None
    if isinstance(old, dict) and old.get("key") == key:
        return
    if build.command:
        old_repo = (
            {p: h for kind, p, h in (old or {}).get("parts", []) if kind == "repo"}
            if isinstance(old, dict)
            else {}
        )
        new_repo = {p: h for kind, p, h in parts if kind == "repo"}
        rebuild = bool(old_repo) and any(
            old_repo.get(p) != new_repo.get(p) for p in build.rebuild_paths
        )
        cmd = build.rebuild_command if rebuild and build.rebuild_command else build.command
        try:
            rc = run_to_file(
                cmd,
                worktree_path,
                env,
                min(BUILD_SECONDS, seconds),
                build.dir / f"{build.name}.log",
            )
        except OSError:
            raise JobFailed(
                "bad_input", f"local build {build.name} did not start", retryable=False
            ) from None
        if rc is None:
            raise JobFailed("timeout", f"local build {build.name} timed out", retryable=True)
        if rc != 0:
            raise JobFailed("bad_input", f"local build {build.name} failed (exit {rc}); its log is in the build folder",
                            retryable=False)  # fmt: skip
    build.dir.mkdir(parents=True, exist_ok=True)
    _state_path(build).write_text(json.dumps({"key": key, "parts": parts}), encoding="utf-8")
