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
