"""Worktrees for agent jobs (ADR 0117): one per job, at the job's base commit, on branch agent/<job id>; a rerun of
the same job gets agent/<job id>-2 and so on, so an old branch is never overwritten. The registry (registry.json beside
the worktrees) records every attempt of a job on its own: its worktree, branch, session, PR and outcome. A rerun adds
an attempt and never merges into an older one, and a follow-up resumes the newest attempt that has a session, in the
same worktree. It names paths on this machine and never leaves it. Several jobs run at once on one worker (ADR 0130):
creating a worktree and every registry read-modify-write take a process-wide lock."""

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from ..loop import JobFailed
from .proc import run_command

log = logging.getLogger(__name__)

REGISTRY_SCHEMA = 2  # 1 (no "schema" key): one entry per job id, which a rerun overwrote
STALE_SECONDS = (
    7 * 86400.0
)  # a failed attempt without a PR keeps its worktree this long, for a human to look


GIT_SECONDS = 600.0  # a module value, so a test can shorten it


def _git_env() -> dict[str, str]:
    """git's environment (F8): the worker's own, minus its FLEET_* variables (the token), since a hook or a credential
    helper runs code; and no prompt for a password, which nobody is there to answer."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("FLEET_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _git(*args: str) -> subprocess.CompletedProcess:
    """git, bounded at GIT_SECONDS (10 minutes) through the agent runner's tree-killing helper: a timeout kills git
    and what its hooks and helpers started, and the drain of their pipes is bounded too (a plain subprocess.run
    timeout on Windows kills only git, then waits for pipes a hook's child still holds). A timeout (a stuck fetch, a
    locked index) is this machine's trouble, not the job's: retryable. The detail names no path."""
    ran = run_command(["git", *args], "", None, _git_env(), GIT_SECONDS)
    if ran.timed_out:
        raise JobFailed("model_error", "git timed out", retryable=True)
    return subprocess.CompletedProcess(["git", *args], ran.returncode, ran.stdout, ran.stderr)


def has_commit(repo: Path, rev: str) -> bool:
    return _git("-C", str(repo), "cat-file", "-e", f"{rev}^{{commit}}").returncode == 0


def fetch_origin_main(repo: Path) -> str | None:
    """Fetch origin and return the commit of origin/main (ADR 0130), or None if either step fails. Under the same lock
    as add(): a fetch rewrites refs while another job's `worktree add` reads them."""
    with _ADD_LOCK:
        if _git("-C", str(repo), "fetch", "--quiet", "origin").returncode != 0:
            return None
        r = _git("-C", str(repo), "rev-parse", "--verify", "--quiet", "origin/main^{commit}")
    out = r.stdout.strip()
    return out if r.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", out) else None


def _branch_exists(repo: Path, branch: str) -> bool:
    return (
        _git("-C", str(repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode
        == 0
    )


_ADD_LOCK = (
    threading.Lock()
)  # git takes its own locks (config, worktrees), and a failed one is a job lost: one at a time
_REGISTRY_LOCK = (
    threading.RLock()
)  # every registry file read-modify-write, across the jobs of this worker


def add(
    repo: Path,
    root: Path,
    job_id: str,
    base: str,
    hooks_path: str | None,
    seed_files: tuple[str, ...] = (),
) -> tuple[Path, str]:
    """A new worktree for the job at `base`; (its path, its branch). Fetches origin once if `base` is unknown.
    `seed_files` (ADR 0140) are copied in from `repo` before it returns; a bad seed fails the job and removes the
    worktree."""
    with _ADD_LOCK:
        return _add(repo, root, job_id, base, hooks_path, seed_files)


def _add(
    repo: Path,
    root: Path,
    job_id: str,
    base: str,
    hooks_path: str | None,
    seed_files: tuple[str, ...],
) -> tuple[Path, str]:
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
    copied: list[Path] = []
    try:
        _seed(repo, path, seed_files, copied)
    except BaseException:
        # claude never ran: no work to keep, and the rerun finds no stale branch. The job's own error is the one
        # raised, whatever the cleanup does.
        _discard_after_bad_seed(repo, path, branch, copied)
        raise
    return path, branch


def _discard_after_bad_seed(repo: Path, path: Path, branch: str, copied: list[Path]) -> None:
    try:
        discard(repo, path, branch)
    except Exception as e:  # noqa: BLE001 - a git timeout must not replace the job's error
        log.warning("agent worktree discard failed (%s)", type(e).__name__)
    # a worktree that stayed (a lock, a timeout) is outside the registry, so cleanup() never takes it: at least
    # the private copies must not stay in it. Only what _seed copied: a seed it refused may resolve outside the worktree
    for target in copied:
        try:
            target.unlink(missing_ok=True)
        except OSError as e:
            log.warning("agent seed copy not deleted (%s)", type(e).__name__)


def _seed(repo: Path, path: Path, seed_files: tuple[str, ...], copied: list[Path]) -> None:
    """ADR 0140: copy each seed from the main checkout into the new worktree, byte for byte. Each must exist and be
    git-ignored there, so no commit of the job can carry it. Every target written is appended to `copied` (also when
    a later seed fails), so cleanup removes those and nothing else. Contents are never read or logged: only the path."""
    for rel in seed_files:
        source, target = repo / rel, path / rel
        if not source.is_file():
            raise JobFailed("bad_input", f"seed file missing: {rel}", retryable=False)
        if not source.resolve().is_relative_to(
            repo.resolve()
        ):  # a symlink or junction out of the checkout
            raise JobFailed("bad_input", f"seed file outside the repo: {rel}", retryable=False)
        if not target.resolve().is_relative_to(path.resolve()):  # likewise in the worktree
            raise JobFailed("bad_input", f"seed file outside the worktree: {rel}", retryable=False)
        if _git("-C", str(path), "check-ignore", "-q", "--", rel).returncode != 0:
            raise JobFailed("bad_input", f"seed file not git-ignored: {rel}", retryable=False)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            copied.append(
                target
            )  # before the copy: a copy that fails half way leaves a partial file
            shutil.copyfile(source, target)
        except OSError as e:
            raise JobFailed(
                "model_error", f"seed file not copied: {rel} ({type(e).__name__})", retryable=True
            ) from None


def head(path: Path) -> str:
    r = _git("-C", str(path), "rev-parse", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def branch_sha(path: Path, branch: str | None) -> str | None:
    """The full commit SHA `refs/heads/<branch>` names now, or None (no branch, no such ref, git failed). The one
    commit a push of the branch is scanned and sent as (ADR 0142), so a commit made after this call is in neither."""
    if not branch:
        return None
    try:
        r = _git(
            "-C", str(path), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}^{{commit}}"
        )
    except (JobFailed, OSError):  # a git timeout, or git itself missing
        return None
    out = r.stdout.strip()
    return out if r.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", out) else None


def committed_seed(
    path: Path, base: str, seed_files: tuple[str, ...], tip: str = "HEAD"
) -> str | None:
    """ADR 0140: the first seed path that any commit of the job (base..tip, HEAD unless a SHA is given) touches, or
    None. Every commit's own paths, not the net diff: a seed added in one commit and removed in the next is still in
    the pushed history. Merges are shown against each parent, and renames are not paired, so a path moved away is
    named too. Paths only; a git failure counts as "cannot tell" and raises (JobFailed on a timeout, else
    model_error), so nothing is pushed."""
    if not seed_files:
        return None
    r = _git("-C", str(path), "log", "--name-only", "--format=", "-z", "--no-renames",
             "--diff-merges=separate", f"{base}..{tip}")  # fmt: skip
    if r.returncode != 0:
        raise JobFailed("model_error", f"git log exit {r.returncode}", retryable=True)
    changed = {c.replace("\\", "/").casefold() for c in r.stdout.split("\0") if c}
    for rel in seed_files:
        if rel.replace("\\", "/").casefold() in changed:
            return rel
    return None


def save_and_push(
    path: Path, branch: str | None, base: str | None = None, seed_files: tuple[str, ...] = ()
) -> bool:
    """ADR 0129, a job that stops for a decision: commit what the agent left uncommitted and push the job branch, so
    the work is safe while the question waits. The profile's hooks run on that commit (private-info, secret and key
    scans): `git add -A` can sweep up scratch files and logs. A hook that fixes files fails the commit once, so it is
    added and tried again once. True only when the tree is committed and the push succeeded; otherwise nothing is
    pushed, the work stays in the worktree on this machine and a follow-up resumes there. Never raises."""
    c = ("-C", str(path))
    try:
        if _git(*c, "add", "-A").returncode != 0:
            return False
        status = _git(*c, "status", "--porcelain")
        if status.returncode != 0:
            return False
        if status.stdout.strip():
            subject = "chore(agent): work so far, stopped for a decision"
            if _git(*c, "commit", "--quiet", "-m", subject).returncode != 0:
                # a fixer hook edits files and fails the first commit: add its edits and try once more
                if _git(*c, "add", "-A").returncode != 0:
                    return False
                if _git(*c, "commit", "--quiet", "-m", subject).returncode != 0:
                    return False
        # One commit, after the worker's own: HEAD is read once, and that SHA is what is scanned and what is pushed
        # (a process that commits later changes neither). With no branch there is no ref to name: HEAD, as before.
        tip = head(path) if branch else "HEAD"
        if branch and not tip:
            return False
        # the worker's own commit may carry a seed; with no base there is no way to tell
        if seed_files and (not base or committed_seed(path, base, seed_files, tip)):
            return False
        target = f"{tip}:refs/heads/{branch}" if branch else "HEAD"
        return _git(*c, "push", "--quiet", "origin", target).returncode == 0
    except JobFailed:  # a git timeout
        return False


def push_commits(path: Path, branch: str, sha: str, base: str | None = None) -> bool:
    """ADR 0142, a job stopped at its time limit: push `sha` (the one the caller resolved with branch_sha and
    scanned) to the job's branch, and nothing else. Unlike save_and_push, nothing is staged or committed, so an edit
    the agent left half-done stays in the worktree for the follow-up. The caller has run the seed check on `sha` and
    the open-PR check. False when there is nothing to push (`sha` is the base: no empty branch is created) or the push
    failed; bounded by git's timeout and never raises."""
    try:
        if sha == base:
            return False
        return (
            _git(
                "-C", str(path), "push", "--quiet", "origin", f"{sha}:refs/heads/{branch}"
            ).returncode
            == 0
        )
    except (JobFailed, OSError):  # a git timeout, or git itself missing
        return False


def remove(repo: Path, path: Path) -> bool:
    """Remove a worktree; its branch stays."""
    return _git("-C", str(repo), "worktree", "remove", "--force", str(path)).returncode == 0


def discard(repo: Path, path: Path, branch: str) -> None:
    """Remove a fresh worktree and its branch: the job failed before claude ran, so there is no work to keep, and the
    rerun should not find a branch it has to step around."""
    remove(repo, path)
    _git("-C", str(repo), "branch", "-D", branch)


def _removable(
    group: list[dict], pr_state: Callable[[Path, int], str | None], path: str, now: float
) -> bool:
    """A worktree goes when its PR is merged or closed (spec decision 11). Without a PR, it goes 7 days after its
    newest attempt when no attempt in it is done: a failed attempt, or one that never handed back (a crash, the usage
    limit). A done report-only attempt goes the same way (ADR 0148): it never gets a PR. Any other done attempt
    without a PR, or one migrated from the old registry, keeps it for a human. A report-only job's worktree waits the
    7 days even when its PR is merged or closed (it should have had none, and a person may want to look)."""
    prs = [a["pr"] for a in group if isinstance(a.get("pr"), int)]
    if prs:
        closed = pr_state(Path(path), prs[-1]) in ("MERGED", "CLOSED")
        if not closed or not any(a.get("report_only") is True for a in group):
            return closed
    if any(
        (a.get("outcome") == "done" and a.get("report_only") is not True) or a.get("migrated")
        for a in group
    ):
        return False
    created = [a.get("created") for a in group]
    if not all(isinstance(c, (int, float)) for c in created):
        return False
    return now - max(created) >= STALE_SECONDS


def _head_on_a_branch(path: str) -> bool:
    """Whether a local or remote-tracking branch contains the worktree's HEAD. False too when git cannot say."""
    r = _git("-C", path, "for-each-ref", "--count=1", "--contains", "HEAD", "refs/heads", "refs/remotes")  # fmt: skip
    return r.returncode == 0 and bool(r.stdout.strip())


def cleanup(registry: "Registry", pr_state: Callable[[Path, int], str | None]) -> list[str]:
    """Remove the worktrees `_removable` names; branches stay. A job and its follow-ups share a worktree and go
    together; each attempt of a rerun has its own. Runs outside a job, so one worktree's failure (a git timeout, gh
    trouble) is logged by job id and the rest carry on. The job ids whose attempts were dropped."""
    groups: dict[str, list[tuple[str, dict]]] = {}
    for job_id, a in registry.items():
        if isinstance(a.get("path"), str) and isinstance(a.get("repo"), str):
            groups.setdefault(a["path"], []).append((job_id, a))
    now = registry.now()
    dropped: list[tuple[str, str]] = []
    for path, members in groups.items():
        try:
            if not _removable([a for _, a in members], pr_state, path, now):
                continue
            # ADR 0148: nothing of a report-only job is pushed, so commits on a detached HEAD exist only here
            # A folder deleted by hand has no HEAD to read: its entry goes, unless a PR is recorded and gh cannot say
            if (
                any(a.get("report_only") is True for _, a in members)
                and Path(path).is_dir()
                and not _head_on_a_branch(path)
            ):
                log.warning(
                    "agent worktree of job %s kept: its HEAD is not on any branch, or git cannot say",
                    members[0][0],
                    extra={"job_id": members[0][0]},
                )
                continue
            if remove(Path(members[0][1]["repo"]), Path(path)):
                dropped += [(job_id, a["attempt"]) for job_id, a in members]
        except Exception as ex:  # noqa: BLE001 - one stuck worktree must not stop the worker or the others
            log.warning(
                "agent worktree cleanup failed (%s)",
                type(ex).__name__,
                extra={"job_id": members[0][0]},
            )
    if dropped:
        registry.drop(a for _, a in dropped)
    return list(dict.fromkeys(job_id for job_id, _ in dropped))


REPLACE_TRIES = 5


def _replace(src: Path, dst: Path) -> None:
    """os.replace, which Windows can refuse while another program has either file open. A few short tries (1 s in all)
    outlast that; a hold that stays is still an error, and the old file is untouched (as fleet_review.files.replace)."""
    for attempt in range(1, REPLACE_TRIES + 1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES:
                raise
            time.sleep(0.1 * attempt)


class Registry:
    """{"schema": 2, "jobs": {job id: [attempt, ...]}}, oldest attempt first. An attempt is a dict with its own id
    ("attempt") and the time it was recorded ("created"); fields are added to one attempt, never across attempts."""

    def __init__(self, path: Path, now: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.now = now

    def _read(self) -> dict[str, list[dict]]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(doc, dict):
            raise TypeError(
                "the agent registry is not a JSON object"
            )  # like bad JSON: cleanup skips it
        if doc.get("schema") == REGISTRY_SCHEMA:
            jobs = doc.get("jobs")
            return jobs if isinstance(jobs, dict) else {}
        # The old shape: one entry per job id. Each becomes that job's one attempt, written back at once so its id
        # and time stay fixed. "migrated": whether it handed back is unknown, so age alone never removes it.
        jobs = {
            job_id: [
                {**e, "attempt": f"{job_id}-migrated", "created": self.now(), "migrated": True}
            ]
            for job_id, e in doc.items()
            if isinstance(e, dict)
        }
        self._write(jobs)
        return jobs

    def _write(self, jobs: dict[str, list[dict]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"schema": REGISTRY_SCHEMA, "jobs": jobs}, indent=2), encoding="utf-8"
        )
        _replace(tmp, self.path)

    def attempts(self, job_id: str) -> list[dict]:
        with _REGISTRY_LOCK:
            found = self._read().get(job_id)
        return [a for a in found if isinstance(a, dict)] if isinstance(found, list) else []

    def latest(self, job_id: str) -> dict | None:
        """The newest attempt that has a session: the one a follow-up resumes."""
        with_session = [a for a in self.attempts(job_id) if isinstance(a.get("session_id"), str)]
        return with_session[-1] if with_session else None

    def add(self, job_id: str, **fields) -> str:
        """Record a new attempt; its id."""
        with _REGISTRY_LOCK:
            jobs = self._read()
            attempt = uuid.uuid4().hex
            jobs.setdefault(job_id, []).append(
                {**fields, "attempt": attempt, "created": self.now()}
            )
            self._write(jobs)
        return attempt

    def update(self, job_id: str, attempt: str, **fields) -> None:
        with _REGISTRY_LOCK:
            jobs = self._read()
            for a in jobs.get(job_id, []):
                if isinstance(a, dict) and a.get("attempt") == attempt:
                    a.update(fields)
            self._write(jobs)

    def forget(self, job_id: str, attempt: str) -> None:
        self.drop([attempt])

    def drop(self, attempts) -> None:
        gone = set(attempts)
        with _REGISTRY_LOCK:
            jobs = {
                job_id: kept
                for job_id, found in self._read().items()
                if (
                    kept := [
                        a for a in found if isinstance(a, dict) and a.get("attempt") not in gone
                    ]
                )
            }
            self._write(jobs)

    def items(self) -> list[tuple[str, dict]]:
        """Every attempt as (job id, attempt), in record order."""
        with _REGISTRY_LOCK:
            read = self._read()
        return [
            (job_id, a)
            for job_id, found in read.items()
            if isinstance(found, list)
            for a in found
            if isinstance(a, dict)
        ]
