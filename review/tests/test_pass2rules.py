"""Pass 2's code-side rules (ADR 0053, 0055), pinned to the golden files pass 2 will share.

The golden files (review/tests/golden/pass2/) are in pass 2's shapes and pin what both copies must agree on: the
join's groups and flag kinds, the validation's paths and codes. The room's own words (flag reasons, messages) and its
room-only rules (empty hand-draft texts, no script table) are pinned by the unit tests further down."""

import json
import re
from pathlib import Path

import pytest
from fleet_review import pass2rules

GOLDEN = Path(__file__).parent / "golden" / "pass2"
JOIN = sorted(GOLDEN.glob("join-*.json"))
VALIDATE = sorted(GOLDEN.glob("validate-*.json"))


def case_of(path: Path) -> tuple[dict, dict]:
    """A golden case and the config it runs with: the defaults with the case's keys laid over them."""
    case = json.loads(path.read_text(encoding="utf-8"))
    over = pass2rules.check_config(case["config"], path.name, partial=True)
    return case, {**pass2rules.defaults(), **over}


def test_the_golden_files_are_there():
    assert len(JOIN) == 7 and len(VALIDATE) == 19


@pytest.mark.parametrize("path", JOIN, ids=lambda p: p.stem)
def test_join_matches_the_golden_file(path):
    case, cfg = case_of(path)
    got = pass2rules.join(
        case["kind"],
        case["scene"]["start"],
        case["scene"]["end"],
        case["lines"],
        case["shots"],
        cfg,
    )
    want = case["expect"]
    assert pass2rules.expect_of(got) == {**want, "flags": sorted(want["flags"])}


@pytest.mark.parametrize("path", VALIDATE, ids=lambda p: p.stem)
def test_validation_matches_the_golden_file(path):
    case, cfg = case_of(path)
    got = pass2rules.validate(
        case["doc"], case["groups"], case["shown"], case["guarded"], case["script"], cfg
    )
    assert sorted((p["path"], p["code"]) for p in got) == sorted(
        (x["path"], x["code"]) for x in case["expect"]
    )


def test_config_defaults_are_the_spec_values():
    assert pass2rules.defaults() == {
        "bible_candidates": 12,
        "snap_t": 1.0,
        "summary_brief_cap": 120,
        "summary_full_cap": 400,
        "line_brief_cap": 120,
        "line_full_cap": 200,
        "gap_margin": 0.5,
        "fallback_cps": 15.0,
        "low_score": 0.6,
        "near_boundary": 0.25,
        "script_run_words": 6,
        "summary_before_line1": False,
        # the v2 keys (ADR 0067), same values as the worker's copy; the room reads them from Task 6 on
        "orientation_brief_cap": 160,
        "orientation_full_cap": 400,
        "box_brief_cap": 120,
        "box_full_cap": 260,
        "silent_brief_cap": 100,
        "silent_full_cap": 200,
        "choice_brief_cap": 120,
        "choice_full_cap": 200,
        "card_brief_cap": 150,
        "card_full_cap": 400,
        "recap_brief_cap": 200,
        "recap_full_cap": 600,
        "silent_min": 6.0,
        "silent_shot_min": 2.0,
        "cue_min_chars": 25,
        "bible_label_cap": 40,
        "bible_full_cap": 200,
    }
    assert tuple(pass2rules.defaults()) == pass2rules.CONFIG_KEYS


def test_check_config_refuses_unknown_keys_and_wants_every_key_in_the_package_file():
    with pytest.raises(ValueError, match="unknown keys: T"):
        pass2rules.check_config({"T": 1.0}, "x.json", partial=True)
    whole = pass2rules.defaults()
    del whole["gap_margin"]
    with pytest.raises(ValueError, match="missing keys: gap_margin"):
        pass2rules.check_config(whole, "x.json", partial=False)
    assert pass2rules.check_config({"snap_t": 2}, "x.json", partial=True) == {"snap_t": 2}


@pytest.mark.parametrize(
    "doc",
    [[], {"snap_t": True}, {"snap_t": "1"}, {"low_score": -1}, {"summary_before_line1": 1}],
)
def test_check_config_refuses_a_wrong_type(doc):
    with pytest.raises(ValueError):
        pass2rules.check_config(doc, "x.json", partial=True)


def test_low_score_is_the_segmenters_good_threshold():
    align = Path(__file__).parents[2] / "segmenter" / "src" / "fleet_segment" / "align.py"
    good = re.search(r"^GOOD = ([\d.]+)", align.read_text(encoding="utf-8"), re.MULTILINE).group(1)
    assert pass2rules.defaults()["low_score"] == float(good)


def test_merge_shots_takes_each_shots_first_piece():
    rows = [
        {"shot": "002", "piece": "2", "start": "49.000"},
        {"shot": "001", "piece": "1", "start": "10.000"},
        {"shot": "002", "piece": "1", "start": "20.000"},
    ]
    assert pass2rules.merge_shots(rows) == [{"shot": 1, "start": 10.0}, {"shot": 2, "start": 20.0}]


def test_overflows_counts_characters_against_the_gap_less_its_margin():
    assert not pass2rules.overflows("x" * 15, 1.5, 15.0, 0.5)  # 1.0 s in 1.0 s
    assert pass2rules.overflows("x" * 16, 1.5, 15.0, 0.5)
    assert not pass2rules.overflows(
        "😀" * 15, 1.5, 15.0, 0.5
    )  # characters, not bytes or UTF-16 units


def test_gap_flags_name_the_entry_and_the_numbers():
    lines = [
        {"event": "e", "order": 1, "brief": "x" * 30, "gap": 1.3},
        {"event": "e", "order": 2, "brief": "short", "gap": 2.0},
        {"event": "e", "order": 3, "brief": "", "gap": 0.0},
        {"event": "e", "order": 4, "brief": "no gap: an in-engine entry"},
    ]
    assert pass2rules.gap_flags(lines, 15.0, 0.5) == [
        {
            "flag": "gap-overflow",
            "reasons": ["line e:1: the brief needs 2.0 s; the gap is 1.3 s less a 0.5 s margin"],
        }
    ]


@pytest.mark.parametrize(
    "rate, want",
    [
        (None, 15.0),
        ({"chars_per_s": 13.5}, 13.5),
        ({"chars_per_s": 0}, 15.0),
        ({"chars_per_s": True}, 15.0),
        ({"chars_per_s": "fast"}, 15.0),
        ({"chars_per_s": float("nan")}, 15.0),
    ],
)
def test_speech_cps_falls_back_to_the_provisional_rate(rate, want):
    assert pass2rules.speech_cps(rate, pass2rules.defaults()) == want


EVT = [
    {"event": "demo_002", "order": 3, "t": 14.0, "end": 17.5, "score": 0.88, "label": "ilse", "occurrence": 1},
    {"event": "demo_002", "order": 4, "t": 21.0, "end": 24.0, "score": 0.47, "label": "bram", "occurrence": 1},
    {"event": "demo_002", "order": 5, "t": 28.0, "end": 31.5, "score": 0.93, "label": "ilse", "occurrence": 2},
]  # fmt: skip
EVT_SHOTS = [{"shot": 1, "start": 12.0}, {"shot": 2, "start": 18.0}, {"shot": 3, "start": 26.5}]


@pytest.mark.parametrize(
    "snap_t, reasons",
    [
        (1.0, ["line demo_002:4 scores 0.47, under 0.6"]),
        (2.0, ["shot 1 starts 0.00 s from line demo_002:3's boundary"]),
    ],
)
def test_join_low_reasons_name_the_line_and_the_numbers(snap_t, reasons):
    cfg = {**pass2rules.defaults(), "snap_t": snap_t}
    got = pass2rules.join("evt", 12.0, 34.0, EVT, EVT_SHOTS, cfg)
    assert got["flags"] == [{"flag": "join-low", "reasons": reasons}]


def test_a_line_out_of_time_order_is_flagged_with_its_reason():
    lines = [
        {"event": "e", "order": 1, "t": 20.0, "end": 21.0, "score": 0.9, "label": None},
        {"event": "e", "order": 2, "t": 10.0, "end": 11.0, "score": 0.9, "label": None},
        {"event": "e", "order": 3, "t": 30.0, "end": 31.0, "score": 0.9, "label": None},
    ]
    got = pass2rules.join(
        "evt", 9.0, 40.0, lines, [{"shot": 1, "start": 9.5}], pass2rules.defaults()
    )
    assert got["flags"] == [
        {
            "flag": "join-low",
            "reasons": [
                (
                    "line e:2 is out of time order: it is heard before line e:1, "
                    "which comes earlier in the table"
                )
            ],
        }
    ]
    # shots are still assigned by time, groups kept in table order
    assert [(g["order"], g["shots"]) for g in got["lines"]] == [(2, [1])]


def test_lines_in_time_order_raise_no_order_flag():
    got = pass2rules.join("evt", 12.0, 34.0, EVT, EVT_SHOTS, pass2rules.defaults())
    assert not any("out of time order" in r for f in got["flags"] for r in f["reasons"])


def test_join_copies_occurrence_and_never_counts_it():
    lines = [dict(x, occurrence=7) for x in EVT]
    got = pass2rules.join("evt", 12.0, 34.0, lines, EVT_SHOTS, pass2rules.defaults())
    assert [(g["order"], g["label"], g["occurrence"]) for g in got["lines"]] == [
        (3, "ilse", 7),
        (4, "bram", 7),
    ]


def test_occurrences_count_earlier_played_lines_of_the_event_with_the_label():
    lines = [
        {"event": "e1", "order": 5, "label": "tam"},
        {"event": "e1", "order": 1, "label": "tam"},
        {"event": "e1", "order": 3, "label": "wren"},
        {"event": "e2", "order": 1, "label": "tam"},
        {"event": "e1", "order": 7, "label": None},
    ]
    got = pass2rules.occurrences(lines)
    # orders 2, 4 and 6 may be tam's too: rows the recording did not play never count
    assert [(x["event"], x["order"], x["occurrence"]) for x in got] == [
        ("e1", 1, 1),
        ("e1", 3, 1),
        ("e1", 5, 2),
        ("e1", 7, None),
        ("e2", 1, 1),
    ]


TEXTS = {
    "summary": {"brief": "A grey yard.", "full": "A grey yard at dusk."},
    "lines": [{"event": "e1", "order": 3, "brief": "A cart.", "full": "A cart rolls in."}],
}


def test_the_rooms_texts_become_pass2s_answer_shape():
    assert pass2rules.texts_problem(TEXTS) is None
    assert pass2rules.as_doc(TEXTS) == {
        "summary": {"brief": "A grey yard.", "full": "A grey yard at dusk."},
        "lines": [{"key": "e1:3", "brief": "A cart.", "full": "A cart rolls in."}],
    }


@pytest.mark.parametrize(
    "texts, sentence",
    [
        ({**TEXTS, "notes": "x"}, "the texts are {summary, lines}"),
        (
            {**TEXTS, "lines": [{**TEXTS["lines"][0], "colour": "red"}]},
            "a line entry is {event, order, brief, full}; unknown: colour",
        ),
        ({**TEXTS, "summary": {"brief": "x"}}, "summary is {brief, full}, both text"),
    ],
)
def test_texts_problem_says_what_shape_the_room_sends(texts, sentence):
    assert pass2rules.texts_problem(texts) == sentence


def test_validate_messages_are_the_rooms_sentences():
    doc = {"summary": {"brief": "x" * 121, "full": "Ilse waits."}, "lines": []}
    got = pass2rules.validate(doc, ["e1:3"], {}, ["Ilse"], [], pass2rules.defaults())
    assert [(p["code"], p["message"]) for p in got] == [
        ("missing", "missing entry: e1:3"),
        ("cap", "summary brief is 121 characters; the cap is 120"),
        ("name", "summary full names Ilse, whom the game has not shown yet"),
    ]


def test_a_name_problem_names_the_names_so_the_repair_can_drop_them():
    # ch1-s001 window 1 (2026-12-09): the worker's mirror; "names someone" left the model guessing which name
    path = Path(__file__).parent / "golden" / "pass2v2" / "validate-v2-name-before-reveal.json"
    case = json.loads(path.read_text("utf-8"))
    case["answer"]["entries"][0]["brief"] = "Ilse and Bram wait; Ilse sits."
    cfg = {**pass2rules.defaults(), **case["config"]}
    got = pass2rules.validate_answer(
        case["answer"], case["kind"], case["skeleton"], pass2rules.Checks(**case["checks"]), cfg
    )
    assert [p["message"] for p in got if p["code"] == "name"] == [
        "orientation brief names Bram, Ilse, who the game has not shown yet"
    ]


def test_a_hand_draft_may_keep_a_text_empty():
    doc = pass2rules.as_doc({**TEXTS, "lines": [{**TEXTS["lines"][0], "full": ""}]})
    cfg = pass2rules.defaults()
    assert pass2rules.validate(doc, ["e1:3"], {}, [], [], cfg, allow_empty=True) == []
    assert [p["path"] for p in pass2rules.validate(doc, ["e1:3"], {}, [], [], cfg)] == [
        "$.lines[0].full"
    ]


def test_without_the_script_table_saving_is_refused_with_the_reason():
    doc = pass2rules.as_doc(TEXTS)
    got = pass2rules.validate(doc, ["e1:3"], {}, [], None, pass2rules.defaults())
    assert got == [{"path": "$", "code": "no-script", "message": pass2rules.NO_SCRIPT}]
    assert pass2rules.NO_SCRIPT == (
        "the script-run check needs the script table: start fleet-review with --table"
    )


def test_words_join_apostrophes_and_keep_unicode_letters_in_their_word():
    text = "The tower's door, Tower’s door, tower‘s door -- naïve!"
    assert pass2rules.words(text) == [
        "the", "towers", "door", "towers", "door", "towers", "door", "naïve",
    ]  # fmt: skip


NAMES = [
    {"speaker": "Ilse", "box": "???", "forms": ["the archivist"],
     "shown_from": {"scene": "d1-s001", "order": 1}},
    {"speaker": "Bram", "box": "Courier", "forms": [], "shown_from": {"scene": "d1-s002", "order": 4}},
    {"speaker": "Wren", "box": "???", "forms": [], "shown_from": None},
]  # fmt: skip
ORDER = ["d1-s001", "d1-s002", "d1-s003"]


def test_shown_names_carry_across_scenes_and_stop_at_the_anchor():
    keys = [("demo_002", 3), ("demo_002", 4)]
    shown = pass2rules.shown_names(NAMES, ORDER, "d1-s002", 3, keys, before_line1=False)
    assert shown == {
        "summary": ["Ilse", "the archivist"],
        "demo_002:3": ["Ilse", "the archivist"],
        "demo_002:4": ["Bram", "Ilse", "the archivist"],
    }


def test_summary_before_line1_leaves_out_a_name_first_shown_on_line_1():
    names = [
        {
            "speaker": "Bram",
            "box": "???",
            "forms": [],
            "shown_from": {"scene": "d1-s002", "order": 3},
        }
    ]
    after = pass2rules.shown_names(names, ORDER, "d1-s002", 3, [], before_line1=False)
    before = pass2rules.shown_names(names, ORDER, "d1-s002", 3, [], before_line1=True)
    assert after["summary"] == ["Bram"] and before["summary"] == []


def test_without_a_names_file_nobody_is_shown():
    keys = [("demo_002", 3)]
    assert pass2rules.shown_names(None, ORDER, "d1-s002", 3, keys, before_line1=False) == {}


def test_guarded_names_join_the_table_and_the_names_file():
    got = pass2rules.guarded_names(["Ilse", "Ilse", " ", "Bram"], NAMES)
    assert got == ["Bram", "Ilse", "the archivist", "Wren"]


def test_a_role_is_not_guarded_but_a_name_is():
    got = pass2rules.guarded_names(["Ilse", "Bram"], NAMES, roles=["Bram"])
    assert "Bram" not in got and "Ilse" in got


def test_read_names_accepts_roles_and_read_roles_reads_them(tmp_path):
    from fleet_review import listen
    from fleet_review.sources import SourceError

    doc = {"chapter": "d1", "speakers": NAMES, "roles": ["Wren"]}
    (tmp_path / "names.json").write_text(json.dumps(doc), "utf-8")
    assert listen.read_names(tmp_path) == NAMES and listen.read_roles(tmp_path) == ["Wren"]
    (tmp_path / "names.json").write_text(json.dumps({**doc, "roles": ["Nobody"]}), "utf-8")
    with pytest.raises(SourceError, match="roles"):  # a role must be one of the speakers
        listen.read_names(tmp_path)


def test_read_roles_is_empty_without_the_key_or_the_file(tmp_path):
    from fleet_review import listen

    assert listen.read_roles(tmp_path) == []
    (tmp_path / "names.json").write_text(json.dumps({"chapter": "d1", "speakers": NAMES}), "utf-8")
    assert listen.read_roles(tmp_path) == []


# One golden file for both packages (they cannot import each other): worker/tests/test_pass2_names_view.py reads the
# same cases through the worker's readers, so the two cannot drift apart (final review M2).
NAMES_VIEW_GOLDEN = Path(__file__).parent / "golden" / "pass2v2" / "names-view-guard.json"
NAMES_VIEW_CASES = json.loads(NAMES_VIEW_GOLDEN.read_text("utf-8"))["cases"]


@pytest.mark.parametrize("case", NAMES_VIEW_CASES, ids=[c["name"] for c in NAMES_VIEW_CASES])
def test_the_review_reader_guards_what_the_golden_file_says(tmp_path, case):
    from fleet_review import listen

    (tmp_path / "names.json").write_text(json.dumps(case["view"]), "utf-8")
    got = pass2rules.guarded_names(
        case["table_speakers"], listen.read_names(tmp_path), listen.read_roles(tmp_path)
    )
    assert got == case["guarded"]


def test_a_role_with_no_shown_from_stays_guarded():
    names = [{"speaker": "Ferryman", "box": "Ferryman", "forms": [], "shown_from": None}]
    assert pass2rules.guarded_names(["Ferryman"], names, roles=["Ferryman"]) == ["Ferryman"]
    assert pass2rules.guarded_names(["Ferryman"], [], roles=["Ferryman"]) == [
        "Ferryman"
    ]  # not a speaker: unknown


def test_a_role_whose_form_is_its_own_name_is_not_guarded():
    # ch1's "Mysterious Voice": its form is its own name, which the role frees (ADR 0099 amendment, 2026-12-09)
    at = {"scene": "d1-s001", "order": 0}
    voice = {
        "speaker": "Mysterious Voice",
        "box": "Mysterious Voice",
        "forms": ["Mysterious Voice"],
        "shown_from": at,
    }
    got = pass2rules.guarded_names(["Mysterious Voice"], [voice], roles=["Mysterious Voice"])
    assert got == []
    # a non-role speaker sharing the form keeps it guarded
    other = {"speaker": "Ilse", "box": "???", "forms": ["Mysterious Voice"], "shown_from": None}
    got = pass2rules.guarded_names(["Mysterious Voice"], [voice, other], roles=["Mysterious Voice"])
    assert got == ["Ilse", "Mysterious Voice"]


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
    got = pass2rules.guarded_names(["FERRYMAN", "Ferryman"], names, roles=["Ferryman"])
    assert got == [
        "FERRYMAN",
        "ferryman",
        "Ilse",
        "the Ferryman",
    ]  # another speaker's forms and a table spelling stay
    assert (
        pass2rules.guarded_names([" Ferryman "], names[:1], roles=["Ferryman"]) == []
    )  # the guard strips table names


@pytest.mark.parametrize("bad", ["Wren", {"Wren": 1}, [1], [["Wren"]], None])
def test_read_names_refuses_bad_roles(tmp_path, bad):
    from fleet_review import listen
    from fleet_review.sources import SourceError

    (tmp_path / "names.json").write_text(
        json.dumps({"chapter": "d1", "speakers": NAMES, "roles": bad}), "utf-8"
    )
    with pytest.raises(SourceError, match="roles"):
        listen.read_names(tmp_path)


def test_a_role_in_another_case_names_no_speaker():
    at = {"scene": "d1-s001", "order": 0}
    names = [{"speaker": "Ferryman", "box": "Ferryman", "forms": [], "shown_from": at}]
    assert pass2rules.guarded_names(["Ferryman"], names, roles=["ferryman"]) == ["Ferryman"]


def _window():
    """A window of an evt scene: two silent entries, no orientation, seq not 1..n."""
    part = [{"id": f"silent:e:{i}", "seq": i + 1, "type": "silent", "shots": []} for i in (3, 4)]
    answer = {
        "entries": [
            {
                "id": e["id"],
                "brief": "A courier waits.",
                "full": "A courier waits.",
                "importance": "detail",
            }
            for e in part
        ]
    }
    return part, answer, pass2rules.Checks(guarded=[], shown={}, script=[], literals=[])


def test_partial_skips_only_the_whole_scene_check_in_the_mirror_too():
    part, answer, checks = _window()
    cfg = pass2rules.defaults()
    with pytest.raises(pass2rules.SkeletonError):
        pass2rules.validate_answer(answer, "evt", part, checks, cfg)
    assert pass2rules.validate_answer(answer, "evt", part, checks, cfg, partial=True) == []


def test_partial_still_refuses_a_repeated_id_or_a_foreign_type_in_the_mirror():
    part, answer, checks = _window()
    cfg = pass2rules.defaults()
    with pytest.raises(pass2rules.SkeletonError, match="repeat"):
        pass2rules.validate_answer(answer, "evt", [part[0], part[0]], checks, cfg, partial=True)
    foreign = [{**part[0], "type": "card"}]
    with pytest.raises(pass2rules.SkeletonError, match="cannot hold card"):
        pass2rules.validate_answer(answer, "evt", foreign, checks, cfg, partial=True)
