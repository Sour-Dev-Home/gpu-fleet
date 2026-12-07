"""POST /api/leftover and the leftover preview (ADR 0090): synthetic scenes only."""

import pytest
from conftest import SCENES, write_borders
from fleet_review import leftovers as lv
from fleet_review import pages
from fleet_review.sources import border_sha, load_scenes
from fleet_review.state import scene_views

URL = "/api/leftover/ch1/25.000-30.000"


def sha_of(data, store, scene):
    return next(s for s in load_scenes(data, store) if s.scene == scene).sha256


def shorten(data, store, scene, target, value):
    store.add(scene, target, "set", value, based_on=sha_of(data, store, scene))


@pytest.fixture
def lo(data, store):
    shorten(data, store, "ch1-s002", "border.end", 25.0)  # leftover 25..30 between s002 and s003


def found(data, store, chapter="ch1"):
    scenes = load_scenes(data, store)
    views = scene_views(scenes, store)
    return lv.find(chapter, scenes, views, store)


def view(data, store, scene):
    scenes = load_scenes(data, store)
    return scene_views(scenes, store)[scene]


def rows(store):
    return store.history()


def post(client, action, url=URL, **kw):
    return client.post(url, json={"action": action, **kw})


def test_before_writes_one_end_row_on_the_previous_scene(client, data, store, lo):
    s2 = sha_of(data, store, "ch1-s002")
    n = len(rows(store))
    r = post(client, "before")
    assert r.status_code == 200
    assert r.json()["said"] == "Added 5 s to ch1-s002."
    assert len(rows(store)) == n + 1
    c = rows(store)[-1]
    assert r.json()["recorded"] == [c.id]
    assert (c.scene, c.target, c.kind, c.value) == ("ch1-s002", "border.end", "set", 30.0)
    assert c.based_on == s2 and c.producer == "test"
    assert c.reason == "leftover joined: 25.000-30.000"
    assert found(data, store) == []


def test_after_writes_one_start_row_on_the_next_scene(client, data, store, lo):
    s3 = sha_of(data, store, "ch1-s003")
    r = post(client, "after")
    assert r.status_code == 200 and r.json()["said"] == "Added 5 s to ch1-s003."
    c = rows(store)[-1]
    assert (c.scene, c.target, c.kind, c.value) == ("ch1-s003", "border.start", "set", 25.0)
    assert c.based_on == s3 and c.reason == "leftover joined: 25.000-30.000"
    assert found(data, store) == []


def test_a_join_does_not_confirm_the_neighbour(client, data, store, lo):
    assert post(client, "before").status_code == 200
    assert not view(data, store, "ch1-s002").reviewed


def test_a_confirmed_neighbour_stays_confirmed(client, data, store, lo):
    for k, v in (("start", 30.0), ("end", 50.0)):
        store.add("ch1-s003", f"border.{k}", "confirm", v, based_on=sha_of(data, store, "ch1-s003"))
    assert view(data, store, "ch1-s003").reviewed
    assert post(client, "after").status_code == 200
    v = view(data, store, "ch1-s003")
    assert v.reviewed and not v.stale


def test_scene_writes_three_rows_and_confirms(client, data, store, lo):
    src = load_scenes(data, store)[0].source_sha256
    n = len(rows(store))
    r = post(client, "scene")
    assert r.status_code == 200 and r.json()["said"] == "Made ch1-x001 from 5 s."
    new = rows(store)[n:]
    assert len(new) == 3 and r.json()["recorded"] == [c.id for c in new]
    a, b, c = new
    assert (a.scene, a.target, a.kind) == ("ch1-x001", "leftover", "set")
    assert a.value == {
        "chapter": "ch1",
        "as": "scene",
        "start": 25.0,
        "end": 30.0,
        "source_sha256": src,
    }
    assert a.based_on == src and a.producer == "fleet-review"
    sha = border_sha(
        {"scene": "ch1-x001", "event": "", "kind": "leftover", "start": 25.0, "end": 30.0}
    )
    assert (b.target, b.kind, b.value, b.based_on) == ("border.start", "confirm", 25.0, sha)
    assert (c.target, c.kind, c.value, c.based_on) == ("border.end", "confirm", 30.0, sha)
    v = view(data, store, "ch1-x001")
    assert v.reviewed and not v.stale
    assert found(data, store) == []


def test_trimmed_scene_leaves_the_pieces(client, data, store):
    shorten(data, store, "ch1-s002", "border.end", 20.0)
    r = post(client, "scene", url="/api/leftover/ch1/20.000-30.000", start=22.5, end=27.0)
    assert r.status_code == 200 and r.json()["said"] == "Made ch1-x001 from 4.5 s."
    assert [x.address for x in found(data, store)] == ["20.000-22.500", "27.000-30.000"]


def test_scene_outside_the_leftover_is_400_and_writes_nothing(client, data, store, lo):
    n = len(rows(store))
    for kw in (
        {"start": 24.0},
        {"end": 31.0},
        {"start": 28.0, "end": 27.0},
        {"start": 26, "end": 26},
    ):
        assert post(client, "scene", **kw).status_code == 400
    assert post(client, "scene", start="x").status_code == 400
    assert len(rows(store)) == n


def test_skip_writes_one_row(client, data, store, lo):
    n = len(rows(store))
    r = post(client, "skip")
    assert r.status_code == 200 and r.json()["said"] == "Marked 5 s as nothing to describe."
    assert len(rows(store)) == n + 1
    c = rows(store)[-1]
    assert (c.scene, c.target, c.kind) == ("ch1-x001", "leftover", "set")
    assert c.value["as"] == "skip" and c.reason == "nothing to describe here"
    assert found(data, store) == []


def test_before_at_extent_start_is_400(client, data, store):
    shorten(data, store, "ch1-s001", "border.start", 4.0)
    n = len(rows(store))
    assert post(client, "before", url="/api/leftover/ch1/0.000-4.000").status_code == 400
    assert len(rows(store)) == n


def test_after_at_extent_end_is_400(client, data, store):
    shorten(data, store, "ch1-s003", "border.end", 45.0)
    n = len(rows(store))
    assert post(client, "after", url="/api/leftover/ch1/45.000-50.000").status_code == 400
    assert len(rows(store)) == n


def test_a_side_touching_a_skip_has_no_add(client, tmp_path, store):
    s = [dict(x) for x in SCENES]
    s[0]["end"], s[1]["start"] = 10.0, 16.0
    write_borders(tmp_path, s)
    scenes = load_scenes(tmp_path, store)
    store.add(
        "ch1-x001",
        "leftover",
        "set",
        {
            "chapter": "ch1",
            "as": "skip",
            "start": 10.0,
            "end": 13.0,
            "source_sha256": scenes[0].source_sha256,
        },
        based_on=scenes[0].source_sha256,
        producer="fleet-review",
    )
    n = len(rows(store))
    assert post(client, "before", url="/api/leftover/ch1/13.000-16.000").status_code == 400
    assert len(rows(store)) == n


def test_second_post_is_409(client, store, lo):
    assert post(client, "skip").status_code == 200
    n = len(rows(store))
    r = post(client, "skip")
    assert r.status_code == 409 and "This stretch changed" in r.text
    assert len(rows(store)) == n


def test_address_matches_within_eps(client, lo):
    assert post(client, "skip", url="/api/leftover/ch1/25.0-30.0").status_code == 404
    assert post(client, "skip", url="/api/leftover/ch1/25.0004-30.0004").status_code == 404
    assert post(client, "skip").status_code == 200


def test_unknown_action_is_400(client, store, lo):
    n = len(rows(store))
    assert post(client, "explode").status_code == 400
    assert client.post(URL, json={}).status_code == 400
    assert len(rows(store)) == n


def test_unknown_chapter_is_404(client, lo):
    assert post(client, "skip", url="/api/leftover/ch9/25.000-30.000").status_code == 404


def test_revert_join_brings_back_same_address(client, data, store, lo):
    cid = post(client, "before").json()["recorded"][0]
    assert found(data, store) == []
    assert client.post(f"/api/correction/{cid}/revert").status_code == 200
    got = found(data, store)
    assert [x.url for x in got] == ["/leftover/ch1/25.000-30.000"]


def test_x_counter_skips_reverted(client, store, lo):
    ids = post(client, "scene").json()["recorded"]
    for i in reversed(ids):
        assert client.post(f"/api/correction/{i}/revert").status_code == 200
    r = post(client, "scene")
    assert r.json()["said"].startswith("Made ch1-x002")


def test_join_onto_a_leftover_scene_keeps_it_fresh(client, data, store):
    shorten(data, store, "ch1-s002", "border.end", 25.0)
    assert post(client, "scene", start=25.0, end=28.0).status_code == 200
    r = post(client, "before", url="/api/leftover/ch1/28.000-30.000")
    assert r.status_code == 200 and r.json()["said"] == "Added 2 s to ch1-x001."
    v = view(data, store, "ch1-x001")
    assert not v.stale and v.end.value == 30.0
    assert store.effective("ch1-x001", "border.end").value == 30.0


def test_join_onto_a_stale_neighbour_clears_that_border_only(client, data, store):
    store.add("ch1-s002", "border.start", "set", 11.0, based_on="old")
    store.add("ch1-s002", "border.end", "set", 25.0, based_on=sha_of(data, store, "ch1-s002"))
    assert view(data, store, "ch1-s002").stale
    assert post(client, "before").status_code == 200
    assert store.effective("ch1-s002", "border.end").based_on == sha_of(data, store, "ch1-s002")
    assert store.effective("ch1-s002", "border.start").based_on == "old"
    v = view(data, store, "ch1-s002")
    assert v.end.value == 30.0 and v.stale


def test_leftover_preview_404_for_a_non_leftover(client, lo):
    for u in (
        "/media/leftover/ch1/26.000-30.000/preview",
        "/media/leftover/ch1/bad/preview",
        "/media/leftover/ch9/25.000-30.000/preview",
    ):
        assert client.get(u).status_code == 404


def test_leftover_preview_window(client, calls, lo):
    r = client.get("/media/leftover/ch1/25.000-30.000/preview")
    assert r.status_code == 200 and r.headers["X-Preview-Start"] == "23.000"
    argv = calls[-1]
    assert argv[argv.index("-t") + 1] == "9.000"  # 23.0 .. 32.0


def test_leftover_window_is_pure():
    x = lv.Leftover("ch1", 1.0, 5.0, None, None)
    assert pages.leftover_window(x) == (0.0, 7.0)


PAGE = "/leftover/ch1/25.000-30.000"


def test_the_leftover_page_serves_the_current_leftover(client, lo):
    import re

    r = client.get(PAGE)
    assert r.status_code == 200
    assert "<h1>5.0 s in no scene</h1>" in r.text
    assert "<span>after ch1-s002, before ch1-s003</span>" in r.text
    assert re.findall(r"data-choice=(\w+)", r.text) == ["before", "after", "scene", "skip"]
    assert "data-mode=leftover" in r.text and "data-lo='25.000' data-hi='30.000'" in r.text
    assert "class='btn p'" not in r.text
    assert "<p class=spoken>Spoken lines not known</p>" in r.text  # the fixture has no lines.json


def test_the_leftover_page_ticks_are_the_neighbours_cuts_in_its_window(client, data, store):
    shorten(data, store, "ch1-s002", "border.end", 20.0)  # leftover 20..30, window 18..32
    r = client.get("/leftover/ch1/20.000-30.000")
    assert r.status_code == 200
    # ch1-s002's cut at 20 (15 is outside), never its game event at 30; ch1-s003's cut at 40 is outside
    assert "data-ticks='[{&quot;t&quot;: 20.0, &quot;kind&quot;: &quot;cut&quot;}]'" in r.text


def test_the_leftover_page_lists_the_chapters_other_leftovers(client, data, store, lo):
    shorten(data, store, "ch1-s001", "border.start", 4.0)
    r = client.get(PAGE)
    assert (
        "<a href='/leftover/ch1/0.000-4.000'><span>before ch1-s001</span><span class=n>4 s</span>"
        in r.text
    )
    assert "<a href='/leftover/ch1/25.000-30.000'>" not in r.text  # not itself


def test_the_leftover_page_at_the_chapter_start_has_no_add_before(client, data, store):
    import re

    shorten(data, store, "ch1-s001", "border.start", 4.0)
    r = client.get("/leftover/ch1/0.000-4.000")
    assert re.findall(r"data-choice=(\w+)", r.text) == ["after", "scene", "skip"]


def test_a_changed_address_says_this_stretch_changed(client, lo):
    assert post(client, "before").status_code == 200  # ch1-s002 now ends at 30
    r = client.get(PAGE)
    assert r.status_code == 200
    assert "<h1>This stretch changed</h1>" in r.text and "data-choice" not in r.text
    assert "<a href='/scene/ch1-s002'><b>ch1-s002</b>" in r.text
    assert "/scene/ch1-s003" not in r.text  # it only touches the old stretch


def test_a_trimmed_leftover_links_its_pieces(client, data, store):
    shorten(data, store, "ch1-s002", "border.end", 20.0)
    assert (
        post(
            client, "scene", url="/api/leftover/ch1/20.000-30.000", start=22.5, end=27.0
        ).status_code
        == 200
    )
    r = client.get("/leftover/ch1/20.000-30.000")
    assert "<h1>This stretch changed</h1>" in r.text
    links = [
        "/leftover/ch1/20.000-22.500",
        "/scene/ch1-x001",
        "/leftover/ch1/27.000-30.000",
    ]
    at = [r.text.index(f"<a href='{u}'>") for u in links]
    assert at == sorted(at)


def test_the_leftover_page_404s(client, lo):
    for u in ("/leftover/ch1/bad", "/leftover/ch9/25.000-30.000", "/leftover/ch1/30.000-25.000"):
        assert client.get(u).status_code == 404, u


def test_the_scene_page_keeps_its_save_and_confirm(client, lo):
    r = client.get("/scene/ch1-s002")
    assert "<button id=confirm class='btn p'>Looks right</button>" in r.text
    assert "<button id=save class=btn disabled" in r.text and "data-mode" not in r.text


def test_neighbour_changed_after_a_join(client, data, store, lo):
    # the fixture's own newest border row is ch1-s002's end; the join on ch1-s003's start must replace it
    assert post(client, "after").status_code == 200
    q = {i["scene"]: i for i in client.get("/api/queue").json() if i["panel"] == "borders"}
    assert q["ch1-s002"]["kind"] == "neighbour"
    assert q["ch1-s002"]["reason"] == (
        "You moved ch1-s003's start by -5.0 s, so this end may need to follow."
    )


@pytest.mark.parametrize("action", ["skip", "scene"])
@pytest.mark.parametrize("reason", [7, ["x"], {"a": 1}, True])
def test_a_reason_that_is_not_text_is_400(client, store, lo, action, reason):
    n = len(rows(store))
    r = post(client, action, reason=reason)
    assert r.status_code == 400 and "reason is text" in r.text
    assert len(rows(store)) == n
