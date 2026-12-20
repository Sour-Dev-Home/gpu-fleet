import json

import pytest
from agent_fixtures import make_repo, write_profiles
from fleet_worker import cli

ENV = {
    "FLEET_BROKER_URL": "http://127.0.0.1:8000",
    "FLEET_WORKER_TOKEN": "t" * 40,
    "FLEET_RUNNER": "agent",
}
# build() makes FLEET_RESULTS_DIR (default ./results); every test that builds passes one under tmp_path


def test_auto_never_offers_the_agent_runner():
    assert "agent" in cli.RUNNERS and "agent" not in cli.runner_names("auto")


def test_the_agent_runner_needs_a_profile_file():
    with pytest.raises(SystemExit, match="FLEET_AGENT_PROFILES"):
        cli.build_runner(cli.Config(ENV))


def test_a_bad_profile_file_stops_the_worker(tmp_path):
    (tmp_path / "p.json").write_text(json.dumps({"profiles": {}}), encoding="utf-8")
    with pytest.raises(SystemExit, match="profiles"):
        cli.build_runner(cli.Config(ENV | {"FLEET_AGENT_PROFILES": str(tmp_path / "p.json")}))


def test_an_agent_worker_reports_its_holds_and_has_a_tailnet_store(tmp_path):
    repo, _ = make_repo(tmp_path)
    profiles = write_profiles(tmp_path / "p.json", repo, tmp_path)
    env = ENV | {"FLEET_AGENT_PROFILES": str(profiles), "FLEET_AGENT_SUBMITTER": "desktop",
                 "FLEET_RESULTS_DIR": str(tmp_path / "results")}  # fmt: skip
    worker, clients = cli.build(cli.Config(env))
    with clients:
        assert worker.broker.holds == ["profile:demo"]
        assert worker.tailnet_store is not None


def test_an_agent_worker_removes_worktrees_whose_pr_is_merged_at_start(tmp_path, monkeypatch):
    from agent_fixtures import GIT_ENV
    from fleet_worker.agent import github, worktree

    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    repo, base = make_repo(tmp_path)
    profiles = write_profiles(tmp_path / "p.json", repo, tmp_path)
    path, _ = worktree.add(repo, tmp_path / "wt", "agent-m", base, None)
    reg = worktree.Registry(tmp_path / "wt" / "registry.json")
    reg.add("agent-m", path=str(path), repo=str(repo), pr=4)
    monkeypatch.setattr(github, "gh_pr_state", lambda p, n: "MERGED")
    cli.build_runner(cli.Config(ENV | {"FLEET_AGENT_PROFILES": str(profiles)}))
    assert not path.exists() and reg.items() == []


def test_a_broken_registry_does_not_stop_an_agent_worker(tmp_path):
    repo, _ = make_repo(tmp_path)
    profiles = write_profiles(tmp_path / "p.json", repo, tmp_path)
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / "registry.json").write_text("{not json", encoding="utf-8")
    runner = cli.build_runner(cli.Config(ENV | {"FLEET_AGENT_PROFILES": str(profiles)}))
    assert runner.holds == frozenset({"profile:demo"})


def test_a_startup_preflight_failure_warns_but_the_worker_still_builds(tmp_path, caplog):
    repo, _ = make_repo(tmp_path)
    profiles = write_profiles(
        tmp_path / "p.json", repo, tmp_path, preflight=[["no-such-tool-0b1c", "--version"]]
    )
    env = ENV | {"FLEET_AGENT_PROFILES": str(profiles), "FLEET_AGENT_SUBMITTER": "desktop",
                 "FLEET_RESULTS_DIR": str(tmp_path / "r")}  # fmt: skip
    with caplog.at_level("WARNING"):
        worker, clients = cli.build(
            cli.Config(env)
        )  # build() is what main() calls before the first lease
    with clients:
        assert worker.broker.holds == ["profile:demo"]
    assert any("preflight failed at start" in r.getMessage() for r in caplog.records)


def test_the_cli_runner_sees_a_profile_edit_on_the_next_job(tmp_path, monkeypatch):
    """cli._agent must hand make_agent the ProfileSource, not a one-off dict (ADR 0121)."""
    import os

    from agent_fixtures import GIT_ENV, brief_bytes, sha
    from fleet_worker.loop import JobFailed
    from fleet_worker.protocol import Job

    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    repo, base = make_repo(tmp_path)
    path = write_profiles(tmp_path / "p.json", repo, tmp_path)
    runner = cli.build_runner(cli.Config(ENV | {"FLEET_AGENT_PROFILES": str(path)}))
    doc = json.loads(path.read_text(encoding="utf-8"))
    before = path.stat().st_mtime_ns
    path.write_text(
        json.dumps({"profiles": {"renamed": doc["profiles"]["demo"]}}), encoding="utf-8"
    )
    os.utime(path, ns=(before + 10**9, before + 10**9))
    raw = brief_bytes(base)
    with pytest.raises(JobFailed, match="changed"):  # only a reloading runner knows "demo" is gone
        runner(Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1"), lambda: None,
               fetch_input=lambda dest: dest.write_bytes(raw))  # fmt: skip
