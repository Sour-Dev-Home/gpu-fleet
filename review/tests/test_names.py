"""The game-wide names record (ADR 0070). Invented names and lines only."""

import json

import pytest
from conftest import SCENES, write_borders
from fleet_review import listen, names, pass2rules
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
    # two scenes share an event and the reveal line is not in lines.json: the view would point at the last one
    twin = [dict(SCENES[0]), dict(SCENES[1]), {**SCENES[2], "event": "e01_007_001"}]
    write_borders(ch1, twin)
    moved = {**TODAY, "speakers": [{**TODAY["speakers"][0], "shown_from": {"scene": "ch1-s002", "order": 9}},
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


CH2 = [
    {**SCENES[1], "scene": "ch2-s001", "event": "e02_001", "start": 0.0, "end": 20.0, "events": []},
    {
        **SCENES[1],
        "scene": "ch2-s002",
        "event": "e02_002",
        "start": 20.0,
        "end": 40.0,
        "events": [],
    },
]
ROWS2 = [
    {"scene": "e02_001", "order": 0, "text": "Morning.", "speakerName": "Tamsin"},
    {"scene": "e02_002", "order": 5, "text": "Thank you, Pell.", "speakerName": "Wren"},
]


def _row(speaker, known, kind="name", by="maintainer", forms=()):
    return {"speaker": speaker, "box": "???", "forms": list(forms), "kind": kind, "known_from": known,
            "decided_by": by}  # fmt: skip


def _two(data):
    write_borders(data, CH2, chapter="ch2")
    scenes = load_scenes(data)
    return names.chapter_scenes(data, scenes), {s.event: s.chapter for s in scenes}


def _at(view, speaker):
    return next(sp["shown_from"] for sp in view.doc["speakers"] if sp["speaker"] == speaker)


def test_a_reveal_in_an_earlier_chapter_is_known_from_line_one_and_a_later_one_is_hidden(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", {"event": "e01_007_001", "order": 4}),
                        _row("Wren", {"event": "e02_002", "order": 5}), _row("Ferryman", None)],
           "shared_forms": []}  # fmt: skip
    v2 = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert _at(v2, "Tamsin") == {"scene": "ch2-s001", "order": 0}
    assert _at(v2, "Wren") == {"scene": "ch2-s002", "order": 5}
    v1 = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert _at(v1, "Wren") is None and _at(v1, "Tamsin") == {"scene": "ch1-s002", "order": 4}


def test_a_reveal_in_an_uncaptured_chapter_or_never_is_null(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", {"event": "e09_012", "order": 34}), _row("Wren", None),
                        _row("Ferryman", None)], "shared_forms": []}  # fmt: skip
    v = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert _at(v, "Tamsin") is None and _at(v, "Wren") is None


def test_an_unset_speaker_who_talks_here_withholds_the_view_and_elsewhere_is_null(ch1):
    chapters, captured = _two(ch1)
    rec = {
        "speakers": [_row("Tamsin", None), _row("Wren", "unset"), _row("Ferryman", None)],
        "shared_forms": [],
    }
    v1 = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert v1.doc is None and v1.waiting == ("Wren",) and "waits for 1" in v1.why
    v2 = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert v2.doc is None and v2.waiting == ("Wren",)  # Wren talks in ch2 too
    rec["speakers"][1]["known_from"] = None
    rec["speakers"].append(_row("Ilse", "unset", forms=["Ilsa"]))  # said in no line, talks nowhere
    assert names.chapter_view(rec, chapters["ch1"], ROWS, captured).doc is not None


def test_a_table_speaker_with_no_record_row_who_talks_here_withholds_the_view(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", None), _row("Ferryman", None)], "shared_forms": []}
    v = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert v.doc is None and v.waiting == ("Wren",)


def test_a_reveal_in_a_segmentation_gap_withholds_the_view_and_says_why(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", {"event": "e01_099", "order": 1}), _row("Wren", None),
                        _row("Ferryman", None)], "shared_forms": []}  # fmt: skip
    v = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert v.doc is None and "Tamsin" in v.why and "e01_099:1" in v.why


EARLIER = {"event": "e01_006_001", "order": 1}  # a reveal in ch1: nothing left to guard in ch2


def test_a_view_leaves_out_only_a_name_known_before_the_chapter_that_is_not_here(ch1):
    chapters, captured = _two(ch1)
    rec = {
        "speakers": [
            _row("Tamsin", EARLIER),
            _row("Wren", None),
            _row("Ferryman", None),
            _row("Pell", EARLIER),  # said in ch2 ("Thank you, Pell."), talks nowhere
            _row("Oswin", EARLIER),  # known since ch1, not here: nothing to guard, in no ch2 view
            _row("Ada", EARLIER, by="migrated"),
            _row("Bram", EARLIER, kind="role"),
        ]
    }  # a role that is not here: never guarded
    rec["shared_forms"] = []
    v2 = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert [sp["speaker"] for sp in v2.doc["speakers"]] == [
        "Tamsin",
        "Wren",
        "Ferryman",
        "Pell",
        "Ada",
    ]
    assert "roles" not in v2.doc


def test_a_silent_character_revealed_in_ch2_is_guarded_in_ch1_and_named_in_ch2_from_the_reveal(ch1):
    # ADR 0085: Corvin never talks and is never named in ch1, yet pass 2 could name him from the footage
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    rec["speakers"].append(_row("Corvin", {"event": "e02_002", "order": 5}, forms=["Corv"]))
    v1 = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert _at(v1, "Corvin") is None
    guard1 = pass2rules.guarded_names(["Tamsin", "Wren", "Ferryman"], v1.doc["speakers"])
    assert "Corvin" in guard1 and "Corv" in guard1
    assert "Corvin" not in pass2rules.shown_by(v1.doc["speakers"], list(chapters["ch1"].order), "ch1-s003",
                                               None, strict=True)  # fmt: skip
    v2 = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert _at(v2, "Corvin") == {"scene": "ch2-s002", "order": 5}
    order2 = list(chapters["ch2"].order)
    assert "Corvin" not in pass2rules.shown_by(
        v2.doc["speakers"], order2, "ch2-s002", 5, strict=True
    )
    assert "Corvin" in pass2rules.shown_by(v2.doc["speakers"], order2, "ch2-s002", 6, strict=True)


def test_a_silent_reveal_at_an_event_no_scene_holds_guards_that_name_and_keeps_the_view(ch1):
    # re-review N3: e02_009 is a ch2 event outside ch2's borders. A silent row fails closed (guarded through the
    # whole chapter) instead of withholding ch2's view; one who talks there is still a gap
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    rec["speakers"].append(_row("Corvin", {"event": "e02_009", "order": 1}, forms=["Corv"]))
    v = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert v.doc is not None and _at(v, "Corvin") is None
    assert "Corv" in pass2rules.guarded_names([], v.doc["speakers"])
    rec["speakers"][1]["known_from"] = {"event": "e02_009", "order": 1}  # Wren talks in ch2
    v = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert v.doc is None and "Wren" in v.why and "e02_009:1" in v.why


def test_build_views_guards_every_table_speaker_without_a_record_row_in_every_chapter(ch1):
    # re-review N1: Ilse talks only in ch2 and has no record row; ch1's view lists her, unrevealed
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    rows2 = ROWS2 + [{"scene": "e02_001", "order": 2, "text": "Hm.", "speakerName": "Ilse"}]
    views = names.build_views(
        rec, chapters, {"ch1": ROWS, "ch2": rows2}, captured, every=ROWS + rows2
    )
    assert _at(views["ch1"], "Ilse") is None
    assert views["ch2"].doc is None and views["ch2"].waiting == (
        "Ilse",
    )  # where she talks: undecided


@pytest.mark.parametrize("known", ["unset", None])
def test_an_undecided_or_never_revealed_silent_character_is_guarded_in_every_chapter(ch1, known):
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    rec["speakers"].append(_row("Ilse", known, forms=["Ilsa"]))  # talks nowhere, said nowhere
    for ch, rows in (("ch1", ROWS), ("ch2", ROWS2)):
        v = names.chapter_view(rec, chapters[ch], rows, captured)
        assert v.doc is not None and _at(v, "Ilse") is None, ch
        assert "Ilsa" in pass2rules.guarded_names([], v.doc["speakers"]), ch


def test_a_confirmed_role_that_is_not_in_the_chapter_is_never_guarded_there(ch1):
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    rec["speakers"].append({**_row("Bosun", "unset", kind="role"), "box": "Bosun"})  # talks nowhere
    v = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert "Bosun" not in [sp["speaker"] for sp in v.doc["speakers"]]
    assert "Bosun" not in pass2rules.guarded_names([], v.doc["speakers"], v.doc.get("roles", []))


def test_a_view_takes_who_is_said_from_the_caller_when_given(ch1):
    # the names page knows already who is said where (its word index): passing it gives the same view, faster
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", None), _row("Wren", None), _row("Pell", EARLIER), _row("Oswin", EARLIER)],
           "shared_forms": []}  # fmt: skip
    full = names.chapter_view(rec, chapters["ch2"], ROWS2, captured)
    assert names.chapter_view(rec, chapters["ch2"], ROWS2, captured, said={"Pell"}) == full
    less = names.chapter_view(rec, chapters["ch2"], ROWS2, captured, said=set())
    assert "Pell" not in [
        sp["speaker"] for sp in less.doc["speakers"]
    ]  # the given set is what is used
    with pytest.raises(
        TypeError
    ):  # keyword-only, so a writer never passes it by position (re-review N3)
        names.chapter_view(rec, chapters["ch2"], ROWS2, captured, set())


def test_write_views_rewrites_only_changed_views_and_removes_withheld_ones(ch1):
    chapters, captured = _two(ch1)
    path1 = ch1 / "ch1" / "names.json"
    cs1 = chapters["ch1"]
    rec = names.migrate(TODAY["speakers"], cs1, ROWS)
    before, mtime = path1.read_bytes(), path1.stat().st_mtime_ns
    views = names.write_views(
        ch1, rec, chapters, {"ch1": ROWS, "ch2": ROWS2}, captured, every=ROWS + ROWS2
    )
    assert (
        path1.read_bytes() == before and path1.stat().st_mtime_ns == mtime
    )  # equal content: untouched
    assert views["ch2"].doc is not None and (ch1 / "ch2" / "names.json").is_file()
    rec["speakers"][1]["known_from"] = "unset"  # Wren undecided again (an Undo, say)
    views = names.write_views(
        ch1, rec, chapters, {"ch1": ROWS, "ch2": ROWS2}, captured, every=ROWS + ROWS2
    )
    assert views["ch1"].doc is None and not path1.exists()  # never a stale view left behind
    assert not (ch1 / "ch2" / "names.json").exists()


# The order-0 pin: "known from an earlier chapter" is {first scene, order 0}; every consumer reads it as named from
# line 1 of the chapter (every line's order is >= 0), and not before line 1 (the orientation is strict).
EARLY = [
    {
        "speaker": "Tamsin",
        "box": "???",
        "forms": ["Tam"],
        "shown_from": {"scene": "ch2-s001", "order": 0},
    }
]
ORDER2 = ["ch2-s001", "ch2-s002"]


def test_order_zero_means_named_from_line_one_in_the_room_and_the_rules():
    assert listen.box_text(EARLY, ORDER2, "ch2-s001", "Tamsin", 0) == "Tamsin"
    assert listen.box_text(EARLY, ORDER2, "ch2-s002", "Tamsin", 0) == "Tamsin"
    assert "Tam" in pass2rules.shown_by(EARLY, ORDER2, "ch2-s001", 0, strict=False)
    assert (
        pass2rules.shown_by(EARLY, ORDER2, "ch2-s001", 0, strict=True) == []
    )  # before line 1: not yet
    assert "Tamsin" in pass2rules.shown_by(EARLY, ORDER2, "ch2-s002", None, strict=True)
    got = pass2rules.shown_names(EARLY, ORDER2, "ch2-s001", 0, [("e02_001", 0)], before_line1=True)
    assert got["summary"] == [] and "Tamsin" in got["e02_001:0"]


def test_write_views_refuses_a_chapter_with_no_rows_and_writes_nothing(ch1):
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    with pytest.raises(names.RecordError, match="ch2"):
        names.write_views(ch1, rec, chapters, {"ch1": ROWS}, captured, every=ROWS)
    assert not (ch1 / "ch2" / "names.json").exists()


def test_an_unheard_line_in_a_multi_scene_event_falls_back_to_the_last_scene():
    cs = names.ChapterScenes(
        "ch3", ("ch3-s001", "ch3-s002"), {"ch3-s001": "e03_001", "ch3-s002": "e03_001"}, {}, {}
    )
    assert cs.scene_for("e03_001", 7) == "ch3-s002"  # later is safe: the name shows no earlier
    heard = names.ChapterScenes("ch3", cs.order, cs.event_of, {("e03_001", 7): "ch3-s001"}, {})
    assert heard.scene_for("e03_001", 7) == "ch3-s001"  # lines.json still wins


def test_a_reveal_at_a_non_zero_line_shows_from_that_line_and_not_the_one_before():
    at = [{"speaker": "Wren", "box": "the stranger", "forms": [],
           "shown_from": {"scene": "ch2-s002", "order": 5}}]  # fmt: skip
    assert listen.box_text(at, ORDER2, "ch2-s002", "Wren", 4) == "the stranger"
    assert listen.box_text(at, ORDER2, "ch2-s002", "Wren", 5) == "Wren"
    assert listen.box_text(at, ORDER2, "ch2-s001", "Wren", 9) == "the stranger"
    assert pass2rules.shown_by(at, ORDER2, "ch2-s002", 4, strict=True) == []
    assert (
        pass2rules.shown_by(at, ORDER2, "ch2-s002", 5, strict=True) == []
    )  # strict: before line 5 is spoken
    assert "Wren" in pass2rules.shown_by(at, ORDER2, "ch2-s002", 6, strict=True)


def test_a_failed_view_write_withdraws_every_view_including_the_ones_already_rewritten(
    ch1, monkeypatch
):
    # review I1: a view written before the failure belongs to a change the caller will report as unfinished
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    names.write_views(ch1, rec, chapters, {"ch1": ROWS, "ch2": ROWS2}, captured, every=ROWS + ROWS2)
    assert (ch1 / "ch1" / "names.json").exists() and (ch1 / "ch2" / "names.json").exists()
    rec["speakers"][0]["known_from"] = None  # changes both views
    real = listen.write_json_atomic

    def boom(path, doc):
        if path.parent.name == "ch2":
            raise OSError("disk full")
        return real(path, doc)

    monkeypatch.setattr(listen, "write_json_atomic", boom)
    with pytest.raises(OSError):
        names.write_views(
            ch1, rec, chapters, {"ch1": ROWS, "ch2": ROWS2}, captured, every=ROWS + ROWS2
        )
    assert not (ch1 / "ch1" / "names.json").exists() and not (ch1 / "ch2" / "names.json").exists()


def test_write_views_replaces_an_unreadable_view_file(ch1):
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    path1 = ch1 / "ch1" / "names.json"
    path1.write_bytes(b"{not json")
    names.write_views(ch1, rec, chapters, {"ch1": ROWS, "ch2": ROWS2}, captured, every=ROWS + ROWS2)
    assert json.loads(path1.read_text("utf-8"))["chapter"] == "ch1"


def test_a_role_is_known_from_line_one_and_listed_in_roles(ch1):
    chapters, captured = _two(ch1)
    rec = {"speakers": [_row("Tamsin", None), _row("Wren", None),
                        {**_row("Ferryman", "unset", kind="role"), "box": "Ferryman"}], "shared_forms": []}  # fmt: skip
    v = names.chapter_view(rec, chapters["ch1"], ROWS, captured)
    assert v.doc["roles"] == ["Ferryman"]
    assert _at(v, "Ferryman") == {"scene": "ch1-s001", "order": 0}


def test_no_roles_key_without_a_role(ch1):
    chapters, captured = _two(ch1)
    rec = names.migrate(TODAY["speakers"], chapters["ch1"], ROWS)
    assert "roles" not in names.chapter_view(rec, chapters["ch1"], ROWS, captured).doc
