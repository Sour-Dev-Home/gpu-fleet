"""Project profiles (ADR 0117, GLOSSARY "Project profile"): one JSON file on the worker, named by
FLEET_AGENT_PROFILES, never committed (it holds this machine's paths). A second project adds a profile; the worker
code does not change.

    {"profiles": {"metaphor": {"repo": "...", "worktrees": "...", "claude_config_dir": "...", "claude": ["claude"],
      "hooks_path": "...", "check": "scripts/check.sh full", "handback_checks": [["bash", "..."]],
      "time_limit_minutes": 120, "usage_pause_minutes": 60, "usage_max_wait_minutes": 360}}}"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_REQUIRED = {"repo", "worktrees", "claude_config_dir"}
_KEYS = _REQUIRED | {
    "claude",
    "hooks_path",
    "check",
    "handback_checks",
    "time_limit_minutes",
    "usage_pause_minutes",
    "usage_max_wait_minutes",
}


class BadProfiles(ValueError):
    pass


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
    time_limit_minutes: float = 120.0
    usage_pause_minutes: float = 60.0  # wait between tries at the usage limit (lease held)
    usage_max_wait_minutes: float = (
        360.0  # past this, the job fails retryable and the worker pauses
    )

    @property
    def hold(self) -> str:
        return f"profile:{self.name}"


def _strs(value, what: str) -> tuple[str, ...]:
    if not (isinstance(value, list) and value and all(isinstance(x, str) and x for x in value)):
        raise BadProfiles(f"{what} is a non-empty list of strings")
    return tuple(value)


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
            time_limit_minutes=_positive(
                p.get("time_limit_minutes", 120), f"profile {name}: time_limit_minutes"
            ),
            usage_pause_minutes=_positive(
                p.get("usage_pause_minutes", 60), f"profile {name}: usage_pause_minutes"
            ),
            usage_max_wait_minutes=_positive(
                p.get("usage_max_wait_minutes", 360), f"profile {name}: usage_max_wait_minutes"
            ),
        )
    return out
