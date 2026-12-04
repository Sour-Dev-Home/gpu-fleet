"""fleet-dash serve's local server (ADR 0057): the one-run key, Host and Origin checks, and /data's
trimmed view. No broker: the poller is fed by a fake fetch. All data here is invented."""

import pytest
from fastapi.testclient import TestClient
from fleet_broker.dash import server, view
from fleet_broker.dash.poller import Poller

PORT = 8765
KEY = "k" * 43
BASE = f"http://127.0.0.1:{PORT}"
NOW = 1_800_000_000.0


def answers(status=200, as_of=NOW):
    detail = {
        "batch": "b1", "total": 1, "as_of": as_of, "models": {"MODEL-SENTINEL": 1},
        "states": {"queued": 0, "leased": 0, "done": 1, "dead": 0, "cancelled": 0},
    }  # fmt: skip
    tl = {"batch": "b1", "truncated": False, "jobs": [{
        "job_id": "JOB-SENTINEL", "scene": "s1", "shot": 1, "state": "done", "attempts": 1,
        "model": "MODEL-SENTINEL", "enqueued_at": NOW - 100, "leased_at": NOW - 90,
        "lease_expires_at": None, "leased_by": "atlas", "done_at": NOW - 60, "done_by": "atlas"}]}  # fmt: skip

    def fetch(path):
        if status != 200:
            return status, None
        return 200, (tl if path.endswith("/timeline") else detail)

    return fetch


def make_client(fetch, clock_now=NOW + 3):
    poller = Poller("b1", fetch, clock=lambda: NOW)
    poller.poll_once()
    app = server.create_app(poller, KEY, PORT, labels={}, clock=lambda: clock_now)
    return TestClient(app, base_url=BASE, follow_redirects=False)


@pytest.fixture
def client():
    with make_client(answers()) as c:
        yield c


def test_without_the_key_everything_is_403(client):
    for path in ("/", "/data", "/static/dash.css"):
        assert client.get(path).status_code == 403


def test_a_wrong_key_is_403(client):
    assert client.get("/?t=wrong").status_code == 403


def test_the_key_sets_a_strict_cookie_and_leaves_the_address(client):
    r = client.get(f"/?t={KEY}")
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_a_wrong_host_or_origin_is_403(client):
    client.cookies.set(server.COOKIE, KEY)
    assert client.get("/data", headers={"host": f"evil.example:{PORT}"}).status_code == 403
    assert client.get("/data", headers={"origin": "http://evil.example"}).status_code == 403
    assert client.get("/data", headers={"origin": BASE}).status_code == 200


def test_data_is_the_trimmed_view(client):
    client.cookies.set(server.COOKIE, KEY)
    r = client.get("/data")
    assert r.status_code == 200
    body = r.json()
    assert set(body["view"]["jobs"][0]) == view.JOB_KEYS
    assert "JOB-SENTINEL" not in r.text and "MODEL-SENTINEL" not in r.text
    assert body["poll"] == {"error": None, "age_seconds": 3.0}
    assert r.headers["content-security-policy"] == server.CSP
    assert r.headers["cache-control"] == "no-store"


def test_view_now_runs_on_the_broker_clock():
    # the broker's clock is 50 s behind the PC's; the poll was 3 s ago
    with make_client(answers(as_of=NOW - 50)) as c:
        c.cookies.set(server.COOKIE, KEY)
        assert c.get("/data").json()["view"]["now"] == NOW - 47
    assert server.view_now(None, NOW, NOW + 3) == NOW + 3
    assert server.view_now({"as_of": "soon"}, NOW, NOW + 3) == NOW + 3


def test_failed_poll_shows_the_kind_and_no_view():
    with make_client(answers(status=0)) as c:
        c.cookies.set(server.COOKIE, KEY)
        assert c.get("/data").json() == {
            "view": None,
            "poll": {"error": "unreachable", "age_seconds": None},
        }


def test_static_serves_the_allow_list_only(client):
    client.cookies.set(server.COOKIE, KEY)
    r = client.get("/static/dash.css")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/css")
    for bad in ("/static/page.html", "/static/..%2Fview.py", "/static/fonts/LICENSE-fraunces.txt"):
        assert client.get(bad).status_code == 404


def test_the_page_is_the_live_page(client):
    client.cookies.set(server.COOKIE, KEY)
    r = client.get("/")
    assert r.status_code == 200 and 'data-mode="live"' in r.text
