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
    reg.put("agent-m", path=str(path), repo=str(repo), pr=4)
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
