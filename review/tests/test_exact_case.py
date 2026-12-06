"""Exact-case names (ADR 0086): a name that is also an ordinary word ("More") counts only in its exact spelling, so
the word "more" is not the name. Invented names and lines only."""

import json
from pathlib import Path

import pytest
from fleet_review import bible, namecands, names, pass2rules
from test_names import ROWS, _cs, ch1  # noqa: F401  (ch1 is a fixture)

GOLDEN = Path(__file__).parent / "golden" / "pass2v2"
MORE = {"speaker": "More", "box": "the stranger", "forms": [], "kind": "name", "known_from": None,
        "decided_by": "maintainer", "exact_case": True}  # fmt: skip
WREN = {"speaker": "Wren", "box": "???", "forms": [], "kind": "name", "known_from": None,
        "decided_by": "maintainer"}  # fmt: skip
EXACT = frozenset({"More"})  # pass2rules.exact_case_forms([MORE, WREN]), pinned in the first test


def test_exact_case_forms_are_a_marked_speaker_and_its_forms_only():
    assert pass2rules.exact_case_forms([{**MORE, "forms": ["Mo"]}, WREN]) == frozenset(
        {"More", "Mo"}
    )
    assert pass2rules.exact_case_forms([{**MORE, "exact_case": False}]) == frozenset()
    assert pass2rules.exact_case_forms(None) == frozenset()


@pytest.mark.parametrize(("text", "hits"), [
    ("He needs more time.", []),
    ("The stranger, More, smiles.", ["More"]),
    ("More steps out.", ["More"]),  # a sentence start still counts: the guard fails closed
    ("Ask wren about it.", ["Wren"]),  # an unmarked name stays case-blind
])  # fmt: skip
def test_a_marked_name_matches_only_its_exact_spelling(text, hits):
    assert pass2rules._names_in(text, ["More", "Wren"], EXACT) == hits


def _answer_with(brief: str) -> list[dict]:
    c = json.loads((GOLDEN / "validate-v2-valid.json").read_text(encoding="utf-8"))
    c["answer"]["entries"][0]["brief"] = brief
    checks = pass2rules.Checks(**{**c["checks"], "guarded": ["More", "Wren"]}, exact=EXACT)
    cfg = {**pass2rules.defaults(), **c["config"]}
    found = pass2rules.validate_answer(c["answer"], c["kind"], c["skeleton"], checks, cfg)
    return [p["code"] for p in found]


@pytest.mark.parametrize(("brief", "flagged"), [
    ("He needs more time.", False),
    ("The stranger, More, smiles.", True),
    ("More steps out.", True),
    ("A wren sings.", True),
])  # fmt: skip
def test_the_pass2_guard_honours_exact_case(brief, flagged):
    assert ("name" in _answer_with(brief)) is flagged


def test_checks_default_to_no_exact_names():
    assert pass2rules.Checks([], {}, [], []).exact == frozenset()


def _bible_codes(full: str) -> list[str]:
    view = [
        {
            "speaker": "More",
            "box": "the stranger",
            "forms": [],
            "shown_from": None,
            "exact_case": True,
        }
    ]
    e = {"id": "char-01", "kind": "character", "label": "the stranger", "full": full, "speaker": None,
         "first": {"scene": "ch1-s002", "shot": 2}, "appearances": [{"scene": "ch1-s002", "shots": [2]}]}  # fmt: skip
    return bible.problems([e], view, [], [], pass2rules.defaults())


def test_the_bible_guard_honours_exact_case():
    assert _bible_codes("She wants more time.") == []
    assert _bible_codes("More waits by the door.") == ["char-01 full holds a name"]


def _line(order: int, text: str) -> namecands.Line:
    return namecands.Line((0, order), None, "e9", order, "Pell", text, None, None, None, True)


@pytest.mark.parametrize("indexed", [False, True])
def test_the_moment_finder_skips_the_ordinary_word_for_a_marked_name(indexed):
    lines = [_line(1, "We need more rope."), _line(2, "Wait, More, not yet."), _line(3, "MORE!")]
    index = namecands.SaidIndex(lines) if indexed else None
    got = namecands.candidates(MORE, lines, index=index)
    assert [(c["order"], c["hits"]) for c in got["said"]] == [(2, ["More"])]
    plain = namecands.candidates({**MORE, "exact_case": False}, lines, index=index)
    assert [c["order"] for c in plain["said"]] == [1, 2, 3]


def test_the_page_rows_carry_the_flag_and_said_in_follows_it():
    lines = [_line(1, "We need more rope.")]
    rec = {"speakers": [MORE, WREN], "shared_forms": []}
    rows = {r["speaker"]: r for r in namecands.page_rows(rec, lines, {}, [])}
    assert rows["More"]["exact_case"] is True and rows["Wren"]["exact_case"] is False
    assert rows["More"]["cands"]["said"] == []


def test_the_record_accepts_the_flag_only_as_a_bool():
    names.check_record({"speakers": [MORE, WREN], "shared_forms": []})
    with pytest.raises(names.RecordError):
        names.check_record({"speakers": [{**MORE, "exact_case": "yes"}], "shared_forms": []})


def test_the_view_carries_the_flag_only_when_true_and_round_trips(ch1, tmp_path):  # noqa: F811
    cs, captured = _cs(ch1)
    rows = [
        *ROWS,
        {"scene": "e01_008_001", "order": 4, "text": "We need more rope.", "speakerName": "More"},
    ]
    rec = {"speakers": [{**WREN, "box": "the stranger"}, {**MORE, "known_from": None},
                        {"speaker": "Tamsin", "box": "???", "forms": ["Tam"], "kind": "name",
                         "known_from": None, "decided_by": "maintainer"},
                        {"speaker": "Ferryman", "box": "Ferryman", "forms": [], "kind": "role",
                         "known_from": None, "decided_by": "maintainer"}],
           "shared_forms": []}  # fmt: skip
    doc = names.chapter_view(names.check_record(rec), cs, rows, captured).doc
    by = {sp["speaker"]: sp for sp in doc["speakers"]}
    assert by["More"]["exact_case"] is True and "exact_case" not in by["Wren"]
    (tmp_path / "names.json").write_text(json.dumps(doc), "utf-8")
    from fleet_review import listen

    assert listen.read_names(tmp_path) == doc["speakers"]
    assert pass2rules.exact_case_forms(listen.read_names(tmp_path)) == frozenset({"More"})


def test_a_view_flag_that_is_not_true_is_refused(tmp_path):
    from fleet_review import listen
    from fleet_review.sources import SourceError

    sp = {"speaker": "More", "box": "?", "forms": [], "shown_from": None, "exact_case": False}
    (tmp_path / "names.json").write_text(json.dumps({"chapter": "ch1", "speakers": [sp]}), "utf-8")
    with pytest.raises(SourceError):
        listen.read_names(tmp_path)


def test_apply_sets_and_clears_the_flag_and_never_writes_false():
    rec = {"speakers": [WREN], "shared_forms": []}
    on, _ = names.apply(rec, rec["speakers"], {"action": "edit", "speaker": "Wren", "box": "???", "forms": [],
                                               "exact_case": True}, set())  # fmt: skip
    assert on["speakers"][0]["exact_case"] is True
    off, _ = names.apply(on, on["speakers"], {"action": "edit", "speaker": "Wren", "box": "???", "forms": [],
                                              "exact_case": False}, set())  # fmt: skip
    assert "exact_case" not in off["speakers"][0]
    kept, _ = names.apply(on, on["speakers"], {"action": "edit", "speaker": "Wren", "box": "???", "forms": []},
                          set())  # fmt: skip
    assert kept["speakers"][0]["exact_case"] is True  # an older page that does not send it keeps it
    with pytest.raises(ValueError, match="exact_case"):
        names.apply(rec, rec["speakers"], {"action": "edit", "speaker": "Wren", "box": "???", "forms": [],
                                           "exact_case": "on"}, set())  # fmt: skip


def test_the_protagonist_cannot_be_marked():
    hero = {"speaker": "Joker", "box": "<HERO_NAME>", "forms": [], "kind": "name", "known_from": None,
            "decided_by": "maintainer"}  # fmt: skip
    rec = {"speakers": [hero], "shared_forms": []}
    body = {
        "action": "edit",
        "speaker": "Joker",
        "box": "<HERO_NAME>",
        "forms": [],
        "exact_case": True,
    }
    with pytest.raises(ValueError, match="protagonist"):
        names.apply(rec, rec["speakers"], body, set())
    names.apply(
        rec, rec["speakers"], {**body, "exact_case": False}, set()
    )  # what the disabled box sends
