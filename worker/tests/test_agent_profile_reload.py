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
    real, calls = profile_mod.load_profiles, []

    def counting(path):
        calls.append(path)
        return real(path)

    monkeypatch.setattr(profile_mod, "load_profiles", counting)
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
    runner = make_agent(ProfileSource(path), pr_lookup=lambda wt: PR, worker_name="laptop")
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
    with pytest.raises(JobFailed, match="lacks"):
        runner(
            Job("agent-0124", sha(raw), "claude-sonnet", "agent-v1"),
            lambda: None,
            fetch_input=lambda dest: dest.write_bytes(raw),
        )
