import json

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review.app import create_app
from fleet_review.media import Media
from fleet_review.sources import load_scenes

CARD = {
    "time_of_day": "day",
    "setting": "s",
    "lighting": "l",
    "recurring_people": [{"appearance": "tall"}],
    "recurring_objects": ["cart"],
}


def test_queue_and_next(client):
    # one stage (Borders), so chapter order decides (ADR 0092)
    assert [i["scene"] for i in client.get("/api/queue").json()] == [
        "ch1-s001",
        "ch1-s002",
        "ch1-s003",
    ]
    r = client.get("/next", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/scene/ch1-s001#borders"
    assert "ch1-s003" in client.get("/?view=all").text


def test_save_records_set_for_moved_and_confirm_for_unmoved(client, store, data):
    r = client.post(
        "/api/scene/ch1-s002/borders", json={"action": "save", "start": 10.0, "end": 32.2}
    )
    assert r.status_code == 200 and len(r.json()["recorded"]) == 2
    sha = load_scenes(data)[1].sha256
    start, end = (
        store.effective("ch1-s002", "border.start"),
        store.effective("ch1-s002", "border.end"),
    )
    assert (start.kind, start.value, start.based_on) == ("confirm", 10.0, sha)
    assert (end.kind, end.value, end.producer) == ("set", 32.2, "test")
    nxt = client.get("/next", follow_redirects=False).headers["location"]
    assert nxt == "/scene/ch1-s001#borders"  # a neighbour comes next (the movie too)


def test_border_values_are_rounded_to_ms(client, store):
    client.post(
        "/api/scene/ch1-s002/borders", json={"action": "save", "start": 10.0, "end": 31.58333333}
    )
    assert store.effective("ch1-s002", "border.end").value == 31.583


def test_confirm_records_the_displayed_values(client, store):
    client.post("/api/scene/ch1-s002/borders", json={"action": "confirm", "start": 1, "end": 2})
    assert store.effective("ch1-s002", "border.end").value == 30.0


def test_bad_border_requests(client):
    for body in [
        {"action": "save", "start": 30.0, "end": 10.0},
        {"action": "save", "start": -100.0, "end": 20.0},
        {"action": "nope", "start": 10.0, "end": 20.0},
    ]:
        assert client.post("/api/scene/ch1-s002/borders", json=body).status_code == 400
    assert client.post("/api/scene/nope/borders", json={"action": "confirm"}).status_code == 404


def test_a_movie_border_save_is_recorded(client, store):
    r = client.post("/api/scene/ch1-s001/borders", json={"action": "confirm"})
    assert r.status_code == 200 and len(r.json()["recorded"]) == 2
    assert store.effective("ch1-s001", "border.start").kind == "confirm"


def test_card_flow(client, store, data):
    (data / "ch1-s002").mkdir()
    (data / "ch1-s002" / "card-draft.json").write_text(
        json.dumps({"producer": "card-v1/m", "frame_times": [12.0], "card": CARD}), encoding="utf-8"
    )
    assert (
        client.post("/api/scene/ch1-s002/card", json={"action": "accept"}).status_code == 409
    )  # borders first
    client.post("/api/scene/ch1-s002/borders", json={"action": "confirm"})
    page = client.get("/scene/ch1-s002").text
    assert "Accept as is" in page and "/media/ch1-s002/frame?t=12.000" in page
    r = client.post(
        "/api/scene/ch1-s002/card", json={"action": "save", "card": dict(CARD, setting="fixed")}
    )
    assert r.status_code == 200
    c = store.effective("ch1-s002", "card")
    assert (
        c.kind == "set"
        and c.value["setting"] == "fixed"
        and c.value["recurring_people"][0]["label"] == "A"
    )
    bad = client.post(
        "/api/scene/ch1-s002/card", json={"action": "save", "card": dict(CARD, time_of_day="?")}
    )
    assert bad.status_code == 400


def test_revert_via_api(client, store):
    client.post("/api/scene/ch1-s002/borders", json={"action": "save", "start": 10.0, "end": 32.2})
    cid = store.effective("ch1-s002", "border.end").id
    assert client.post(f"/api/correction/{cid}/revert").status_code == 200
    assert store.effective("ch1-s002", "border.end") is None
    assert client.post(f"/api/correction/{cid}/revert").status_code == 400
    assert "data-revert" in client.get("/history/ch1-s002").text


def test_preview_serves_ranges(client, calls):
    r = client.get("/media/ch1-s002/preview?from=0&to=60", headers={"range": "bytes=0-99"})
    assert (
        r.status_code == 206 and len(r.content) == 100 and r.headers["content-type"] == "video/mp4"
    )
    client.get("/media/ch1-s002/preview?from=0&to=60")
    assert len(calls) == 1


def test_preview_window_is_clamped(client, calls):
    client.get("/media/ch1-s002/preview?from=0&to=80000")
    argv = calls[-1]
    assert argv[argv.index("-t") + 1] == "80.000"  # 10 - 50 clamps to 0; 30 + 50 = 80


def test_missing_source_is_404(client, data):
    (data / "src.mkv").unlink()
    r = client.get("/media/ch1-s002/preview?from=0&to=60")
    assert r.status_code == 404 and "source video not found" in r.text


def test_bad_borders_is_a_500_with_the_file(client, data):
    (data / "ch1" / "borders.json").write_text("{", encoding="utf-8")
    r = client.get("/")
    assert r.status_code == 500 and "borders.json" in r.text


def test_script_is_served(client):
    r = client.get("/static/review.js")
    assert r.status_code == 200 and "function borders" in r.text


def test_script_url_changes_with_the_script_and_is_not_cached(client):
    # A restart with a new review.js must never leave the browser running the old one.
    page = client.get("/scene/ch1-s002").text
    import re

    m = re.search(r"/static/review\.js\?v=([0-9a-f]{12})", page)
    assert m, "script URL carries a content version"
    r = client.get(f"/static/review.js?v={m.group(1)}")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"


def test_stylesheet_and_fonts_are_served_locally(client):
    # ADR 0047: one versioned stylesheet; fonts bundled, never fetched from the network.
    import re

    page = client.get("/").text
    m = re.search(r"/static/review\.css\?v=([0-9a-f]{12})", page)
    assert m, "stylesheet URL carries a content version"
    css = client.get(m.group(0))
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert "http" not in css.text, "no network URLs in the stylesheet"
    for font in re.findall(r"url\(\"?(fonts/[\w.-]+\.woff2)", css.text):
        r = client.get(f"/static/{font}")
        assert r.status_code == 200 and r.headers["content-type"] == "font/woff2", font
    assert "--fleet-scene" in css.text


@pytest.mark.parametrize(
    "path",
    [
        "/static/nope.css",
        "/static/fonts/%2e%2e/review.js",  # encoded, so the client cannot tidy it away
        "/static/fonts/LICENSE-fraunces.txt",
        "/static/../app.py",
    ],
)
def test_static_serves_only_known_files(client, path):
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("t", ["nan", "inf", "-inf", "-1"])
def test_frame_refuses_bad_times(client, calls, t):
    r = client.get(f"/media/ch1-s002/frame?t={t}")
    assert r.status_code == 400
    assert calls == []


@pytest.mark.parametrize("q", ["from=nan&to=60", "from=0&to=nan", "from=-inf&to=60"])
def test_preview_refuses_non_finite_times(client, calls, q):
    assert client.get(f"/media/ch1-s002/preview?{q}").status_code == 400
    assert calls == []


# --- chapter proxy (ADR 0056) ---


def test_page_gets_the_snapped_window_start(tmp_path, store):
    from conftest import SCENES, write_borders

    off_grid = [dict(SCENES[1], start=437.97, end=460.0, cuts=[], events=[])]
    write_borders(tmp_path, off_grid)
    c = TestClient(create_app(tmp_path, TOKEN, PORT, store=store), base_url=BASE)
    c.get(f"/?t={TOKEN}", follow_redirects=False)
    html = c.get("/scene/ch1-s002").text
    # 437.97 - 30 = 407.97, floored to 407.5: the video's t=0 and the page's frame math agree
    assert "data-from='407.500'" in html and "preview?from=407.500&" in html
    assert "407.970" not in html


def test_preview_route_reports_the_snapped_start_when_cut_from_the_proxy(data, store, calls):
    def run(argv):
        calls.append(argv)
        with open(argv[-1], "wb") as f:
            f.write(bytes(range(256)) * 8)

    m = Media(data, run=run)
    c = TestClient(
        create_app(data, TOKEN, PORT, store=store, media=m),
        base_url=BASE,
        raise_server_exceptions=False,
    )
    c.get(f"/?t={TOKEN}", follow_redirects=False)
    assert c.get("/media/ch1-s002/preview?from=0&to=60").headers["x-preview-start"] == "0.000"
    assert "copy" not in calls[-1]  # no proxy yet: the 540p fallback
    assert calls[-1][calls[-1].index("-vf") + 1] == "scale=-2:540"
    from fleet_review.app import proxy_jobs

    ((source, sha, span),) = proxy_jobs(data, store)
    m.build_proxy(source, sha, span)
    calls.clear()
    r = c.get("/media/ch1-s002/preview?from=3.7&to=60")
    argv = calls[-1]
    assert argv[argv.index("-c") + 1] == "copy"
    assert r.headers["x-preview-start"] == "3.500" and argv[argv.index("-ss") + 1] == "3.500"


def test_chapter_span_covers_every_scene_window_movies_included(data, store):
    from fleet_review.app import proxy_jobs

    ((source, _sha, span),) = proxy_jobs(data, store)
    assert source == data / "src.mkv" and span == (0.0, 100.0)  # s003 ends at 50, widened by 50


def test_preview_start_header_matches_the_cut_even_if_the_proxy_appears_midway(data, store, calls):
    # The proxy finishing between two coverage checks must not make the header and the file disagree.
    class Racy(Media):
        n = 0

        def proxy_covers(self, *a, **kw):
            self.n += 1
            return self.n > 1 and super().proxy_covers(*a, **kw)

    def run(argv):
        calls.append(argv)
        with open(argv[-1], "wb") as f:
            f.write(bytes(range(256)) * 8)

    m = Racy(data, run=run)
    from fleet_review.app import proxy_jobs

    ((source, sha, span),) = proxy_jobs(data, store)
    m.build_proxy(source, sha, span)
    calls.clear()
    c = TestClient(
        create_app(data, TOKEN, PORT, store=store, media=m),
        base_url=BASE,
        raise_server_exceptions=False,
    )
    c.get(f"/?t={TOKEN}", follow_redirects=False)
    r = c.get("/media/ch1-s002/preview?from=3.7&to=60")
    argv = calls[-1]
    assert r.headers["x-preview-start"] == argv[argv.index("-ss") + 1]


def test_shutdown_closes_the_media(data, store):
    closed = []

    class M(Media):
        def close(self):
            closed.append(True)

    with TestClient(create_app(data, TOKEN, PORT, store=store, media=M(data)), base_url=BASE):
        assert closed == []
    assert closed == [True]


def test_undo_of_a_revert_via_api(client, store):
    client.post("/api/scene/ch1-s002/borders", json={"action": "save", "start": 10.0, "end": 32.2})
    cid = store.effective("ch1-s002", "border.end").id
    rid = client.post(f"/api/correction/{cid}/revert").json()["recorded"][0]
    r = client.post(f"/api/correction/{rid}/undo")
    assert r.status_code == 200
    new = r.json()["recorded"][0]
    assert store.effective("ch1-s002", "border.end").id == new
    assert store.get(new).value == store.get(cid).value
    assert client.post(f"/api/correction/{rid}/undo").status_code == 409  # the copy is newer now
    assert client.post(f"/api/correction/{cid}/undo").status_code == 400  # not a revert
    assert client.post("/api/correction/99999/undo").status_code == 404


def test_undo_refuses_the_names_target(client, store):
    # the names keep their own Undo (the rail's, through names.after_revert); this action never touches them
    c = store.add("names", "names", "set", {"speakers": []})
    r = store.revert(c.id)
    assert client.post(f"/api/correction/{r.id}/undo").status_code == 400
    assert store.history("names")[-1].id == r.id  # nothing written
