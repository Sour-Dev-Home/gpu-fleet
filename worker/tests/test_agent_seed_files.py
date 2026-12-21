"""ADR 0140: a job worktree gets the profile's git-ignored seed files, byte for byte, before Claude starts."""

import pytest
from agent_fixtures import git, make_repo, write_profiles
from fleet_worker.agent import worktree
from fleet_worker.agent.profile import BadProfiles, load_profiles
from fleet_worker.loop import JobFailed


def _profile_with(tmp_path, seeds):
    path = write_profiles(tmp_path / "p.json", tmp_path / "repo", tmp_path, seed_files=seeds)
    return load_profiles(path)["demo"]


def test_seed_files_default_to_none_and_load_as_a_tuple(tmp_path):
    path = write_profiles(tmp_path / "p.json", tmp_path / "repo", tmp_path)
    assert load_profiles(path)["demo"].seed_files == ()
    assert _profile_with(tmp_path, ["a.txt", "extracted/game-build.txt"]).seed_files == (
        "a.txt",
        "extracted/game-build.txt",
    )


@pytest.mark.parametrize(
    "bad",
    [
        "a.txt",  # not a list
        [""],
        [5],
        ["/etc/passwd"],
        ["\\share\\x"],
        ["C:/x/y.txt"],
        ["C:x.txt"],
        ["../x"],
        ["a/../../x"],
        ["a\\..\\x"],
        [f"f{i}.txt" for i in range(21)],
    ],
)
def test_a_bad_seed_file_list_is_refused(tmp_path, bad):
    with pytest.raises(BadProfiles, match="demo: seed_files"):
        _profile_with(tmp_path, bad)


def test_twenty_seed_files_are_allowed(tmp_path):
    assert len(_profile_with(tmp_path, [f"f{i}.txt" for i in range(20)]).seed_files) == 20


def _repo(tmp_path, ignore="secret.txt\nextracted/\n"):
    repo, _ = make_repo(tmp_path)
    (repo / ".gitignore").write_text(ignore, encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "ignore", cwd=repo)
    return repo, git("rev-parse", "HEAD", cwd=repo)


def test_seeds_arrive_byte_for_byte_and_nested_folders_are_made(tmp_path):
    repo, base = _repo(tmp_path)
    (repo / "secret.txt").write_bytes(b"line1\r\nline2\x00\xff")
    (repo / "extracted").mkdir()
    (repo / "extracted" / "game-build.txt").write_bytes(b"build 42")
    path, _ = worktree.add(
        repo, tmp_path / "wt", "j1", base, None, ("secret.txt", "extracted/game-build.txt")
    )
    assert (path / "secret.txt").read_bytes() == b"line1\r\nline2\x00\xff"
    assert (path / "extracted" / "game-build.txt").read_bytes() == b"build 42"
    assert git("status", "--porcelain", cwd=path) == ""  # ignored: no commit can carry them


def test_a_missing_seed_fails_bad_input_and_leaves_no_worktree(tmp_path):
    repo, base = _repo(tmp_path)
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("secret.txt",))
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "seed file missing: secret.txt" in str(e.value)
    assert not (tmp_path / "wt" / "j1").exists()
    assert git("for-each-ref", "refs/heads/agent/", cwd=repo) == ""


def test_a_seed_that_is_not_git_ignored_fails_before_copying(tmp_path):
    repo, base = _repo(tmp_path, ignore="other.txt\n")
    (repo / "secret.txt").write_text("private", encoding="utf-8")
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("secret.txt",))
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "seed file not git-ignored: secret.txt" in str(e.value)
    assert "private" not in str(e.value)
    assert not (tmp_path / "wt" / "j1").exists()


def test_a_tracked_file_is_not_git_ignored_either(tmp_path):
    repo, base = _repo(tmp_path)
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("README.md",))
    assert "seed file not git-ignored: README.md" in str(e.value)
