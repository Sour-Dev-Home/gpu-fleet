import json
from pathlib import Path

import pytest
from fleet_review import pass2rules

GOLDEN = Path(__file__).parent / "golden" / "pass2v2"
VALIDATE = sorted(GOLDEN.glob("validate-v2-*.json"))
SKELETON = sorted(GOLDEN.glob("skeleton-*.json"))
BIBLE = sorted(GOLDEN.glob("bible-*.json"))


def cfg(case):
    return {**pass2rules.defaults(), **case["config"]}


def test_the_golden_files_are_there():
    assert (len(VALIDATE), len(SKELETON), len(BIBLE)) == (22, 13, 5)


@pytest.mark.parametrize("path", VALIDATE, ids=lambda p: p.stem)
def test_validate_answer_matches_the_golden_file(path):
    c = json.loads(path.read_text(encoding="utf-8"))
    got = pass2rules.validate_answer(
        c["answer"], c["kind"], c["skeleton"], pass2rules.Checks(**c["checks"]), cfg(c)
    )
    assert sorted((p["path"], p["code"]) for p in got) == sorted(
        (e["path"], e["code"]) for e in c["expect"]
    )


GUARD = json.loads((GOLDEN / "guard-scaffolding.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", GUARD, ids=lambda c: c["name"])
def test_scaffold_hits_matches_the_shared_guard_cases(case):
    assert pass2rules.scaffold_hits(case["text"], [], case["marks"]) == sorted(case["codes"])


@pytest.mark.parametrize("path", SKELETON, ids=lambda p: p.stem)
def test_build_skeleton_matches_the_golden_file(path):
    c = json.loads(path.read_text(encoding="utf-8"))
    boxes = {k: tuple(v) for k, v in c["boxes"].items()} if c["boxes"] else None
    got = pass2rules.build_skeleton(
        c["kind"],
        c["scene"]["start"],
        c["scene"]["end"],
        c["lines"],
        c["unplaced"],
        c["shots"],
        cfg(c),
        c["cps"],
        choices=frozenset(c["choices"]),
        boxes=boxes,
    )
    assert got["entries"] == c["expect"]["entries"]
    assert sorted({f["flag"] for f in got["flags"]}) == c["expect"]["flags"]


@pytest.mark.parametrize("path", BIBLE, ids=lambda p: p.stem)
def test_bible_problems_match_the_golden_file(path):
    c = json.loads(path.read_text(encoding="utf-8"))
    got = pass2rules.bible_problems(c["entities"], c["guarded"], c["script"], c["literals"], cfg(c))
    assert sorted((p["path"], p["code"]) for p in got) == sorted(
        (e["path"], e["code"]) for e in c["expect"]
    )


def test_the_scaffolding_list_is_parsed_for_the_room():
    assert pass2rules.SCAFFOLDING_RAW["patterns"]
    assert pass2rules.SCAFFOLDING_RAW["allowed_tokens"] == ["<HERO_NAME>"]
    assert pass2rules.caps_of("box", {"box_brief_cap": "5", "box_full_cap": 9}) == (5, 9)
