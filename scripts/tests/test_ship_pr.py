"""scripts/ship-pr.sh: a branch with nothing beyond origin/main is not shipped.

On 2026-12-19 ship-pr.sh was re-run while the branch's PR (#235) was being auto-merged: it found no open PR, opened
#236 for the same commits and merged it, an empty duplicate. A squash merge gives main a different commit, so the
check compares trees, not commits. Runs the real script in throwaway repos with a fake `gh` that records each call.
"""

import re
import subprocess
from pathlib import Path

import gitbash
import pytest

SHIP = Path(__file__).resolve().parents[1] / "ship-pr.sh"
BASH = gitbash.BASH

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
def repos(tmp_path):
    """origin with main at commit a, a clone on branch feature, and a fake gh that logs and fails."""
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    commit(origin, "a")
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(origin), str(work))
    git(work, "switch", "-q", "-c", "feature")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    (bin_dir / "gh").write_text(
        f'#!/bin/sh\necho "gh $*" >> "{log.as_posix()}"\nexit 1\n', newline="\n"
    )
    (bin_dir / "gh").chmod(0o755)
    return origin, work, bin_dir, log


def ship(work: Path, bin_dir: Path) -> subprocess.CompletedProcess:
    # Git Bash needs /c/... in PATH (a C: would split it); cygpath is absent on Linux, where the path is fine as is.
    script = 'd=$1; command -v cygpath >/dev/null && d=$(cygpath -u "$d"); PATH="$d:$PATH" exec bash "$2" t b'
    return subprocess.run(
        [BASH, "-c", script, "ship", bin_dir.as_posix(), SHIP.as_posix()],
        check=False,
        cwd=work,
        capture_output=True,
        text=True,
    )


def test_a_branch_whose_tree_matches_main_is_not_pushed_or_opened(repos):
    origin, work, bin_dir, log = repos
    commit(work, "b")
    # The branch's change already reached main through another commit, as a squash merge does.
    commit(origin, "b")
    r = ship(work, bin_dir)
    assert r.returncode != 0
    assert "nothing to ship" in r.stderr
    assert not log.exists(), log.read_text()  # gh never ran: no PR looked up or opened
    assert "feature" not in git(origin, "branch", "--list")  # never pushed


def test_a_branch_with_a_change_goes_on_to_github(repos):
    origin, work, bin_dir, log = repos
    commit(work, "b")
    ship(work, bin_dir)  # the fake gh fails, which stops the script after its first call
    assert log.read_text().startswith("gh pr list")
    assert "feature" in git(origin, "branch", "--list")


def test_the_ci_wait_covers_the_slowest_job_plus_queue_time():
    # ADR 0125: the Windows scripts job takes about 10 min and queues; --auto is on before the wait, so a loop that
    # gives up early leaves a PR merging unwatched. 15 s a poll, so 160 polls is 40 min.
    text = SHIP.read_text(encoding="utf-8")
    m = re.search(r"^CI_WAIT_POLLS=(\d+)\b", text, re.MULTILINE)
    assert m, "ship-pr.sh must name the wait as CI_WAIT_POLLS"
    assert int(m.group(1)) * 15 >= 40 * 60
    assert 'seq 1 "$CI_WAIT_POLLS"' in text
