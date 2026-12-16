"""The queue over HTTP (ADR 0092): stages, skips, leftover and describe-again items, progress."""

import os
import time

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import runner as R
from fleet_review.app import create_app
from fleet_review.media import Media
from fleet_review.sources import load_scenes

FIELDS = {"scene", "panel", "stage", "reason", "url", "kind", "skipped", "editable", "key"}


def sha_of(data, store, scene):
    return next(s for s in load_scenes(data, store) if s.scene == scene).sha256


def queue(client):
    r = client.get("/api/queue")
    assert r.status_code == 200
    return r.json()


def skip(client, k, on=True):
    return client.post("/api/queue/skip", json={"key": k, "on": on})


def test_items_carry_stage_and_kind_and_no_rank(client):
    q = queue(client)
    assert q and all(set(i) == FIELDS for i in q)
    assert [(i["scene"], i["stage"], i["kind"]) for i in q] == [
        ("ch1-s001", 2, "new"),
        ("ch1-s002", 2, "new"),
        ("ch1-s003", 2, "low"),
    ]


def test_items_carry_their_skip_key(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    q = queue(client)
    assert all(i["key"] == [i["panel"], i["scene"], i["url"] or ""] for i in q)
    assert ["borders", "ch1-s001", ""] in [i["key"] for i in q]
    assert ["leftover", "ch1-s002", "/leftover/ch1/25.000-30.000"] in [i["key"] for i in q]
    (lo,) = [i for i in q if i["panel"] == "leftover"]
    assert skip(client, lo["key"]).status_code == 200  # the key as served is the key the skip takes


def test_skip_sends_an_item_to_the_end_of_its_stage_and_back(client):
    k = ["borders", "ch1-s001", ""]
    r = skip(client, k)
    assert r.status_code == 200 and r.json() == {"skipped": True}
    q = queue(client)
    assert [(i["scene"], i["skipped"]) for i in q] == [
        ("ch1-s002", False),
        ("ch1-s003", False),
        ("ch1-s001", True),
    ]
    r = skip(client, k, on=False)
    assert r.status_code == 200 and r.json() == {"skipped": False}
    assert [i["scene"] for i in queue(client)] == ["ch1-s001", "ch1-s002", "ch1-s003"]


@pytest.mark.parametrize(
    "body",
    [
        {"key": ["borders", "ch1-s009", ""], "on": True},  # not in the queue
        {"key": ["borders", "ch1-s001", ""], "on": False},  # never skipped
        {"key": ["borders", "ch1-s001"], "on": True},
        {"key": ["borders", "ch1-s001", None], "on": True},
        {"key": "borders", "on": True},
        {"key": ["borders", "ch1-s001", ""], "on": "yes"},
        {"key": ["borders", "ch1-s001", ""]},
    ],
)
def test_a_bad_skip_is_400(client, body):
    assert client.post("/api/queue/skip", json=body).status_code == 400
    assert not any(i["skipped"] for i in queue(client))


def test_a_file_problem_cannot_be_skipped(client, data):
    (data / "ch1" / "bible.draft.json").write_text("{not json", encoding="utf-8")
    (p,) = [i for i in queue(client) if i["stage"] == 0]
    assert skip(client, [p["panel"], p["scene"], p["url"]]).status_code == 400


def test_next_honours_a_skip(client):
    assert skip(client, ["borders", "ch1-s001", ""]).status_code == 200
    r = client.get("/next", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/scene/ch1-s002#borders"


def test_next_passes_over_a_file_problem(client, data):
    (data / "ch1" / "bible.draft.json").write_text("{not json", encoding="utf-8")
    q = queue(client)
    assert (q[0]["stage"], q[0]["kind"], q[0]["panel"]) == (0, "problem", "bible")
    assert q[0]["reason"].startswith("Can't read: bible.draft.json does not parse")
    r = client.get("/next", follow_redirects=False)
    assert r.headers["location"] == "/scene/ch1-s001#borders"


def test_a_skip_ends_when_the_item_leaves_the_queue(client, data, store):
    assert skip(client, ["borders", "ch1-s001", ""]).status_code == 200
    for k, v in (("start", 0.0), ("end", 10.0)):
        store.add("ch1-s001", f"border.{k}", "confirm", v, based_on=sha_of(data, store, "ch1-s001"))
    queue(client)  # ch1-s001 has left the queue: its skip is forgotten
    store.add(
        "ch1-s001", "border.end", "set", 9.0, based_on="an older segmenter run"
    )  # back, stale
    (i,) = [i for i in queue(client) if i["scene"] == "ch1-s001"]
    assert not i["skipped"]


def test_a_leftover_item(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    (i,) = [i for i in queue(client) if i["panel"] == "leftover"]
    assert i == {
        "scene": "ch1-s002",
        "panel": "leftover",
        "stage": 3,
        "reason": "5 s after ch1-s002 are in no scene.",
        "url": "/leftover/ch1/25.000-30.000",
        "kind": "leftover",
        "skipped": False,
        "editable": False,
        "key": ["leftover", "ch1-s002", "/leftover/ch1/25.000-30.000"],
    }


def test_leftover_before_the_first_scene_sorts(client, data, store):
    store.add("ch1-s001", "border.start", "set", 4.0, based_on=sha_of(data, store, "ch1-s001"))
    q = queue(client)
    (i,) = [i for i in q if i["panel"] == "leftover"]
    assert (i["scene"], i["reason"]) == ("ch1-s001", "4 s before ch1-s001 are in no scene.")
    assert q[-1] == i


class FakeRunner:
    """Only what the queue asks of a runner: its job types and each one's state."""

    def __init__(self, state="done"):
        self.types = {"pass1": R.TYPES["pass1"]}
        self.state = state
        self.env, self.read_token, self.busy = {}, lambda project: "", list

    def snapshot(self, scene, type_name):
        return {"type": type_name, "state": self.state}

    def close(self):
        pass


def runner_client(data, store, runner):
    app = create_app(
        data, TOKEN, PORT, store=store, media=Media(data, run=lambda argv: None), runner=runner
    )
    c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


def confirm_s002_by_a_join(client, data, store):
    sha = sha_of(data, store, "ch1-s002")
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha)
    store.add("ch1-s002", "border.start", "confirm", 10.0, based_on=sha)
    r = client.post("/api/leftover/ch1/25.000-30.000", json={"action": "before"})
    assert r.status_code == 200
    return r.json()["recorded"][0]


def results(data, age):
    folder = data / "ch1-s002" / "pass1"
    folder.mkdir(parents=True)
    f = folder / "x.json"
    f.write_text("{}", encoding="utf-8")
    t = time.time() + age
    os.utime(f, (t, t))
    return f


def run_items(client):
    return [i for i in queue(client) if i["panel"] == "run-pass1"]


def test_not_run_sentence(data, store):
    c = runner_client(data, store, FakeRunner("none"))
    for k, v in (("start", 10.0), ("end", 30.0)):
        store.add("ch1-s002", f"border.{k}", "confirm", v, based_on=sha_of(data, store, "ch1-s002"))
    (i,) = run_items(c)
    assert (i["scene"], i["stage"], i["kind"]) == ("ch1-s002", 4, "not-run")
    assert i["reason"] == "The borders are confirmed; pass 1 has not run on this scene yet."


def test_describe_again_after_a_join(data, store):
    c = runner_client(data, store, FakeRunner("done"))
    f = results(data, -3600)
    join = confirm_s002_by_a_join(c, data, store)
    (i,) = run_items(c)
    assert (i["scene"], i["stage"], i["kind"]) == ("ch1-s002", 4, "not-run")
    assert i["reason"] == "Described before the leftover was joined; pass 1 has to run again."
    t = time.time() + 3600
    os.utime(f, (t, t))  # pass 1 ran again after the join
    assert run_items(c) == []
    os.utime(f, (t - 7200, t - 7200))
    assert len(run_items(c)) == 1
    assert c.post(f"/api/correction/{join}/revert").status_code == 200
    assert run_items(c) == []


def test_a_leftover_scene_whose_video_changed_moves_from_done_to_open(client, data, store):
    from conftest import SCENES, write_borders

    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    r = client.post("/api/leftover/ch1/25.000-30.000", json={"action": "scene"})
    assert r.status_code == 200
    before = progress_of(client)
    assert (before.stage_done[3], before.stage_open[2]) == (1, 3)
    (data / "src.mkv").write_bytes(b"other bytes")  # R6: the video changed
    write_borders(data, SCENES)
    after = progress_of(client)
    assert (after.stage_done[3], after.stage_open[2]) == (
        0,
        4,
    )  # ch1-x001 is stale: open in Borders
    assert (after.done, after.total) == (before.done - 1, before.total)


def test_a_stale_join_is_not_counted_done(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    assert (
        client.post("/api/leftover/ch1/25.000-30.000", json={"action": "before"}).status_code == 200
    )
    assert progress_of(client).stage_done[3] == 1
    store.add("ch1-s002", "border.end", "set", 30.0, reason="leftover joined: 25.000-30.000",
              based_on="an older segmenter run")  # fmt: skip
    assert progress_of(client).stage_done[3] == 0


def test_no_describe_again_without_results(data, store):
    c = runner_client(data, store, FakeRunner("done"))
    confirm_s002_by_a_join(c, data, store)
    assert run_items(c) == []


def progress_of(client, chapter="ch1"):
    return client.app.state.queue_progress(chapter)


def test_progress_starts_with_nothing_done(client):
    p = progress_of(client)
    assert (p.done, p.total) == (0, 3) and p.stage_open[2] == 3


def test_a_stale_confirmed_scene_moves_from_done_to_open(client, data, store):
    for k, v in (("start", 0.0), ("end", 10.0)):
        store.add("ch1-s001", f"border.{k}", "confirm", v, based_on=sha_of(data, store, "ch1-s001"))
    p = progress_of(client)
    assert (p.done, p.total, p.stage_done[2], p.stage_open[2]) == (1, 3, 1, 2)
    store.add("ch1-s001", "border.end", "set", 9.0, based_on="an older segmenter run")
    p = progress_of(client)
    assert (p.done, p.total, p.stage_done[2], p.stage_open[2]) == (0, 3, 0, 3)


def test_a_leftover_adds_one_and_its_join_counts_as_done(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    p = progress_of(client)
    assert (p.total, p.stage_open[3], p.stage_done[3]) == (4, 1, 0)
    r = client.post("/api/leftover/ch1/25.000-30.000", json={"action": "before"})
    assert r.status_code == 200
    p = progress_of(client)
    assert (p.stage_open[3], p.stage_done[3]) == (0, 1)


def test_a_leftover_made_a_scene_counts_as_done_and_not_as_a_border(client, data, store):
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    r = client.post("/api/leftover/ch1/25.000-30.000", json={"action": "scene"})
    assert r.status_code == 200
    p = progress_of(client)
    assert (p.stage_done[3], p.stage_open[3], p.stage_done[2]) == (1, 0, 0)


# ---- the page (ADR 0092): one card, the leftover's decision block, the list view, all clear ----


def confirm(store, data, scene, start, end):
    for k, v in (("start", start), ("end", end)):
        store.add(scene, f"border.{k}", "confirm", v, based_on=sha_of(data, store, scene))


def leftover_first(data, store):
    """Every scene confirmed except that ch1-s002 now ends at 25 s: the deck is one leftover, 25-30 s."""
    confirm(store, data, "ch1-s001", 0.0, 10.0)
    confirm(store, data, "ch1-s003", 30.0, 50.0)
    store.add("ch1-s002", "border.start", "confirm", 10.0, based_on=sha_of(data, store, "ch1-s002"))
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))


def write_lines(data, lines):
    import json

    rows = [
        {"scene": sc, "event": ev, "order": o, "t": t, "end": e, "score": 0.9}
        for sc, ev, o, t, e in lines
    ]
    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": rows}), encoding="utf-8"
    )


LINES = [
    ("ch1-s002", "e01_007_001", 3, 12.0, 14.0),
    ("ch1-s002", "e01_007_001", 4, 20.0, 22.0),
    ("ch1-s003", "e01_008_001", 6, 35.0, 37.0),
    ("ch1-s003", "e01_008_001", 5, 26.0, 28.0),  # placed in the leftover, from ch1-s003's event
]


def table_client(data, store):
    app = create_app(
        data,
        TOKEN,
        PORT,
        store=store,
        media=Media(data, run=lambda argv: None),
        table=data / "table",
    )
    c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


def test_home_renders_the_decision_block_for_a_leftover_first_in_the_deck(data, store):
    leftover_first(data, store)
    write_lines(data, LINES)
    html = table_client(data, store).get("/").text
    assert "<div class=decision data-chapter='ch1' data-address='25.000-30.000'>" in html
    assert "src='/media/leftover/ch1/25.000-30.000/preview'" in html
    assert (
        "<p class=nb>Before: <a href='/scene/ch1-s002'>ch1-s002</a> &middot; in-engine scene &middot; 15 s"
        "<q data-event='e01_007_001' data-order='4' hidden></q></p>"
    ) in html
    assert (
        "<p class=nb>After: <a href='/scene/ch1-s003'>ch1-s003</a> &middot; in-engine scene &middot; 20 s"
        "<q data-event='e01_008_001' data-order='5' hidden></q></p>"
    ) in html
    assert "<p class=spoken>1 spoken line, from ch1-s003&#x27;s event</p>" in html
    assert "<h2><a href='/leftover/ch1/25.000-30.000'>5 s after ch1-s002</a></h2>" in html


def test_spoken_lines_without_lines_json_are_not_known_and_have_no_quote(client, data, store):
    leftover_first(data, store)
    html = client.get("/").text
    assert "<p class=spoken>Spoken lines not known</p>" in html and "<q " not in html


def test_no_spoken_lines_and_no_quote_without_the_table(client, data, store):
    leftover_first(data, store)
    write_lines(data, LINES[:3])
    html = client.get("/").text
    assert "<p class=spoken>No spoken lines</p>" in html and "<q " not in html


def test_two_spoken_lines_name_each_event(data, store):
    leftover_first(data, store)
    write_lines(data, [*LINES, ("ch1-s002", "e01_007_001", 7, 29.0, 31.0)])
    html = table_client(data, store).get("/").text
    assert (
        "<p class=spoken>2 spoken lines, from ch1-s002&#x27;s and ch1-s003&#x27;s events</p>"
        in html
    )


def test_a_spoken_line_from_an_event_in_no_scene(data, store):
    leftover_first(data, store)
    write_lines(data, [("ch1-s003", "e09_999_001", 1, 26.0, 28.0)])
    html = table_client(data, store).get("/").text
    assert "<p class=spoken>1 spoken line, from no scene&#x27;s event</p>" in html


def test_home_shows_the_first_card_and_progress(client):
    html = client.get("/").text
    assert html.count("<article") == 1 and "<h2>ch1-s001</h2>" in html
    assert "<p class=progress-line>0 of 3 done in ch1</p>" in html
    assert "<b>Borders</b> <span class=n>0 of 3</span>" in html
    assert "<span class='pill todo'>3 waiting</span>" in html


def test_home_follows_a_skip(client):
    assert skip(client, ["borders", "ch1-s001", ""]).status_code == 200
    assert "<h2>ch1-s002</h2>" in client.get("/").text


def test_the_list_view_lists_every_item_with_skips(client):
    assert skip(client, ["borders", "ch1-s001", ""]).status_code == 200
    html = client.get("/?view=all").text
    assert "<h1>All items</h1>" in html and "<article" not in html
    assert [s for s in ("ch1-s001", "ch1-s002", "ch1-s003") if f"<b>{s}</b>" in html] == [
        "ch1-s001", "ch1-s002", "ch1-s003",
    ]  # fmt: skip
    assert html.index("<b>ch1-s003</b>") < html.index(
        "<b>ch1-s001</b>"
    )  # skipped: last in its stage
    assert html.count("<span class=dim>skipped</span>") == 1


def test_all_clear_over_http_and_next_goes_home(client, data, store):
    from test_frame import accent_buttons

    confirm(store, data, "ch1-s001", 0.0, 10.0)
    confirm(store, data, "ch1-s002", 10.0, 30.0)
    confirm(store, data, "ch1-s003", 30.0, 50.0)
    html = client.get("/").text
    assert "Nothing is waiting ✓" in html and accent_buttons(html) == []
    assert "<span class='pill ok'>All caught up</span>" in html
    assert "<a href='/chapter/ch1'>Open chapter ch1 &rarr;</a>" in html
    # the counts stay for queue.js's "✓ Borders done" line, the line itself hidden
    assert "<p class=stages data-chapter='ch1' data-open='" in html
    assert (
        "&quot;2&quot;: 0, &quot;3&quot;: 0, &quot;4&quot;: 0, &quot;5&quot;: 0}' hidden></p>"
        in html
    )
    r = client.get("/next", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_a_describe_card_over_http(data, store):
    c = runner_client(data, store, FakeRunner("none"))
    confirm(store, data, "ch1-s001", 0.0, 10.0)
    confirm(store, data, "ch1-s002", 10.0, 30.0)
    confirm(store, data, "ch1-s003", 30.0, 50.0)
    html = c.get("/").text
    assert (
        "<button type=button class='btn p' data-run='ch1-s001' data-type='pass1' data-label='pass 1'>"
        "Run pass 1</button>"
    ) in html


def test_describe_progress_counts_done_jobs_but_not_describe_again(data, store):
    c = runner_client(data, store, FakeRunner("done"))
    results(data, -3600)
    for k, v in (("start", 0.0), ("end", 10.0)):
        store.add("ch1-s001", f"border.{k}", "confirm", v, based_on=sha_of(data, store, "ch1-s001"))
    assert progress_of(c).stage_done[4] == 1
    confirm_s002_by_a_join(c, data, store)
    p = progress_of(c)
    assert (p.stage_done[4], p.stage_open[4]) == (1, 1)  # ch1-s001 done; ch1-s002 describes again


def test_a_pass2_scene_with_an_open_item_is_not_also_counted_done(client, data, store):
    # fix wave 9: done and open count the same units. ch1-s002's pass 2 texts are confirmed (a done pass 2 scene)
    # but Pass 2 flagged it: while a pass 2 item of that scene is open, the scene is open, never done as well
    import json

    from fleet_review import pass2review as pr
    from test_pass2review import DOC

    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps(DOC), encoding="utf-8")
    sha = pr.load_v2(d)[1]
    store.add("ch1-s002", pr.TEXTS, "set", {"texts": {}}, based_on=sha)
    open_pass2 = [i for i in queue(client) if i["panel"] == "pass2" and i["scene"] == "ch1-s002"]
    assert open_pass2  # the flag (and the sampled verdicts) still wait
    assert progress_of(client).stage_done[5] == 0
    # the same scene with nothing open is one done unit
    (d / "pass2.json").write_text(json.dumps(DOC | {"flags": [], "entries": []}), encoding="utf-8")
    sha = pr.load_v2(d)[1]
    store.add("ch1-s002", pr.TEXTS, "set", {"texts": {}}, based_on=sha)
    store.add("ch1-s002", pr.IMPORTANCE_T, "set", {"entries": {}}, based_on=sha)
    assert not [i for i in queue(client) if i["panel"] == "pass2"]
    assert progress_of(client).stage_done[5] == 1


def test_a_pass2_scene_is_one_card_so_open_and_done_count_the_same_units(client, data, store):
    # maintainer, 2026-12-07: one card per scene, not one per reason. stage_done counts a pass 2 scene once, so the
    # open count must too, or "done of total" drifts by the number of reasons
    import json

    from test_pass2review import DOC, TEXTS_WAIT

    before = progress_of(client).stage_open[5]
    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(
        json.dumps(DOC), encoding="utf-8"
    )  # texts, importance, a flag, verdicts all wait
    cards = [i for i in queue(client) if i["panel"] == "pass2" and i["scene"] == "ch1-s002"]
    assert len(cards) == 1 and TEXTS_WAIT in cards[0]["reason"]
    assert progress_of(client).stage_open[5] == before + 1
