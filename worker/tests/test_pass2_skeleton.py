import json
from pathlib import Path

import pytest
from fleet_worker.pass2 import config, rules, skeleton

GOLDEN = sorted(
    (Path(__file__).parents[2] / "review" / "tests" / "golden" / "pass2v2").glob("skeleton-*.json")
)


def test_the_golden_files_are_there():
    assert len(GOLDEN) == 13


@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_build_skeleton_matches_the_golden_file(path):
    c = json.loads(path.read_text(encoding="utf-8"))
    boxes = {k: tuple(v) for k, v in c["boxes"].items()} if c["boxes"] else None
    got = skeleton.build_skeleton(
        c["kind"],
        c["scene"]["start"],
        c["scene"]["end"],
        c["lines"],
        c["unplaced"],
        c["shots"],
        {**config.defaults(), **c["config"]},
        c["cps"],
        choices=frozenset(c["choices"]),
        boxes=boxes,
    )
    assert got["entries"] == c["expect"]["entries"]
    assert sorted({f["flag"] for f in got["flags"]}) == c["expect"]["flags"]
    assert got["firstLineAt"] == c["expect"]["firstLineAt"]
    rules.check_skeleton(c["kind"], got["entries"])  # the skeleton obeys section 5 (rule 6.8)


def test_a_scene_with_no_lines_is_one_opening_stretch():
    got = skeleton.build_skeleton(
        "movie", 0.0, 30.0, [], [], [{"shot": 1, "start": 0.0}], config.defaults(), 15.0
    )
    assert [e["type"] for e in got["entries"]] == ["card", "silent", "recap"]
    cue = got["entries"][1]
    assert (cue["shot_at"], cue["at"], cue["silence_after"]) == (0.0, 0.0, 30.0)
    assert got["firstLineAt"] is None


def test_silent_reasons_name_keys_never_text():
    c = json.loads(
        GOLDEN[[p.stem for p in GOLDEN].index("skeleton-evt-long-stretch")].read_text(
            encoding="utf-8"
        )
    )
    got = skeleton.build_skeleton(
        c["kind"], 0.0, 15.0, c["lines"], [], c["shots"], config.defaults(), 15.0
    )
    (flag,) = [f for f in got["flags"] if f["flag"] == "silent-unsure"]
    assert flag["reasons"] == [
        (
            "silent:1, silent:2, silent:3 follow line demo_002:3: the gap may include the "
            "recorder's wait at the open box (no boxes.json)"
        )
    ]


def test_silent_runs_join_a_short_first_run_to_the_next():
    starts = {1: 0.0, 2: 1.0, 3: 5.0}
    assert skeleton.silent_runs([1, 2, 3], starts, 0.0, 9.0, 2.0, running=True) == [
        {"shots": [1, 2], "from": 0.0, "to": 5.0},
        {"shots": [3], "from": 5.0, "to": 9.0},
    ]
