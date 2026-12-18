"""`fleet-review demo` (ADR 0047): made-up data that shows every queue reason, and nothing real."""

import json

import pytest
from fleet_review.demo import DemoError, build
from fleet_review.pages import status_of
from fleet_review.sources import load_card_draft, load_scenes
from fleet_review.state import build_queue, scene_views
from fleet_review.store import Store


@pytest.fixture
def calls():
    return []


@pytest.fixture
def fake_ffmpeg(calls):
    def run(argv):
        calls.append(argv)
        with open(argv[-1], "wb") as f:
            f.write(b"synthetic")

    return run


def test_demo_shows_every_queue_reason_and_status(tmp_path, fake_ffmpeg):
    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    store = Store(data / "review" / "corrections.db")
    scenes = load_scenes(data)
    drafts = {s.scene: d for s in scenes if (d := load_card_draft(data, s.scene))}
    queue = build_queue(scenes, store, drafts)
    kinds = {i.kind for i in queue if i.panel == "borders"}
    assert kinds == {"conflict", "neighbour", "stale", "low", "new"}  # every border reason
    assert {i.stage for i in queue if i.panel == "borders"} == {1, 2}
    assert any(i.panel == "card" for i in queue), "the card panel shows too"
    statuses = {status_of(v)[1] for v in scene_views(scenes, store).values()}
    assert {"confirmed", "conflict", "stale", "not reviewed"} <= statuses


def test_demo_has_one_leftover_with_a_spoken_line(tmp_path, fake_ffmpeg):
    # ADR 0090/0092: d1-s007 starts 8 s late, so 128-136 s is in no scene; the queue card shows its decision block
    from conftest import BASE, PORT, TOKEN
    from fastapi.testclient import TestClient
    from fleet_review import leftovers
    from fleet_review.app import create_app, decision_for
    from fleet_review.chapter import load_run

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    store = Store(data / "review" / "corrections.db")
    scenes = load_scenes(data)
    found = leftovers.all_leftovers(scenes, scene_views(scenes, store), store)
    assert [(x.address, x.before, x.after) for x in found["d1"]] == [
        ("128.000-136.000", "d1-s006", "d1-s007")
    ]
    lines = load_run(data / "d1", scenes[0].source_sha256).lines
    d = decision_for(found["d1"][0], scenes, scene_views(scenes, store), lines, has_table=True)
    assert d.spoken == "1 spoken line, from d1-s007's event"
    assert (d.before.scene, d.before.line, d.after.scene, d.after.line) == (
        "d1-s006",
        ("demo_006", 13),
        "d1-s007",
        ("demo_007", 14),
    )
    c = TestClient(create_app(data, TOKEN, PORT, table=data / "table"), base_url=BASE)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    (item,) = [i for i in c.get("/api/queue").json() if i["panel"] == "leftover"]
    assert (item["stage"], item["reason"]) == (3, "8 s after d1-s006 are in no scene.")
    store.close()


def test_the_demos_chapter_names_files_are_not_out_of_date(tmp_path, fake_ffmpeg):
    # the names page and the queue flag a file that differs from its view (review I2): the demo starts clean
    from fleet_review import names

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    store = Store(data / "review" / "corrections.db")
    chapters, by, captured, every = names.inputs(data, data / "table", load_scenes(data))
    views = names.build_views(names.current(store)[0], chapters, by, captured, every=every)
    assert views and all(names.on_disk(data, v) for v in views.values())


def test_demo_video_is_a_generated_test_pattern(tmp_path, fake_ffmpeg, calls):
    build(tmp_path / "demo", run=fake_ffmpeg)
    (argv,) = calls
    assert argv[argv.index("-f") + 1] == "lavfi" and "testsrc2" in argv[argv.index("-i") + 1]
    assert "rate=60" in argv[argv.index("-i") + 1], "the real source is 60 fps; so is the demo"


def test_demo_refuses_a_folder_that_is_not_a_demo(tmp_path, fake_ffmpeg):
    real = tmp_path / "footage"
    real.mkdir()
    (real / "keep.txt").write_text("not a demo", encoding="utf-8")
    with pytest.raises(DemoError):
        build(real, run=fake_ffmpeg)
    assert (real / "keep.txt").read_text(encoding="utf-8") == "not a demo"


def test_demo_refuses_a_file_as_its_folder(tmp_path, fake_ffmpeg):
    f = tmp_path / "notes.txt"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(DemoError):
        build(f, run=fake_ffmpeg)


def test_demo_refuses_links_inside_its_folder(tmp_path, fake_ffmpeg):
    # A shared temp folder: someone else's marker plus a link would make the demo write into their target.
    data, victim = tmp_path / "demo", tmp_path / "victim"
    data.mkdir()
    victim.mkdir()
    (data / ".fleet-review-demo").write_text("", encoding="utf-8")
    try:
        (data / "d1").symlink_to(victim, target_is_directory=True)
    except OSError:
        # Windows without the symlink right: a junction, which any user can make, does the same
        import _winapi

        _winapi.CreateJunction(str(victim), str(data / "d1"))
    with pytest.raises(DemoError):
        build(data, run=fake_ffmpeg)
    assert list(victim.iterdir()) == []


def test_demo_command_refuses_real_data_and_exits_2(tmp_path, capsys):
    from fleet_review import cli

    (tmp_path / "ch1").mkdir()
    assert cli.main(["demo", "--data", str(tmp_path), "--no-browser"]) == 2
    assert "not a demo folder" in capsys.readouterr().err


def test_demo_rebuild_starts_from_a_fresh_log_and_reuses_the_video(tmp_path, fake_ffmpeg, calls):
    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    store = Store(data / "review" / "corrections.db")
    store.add("d1-s006", "border.start", "set", 105.0)
    store.close()
    build(data, run=fake_ffmpeg)
    assert len(calls) == 1, "the video is made once"
    store = Store(data / "review" / "corrections.db")
    assert store.history("d1-s006") == []
    store.close()


def test_demo_rebuild_drops_the_last_runs_place_me_files(tmp_path, fake_ffmpeg):
    # the clicks' mirror and the --placed answers are the last run's state too, like the log (ADR 0080)
    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    for name in ("bible.places.json", "bible.placed.json"):
        (data / "d1" / name).write_text("{}", encoding="utf-8")
    build(data, run=fake_ffmpeg)
    assert not (data / "d1" / "bible.places.json").exists()
    assert not (data / "d1" / "bible.placed.json").exists()


def test_demo_has_a_chapter_run_with_invented_text_and_only_the_script_in_the_payload(
    tmp_path, fake_ffmpeg
):
    from conftest import BASE, PORT, TOKEN
    from fastapi.testclient import TestClient
    from fleet_review.app import create_app
    from fleet_review.demo import LINES

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    for name in ("d1/lines.json", "d1/heard.json", "d1/report.json",
                 "table/script-table.jsonl", "table/evt-timeline.jsonl"):  # fmt: skip
        assert (data / name).is_file(), name
    c = TestClient(create_app(data, TOKEN, PORT, table=data / "table"), base_url=BASE)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    r = c.get("/api/chapter/d1")
    body = r.json()
    assert body["notes"] == [] and len(body["lines"]) == len(LINES) == 17
    assert body["duration"] == 172.0
    assert [a for a in body["acceptance"] if a["start_out"] or a["end_out"]] == [
        {
            "scene": "d1-s003",
            "start_frames": -1,
            "end_frames": 4,
            "start_out": False,
            "end_out": True,
        }
    ]
    assert {s["scene"]: s["state"] for s in body["scenes"]} == {
        "d1-s001": "new", "d1-s002": "done", "d1-s003": "conflict", "d1-s004": "low",
        "d1-s005": "stale", "d1-s006": "new", "d1-s007": "neighbour", "d1-s008": "done",
    }  # fmt: skip
    assert sum(x["score"] < 0.6 for x in body["lines"]) == 4
    lines_json = (data / "d1" / "lines.json").read_text(encoding="utf-8")
    by_order = {x["order"]: x["text"] for x in body["lines"]}
    for _, order, *_, script, heard in LINES:
        # ADR 0093: the payload carries the script text, never the heard text; lines.json holds neither
        assert by_order[order] == script, order
        assert heard not in r.text and script not in lines_json, order
    event = next(
        x["event"] for x in body["lines"] if x["order"] == 3
    )  # a line is its event plus its order
    line = c.get(f"/api/chapter/d1/line/{event}/3").json()
    assert (line["event"], line["scene"], line["t"]) == (event, "d1-s002", 14.0)
    assert (line["script"], line["heard"]) == (
        "Morning came late to the square.",
        "morning came late to the square",
    )


def test_demo_serves_with_its_invented_table(tmp_path, monkeypatch):
    import uvicorn
    from fleet_review import app as app_module
    from fleet_review import cli

    seen: dict = {}
    monkeypatch.setattr(
        cli, "build_demo", lambda d: (d / "table").mkdir(parents=True, exist_ok=True)
    )
    monkeypatch.setattr(app_module, "create_app", lambda *a, **kw: seen.update(kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    assert cli.main(["demo", "--data", str(tmp_path / "demo"), "--no-browser"]) == 0
    assert seen["table"] == tmp_path / "demo" / "table"


def test_demo_video_has_a_tone_at_every_voice_time(tmp_path, fake_ffmpeg, calls):
    from fleet_review.demo import LINES, VIDEO

    build(tmp_path / "demo", run=fake_ffmpeg)
    (argv,) = calls
    assert VIDEO == "demo-tones.mp4" and argv[-1].endswith(VIDEO)
    assert any(a.startswith("sine=frequency=330") for a in argv)
    tones = argv[argv.index("-af") + 1]
    for _, _, t, end, *_ in LINES:
        assert f"between(t,{t:.3f},{end:.3f})" in tones
    assert ",0.25,0)'" in tones, "silent outside the voice spans, a tone inside"


def test_demo_rooms_follow_pass2s_rules(tmp_path, fake_ffmpeg):
    from fleet_review import listen, pass2rules
    from fleet_review.demo import LINES, UNPLACED

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    cfg = pass2rules.defaults()
    script = [x[5] for x in LINES] + [UNPLACED[2]]
    for scene, name in (
        ("d1-s001", "pass2-draft.json"),
        ("d1-s002", "pass2-draft.json"),
        ("d1-s002", "pass2.json"),
    ):
        doc = listen.load_doc(data / scene / name, machine=name == "pass2.json")
        problems = pass2rules.validate(
            pass2rules.as_doc(listen.texts_of(doc)),
            [pass2rules.key_of(e["event"], e["order"]) for e in doc["lines"]],
            {},
            ["Bram", "Ilse"],
            script,
            cfg,
        )
        assert problems == [], (scene, name, problems)
    made = listen.load_doc(data / "d1-s002" / "pass2.json", machine=True)
    assert made["producer"] == "fleet-pass2"  # what pass 2 writes
    movie = listen.load_doc(data / "d1-s001" / "pass2-draft.json", machine=False)
    assert [(e["order"], e["at"], e["gap"]) for e in movie["lines"]] == [
        (1, 6.2, 1.3),
        (2, 10.0, 2.0),
    ]
    over = [f for f in movie["flags"] if f["flag"] == "gap-overflow"]
    assert len(over) == 1 and len(over[0]["reasons"]) == 1
    assert over[0]["reasons"][0].startswith("line demo_001:1: ")
    evt = listen.load_doc(data / "d1-s002" / "pass2-draft.json", machine=False)
    assert [(e["order"], e["shots"], e["occurrence"]) for e in evt["lines"]] == [
        (3, [2], 1),
        (4, [3], 1),
    ]  # orders 3 and 5 are Ilse's: 3 is her first played line in this event


def test_demo_has_one_v2_scene_that_passes_pass2s_v2_rules_beside_the_v1_ones(
    tmp_path, fake_ffmpeg
):
    from fleet_review import listen, pass2rules
    from fleet_review.demo import LINES, V2_SCENE

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    doc = listen.load_doc(data / V2_SCENE / "pass2-draft.json", machine=False)
    assert doc["schema"] == "pass2-v2" and listen.is_v2(doc)
    assert [(e["id"], e.get("importance")) for e in doc["entries"]] == [
        ("orientation", "essential"), ("box:demo_003:6", "detail"), ("silent:1", "essential"),
    ]  # fmt: skip
    script = [x[5] for x in LINES]
    skeleton = [{k: v for k, v in e.items() if k not in ("brief", "full")
                 and not (k == "importance" and e["type"] in pass2rules.PROPOSES)} for e in doc["entries"]]  # fmt: skip
    checks = pass2rules.Checks(
        ["Bram", "Ilse"], {e["id"]: [] for e in doc["entries"]}, script, ["demo_003"], []
    )
    answer = [{k: e[k] for k in ("id", "brief", "full", "importance") if k in e and e["type"] in pass2rules.PROPOSES
               or k in ("id", "brief", "full")} for e in doc["entries"]]  # fmt: skip
    got = pass2rules.validate_answer(
        {"entries": answer}, "evt", skeleton, checks, pass2rules.defaults()
    )
    assert got == [], got
    v1 = listen.load_doc(data / "d1-s002" / "pass2-draft.json", machine=False)
    assert not listen.is_v2(v1), "the v1 scenes stay v1"


def test_demo_room_has_one_unplaced_unvoiced_line(tmp_path, fake_ffmpeg):
    from conftest import BASE, PORT, TOKEN
    from fastapi.testclient import TestClient
    from fleet_review.app import create_app

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    c = TestClient(create_app(data, TOKEN, PORT, table=data / "table"), base_url=BASE)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    p = c.get("/api/scene/d1-s002/listen").json()
    assert [(u["order"], u["voiced"], u["speaker"]) for u in p["unplaced"]] == [(6, False, "Bram")]
    assert [x["speaker"] for x in p["lines"]] == ["Ilse", "Bram", "Ilse"]  # from d1/names.json
    assert [x["occurrence"] for x in p["lines"]] == [1, 1, 2]
    assert p["draft"]["producer"] == "hand" and p["machine"]["model"] == "demo-model"
    assert len(p["shots"]) == 3


def test_demo_resets_the_tuned_numbers(tmp_path, fake_ffmpeg):
    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    (data / "review" / "pass2-config.json").write_text('{"snap_t": 2.0}', encoding="utf-8")
    (data / "review" / "speech-rate.json").write_text("{}", encoding="utf-8")
    (data / "review" / "speech-rate.prev.json").write_text("{}", encoding="utf-8")
    build(data, run=fake_ffmpeg)
    # the tuned T is gone; the demo keeps its movie's two short cues (ADR 0114), which its pages and checks walk through
    assert json.loads((data / "review" / "pass2-config.json").read_text(encoding="utf-8")) == {
        "cue_min_chars": 0
    }
    assert not (data / "review" / "speech-rate.json").exists()
    assert not (data / "review" / "speech-rate.prev.json").exists()


def test_demo_d1_s003_ships_a_pass2_v2_draft_the_room_can_mark_reviewed(tmp_path, fake_ffmpeg):
    from conftest import BASE, PORT, TOKEN
    from fastapi.testclient import TestClient
    from fleet_review.app import create_app

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    c = TestClient(create_app(data, TOKEN, PORT, table=data / "table"), base_url=BASE)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    p = c.get("/api/scene/d1-s003/listen").json()
    assert p["machine"]["schema"] == "pass2-v2" and p["machine"]["model"] == "demo-model"
    html = c.get("/scene/d1-s003/listen").text
    assert "id=primary class='btn p'" in html and ">not reviewed<" in html


def test_demo_shows_the_model_agreement_table_without_touching_the_queue(tmp_path, fake_ffmpeg):
    # UI review I-2: an invented agreement fixture, so the queue's table renders and capture.mjs can show it. Its
    # model and prompt are no demo pass 2's, so no scene's queue reason changes.
    from conftest import BASE, PORT, TOKEN
    from fastapi.testclient import TestClient
    from fleet_review.app import create_app

    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    c = TestClient(create_app(data, TOKEN, PORT, table=data / "table"), base_url=BASE)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    html = c.get("/?view=all").text  # the list view holds it (ADR 0092)
    table = html[html.index("<table class=agreement>") :]
    assert "<td>demo-model-old</td><td>pass2-v1</td>" in table and "not yet" in table
    assert table.count("<tr><td>") == 2  # a trusted pair and one not yet trusted
    # the reference scene has no pass 2 of its own, so the fixture adds no importance or model-trust item for it; its
    # one pass 2 item is the demo's failed answer, which sends the scene to the editor (ADR 0100, ruling P6)
    items = [
        i for i in c.get("/api/queue").json() if i["scene"] == "d1-s001" and i["panel"] == "pass2"
    ]
    assert [(i["reason"], i["url"]) for i in items] == [
        ("Pass 2 could not write this scene.", "/scene/d1-s001/edit")
    ]


def test_the_demo_has_a_names_record_migrated_from_d1(tmp_path, fake_ffmpeg):
    from fleet_review import names
    from fleet_review.store import Store

    build(tmp_path / "d", run=fake_ffmpeg)
    store = Store(tmp_path / "d" / "review" / "corrections.db")
    rec, row = names.current(store)
    assert row.producer == "names-migrate" and {r["speaker"] for r in rec["speakers"]} >= {
        "Ilse",
        "Bram",
    }
    assert names.record_path(tmp_path / "d").is_file()
    store.close()
    build(
        tmp_path / "d", run=fake_ffmpeg
    )  # a rebuild starts from a fresh log and record, not the last run's
    store = Store(tmp_path / "d" / "review" / "corrections.db")
    assert names.current(store)[1].producer == "names-migrate"
    store.close()


def test_the_demo_ships_a_failed_answer_for_the_movie(tmp_path, fake_ffmpeg):
    # ADR 0100: the scene editor's demo starts from it; invented text, codes only in problems
    data = tmp_path / "demo"
    build(data, run=fake_ffmpeg)
    doc = json.loads((data / "d1-s001" / "pass2.failed.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "pass2-failed-v1" and doc["scene"] == "d1-s001"
    assert [e["id"] for e in doc["entries"]] == ["card", "silent:1", "silent:2", "recap"]
    assert all(set(p) == {"id", "code"} for p in doc["problems"])
