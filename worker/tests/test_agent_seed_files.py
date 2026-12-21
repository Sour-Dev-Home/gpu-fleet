"""ADR 0140: a job worktree gets the profile's git-ignored seed files, byte for byte, before Claude starts."""

import os
import shutil
import subprocess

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
        ["a:b.txt"],
        ["a/b:stream"],
        ["a./b.txt"],
        ["a/b.txt."],
        ["a /b.txt"],
        ["a/b.txt "],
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


def test_a_tracked_file_that_also_matches_gitignore_is_not_ignored(tmp_path):
    # tracked AND matched by .gitignore: only check-ignore without --no-index says "not ignored" for it
    repo, _ = _repo(tmp_path)
    (repo / "secret.txt").write_text("private", encoding="utf-8")
    git("add", "-f", "secret.txt", cwd=repo)
    git("commit", "-q", "-m", "tracked by force", cwd=repo)
    base = git("rev-parse", "HEAD", cwd=repo)
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("secret.txt",))
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "seed file not git-ignored: secret.txt" in str(e.value)


def test_a_directory_seed_counts_as_missing(tmp_path):
    repo, base = _repo(tmp_path)
    (repo / "extracted").mkdir()
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("extracted",))
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "seed file missing: extracted" in str(e.value)


def test_a_copy_error_is_model_error_and_retryable(tmp_path, monkeypatch):
    repo, base = _repo(tmp_path)
    (repo / "secret.txt").write_text("private", encoding="utf-8")

    def boom(*a, **k):
        raise PermissionError("locked")

    monkeypatch.setattr(worktree.shutil, "copyfile", boom)
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("secret.txt",))
    assert (e.value.reason, e.value.retryable) == ("model_error", True)
    assert "PermissionError" in str(e.value) and "locked" not in str(e.value)


def test_the_ignore_check_runs_before_any_copy(tmp_path, monkeypatch):
    repo, base = _repo(tmp_path, ignore="other.txt\n")
    (repo / "secret.txt").write_text("private", encoding="utf-8")
    calls = []
    monkeypatch.setattr(worktree.shutil, "copyfile", lambda *a, **k: calls.append(a))
    with pytest.raises(JobFailed):
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("secret.txt",))
    assert calls == []


def test_a_failed_cleanup_does_not_replace_the_real_error(tmp_path, monkeypatch):
    repo, base = _repo(tmp_path)

    def stuck(*a, **k):
        raise JobFailed("model_error", "git timed out", retryable=True)

    monkeypatch.setattr(worktree, "discard", stuck)
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("secret.txt",))
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


def test_when_the_worktree_cannot_be_removed_the_copied_seeds_are_deleted(tmp_path, monkeypatch):
    repo, base = _repo(tmp_path)
    (repo / "secret.txt").write_text("private", encoding="utf-8")
    monkeypatch.setattr(worktree, "remove", lambda repo, path: False)  # say, a Windows lock
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("secret.txt", "missing.txt"))
    assert "seed file missing: missing.txt" in str(e.value)
    assert not (tmp_path / "wt" / "j1" / "secret.txt").exists()


def test_a_seed_that_resolves_outside_the_repo_is_refused(tmp_path):
    repo, base = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("elsewhere", encoding="utf-8")
    link = repo / "extracted"  # ignored by the test repo's .gitignore
    if os.name == "nt":  # a junction needs no privilege, unlike a symlink
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True, check=True
        )
    else:
        link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("extracted/secret.txt",))
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "seed file outside the repo: extracted/secret.txt" in str(e.value)
    assert not (tmp_path / "wt" / "j1" / "extracted").exists()


def _link_appears_after_the_first_copy(monkeypatch, tmp_path):
    """A directory link in the new worktree that leads out of it, standing in for a tracked one in the base commit
    (a checkout on Windows without symlink rights would not make a real link). It appears once the first seed is
    copied, so the second seed's target resolves outside the worktree. Returns the folder it leads to."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.txt").write_text("elsewhere", encoding="utf-8")
    real = shutil.copyfile

    def copy_then_link(source, target):
        real(source, target)
        link = tmp_path / "wt" / "j1" / "extracted"
        if not link.exists():
            if os.name == "nt":
                subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                    capture_output=True,
                    check=True,
                )
            else:
                link.symlink_to(outside, target_is_directory=True)

    monkeypatch.setattr(worktree.shutil, "copyfile", copy_then_link)
    return outside


def _repo_with_two_seeds(tmp_path):
    repo, base = _repo(tmp_path)
    (repo / "secret.txt").write_text("private", encoding="utf-8")
    (repo / "extracted").mkdir()
    (repo / "extracted" / "x.txt").write_text("inside", encoding="utf-8")
    return repo, base


def test_a_seed_whose_target_resolves_outside_the_worktree_is_refused(tmp_path, monkeypatch):
    repo, base = _repo_with_two_seeds(tmp_path)
    _link_appears_after_the_first_copy(monkeypatch, tmp_path)
    with pytest.raises(JobFailed) as e:
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("secret.txt", "extracted/x.txt"))
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "seed file outside the worktree: extracted/x.txt" in str(e.value)


def test_cleanup_deletes_only_what_was_copied_never_through_a_link_out(tmp_path, monkeypatch):
    repo, base = _repo_with_two_seeds(tmp_path)
    outside = _link_appears_after_the_first_copy(monkeypatch, tmp_path)
    monkeypatch.setattr(
        worktree, "remove", lambda repo, path: False
    )  # the worktree stays: cleanup unlinks
    with pytest.raises(JobFailed):
        worktree.add(repo, tmp_path / "wt", "j1", base, None, ("secret.txt", "extracted/x.txt"))
    assert not (tmp_path / "wt" / "j1" / "secret.txt").exists()  # the copied one went
    assert (outside / "x.txt").read_text(
        encoding="utf-8"
    ) == "elsewhere"  # the refused one's target did not
