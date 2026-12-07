"""Names that wait for later lines (ADR 0088): the record's optional `waiting`, the actions wait, unwait and
undecide, and the views that never carry it. Invented names and lines only."""

import json

import pytest
from fleet_review import namecands, names
from test_names import ROWS, ROWS2, TODAY, _at, _two, ch1  # noqa: F401  (ch1 is a fixture)
from test_names_app import _post, _sha, app_data, client  # noqa: F401  (fixtures)

MORE = {"speaker": "More", "box": "the stranger", "forms": [], "kind": "name", "known_from": "unset",
        "decided_by": "maintainer"}  # fmt: skip
KEYS = {("e01_008_001", 2)}
PICK = {"kind": "said", "index": 0, "event": "e01_008_001", "order": 2, "approximate": False}


def _rec(*rows):
    return {"speakers": [dict(r) for r in rows], "shared_forms": []}


def _row(rec, who="More"):
    return next(r for r in rec["speakers"] if r["speaker"] == who)


def _line(order, text, speaker="Pell"):
    return namecands.Line((0, order), None, "e9", order, speaker, text, None, None, None, True)


def test_wait_stores_the_said_count_and_logs_it():
    rec = _rec(MORE)
    new, change = names.apply(
        rec, rec["speakers"], {"action": "wait", "speaker": "More", "said": 0}, KEYS
    )
    assert _row(new) == {**MORE, "waiting": {"said": 0}}
    assert change == {"action": "wait", "speaker": "More", "said": 0}


@pytest.mark.parametrize("said", [-1, True, "0", None, 1.5])
def test_wait_refuses_a_said_that_is_not_a_count(said):
    rec = _rec(MORE)
    with pytest.raises(ValueError, match="said"):
        names.apply(rec, rec["speakers"], {"action": "wait", "speaker": "More", "said": said}, KEYS)


@pytest.mark.parametrize("row", [
    {**MORE, "known_from": None},
    {**MORE, "known_from": {"event": "e01_008_001", "order": 2}},
    {**MORE, "kind": "role"},
])  # fmt: skip
def test_only_an_undecided_name_can_wait(row):
    rec = _rec(row)
    with pytest.raises(ValueError, match="undecided name"):
        names.apply(rec, rec["speakers"], {"action": "wait", "speaker": "More", "said": 0}, KEYS)


def test_wait_takes_no_other_field():
    rec = _rec(MORE)
    with pytest.raises(ValueError, match="box"):
        names.apply(
            rec, rec["speakers"], {"action": "wait", "speaker": "More", "said": 0, "box": "x"}, KEYS
        )


def test_unwait_removes_the_field_byte_for_byte_and_refuses_a_name_that_does_not_wait():
    rec = _rec({**MORE, "waiting": {"said": 0}})
    new, change = names.apply(rec, rec["speakers"], {"action": "unwait", "speaker": "More"}, KEYS)
    assert json.dumps(new) == json.dumps(_rec(MORE)) and change == {
        "action": "unwait",
        "speaker": "More",
    }
    with pytest.raises(ValueError, match="not waiting"):
        names.apply(new, new["speakers"], {"action": "unwait", "speaker": "More"}, KEYS)


@pytest.mark.parametrize("body", [
    {"action": "decide", "speaker": "More", "known_from": None},
    {"action": "decide", "speaker": "More", "known_from": {"event": "e01_008_001", "order": 2}, "pick": PICK},
    {"action": "kind", "speaker": "More", "kind": "role"},
])  # fmt: skip
def test_a_decision_or_a_label_ends_the_wait(body):
    # Review Focus 1: a waiting name decided later (from the table, say) loses `waiting`
    rec = _rec({**MORE, "waiting": {"said": 0}})
    new, _ = names.apply(rec, rec["speakers"], body, KEYS)
    assert "waiting" not in _row(new)


@pytest.mark.parametrize("body", [
    {"action": "edit", "speaker": "More", "box": "the tall stranger", "forms": ["Mr More"], "exact_case": True},
    {"action": "kind", "speaker": "More", "kind": "name"},
])  # fmt: skip
def test_an_edit_or_keeping_a_name_keeps_the_wait(body):
    rec = _rec({**MORE, "waiting": {"said": 2}})
    new, _ = names.apply(rec, rec["speakers"], body, KEYS)
    assert _row(new)["waiting"] == {"said": 2}


@pytest.mark.parametrize("bad", [
    {**MORE, "waiting": {"said": -1}},
    {**MORE, "waiting": {"said": 0, "extra": 1}},
    {**MORE, "waiting": {"said": True}},
    {**MORE, "waiting": None},
    {**MORE, "known_from": None, "waiting": {"said": 0}},
    {**MORE, "kind": "role", "waiting": {"said": 0}},
])  # fmt: skip
def test_the_record_refuses_a_bad_or_misplaced_wait(bad):
    with pytest.raises(names.RecordError):
        names.check_record(_rec(bad))


def test_undecide_puts_a_decided_name_back_and_keeps_its_fields():
    rec = _rec({**MORE, "known_from": None})
    body = {"action": "undecide", "speaker": "More", "box": "the stranger", "forms": ["Mr More"]}
    new, change = names.apply(rec, rec["speakers"], body, KEYS)
    assert _row(new) == {**MORE, "forms": ["Mr More"]} and change == {
        "action": "undecide",
        "speaker": "More",
    }
    with pytest.raises(ValueError, match="already undecided"):
        names.apply(new, new["speakers"], {"action": "undecide", "speaker": "More"}, KEYS)
    role = _rec({**MORE, "kind": "role", "known_from": None})
    with pytest.raises(ValueError, match="only a name"):
        names.apply(role, role["speakers"], {"action": "undecide", "speaker": "More"}, KEYS)


def test_views_never_carry_waiting_and_are_byte_identical(ch1):  # noqa: F811
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    plain = names.check_record({**rec, "speakers": rec["speakers"] + [dict(MORE)]})
    waits = names.check_record(
        {**rec, "speakers": rec["speakers"] + [{**MORE, "waiting": {"said": 0}}]}
    )
    for ch, rows in (("ch1", ROWS), ("ch2", ROWS2)):
        a = names.chapter_view(plain, chapters[ch], rows, captured)
        b = names.chapter_view(waits, chapters[ch], rows, captured)
        assert json.dumps(a.doc) == json.dumps(b.doc) and a == b, ch
        assert _at(b, "More") is None  # ADR 0085: a waiting name is unset, guarded everywhere


@pytest.mark.parametrize("indexed", [False, True])
def test_said_count_is_the_finders_total_not_the_five_shown(indexed):
    lines = [_line(o, f"Wren, wait {o}.") for o in range(7)]
    index = namecands.SaidIndex(lines) if indexed else None
    wren = {**MORE, "speaker": "Wren"}
    assert namecands.said_count(wren, lines, index) == 7
    c = namecands.candidates(wren, lines, index=index)
    assert len(c["said"]) + c["said_more"] == 7
    more = [
        _line(1, "More soldiers arrive!"),
        _line(2, "Ask More about it."),
        _line(3, "we need more"),
    ]
    assert (
        namecands.said_count({**MORE, "exact_case": True}, more) == 1
    )  # ADR 0087: said as a name only


def test_the_endpoint_counts_said_itself_and_ignores_the_page_s_number(client, app_data, store):  # noqa: F811
    r = _post(
        client, store, action="wait", speaker="Pell", said=99
    )  # "Thank you, Pell." says it once
    assert r.status_code == 200, r.text
    rec, row = names.current(store)
    assert _row(rec, "Pell")["waiting"] == {"said": 1}
    assert row.value["change"] == {"action": "wait", "speaker": "Pell", "said": 1}
    # Pell talks in ch1 and now waits: ch1's view is written with Pell guarded all chapter (ruling a, ADR 0088)
    view = json.loads((app_data / "ch1" / "names.json").read_text("utf-8"))
    assert next(s for s in view["speakers"] if s["speaker"] == "Pell")["shown_from"] is None


def test_a_waiting_name_that_talks_is_written_guarded_and_an_undecided_one_still_withholds(
    client,  # noqa: F811
    app_data,  # noqa: F811
    store,
):
    # Pell talks in ch1 and is undecided: ch1's view is withheld
    assert _post(client, store, action="rewrite").status_code == 200
    assert not (app_data / "ch1" / "names.json").exists()
    # waiting for later lines is a decision for the views: ch1 is written, Pell guarded all chapter
    assert _post(client, store, action="wait", speaker="Pell").status_code == 200
    view = json.loads((app_data / "ch1" / "names.json").read_text("utf-8"))
    pell = next(s for s in view["speakers"] if s["speaker"] == "Pell")
    assert pell["shown_from"] is None and "waiting" not in pell


def test_a_wait_from_a_stale_tab_is_refused_and_logs_nothing(client, store):  # noqa: F811
    old = _sha(store)
    assert _post(client, store, action="decide", speaker="Wren", known_from=None).status_code == 200
    before = names.current(store)[1].id
    r = client.post("/api/names", json={"based_on": old, "action": "wait", "speaker": "Pell"})
    assert r.status_code == 409 and "another tab" in r.text
    assert names.current(store)[1].id == before


def test_undo_of_a_wait_puts_the_name_back(client, store):  # noqa: F811
    assert _post(client, store, action="wait", speaker="Pell").status_code == 200
    _, row = names.current(store)
    assert client.post(f"/api/correction/{row.id}/revert").status_code == 200
    assert "waiting" not in json.dumps(names.current(store)[0])
