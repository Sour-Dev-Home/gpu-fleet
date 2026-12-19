"""A throwaway git repo, a profile file and briefs for the agent runner's tests (ADR 0117)."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

FAKE_CLAUDE = Path(__file__).with_name("fake_claude.py")
GIT_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
}  # fmt: skip
STAMP_CHECK = [
    sys.executable,
    "-c",
    "import pathlib, sys; sys.exit(0 if pathlib.Path('.stamp').exists() else 1)",
]


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **GIT_ENV},  # CI runners have no git identity
    ).stdout.strip()


def make_repo(root: Path) -> tuple[Path, str]:
    repo = root / "repo"
    repo.mkdir()
    git("init", "-q", "-b", "main", cwd=repo)
    (repo / "README.md").write_text("hi\n", encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    return repo, git("rev-parse", "HEAD", cwd=repo)


def write_profiles(path: Path, repo: Path, root: Path, **over) -> Path:
    prof = {
        "repo": str(repo), "worktrees": str(root / "wt"), "claude_config_dir": str(root / "cfg"),
        "claude": [sys.executable, str(FAKE_CLAUDE)], "hooks_path": "githooks", "check": "scripts/check.sh full",
        "handback_checks": [STAMP_CHECK], "time_limit_minutes": 5,
    } | over  # fmt: skip
    path.write_text(json.dumps({"profiles": {"demo": prof}}), encoding="utf-8")
    return path


def brief_bytes(
    base: str, text: str = "do the thing", requires=("profile:demo",), **extra
) -> bytes:
    doc = {"schema": "agent-brief-v1", "profile": "demo", "base_commit": base, "requires": list(requires),
           "text": text, "nonce": "0" * 16, **extra}  # fmt: skip
    return json.dumps(doc).encode("utf-8")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
