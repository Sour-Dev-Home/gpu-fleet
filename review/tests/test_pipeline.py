"""The chapter pipeline (ADR 0110): what is done is read from disk, one step runs at a time, Stop and a restart keep
what finished, and no answer carries the admin token or a path a request named."""

import json
import sys
import threading
import time

import pytest
from conftest import BASE, PORT, SCENES, write_borders
from conftest import TOKEN as SESSION
from fastapi.testclient import TestClient
from fleet_review import pipeline, pipeline_state
from fleet_review import runner as R
from fleet_review.app import create_app
from fleet_review.gcloud import LOGIN, TokenError
from fleet_review.media import Media
from fleet_review.pipeline_state import Fact

MARKER = "PLANTED-ADMIN-TOKEN-0123456789abcdefghijklmn"
ENV = {"FLEET_BROKER_URL": "https://broker.test"}
SCENE = [{"scene": "ch1-s001", "done": 0, "total": 3}, {"scene": "ch1-s002", "done": 0, "total": 2}]
KINDS = ("--requeue", "fleet-enqueue", "wait", "fetch", "shots", "bible", "fleet-describe", "fleet-pass2", "export", "run")  # fmt: skip


def hook(step, done, total, item=""):
    return pipeline.HOOK + json.dumps({"step": step, "done": done, "total": total, "item": item})


class Spawn:
    """Answers each command by kind: its lines, then its exit code. `gate` holds the kind named until it is set."""

    def __init__(self, lines=None, rc=None, hold=None):
        self.lines, self.rc, self.hold = lines or {}, rc or {}, hold
        self.calls, self.gate, self.reached = [], threading.Event(), threading.Event()

    def __call__(self, argv, env, on_line, *, children):
        kind = next(k for k in KINDS if k in argv)
        self.calls.append((kind, list(argv), dict(env)))
        for line in self.lines.get(kind, []):
            on_line(*line) if isinstance(line, tuple) else on_line(line)
        if kind == self.hold:
            self.reached.set()
            while not self.gate.wait(0.01):
                if children.closing:
                    return 1
        return self.rc.get(kind, 0)

    def kinds(self):
        return [k for k, _, _ in self.calls]


def facts_at(step, **over):
    """Every step before `step` done, that one open."""
    out, before = {}, True
    for key, _, _ in pipeline.STEPS:
        before = before and key != step
        out[key] = Fact(1, 1) if before else Fact(0, 1)
    return out | over


def make(tmp_path, facts, spawn=None, **kw):
    spawn = spawn or Spawn()
    kw.setdefault("env", ENV)
    kw.setdefault("read_token", lambda project: MARKER)
    table = kw.pop("table", tmp_path / "table")
    r = pipeline.ChapterRunner(tmp_path, table, lambda ch: facts, spawn=spawn, **kw)
    return r, spawn


def row(r, step, chapter="ch1"):
    return next(s for s in r.snapshot(chapter)["steps"] if s["key"] == step)


def go(r, step):
    r.start("ch1", step)
    r.join()
    return row(r, step)


# ---- order and gates ----
def test_only_the_first_open_step_can_start(tmp_path):
    r, spawn = make(tmp_path, facts_at("describe"))
    by = {s["key"]: s["status"] for s in r.snapshot("ch1")["steps"]}
    assert by["pass1"] == "done" and by["describe"] == "ready"
    assert {by[k] for k in ("cast", "pass2", "review", "export")} == {"waiting"}
    for step in ("pass1", "pass2"):
        with pytest.raises(pipeline.NotReady):
            r.start("ch1", step)
    assert spawn.calls == []


def test_a_step_that_waits_for_the_reviewer_cannot_start(tmp_path):
    r, _ = make(tmp_path, facts_at("cast", cast=Fact(0, 1, url="/names", note="Names first.")))
    got = row(r, "cast")
    assert (got["status"], got["url"], got["message"]) == ("yours", "/names", "Names first.")
    with pytest.raises(pipeline.NotReady, match="waits for you"):
        r.start("ch1", "cast")


@pytest.mark.parametrize("step", ["video", "borders", "review", "nothing"])
def test_a_step_no_machine_runs_has_no_start(tmp_path, step):
    r, _ = make(tmp_path, facts_at("borders"))
    with pytest.raises(KeyError):
        r.start("ch1", step)


def test_one_step_at_a_time_over_all_chapters(tmp_path):
    r, spawn = make(tmp_path, facts_at("export"), Spawn(hold="export"))
    r.start("ch1", "export")
    assert spawn.reached.wait(5)
    for chapter in ("ch1", "ch2"):
        with pytest.raises(R.AlreadyRunning, match="Export is running for ch1"):
            r.start(chapter, "export")
    assert r.snapshot("ch2")["busy"] == "Export is running for ch1."
    assert r.snapshot("ch1")["busy"] is None
    spawn.gate.set()
    r.join()
    assert spawn.kinds() == ["export"]


def test_a_scene_s_own_run_keeps_every_step_from_starting(tmp_path):
    r, _ = make(tmp_path, facts_at("export"), busy=lambda: ["ch1-s002"])
    assert r.snapshot("ch1")["busy"] == "A run is going for ch1-s002."
    with pytest.raises(R.AlreadyRunning, match="ch1-s002"):
        r.start("ch1", "export")


# ---- pass 1 ----
def pass1(tmp_path, spawn, **kw):
    return make(tmp_path, facts_at("pass1", pass1=Fact(0, 5, SCENE)), spawn, **kw)


def test_pass_1_queues_every_scene_before_it_waits_for_one(tmp_path):
    r, spawn = pass1(tmp_path, Spawn())
    go(r, "pass1")
    assert spawn.kinds() == ["export", "shots"] + ["fleet-enqueue"] * 2 + ["wait"] * 2 + ["fetch"] * 2  # fmt: skip
    cut = spawn.calls[1][1]
    assert [cut[i + 1] for i, a in enumerate(cut) if a == "--scene"] == ["ch1-s001", "ch1-s002"]


def test_pass_1_leaves_out_a_scene_already_read(tmp_path):
    items = [{**SCENE[0], "done": 3}, SCENE[1]]
    r, spawn = make(tmp_path, facts_at("pass1", pass1=Fact(3, 5, items)))
    go(r, "pass1")
    assert not any("ch1-s001" in argv for _, argv, _ in spawn.calls)


def test_the_token_reaches_only_the_broker_s_commands_and_is_never_shown(tmp_path):
    spawn = Spawn(lines={"fetch": [(f"refused {MARKER} at https://broker.test/x", True)]}, rc={"fetch": 1})  # fmt: skip
    r, _ = pass1(tmp_path, spawn, env={**ENV, "FLEET_ADMIN_TOKEN": "stale"})
    got = go(r, "pass1")
    for kind, _, env in spawn.calls:
        want = MARKER if kind in ("fleet-enqueue", "wait", "fetch") else None
        assert env.get("FLEET_ADMIN_TOKEN") == want
    assert got["message"] == "ch1-s001: refused [redacted] at [broker]/x"
    files = [p.read_text("utf-8") for p in (tmp_path / "review").rglob("*") if p.is_file()]
    assert files and not any(MARKER in t for t in files)


def test_the_bar_counts_jobs_over_all_scenes_and_the_time_left(tmp_path):
    now = [0.0]
    spawn = Spawn(lines={"wait": ["progress: done=2 leased=1 queued=0 dead=0"]}, hold="wait")
    r, _ = pass1(tmp_path, spawn, clock=lambda: now[0])
    r.start("ch1", "pass1")
    assert spawn.reached.wait(5)
    now[0] = 60.0
    got = row(r, "pass1")
    assert (got["status"], got["phase"], got["item"]) == ("running", "Reading shots", "ch1-s001")
    assert (got["done"], got["total"], got["seconds"], got["left"]) == (2, 5, 60.0, 90)
    assert [i["done"] for i in got["items"]] == [2, 0]
    spawn.gate.set()
    r.join()


def test_a_queue_nobody_takes_from_says_so(tmp_path):
    now = [0.0]
    spawn = Spawn(hold="wait")
    r, _ = pass1(tmp_path, spawn, clock=lambda: now[0])
    r.start("ch1", "pass1")
    assert spawn.reached.wait(5)
    run, cmd = r.running(), pipeline.Command([], scene="ch1-s001")
    for t, hint in ((299.0, False), (300.0, True)):
        now[0] = t
        r._line(run, cmd, "progress: done=0 leased=0 queued=3 dead=0", False)
        assert (row(r, "pass1")["message"] is not None) is hint
    r._line(run, cmd, "progress: done=0 leased=1 queued=2 dead=0", False)
    assert row(r, "pass1")["message"] is None
    spawn.gate.set()
    r.join()


def test_retry_puts_dead_jobs_back_in_the_queue_before_it_waits(tmp_path):
    spawn = Spawn(lines={"wait": ["dead: job-1 attempts=3"]})
    r, _ = pass1(tmp_path, spawn)
    got = go(r, "pass1")
    assert got["status"] == "failed" and got["message"].startswith("1 job(s) failed on every try")
    again, spawn2 = pass1(
        tmp_path, Spawn()
    )  # a new process: the dead job is read from the saved file
    go(again, "pass1")
    kinds = spawn2.kinds()
    assert kinds.index("--requeue") < kinds.index("wait")
    argv = spawn2.calls[kinds.index("--requeue")][1]
    assert argv[argv.index("--requeue") + 1] == "job-1"
    third, spawn3 = pass1(tmp_path, Spawn())
    go(third, "pass1")
    assert "--requeue" not in spawn3.kinds()


def test_no_gcloud_login_fails_before_anything_runs(tmp_path):
    def read(project):
        raise TokenError(LOGIN)

    r, spawn = pass1(tmp_path, Spawn(), read_token=read)
    got = go(r, "pass1")
    assert (got["status"], got["message"]) == ("failed", LOGIN) and spawn.calls == []


def test_pass_1_without_a_broker_url_does_not_start(tmp_path):
    r, spawn = pass1(tmp_path, Spawn(), env={})
    with pytest.raises(R.ConfigError, match="FLEET_BROKER_URL"):
        r.start("ch1", "pass1")
    assert spawn.calls == [] and r.running() is None


# ---- the other steps ----
def test_find_scenes_shows_listening_then_placing(tmp_path):
    (tmp_path / "ch1").mkdir()
    (tmp_path / "v.mp4").write_bytes(b"x")
    (tmp_path / "ch1" / "chapter.json").write_text('{"chapter": "ch1", "source": "v.mp4"}')
    now = [0.0]
    spawn = Spawn(lines={"run": [hook("transcribe", 2, 4, "1200")]}, hold="run")
    r, _ = make(tmp_path, facts_at("scenes"), spawn, clock=lambda: now[0])
    r.start("ch1", "scenes")
    assert spawn.reached.wait(5)
    now[0] = 100.0
    got = row(r, "scenes")
    assert (got["phase"], got["done"], got["total"], got["item"]) == ("Listening", 2, 4, "1200")
    assert got["left"] == 100
    r._line(r.running(), pipeline.Command([]), hook("place", 1, 8, "ch1-s001"), False)
    got = row(r, "scenes")
    assert (got["phase"], got["done"], got["total"]) == ("Placing scenes", 1, 8)
    spawn.gate.set()
    r.join()
    argv = spawn.calls[0][1]
    assert argv[argv.index("--extra") + 1] == "transcribe"
    assert argv[argv.index("--source") + 1] == str((tmp_path / "v.mp4").resolve())
    assert spawn.calls[0][2]["FLEET_PROGRESS"] == "1"


def test_a_hook_line_is_never_logged_and_its_text_is_never_shown(tmp_path):
    lines = ["plain", hook("pass2", 1, 2, "Some words from the game"), pipeline.HOOK + "{bad"]
    spawn = Spawn(lines={"fleet-pass2": lines}, hold="fleet-pass2")
    r, _ = make(tmp_path, facts_at("pass2"), spawn)
    r.start("ch1", "pass2")
    assert spawn.reached.wait(5)
    got = row(r, "pass2")
    assert (got["done"], got["total"], got["item"]) == (1, 2, None)
    spawn.gate.set()
    r.join()
    log = (tmp_path / "review" / "runs" / "ch1.pass2.log").read_text("utf-8")
    assert log == "[pass2] plain\n"


def test_the_time_left_of_a_step_taken_up_again(tmp_path):
    now = [0.0]
    # files: 1 of 8 was there at the start. The hook counts this command's own items, from 0.
    spawn = Spawn(lines={"fleet-pass2": [hook("pass2", 4, 8, "ch1-s005")]}, hold="fleet-pass2")
    r, _ = make(tmp_path, facts_at("pass2", pass2=Fact(1, 8)), spawn, clock=lambda: now[0])
    r.start("ch1", "pass2")
    assert spawn.reached.wait(5)
    now[0] = 40.0
    assert row(r, "pass2")["left"] == 40
    spawn.gate.set()
    r.join()


def test_a_failed_piece_does_not_stop_the_scenes_behind_it(tmp_path):
    spawn = Spawn(lines={"fleet-describe": ["1 of 3 pieces failed"]}, rc={"fleet-describe": 1})
    r, _ = make(tmp_path, facts_at("describe", describe=Fact(0, 5, SCENE)), spawn)
    got = go(r, "describe")
    assert len(spawn.calls) == 2
    assert got["status"] == "failed"
    assert got["message"] == "ch1-s001: 1 of 3 pieces failed; ch1-s002: 1 of 3 pieces failed"


@pytest.mark.parametrize(("step", "kind"), [("describe", "fleet-describe"), ("pass2", "fleet-pass2")])  # fmt: skip
def test_the_claude_limit_stops_at_once_and_says_so(tmp_path, step, kind):
    facts = facts_at(step, describe=Fact(0, 5, SCENE) if step == "describe" else Fact(1, 1))
    r, spawn = make(tmp_path, facts, Spawn(rc={kind: 3}))
    got = go(r, step)
    assert (got["status"], got["message"]) == ("failed", R.DESCRIBE_LIMIT)
    assert spawn.kinds().count(kind) == 1


def test_a_cast_with_skipped_speakers_is_still_a_draft(tmp_path):
    (tmp_path / "evt").mkdir()
    r, spawn = make(tmp_path, facts_at("cast"), Spawn(rc={"bible": 3}))
    assert go(r, "cast")["status"] == "ready"
    argv = spawn.calls[-1][1]
    assert argv[argv.index("--evt-dir") + 1] == str(tmp_path / "evt") and "--lore" not in argv


def test_a_step_that_needs_the_table_says_how_to_give_it(tmp_path):
    r, _ = make(tmp_path, facts_at("pass2"), table=None)
    with pytest.raises(pipeline.NotReady, match="--table"):
        r.start("ch1", "pass2")


# ---- stop, restart, times ----
def test_stop_ends_the_step_and_start_can_take_it_up_again(tmp_path):
    r, spawn = pass1(tmp_path, Spawn(hold="wait"))
    r.start("ch1", "pass1")
    assert spawn.reached.wait(5)
    with pytest.raises(LookupError):
        r.stop("ch2", "pass1")
    r.stop("ch1", "pass1")
    r.join()
    got = row(r, "pass1")
    assert (got["status"], got["message"]) == ("stopped", "Stopped. What finished is kept.")
    assert "fetch" not in spawn.kinds()
    spawn.hold = None
    r.start("ch1", "pass1")
    r.join()
    assert "fetch" in spawn.kinds()


def test_stop_kills_the_real_child(tmp_path):
    started = tmp_path / "started"
    argv = [sys.executable, "-c", f"import pathlib, time; pathlib.Path({str(started)!r}).touch(); time.sleep(60)"]  # fmt: skip
    r, _ = make(tmp_path, facts_at("export"), R.spawn)
    r._phases = lambda *a: [pipeline.Phase("Waiting", [pipeline.Command(argv)])]
    r.start("ch1", "export")
    end = time.monotonic() + 10
    while not started.exists() and time.monotonic() < end:
        time.sleep(0.02)
    (proc,) = r.running().children.live()
    r.stop("ch1", "export")
    r.join()
    assert proc.poll() is not None and row(r, "export")["status"] == "stopped"


def test_a_step_cut_off_by_a_restart_reads_as_stopped(tmp_path):
    r, spawn = make(tmp_path, facts_at("export"), Spawn(hold="export"))
    r.start("ch1", "export")
    assert spawn.reached.wait(5)
    after, _ = make(tmp_path, facts_at("export"))
    got = row(after, "export")
    assert (got["status"], got["message"]) == ("stopped", pipeline.RESTARTED)
    spawn.gate.set()
    r.join()


def test_the_time_of_every_try_adds_up(tmp_path):
    now = [0.0]

    class Slow(Spawn):
        def __call__(self, *a, **kw):
            now[0] += 10
            return super().__call__(*a, **kw)

    facts = facts_at("export")
    r, spawn = make(tmp_path, facts, Slow(rc={"export": 1}), clock=lambda: now[0])
    assert go(r, "export")["seconds"] == 10
    spawn.rc = {}
    go(r, "export")
    facts["export"] = Fact(1, 1)
    assert (row(r, "export")["status"], row(r, "export")["seconds"]) == ("done", 20)


def test_a_run_that_left_some_out_can_start_again(tmp_path):
    r, _ = make(tmp_path, facts_at("export"))
    got = go(r, "export")
    assert (got["status"], got["message"]) == ("ready", "The last run left some out.")


def test_after_is_called_only_when_a_step_ends_well(tmp_path):
    ended = []
    r, spawn = make(tmp_path, facts_at("export"), Spawn(rc={"export": 1}), after=lambda c, s: ended.append((c, s)))  # fmt: skip
    go(r, "export")
    assert ended == []
    spawn.rc = {}
    go(r, "export")
    assert ended == [("ch1", "export")]


# ---- what is done, from disk ----
def disk(data, store, redo=lambda s: False):
    return pipeline_state.facts(data, "ch1", store, R.Runner(data, env=ENV), redo)


def read_scene(data, scene, shots=2, described=0):
    folder = data / scene
    (folder / "pass1").mkdir(parents=True)
    (folder / "describe").mkdir()
    lines = ["shot\tpiece\tsha256"] + [f"{i}\t1\tsha-{i}" for i in range(1, shots + 1)]
    (folder / "manifest.tsv").write_text("\n".join(lines), encoding="utf-8")
    made = {"model": R.PASS1.defaults.model, "prompt_version": R.PASS1.defaults.prompt_version}
    for i in range(1, shots + 1):
        (folder / "pass1" / f"{i:03d}-1.json").write_text(json.dumps(made), encoding="utf-8")
    for i in range(1, described + 1):
        doc = {"version": pipeline_state.DESCRIBE_VERSION, "input_sha256": f"sha-{i}"}
        (folder / "describe" / f"{i:03d}-1.json").write_text(json.dumps(doc), encoding="utf-8")


def test_the_described_version_is_the_worker_s():
    src = (R.REPO / "worker" / "src" / "fleet_worker" / "describe.py").read_text("utf-8")
    assert f'VERSION = "{pipeline_state.DESCRIBE_VERSION}"' in src


def test_the_hook_prefix_is_the_one_both_packages_print():
    for p in ("segmenter/src/fleet_segment", "worker/src/fleet_worker"):
        assert f'PREFIX = "{pipeline.HOOK}"' in (R.REPO / p / "progress.py").read_text("utf-8")


def test_facts_count_the_files_of_every_scene(data, store, client):
    for s in SCENES[:2]:
        assert client.post(f"/api/scene/{s['scene']}/borders", json={"action": "confirm"}).status_code == 200  # fmt: skip
    read_scene(data, "ch1-s001", shots=2, described=1)
    got = disk(data, store)
    assert got["video"].complete and got["scenes"].complete
    assert (got["borders"].done, got["borders"].total) == (2, 3)
    # two scenes without a manifest count as one open item each, so the step is not done
    assert (got["pass1"].done, got["pass1"].total) == (2, 4)
    assert (got["describe"].done, got["describe"].items[0]["total"]) == (1, 2)
    assert got["cast"].url == "/names"
    assert not got["pass2"].complete and not got["export"].complete


def test_a_changed_clip_needs_a_new_description(data, store):
    read_scene(data, "ch1-s001", described=2)
    assert disk(data, store)["describe"].items[0]["done"] == 2
    manifest = data / "ch1-s001" / "manifest.tsv"
    manifest.write_text(manifest.read_text("utf-8").replace("sha-1", "sha-9"), encoding="utf-8")
    assert disk(data, store)["describe"].items[0]["done"] == 1


def test_a_scene_that_grew_counts_as_unread(data, store):
    read_scene(data, "ch1-s001")
    assert disk(data, store)["pass1"].items[0]["done"] == 2
    assert disk(data, store, lambda s: s == "ch1-s001")["pass1"].items[0]["done"] == 0


def test_a_new_chapter_waits_for_its_scenes(tmp_path, store):
    (tmp_path / "v.mp4").write_bytes(b"x")
    pipeline_state.add_chapter(tmp_path, "ch2", "v.mp4")
    got = pipeline_state.facts(tmp_path, "ch2", store, R.Runner(tmp_path, env=ENV), lambda s: False)
    assert got["video"].complete and not got["scenes"].complete


def test_unplaced_video_keeps_the_borders_step_open(data, store, client):
    write_borders(data, [SCENES[0], {**SCENES[2], "start": 40.0}])
    for s in (SCENES[0], SCENES[2]):
        client.post(f"/api/scene/{s['scene']}/borders", json={"action": "confirm"})
    got = disk(data, store)["borders"]
    assert (got.done, got.total) == (2, 3) and got.note.startswith("1 stretch")


def test_a_leftover_scene_is_read_but_never_described_or_written(data, store, client):
    write_borders(data, [SCENES[0], {**SCENES[2], "start": 40.0}])
    body = {"action": "scene"}
    assert client.post("/api/leftover/ch1/10.000-40.000", json=body).status_code == 200
    got = disk(data, store)
    scenes = {k: [i["scene"] for i in got[k].items] for k in ("pass1", "describe", "pass2")}
    assert scenes["pass1"] == ["ch1-s001", "ch1-x001", "ch1-s003"]
    assert scenes["describe"] == scenes["pass2"] == ["ch1-s001", "ch1-s003"]


# ---- the routes ----
@pytest.fixture
def api(data, store, monkeypatch):
    spawn = Spawn()
    monkeypatch.setattr(pipeline, "spawn", spawn)
    monkeypatch.setattr(pipeline_state, "ffprobe_seconds", lambda p: 900.0)
    runner = R.Runner(data, env=ENV, spawn=lambda *a: 0, read_token=lambda project: MARKER)
    app = create_app(data, SESSION, PORT, store=store, media=Media(data, run=lambda argv: None), runner=runner)  # fmt: skip
    c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={SESSION}", follow_redirects=False).status_code == 303
    c.spawn, c.runner = spawn, runner
    return c


def test_add_a_chapter_from_a_listed_video(api, data):
    (data / "part-2.mp4").write_bytes(b"xyz")
    (data / "notes.txt").write_text("no")
    assert api.get("/api/videos").json()["videos"] == [
        {"name": "part-2.mp4", "bytes": 3, "seconds": 900.0, "chapters": []},
        {"name": "src.mkv", "bytes": 20, "seconds": 900.0, "chapters": ["ch1"]},
    ]
    r = api.post("/api/chapters", json={"chapter": "ch2", "video": "part-2.mp4"})
    assert r.status_code == 201
    assert [s["status"] for s in r.json()["steps"]][:3] == ["done", "ready", "waiting"]
    assert api.post("/api/chapters", json={"chapter": "ch2", "video": "part-2.mp4"}).status_code == 409  # fmt: skip
    assert api.get("/api/videos").json()["videos"][0]["chapters"] == ["ch2"]


@pytest.mark.parametrize(
    "body",
    [
        {"chapter": "ch3", "video": "../src.mkv"},
        {"chapter": "ch3", "video": "missing.mp4"},
        {"chapter": "../ch3", "video": "src.mkv"},
        {"chapter": "con", "video": "src.mkv"},
        {"chapter": "review", "video": "src.mkv"},
        {"chapter": "ch3"},
    ],
)
def test_a_bad_chapter_or_video_writes_nothing(api, data, body):
    before = sorted(p.name for p in data.iterdir())
    assert api.post("/api/chapters", json=body).status_code == 400
    assert sorted(p.name for p in data.iterdir()) == before


def test_the_step_routes_start_stop_and_refuse(api, data):
    assert api.get("/api/chapter/ch9/pipeline").status_code == 404
    assert api.get("/api/chapter/review/pipeline").status_code == 404
    assert api.post("/api/chapter/ch1/steps/borders/start").status_code == 404
    assert api.post("/api/chapter/ch1/steps/pass1/start").status_code == 409  # borders first
    assert api.post("/api/chapter/ch1/steps/pass1/stop").status_code == 409  # not running
    for s in SCENES:
        api.post(f"/api/scene/{s['scene']}/borders", json={"action": "confirm"})
    api.spawn.hold = "wait"
    r = api.post("/api/chapter/ch1/steps/pass1/start")
    assert r.status_code == 200 and MARKER not in r.text
    assert api.spawn.reached.wait(5)
    # a scene's own run and a chapter's step never run together
    r = api.post("/api/run/ch1-s002", json={"type": "pass1"})
    assert (r.status_code, r.json()["detail"]) == (409, "Pass 1 is running for ch1")
    r = api.post("/api/chapter/ch1/steps/pass1/stop")
    assert r.status_code == 200


def test_the_demo_has_no_pipeline(client):
    assert client.get("/api/videos").status_code == 404
    assert client.get("/api/chapter/ch1/pipeline").status_code == 404
    assert client.post("/api/chapters", json={"chapter": "ch2", "video": "src.mkv"}).status_code == 404  # fmt: skip
