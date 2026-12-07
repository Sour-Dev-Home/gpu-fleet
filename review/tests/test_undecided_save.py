"""Save, decide later and the moment finder's strict rule for a marked name (ADR 0087). Invented names and lines."""

import pytest
from fleet_review import namecands, names, pages, pass2rules
from test_names import ROWS, ROWS2, TODAY, _at, _row, _two, ch1  # noqa: F401  (ch1 is a fixture)

MORE = {"speaker": "More", "box": "the stranger", "forms": [], "kind": "name", "known_from": "unset",
        "decided_by": "maintainer"}  # fmt: skip
EDIT = {
    "action": "edit",
    "speaker": "More",
    "box": "the tall stranger",
    "forms": ["Mr More"],
    "exact_case": True,
}


def test_an_undecided_name_saves_its_fields_and_stays_undecided_and_guarded(ch1):  # noqa: F811
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    rec["speakers"].append(dict(MORE))  # talks nowhere: the view is not withheld for him
    new, change = names.apply(rec, rec["speakers"], EDIT, set())
    more = next(r for r in new["speakers"] if r["speaker"] == "More")
    assert more == {**MORE, "box": "the tall stranger", "forms": ["Mr More"], "exact_case": True}
    assert more["known_from"] == names.UNSET and more["decided_by"] == "maintainer"
    assert change == {"action": "edit", "speaker": "More"}  # logged like any other edit
    for ch, rows in (
        ("ch1", ROWS),
        ("ch2", ROWS2),
    ):  # ADR 0085: undecided is guarded in every chapter
        v = names.chapter_view(new, chapters[ch], rows, captured)
        assert v.doc is not None and _at(v, "More") is None, ch
        sp = next(s for s in v.doc["speakers"] if s["speaker"] == "More")
        assert sp["exact_case"] is True
        assert "Mr More" in pass2rules.guarded_names([], v.doc["speakers"]), ch


def test_an_undecided_row_with_a_bad_flag_is_still_refused():
    rec = {"speakers": [dict(MORE)], "shared_forms": []}
    with pytest.raises(ValueError, match="exact_case"):
        names.apply(rec, rec["speakers"], {**EDIT, "exact_case": "on"}, set())


def _line(order: int, text: str, speaker: str = "Pell") -> namecands.Line:
    return namecands.Line((0, order), None, "e9", order, speaker, text, None, None, None, True)


LINES = [_line(1, "He needs more time."), _line(2, "More soldiers arrive!"), _line(3, "More is here."),
         _line(4, "More, wait!"), _line(5, "Ask More about it.")]  # fmt: skip


@pytest.mark.parametrize("indexed", [False, True])
def test_the_finder_offers_a_marked_name_only_where_it_is_said_as_a_name(indexed):
    index = namecands.SaidIndex(LINES) if indexed else None
    got = namecands.candidates({**MORE, "exact_case": True}, LINES, index=index)
    assert [c["order"] for c in got["said"]] == [4, 5] and got["said_more"] == 0
    assert namecands.default_pick(got)["order"] == 4
    # an unmarked name keeps the finder as it was: every line that says it, in any case
    plain = namecands.candidates(MORE, LINES, index=index)
    assert [c["order"] for c in plain["said"]] == [1, 2, 3, 4, 5]
    wren = [_line(1, "Wren steps out."), _line(2, "a wren sings"), _line(3, "Wren, wait.")]
    w = namecands.candidates(
        {**MORE, "speaker": "Wren"}, wren, index=namecands.SaidIndex(wren) if indexed else None
    )
    assert [c["order"] for c in w["said"]] == [1, 2, 3]


def test_no_line_found_shows_in_step_four_when_the_strict_rule_leaves_none():
    lines = LINES[:3]  # More never talks and is never said as a name
    rec = {"speakers": [{**MORE, "exact_case": True}], "shared_forms": []}
    row = next(r for r in namecands.page_rows(rec, lines, {}, []) if r["speaker"] == "More")
    assert row["group"] == "card"
    assert row["pick"] is None and row["cands"]["said"] == [] and row["cands"]["first"] == []
    html = pages._card_step(row, "when")
    assert "No line in the loaded script says &ldquo;More&rdquo; as a name yet." in html
    assert "From this line" not in html and "class='btn ans p' data-answer=wait>" in html
