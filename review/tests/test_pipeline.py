"""The chapter pipeline (ADR 0110): what is done is read from disk, one step runs at a time, Stop and a restart keep
what finished, and no answer carries the admin token or a path a request named."""

import hashlib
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
KINDS = ("--requeue", "fleet-enqueue", "wait", "fetch", "shots", "bible", "fleet-describe", "timing", "fleet-pass2", "export", "run")  # fmt: skip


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
        if key == "pass2" and not before:  # a scene to write, or the writing does not run
            out[key] = Fact(0, 1, [{"scene": "ch1-s001", "done": 0, "total": 1}])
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
    assert got["message"].startswith("ch1-s001: refused [redacted] at [broker]/x")
    assert MARKER not in got["message"] and "broker.test" not in got["message"]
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


def test_shots_read_stay_read_while_their_results_come_home_and_after_a_stop(tmp_path):
    spawn = Spawn(lines={"wait": ["progress: done=2 leased=0 queued=0 dead=0"]}, hold="fetch")
    r, _ = pass1(tmp_path, spawn)
    r.start("ch1", "pass1")
    assert spawn.reached.wait(5)
    got = row(r, "pass1")
    assert (got["phase"], got["done"], got["left"]) == ("Fetching results", 4, None)
    assert [i["done"] for i in got["items"]] == [2, 2]
    r.stop("ch1", "pass1")
    r.join()
    got = row(r, "pass1")
    assert (got["status"], got["done"]) == ("stopped", 4)
    spawn.hold, spawn.reached = "shots", threading.Event()
    r.start("ch1", "pass1")
    assert spawn.reached.wait(5)
    assert [i["done"] for i in row(r, "pass1")["items"]] == [2, 2]
    spawn.gate.set()
    r.join()


def test_a_scene_cut_again_elsewhere_loses_its_saved_count(tmp_path):
    def cut(scene, text):
        (tmp_path / scene).mkdir(exist_ok=True)
        (tmp_path / scene / R.PASS1.manifest).write_text(text, encoding="utf-8")

    cut("ch1-s001", "old shots")
    cut("ch1-s002", "its shots")
    spawn = Spawn(lines={"wait": ["progress: done=2 leased=0 queued=0 dead=0"]}, hold="fetch")
    r, _ = pass1(tmp_path, spawn)
    r.start("ch1", "pass1")
    assert spawn.reached.wait(5)
    r.stop("ch1", "pass1")
    r.join()
    assert [i["done"] for i in row(r, "pass1")["items"]] == [2, 2]
    cut("ch1-s001", "new shots")  # from its own page, or by command
    got = row(r, "pass1")
    assert ([i["done"] for i in got["items"]], got["done"]) == ([0, 2], 2)
    spawn.hold, spawn.reached = "shots", threading.Event()
    r.start("ch1", "pass1")
    assert spawn.reached.wait(5)
    assert [i["done"] for i in row(r, "pass1")["items"]] == [0, 2]
    spawn.gate.set()
    r.join()


def test_a_scene_the_run_itself_cuts_anew_starts_from_nothing_read(tmp_path):
    lists = [tmp_path / s["scene"] / R.PASS1.manifest for s in SCENE]
    for p in lists:
        p.parent.mkdir()
        p.write_text("old shots", encoding="utf-8")
    spawn = Spawn(lines={"wait": ["progress: done=2 leased=0 queued=0 dead=0"]}, hold="fetch")
    r, _ = pass1(tmp_path, spawn)
    r.start("ch1", "pass1")
    assert spawn.reached.wait(5)
    r.stop("ch1", "pass1")
    r.join()
    spawn.hold, spawn.reached = "shots", threading.Event()
    r.start("ch1", "pass1")
    assert spawn.reached.wait(5)
    lists[0].write_text("new shots", encoding="utf-8")
    assert [i["done"] for i in row(r, "pass1")["items"]] == [0, 2]
    r.stop("ch1", "pass1")
    r.join()
    assert [i["done"] for i in row(r, "pass1")["items"]] == [0, 2]


def test_a_saved_count_is_never_more_than_the_shots_there_are():
    assert pipeline._with_jobs(SCENE, {"ch1-s001": 9})[0]["done"] == SCENE[0]["total"]


def test_describe_names_the_scene_not_the_shot(tmp_path):
    spawn = Spawn(lines={"fleet-describe": [hook("describe", 1, 3, "004-1")]}, hold="fleet-describe")  # fmt: skip
    r, _ = make(tmp_path, facts_at("describe", describe=Fact(0, 5, SCENE)), spawn)
    r.start("ch1", "describe")
    assert spawn.reached.wait(5)
    assert row(r, "describe")["item"] == "ch1-s001"
    spawn.gate.set()
    r.join()


def test_pass_2_keeps_each_scene_it_wrote_when_it_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline_state, "pass2_inputs", lambda data, ch, s: f"new-{s}")
    told = [{"scene": f"ch1-s00{i}", "done": 0, "total": 1} for i in (1, 2, 3)]
    lines = [hook("pass2", 0, 3, "ch1-s001"), "ch1-s001: failed model: timeout",
             hook("pass2", 1, 3, "ch1-s002"), "ch1-s002: written 4 texts",
             hook("pass2", 2, 3, "ch1-s003")]  # fmt: skip
    spawn = Spawn(lines={"fleet-pass2": lines}, hold="fleet-pass2")
    r, _ = make(tmp_path, facts_at("pass2", pass2=Fact(0, 3, told)), spawn)
    r._save("ch1", "pass2", inputs={"ch1-s003": "old"})
    r.start("ch1", "pass2")
    assert spawn.reached.wait(5)
    assert [i["done"] for i in row(r, "pass2")["items"]] == [0, 1, 0]
    r.stop("ch1", "pass2")
    r.join()
    assert r._saved("ch1")["pass2"]["inputs"] == {"ch1-s002": "new-ch1-s002", "ch1-s003": "old"}


@pytest.mark.parametrize("stop", [False, True])
def test_a_change_made_while_pass_2_writes_is_not_taken_as_read(tmp_path, monkeypatch, stop):
    now = {"is": "before"}
    monkeypatch.setattr(pipeline_state, "pass2_inputs", lambda data, ch, s: now["is"])
    told = [{"scene": f"ch1-s00{i}", "done": 0, "total": 1} for i in (1, 2)]
    lines = [hook("pass2", 0, 2, "ch1-s001"), hook("pass2", 1, 2, "ch1-s002")]
    spawn = Spawn(lines={"fleet-pass2": lines}, hold="fleet-pass2")
    r, _ = make(tmp_path, facts_at("pass2", pass2=Fact(0, 2, told)), spawn)
    r.start("ch1", "pass2")
    assert spawn.reached.wait(5)
    now["is"] = "after"
    if stop:
        r.stop("ch1", "pass2")
    else:
        spawn.gate.set()
    r.join()
    assert r._saved("ch1")["pass2"]["inputs"]["ch1-s001"] == "before"


def test_a_chapter_that_names_no_video_says_so(data, store):
    path = data / "ch1" / "borders.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    del doc["source"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert disk(data, store)["video"].note == "ch1's files do not name its video."


def test_a_chapter_whose_video_is_gone_names_it(data, store):
    (data / "src.mkv").unlink()
    facts = disk(data, store)
    assert (facts["video"].url, facts["video"].note) == (None, "src.mkv is not in the data folder.")
    r, _ = make(data, facts)
    assert (row(r, "video")["status"], row(r, "video")["message"]) == (
        "failed",
        facts["video"].note,
    )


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


def test_dead_jobs_are_remembered_until_they_are_requeued(tmp_path):
    def no_login(project):
        raise TokenError(LOGIN)

    go(pass1(tmp_path, Spawn(lines={"wait": ["dead: job-1 attempts=3"]}))[0], "pass1")
    go(
        pass1(tmp_path, Spawn(), read_token=no_login)[0], "pass1"
    )  # the retry never reached the requeue
    r, spawn = pass1(
        tmp_path, Spawn(rc={"--requeue": 1})
    )  # and here someone had requeued it already
    go(r, "pass1")
    assert "--requeue" in spawn.kinds() and "fetch" in spawn.kinds()
    r, spawn = pass1(tmp_path, Spawn())
    go(r, "pass1")
    assert "--requeue" not in spawn.kinds()


def test_one_scene_s_cancelled_jobs_do_not_keep_the_others_from_coming_home(tmp_path):
    spawn = Spawn(lines={"wait": [("2 job(s) cancelled", True)], "fetch": [("no result", True)]}, rc={"wait": 1, "fetch": 1})  # fmt: skip
    r, _ = pass1(tmp_path, spawn)
    got = go(r, "pass1")
    assert spawn.kinds().count("wait") == spawn.kinds().count("fetch") == 2
    assert got["message"] == "ch1-s001: 2 job(s) cancelled; ch1-s002: 2 job(s) cancelled"


def test_a_scene_that_could_not_be_cut_stops_pass_1_with_the_reason(tmp_path):
    report = {"chapter": "ch1", "scenes": [], "skipped": [{"scene": "ch1-s002", "reason": "a hand-cut manifest"}]}  # fmt: skip
    lines = [hook("cut", 1, 2, "ch1-s002"), *json.dumps(report, indent=1).splitlines()]
    r, spawn = pass1(tmp_path, Spawn(lines={"shots": lines}))
    got = go(r, "pass1")
    assert (got["status"], got["message"]) == ("failed", "ch1-s002: a hand-cut manifest")
    assert "fleet-enqueue" not in spawn.kinds()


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
    two = [{"scene": f"ch1-s00{i}", "done": 0, "total": 1} for i in (1, 2)]
    r, _ = make(tmp_path, facts_at("pass2", pass2=Fact(0, 2, two)), spawn)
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
    items = [{"scene": f"ch1-s00{i}", "done": int(i == 1), "total": 1} for i in range(1, 9)]
    r, _ = make(tmp_path, facts_at("pass2", pass2=Fact(1, 8, items)), spawn, clock=lambda: now[0])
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


def test_the_cast_step_then_asks_who_is_in_the_movies(tmp_path):
    (tmp_path / "evt").mkdir()
    r, spawn = make(tmp_path, facts_at("cast"))
    go(r, "cast")
    draft, seen = [argv for kind, argv, _ in spawn.calls if kind == "bible"]
    assert "--seen" not in draft and {"--seen", "--movies"} <= set(seen)
    assert seen[seen.index("--evt-dir") + 1] == str(tmp_path / "evt")


@pytest.mark.parametrize("rc", [1, 3])
def test_a_movie_check_that_fails_never_fails_the_cast(tmp_path, rc):
    class Second(Spawn):
        def __call__(self, argv, *a, **kw):
            return super().__call__(argv, *a, **kw) or (rc if "--seen" in argv else 0)

    r, _ = make(tmp_path, facts_at("cast"), Second())
    assert (
        go(r, "cast")["status"] == "ready"
    )  # these facts never change; a failed step would say so


def test_the_cast_names_the_movies_not_checked_for_this_draft(data, store):
    movies = [s["scene"] for s in SCENES if s["kind"] == "movie"]
    assert movies
    draft = {"schema": "bible-v1", "chapter": "ch1", "entities": []}
    (data / "ch1" / "bible.draft.json").write_text(json.dumps(draft), encoding="utf-8")
    (data / "ch1" / "names.json").write_text('{"chapter": "ch1", "speakers": []}', encoding="utf-8")
    sha = hashlib.sha256((data / "ch1" / "bible.draft.json").read_bytes()).hexdigest()
    want = f"Not checked for silent characters: {', '.join(movies)}."

    def note():
        return disk(data, store)["cast"].note

    assert note() == want
    seen = data / "ch1" / "bible.seen.json"
    sound, half = {"shots": "h", "looks": {}, "people": {}}, {"shots": "h"}
    seen.write_text(
        json.dumps({"draft_sha256": sha, "movies": dict.fromkeys(movies, sound)}), "utf-8"
    )
    assert note() is None
    for bad in (
        json.dumps({"draft_sha256": sha, "movies": dict.fromkeys(movies, half)}),
        "[" * 200_000,
    ):
        seen.write_text(bad, "utf-8")
        assert note() == want
    seen.write_text(
        json.dumps({"draft_sha256": "0", "movies": dict.fromkeys(movies, sound)}), "utf-8"
    )
    assert note() == want


@pytest.mark.parametrize("rc", [1, 2])
def test_a_cast_command_that_failed_is_a_failed_step(tmp_path, rc):
    r, _ = make(tmp_path, facts_at("cast"), Spawn(lines={"bible": [("refused", True)]}, rc={"bible": rc}))  # fmt: skip
    got = go(r, "cast")
    assert (got["status"], got["message"]) == ("failed", "refused")


@pytest.mark.parametrize("rc", [0, 1])
def test_pass_2_names_each_scene_it_left_out_and_why(tmp_path, rc):
    lines = [
        "ch1-s001: failed model: timeout (8 s)",
        "ch1-s002: skipped: no rows for e01",
        "ch1-x001: skipped: a leftover scene (ADR 0090)",  # never expected, so never a failure
        "ch1-s003: written 12 entries (8 s)",
    ]
    told = [{"scene": f"ch1-s00{i}", "done": 0, "total": 1} for i in (1, 2, 3)]
    r, _ = make(tmp_path, facts_at("pass2", pass2=Fact(0, 3, told)), Spawn(lines={"fleet-pass2": lines}, rc={"fleet-pass2": rc}))  # fmt: skip
    got = go(r, "pass2")
    assert got["status"] == "failed"
    assert got["message"] == "ch1-s001: model: timeout (8 s); ch1-s002: no rows for e01"


def test_a_failure_never_shows_this_pc_s_folders(tmp_path):
    error = f"PermissionError: [Errno 13] Permission denied: {str(tmp_path / 'ch1-s001' / 'manifest.tsv')!r}"  # fmt: skip
    r, _ = make(tmp_path, facts_at("export"), Spawn(lines={"export": [(error, True)]}, rc={"export": 1}))  # fmt: skip
    got = go(r, "export")
    assert "[data]" in got["message"] and "manifest.tsv" in got["message"]
    assert tmp_path.name not in got["message"]


def test_a_read_that_overlaps_the_end_of_a_step_never_shows_it_unfinished(tmp_path):
    facts, r = facts_at("export"), None

    def slow(chapter):  # the step ends, its last file written, while this read is under way
        before = dict(facts)
        if spawn.reached.is_set() and not spawn.gate.is_set():
            facts["export"] = Fact(1, 1)
            spawn.gate.set()
            r.join()
        return before

    r, spawn = make(tmp_path, facts, Spawn(hold="export"))
    r.facts = slow
    r.start("ch1", "export")
    assert spawn.reached.wait(5)
    assert row(r, "export")["status"] == "running"
    assert row(r, "export")["status"] == "done"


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
    assert (got.done, got.total) == (2, 3) and got.note.endswith("1 leftover.")


def test_a_moved_border_reopens_pass_1(data, store, client):
    read_scene(data, "ch1-s001")  # the scene is 0 to 10 s
    manifest = data / "ch1-s001" / "manifest.tsv"
    rows = [
        "shot\tpiece\tsha256\tstart\tlength",
        "1\t1\tsha-1\t0.000\t6.000",
        "2\t1\tsha-2\t6.000\t4.000",
    ]
    manifest.write_text("\n".join(rows), encoding="utf-8")
    assert disk(data, store)["pass1"].items[0]["done"] == 2
    store.add("ch1-s001", "border.start", "set", 1.0, based_on=pipeline_state.load_scenes(data)[0].sha256)  # fmt: skip
    assert disk(data, store)["pass1"].items[0]["done"] == 0


def written(data, scene, **doc):
    folder = data / scene
    folder.mkdir(exist_ok=True)
    (folder / "pass2.json").write_text(json.dumps({"schema": "pass2-v2", **doc}), encoding="utf-8")


def test_a_cast_changed_after_pass_2_reopens_it(data, store, monkeypatch):
    for s in SCENES:
        written(data, s["scene"])
    monkeypatch.setattr(pipeline_state, "_scene_card_for", lambda *a: "not reviewed")
    done = lambda: [i["done"] for i in disk(data, store)["pass2"].items]
    assert done() == [1, 1, 1]  # written by command: the files count as they are
    r, _ = make(data, facts_at("pass2", pass2=Fact(0, 3, [{"scene": s["scene"], "done": 0, "total": 1} for s in SCENES])))  # fmt: skip
    go(r, "pass2")
    assert done() == [1, 1, 1]
    (data / "ch1" / "bible.json").write_text("{}", encoding="utf-8")
    assert done() == [0, 0, 0]
    written(
        data, "ch1-s002", producer="hand"
    )  # the scene editor has its own flag for this (ADR 0102)
    assert done() == [0, 1, 0]


def test_pass_2_times_the_cues_after_writing_and_before_review(tmp_path):  # ADR 0145
    told = [{"scene": "ch1-s001", "done": 0, "total": 1}]
    spawn = Spawn()

    def facts(chapter):  # what needs timing is known only once the texts are written
        late = ("ch1-s002", "ch1-s003") if "fleet-pass2" in spawn.kinds() else ()
        return facts_at("pass2", pass2=Fact(0, 1, told, to_time=late))

    r = pipeline.ChapterRunner(tmp_path, tmp_path / "table", facts, spawn=spawn, env=ENV)
    assert go(r, "pass2")["status"] != "failed"
    assert spawn.kinds() == ["export", "fleet-pass2", "timing"]
    argv = spawn.calls[-1][1]
    assert argv[argv.index("--chapter") + 1] == "ch1" and "--table" in argv
    assert "--report" not in argv
    scenes = [argv[i + 1] for i, a in enumerate(argv) if a == "--scene"]
    assert scenes == ["ch1-s002", "ch1-s003"]


def test_pass_2_runs_no_timing_when_no_scene_needs_it(tmp_path):
    told = [{"scene": "ch1-s001", "done": 0, "total": 1}]
    r, spawn = make(tmp_path, facts_at("pass2", pass2=Fact(0, 1, told)))
    assert go(r, "pass2")["status"] != "failed"
    assert spawn.kinds() == ["export", "fleet-pass2"]


@pytest.mark.parametrize("rc", [1, 3])
def test_a_timing_that_failed_does_not_fail_pass_2(tmp_path, rc):
    told = [{"scene": "ch1-s001", "done": 0, "total": 1}]
    spawn = Spawn(rc={"timing": rc})
    facts = facts_at("pass2", pass2=Fact(0, 1, told, to_time=("ch1-s001",)))
    r, _ = make(tmp_path, facts, spawn)
    go(r, "pass2")
    assert r._saved("ch1")["pass2"]["status"] == "done" and "timing" in spawn.kinds()


def test_pass_2_names_the_movies_whose_cue_times_were_not_checked(data, store):
    fact = lambda: disk(data, store)["pass2"]
    for s in SCENES:
        written(data, s["scene"], kind=s["kind"])
    movies = [s["scene"] for s in SCENES if s["kind"] == "movie"]
    assert movies and fact().note.startswith(f"Cue times not checked: {', '.join(movies)}.")
    command = "fleet-pass2 timing --data <data> --chapter ch1 --table <table>"
    assert command + "".join(f" --scene {s}" for s in movies) in fact().note
    assert fact().to_time == tuple(movies) and "saved review" not in fact().note
    done = {"version": "timing-v2", "complete": True, "cues": []}
    for s in movies:  # a complete record of an older version is not timed
        written(data, s, kind="movie", timing={**done, "version": "timing-v1"})
    assert fact().to_time == tuple(movies)
    for s in movies:
        written(data, s, kind="movie", timing=done)
    assert fact().note is None and fact().to_time == ()
    written(data, movies[0], kind="movie", timing={**done, "complete": False})
    assert movies[0] in fact().note and fact().to_time == (movies[0],)
    written(data, movies[0], kind="movie", producer="hand")  # timing never changes it
    assert fact().note is None and fact().to_time == ()


@pytest.mark.parametrize("target", ["pass2", "pass2.importance", "pass2.verdict", "pass2.draft"])
def test_a_movie_with_a_saved_review_is_never_timed_by_the_pipeline(data, store, target):
    for s in SCENES:
        written(data, s["scene"], kind=s["kind"])
    movies = [s["scene"] for s in SCENES if s["kind"] == "movie"]
    sha = hashlib.sha256((data / movies[0] / "pass2.json").read_bytes()).hexdigest()
    store.add(movies[0], target, "set", {"entries": []}, based_on=sha)
    got = disk(data, store)["pass2"]
    assert got.to_time == tuple(movies[1:])
    assert f"{movies[0]} has a saved review" in got.note
    assert f"--scene {movies[0]}" not in got.note  # pasting the command must not make it stale
    assert all(f"--scene {s}" in got.note for s in movies[1:])
    written(data, movies[0], kind="movie", again=True)  # written again: not the reviewed file
    assert movies[0] in disk(data, store)["pass2"].to_time


def test_a_drafted_cast_waits_for_the_reviewer(data, store):
    (data / "ch1" / "names.json").write_text('{"chapter": "ch1", "speakers": []}', encoding="utf-8")
    assert disk(data, store)["cast"] == Fact(0, 1)
    draft = data / "ch1" / "bible.draft.json"
    draft.write_text(json.dumps({"entities": [{"id": "char-01", "label": "", "full": "", "appearances": []}]}))  # fmt: skip
    got = disk(data, store)["cast"]
    assert (got.complete, got.url) == (False, "/chapter/ch1/bible")
    draft.write_text("{cut off")  # the draft command refuses while the file is there: no Start
    assert disk(data, store)["cast"].url == "/chapter/ch1/bible"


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
        {"chapter": "ch02", "video": "src.mkv"},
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
    assert api.get("/api/chapter/nope/pipeline").status_code == 404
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


def confirm_all(api):
    for s in SCENES:
        api.post(f"/api/scene/{s['scene']}/borders", json={"action": "confirm"})


def test_the_app_refuses_a_step_beside_a_scene_s_run(api, monkeypatch):
    confirm_all(api)
    monkeypatch.setattr(api.runner, "_runs", {"ch1-s002": R.Run("ch1-s002", "pass1", "Pass 1", "m", "p", "footage", [], None)})  # fmt: skip
    r = api.post("/api/chapter/ch1/steps/pass1/start")
    assert (r.status_code, r.json()["detail"]) == (409, "a run is going for ch1-s002")


def test_closing_the_app_ends_the_step(data, store, monkeypatch):
    spawn = Spawn(hold="wait")
    monkeypatch.setattr(pipeline, "spawn", spawn)
    runner = R.Runner(data, env=ENV, spawn=lambda *a: 0, read_token=lambda project: MARKER)
    app = create_app(data, SESSION, PORT, store=store, media=Media(data, run=lambda argv: None), runner=runner)  # fmt: skip
    with TestClient(app, base_url=BASE) as c:
        c.get(f"/?t={SESSION}", follow_redirects=False)
        confirm_all(c)
        assert c.post("/api/chapter/ch1/steps/pass1/start").status_code == 200
        assert spawn.reached.wait(5)
    saved = data / "review" / "pipeline" / "ch1.json"
    end = time.monotonic() + 5
    while time.monotonic() < end and json.loads(saved.read_text("utf-8"))["pass1"]["status"] == "running":  # fmt: skip
        time.sleep(0.02)
    assert json.loads(saved.read_text("utf-8"))["pass1"]["status"] == "stopped"


def test_a_new_chapter_s_preview_is_built_once_its_scenes_are_found(data, store, monkeypatch):
    built = []
    (data / "part-2.mp4").write_bytes(b"xyz")

    class Finds(Spawn):
        def __call__(self, argv, *a, **kw):
            scene = {**SCENES[0], "scene": "ch2-s001"}
            write_borders(data, [scene], chapter="ch2")
            return super().__call__(argv, *a, **kw)

    monkeypatch.setattr(pipeline, "spawn", Finds())
    media = Media(data, run=lambda argv: None)
    monkeypatch.setattr(media, "build_proxies_in_background", lambda jobs: built.append(len(jobs)))
    runner = R.Runner(data, env=ENV, read_token=lambda project: MARKER)
    app = create_app(data, SESSION, PORT, store=store, media=media, runner=runner, table=data)
    c = TestClient(app, base_url=BASE)
    c.get(f"/?t={SESSION}", follow_redirects=False)
    assert c.post("/api/chapters", json={"chapter": "ch2", "video": "part-2.mp4"}).status_code == 201  # fmt: skip
    assert c.post("/api/chapter/ch2/steps/scenes/start").status_code == 200
    end = time.monotonic() + 5
    while not built and time.monotonic() < end:
        time.sleep(0.02)
    assert built


def test_a_joined_leftover_reopens_pass_1_through_the_app(api, data, store):
    write_borders(data, [SCENES[0], {**SCENES[2], "start": 40.0}])
    read_scene(data, "ch1-s001")
    count = lambda: api.get("/api/chapter/ch1/pipeline").json()["steps"][3]["items"][0]["done"]
    assert count() == 2
    time.sleep(1.1)  # a correction's time is kept to the second
    assert api.post("/api/leftover/ch1/10.000-40.000", json={"action": "before"}).status_code == 200
    assert count() == 0


def test_the_demo_has_no_pipeline(client):
    assert client.get("/api/videos").status_code == 404
    assert client.get("/api/chapter/ch1/pipeline").status_code == 404
    assert client.post("/api/chapters", json={"chapter": "ch2", "video": "src.mkv"}).status_code == 404  # fmt: skip


# ---- the page ----
def test_a_chapter_with_no_video_yet_can_be_opened_but_not_started(api, data):
    page = api.get("/chapter/ch2/pipeline")
    assert page.status_code == 200 and "data-chapter='ch2'" in page.text
    assert "href='/chapter/ch2' hidden" in page.text, "its own page does not exist yet"
    got = api.get("/api/chapter/ch2/pipeline").json()["steps"]
    assert [s["status"] for s in got][:2] == ["yours", "waiting"]
    assert api.post("/api/chapter/ch2/steps/scenes/start").status_code == 404
    assert not (data / "ch2").exists(), "looking makes no chapter"
    assert "href='/chapter/ch1'>Chapter" in api.get("/chapter/ch1/pipeline").text
    for bad in ("ch02", "con", "review"):
        assert api.get(f"/chapter/{bad}/pipeline").status_code == 404


def test_the_new_chapter_link_goes_to_the_one_under_way(api, data):
    assert "/chapter/ch2/pipeline'>New chapter" in api.get("/").text
    (data / "part-2.mp4").write_bytes(b"xyz")
    api.post("/api/chapters", json={"chapter": "ch2", "video": "part-2.mp4"})
    assert "/chapter/ch2/pipeline'>New chapter" in api.get("/").text, "ch2 has no scenes yet"
    (data / "ch2" / "borders.json").write_text("{}")
    assert pipeline_state.next_chapter(data) == "ch3"


def test_the_links_show_only_where_jobs_run(api, client):
    assert "/chapter/ch1/pipeline" in api.get("/chapter/ch1").text
    assert "/pipeline" not in client.get("/chapter/ch1").text + client.get("/").text
    assert client.get("/chapter/ch1/pipeline").status_code == 404


def test_shots_are_the_middle_of_each_clip_in_story_order(api, data):
    (data / "ch1-s001").mkdir(exist_ok=True)
    (data / "ch1-s001" / "manifest.tsv").write_text(
        "shot\tpiece\tstart\tlength\tsha256\n1\t1\t10\t4\ta\n2\t1\t14\t1\tb\n"
    )
    got = api.get("/api/chapter/ch1/shots").json()["scenes"]
    assert [s["start"] for s in got] == sorted(s["start"] for s in got)
    assert {s["scene"]: s["shots"] for s in got}["ch1-s001"] == [12.0, 14.5]
    assert api.get("/api/chapter/ch9/shots").status_code == 404


def test_an_earlier_chapters_confirmed_cast_is_part_of_what_pass_2_reads(tmp_path):
    for ch in ("ch1", "ch2", "ch10", "d1"):
        (tmp_path / ch).mkdir()

    def inputs():
        return [
            pipeline_state.pass2_inputs(tmp_path, c, f"{c}-s001") for c in ("ch1", "ch2", "ch10")
        ]

    def changed(name, text):
        before = inputs()
        (tmp_path / name).write_text(text, encoding="utf-8")
        return [a != b for a, b in zip(before, inputs(), strict=True)]

    draft = '{"entities": []}'
    sha = hashlib.sha256(draft.encode()).hexdigest()
    assert changed("ch2/bible.json", json.dumps({"draft_sha256": sha})) == [False, True, True]
    assert changed("ch2/bible.draft.json", draft) == [
        False,
        False,
        False,
    ]  # the draft it was made from
    assert changed("ch2/bible.draft.json", "{}") == [
        False,
        False,
        True,
    ]  # re-drafted: not confirmed now
    assert changed("d1/bible.json", "{}") == [False, False, False]  # not a chapter to fleet-pass2
