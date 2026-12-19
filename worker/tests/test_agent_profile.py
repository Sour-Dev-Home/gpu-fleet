import json
import sys
from pathlib import Path

import pytest
from agent_fixtures import write_profiles
from fleet_worker.agent.profile import BadProfiles, load_profiles


def test_a_profile_file_loads(tmp_path):
    p = load_profiles(write_profiles(tmp_path / "p.json", tmp_path / "repo", tmp_path))["demo"]
    assert p.repo == tmp_path / "repo" and p.worktrees == tmp_path / "wt"
    assert p.claude[0] == sys.executable and p.hooks_path == "githooks"
    assert p.time_limit_minutes == 5 and p.usage_pause_minutes == 60 and p.hold == "profile:demo"


@pytest.mark.parametrize(
    "doc, match",
    [
        ({}, "profiles"),
        ({"profiles": {"Bad Name": {}}}, "profile name"),
        ({"profiles": {"demo": {"repo": "r", "worktrees": "w"}}}, "missing"),
        ({"profiles": {"demo": {"repo": "r", "worktrees": "w", "claude_config_dir": "c", "colour": 1}}}, "unknown"),
        ({"profiles": {"demo": {"repo": "r", "worktrees": "w", "claude_config_dir": "c", "claude": []}}}, "claude"),
        ({"profiles": {"demo": {"repo": "r", "worktrees": "w", "claude_config_dir": "c", "time_limit_minutes": 0}}},
         "time_limit_minutes"),
    ],
)  # fmt: skip
def test_a_bad_profile_file_is_refused(tmp_path, doc, match):
    path = tmp_path / "p.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(BadProfiles, match=match):
        load_profiles(path)


def test_an_unreadable_profile_file_is_refused(tmp_path):
    with pytest.raises(BadProfiles, match="cannot read"):
        load_profiles(Path(tmp_path / "missing.json"))


def test_the_runbook_example_profile_loads(tmp_path):
    """The profile file shown in docs/runbook.md (Agent jobs on the laptop) must be one load_profiles accepts."""
    import re

    runbook = (Path(__file__).resolve().parents[2] / "docs" / "runbook.md").read_text(
        encoding="utf-8"
    )
    section = runbook.split("## Agent jobs on the laptop (ADR 0117)", 1)[1].split("\n## ", 1)[0]
    block = re.search(r"```json\n(.*?)```", section, re.DOTALL)
    assert block, "the runbook section lost its example profile"
    path = tmp_path / "profiles.json"
    path.write_text(block.group(1), encoding="utf-8")
    profiles = load_profiles(path)
    p = profiles["metaphor"]
    assert p.usage_max_wait_minutes == 360
    assert [b.name for b in p.builds] == ["game", "ghidra"]


def test_preflight_is_a_list_of_argv_lists_and_defaults_to_none(tmp_path):
    path = write_profiles(tmp_path / "p.json", tmp_path / "repo", tmp_path)
    assert load_profiles(path)["demo"].preflight == ()
    path = write_profiles(
        tmp_path / "p.json",
        tmp_path / "repo",
        tmp_path,
        preflight=[["dotnet", "--version"], ["git", "status"]],
    )
    assert load_profiles(path)["demo"].preflight == (("dotnet", "--version"), ("git", "status"))


@pytest.mark.parametrize("bad", ["dotnet --version", [["dotnet", 1]], [[]], ["dotnet"], 5])
def test_a_malformed_preflight_is_refused(tmp_path, bad):
    path = write_profiles(tmp_path / "p.json", tmp_path / "repo", tmp_path, preflight=bad)
    with pytest.raises(BadProfiles, match="preflight"):
        load_profiles(path)
