import pytest
from conftest import BASE, PORT, TOKEN
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fleet_review.security import COOKIE, check_bind, inside, install_guard


@pytest.fixture
def app():
    a = FastAPI()

    @a.get("/")
    def home():
        return {"ok": True}

    @a.get("/thing")
    def thing():
        return {"ok": True}

    @a.post("/thing")
    def write():
        return {"ok": True}

    install_guard(a, TOKEN, PORT)
    return a


def logged_in(app):
    c = TestClient(app, base_url=BASE)
    r = c.get(f"/?t={TOKEN}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie.replace("Strict", "strict")
    return c


def test_no_token_is_refused(app):
    assert TestClient(app, base_url=BASE).get("/thing").status_code == 403


def test_wrong_token_is_refused(app):
    c = TestClient(app, base_url=BASE)
    assert c.get("/?t=wrong", follow_redirects=False).status_code == 403
    c.cookies.set(COOKIE, "wrong")
    assert c.get("/thing").status_code == 403


def test_the_cookie_opens_everything(app):
    c = logged_in(app)
    assert c.get("/thing").status_code == 200
    assert c.post("/thing").status_code == 200


def test_the_query_token_works_only_on_get_home(app):
    c = TestClient(app, base_url=BASE)
    assert c.get(f"/thing?t={TOKEN}").status_code == 403
    assert c.post(f"/thing?t={TOKEN}").status_code == 403


def test_a_foreign_host_is_refused(app):
    c = logged_in(app)
    assert c.get("/thing", headers={"host": "evil.example:8765"}).status_code == 403
    assert c.get("/thing", headers={"host": f"localhost:{PORT}"}).status_code == 200


def test_a_cross_origin_write_is_refused(app):
    c = logged_in(app)
    assert c.post("/thing", headers={"origin": "https://evil.example"}).status_code == 403
    assert c.post("/thing", headers={"origin": BASE}).status_code == 200


def test_only_loopback_binds():
    check_bind("127.0.0.1")
    for host in ("0.0.0.0", "::", "192.168.1.5", "localhost"):
        with pytest.raises(ValueError):
            check_bind(host)


def test_paths_must_stay_inside_the_data_folder(tmp_path):
    (tmp_path / "a").mkdir()
    assert inside(tmp_path, tmp_path / "a" / "x.mp4") == (tmp_path / "a" / "x.mp4").resolve()
    with pytest.raises(PermissionError):
        inside(tmp_path / "a", tmp_path / "a" / ".." / "secret.txt")
