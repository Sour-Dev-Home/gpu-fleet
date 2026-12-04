"""`fleet-dash` (ADR 0057): serve, snapshot and demo. No broker: progress.fetch is replaced, or the data
comes from a saved timeline or the invented demo."""

import json
import os
import re
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fleet_broker import progress
from fleet_broker.dash import cli, demo, server

VTOKEN = "viewer-token-0123456789abcdefghijklmnop"
URL = "https://broker.example.test"
ENV = {"FLEET_VIEWER_TOKEN": VTOKEN, "FLEET_BROKER_URL": URL}


@pytest.fixture(autouse=True)
def outside_any_repo(tmp_path):
    assert not cli.inside_repo(tmp_path), "these tests need a temp folder outside any git tree"


def saved(tmp_path: Path, drawn_at=True) -> Path:
    _, tl, now = demo.finished_batch()
    body = {**tl, "drawn_at": now} if drawn_at else tl
    path = tmp_path / "saved.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def without_fonts(html: str) -> str:
    """The page minus its base64 fonts: a short name could occur in them by chance."""
    return re.sub(r"base64,[A-Za-z0-9+/=]+", "", html)


def data_of(index: Path) -> dict:
    html = index.read_text(encoding="utf-8")
    return json.loads(re.search(r'id="data">(.*?)</script>', html, re.DOTALL).group(1))


@pytest.fixture
def broker(monkeypatch):
    asked = []
    answers = {}

    def fake(base_url, token, path, allow_http=False):
        assert token == VTOKEN and base_url == URL
        asked.append(path)
        return answers.get(path, (404, {"detail": "no such batch"}))

    monkeypatch.setattr(progress, "fetch", fake)
    detail, tl, _ = demo.finished_batch()
    answers["/batches/demo-batch"] = (200, detail)
    answers["/batches/demo-batch/timeline"] = (200, tl)
    return asked


def test_snapshot_from_json_writes_one_anonymized_file(tmp_path):
    out = tmp_path / "site"
    assert cli.main(["snapshot", "--from-json", str(saved(tmp_path)), "-o", str(out)], env={}) == 0
    html = without_fonts((out / "index.html").read_text(encoding="utf-8"))
    assert "GPU 1" in html
    for raw in (*demo.WORKERS, "demo-model", "demo-v1", "demo-00"):
        assert raw not in html
    assert sorted(p.name for p in out.iterdir()) == ["index.html"]


def test_snapshot_from_json_without_drawn_at_uses_the_latest_event(tmp_path):
    out = tmp_path / "site"
    assert (
        cli.main(
            ["snapshot", "--from-json", str(saved(tmp_path, drawn_at=False)), "-o", str(out)],
            env={},
        )
        == 0
    )
    v = data_of(out / "index.html")
    latest = max(
        j[k] for j in v["jobs"] for k in ("enqueued_at", "leased_at", "done_at") if j[k] is not None
    )
    assert v["now"] == latest


def test_snapshot_refuses_to_overwrite(tmp_path, capsys):
    out = tmp_path / "site"
    out.mkdir()
    (out / "index.html").write_text("old", encoding="utf-8")
    assert cli.main(["snapshot", "--demo", "-o", str(out)], env={}) == 2
    assert "exists" in capsys.readouterr().err
    assert (out / "index.html").read_text(encoding="utf-8") == "old"
    assert cli.main(["snapshot", "--demo", "-o", str(out), "--force"], env={}) == 0
    assert (out / "index.html").read_text(encoding="utf-8") != "old"


@pytest.mark.parametrize("git", ["dir", "file"])  # a worktree has a .git file
def test_snapshot_refuses_a_folder_in_a_git_tree(tmp_path, capsys, git):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir() if git == "dir" else (repo / ".git").write_text(
        "gitdir: x", encoding="utf-8"
    )
    out = repo / "site"
    assert cli.main(["snapshot", "--demo", "-o", str(out)], env={}) == 2
    assert "inside a git working tree" in capsys.readouterr().err
    assert not out.exists()
    assert cli.main(["snapshot", "--demo", "-o", str(out), "--force"], env={}) == 0


def test_snapshot_from_the_broker(tmp_path, broker):
    out = tmp_path / "site"
    argv = ["snapshot", "demo-batch", "-o", str(out), "--label", "atlas=Main PC", "--title", "Ch 1"]
    assert cli.main(argv, env=ENV) == 0
    assert broker == ["/batches/demo-batch", "/batches/demo-batch/timeline"]
    v = data_of(out / "index.html")
    assert v["title"] == "Ch 1"
    assert [w["name"] for w in v["workers"]] == ["Main PC", "GPU 1", "GPU 2"]  # atlas leases first
    html = (out / "index.html").read_text(encoding="utf-8")
    assert VTOKEN not in html and "broker.example.test" not in html


def test_broker_snapshot_counts_time_on_the_brokers_clock(tmp_path, broker, monkeypatch):
    monkeypatch.setattr(cli.time, "time", lambda: 9_000_000_000.0)  # a PC clock far ahead
    out = tmp_path / "site"
    assert cli.main(["snapshot", "demo-batch", "-o", str(out)], env=ENV) == 0
    assert cli.main(["snapshot", "--from-json", str(saved(tmp_path)), "-o", str(tmp_path / "j")],
                    env={}) == 0  # fmt: skip
    assert data_of(out / "index.html")["now"] == data_of(tmp_path / "j" / "index.html")["now"]


def test_broker_snapshot_without_an_as_of_falls_back_to_the_pc_clock(tmp_path, monkeypatch):
    detail, tl, now = demo.finished_batch()
    detail["as_of"] = "soon"
    monkeypatch.setattr(
        progress, "fetch", lambda *a, **k: (200, tl if a[2].endswith("/timeline") else detail)
    )
    monkeypatch.setattr(cli.time, "time", lambda: now + 500.0)
    out = tmp_path / "site"
    assert cli.main(["snapshot", "demo-batch", "-o", str(out)], env=ENV) == 0
    json_out = tmp_path / "j"
    assert cli.main(["snapshot", "--from-json", str(saved(tmp_path)), "-o", str(json_out)],
                    env={}) == 0  # fmt: skip
    assert data_of(out / "index.html")["now"] == data_of(json_out / "index.html")["now"] + 500.0


@pytest.mark.skipif(os.name == "nt", reason="Windows has no file modes")
def test_the_snapshot_is_world_readable_because_it_is_meant_to_be_published(tmp_path):
    out = tmp_path / "site"
    assert cli.main(["snapshot", "--demo", "-o", str(out)], env={}) == 0
    assert (out / "index.html").stat().st_mode & 0o777 == 0o644


def test_snapshot_of_an_unknown_batch_exits_1(tmp_path, broker, capsys):
    assert cli.main(["snapshot", "nope", "-o", str(tmp_path / "s")], env=ENV) == 1
    assert "no such batch" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["snapshot", "serve"])
def test_missing_token_exits_2_like_fleet_progress(command, tmp_path, capsys):
    # -o under tmp_path: a relative folder would sit in this repository and be refused first
    argv = (
        ["snapshot", "b1", "-o", str(tmp_path / "s")] if command == "snapshot" else ["serve", "b1"]
    )
    assert cli.main(argv, env={}) == 2
    assert "fleet-dash: missing FLEET_VIEWER_TOKEN" in capsys.readouterr().err


def test_plain_http_to_a_remote_broker_exits_2(capsys):
    env = {**ENV, "FLEET_BROKER_URL": "http://broker.example.test"}
    assert cli.main(["serve", "b1", "--no-browser"], env=env) == 2
    assert VTOKEN not in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["snapshot", "b1", "--demo", "-o", "x"],
        ["snapshot", "-o", "x"],
        ["snapshot", "Bad_Batch", "-o", "x"],
        ["serve", "b1", "--label", "nolabel"],
    ],
)
def test_usage_errors_exit_2(argv):
    assert cli.main(argv, env=ENV) == 2


def test_serve_keeps_the_token_and_url_out_of_the_browser(monkeypatch, broker):
    started = {}
    monkeypatch.setattr(cli, "_serve", lambda app, poller, port, url, open_browser: started.update(
        app=app, port=port, url=url, open_browser=open_browser))  # fmt: skip
    assert cli.main(["serve", "demo-batch", "--no-browser", "--port", "8799"], env=ENV) == 0
    assert (
        started["url"].startswith("http://127.0.0.1:8799/?t=") and started["open_browser"] is False
    )
    key = started["url"].split("?t=", 1)[1]
    with TestClient(started["app"], base_url="http://127.0.0.1:8799") as c:
        c.cookies.set(server.cookie_name(8799), key)
        r = c.get("/data")
    assert r.status_code == 200 and r.json()["view"]["total"] == 24
    assert VTOKEN not in r.text and "broker.example.test" not in r.text


def test_a_port_in_use_exits_2_before_any_address_is_printed(monkeypatch, broker, capsys):
    called = []
    monkeypatch.setattr(cli, "_serve", lambda *a, **k: called.append(a))
    monkeypatch.setattr(cli.webbrowser, "open", lambda url: called.append(url))
    holder = socket.socket()
    try:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        assert cli.main(["serve", "demo-batch", "--port", str(port)], env=ENV) == 2
    finally:
        holder.close()
    captured = capsys.readouterr()
    assert f"fleet-dash: port {port} is in use or invalid" in captured.err
    assert "?t=" not in captured.out and not called


@pytest.mark.parametrize("port", ["70000", "-1"])
def test_an_invalid_port_exits_2_without_a_traceback(monkeypatch, port, capsys):
    monkeypatch.setattr(cli, "_serve", lambda *a, **k: pytest.fail("must not serve"))
    assert cli.main(["demo", "--no-browser", "--port", port], env={}) == 2
    assert f"fleet-dash: port {port} is in use or invalid" in capsys.readouterr().err


def test_demo_serves_invented_data(monkeypatch):
    started = {}
    monkeypatch.setattr(cli, "_serve", lambda app, poller, port, url, open_browser: started.update(
        poller=poller))  # fmt: skip
    assert cli.main(["demo", "--no-browser"], env={}) == 0
    assert started["poller"].batch == demo.BATCH and started["poller"].latest()[3] is None
