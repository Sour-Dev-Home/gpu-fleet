"""Project profiles (ADR 0117, GLOSSARY "Project profile"): one JSON file on the worker, named by
FLEET_AGENT_PROFILES, never committed (it holds this machine's paths). A second project adds a profile; the worker
code does not change.

    {"profiles": {"metaphor": {"repo": "...", "worktrees": "...", "claude_config_dir": "...", "claude": ["claude"],
      "hooks_path": "...", "check": "scripts/check.sh full", "handback_checks": [["bash", "..."]], "preflight": [["dotnet", "--version"]],
      "after_job": [["dotnet", "build-server", "shutdown"]], "seed_files": ["extracted/game-build.txt"],
      "time_limit_minutes": 120, "usage_pause_minutes": 60, "usage_max_wait_minutes": 360}}}"""

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_REQUIRED = {"repo", "worktrees", "claude_config_dir"}
_KEYS = _REQUIRED | {
    "claude",
    "hooks_path",
    "check",
    "handback_checks",
    "preflight",
    "after_job",
    "time_limit_minutes",
    "usage_pause_minutes",
    "usage_max_wait_minutes",
    "builds",
    "peak_step",
    "seed_files",
}
MAX_SEED_FILES = 20


class BadProfiles(ValueError):
    pass


@dataclass(frozen=True)
class Build:
    """A Local build (GLOSSARY): made on this machine from private files and the repo, keyed by its inputs."""

    name: str
    dir: Path  # where its key (<name>.key.json) and log (<name>.log) live
    files: tuple[Path, ...] = ()  # private inputs (the game exe): hashed, never copied
    repo_paths: tuple[str, ...] = ()  # repo inputs, read at the job's base commit (git blob ids)
    command: tuple[
        str, ...
    ] = ()  # run in the job's worktree when the key changed; empty: nothing to build
    rebuild_command: tuple[str, ...] = ()  # instead of `command` when a rebuild path changed
    rebuild_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class Profile:
    name: str
    repo: Path
    worktrees: Path  # where this profile's job worktrees and registry.json live
    claude_config_dir: (
        Path  # CLAUDE_CONFIG_DIR for the agent: the project's own config, built by its setup script
    )
    claude: tuple[str, ...] = ("claude",)
    hooks_path: str | None = None  # core.hooksPath for each new worktree
    check: str = ""  # the project's full check, named to the agent in its instructions
    handback_checks: tuple[
        tuple[str, ...], ...
    ] = ()  # run by the worker after the agent ends; exit 0 = pass
    preflight: tuple[
        tuple[str, ...], ...
    ] = ()  # run in the new worktree before claude; the first failure ends the job (reason "setup")
    after_job: tuple[
        tuple[str, ...], ...
    ] = ()  # run in the job's worktree after each job (ADR 0124); a failure only warns
    time_limit_minutes: float = 120.0
    usage_pause_minutes: float = 60.0  # wait between tries at the usage limit (lease held)
    usage_max_wait_minutes: float = (
        360.0  # past this, the job fails retryable and the worker pauses
    )
    builds: tuple[Build, ...] = ()
    # ADR 0130: the heaviest step a job of this profile runs (a key of observability/step-costs.json), from which the
    # worker predicts the job's memory peak before it leases one. None: the agent's own process tree only.
    peak_step: str | None = None
    # ADR 0140: repo-relative, git-ignored files copied from `repo` into each new job worktree before claude starts
    seed_files: tuple[str, ...] = ()

    @property
    def hold(self) -> str:
        return f"profile:{self.name}"


def _strs(value, what: str) -> tuple[str, ...]:
    if not (isinstance(value, list) and value and all(isinstance(x, str) and x for x in value)):
        raise BadProfiles(f"{what} is a non-empty list of strings")
    return tuple(value)


def _argv_lists(value, what: str) -> tuple[tuple[str, ...], ...]:
    if not isinstance(value, list):
        raise BadProfiles(f"{what} is a list of argv lists")
    return tuple(_strs(c, f"{what}: a command") for c in value)


def _opt(b: dict, key: str, what: str) -> tuple[str, ...]:
    return _strs(b[key], f"{what}: {key}") if b.get(key) else ()


def _seed_files(value, what: str) -> tuple[str, ...]:
    """ADR 0140: a list of at most MAX_SEED_FILES repo-relative paths; no drive, leading slash or `..`."""
    if not (isinstance(value, list) and len(value) <= MAX_SEED_FILES):
        raise BadProfiles(f"{what} is a list of at most {MAX_SEED_FILES} repo-relative paths")
    for s in value:
        if not (isinstance(s, str) and s):
            raise BadProfiles(f"{what}: each entry is a non-empty string")
        if s[0] in "/\\" or re.match(r"[A-Za-z]:", s):
            raise BadProfiles(f"{what}: paths are relative to the repo (no drive or leading slash)")
        if ".." in re.split(r"[/\\]", s):
            raise BadProfiles(f"{what}: no '..' in a path")
        if (
            ":" in s
        ):  # a drive, or an NTFS stream: Windows and git can disagree on which file it means
            raise BadProfiles(f"{what}: no ':' in a path")
        if any(c.endswith((".", " ")) for c in re.split(r"[/\\]", s)):
            raise BadProfiles(f"{what}: no path component ends in a dot or a space")
    return tuple(value)


def _positive(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise BadProfiles(f"{what} is a positive number")
    return float(value)


def _path(value, what: str) -> Path:
    if not (isinstance(value, str) and value):
        raise BadProfiles(f"{what} is a non-empty string (a path)")
    return Path(value)


def load_profiles(path: Path) -> dict[str, Profile]:
    try:
        data = Path(path).read_bytes()
    except OSError as e:
        raise BadProfiles(f"{Path(path).name}: cannot read ({type(e).__name__})") from None
    return load_profiles_from_bytes(data, Path(path).name)


def load_profiles_from_bytes(data: bytes, file_name: str = "profiles") -> dict[str, Profile]:
    try:
        doc = json.loads(data.decode("utf-8"))
    except ValueError as e:  # includes UnicodeDecodeError and JSONDecodeError
        raise BadProfiles(f"{file_name}: cannot read ({type(e).__name__})") from None
    profiles = doc.get("profiles") if isinstance(doc, dict) else None
    if not isinstance(profiles, dict) or not profiles:
        raise BadProfiles('the file needs a non-empty "profiles" object')
    out: dict[str, Profile] = {}
    for name, p in profiles.items():
        if not (isinstance(name, str) and _NAME.fullmatch(name)):
            raise BadProfiles(f"profile name {name!r}: lowercase letters, digits and -")
        if not isinstance(p, dict):
            raise BadProfiles(f"profile {name}: an object")
        if unknown := sorted(set(p) - _KEYS):
            raise BadProfiles(f"profile {name}: unknown keys {unknown}")
        if missing := sorted(_REQUIRED - set(p)):
            raise BadProfiles(f"profile {name}: missing {missing}")
        hooks = p.get("hooks_path")
        if hooks is not None and not (isinstance(hooks, str) and hooks):
            raise BadProfiles(f"profile {name}: hooks_path is a non-empty string")
        check = p.get("check", "")
        if not isinstance(check, str):
            raise BadProfiles(f"profile {name}: check is a string")
        hb = p.get("handback_checks", [])
        if not isinstance(hb, list):
            raise BadProfiles(f"profile {name}: handback_checks is a list of argv lists")
        handback = tuple(_strs(c, f"profile {name}: a hand-back check") for c in hb)
        build_list = p.get("builds", [])
        if not isinstance(build_list, list):
            raise BadProfiles(f"profile {name}: builds is a list")
        parsed = []
        for b in build_list:
            what = f"profile {name}: build {b.get('name') if isinstance(b, dict) else b!r}"
            if not isinstance(b, dict) or not (
                isinstance(b.get("name"), str) and _NAME.fullmatch(b["name"])
            ):
                raise BadProfiles(f"{what}: a name of lowercase letters, digits and -")
            if unknown := sorted(
                set(b)
                - {
                    "name",
                    "dir",
                    "files",
                    "repo_paths",
                    "command",
                    "rebuild_command",
                    "rebuild_paths",
                }
            ):
                raise BadProfiles(f"{what}: unknown keys {unknown}")
            if not isinstance(b.get("dir"), str) or not (b.get("files") or b.get("repo_paths")):
                raise BadProfiles(
                    f"{what}: needs dir (a string) and at least one of files, repo_paths"
                )
            parsed.append(Build(b["name"], Path(b["dir"]), tuple(Path(f) for f in _opt(b, "files", what)),
                                _opt(b, "repo_paths", what), _opt(b, "command", what),
                                _opt(b, "rebuild_command", what), _opt(b, "rebuild_paths", what)))  # fmt: skip
        if len({b.name for b in parsed}) != len(parsed):
            raise BadProfiles(f"profile {name}: two builds share a name")
        peak_step = p.get("peak_step")
        if peak_step is not None and not (
            isinstance(peak_step, str) and _NAME.fullmatch(peak_step)
        ):
            raise BadProfiles(
                f"profile {name}: peak_step is a step name (lowercase letters, digits and -)"
            )
        out[name] = Profile(
            name=name,
            repo=_path(p["repo"], f"profile {name}: repo"),
            worktrees=_path(p["worktrees"], f"profile {name}: worktrees"),
            claude_config_dir=_path(p["claude_config_dir"], f"profile {name}: claude_config_dir"),
            claude=_strs(p.get("claude", ["claude"]), f"profile {name}: claude"),
            hooks_path=hooks,
            check=check,
            handback_checks=handback,
            preflight=_argv_lists(p.get("preflight", []), f"profile {name}: preflight"),
            after_job=_argv_lists(p.get("after_job", []), f"profile {name}: after_job"),
            time_limit_minutes=_positive(
                p.get("time_limit_minutes", 120), f"profile {name}: time_limit_minutes"
            ),
            usage_pause_minutes=_positive(
                p.get("usage_pause_minutes", 60), f"profile {name}: usage_pause_minutes"
            ),
            usage_max_wait_minutes=_positive(
                p.get("usage_max_wait_minutes", 360), f"profile {name}: usage_max_wait_minutes"
            ),
            builds=tuple(parsed),
            peak_step=peak_step,
            seed_files=_seed_files(p.get("seed_files", []), f"profile {name}: seed_files"),
        )
    return out


class ProfileSource:
    """The profiles a job runs with (ADR 0121). Startup loads strictly (BadProfiles propagates). After that,
    current() re-reads the file only when its (mtime_ns, size) changed; a bad, missing or empty file keeps the last
    good set and warns once per changed version. A caller takes current() once per job and keeps that snapshot.
    The profile names and worktrees at start are the baseline: the broker routes by the holds advertised then."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._seen = self._stat()
        try:
            data = self.path.read_bytes()
        except OSError as e:
            raise BadProfiles(f"{self.path.name}: cannot read ({type(e).__name__})") from None
        self._good = load_profiles_from_bytes(data, self.path.name)
        self.fingerprint = _fingerprint(data)
        self.startup_names = frozenset(self._good)
        self._startup_worktrees = {n: p.worktrees for n, p in self._good.items()}
        self._stale: tuple[str, str] | None = None  # (when the file changed, why it cannot be used)
        self._announce("loaded")

    def _stat(self) -> tuple[int, int] | None:
        try:
            st = self.path.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _announce(self, what: str) -> None:
        log.info(
            "agent profiles %s: version %s, profiles %s",
            what,
            self.fingerprint,
            sorted(self._good),
        )

    def _bad(self, seen, why: str) -> None:
        when = time.strftime(
            "%Y-%m-%d %H:%M:%S", time.localtime(seen[0] / 1e9 if seen else time.time())
        )
        self._stale = (when, why)
        log.warning(
            "agent profiles file %s changed but is not usable (%s); keeping version %s",
            self.path.name,
            why,
            self.fingerprint,
        )

    def _warn_drift(self, new: dict[str, Profile]) -> None:
        added, removed = (
            sorted(set(new) - self.startup_names),
            sorted(self.startup_names - set(new)),
        )
        if added or removed:
            log.warning(
                "agent profiles changed names since start: added %s (no jobs until a restart), removed %s "
                "(their jobs fail retryable); the broker routes by the holds advertised at start",
                added,
                removed,
            )
        moved = sorted(
            n for n, w in self._startup_worktrees.items() if n in new and new[n].worktrees != w
        )
        if moved:
            log.warning(
                "agent profiles %s: worktrees changed since start; follow-ups of earlier jobs need the old path "
                "(restart to move it)",
                moved,
            )

    def log_job(self, job_id: str) -> None:
        """Say which version a job runs with, and warn if that is a stale one (the file changed but is unusable)."""
        log.info("job %s uses agent profiles version %s", job_id, self.fingerprint)
        if self._stale:
            log.warning(
                "job %s: running stale profile version %s; the file changed at %s but can't be used: %s",
                job_id,
                self.fingerprint,
                *self._stale,
            )

    def current(self) -> dict[str, Profile]:
        with self._lock:  # jobs start on several threads at once (ADR 0130): one reload at a time
            return self._current()

    def _current(self) -> dict[str, Profile]:
        seen = self._stat()
        if seen == self._seen:
            return self._good
        if seen is None:
            self._seen = seen
            self._stale = (time.strftime("%Y-%m-%d %H:%M:%S"), "the file is missing")
            log.warning(
                "agent profiles file %s is missing; keeping version %s",
                self.path.name,
                self.fingerprint,
            )
            return self._good
        try:
            data = self.path.read_bytes()
        except OSError as e:
            self._seen = seen
            self._bad(seen, f"cannot read ({type(e).__name__})")
            return self._good
        if self._stat() != seen:
            return (
                self._good
            )  # changed while we read: leave _seen alone so the next job reads again
        self._seen = seen  # from here a bad version warns once, whatever the parse raises
        try:
            new = load_profiles_from_bytes(data, self.path.name)
        except BadProfiles as e:
            self._bad(seen, str(e))
            return self._good
        except Exception as e:
            log.exception("agent profiles version %s: unexpected error", _fingerprint(data))
            self._bad(seen, f"unexpected {type(e).__name__}")
            return self._good
        self._good, self.fingerprint, self._stale = new, _fingerprint(data), None
        self._announce("reloaded")
        self._warn_drift(new)
        return self._good


def _fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]
