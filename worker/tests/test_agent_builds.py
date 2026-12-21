"""Local builds (ADR 0117, GLOSSARY "Local build"): keyed by their inputs, rebuilt when the key changes, never moved."""

import hashlib
import os
import sys

import pytest
from agent_fixtures import brief_bytes, git, make_repo, write_profiles
from fleet_worker.agent import builds, worktree
from fleet_worker.agent.profile import Build, load_profiles
from fleet_worker.agent.runner import make_agent
from fleet_worker.loop import JobFailed
from test_agent_runner import PR, run
from test_agent_runner import env as _env_fixture

env = _env_fixture  # the runner tests' fixture, reused under its own name
ENV = dict(os.environ)  # a child Python on Windows needs SYSTEMROOT and the rest
COUNT = [
    sys.executable,
    "-c",
    "import pathlib; p = pathlib.Path('{out}'); p.write_text(p.read_text() + 'x' if p.exists() else 'x')",
]


def counter(tmp_path, name="count.txt"):
    out = tmp_path / name
    return [a.replace("{out}", out.as_posix()) for a in COUNT], out


def test_a_single_file_build_is_keyed_by_the_files_sha256(tmp_path):
    exe = tmp_path / "METAPHOR.exe"
    exe.write_bytes(b"MZ fake exe")
    b = Build("game", tmp_path / "b", files=(exe,))
    key = hashlib.sha256(b"MZ fake exe").hexdigest()
    assert builds.build_key(builds.key_parts(b, tmp_path, "")) == key
    assert builds.static_holds(b) == {"game", f"game:{key[:16]}"}


def test_a_repo_build_key_follows_its_paths_at_the_base_commit(tmp_path, monkeypatch):
    repo, first = make_repo(tmp_path)
    (repo / "sig.json").write_text("{}", encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "sig", cwd=repo)
    second = git("rev-parse", "HEAD", cwd=repo)
    (repo / "other.txt").write_text("x", encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "other", cwd=repo)
    third = git("rev-parse", "HEAD", cwd=repo)
    b = Build("ghidra", tmp_path / "b", repo_paths=("sig.json",))
    keys = [builds.build_key(builds.key_parts(b, repo, c)) for c in (first, second, third)]
    assert keys[0] != keys[1] and keys[1] == keys[2]
    assert builds.static_holds(b) == {"ghidra"}


def test_refresh_builds_once_per_key(tmp_path):
    repo, base = make_repo(tmp_path)
    cmd, out = counter(tmp_path)
    b = Build("ghidra", tmp_path / "b", repo_paths=("README.md",), command=tuple(cmd))
    builds.refresh(b, repo, base, ENV)
    builds.refresh(b, repo, base, ENV)
    assert out.read_text() == "x"


def test_refresh_uses_the_rebuild_command_when_a_rebuild_path_changed(tmp_path):
    repo, first = make_repo(tmp_path)
    build_cmd, built = counter(tmp_path, "built.txt")
    rebuild_cmd, rebuilt = counter(tmp_path, "rebuilt.txt")
    b = Build("ghidra", tmp_path / "b", repo_paths=("README.md",), command=tuple(build_cmd),
              rebuild_command=tuple(rebuild_cmd), rebuild_paths=("README.md",))  # fmt: skip
    builds.refresh(b, repo, first, ENV)
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    git("commit", "-q", "-am", "change", cwd=repo)
    builds.refresh(b, repo, git("rev-parse", "HEAD", cwd=repo), ENV)
    assert (built.read_text(), rebuilt.read_text()) == ("x", "x")


def test_a_failed_build_fails_the_job_naming_the_build_and_keeps_its_log(tmp_path):
    repo, base = make_repo(tmp_path)
    fail = (sys.executable, "-c", "print('ghidra says no'); raise SystemExit(4)")
    b = Build("ghidra", tmp_path / "b", repo_paths=("README.md",), command=fail)
    with pytest.raises(JobFailed) as e:
        builds.refresh(b, repo, base, ENV)
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert "ghidra" in e.value.detail and "exit 4" in e.value.detail
    assert "ghidra says no" in (tmp_path / "b" / "ghidra.log").read_text(encoding="utf-8")
    assert not (tmp_path / "b" / "ghidra.key.json").exists()  # a failed build never records its key


def make(env, monkeypatch, builds_doc):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(env)
    profiles = load_profiles(write_profiles(env / "profiles.json", repo, env, builds=builds_doc))
    return make_agent(profiles, pr_lookup=lambda wt, branch: PR, worker_name="laptop"), base


def test_the_runner_holds_its_builds(env, monkeypatch):
    exe = env / "METAPHOR.exe"
    exe.write_bytes(b"MZ")
    runner, _ = make(env, monkeypatch, [
        {"name": "game", "dir": str(env / "b"), "files": [str(exe)]},
        {"name": "ghidra", "dir": str(env / "b"), "repo_paths": ["README.md"]},
    ])  # fmt: skip
    key = hashlib.sha256(b"MZ").hexdigest()
    assert runner.holds == frozenset({"profile:demo", "game", f"game:{key[:16]}", "ghidra"})


def test_a_required_build_is_refreshed_before_the_agent_starts(env, monkeypatch):
    cmd, out = counter(env)
    runner, base = make(env, monkeypatch, [{"name": "ghidra", "dir": str(env / "b"), "repo_paths": ["README.md"],
                                             "command": cmd}])  # fmt: skip
    run(runner, brief_bytes(base, requires=("profile:demo", "ghidra")))
    assert out.read_text() == "x"


def test_a_build_the_brief_does_not_require_is_left_alone(env, monkeypatch):
    cmd, out = counter(env)
    runner, base = make(env, monkeypatch, [{"name": "ghidra", "dir": str(env / "b"), "repo_paths": ["README.md"],
                                             "command": cmd}])  # fmt: skip
    run(runner, brief_bytes(base))
    assert not out.exists()


def test_a_failed_required_build_stops_the_job_before_claude(env, monkeypatch):
    runner, base = make(env, monkeypatch, [{"name": "ghidra", "dir": str(env / "b"), "repo_paths": ["README.md"],
                                             "command": [sys.executable, "-c", "raise SystemExit(1)"]}])  # fmt: skip
    with pytest.raises(JobFailed) as e:
        run(runner, brief_bytes(base, requires=("profile:demo", "ghidra")))
    assert (e.value.reason, e.value.retryable) == (
        "bad_input",
        False,
    )  # a /fail, as before the worktree
    assert not (env / "calls.jsonl").exists()
    # no work to lose: the fresh worktree, its branch and its record go at once
    assert not (env / "wt" / "agent-0123").exists()
    assert (
        git("for-each-ref", "--format=%(refname:short)", "refs/heads/agent/", cwd=env / "repo")
        == ""
    )
    assert worktree.Registry(env / "wt" / "registry.json").items() == []


def test_a_build_is_limited_to_the_jobs_time_left(tmp_path):
    repo, base = make_repo(tmp_path)
    sleeper = (sys.executable, "-c", "import time; time.sleep(30)")
    b = Build("ghidra", tmp_path / "b", repo_paths=("README.md",), command=sleeper)
    with pytest.raises(JobFailed) as e:
        builds.refresh(b, repo, base, ENV, seconds=0.5)
    assert "timed out" in e.value.detail and e.value.retryable is True
    assert not (tmp_path / "b" / "ghidra.key.json").exists()


@pytest.mark.parametrize(
    "bad",
    [
        [{"name": "Bad Name", "dir": "/srv/b", "repo_paths": ["a"]}],
        [{"name": "g", "dir": "/srv/b"}],
        [{"name": "g", "dir": "/srv/b", "repo_paths": ["a"], "shell": "x"}],
        [{"name": "g", "dir": "/srv/b", "repo_paths": ["a"]}] * 2,
    ],
)
def test_bad_build_entries_are_refused(tmp_path, bad):
    from fleet_worker.agent.profile import BadProfiles

    repo, _ = make_repo(tmp_path)
    with pytest.raises(BadProfiles):
        load_profiles(write_profiles(tmp_path / "p.json", repo, tmp_path, builds=bad))
