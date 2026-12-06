"""scripts/sync-main.sh: ship-pr.sh's last step, bringing main up to date after a merge.

Runs the real script in throwaway git repos: an "origin" with a new commit on main, and a clone that shipped from a
branch. When main is checked out in another worktree (the usual case here: the main folder keeps main while work
happens in .claude/worktrees/*), `git switch main` fails, so the script must not try it.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

SYNC = Path(__file__).resolve().parents[1] / "sync-main.sh"
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(repo: Path, name: str) -> None:
    (repo / name).write_text(name)
    git(repo, "add", name)
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", name)


@pytest.fixture
def clone(tmp_path):
    """A clone on a feature branch, one commit behind origin/main (the merge it just shipped)."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    commit(origin, "a")
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(origin), str(work))
    git(work, "switch", "-q", "-c", "feature")
    commit(origin, "merged")  # the PR's merge lands on origin's main
    return origin, work


def run(cwd: Path) -> subprocess.CompletedProcess:
    # check=False: the tests assert on the return code themselves
    return subprocess.run([BASH, str(SYNC)], check=False, cwd=cwd, capture_output=True, text=True)


def test_switches_to_main_and_fast_forwards_when_main_is_free(clone):
    origin, work = clone
    r = run(work)
    assert r.returncode == 0, r.stderr
    assert git(work, "branch", "--show-current") == "main"
    assert git(work, "rev-parse", "HEAD") == git(origin, "rev-parse", "main")


def test_main_checked_out_in_another_worktree_fetches_only_and_succeeds(clone, tmp_path):
    origin, work = clone
    other = tmp_path / "other"
    git(work, "worktree", "add", "-q", str(other), "main")  # main now belongs to another worktree
    r = run(work)
    assert r.returncode == 0, r.stderr
    assert git(work, "branch", "--show-current") == "feature"  # stayed put
    assert git(work, "rev-parse", "origin/main") == git(origin, "rev-parse", "main")  # but fetched
    assert "checked out in" in r.stdout and str(other.name) in r.stdout
    assert git(other, "rev-parse", "HEAD") != git(origin, "rev-parse", "main")  # never touched it
