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


@pytest.fixture
def calls():
    return []


@pytest.fixture
def client(data, store, calls):
    def run(argv):
        calls.append(argv)
        with open(argv[-1], "wb") as f:
            f.write(bytes(range(256)) * 8)

    c = TestClient(
        create_app(data, TOKEN, PORT, store=store, media=Media(data, run=run)),
        base_url=BASE,
        raise_server_exceptions=False,
    )
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


def test_queue_and_next(client):
    assert [i["scene"] for i in client.get("/api/queue").json()] == ["ch1-s003", "ch1-s002"]
    r = client.get("/next", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/scene/ch1-s003#borders"
    assert "ch1-s003" in client.get("/").text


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
    assert r.json()["next"] == "/scene/ch1-s003#borders"  # the neighbour comes next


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
    assert (
        client.post("/api/scene/ch1-s001/borders", json={"action": "confirm"}).status_code == 400
    )  # a movie
    assert client.post("/api/scene/nope/borders", json={"action": "confirm"}).status_code == 404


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
