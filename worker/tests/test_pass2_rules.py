import json
from pathlib import Path

import pytest
from fleet_worker.pass2 import config, rules

GOLDEN = Path(__file__).parents[2] / "review" / "tests" / "golden"
V2 = sorted((GOLDEN / "pass2v2").glob("validate-v2-*.json"))
V1_JOIN = sorted((GOLDEN / "pass2").glob("join-*.json"))


def cfg_of(case: dict) -> dict:
    return {**config.defaults(), **case["config"]}


def test_the_golden_files_are_there():
    # 19 from the brief plus event-id-three-parts (ruling P9), six-words and prose-passes-the-guard (review round)
    assert len(V2) == 23 and len(V1_JOIN) == 7


@pytest.mark.parametrize("path", V2, ids=lambda p: p.stem)
def test_validate_answer_matches_the_golden_file(path):
    case = json.loads(path.read_text(encoding="utf-8"))
    got = rules.validate_answer(
        case["answer"], case["kind"], case["skeleton"], rules.Checks(**case["checks"]), cfg_of(case)
    )
    assert sorted((p["path"], p["code"]) for p in got) == sorted(
        (e["path"], e["code"]) for e in case["expect"]
    )


def test_a_name_problem_names_the_names_so_the_repair_can_drop_them():
    # ch1-s001 window 1 (2026-12-09): "names someone" left the model guessing which name to drop
    case = json.loads(
        (GOLDEN / "pass2v2" / "validate-v2-name-before-reveal.json").read_text("utf-8")
    )
    case["answer"]["entries"][0]["brief"] = "Ilse and Bram wait; Ilse sits."
    got = rules.validate_answer(
        case["answer"], case["kind"], case["skeleton"], rules.Checks(**case["checks"]), cfg_of(case)
    )
    assert [p["message"] for p in got if p["code"] == "name"] == [
        "orientation brief names Bram, Ilse, who the game has not shown yet"
    ]


@pytest.mark.parametrize("path", V1_JOIN, ids=lambda p: p.stem)
def test_the_copied_v1_join_still_matches_its_golden_file(path):
    case = json.loads(path.read_text(encoding="utf-8"))
    got = rules.join(
        case["kind"],
        case["scene"]["start"],
        case["scene"]["end"],
        case["lines"],
        case["shots"],
        cfg_of(case),
    )
    assert got["summary"]["shots"] == case["expect"]["summary"]
    assert [rules.key_of(g["event"], g["order"]) for g in got["lines"]] == [
        g["key"] for g in case["expect"]["groups"]
    ]
    assert sorted({f["flag"] for f in got["flags"]}) == sorted(case["expect"]["flags"])


def base() -> dict:
    return json.loads((GOLDEN / "pass2v2" / "validate-v2-valid.json").read_text(encoding="utf-8"))


def test_a_draft_may_hold_empty_text_and_unset_importance_and_a_final_answer_may_not():
    case = base()
    case["answer"]["entries"][1] = {
        "id": "box:demo_002:3",
        "brief": "",
        "full": "",
        "importance": None,
    }
    args = (case["kind"], case["skeleton"], rules.Checks(**case["checks"]), cfg_of(case))
    assert rules.validate_answer(case["answer"], *args, draft=True) == []
    codes = {p["code"] for p in rules.validate_answer(case["answer"], *args)}
    assert codes == {"empty", "importance"}


def test_a_movie_skeleton_with_an_orientation_is_a_code_error():
    skeleton = [
        {"id": "orientation", "seq": 1, "type": "orientation", "shots": []},
        {"id": "card", "seq": 2, "type": "card", "shots": []},
        {"id": "recap", "seq": 3, "type": "recap", "shots": []},
    ]
    with pytest.raises(rules.SkeletonError, match="cannot hold orientation"):
        rules.check_skeleton("movie", skeleton)


def test_an_evt_skeleton_needs_exactly_one_orientation_and_seq_in_order():
    with pytest.raises(rules.SkeletonError, match="exactly one orientation"):
        rules.check_skeleton("evt", [{"id": "box:e:1", "seq": 1, "type": "box", "shots": []}])
    with pytest.raises(rules.SkeletonError, match="seq"):
        rules.check_skeleton(
            "evt", [{"id": "orientation", "seq": 2, "type": "orientation", "shots": []}]
        )


@pytest.mark.parametrize(
    "entry, expected",
    [
        ({"type": "orientation"}, (3, True)),
        ({"type": "card"}, (3, True)),
        ({"type": "box", "order": 5}, (5, False)),
        ({"type": "choice", "order": 6}, (6, False)),
        ({"type": "silent", "after": "demo_002:4"}, (4, False)),
        ({"type": "silent", "after": None}, (3, True)),
        ({"type": "recap"}, (9, False)),
    ],
)
def test_anchor_of_follows_rule_7(entry, expected):
    assert rules.anchor_of(entry, 3, 9) == expected


def test_shown_by_counts_earlier_scenes_and_this_scene_up_to_the_anchor():
    names = [
        {
            "speaker": "Ilse",
            "box": "???",
            "forms": ["Ilse's"],
            "shown_from": {"scene": "s2", "order": 4},
        },
        {"speaker": "Bram", "box": "Bram", "forms": [], "shown_from": {"scene": "s1", "order": 9}},
    ]
    assert rules.shown_by(names, ["s1", "s2"], "s2", 4, strict=True) == ["Bram"]
    assert rules.shown_by(names, ["s1", "s2"], "s2", 4, strict=False) == ["Bram", "Ilse", "Ilse's"]
    assert rules.shown_by(None, ["s1", "s2"], "s2", 4, strict=False) == []


def test_the_hero_fallback_is_data_in_the_scaffolding_file():
    assert rules.TOKEN_FALLBACKS == {"<HERO_NAME>": "the protagonist"}


def test_the_scaffolding_list_is_identical_in_both_packages():
    room = Path(__file__).parents[2] / "review" / "src" / "fleet_review" / "scaffolding.json"
    if not room.is_file():
        pytest.skip("the review package is not beside the worker")
    mine = Path(rules.__file__).with_name("scaffolding.json")
    assert room.read_bytes() == mine.read_bytes()


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        ("<HERO_NAME> and <HERO_NAME>'s sword.", []),
        ("<hero_name> waits.", ["bracket"]),
        ("<HERO_NAME > waits.", ["bracket"]),
        ("{HERO_NAME} waits.", ["bracket"]),
        ("<HERO_NAME> sees <b>x</b>.", ["bracket"]),
    ],
)
def test_only_the_exact_hero_token_passes_the_bracket_rule(text, codes):
    assert rules.scaffold_hits(text, [], []) == codes


def test_a_role_is_not_guarded_but_a_name_is():
    at = {"scene": "d1-s001", "order": 0}
    names = [
        {"speaker": "Ilse", "box": "???", "forms": [], "shown_from": None},
        {"speaker": "Ferryman", "box": "Ferryman", "forms": [], "shown_from": at},
    ]
    got = rules.guarded_names(["Ilse", "Ferryman"], names, roles=["Ferryman"])
    assert got == ["Ilse"]


def test_a_role_with_no_shown_from_stays_guarded():
    names = [{"speaker": "Ferryman", "box": "Ferryman", "forms": [], "shown_from": None}]
    assert rules.guarded_names(["Ferryman"], names, roles=["Ferryman"]) == ["Ferryman"]
    assert rules.guarded_names(["Ferryman"], [], roles=["Ferryman"]) == [
        "Ferryman"
    ]  # not a speaker: unknown


def test_a_role_unguards_only_its_own_speaker_exactly():
    at = {"scene": "d1-s001", "order": 0}
    names = [
        {"speaker": "Ferryman", "box": "Ferryman", "forms": [], "shown_from": at},
        {
            "speaker": "Ilse",
            "box": "???",
            "forms": ["ferryman", "the Ferryman"],
            "shown_from": None,
        },
    ]
    got = rules.guarded_names(["FERRYMAN", "Ferryman"], names, roles=["Ferryman"])
    assert got == [
        "FERRYMAN",
        "ferryman",
        "Ilse",
        "the Ferryman",
    ]  # another speaker's forms and a table spelling stay
    assert (
        rules.guarded_names([" Ferryman "], names[:1], roles=["Ferryman"]) == []
    )  # the guard strips table names


def test_a_role_in_another_case_names_no_speaker():
    at = {"scene": "d1-s001", "order": 0}
    names = [{"speaker": "Ferryman", "box": "Ferryman", "forms": [], "shown_from": at}]
    assert rules.guarded_names(["Ferryman"], names, roles=["ferryman"]) == ["Ferryman"]


def test_a_role_whose_form_is_its_own_name_is_not_guarded():
    # ch1's "Mysterious Voice": its form is its own name, which the role frees (ADR 0099 amendment, 2026-12-09)
    at = {"scene": "d1-s001", "order": 0}
    voice = {
        "speaker": "Mysterious Voice",
        "box": "Mysterious Voice",
        "forms": ["Mysterious Voice"],
        "shown_from": at,
    }
    got = rules.guarded_names(["Mysterious Voice"], [voice], roles=["Mysterious Voice"])
    assert got == []
    # a non-role speaker sharing the form keeps it guarded
    other = {"speaker": "Ilse", "box": "???", "forms": ["Mysterious Voice"], "shown_from": None}
    got = rules.guarded_names(["Mysterious Voice"], [voice, other], roles=["Mysterious Voice"])
    assert got == ["Ilse", "Mysterious Voice"]


@pytest.fixture
def inp(tmp_path):
    from fleet_worker.pass2 import bundle
    from pass2_fixtures import make_chapter

    make_chapter(tmp_path / "data", tmp_path / "table")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", config.defaults(), 15.0)


def test_partial_skips_only_the_whole_scene_structure_check(inp):
    cfg = config.defaults()
    # a window of an evt scene: no orientation, seq not 1..n
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    answer = {
        "entries": [
            {
                "id": e["id"],
                "brief": "A courier waits.",
                "full": "A courier waits by the tower.",
                "importance": "detail",
            }
            for e in part
        ]
    }
    with pytest.raises(rules.SkeletonError):
        rules.validate_answer(answer, inp.kind, part, inp.checks, cfg)
    assert rules.validate_answer(answer, inp.kind, part, inp.checks, cfg, partial=True) == []


def test_partial_still_refuses_a_repeated_id_or_a_foreign_type(inp):
    cfg = config.defaults()
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    answer = {"entries": []}
    with pytest.raises(rules.SkeletonError, match="repeat"):
        rules.validate_answer(answer, inp.kind, [part[0], part[0]], inp.checks, cfg, partial=True)
    with pytest.raises(rules.SkeletonError, match="cannot hold card"):
        rules.validate_answer(
            answer, inp.kind, [{**part[0], "type": "card"}], inp.checks, cfg, partial=True
        )


def test_partial_still_applies_the_other_rules(inp):
    cfg = config.defaults()
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    answer = {
        "entries": [
            {"id": e["id"], "brief": "x", "full": "y", "importance": "detail"} for e in part
        ]
        + [{"id": "silent:99", "brief": "x", "full": "y", "importance": "detail"}]
    }
    codes = {
        p["code"]
        for p in rules.validate_answer(answer, inp.kind, part, inp.checks, cfg, partial=True)
    }
    assert "extra" in codes


def test_a_fragment_is_hard_names_the_entry_and_the_rule_in_the_repair_note_and_spares_in_engine_scenes():
    from fleet_worker.pass2 import run

    case = json.loads(
        (GOLDEN / "pass2v2" / "validate-v2-movie-fragment.json").read_text(encoding="utf-8")
    )
    args = (case["kind"], case["skeleton"], rules.Checks(**case["checks"]), cfg_of(case))
    got = rules.validate_answer(case["answer"], *args)
    assert "fragment" not in run.SOFT  # soft problems are never repaired
    note = run._note(got, case["answer"], {e["id"] for e in case["skeleton"]}, set(), 6)
    assert "silent:1 fragment: silent:1 brief must be one full sentence" in note
    assert "at least 4 words" in note and "silent:2 fragment" in note and "silent:3" not in note
    evt = base()  # an in-engine scene: a one-word silent brief is not a fragment there
    evt["answer"]["entries"][2]["brief"] = "Gulls."
    got = rules.validate_answer(evt["answer"], evt["kind"], evt["skeleton"], rules.Checks(**evt["checks"]), cfg_of(evt))  # fmt: skip
    assert evt["kind"] == "evt" and not [p for p in got if p["code"] == "fragment"]


def test_a_movie_cue_over_its_gap_is_a_fits_problem_and_only_when_it_is_timed_and_a_movie():
    # ADR 0114 (amended): "Gulls wheel over the masts!" is 27 characters; fits_chars is how many fit its gap
    case = json.loads(
        (GOLDEN / "pass2v2" / "validate-v2-movie-fragment.json").read_text(encoding="utf-8")
    )
    checks, cfg = rules.Checks(**case["checks"]), cfg_of(case)

    def fits(kind, fits_chars):
        sk = [
            {**e, "fits_chars": fits_chars} if e["id"] == "silent:3" else e
            for e in case["skeleton"]
        ]
        if (
            kind != "movie"
        ):  # the same cues in an in-engine scene: an orientation instead of card and recap
            sk = [{**sk[1], "type": "orientation"}, *sk[2:-1]]
            sk = [{**e, "seq": i} for i, e in enumerate(sk, 1)]
        got = rules.validate_answer(case["answer"], kind, sk, checks, cfg)
        return [p for p in got if p["code"] == "fits"]

    over = fits("movie", 26)
    assert [p["message"] for p in over] == ["silent:3 brief is 27 characters; 26 fit its gap"]
    assert not fits("movie", 27)  # exactly at the gap fits
    assert not fits("movie", None)  # an untimed cue has no gap to overrun
    assert not fits("evt", 26)  # in-engine scenes never carry cues
