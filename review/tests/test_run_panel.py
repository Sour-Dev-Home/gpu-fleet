"""The run panel, its routes and the chapter-view dots (ADR 0069, spec section 5): only confirmed scenes get a
panel; the page talks to fleet-review only; a planted admin token appears in no log, page, API answer or file."""

import logging
import os
import sys
import threading
import time

import pytest
from conftest import BASE, PORT
from conftest import TOKEN as SESSION
from fastapi.testclient import TestClient
from fleet_review import cli, pages
from fleet_review import runner as R
from fleet_review.app import create_app
from fleet_review.gcloud import LOGIN, TokenError
from fleet_review.media import Media
from test_frame import accent_buttons
from test_runner import DEAD, TOY, WAITED, FakeSpawn, _alive, _kill_pid_tree, err

MARKER = "PLANTED-ADMIN-TOKEN-0123456789abcdefghijklmn"
NOT_RUN = "The borders are confirmed; pass 1 has not run on this scene yet."
ENV = {"FLEET_BROKER_URL": "https://broker.test"}


def make_runner(data, **kw) -> R.Runner:
    spawn = kw.pop("spawn", None) or FakeSpawn(data, lines=kw.pop("lines", None))
    return R.Runner(data, env=ENV, spawn=spawn, read_token=lambda project: MARKER, **kw)


def make_client(data, store, runner) -> TestClient:
    app = create_app(
        data, SESSION, PORT, store=store, media=Media(data, run=lambda argv: None), runner=runner
    )
    c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={SESSION}", follow_redirects=False).status_code == 303
    return c


@pytest.fixture
def runner(data):
    return make_runner(data, lines={"wait": [f"echoed {MARKER}", *WAITED]})


@pytest.fixture
def client(data, store, runner):
    return make_client(data, store, runner)


def confirm(client, scene="ch1-s002"):
    assert client.post(f"/api/scene/{scene}/borders", json={"action": "confirm"}).status_code == 200


def start(client, runner, scene="ch1-s002", type_name="pass1"):
    r = client.post(f"/api/run/{scene}", json={"type": type_name})
    runner.join(scene)
    return r


def test_only_a_confirmed_scene_gets_a_panel(client):
    assert "id=runs" not in client.get("/scene/ch1-s002").text
    assert client.post("/api/run/ch1-s002", json={"type": "pass1"}).status_code == 409
    confirm(client)
    page = client.get("/scene/ch1-s002").text
    assert "id=runs" in page and "id='run-pass1'" in page and "Run pass 1" in page


def test_the_panel_sits_in_the_work_area_under_the_border_editor(client):
    confirm(client)
    page = client.get("/scene/ch1-s002").text
    work, rail = page.index("<div class=work>"), page.index("<aside class=rail")
    assert work < page.index("id=borders") < page.index("id=runs") < rail
    assert pages.asset_url("run-plan.js") in page and pages.asset_url("run-panel.js") in page


def test_the_run_buttons_are_secondary_so_the_page_keeps_one_primary(data, store):
    # ADR 0083: one accent-filled action per page; on the borders page it stays "Looks right"
    runner = make_runner(data, lines={"wait": DEAD})
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    page = c.get("/scene/ch1-s002").text
    assert "data-run='pass1'" in page and "data-requeue='ch1-s002-pass1-abc'" in page
    assert accent_buttons(page) == ["<button id=confirm class='btn p'>"]
    assert "<button class=btn data-run='pass1'>Run pass 1</button>" in page
    html = c.get("/api/run/ch1-s002").json()["html"]
    assert accent_buttons(html) == []


def test_a_confirmed_movie_gets_the_panel_the_reason_and_a_real_dot(data, store):
    # the maintainer, 2026-12-06: every confirmed scene with a plain id is runnable, event or movie
    runner = make_runner(data)
    c = make_client(data, store, runner)
    assert "id=runs" not in c.get("/scene/ch1-s001").text  # not confirmed yet
    confirm(c, "ch1-s001")
    assert "id='run-pass1'" in c.get("/scene/ch1-s001").text
    item = {"scene": "ch1-s001", "panel": "run-pass1", "stage": 4, "reason": NOT_RUN,
            "kind": "not-run", "skipped": False, "editable": False}  # fmt: skip
    key = ["run-pass1", "ch1-s001", ""]
    assert item | {"url": None, "key": key} in c.get("/api/queue").json()
    assert start(c, runner, scene="ch1-s001").status_code == 200
    assert runner.snapshot("ch1-s001", "pass1")["state"] == "done"
    assert c.get("/api/chapter/ch1/runs").json()["scenes"]["ch1-s001"] == {"pass1": "done"}
    assert all(i["scene"] != "ch1-s001" for i in c.get("/api/queue").json())


def test_a_scene_in_conflict_gets_no_panel_and_cannot_run(client):
    confirm(client)
    confirm(client, "ch1-s003")
    # moving s002's end past s003's start makes s003 the conflicted scene (the older correction)
    moved = {"action": "save", "start": 10.0, "end": 32.0}
    assert client.post("/api/scene/ch1-s002/borders", json=moved).status_code == 200
    assert "id=runs" not in client.get("/scene/ch1-s003").text
    assert client.post("/api/run/ch1-s003", json={"type": "pass1"}).status_code == 409


def test_the_states_are_frame_pills(client, runner):
    confirm(client)
    page = client.get("/scene/ch1-s002").text
    assert "<span class='pill plain'>not run</span>" in page
    start(client, runner)
    html = client.get("/api/run/ch1-s002").json()["html"]
    assert "<span class='pill ok'>done</span>" in html
    assert html.count("<span class='pill ok'>done</span>") == 1 + 6  # the run and its 6 steps


def test_a_running_run_and_a_running_step_share_one_pill(data, store):
    # m4: one vocabulary; "running" is the same kind on the run and on its step
    gate = threading.Event()
    runner = make_runner(data, spawn=FakeSpawn(data, gate=gate))
    c = make_client(data, store, runner)
    confirm(c)
    c.post("/api/run/ch1-s002", json={"type": "pass1"})
    try:
        html = c.get("/api/run/ch1-s002").json()["html"]
        assert (
            html.count("<span class='pill todo'>running</span>") == 2
        )  # the run and its prepare step
        assert "pill plain'>running" not in html
    finally:
        gate.set()
        runner.join("ch1-s002")


def test_a_failed_step_is_a_bad_pill_and_the_rest_wait(data, store):
    runner = make_runner(data, spawn=FakeSpawn(data, fail={"enqueue": 1}))
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    html = c.get("/api/run/ch1-s002").json()["html"]
    assert html.count("<span class='pill bad'>failed</span>") == 2  # the run and the enqueue step
    assert html.count("<span class='pill plain'>waiting</span>") == 3  # wait, fetch and describe


def test_run_then_poll_the_scene(client, runner):
    confirm(client)
    assert start(client, runner).status_code == 200
    body = client.get("/api/run/ch1-s002").json()
    assert body["scene"] == "ch1-s002" and body["runs"][0]["state"] == "done"
    assert "3 of 3 fetched" in body["html"] and "ch1-s002/pass1/" in body["html"]
    assert "qwen3-vl:8b-instruct" in body["html"]


def test_a_second_press_gets_already_running(data, store):
    gate = threading.Event()
    runner = make_runner(data, spawn=FakeSpawn(data, gate=gate))
    c = make_client(data, store, runner)
    confirm(c)
    assert c.post("/api/run/ch1-s002", json={"type": "pass1"}).status_code == 200
    second = c.post("/api/run/ch1-s002", json={"type": "pass1"})
    assert second.status_code == 409 and "already running" in second.json()["detail"]
    assert "data-run='pass1' disabled" in c.get("/api/run/ch1-s002").json()["html"]
    gate.set()
    runner.join("ch1-s002")


@pytest.mark.parametrize("body", [{"type": "nope"}, {"type": None}, {"type": ["pass1"]}, {}])
def test_an_unknown_type_is_400(client, body):
    confirm(client)
    assert client.post("/api/run/ch1-s002", json=body).status_code == 400


@pytest.mark.parametrize("scene", ["CH1-S002", "ch1-s999", "..", "con"])
def test_an_unknown_or_unsafe_scene_is_404_on_every_run_route(client, runner, scene):
    assert client.get(f"/api/run/{scene}").status_code == 404
    assert client.post(f"/api/run/{scene}", json={"type": "pass1"}).status_code == 404
    body = {"type": "pass1", "job_id": "x"}
    assert client.post(f"/api/run/{scene}/requeue", json=body).status_code == 404
    assert runner.spawn.calls == []


def test_a_loaded_scene_whose_id_is_not_a_plain_id_breaks_no_page_and_never_runs(
    data, store, runner
):
    # ADR 0039's rule is checked before any use: such a scene gets no panel, no reason, no dot and no run, and
    # the queue, the scene page and the chapter dots still answer
    from conftest import SCENES, write_borders

    odd = dict(SCENES[2], scene="ch1_s004", start=50.0, end=60.0)
    write_borders(data, [*SCENES, odd])
    c = make_client(data, store, runner)
    confirm(c, "ch1_s004")
    assert c.get("/").status_code == 200
    assert all(i["scene"] != "ch1_s004" or i["stage"] != 4 for i in c.get("/api/queue").json())
    page = c.get("/scene/ch1_s004")
    assert page.status_code == 200 and "id=runs" not in page.text
    assert c.get("/api/run/ch1_s004").status_code == 404
    assert c.post("/api/run/ch1_s004", json={"type": "pass1"}).status_code == 404
    dots = c.get("/api/chapter/ch1/runs")
    assert dots.status_code == 200 and "ch1_s004" not in dots.json()["scenes"]
    assert runner.spawn.calls == []


def test_a_job_id_that_is_not_a_string_is_400(data, store):
    runner = make_runner(data, lines={"wait": DEAD})
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    for body in (
        {"type": "pass1", "job_id": 7},
        {"type": "pass1"},
        {"type": "pass1", "job_id": ["x"]},
    ):
        assert c.post("/api/run/ch1-s002/requeue", json=body).status_code == 400


def test_a_bad_runner_json_is_400_with_its_message(client, data):
    confirm(client)
    (data / "review" / "runner.json").write_text('{"oops": 1}', encoding="utf-8")
    r = client.post("/api/run/ch1-s002", json={"type": "pass1"})
    assert r.status_code == 400 and "unknown key" in r.json()["detail"]


def test_requeue_a_dead_job_from_the_panel(data, store):
    runner = make_runner(data, lines={"wait": DEAD})
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    assert "data-requeue='ch1-s002-pass1-abc'" in c.get("/api/run/ch1-s002").json()["html"]
    body = {"type": "pass1", "job_id": "ch1-s002-pass1-abc"}
    r = c.post("/api/run/ch1-s002/requeue", json=body)
    assert r.status_code == 200 and "press Run again" in r.json()["html"]
    assert c.post("/api/run/ch1-s002/requeue", json=body).status_code == 404  # no longer dead
    assert [k for k, _, _ in runner.spawn.calls].count("requeue") == 1


@pytest.mark.parametrize(
    "body",
    [
        {"type": "pass1", "job_id": "ch1-s002-pass1-other"},  # not dead in this run
        {"type": "toy", "job_id": "ch1-s002-pass1-abc"},  # not a registered type
        {"type": "pass1", "job_id": 7},
        {"type": "pass1"},
    ],
)
def test_requeue_only_a_dead_job_of_the_last_run(data, store, body):
    runner = make_runner(data, lines={"wait": DEAD})
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    assert c.post("/api/run/ch1-s002/requeue", json=body).status_code in (400, 404)
    assert "requeue" not in [k for k, _, _ in runner.spawn.calls]


def test_a_requeue_the_cli_refuses_is_502_with_its_reason(data, store):
    spawn = FakeSpawn(data, lines={"wait": DEAD, "requeue": [("job is not dead", True)]})
    spawn.fail["requeue"] = 1
    runner = make_runner(data, spawn=spawn)
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    r = c.post("/api/run/ch1-s002/requeue", json={"type": "pass1", "job_id": "ch1-s002-pass1-abc"})
    assert r.status_code == 502 and r.json()["detail"] == "job is not dead"


def test_the_chapter_dots(client, runner):
    body = client.get("/api/chapter/ch1/runs").json()
    assert body == {
        "types": [{"name": "pass1", "label": "Pass 1"}],
        "scenes": {s: {"pass1": "none"} for s in ("ch1-s001", "ch1-s002", "ch1-s003")},
    }
    confirm(client)
    start(client, runner)
    assert client.get("/api/chapter/ch1/runs").json()["scenes"]["ch1-s002"] == {"pass1": "done"}
    assert client.get("/api/chapter/nope/runs").status_code == 404


def test_a_failed_and_a_running_dot(data, store):
    gate = threading.Event()
    failing = make_runner(data, spawn=FakeSpawn(data, fail={"enqueue": 1}))
    c = make_client(data, store, failing)
    confirm(c)
    start(c, failing)
    assert c.get("/api/chapter/ch1/runs").json()["scenes"]["ch1-s002"] == {"pass1": "failed"}
    waiting = make_runner(data, spawn=FakeSpawn(data, gate=gate))
    c2 = make_client(data, store, waiting)
    c2.post("/api/run/ch1-s002", json={"type": "pass1"})
    assert c2.get("/api/chapter/ch1/runs").json()["scenes"]["ch1-s002"] == {"pass1": "running"}
    gate.set()
    waiting.join("ch1-s002")


def test_the_queue_says_pass1_not_run_for_a_confirmed_scene_until_it_ran(client, runner):
    confirm(client)
    item = {
        "scene": "ch1-s002",
        "panel": "run-pass1",
        "stage": 4,
        "reason": NOT_RUN,
        "url": None,
        "kind": "not-run",
        "skipped": False,
        "editable": False,
        "key": ["run-pass1", "ch1-s002", ""],
    }
    queue = client.get("/api/queue").json()
    assert item in queue and queue[-1] == item  # after every review reason
    home = client.get("/?view=all").text
    assert (
        f"<a href='/scene/ch1-s002#run-pass1'><b>ch1-s002</b> <span>{NOT_RUN}</span></a></li>"
        in home
    )
    start(client, runner)
    assert all(i["panel"] != "run-pass1" for i in client.get("/api/queue").json())


def test_without_a_runner_no_panel_no_reason_no_routes(data, store):
    # ruling C10: `fleet-review demo` has no runner, so nothing on its pages offers a run
    c = make_client(data, store, None)
    confirm(c)
    assert "id=runs" not in c.get("/scene/ch1-s002").text
    assert all(i["stage"] != 4 for i in c.get("/api/queue").json())
    assert c.get("/api/run/ch1-s002").status_code == 404
    assert c.post("/api/run/ch1-s002", json={"type": "pass1"}).status_code == 404
    assert c.get("/api/chapter/ch1/runs").json() == {"types": [], "scenes": {}}


def test_serve_gets_a_runner_and_the_demo_none(data, monkeypatch):
    import uvicorn
    from fleet_review import app as app_module

    made: list = []

    def fake_create_app(*a, **kw):
        made.append(kw.get("runner"))
        return object()

    monkeypatch.setattr(app_module, "create_app", fake_create_app)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    monkeypatch.setattr(cli, "build_demo", lambda folder: (folder / "table").mkdir(parents=True))
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert cli.main(["demo", "--data", str(data / "demo"), "--no-browser"]) == 0
    assert isinstance(made[0], R.Runner) and made[0].data == data.resolve()
    assert made[1] is None


def test_the_panel_escapes_everything():
    snap = {
        "type": "pass1",
        "label": "Pass 1",
        "results": "ch1-s002/pass1/",
        "state": "failed",
        "model": "<m>",
        "prompt_version": "v",
        "steps": [
            {
                "key": "wait",
                "label": "Running",
                "status": "failed",
                "summary": "<i>",
            }
        ],
        "dead": [{"job_id": "<b>x", "attempts": 3}],
        "hint": "<h>",
        "message": "<script>",
        "fetched": None,
    }
    html = pages.run_panel(snap)
    for raw in ("<m>", "<i>", "<b>x", "<h>", "<script>"):
        assert raw not in html
    assert "&lt;b&gt;x" in html and "&lt;script&gt;" in html
    quoted = pages.run_panel(snap | {"type": "a' onclick='x"})
    assert "' onclick='" not in quoted


def test_the_planted_token_appears_nowhere(client, runner, data, caplog):
    caplog.set_level(logging.DEBUG)
    confirm(client)
    answers = [start(client, runner).text]
    paths = ("/api/run/ch1-s002", "/scene/ch1-s002", "/api/chapter/ch1/runs", "/api/queue", "/")
    answers += [client.get(p).text for p in paths]
    assert any(
        e.get("FLEET_ADMIN_TOKEN") == MARKER for _, _, e in runner.spawn.calls
    )  # it was used
    log = (data / "review" / "runs" / "ch1-s002.log").read_text(encoding="utf-8")
    assert "echoed [redacted]" in log  # the child's echo was kept, redacted, in the local log only
    assert all(MARKER not in a for a in answers)
    assert all("broker.test" not in a for a in answers)  # nor the broker's address
    assert MARKER not in caplog.text
    for f in data.rglob("*"):
        if f.is_file():
            assert MARKER.encode() not in f.read_bytes(), f.name
    assert MARKER not in repr(vars(runner._runs["ch1-s002"]))


def test_a_test_only_type_gets_a_panel_and_a_dot_with_no_type_specific_code(data, store):
    fetched = ["ch1-s002: 2 done, 0 pending, 0 mismatched"]
    runner = make_runner(data, lines={"fetch": fetched}, types={**R.TYPES, "toy": TOY})
    c = make_client(data, store, runner)
    confirm(c)
    page = c.get("/scene/ch1-s002").text
    assert "id='run-toy'" in page and "Run toy" in page
    start(c, runner, type_name="toy")
    body = c.get("/api/chapter/ch1/runs").json()
    assert {"name": "toy", "label": "Toy"} in body["types"]
    assert body["scenes"]["ch1-s002"] == {"pass1": "none", "toy": "done"}


def test_the_page_scripts_and_styles():
    plan = pages.asset("run-plan.js").decode("utf-8")
    assert "const RUN_POLL_MS = 2000;" in plan and "/requeue" in plan and "run-dot" in plan
    panel = pages.asset("run-panel.js").decode("utf-8")
    assert "function runs()" in panel and "RunPlan.request(" in panel
    chapter = pages.asset("chapter.js").decode("utf-8")
    assert "/runs`" in chapter and "RunPlan.dots(" in chapter
    css = pages.asset("review.css").decode("utf-8")
    assert ".run-panel" in css and ".run-dot" in css


def test_the_chapter_page_loads_the_run_plan_before_chapter_js(client):
    page = client.get("/chapter/ch1").text
    assert page.index(pages.asset_url("run-plan.js")) < page.index(pages.asset_url("chapter.js"))


# ---- fix round 1 (task-8-review.md) ----

BROKER_REFUSAL = (
    "fleet-enqueue: refusing to send the admin token over http://broker.test "
    "(use https, or set FLEET_ALLOW_HTTP=1 for a trusted private network)"
)


def every_answer(c) -> str:
    paths = ("/api/run/ch1-s002", "/scene/ch1-s002", "/api/chapter/ch1/runs", "/api/queue", "/")
    return "\n".join(c.get(p).text for p in paths)


def every_file(data) -> bytes:
    return b"\n".join(f.read_bytes() for f in data.rglob("*") if f.is_file())


def test_a_token_on_the_requeue_clis_stderr_never_reaches_the_502(data, store):
    # I1 (a): the line that becomes the 502 detail through RequeueFailed is redacted first
    spawn = FakeSpawn(data, lines={"wait": DEAD, "requeue": [err(f"boom {MARKER}")]})
    spawn.fail["requeue"] = 1
    runner = make_runner(data, spawn=spawn)
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    r = c.post("/api/run/ch1-s002/requeue", json={"type": "pass1", "job_id": "ch1-s002-pass1-abc"})
    assert r.status_code == 502 and r.json()["detail"] == "boom [redacted]"
    assert MARKER not in r.text and MARKER not in every_answer(c)
    assert MARKER.encode() not in every_file(data)


def test_a_token_error_on_requeue_is_502_with_its_sentence(data, store):
    # I1 (b): the token is read again for a requeue; gcloud's failure is the panel's sentence, nothing more
    reads = []

    def read_token(project):
        reads.append(project)
        if len(reads) > 1:
            raise TokenError(LOGIN)
        return MARKER

    runner = R.Runner(
        data, env=ENV, spawn=FakeSpawn(data, lines={"wait": DEAD}), read_token=read_token
    )
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    r = c.post("/api/run/ch1-s002/requeue", json={"type": "pass1", "job_id": "ch1-s002-pass1-abc"})
    assert r.status_code == 502 and r.json()["detail"] == LOGIN
    assert "requeue" not in [k for k, _, _ in runner.spawn.calls]


def test_a_failed_runs_message_carries_no_token(data, store):
    # I1 (c): a failing step's stderr names the token; the message the panel shows has it redacted
    spawn = FakeSpawn(
        data, lines={"enqueue": [err(f"enqueue failed {MARKER}")]}, fail={"enqueue": 1}
    )
    runner = make_runner(data, spawn=spawn)
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    body = c.get("/api/run/ch1-s002").json()
    assert body["runs"][0]["message"] == "Enqueued: enqueue failed [redacted]"
    assert "enqueue failed [redacted]" in body["html"]
    assert MARKER not in every_answer(c) and MARKER.encode() not in every_file(data)


def test_error_paths_never_name_the_broker_host(data, store):
    # m7: fleet-enqueue's check_url sentence names the host; the runner replaces it before any page, answer or log
    spawn = FakeSpawn(data, lines={"enqueue": [err(BROKER_REFUSAL)]}, fail={"enqueue": 1})
    runner = make_runner(data, spawn=spawn)
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    body = c.get("/api/run/ch1-s002").json()
    assert "refusing to send the admin token over http://[broker]" in body["runs"][0]["message"]
    assert "broker.test" not in every_answer(c) and b"broker.test" not in every_file(data)
    spawn2 = FakeSpawn(data, lines={"wait": DEAD, "requeue": [err(BROKER_REFUSAL)]})
    spawn2.fail["requeue"] = 1
    runner2 = make_runner(data, spawn=spawn2)
    c2 = make_client(data, store, runner2)
    start(c2, runner2)
    r = c2.post("/api/run/ch1-s002/requeue", json={"type": "pass1", "job_id": "ch1-s002-pass1-abc"})
    assert r.status_code == 502 and "broker.test" not in r.text


def test_runner_json_cannot_send_pass1_footage_as_open(client, runner, data):
    # final review I1: an `open` job goes to volunteers and its input never expires; pass 1 is game footage
    confirm(client)
    (data / "review" / "runner.json").write_text(
        '{"types": {"pass1": {"data_class": "open"}}}', encoding="utf-8"
    )
    r = client.post("/api/run/ch1-s002", json={"type": "pass1"})
    assert r.status_code == 400 and "data_class must be footage" in r.json()["detail"]
    assert runner.spawn.calls == []  # nothing cut, uploaded or enqueued


def test_a_bad_runner_json_is_400_on_requeue_too(data, store):
    # m5: local config is not an upstream failure; the same status as on Run
    runner = make_runner(data, lines={"wait": DEAD})
    c = make_client(data, store, runner)
    confirm(c)
    start(c, runner)
    (data / "review" / "runner.json").write_text('{"oops": 1}', encoding="utf-8")
    r = c.post("/api/run/ch1-s002/requeue", json={"type": "pass1", "job_id": "ch1-s002-pass1-abc"})
    assert r.status_code == 400 and "unknown key" in r.json()["detail"]


@pytest.mark.parametrize("path", ["/api/run/ch1-s002", "/api/run/ch1-s002/requeue"])
@pytest.mark.parametrize("how", ["no cookie", "foreign origin"])
def test_the_run_posts_are_refused_without_the_session_or_from_another_origin(
    data, store, runner, path, how
):
    # m6: these are the POSTs that start processes with the admin token
    c = make_client(data, store, runner)
    confirm(c)
    body = {"type": "pass1", "job_id": "ch1-s002-pass1-abc"}
    if how == "no cookie":
        c.cookies.clear()
        r = c.post(path, json=body)
    else:
        r = c.post(path, json=body, headers={"origin": "http://evil.test"})
    assert r.status_code == 403
    assert runner.spawn.calls == []


def test_the_live_region_is_a_short_status_line_not_the_whole_panel(client, runner):
    # I2: a poll that redraws the panels must not make a screen reader read them again
    confirm(client)
    page = client.get("/scene/ch1-s002").text
    section = page[
        page.index("<section id=runs") : page.index("</section>", page.index("<section id=runs"))
    ]
    assert section.count("aria-live") == 1
    # m-b: tabindex=-1, so Run and Requeue can move focus here, not to the page body
    assert (
        "<p id=run-status class=sr-only aria-live=polite tabindex=-1>Pass 1: not run</p>" in section
    )
    assert "status.focus()" in pages.asset("run-panel.js").decode("utf-8")
    assert "<div id=run-panels>" in section and "id='run-pass1'" in section
    start(client, runner)
    body = client.get("/api/run/ch1-s002").json()
    assert body["status"] == "Pass 1: done" and "aria-live" not in body["html"]


GRANDCHILD = "import time; time.sleep(120)"
CHILD = (
    "import os, subprocess, sys, time\n"
    f"g = subprocess.Popen([sys.executable, '-c', {GRANDCHILD!r}])\n"
    "print(os.getpid(), g.pid, flush=True)\n"
    "time.sleep(120)\n"
)


def test_shutdown_kills_every_running_childs_whole_tree(data, store):
    # I3 (M11): `fleet-results wait` polls for hours with the admin token in its environment; when fleet-review
    # exits (the app's lifespan), every live child is killed with its children, by PID
    runner = R.Runner(data, env=ENV, read_token=lambda project: MARKER)
    app = create_app(
        data, SESSION, PORT, store=store, media=Media(data, run=lambda argv: None), runner=runner
    )
    pids: list[int] = []
    got = threading.Event()

    def on_line(line, err=False):
        if not err:
            pids.extend(int(x) for x in line.split())
            got.set()

    env = {**os.environ, "FLEET_ADMIN_TOKEN": MARKER}
    # the runner's own spawn: its children are the runner's, so close() is about this runner only
    t = threading.Thread(target=runner.spawn, args=([sys.executable, "-c", CHILD], env, on_line))
    try:
        with TestClient(app, base_url=BASE):
            t.start()
            assert got.wait(30) and len(pids) == 2
            # one live child (on Windows a venv's python.exe is a launcher, so its PID is not the script's)
            assert len(runner.children.live()) == 1
        t.join(30)
        assert not t.is_alive() and runner.children.live() == []
        deadline = time.monotonic() + 10
        while any(_alive(p) for p in pids) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not any(_alive(p) for p in pids)
    finally:  # nothing left running, even when an assertion above failed
        for p in pids:
            _kill_pid_tree(p)


def test_once_close_has_started_no_child_starts(data, tmp_path):
    # m-d: a run thread between two commands must not start a token-holding child after close() took its list
    runner = R.Runner(data, env=ENV, read_token=lambda project: MARKER)
    runner.close()
    flag = tmp_path / "ran"
    lines: list[tuple[str, bool]] = []
    code = f"open({str(flag)!r}, 'w').write('x')"
    rc = runner.spawn(
        [sys.executable, "-c", code],
        dict(os.environ),
        lambda line, err=False: lines.append((line, err)),
    )
    assert rc != 0 and not flag.exists()
    assert lines == [("fleet-review is shutting down: the step was not started", True)]
    assert runner.children.live() == []
    # a run started now ends failed at its first command, which never starts
    runner.start("ch1-s002", "ch1", "pass1")
    runner.join("ch1-s002")
    snap = runner.snapshot("ch1-s002", "pass1")
    assert snap["state"] == "failed" and "shutting down" in snap["message"]


def test_a_child_started_as_close_runs_is_killed_at_once(data, tmp_path, monkeypatch):
    # m-d, the other side of the lock: close() lands between Popen and the registration; the child is killed
    runner = R.Runner(data, env=ENV, read_token=lambda project: MARKER)
    killed: list = []
    real_popen = R.subprocess.Popen

    def popen_then_close(*a, **kw):
        proc = real_popen(*a, **kw)
        runner.close()  # fleet-review starts shutting down right after the child started
        return proc

    monkeypatch.setattr(R.subprocess, "Popen", popen_then_close)
    real_kill = R.kill_tree
    monkeypatch.setattr(R, "kill_tree", lambda proc: killed.append(proc) or real_kill(proc))
    lines: list = []
    code = "import time; print('started', flush=True); time.sleep(60)"
    t0 = time.monotonic()
    rc = runner.spawn([sys.executable, "-c", code], dict(os.environ), lambda *a: lines.append(a))
    assert rc != 0 and len(killed) == 1 and time.monotonic() - t0 < 30
    assert ("fleet-review is shutting down: the step was not started", True) in lines
    assert runner.children.live() == []
