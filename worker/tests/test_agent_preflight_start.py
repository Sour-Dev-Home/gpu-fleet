"""ADR 0123: each profile's preflight also runs once at worker start and on a profile-version reload."""

import json
import logging
import sys

from agent_fixtures import brief_bytes, make_repo, sha, write_profiles
from fleet_worker.agent import runner as agent_runner
from fleet_worker.agent.profile import ProfileSource, load_profiles
from fleet_worker.agent.runner import make_agent
from fleet_worker.protocol import Job
from test_agent_profile_reload import doc_of, rewrite
from test_agent_runner import PR, env  # noqa: F401 - env is a fixture

GOOD = [sys.executable, "-c", "pass"]
MISSING = ["no-such-tool-0b1c", "--version"]
SENTINEL = "preflight-ran.txt"


def start(env, monkeypatch, caplog, level=logging.INFO, **profile):  # noqa: F811
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(env)
    path = write_profiles(env / "profiles.json", repo, env, **profile)
    with caplog.at_level(level):
        runner = make_agent(
            load_profiles(path), pr_lookup=lambda wt, branch: PR, worker_name="laptop"
        )
    return runner, repo, base


def messages(caplog, level):
    return [r.getMessage() for r in caplog.records if r.levelno == level]


def test_a_missing_program_warns_at_start_with_the_restart_hint(env, monkeypatch, caplog):  # noqa: F811
    start(env, monkeypatch, caplog, level=logging.WARNING, preflight=[GOOD, MISSING])
    (warn,) = messages(caplog, logging.WARNING)
    assert warn.startswith("preflight failed at start: profile demo: ")
    assert '["no-such-tool-0b1c","--version"] did not start (FileNotFoundError)' in warn
    assert "fail at setup until this is fixed and the worker restarted" in warn


def test_a_failing_exit_warns_with_the_code_and_output_but_no_restart_hint(
    env,  # noqa: F811
    monkeypatch,
    caplog,
):
    code = "import sys; print('boom-detail'); sys.exit(7)"
    start(env, monkeypatch, caplog, level=logging.WARNING, preflight=[[sys.executable, "-c", code]])
    (warn,) = messages(caplog, logging.WARNING)
    assert "exit 7" in warn and "boom-detail" in warn
    assert "restarted" not in warn


def test_the_output_in_the_warning_is_bounded(env, monkeypatch, caplog):  # noqa: F811
    code = "import sys; print('x' * 5000); sys.exit(1)"
    start(env, monkeypatch, caplog, level=logging.WARNING, preflight=[[sys.executable, "-c", code]])
    (warn,) = messages(caplog, logging.WARNING)
    assert "x" * 200 in warn and "x" * 201 not in warn


def test_only_the_last_non_empty_output_line_is_logged(env, monkeypatch, caplog):  # noqa: F811
    code = "import sys\nfor w in ('first', 'second', 'last'): print(w + '-' + 'out')\nprint()\nsys.exit(3)"
    start(env, monkeypatch, caplog, level=logging.WARNING, preflight=[[sys.executable, "-c", code]])
    (warn,) = messages(caplog, logging.WARNING)
    assert "(last output: last-out)" in warn
    assert "first-out" not in warn and "second-out" not in warn


def test_a_did_not_start_failure_logs_no_output(env, monkeypatch, caplog):  # noqa: F811
    start(env, monkeypatch, caplog, level=logging.WARNING, preflight=[MISSING])
    (warn,) = messages(caplog, logging.WARNING)
    assert "last output" not in warn


def test_a_missing_repo_directory_warns_once_without_the_restart_hint(env, monkeypatch, caplog):  # noqa: F811
    gone = env / "no-such-repo"
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    path = write_profiles(env / "profiles.json", gone, env, preflight=[GOOD, MISSING])
    calls = counting_run_command(monkeypatch)
    with caplog.at_level(logging.INFO):
        make_agent(load_profiles(path), pr_lookup=lambda wt, branch: PR, worker_name="laptop")
    (warn,) = messages(caplog, logging.WARNING)
    assert f"repo directory not found: {gone}" in warn and "profile demo" in warn
    assert "restarted" not in warn
    assert calls == []


def test_a_line_before_the_loop_says_how_many_profiles_and_the_time_limit(env, monkeypatch, caplog):  # noqa: F811
    start(env, monkeypatch, caplog, preflight=[GOOD])
    assert "running preflight for 1 profiles (up to 60 s per command)" in messages(
        caplog, logging.INFO
    )


def test_passing_checks_log_one_info_line_with_the_count_and_version(env, monkeypatch, caplog):  # noqa: F811
    start(env, monkeypatch, caplog, preflight=[GOOD, GOOD])
    lines = [m for m in messages(caplog, logging.INFO) if "preflight at start" in m]
    assert len(lines) == 1
    assert "profile demo" in lines[0] and "2 of 2" in lines[0]
    assert not messages(caplog, logging.WARNING)


def test_one_failure_still_counts_the_passes(env, monkeypatch, caplog):  # noqa: F811
    start(env, monkeypatch, caplog, preflight=[GOOD, MISSING])
    lines = [m for m in messages(caplog, logging.INFO) if "preflight at start" in m]
    assert len(lines) == 1 and "1 of 2" in lines[0]


def test_startup_preflight_runs_in_the_repo_directory(env, monkeypatch, caplog):  # noqa: F811
    code = f"open('{SENTINEL}', 'w').write('x')"
    _runner, repo, _base = start(env, monkeypatch, caplog, preflight=[[sys.executable, "-c", code]])
    assert (repo / SENTINEL).exists()


def test_a_job_still_fails_at_setup_after_a_startup_failure(env, monkeypatch, caplog):  # noqa: F811
    runner, _repo, base = start(env, monkeypatch, caplog, preflight=[MISSING])
    hb = json.loads(one_job(runner, base, 123))
    assert (hb["outcome"], hb["reason"]) == ("failed", "setup")


def counting_run_command(monkeypatch):
    calls = []
    real = agent_runner.run_command

    def counting(cmd, stdin, cwd, env_, seconds):
        calls.append((list(cmd), cwd))
        return real(cmd, stdin, cwd, env_, seconds)

    monkeypatch.setattr(agent_runner, "run_command", counting)
    return calls


def one_job(runner, base, n):
    raw = brief_bytes(base)
    return runner(
        Job(f"agent-{n:04d}", sha(raw), "claude-sonnet", "agent-v1"),
        lambda: None,
        fetch_input=lambda dest: dest.write_bytes(raw),
    )


def test_a_reload_with_a_new_version_runs_the_preflight_once(env, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(env)
    path = write_profiles(env / "profiles.json", repo, env, preflight=[GOOD])
    runner = make_agent(ProfileSource(path), pr_lookup=lambda wt, branch: PR, worker_name="laptop")
    calls = counting_run_command(monkeypatch)
    d = doc_of(path)
    d["profiles"]["demo"]["preflight"] = [GOOD, MISSING]
    rewrite(path, d)
    with caplog.at_level(logging.INFO):
        one_job(runner, base, 1)
    at_start = [
        c for c in calls if c[1] == repo
    ]  # the reload run, in the repo (the per-job run is in the worktree)
    assert [c[0] for c in at_start] == [GOOD, MISSING]
    warns = [m for m in messages(caplog, logging.WARNING) if "preflight failed at start" in m]
    assert len(warns) == 1


def test_an_unchanged_version_does_not_run_it_again(env, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(env)
    path = write_profiles(env / "profiles.json", repo, env, preflight=[GOOD])
    runner = make_agent(ProfileSource(path), pr_lookup=lambda wt, branch: PR, worker_name="laptop")
    calls = counting_run_command(monkeypatch)
    one_job(runner, base, 1)
    one_job(runner, base, 2)
    assert [c for c in calls if c[1] == repo] == []  # only the per-job runs, in worktrees
