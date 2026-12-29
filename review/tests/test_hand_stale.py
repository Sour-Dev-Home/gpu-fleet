"""A hand-made pass2.json that went stale (ADR 0102, amends 0100): Use records the inputs it was made against, and
the queue says so when the scene's inputs change after. On ch1-s001, the fixtures' movie scene. Invented text only."""

import json
import re
from dataclasses import replace

from fleet_review import editor, listen
from test_editor import URL, model_pass2, saved, use
from test_listen import LINES, NAMES, ROWS, make_client, room  # noqa: F401  (fixtures)

STALE = "Your hand-made pass 2 may be out of date."
EDIT = "/scene/ch1-s001/edit"


def stale_items(c) -> list[dict]:
    r = c.get("/api/queue")
    assert r.status_code == 200, r.text
    return [i for i in r.json() if i["scene"] == "ch1-s001" and STALE in i["reason"]]


def made(c, room):  # noqa: F811
    """A hand-made pass2.json for ch1-s001; the scene folder."""
    use(c, saved(c))
    return room / "ch1-s001"


def write_rows(room, rows):  # noqa: F811
    (room / "table" / "script-table.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )


def test_use_records_the_inputs_the_file_was_made_against(make_client, room):  # noqa: F811
    c = make_client()
    doc, _ = listen.load_machine(made(c, room))
    assert re.fullmatch(r"[0-9a-f]{64}", doc["inputs_sha256"])


def test_an_unchanged_scene_gets_no_item(make_client, room):  # noqa: F811
    c = make_client()
    made(c, room)
    assert stale_items(c) == []


def test_a_changed_script_line_makes_the_item_and_it_opens_the_editor(make_client, room):  # noqa: F811
    c = make_client()
    made(c, room)
    write_rows(room, [{**r, "text": "The tide waits for nobody."} if r["order"] == 1 and r["scene"] == "e01_006_001"
                      else r for r in ROWS])  # fmt: skip
    got = stale_items(c)
    assert len(got) == 1 and got[0]["url"] == EDIT and got[0]["editable"] is True


def test_a_moved_line_makes_the_item(make_client, room):  # noqa: F811
    c = make_client()
    made(c, room)
    moved = [{**x, "t": 6.5} if x["scene"] == "ch1-s001" and x["order"] == 2 else x for x in LINES]
    (room / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": moved}), encoding="utf-8"
    )
    assert len(stale_items(c)) == 1


def test_a_name_shown_later_makes_the_item(make_client, room):  # noqa: F811
    c = make_client()
    made(c, room)
    names = json.loads(json.dumps(NAMES))
    names["speakers"][1]["shown_from"] = {"scene": "ch1-s002", "order": 1}
    (room / "ch1" / "names.json").write_text(json.dumps(names), encoding="utf-8")
    assert len(stale_items(c)) == 1


def test_a_new_speech_rate_is_not_a_change(make_client, room):  # noqa: F811
    c = make_client()
    made(c, room)
    listen.write_rate(room, {"voice": "Invented voice", "rate_setting": 1.0,
                             "samples": [{"chars": 90, "seconds": 5.8}]})  # fmt: skip
    assert stale_items(c) == []


def test_use_again_clears_the_item(make_client, room):  # noqa: F811
    c = make_client()
    made(c, room)
    write_rows(
        room, [{**r, "text": "The tide waits for nobody."} if r["order"] == 1 else r for r in ROWS]
    )
    assert len(stale_items(c)) == 1
    use(c, c.get(URL).json())
    assert stale_items(c) == []


def test_stop_using_clears_the_item(make_client, room):  # noqa: F811
    c = make_client()
    made(c, room)
    write_rows(
        room, [{**r, "text": "The tide waits for nobody."} if r["order"] == 1 else r for r in ROWS]
    )
    assert len(stale_items(c)) == 1
    assert c.post(URL, json={"action": "stop"}).status_code == 200
    assert stale_items(c) == []


def test_a_file_made_before_the_record_gets_no_item(make_client, room):  # noqa: F811
    c = make_client()
    d = made(c, room)
    doc = json.loads((d / listen.MACHINE).read_text(encoding="utf-8"))
    del doc["inputs_sha256"]
    listen.write_json_atomic(d / listen.MACHINE, doc)
    write_rows(
        room, [{**r, "text": "The tide waits for nobody."} if r["order"] == 1 else r for r in ROWS]
    )
    assert stale_items(c) == []


def test_the_queue_reads_the_table_once_for_every_hand_made_scene(make_client, room, monkeypatch):  # noqa: F811
    c = make_client()
    doc = json.loads((made(c, room) / listen.MACHINE).read_text(encoding="utf-8"))
    listen.write_json_atomic(room / "ch1-s002" / listen.MACHINE, {**doc, "scene": "ch1-s002"})
    real, reads = listen.table_rows, []
    monkeypatch.setattr(listen, "table_rows", lambda t, e: reads.append(e) or real(t, e))
    got = c.get("/api/queue").json()
    assert len(reads) == 1
    # and each scene is still judged on its own rows: s002 is not what s001's file was made from
    assert [i["scene"] for i in got if STALE in i["reason"]] == ["ch1-s002"]


def test_a_table_row_that_names_no_scene_does_not_fail_the_queue(make_client, room, monkeypatch):  # noqa: F811
    c = make_client()
    made(c, room)
    real = listen.table_rows
    monkeypatch.setattr(listen, "table_rows", lambda t, e: [*real(t, e), {"order": 9}])
    assert stale_items(c) == []


def test_without_the_script_table_the_queue_does_not_judge(make_client, room):  # noqa: F811
    made(make_client(), room)
    assert stale_items(make_client(table=False)) == []


def test_a_file_used_without_the_script_table_records_no_inputs(make_client, room):  # noqa: F811
    c = make_client()
    model_pass2(room, c)
    bare = make_client(table=False)
    p = bare.post(URL, json={"action": "start", "from": "model"}).json()
    use(bare, p)
    doc, _ = listen.load_machine(room / "ch1-s001")
    assert doc["inputs_sha256"] is None and stale_items(c) == []


def test_the_key_ignores_the_speech_rate_but_not_the_borders(make_client, room, store):  # noqa: F811
    from fleet_review.chapter import chapter_dirs
    from fleet_review.sources import load_scenes
    from fleet_review.state import scene_views

    scenes = load_scenes(room)
    view = scene_views(scenes, store)["ch1-s001"]
    ctx = listen.context(room, scenes, view, chapter_dirs(room, scenes)["ch1"], room / "table")
    cfg = listen.load_config(room)
    key = editor.inputs_sha256(ctx, cfg, 15.0)
    assert editor.inputs_sha256(ctx, cfg, 15.5) == key
    later = replace(view, end=replace(view.end, value=view.end.value + 1.0))
    assert editor.inputs_sha256(replace(ctx, view=later), cfg, 15.0) != key


def _key_ctx(room, store):  # noqa: F811
    from fleet_review.chapter import chapter_dirs
    from fleet_review.sources import load_scenes
    from fleet_review.state import scene_views

    scenes = load_scenes(room)
    view = scene_views(scenes, store)["ch1-s001"]
    return listen.context(room, scenes, view, chapter_dirs(room, scenes)["ch1"], room / "table")


def test_the_key_sees_a_different_cue_layout(make_client, room, store):  # noqa: F811
    """ADR 0114: the merge decides which cues exist, so a layout that differs today is a change (a file made before the
    merge existed is flagged once)."""
    ctx = _key_ctx(room, store)
    cfg = listen.load_config(room)
    key = editor.inputs_sha256(ctx, {**cfg, "cue_min_chars": 0}, 15.0)
    assert editor.inputs_sha256(ctx, {**cfg, "cue_min_chars": 100000}, 15.0) != key


def test_a_rate_that_changes_the_layout_is_a_change(make_client, room, store):  # noqa: F811
    ctx = _key_ctx(room, store)
    cfg = {**listen.load_config(room), "cue_min_chars": 60}
    assert editor.inputs_sha256(ctx, cfg, 15.0) != editor.inputs_sha256(ctx, cfg, 60.0)
