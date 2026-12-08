"""GET /worker-release (ADR 0095): the release installed workers update to, for worker tokens only."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from fleet_broker.app import DATA_CLASSES, _from_env, create_app
from fleet_broker.registry import parse_registry
from fleet_broker.release import WorkerRelease, app_url_for, parse_worker_release
from tokens import ADMIN, WORKER

ALL = {"footage", "derived", "open"}
SHA = "a" * 64
URL = "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/worker-v0.0.13/fleet-worker-app-0.0.13.zip"
GOOD = WorkerRelease("0.0.13", URL, SHA)


def client(db_url, token, **kw) -> TestClient:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return TestClient(create_app(db_url, WORKER, ADMIN, ALL, **kw), headers=headers)


def test_the_url_is_this_repositorys_release_asset():
    assert app_url_for("0.0.13") == URL


def test_needs_a_worker_token(db_url):
    for token in (None, "wrong", ADMIN):
        r = client(db_url, token, worker_release=GOOD).get("/worker-release")
        assert r.status_code == 401, token


def test_scaler_and_viewer_tokens_are_refused(db_url):
    def sha(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    worker, scaler, viewer = (
        f"{n}-token-0123456789abcdefghijklmnopq" for n in ("work", "scal", "view")
    )
    entries = [
        {"name": "w", "sha256": sha(worker), "clearance": ["open"]},
        {"name": "s", "sha256": sha(scaler), "clearance": ["open"], "role": "scaler"},
        {"name": "v", "sha256": sha(viewer), "clearance": ["open"], "role": "viewer"},
    ]
    registry = parse_registry(json.dumps({"tokens": entries}), DATA_CLASSES)
    app = create_app(db_url, "", ADMIN, (), registry=registry, worker_release=GOOD)
    for token, status in ((worker, 200), (scaler, 401), (viewer, 401)):
        r = TestClient(app, headers={"Authorization": f"Bearer {token}"}).get("/worker-release")
        assert r.status_code == status, token


def test_answers_the_announcement(db_url):
    r = client(db_url, WORKER, worker_release=GOOD).get("/worker-release")
    assert r.status_code == 200
    assert r.json() == {"version": "0.0.13", "app_url": URL, "app_sha256": SHA}


def test_answers_204_when_nothing_is_announced(db_url):
    r = client(db_url, WORKER).get("/worker-release")
    assert r.status_code == 204 and r.content == b""


def test_is_under_the_worker_rate_limit(db_url):
    c = client(db_url, WORKER, worker_release=GOOD, worker_rate=0.01, worker_burst=1)
    assert c.get("/worker-release").status_code == 200
    r = c.get("/worker-release")
    assert r.status_code == 429 and "Retry-After" in r.headers


def good(**change) -> str:
    return json.dumps({"version": "0.0.13", "app_url": URL, "app_sha256": SHA} | change)


def test_parses_a_good_value_and_empty_is_none():
    assert parse_worker_release(good()) == GOOD
    assert parse_worker_release("") is None and parse_worker_release("  \n") is None


BAD = {
    "not json": "{",
    "a list": "[]",
    "a missing key": json.dumps({"version": "0.0.13", "app_url": URL}),
    "an extra key": good(note="x"),
    "a number version": good(version=12),
    "a prerelease": good(version="0.0.13-rc1"),
    "a v prefix": good(version="v0.0.13"),
    "a leading zero": good(version="00.0.13"),
    "a path in the version": good(version="0.0.13/../x"),
    "another repository": good(app_url=URL.replace("Sour-Dev-Home/gpu-fleet", "someone/gpu-fleet")),
    "http": good(app_url=URL.replace("https://", "http://")),
    "another version's bundle": good(app_url=app_url_for("0.0.11")),
    "a query": good(app_url=URL + "?x=1"),
    "upper-case hex": good(app_sha256="A" * 64),
    "a short hash": good(app_sha256="a" * 63),
}


@pytest.mark.parametrize("raw", BAD.values(), ids=BAD.keys())
def test_refuses_a_malformed_value(raw):
    with pytest.raises(ValueError, match="FLEET_WORKER_RELEASE"):
        parse_worker_release(raw)


def test_a_malformed_release_stops_the_broker_at_startup(monkeypatch, db_url):
    monkeypatch.setenv("FLEET_WORKER_TOKEN", WORKER)
    monkeypatch.setenv("FLEET_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("FLEET_DATABASE_URL", db_url)
    monkeypatch.setenv("FLEET_WORKER_CLEARANCE", "open")
    monkeypatch.setenv("FLEET_WORKER_RELEASE", json.dumps({"version": "0.0.13"}))
    with pytest.raises(ValueError, match="FLEET_WORKER_RELEASE"):
        _from_env()
