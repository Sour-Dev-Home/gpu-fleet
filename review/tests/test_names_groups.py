"""The names page's groups and evidence (ADR 0088): the card, waiting, check and decided groups, a name's return
from waiting, the everyday-word count, the card's order and the table's "Usable from". Invented names and lines."""

import pytest
from fleet_review import namecands, names
from fleet_review.store import Store

WREN = {"speaker": "Wren", "box": "the stranger", "forms": [], "kind": "name", "known_from": "unset",
        "decided_by": "maintainer"}  # fmt: skip


def _line(order: int, text: str, speaker: str | None = "Pell") -> namecands.Line:
    return namecands.Line((0, order), None, "e9", order, speaker, text, None, None, None, True)


def _rows(speakers: list[dict], lines: list[namecands.Line]) -> dict[str, dict]:
    rec = {"speakers": speakers, "shared_forms": []}
    return {r["speaker"]: r for r in namecands.page_rows(rec, lines, {}, [])}


def test_the_groups_are_card_waiting_check_and_decided():
    assert namecands.GROUPS == ("card", "waiting", "check", "decided")


def test_an_undecided_name_is_on_the_card_and_a_waiting_one_is_not():
    by = _rows([WREN, {**WREN, "speaker": "Ilse", "waiting": {"said": 0}}], [_line(1, "Hello.")])
    assert by["Wren"]["group"] == "card" and by["Wren"]["waiting"] is None
    assert by["Ilse"]["group"] == "waiting" and by["Ilse"]["returned"] is False
    assert (
        by["Ilse"]["unset"] is True
    )  # still undecided and guarded; waiting does not withhold a chapter's view (ruling a)


def test_a_waiting_name_returns_when_the_finder_has_more_lines_than_it_had():
    waits = {**WREN, "waiting": {"said": 1}}
    assert (
        _rows([waits], [_line(1, "Ask Wren.")])["Wren"]["group"] == "waiting"
    )  # the same one line: not back
    back = _rows([waits], [_line(1, "Ask Wren."), _line(2, "Wren, the lamps!")])["Wren"]
    assert back["group"] == "card" and back["returned"] is True
    assert back["waiting"] == {"said": 1}  # the field stays until a decision


def test_a_marked_name_returns_only_on_a_line_that_says_it_as_a_name():
    more = {**WREN, "speaker": "More", "exact_case": True, "waiting": {"said": 0}}
    assert _rows([more], [_line(1, "More soldiers arrive!")])["More"]["group"] == "waiting"
    assert _rows([more], [_line(1, "Ask More about it.")])["More"]["returned"] is True


def test_a_proposed_role_is_step_one_s_reason_not_a_group():
    pell = {**WREN, "speaker": "Pell", "box": "Pell"}
    row = _rows([pell], [_line(1, "Row on.", "Pell")])["Pell"]
    assert row["group"] == "card" and row["proposed_role"] is True
    said = _rows([pell], [_line(1, "Row on.", "Pell"), _line(2, "Thanks, Pell.", None)])["Pell"]
    assert said["proposed_role"] is False


@pytest.mark.parametrize("indexed", [False, True])
def test_lowercase_counts_other_spellings_once_per_line_with_forms(indexed):
    more = {**WREN, "speaker": "More", "forms": ["Mo"]}
    lines = [_line(1, "more and mo, then MORE."), _line(2, "Mo waits."), _line(3, "a mo later"),
             _line(4, "More is here."), _line(5, "Nothing here.")]  # fmt: skip
    lc = namecands.lowercase(more, lines, namecands.SaidIndex(lines) if indexed else None)
    assert lc == {"count": 2, "word": "more", "example": "more and mo, then…"}


def test_lowercase_is_zero_when_only_the_exact_spelling_occurs():
    got = namecands.lowercase({**WREN, "speaker": "More"}, [_line(1, "More, wait!")])
    assert got == {"count": 0, "word": "", "example": ""}


def test_the_example_is_a_few_words_around_the_match():
    lines = [_line(1, "Then we will need more rope for the long crossing tonight.")]
    assert (
        namecands.lowercase({**WREN, "speaker": "More"}, lines)["example"]
        == "…we will need more rope for the…"
    )


def test_the_card_order_is_the_first_line_that_speaks_or_says_the_name():
    oswin = {**WREN, "speaker": "Oswin", "box": "the monk"}  # never speaks; said on line 1
    pell = {**WREN, "speaker": "Pell", "box": "the clerk"}  # speaks first on line 2
    lines = [_line(1, "Ask Oswin to row.", None), _line(2, "Hello.", "Pell")]
    rows = namecands.page_rows({"speakers": [pell, oswin], "shared_forms": []}, lines, {}, [])
    assert [r["speaker"] for r in namecands.card_rows(rows)] == ["Oswin", "Pell"]


@pytest.mark.parametrize(("row", "want"), [
    ({**WREN, "kind": "role"}, "from the start"),
    (WREN, "to decide"),
    ({**WREN, "waiting": {"said": 0}}, "waiting for later lines"),
    ({**WREN, "known_from": None}, "never"),
    ({**WREN, "known_from": {"event": "e9", "order": 1}}, "no chapter · e9 · 1 (approximate)"),
])  # fmt: skip
def test_usable_from_reads_as_a_result(row, want):
    assert _rows([row], [_line(1, "Hello.")])["Wren"]["usable"] == want


@pytest.mark.parametrize(("change", "said"), [
    ({"action": "wait", "speaker": "Wren", "said": 0}, "Wren: waiting for later lines"),
    ({"action": "unwait", "speaker": "Wren"}, "Wren: back on the card"),
    ({"action": "undecide", "speaker": "Wren"}, "Wren: back to undecided"),
])  # fmt: skip
def test_the_rail_says_wait_unwait_and_undecide_in_words(change, said):
    assert namecands.describe_change(change, []) == said


def test_undecide_forgets_the_last_pick(tmp_path):
    store = Store(tmp_path / "c.db")
    rec = {"speakers": [], "shared_forms": []}
    pick = {"kind": "said", "index": 0, "event": "e01_007_001", "order": 1, "approximate": False}
    store.add(names.SCOPE, names.TARGET, "set", {"record": rec, "change": {"action": "decide", "speaker": "Wren",
              "known_from": {"event": "e01_007_001", "order": 1}, "pick": pick}})  # fmt: skip
    store.add(
        names.SCOPE,
        names.TARGET,
        "set",
        {"record": rec, "change": {"action": "undecide", "speaker": "Wren"}},
    )
    assert namecands.last_picks(store) == {}
