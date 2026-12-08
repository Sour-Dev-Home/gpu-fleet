"""The chapter view (ADR 0051, 0093). Invented lines only. "SECRET heard" and "SECRET wrong scene" mark text that must
never reach the chapter payload; the script text does since ADR 0093 (the scene panel lists it)."""

import json

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review.app import create_app
from fleet_review.chapter import BAND
from fleet_review.media import Media
from fleet_review.sources import load_scenes

LINES = [
    {
        "scene": "ch1-s002",
        "event": "e01_007_001",
        "order": 7,
        "t": 12.0,
        "end": 14.5,
        "score": 0.91,
    },
    {
        "scene": "ch1-s002",
        "event": "e01_007_001",
        "order": 8,
        "t": 20.0,
        "end": 22.0,
        "score": 0.52,
    },
    {"scene": "ch1-s003", "event": "e01_008_001", "order": 9, "t": 41.0, "end": 44.0, "score": 0.6},
]
HEARD = {
    "e01_007_001:7": "SECRET heard seven",
    "e01_007_001:8": "SECRET heard eight",
    "e01_008_001:9": "SECRET heard nine",
}
VS = [
    {"scene": "ch1-s002", "start_frames": 2, "end_frames": -2},
    {"scene": "ch1-s003", "start_frames": 3, "end_frames": 0},
]


def write_run(data, *, lines=LINES, heard=HEARD, vs=VS, sha=None):
    sha = sha or load_scenes(data)[0].source_sha256
    d = data / "ch1"
    (d / "lines.json").write_text(json.dumps({"chapter": "ch1", "lines": lines}), encoding="utf-8")
    (d / "heard.json").write_text(
        json.dumps({"chapter": "ch1", "source_sha256": sha, "heard": heard}), encoding="utf-8"
    )
    (d / "report.json").write_text(
        json.dumps({"chapter": "ch1", "source_sha256": sha, "scenes": 3, "vs_confirmed": vs}),
        encoding="utf-8",
    )


def write_table(path):
    path.mkdir()
    rows = [
        {"scene": "e01_007_001", "source": "evt", "order": 7, "text": "SECRET script seven",
         "voice": True, "startFrame": 10},
        # the same order in another scene comes first: the lookup must match the scene too
        {"scene": "e01_999_001", "source": "evt", "order": 8, "text": "SECRET wrong scene",
         "voice": True, "startFrame": 0},
        {"scene": "e01_007_001", "source": "evt", "order": 8, "text": "SECRET script eight",
         "voice": True, "startFrame": 40},
    ]  # fmt: skip
    (path / "script-table.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n\n", encoding="utf-8"
    )
    (path / "evt-timeline.jsonl").write_text("", encoding="utf-8")
    return path


@pytest.fixture
def make_client(data, store):
    def make(table=None):
        def run(argv):
            with open(argv[-1], "wb") as f:
                f.write(b"stand-in jpeg")

        c = TestClient(
            create_app(data, TOKEN, PORT, store=store, media=Media(data, run=run), table=table),
            base_url=BASE,
            raise_server_exceptions=False,
        )
        assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
        return c

    return make


def test_chapter_payload_has_the_contract_shape_and_the_script_text(make_client, data):
    # ADR 0093 amends 0051 (maintainer, 2026-12-07): the scene panel lists each line's script text, so the payload
    # carries it, matched on event and order; heard text stays one line per request
    write_run(data)
    r = make_client(write_table(data / "table")).get("/api/chapter/ch1")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {
        "chapter", "duration", "scenes", "lines", "choices", "acceptance", "notes",
        "leftovers", "skipped",
    }  # fmt: skip
    assert body["leftovers"] == [] and body["skipped"] == []
    assert body["chapter"] == "ch1" and body["duration"] == 50.0 and body["notes"] == []
    assert [s["scene"] for s in body["scenes"]] == ["ch1-s001", "ch1-s002", "ch1-s003"]
    assert set(body["scenes"][1]) == {
        "scene", "kind", "start", "end", "state", "reason", "confidence", "cuts", "events",
    }  # fmt: skip
    assert body["scenes"][1]["cuts"] == [15.0, 20.0]
    assert body["scenes"][1]["events"] == [{"t": 30.0, "code": "Wp__"}]
    assert [set(x) for x in body["lines"]] == [
        {"scene", "event", "order", "t", "end", "score", "text"}
    ] * 3
    assert [x["text"] for x in body["lines"]] == [
        "SECRET script seven",
        "SECRET script eight",
        None,
    ]
    assert "SECRET heard" not in r.text and "SECRET wrong scene" not in r.text


def test_chapter_payload_without_a_table_has_no_text(make_client, data):
    write_run(data)
    body = make_client().get("/api/chapter/ch1").json()
    assert [x["text"] for x in body["lines"]] == [None, None, None]
    assert "SECRET" not in json.dumps(body)


def test_strip_states_follow_the_queue_untouched(make_client):
    scenes = {s["scene"]: s for s in make_client().get("/api/chapter/ch1").json()["scenes"]}
    new = ("new", "Nobody has checked these borders yet.")
    assert (scenes["ch1-s001"]["state"], scenes["ch1-s001"]["reason"]) == new
    assert (scenes["ch1-s002"]["state"], scenes["ch1-s002"]["reason"]) == new
    assert (scenes["ch1-s003"]["state"], scenes["ch1-s003"]["reason"]) == (
        "low",
        "The machine is unsure here: 2 predicted cuts unmatched.",
    )


def test_strip_states_confirmed_and_neighbour(make_client, data, store):
    sha = load_scenes(data)[1].sha256
    store.add("ch1-s002", "border.start", "confirm", 10.0, based_on=sha)
    store.add("ch1-s002", "border.end", "set", 29.0, based_on=sha)
    scenes = {s["scene"]: s for s in make_client().get("/api/chapter/ch1").json()["scenes"]}
    assert (scenes["ch1-s002"]["state"], scenes["ch1-s002"]["reason"]) == ("done", "confirmed")
    assert scenes["ch1-s002"]["end"] == 29.0  # the effective border, not the machine's 30.0
    assert scenes["ch1-s003"]["state"] == "neighbour"
    assert scenes["ch1-s003"]["reason"] == (
        "You moved ch1-s002's end by -1.0 s, so this start may need to follow."
    )


def test_strip_states_conflict(make_client, data, store):
    s = load_scenes(data)
    store.add("ch1-s002", "border.end", "set", 35.0, based_on=s[1].sha256)
    store.add("ch1-s003", "border.start", "set", 32.0, based_on=s[2].sha256)
    scenes = {x["scene"]: x for x in make_client().get("/api/chapter/ch1").json()["scenes"]}
    assert scenes["ch1-s002"]["state"] == "conflict"
    assert scenes["ch1-s002"]["reason"] == (
        "Two saves disagree: ch1-s003 now starts at 0:32, before this scene ends at 0:35."
    )


def test_strip_states_stale(make_client, store):
    store.add(
        "ch1-s003", "border.start", "set", 31.0, based_on="0" * 64
    )  # made against old borders
    scenes = {x["scene"]: x for x in make_client().get("/api/chapter/ch1").json()["scenes"]}
    assert scenes["ch1-s003"]["state"] == "stale"


def test_duration_is_the_largest_scene_or_line_end(make_client, data):
    write_run(data, lines=[*LINES, {**LINES[2], "order": 10, "t": 52.0, "end": 55.5}])
    assert make_client().get("/api/chapter/ch1").json()["duration"] == 55.5


def _shorten(data, store, scene, target, value):
    sha = next(s for s in load_scenes(data, store) if s.scene == scene).sha256
    store.add(scene, target, "set", value, based_on=sha)


def test_payload_lists_leftovers_with_their_neighbours_and_urls(make_client, data, store):
    _shorten(data, store, "ch1-s002", "border.end", 25.0)  # leftover 25..30 between s002 and s003
    body = make_client().get("/api/chapter/ch1").json()
    assert body["leftovers"] == [
        {
            "start": 25.0,
            "end": 30.0,
            "url": "/leftover/ch1/25.000-30.000",
            "before": "ch1-s002",
            "after": "ch1-s003",
        }
    ]
    assert body["skipped"] == []


def test_duration_includes_a_leftover_at_the_end(make_client, data, store):
    write_run(data)
    _shorten(data, store, "ch1-s003", "border.end", 45.0)  # leftover 45..50, past every line
    body = make_client().get("/api/chapter/ch1").json()
    assert [x["start"] for x in body["leftovers"]] == [45.0]
    assert body["duration"] == 50.0


def test_payload_lists_skipped_stretches_of_this_chapter(make_client, data, store):
    _shorten(data, store, "ch1-s002", "border.end", 25.0)
    sha = load_scenes(data, store)[0].source_sha256
    store.add(
        "ch1-x001",
        "leftover",
        "set",
        {"chapter": "ch1", "as": "skip", "start": 25.0, "end": 30.0, "source_sha256": sha},
        based_on=sha,
        producer="fleet-review",
    )
    body = make_client().get("/api/chapter/ch1").json()
    assert body["leftovers"] == []
    assert body["skipped"] == [{"id": "ch1-x001", "start": 25.0, "end": 30.0}]


@pytest.mark.parametrize(
    ("start", "end", "start_out", "end_out"),
    [(2, -2, False, False), (3, 0, True, False), (0, -3, False, True)],
)
def test_acceptance_marks_frames_outside_the_band(
    make_client, data, start, end, start_out, end_out
):
    assert BAND == 2  # ADR 0051: ±2 frames
    write_run(data, vs=[{"scene": "ch1-s002", "start_frames": start, "end_frames": end}])
    (row,) = make_client().get("/api/chapter/ch1").json()["acceptance"]
    assert row == {
        "scene": "ch1-s002",
        "start_frames": start,
        "end_frames": end,
        "start_out": start_out,
        "end_out": end_out,
    }


def test_a_chapter_without_a_run_shows_the_strip_with_a_note(make_client):
    c = make_client()
    body = c.get("/api/chapter/ch1").json()
    assert len(body["scenes"]) == 3
    assert body["lines"] == [] and body["acceptance"] is None
    assert body["notes"] == ["no segmenter run yet"]
    assert c.get("/api/chapter/ch1/line/e01_007_001/7").status_code == 404


def test_the_chapter_page_renders_with_a_corrupt_heard_json(make_client, data):
    write_run(data)
    sha = load_scenes(data)[0].source_sha256
    (data / "ch1" / "heard.json").write_text(
        json.dumps({"source_sha256": sha, "heard": 5}), encoding="utf-8"
    )
    c = make_client()
    assert c.get("/api/chapter/ch1").status_code != 200  # the data API reports the bad file
    r = c.get("/chapter/ch1")
    assert r.status_code == 200 and "Chapter ch1" in r.text and "of footage" in r.text


def test_zero_lines_is_an_empty_plot_not_an_error(make_client, data):
    write_run(data, lines=[])
    c = make_client()
    body = c.get("/api/chapter/ch1").json()
    assert body["lines"] == [] and body["notes"] == [] and body["duration"] == 50.0
    assert c.get("/api/chapter/ch1/line/e01_007_001/7").status_code == 404


def test_files_from_a_run_on_another_video_are_ignored(make_client, data):
    write_run(data, sha="f" * 64)
    c = make_client()
    body = c.get("/api/chapter/ch1").json()
    assert body["acceptance"] is None
    assert body["notes"] == [
        "heard.json is from a run on another video; ignored",
        "report.json is from a run on another video; ignored",
    ]
    assert len(body["lines"]) == 3  # lines.json has no hash: trusted with borders.json (same run)
    assert c.get("/api/chapter/ch1/line/e01_007_001/7").json()["heard"] is None


def test_line_detail_has_script_and_heard_text(make_client, data):
    write_run(data)
    r = make_client(write_table(data / "table")).get("/api/chapter/ch1/line/e01_007_001/8")
    assert r.json() == {
        "event": "e01_007_001",
        "order": 8,
        "scene": "ch1-s002",
        "t": 20.0,
        "score": 0.52,
        "script": "SECRET script eight",
        "heard": "SECRET heard eight",
    }


def test_line_without_table_has_no_script(make_client, data):
    write_run(data)
    body = make_client().get("/api/chapter/ch1/line/e01_007_001/7").json()
    assert body["script"] is None and body["heard"] == "SECRET heard seven"


def test_line_missing_from_the_table_has_no_script(make_client, data):
    write_run(data)
    body = (
        make_client(write_table(data / "table")).get("/api/chapter/ch1/line/e01_008_001/9").json()
    )
    assert body["script"] is None and body["heard"] == "SECRET heard nine"


@pytest.mark.parametrize(
    "path",
    [
        "/api/chapter/ch1/line/e01_007_001/99",
        "/api/chapter/ch1/line/e01_007_001/-1",
        "/api/chapter/ch1/line/e01_008_001/7",  # order 7 exists, but in another event
        "/api/chapter/ch1/line/e01_999_001/8",  # the table has this event and order; lines.json does not
        "/api/chapter/ch1/line/..%2F..%2Fx/7",
    ],
)
def test_an_event_and_order_not_in_lines_json_is_404(make_client, data, path):
    write_run(data)
    assert make_client(write_table(data / "table")).get(path).status_code == 404


def test_an_order_must_be_a_number(make_client, data):
    write_run(data)
    assert make_client().get("/api/chapter/ch1/line/e01_007_001/seven").status_code == 422


def test_lines_sharing_an_order_in_different_events_each_get_their_own_text(make_client, data):
    # the script table's order may repeat across scenes: a line is its event plus its order
    lines = [
        {"scene": "ch1-s002", "event": "e01_007_001", "order": 1, "t": 12.0, "end": 13.0, "score": 0.9},
        {"scene": "ch1-s003", "event": "e01_008_001", "order": 1, "t": 41.0, "end": 42.0, "score": 0.8},
    ]  # fmt: skip
    write_run(
        data,
        lines=lines,
        heard={"e01_007_001:1": "SECRET heard first", "e01_008_001:1": "SECRET heard second"},
    )
    table = data / "table2"
    table.mkdir()
    rows = [
        {"scene": "e01_007_001", "source": "evt", "order": 1, "text": "SECRET script first",
         "voice": True, "startFrame": 10},
        {"scene": "e01_008_001", "source": "evt", "order": 1, "text": "SECRET script second",
         "voice": True, "startFrame": 10},
    ]  # fmt: skip
    (table / "script-table.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    (table / "evt-timeline.jsonl").write_text("", encoding="utf-8")
    c = make_client(table)
    first = c.get("/api/chapter/ch1/line/e01_007_001/1").json()
    second = c.get("/api/chapter/ch1/line/e01_008_001/1").json()
    assert (first["script"], first["heard"], first["scene"]) == (
        "SECRET script first", "SECRET heard first", "ch1-s002",
    )  # fmt: skip
    assert (second["script"], second["heard"], second["scene"]) == (
        "SECRET script second", "SECRET heard second", "ch1-s003",
    )  # fmt: skip


@pytest.mark.parametrize("chapter", ["ch9", "review", "stray", "%2e%2e", "ch1-s002"])
def test_only_loaded_chapters_are_served(make_client, data, chapter):
    # "review" holds corrections.db; "stray" has run files but no borders.json: neither is a chapter
    (data / "stray").mkdir()
    (data / "stray" / "lines.json").write_text(json.dumps({"lines": LINES}), encoding="utf-8")
    c = make_client()
    for path in (f"/api/chapter/{chapter}", f"/api/chapter/{chapter}/line/e01_007_001/7"):
        assert c.get(path).status_code == 404, path


def test_chapter_routes_need_the_token(data, store):
    write_run(data)
    c = TestClient(create_app(data, TOKEN, PORT, store=store), base_url=BASE)
    for path in ("/api/chapter/ch1", "/api/chapter/ch1/line/e01_007_001/7"):
        assert c.get(path).status_code == 403, path


def test_a_malformed_lines_file_is_a_500_naming_it(make_client, data):
    (data / "ch1" / "lines.json").write_text("[1", encoding="utf-8")
    r = make_client().get("/api/chapter/ch1")
    assert r.status_code == 500 and "lines.json" in r.text


def test_chapter_page_is_served_for_a_loaded_chapter(make_client, data):
    r = make_client().get("/chapter/ch1")
    assert r.status_code == 200 and "data-chapter='ch1'" in r.text and "data-table='0'" in r.text
    assert "data-table='1'" in make_client(write_table(data / "table")).get("/chapter/ch1").text


def test_chapter_page_counts_coverage_and_leftovers(make_client, data, store):
    _shorten(data, store, "ch1-s002", "border.end", 25.0)  # 5 s of 50 in no scene
    text = make_client().get("/chapter/ch1").text
    assert "scenes cover 90% of it." in text and "1 leftover (5 s)." in text
    assert "class='pill todo'>4 to review<" in text  # 3 scenes + the leftover
    assert "all confirmed" not in text


def test_chapter_page_carries_the_queue_decision_block_per_leftover(make_client, data, store):
    _shorten(data, store, "ch1-s002", "border.end", 25.0)
    text = make_client().get("/chapter/ch1").text
    tpl = text[text.index("<template class=lo-tpl") : text.index("</template>")]
    assert "data-address='25.000-30.000'" in tpl
    assert "src='/media/leftover/ch1/25.000-30.000/preview'" in tpl
    assert "data-choice=before" in tpl and "data-choice=skip" in tpl and "data-skip" in tpl
    assert "class='btn p'" not in tpl  # four equal choices, none primary
    assert "&quot;leftover&quot;" in tpl  # the skip key, JSON in an attribute


def test_the_chapter_template_key_is_the_queue_key(make_client, data, store):
    import html as h
    import json as j

    _shorten(data, store, "ch1-s002", "border.end", 25.0)
    c = make_client()
    text = c.get("/chapter/ch1").text
    raw = text.split("<template class=lo-tpl")[1].split("data-key='")[1].split("'")[0]
    key = j.loads(h.unescape(raw))
    assert key in [i["key"] for i in c.get("/api/queue").json() if i["panel"] == "leftover"]


def test_chapter_page_review_next_goes_to_the_leftover_when_no_scene_is_left(
    make_client, data, store
):
    _shorten(data, store, "ch1-s002", "border.end", 25.0)
    c = make_client()
    for s in load_scenes(data, store):
        r = c.post(f"/api/scene/{s.scene}/borders", json={"action": "confirm"})
        assert r.status_code == 200
    text = c.get("/chapter/ch1").text
    assert "href='/leftover/ch1/25.000-30.000'" in text and "Review next →" in text
    assert "1 to review" in text


@pytest.mark.parametrize("chapter", ["ch9", "review", "stray", "%2e%2e"])
def test_chapter_page_is_404_for_an_unknown_chapter(make_client, data, chapter):
    (data / "stray").mkdir()
    (data / "stray" / "lines.json").write_text(json.dumps({"lines": LINES}), encoding="utf-8")
    assert make_client().get(f"/chapter/{chapter}").status_code == 404


def test_chapter_page_needs_the_token(data, store):
    c = TestClient(create_app(data, TOKEN, PORT, store=store), base_url=BASE)
    assert c.get("/chapter/ch1").status_code == 403


def test_queue_links_the_chapter_page(make_client):
    assert "href='/chapter/ch1'" in make_client().get("/").text


def test_scene_page_takes_a_moment_and_refuses_non_finite_ones(make_client):
    c = make_client()
    assert "data-at='12.500'" in c.get("/scene/ch1-s002?at=12.5").text
    for bad in ("nan", "inf", "-inf"):
        assert c.get(f"/scene/ch1-s002?at={bad}").status_code == 400, bad


def test_chapter_script_is_served(make_client):
    r = make_client().get("/static/chapter.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")


def test_the_header_counts_a_leftover_and_the_page_has_no_rail(make_client, data, store):
    # the To do rail is gone (ADR 0093): the leftover is in the header count and in its panel template
    _shorten(data, store, "ch1-s002", "border.end", 25.0)
    text = make_client().get("/chapter/ch1").text
    assert "class=rail" not in text and "class=todo" not in text
    assert "href='/leftover/ch1/25.000-30.000'>Open leftover</a>" in text
