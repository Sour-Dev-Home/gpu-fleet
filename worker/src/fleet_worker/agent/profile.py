"""Project profiles (ADR 0117, GLOSSARY "Project profile"): one JSON file on the worker, named by
FLEET_AGENT_PROFILES, never committed (it holds this machine's paths). A second project adds a profile; the worker
code does not change.

    {"profiles": {"metaphor": {"repo": "...", "worktrees": "...", "claude_config_dir": "...", "claude": ["claude"],
      "hooks_path": "...", "check": "scripts/check.sh full", "handback_checks": [["bash", "..."]], "preflight": [["dotnet", "--version"]],
      "time_limit_minutes": 120, "usage_pause_minutes": 60, "usage_max_wait_minutes": 360}}}"""

import hashlib
import json
import logging
import re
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
    "time_limit_minutes",
    "usage_pause_minutes",
    "usage_max_wait_minutes",
    "builds",
}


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
    time_limit_minutes: float = 120.0
    usage_pause_minutes: float = 60.0  # wait between tries at the usage limit (lease held)
    usage_max_wait_minutes: float = (
        360.0  # past this, the job fails retryable and the worker pauses
    )
    builds: tuple[Build, ...] = ()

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
    return tuple(_strs(c, f"{what}: a preflight command") for c in value)


def _opt(b: dict, key: str, what: str) -> tuple[str, ...]:
    return _strs(b[key], f"{what}: {key}") if b.get(key) else ()


def _positive(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise BadProfiles(f"{what} is a positive number")
    return float(value)


def load_profiles(path: Path) -> dict[str, Profile]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise BadProfiles(f"{Path(path).name}: cannot read ({type(e).__name__})") from None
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
                raise BadProfiles(f"{what}: needs dir and at least one of files, repo_paths")
            parsed.append(Build(b["name"], Path(b["dir"]), tuple(Path(f) for f in _opt(b, "files", what)),
                                _opt(b, "repo_paths", what), _opt(b, "command", what),
                                _opt(b, "rebuild_command", what), _opt(b, "rebuild_paths", what)))  # fmt: skip
        if len({b.name for b in parsed}) != len(parsed):
            raise BadProfiles(f"profile {name}: two builds share a name")
        out[name] = Profile(
            name=name,
            repo=Path(p["repo"]),
            worktrees=Path(p["worktrees"]),
            claude_config_dir=Path(p["claude_config_dir"]),
            claude=_strs(p.get("claude", ["claude"]), f"profile {name}: claude"),
            hooks_path=hooks,
            check=str(p.get("check", "")),
            handback_checks=tuple(
                _strs(c, f"profile {name}: a hand-back check") for c in p.get("handback_checks", [])
            ),
            preflight=_argv_lists(p.get("preflight", []), f"profile {name}: preflight"),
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
        )
    return out


class ProfileSource:
    """The profiles a job runs with (ADR 0121). Startup loads strictly (BadProfiles propagates). After that,
    current() re-reads the file only when its (mtime_ns, size) changed; a bad, missing or empty file keeps the last
    good set and warns once per changed version. A caller takes current() once per job and keeps that snapshot."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._seen = self._stat()
        self._good = load_profiles(self.path)
        self.fingerprint = self._fingerprint()
        self._announce("loaded")

    def _stat(self) -> tuple[int, int] | None:
        try:
            st = self.path.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _fingerprint(self) -> str:
        try:
            return hashlib.sha256(self.path.read_bytes()).hexdigest()[:12]
        except OSError:
            return "unknown"

    def _announce(self, what: str) -> None:
        log.info(
            "agent profiles %s: version %s, profiles %s",
            what,
            self.fingerprint,
            sorted(self._good),
        )

    def current(self) -> dict[str, Profile]:
        seen = self._stat()
        if seen == self._seen:
            return self._good
        self._seen = seen
        if seen is None:
            log.warning(
                "agent profiles file %s is missing; keeping version %s",
                self.path.name,
                self.fingerprint,
            )
            return self._good
        try:
            self._good = load_profiles(self.path)
        except BadProfiles as e:
            log.warning(
                "agent profiles file %s changed but is not usable (%s); keeping version %s",
                self.path.name,
                e,
                self.fingerprint,
            )
            return self._good
        self.fingerprint = self._fingerprint()
        self._announce("reloaded")
        return self._good
