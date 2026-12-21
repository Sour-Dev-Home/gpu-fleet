"""ADR 0121: the profile file is re-read when it changes, from the next job, never mid-job."""

import hashlib
import json
import logging
import os

import pytest
from agent_fixtures import brief_bytes, make_repo, sha, write_profiles
from fleet_worker.agent import profile as profile_mod
from fleet_worker.agent.profile import BadProfiles, ProfileSource
from fleet_worker.agent.runner import make_agent
from fleet_worker.loop import JobFailed
from fleet_worker.protocol import Job
from test_agent_runner import PR, env  # noqa: F401 - env is a fixture


@pytest.fixture
def counted(monkeypatch):
    real, calls = profile_mod.load_profiles_from_bytes, []

    def counting(data, name="profiles"):
        calls.append(name)
        return real(data, name)

    monkeypatch.setattr(profile_mod, "load_profiles_from_bytes", counting)
    return calls


def rewrite(path, doc, bump=1):
    """Write new content and move the mtime on, so a same-size edit still reads as a change."""
    before = path.stat().st_mtime_ns
    path.write_text(json.dumps(doc), encoding="utf-8")
    os.utime(path, ns=(before + bump * 10**9, before + bump * 10**9))


def doc_of(path):
    return json.loads(path.read_text(encoding="utf-8"))


def source(tmp_path):
    path = write_profiles(tmp_path / "p.json", tmp_path / "repo", tmp_path)
    return path, ProfileSource(path)


def test_a_changed_file_is_picked_up(tmp_path, counted):
    path, src = source(tmp_path)
    assert src.current()["demo"].time_limit_minutes == 5
    d = doc_of(path)
    d["profiles"]["demo"]["time_limit_minutes"] = 9
    rewrite(path, d)
    assert src.current()["demo"].time_limit_minutes == 9


def test_an_unchanged_file_is_not_parsed_again(tmp_path, counted):
    _path, src = source(tmp_path)
    for _ in range(5):
        src.current()
    assert len(counted) == 1  # the startup load only


def test_a_bad_edit_keeps_the_last_good_and_warns_once(tmp_path, counted, caplog):
    path, src = source(tmp_path)
    path.write_text("{not json", encoding="utf-8")
    os.utime(path, ns=(1, 10**9))
    with caplog.at_level(logging.WARNING):
        for _ in range(4):
            assert src.current()["demo"].time_limit_minutes == 5
    warns = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warns) == 1 and "p.json" in warns[0].getMessage()
    assert "cannot read" in warns[0].getMessage()  # the error text is in the warning


def test_an_empty_profile_set_is_a_bad_edit(tmp_path, counted, caplog):
    path, src = source(tmp_path)
    rewrite(path, {"profiles": {}})
    with caplog.at_level(logging.WARNING):
        assert "demo" in src.current()
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_a_fixed_edit_after_a_bad_one_loads(tmp_path, counted):
    path, src = source(tmp_path)
    good = doc_of(path)
    path.write_text("{not json", encoding="utf-8")
    os.utime(path, ns=(1, 10**9))
    src.current()
    good["profiles"]["demo"]["time_limit_minutes"] = 7
    rewrite(path, good, bump=5)
    assert src.current()["demo"].time_limit_minutes == 7


def test_a_deleted_file_keeps_the_last_good_and_warns_once(tmp_path, counted, caplog):
    path, src = source(tmp_path)
    path.unlink()
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            assert "demo" in src.current()
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_a_load_logs_the_fingerprint_and_names(tmp_path, counted, caplog):
    path, src = source(tmp_path)
    d = doc_of(path)
    rewrite(
        path, d | {"extra": 1} | {"profiles": d["profiles"] | {"second": d["profiles"]["demo"]}}
    )
    with caplog.at_level(logging.INFO):
        src.current()
    fp = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
    assert src.fingerprint == fp
    msg = " ".join(r.getMessage() for r in caplog.records)
    assert fp in msg and "demo" in msg and "second" in msg


def test_startup_with_a_bad_file_still_raises(tmp_path):
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"profiles": {}}), encoding="utf-8")
    with pytest.raises(BadProfiles):
        ProfileSource(path)


def test_a_running_job_keeps_its_snapshot_and_the_next_job_sees_the_edit(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(env)
    path = write_profiles(env / "profiles.json", repo, env)
    runner = make_agent(ProfileSource(path), pr_lookup=lambda wt, branch: PR, worker_name="laptop")
    raw = brief_bytes(base)

    def edit_mid_job(dest):  # the file changes while the job is running
        d = doc_of(path)
        rewrite(path, {"profiles": {"renamed": d["profiles"]["demo"]}})
        dest.write_bytes(raw)

    hb = json.loads(
        runner(
            Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1"),
            lambda: None,
            fetch_input=edit_mid_job,
        )
    )
    assert hb["outcome"] == "done"  # it still found "demo"
    with pytest.raises(JobFailed, match="changed"):  # removed since start: retryable, see below
        runner(
            Job("agent-0124", sha(raw), "claude-sonnet", "agent-v1"),
            lambda: None,
            fetch_input=lambda dest: dest.write_bytes(raw),
        )


def warnings_of(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def bad_repo_null(d):
    d["profiles"]["demo"]["repo"] = None


def bad_handback_5(d):
    d["profiles"]["demo"]["handback_checks"] = 5


def bad_profile_not_dict(d):
    d["profiles"]["demo"] = "oops"


def bad_worktrees_null(d):
    d["profiles"]["demo"]["worktrees"] = None


def bad_config_dir_null(d):
    d["profiles"]["demo"]["claude_config_dir"] = None


def bad_preflight_5(d):
    d["profiles"]["demo"]["preflight"] = 5


BAD_EDITS = [bad_repo_null, bad_handback_5, bad_profile_not_dict, bad_worktrees_null,
             bad_config_dir_null, bad_preflight_5]  # fmt: skip


@pytest.mark.parametrize("edit", BAD_EDITS)
def test_a_wrong_typed_edit_keeps_the_last_good_and_warns_once(tmp_path, counted, caplog, edit):
    path, src = source(tmp_path)
    d = doc_of(path)
    edit(d)
    rewrite(path, d)
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            assert src.current()["demo"].time_limit_minutes == 5
    assert len(warnings_of(caplog)) == 1


@pytest.mark.parametrize("edit", BAD_EDITS)
def test_a_wrong_typed_file_at_startup_is_a_clear_error(tmp_path, edit):
    from fleet_worker import cli

    path = write_profiles(tmp_path / "p.json", tmp_path / "repo", tmp_path)
    d = doc_of(path)
    edit(d)
    path.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(BadProfiles):
        ProfileSource(path)
    cenv = {"FLEET_BROKER_URL": "http://127.0.0.1:8000", "FLEET_WORKER_TOKEN": "t" * 40,
           "FLEET_RUNNER": "agent", "FLEET_AGENT_PROFILES": str(path)}  # fmt: skip
    with pytest.raises(SystemExit, match="FLEET_AGENT_PROFILES: "):
        cli.build_runner(cli.Config(cenv))


def test_an_unexpected_parser_error_keeps_the_last_good_and_warns_once(
    tmp_path, counted, caplog, monkeypatch
):
    path, src = source(tmp_path)
    rewrite(path, doc_of(path) | {"x": 1})

    def boom(data, name="profiles"):
        raise RuntimeError("surprise")

    monkeypatch.setattr(profile_mod, "load_profiles_from_bytes", boom)
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            assert "demo" in src.current()
    assert len(warnings_of(caplog)) == 1


def test_added_and_removed_profiles_warn_at_reload(tmp_path, counted, caplog):
    path, src = source(tmp_path)
    d = doc_of(path)
    rewrite(path, {"profiles": {"fresh": d["profiles"]["demo"]}})
    with caplog.at_level(logging.WARNING):
        src.current()
    msg = " ".join(warnings_of(caplog))
    assert "fresh" in msg and "demo" in msg and "restart" in msg


def test_an_unchanged_set_of_names_does_not_warn(tmp_path, counted, caplog):
    path, src = source(tmp_path)
    d = doc_of(path)
    d["profiles"]["demo"]["time_limit_minutes"] = 9
    rewrite(path, d)
    with caplog.at_level(logging.WARNING):
        src.current()
    assert warnings_of(caplog) == []


def test_a_changed_worktrees_path_warns_at_reload(tmp_path, counted, caplog):
    path, src = source(tmp_path)
    d = doc_of(path)
    d["profiles"]["demo"]["worktrees"] = str(tmp_path / "elsewhere")
    rewrite(path, d)
    with caplog.at_level(logging.WARNING):
        src.current()
    msg = " ".join(warnings_of(caplog))
    assert "worktrees" in msg and "demo" in msg and "follow-up" in msg


def test_a_profile_removed_after_start_fails_retryable(env):  # noqa: F811
    repo, base = make_repo(env)
    path = write_profiles(env / "profiles.json", repo, env)
    runner = make_agent(ProfileSource(path), pr_lookup=lambda wt, branch: PR, worker_name="laptop")
    d = doc_of(path)
    rewrite(path, {"profiles": {"renamed": d["profiles"]["demo"]}})
    raw = brief_bytes(base)
    with pytest.raises(JobFailed, match="changed") as ei:
        runner(Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1"), lambda: None,
               fetch_input=lambda dest: dest.write_bytes(raw))  # fmt: skip
    assert ei.value.retryable is True
    # the same worker would re-lease it at once and use up its 3 attempts in seconds: pause, so a fix or restart can land
    assert ei.value.pause_seconds >= 60


def test_an_edit_picked_up_by_the_admission_first_still_runs_the_preflight(env, monkeypatch):  # noqa: F811
    """ADR 0130: the admission calls source.current() on the main thread, so the runner never sees the version change
    between its own two reads. It compares against the last version it preflighted (ADR 0123)."""
    from fleet_worker.agent import runner as agent_runner

    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(env)
    path = write_profiles(env / "profiles.json", repo, env)
    src = ProfileSource(path)
    seen = []
    real = agent_runner.preflight_at_start
    monkeypatch.setattr(
        agent_runner, "preflight_at_start", lambda p, v: seen.append(v) or real(p, v)
    )
    runner = make_agent(src, pr_lookup=lambda wt, branch: PR, worker_name="laptop")
    start_version = src.fingerprint
    assert seen == [start_version]
    d = doc_of(path)
    d["profiles"]["demo"]["time_limit_minutes"] = 7
    rewrite(path, d)
    src.current()  # the admission's read, before any job
    assert src.fingerprint != start_version
    raw = brief_bytes(base)
    runner(Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1"), lambda: None,
           fetch_input=lambda dest: dest.write_bytes(raw))  # fmt: skip
    assert seen == [start_version, src.fingerprint]  # once for the new version
    runner(Job("agent-0124", sha(raw), "claude-sonnet", "agent-v1"), lambda: None,
           fetch_input=lambda dest: dest.write_bytes(raw))  # fmt: skip
    assert len(seen) == 2  # and not again for the same one


def test_a_profile_never_advertised_is_still_permanent(env):  # noqa: F811
    repo, base = make_repo(env)
    path = write_profiles(env / "profiles.json", repo, env)
    runner = make_agent(ProfileSource(path), pr_lookup=lambda wt, branch: PR, worker_name="laptop")
    raw = brief_bytes(base).replace(b'"demo"', b'"nope"')
    with pytest.raises(JobFailed, match="lacks") as ei:
        runner(Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1"), lambda: None,
               fetch_input=lambda dest: dest.write_bytes(raw))  # fmt: skip
    assert ei.value.retryable is False


def test_log_job_names_the_version_and_warns_while_stale(tmp_path, counted, caplog):
    path, src = source(tmp_path)
    with caplog.at_level(logging.INFO):
        src.log_job("agent-1")
    assert src.fingerprint in caplog.text and "agent-1" in caplog.text
    assert warnings_of(caplog) == []
    path.write_text("{not json", encoding="utf-8")
    os.utime(path, ns=(1, 10**9))
    src.current()
    caplog.clear()
    with caplog.at_level(logging.INFO):
        for job in ("agent-2", "agent-3"):
            src.current()
            src.log_job(job)
    stale = [w for w in warnings_of(caplog) if "running stale profile version" in w]
    assert len(stale) == 2 and src.fingerprint in stale[0] and "cannot read" in stale[0]
    assert "changed at" in stale[0]


def test_a_good_edit_clears_the_stale_warning(tmp_path, counted, caplog):
    path, src = source(tmp_path)
    good = doc_of(path)
    path.write_text("{not json", encoding="utf-8")
    os.utime(path, ns=(1, 10**9))
    src.current()
    rewrite(path, good, bump=5)
    src.current()
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        src.log_job("agent-4")
    assert warnings_of(caplog) == []


def test_a_file_that_changes_during_the_read_is_read_again_next_time(
    tmp_path, counted, monkeypatch
):
    path, src = source(tmp_path)
    d = doc_of(path)
    d["profiles"]["demo"]["time_limit_minutes"] = 9
    rewrite(path, d)
    real, calls = src._stat, []

    def racing():
        calls.append(1)
        st = real()
        return (
            st if len(calls) != 2 else (st[0] + 1, st[1])
        )  # the 2nd stat (after the read) differs

    monkeypatch.setattr(src, "_stat", racing)
    assert src.current()["demo"].time_limit_minutes == 5  # not trusted yet
    monkeypatch.setattr(src, "_stat", real)
    assert src.current()["demo"].time_limit_minutes == 9
