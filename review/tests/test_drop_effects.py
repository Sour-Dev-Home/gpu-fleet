"""A scene already written is not rewritten or made stale by a drop, a moved border or writing the rest of the chapter
(ADRs 0150, 0151). Synthetic scenes and invented lines only."""

import json

from conftest import PORT, TOKEN
from fleet_review import editor, pipeline, pipeline_state
from fleet_review.app import create_app
from fleet_review.media import Media
from fleet_review.runner import Runner
from test_app import CARD
from test_drop import S, confirm, drop, export, undo
from test_hand_stale import made, stale_items
from test_listen import make_client, room  # noqa: F401  (fixtures)
from test_mod_cards import reviewed
from test_names_app import app_data  # noqa: F401  (fixture)
from test_pipeline import ENV, Spawn, facts_at, go, hook, row, written

REST = ["ch1-s002", "ch1-s003"]


def real(data, store, spawn=None):
    """A chapter runner whose Pass 2 facts come from the files, every earlier step done."""
    spawn = spawn or Spawn()

    def facts(chapter):
        got = pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)
        return facts_at("pass2", pass2=got["pass2"])

    return pipeline.ChapterRunner(data, data / "table", facts, spawn=spawn, env=ENV), spawn


def named(spawn, kind="fleet-pass2"):
    argv = next(a for k, a, _ in spawn.calls if k == kind)
    return [argv[i + 1] for i, x in enumerate(argv) if x == "--scene"]


class During(Spawn):
    """Does `then` while the export runs, before the writing starts."""

    def __init__(self, then, **kw):
        super().__init__(**kw)
        self.then = then

    def __call__(self, argv, env, on_line, *, children):
        if "export" in argv:
            self.then()
        return super().__call__(argv, env, on_line, children=children)


# ---- writing the rest of the chapter ----
def test_the_run_names_only_the_scenes_still_to_write(data, store):
    written(data, "ch1-s001")  # by command: a machine's file with no saved inputs
    r, spawn = real(data, store)
    go(r, "pass2")
    assert named(spawn) == REST
    assert sorted(r._saved("ch1")["pass2"]["inputs"]) == REST  # s001 was not read by this run
    (data / "ch1" / "bible.json").write_text("{}", encoding="utf-8")
    got = pipeline_state.facts(data, "ch1", store, Runner(data, env={}), lambda s: False)["pass2"]
    assert got.items[0]["done"] == 1


def test_a_dropped_scene_is_not_in_the_run(client, data, store):
    written(data, "ch1-s001")
    assert drop(client).status_code == 200
    r, spawn = real(data, store)
    go(r, "pass2")
    assert named(spawn) == ["ch1-s003"]


def test_nothing_left_when_the_writing_starts_runs_no_writing(data, store):
    def all_written():
        for s in ("ch1-s001", *REST):
            written(data, s)

    r, spawn = real(data, store, During(all_written))
    go(r, "pass2")
    assert spawn.kinds() == ["export"]
    assert r._saved("ch1")["pass2"].get("inputs", {}) == {}


def test_a_line_lost_by_the_time_the_writing_starts_stops_it(data, store):
    line = {"scene": S, "event": "demo", "order": 1, "t": 40.0, "end": 41.0, "score": 0.9}
    lost = lambda: (data / "ch1" / "lines.json").write_text(
        json.dumps({"lines": [line]}), encoding="utf-8"
    )
    r, spawn = real(data, store, During(lost))
    got = go(r, "pass2")
    assert spawn.kinds() == ["export"]
    assert (got["status"], got["message"]) == ("failed", f"{S} has 1 line outside its borders.")


def test_the_progress_of_a_run_over_part_of_a_chapter_counts_the_chapter(data, store):
    written(data, "ch1-s001")
    lines = [hook("pass2", 0, 2, "ch1-s002"), hook("pass2", 1, 2, "ch1-s003")]
    r, spawn = real(data, store, Spawn(lines={"fleet-pass2": lines}, hold="fleet-pass2"))
    r.start("ch1", "pass2")
    assert spawn.reached.wait(5)
    got = row(r, "pass2")
    spawn.gate.set()
    r.join()
    assert (got["done"], got["total"]) == (2, 3)


# ---- names ----
def test_names_out_of_date_shut_pass_2(data, store):
    facts = lambda stale: pipeline_state.facts(
        data, "ch1", store, Runner(data, env={}), lambda s: False, lambda ch: stale
    )["pass2"]
    assert facts(False).shut is None
    assert facts(True).shut == {
        "scene": None,
        "why": "names.json is out of date: rewrite it on the Names page.",
    }


def test_the_app_tells_the_pipeline_when_names_json_is_out_of_date(app_data, store, monkeypatch):  # noqa: F811
    got = {}
    monkeypatch.setattr(pipeline, "for_app", lambda *a, **kw: got.update(kw))
    create_app(
        app_data, TOKEN, PORT, store=store, media=Media(app_data, run=lambda argv: None),
        table=app_data / "table", runner=Runner(app_data, env={}),
    )  # fmt: skip
    path = app_data / "ch1" / "names.json"
    path.write_text('{"chapter": "ch1", "speakers": []}', encoding="utf-8")
    assert got["stale_names"]("ch1") is True


def test_a_later_scene_still_knows_a_name_shown_in_a_dropped_one(make_client, room):  # noqa: F811
    c = make_client()

    def who():
        return [x["speaker"] for x in c.get(f"/api/scene/{S}/listen").json()["lines"]]

    before = who()
    assert "Wren" in before  # shown in ch1-s001
    assert drop(c, "ch1-s001").status_code == 200
    assert who() == before


def test_the_hand_made_check_reads_a_dropped_scene_too(make_client, room, monkeypatch):  # noqa: F811
    c = make_client()
    made(c, room)
    seen = []
    monkeypatch.setattr(editor, "is_stale", lambda ctx, *a: seen.append(ctx.order) or False)
    assert drop(c, "ch1-s003").status_code == 200
    stale_items(c)
    assert seen and "ch1-s003" in seen[-1]


# ---- the dropped scene's own files ----
def test_bring_back_leaves_every_exported_file_as_it_was_without_a_card_draft(client, data, store):
    reviewed(data, store)
    confirm(client, S)
    draft = data / S / "card-draft.json"
    draft.write_text(
        json.dumps({"producer": "card-v1/m", "frame_times": [12.0], "card": CARD}), encoding="utf-8"
    )
    assert client.post(f"/api/scene/{S}/card", json={"action": "accept"}).status_code == 200
    export(data)

    def files():
        found = [*(data / S).rglob("*"), *(data / "ch1" / "scene-cards").rglob("*")]
        return {
            p.relative_to(data).as_posix(): p.read_bytes()
            for p in found
            if p.is_file() and p != draft
        }

    before = files()
    assert f"{S}/card.json" in before and f"{S}/scene-card.json" in before
    draft.unlink()  # no current draft: export cannot write card.json again
    r = drop(client)
    export(data)
    undo(client, r)
    export(data)
    assert files() == before
