"""The game-wide names record (ADR 0070). Invented names and lines only."""

import json

import pytest
from conftest import SCENES, write_borders
from fleet_review import names
from fleet_review.sources import load_scenes

# conftest's ch1: ch1-s001 (event e01_006_001), ch1-s002 (e01_007_001), ch1-s003 (e01_008_001)
LINES = [
    {"scene": "ch1-s001", "event": "e01_006_001", "order": 1, "t": 2.0, "end": 4.0, "score": 0.9},
    {"scene": "ch1-s002", "event": "e01_007_001", "order": 4, "t": 12.0, "end": 14.0, "score": 0.9},
    {"scene": "ch1-s003", "event": "e01_008_001", "order": 2, "t": 33.0, "end": 35.0, "score": 0.9},
]
ROWS = [
    {"scene": "e01_006_001", "order": 1, "text": "Shut the door.", "speakerName": "Tamsin"},
    {
        "scene": "e01_007_001",
        "order": 4,
        "text": "Ask Wren about the lamps.",
        "speakerName": "Tamsin",
    },
    {"scene": "e01_008_001", "order": 2, "text": "Nobody sent me.", "speakerName": "Wren"},
    {"scene": "e01_008_001", "order": 3, "text": "Row on.", "speakerName": "Ferryman"},
]
TODAY = {
    "chapter": "ch1",
    "speakers": [
        {"speaker": "Tamsin", "box": "???", "forms": ["Tam"], "shown_from": {"scene": "ch1-s002", "order": 4}},
        # an aliased character: the box is an alias, not the table's speakerName (expected, not an error)
        {"speaker": "Wren", "box": "the stranger", "forms": [], "shown_from": None},
        {"speaker": "Ferryman", "box": "Ferryman", "forms": [], "shown_from": {"scene": "ch1-s001", "order": 0}},
    ],
}  # fmt: skip


def write_table(data, rows):
    (data / "table").mkdir(exist_ok=True)
    (data / "table" / "script-table.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), "utf-8"
    )


@pytest.fixture
def ch1(data):
    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), "utf-8"
    )
    (data / "ch1" / "names.json").write_text(json.dumps(TODAY, indent=2), "utf-8")
    write_table(data, ROWS)
    return data


def _cs(data):
    scenes = load_scenes(data)
    return names.chapter_scenes(data, scenes)["ch1"], {s.event: s.chapter for s in scenes}


def test_migrate_maps_each_reveal_to_its_event_and_marks_it_migrated(ch1):
    cs, _ = _cs(ch1)
    rec = names.migrate(TODAY["speakers"], cs, ROWS)
    assert rec["shared_forms"] == []
    assert [r["decided_by"] for r in rec["speakers"]] == ["migrated"] * 3
    assert [r["kind"] for r in rec["speakers"]] == ["name"] * 3
    assert rec["speakers"][0]["known_from"] == {"event": "e01_007_001", "order": 4}
    assert rec["speakers"][1]["known_from"] is None
    assert (
        rec["speakers"][1]["box"] == "the stranger"
    )  # kept as written: an alias box is not an error


def test_the_regenerated_ch1_view_equals_todays_file(ch1):
    cs, captured = _cs(ch1)
    rec = names.migrate(TODAY["speakers"], cs, ROWS)
    got = names.chapter_view(rec, cs, ROWS, captured)
    assert got.doc == TODAY and got.why == "written"


def test_migrate_refuses_a_chapter_file_missing_a_speaker_who_talks_in_it(ch1):
    cs, _ = _cs(ch1)
    with pytest.raises(names.RecordError, match="Ferryman"):
        names.migrate(TODAY["speakers"][:2], cs, ROWS)


def test_migrate_refuses_a_reveal_in_a_scene_the_borders_do_not_hold(ch1):
    cs, _ = _cs(ch1)
    bad = [
        {**TODAY["speakers"][0], "shown_from": {"scene": "ch1-s099", "order": 4}},
        *TODAY["speakers"][1:],
    ]
    with pytest.raises(names.RecordError, match="ch1-s099"):
        names.migrate(bad, cs, ROWS)


@pytest.mark.parametrize("doc", [
    {"speakers": []},  # no shared_forms
    {"speakers": [{"speaker": "Wren", "box": "", "forms": [], "kind": "hero", "known_from": None,
                   "decided_by": "maintainer"}], "shared_forms": []},
    {"speakers": [{"speaker": "Wren", "box": "", "forms": [" "], "kind": "name", "known_from": None,
                   "decided_by": "maintainer"}], "shared_forms": []},
    {"speakers": [{"speaker": "Wren", "box": "", "forms": [], "kind": "name",
                   "known_from": {"event": "e01_001", "order": -1}, "decided_by": "maintainer"}],
     "shared_forms": []},
    {"speakers": [{"speaker": "Wren", "box": "", "forms": [], "kind": "name", "known_from": None,
                   "decided_by": "maintainer"}] * 2, "shared_forms": []},
])  # fmt: skip
def test_check_record_refuses_a_bad_shape(doc):
    with pytest.raises(names.RecordError):
        names.check_record(doc)


def test_chapter_of_event_prefers_the_borders_then_the_prefix_rule():
    assert names.chapter_of_event("e09_012", {}) == "ch9"
    assert names.chapter_of_event("demo_001", {"demo_001": "d1"}) == "d1"
    assert names.chapter_of_event("demo_001", {}) is None
    assert [names.chapter_rank(c) for c in ("ch12", "d1", "demo", None)] == [12, 1, None, None]


def test_migrate_chapter_logs_one_row_writes_the_record_and_leaves_the_view_bytes_alone(ch1, store):
    before = (ch1 / "ch1" / "names.json").read_bytes()
    msg = names.migrate_chapter(ch1, store, "ch1", ch1 / "table")
    assert "3 speaker(s)" in msg
    rec, row = names.current(store)
    assert row.producer == "names-migrate" and row.value["change"] == {
        "action": "migrate",
        "chapter": "ch1",
    }
    assert json.loads(names.record_path(ch1).read_text("utf-8")) == rec
    assert (ch1 / "ch1" / "names.json").read_bytes() == before
    with pytest.raises(names.RecordError, match="exists already"):
        names.migrate_chapter(ch1, store, "ch1", ch1 / "table")


def test_migrate_chapter_refuses_when_the_round_trip_would_change_ch1(ch1, store):
    # two scenes share an event and the reveal line is not in lines.json: the view would point at the first one
    twin = [dict(SCENES[0]), dict(SCENES[1]), {**SCENES[2], "event": "e01_007_001"}]
    write_borders(ch1, twin)
    moved = {**TODAY, "speakers": [{**TODAY["speakers"][0], "shown_from": {"scene": "ch1-s003", "order": 9}},
                                   *TODAY["speakers"][1:]]}  # fmt: skip
    (ch1 / "ch1" / "names.json").write_text(json.dumps(moved), "utf-8")
    with pytest.raises(names.RecordError, match="Tamsin"):
        names.migrate_chapter(ch1, store, "ch1", ch1 / "table")
    assert names.current(store) == (None, None) and not names.record_path(ch1).exists()


def test_migrate_chapter_needs_the_table(ch1, store):
    with pytest.raises(names.RecordError, match="script table"):
        names.migrate_chapter(ch1, store, "ch1", None)


def test_a_failed_mirror_write_logs_nothing_and_a_rerun_completes(ch1, store, monkeypatch):
    from fleet_review import listen

    def boom(path, obj):
        raise OSError("disk full")

    monkeypatch.setattr(listen, "write_json_atomic", boom)
    with pytest.raises(OSError):
        names.migrate_chapter(ch1, store, "ch1", ch1 / "table")
    assert names.current(store) == (None, None)
    monkeypatch.undo()
    assert "3 speaker(s)" in names.migrate_chapter(ch1, store, "ch1", ch1 / "table")
    assert names.current(store)[0] is not None


def test_a_stray_mirror_file_is_refused_and_left_alone(ch1, store):
    names.record_path(ch1).parent.mkdir()
    names.record_path(ch1).write_bytes(b'{"hand": "made"}\n')
    with pytest.raises(names.RecordError, match="names/names.json exists"):
        names.migrate_chapter(ch1, store, "ch1", ch1 / "table")
    assert names.record_path(ch1).read_bytes() == b'{"hand": "made"}\n'
    assert names.current(store) == (None, None)
