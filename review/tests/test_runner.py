"""The runner (ADR 0069, spec section 5): a job type's steps as subprocesses in order, a failure stops the rest,
one run per scene, the admin token only in the broker steps' environment, runner.json read with defaults and
refused when it names anything else. A fake spawn records the commands; nothing runs."""

import json
import os
import subprocess
import sys
import threading
import time

import pytest
from fleet_review import runner as R
from fleet_review.gcloud import LOGIN, TokenError

TOKEN = "invented-admin-token-0123456789abcdefghij"
SHAS = ["1" * 64, "2" * 64, "3" * 64]
MANIFEST = "shot\tpiece\tstart\tlength\tfile\tsha256\n" + "".join(
    f"00{i}\t1\t{i}.000\t1.000\tshots/{h}.mp4\t{h}\n" for i, h in enumerate(SHAS, 1)
)
TOY_MANIFEST = f"id\tfile\tsha256\na\tin/a.bin\t{'a' * 64}\nb\tin/b.bin\t{'b' * 64}\n"
ENQUEUED = [
    "fleet-enqueue: 3 uploaded, 0 already there",
    "fleet-enqueue: 3/3 jobs added",
    "fleet-enqueue: 3/3 rows recorded in pass1-jobs.json",
]
WAITED = [
    "progress: done=0 leased=1 queued=2 dead=0 cancelled=0 unknown=0",
    "progress: done=3 leased=0 queued=0 dead=0 cancelled=0 unknown=0",
]
FETCHED = ["ch1-s002: 3 done, 0 pending, 0 mismatched"]
DEAD = [
    "progress: done=2 leased=0 queued=0 dead=1 cancelled=0 unknown=0",
    "dead: ch1-s002-pass1-abc attempts=3",
]
ENV = {"FLEET_BROKER_URL": "https://broker.test"}


def err(line):
    """A line the CLI printed on stderr (a FakeSpawn `lines` entry)."""
    return (line, True)


class FakeSpawn:
    """Answers each command by the CLI it runs and records (kind, argv, env). `shots` and toy's prepare write
    their manifest and pass 1's `fetch` its result files, as the real CLIs would. A `lines` entry is a stdout
    line, or err(line) for stderr."""

    def __init__(self, data, *, lines=None, fail=None, gate=None, manifest=MANIFEST):
        self.data, self.calls, self.fail, self.gate, self.manifest = (
            data,
            [],
            fail or {},
            gate,
            manifest,
        )
        self.lines = {"enqueue": ENQUEUED, "wait": WAITED, "fetch": FETCHED} | (lines or {})

    @staticmethod
    def kind(argv):
        for word, kind in (
            ("export", "export"),
            ("shots", "shots"),
            ("--requeue", "requeue"),
            ("fleet-enqueue", "enqueue"),
            ("wait", "wait"),
            ("fetch", "fetch"),
            ("fleet-describe", "describe"),
        ):
            if word in argv:
                return kind
        return argv[0]

    def __call__(self, argv, env, on_line):
        kind = self.kind(argv)
        self.calls.append((kind, list(argv), dict(env)))
        if self.gate is not None:
            self.gate.wait(5)
        scene = argv[argv.index("--scene") + 1] if "--scene" in argv else None
        if kind == "shots" and self.manifest is not None:
            (self.data / scene).mkdir(exist_ok=True)
            (self.data / scene / "manifest.tsv").write_text(self.manifest, encoding="utf-8")
        if kind == "toy-prepare":
            (self.data / scene).mkdir(exist_ok=True)
            (self.data / scene / "toy.manifest.tsv").write_text(TOY_MANIFEST, encoding="utf-8")
        pass1 = "--job-type" in argv and argv[argv.index("--job-type") + 1] == "pass1"
        if kind == "fetch" and pass1 and not self.fail.get("fetch"):
            out = self.data / scene / "pass1"
            out.mkdir(exist_ok=True)
            for i in range(1, 4):
                (out / f"00{i}-1.json").write_text("{}", encoding="utf-8")
        for line in self.lines.get(kind, []):
            on_line(*line) if isinstance(line, tuple) else on_line(line)
        return self.fail.get(kind, 0)


TOY = R.JobType(
    name="toy",
    label="Toy",
    noun="items",
    prepare_label="Prepare",
    prepare=lambda s: [["toy-prepare", "--scene", s.scene]],
    defaults=R.TypeConfig("invented-model", "toy-v1", "open"),
    data_classes=("open",),
    manifest="toy.manifest.tsv",
    results="toy",
    ids=R.generic_ids,
)


def make(tmp_path, spawn=None, read_token=None, env=None, **kw):
    spawn = spawn or FakeSpawn(tmp_path)
    r = R.Runner(
        tmp_path,
        env=ENV if env is None else env,
        spawn=spawn,
        read_token=read_token or (lambda project: TOKEN),
        **kw,
    )
    return r, spawn


def run(r, scene="ch1-s002", type_name="pass1"):
    r.start(scene, "ch1", type_name)
    r.join(scene)
    return r.snapshot(scene, type_name)


def write_config(tmp_path, doc):
    (tmp_path / "review").mkdir(exist_ok=True)
    (tmp_path / "review" / "runner.json").write_text(json.dumps(doc), encoding="utf-8")


def log_of(tmp_path, scene="ch1-s002"):
    return (tmp_path / "review" / "runs" / f"{scene}.log").read_text(encoding="utf-8")


# --- steps ---


def test_the_steps_run_in_order_as_subprocesses_of_the_clis(tmp_path):
    r, sp = make(tmp_path)
    snap = run(r)
    assert [c[0] for c in sp.calls] == ["export", "shots", "enqueue", "wait", "fetch", "describe"]
    assert snap["state"] == "done"
    assert [(s["key"], s["status"]) for s in snap["steps"]] == [
        ("token", "ok"),
        ("prepare", "ok"),
        ("enqueue", "ok"),
        ("wait", "ok"),
        ("fetch", "ok"),
        ("describe", "ok"),
    ]
    assert [s["summary"] for s in snap["steps"]] == [
        "Secret Manager",
        "3 shots",
        "3 jobs · 3 uploaded · 0 already there",
        "3 done · 0 leased · 0 queued · 0 dead",
        "3 of 3 fetched",
        "",
    ]
    assert snap["fetched"] == "3 of 3 fetched" and snap["results"] == "ch1-s002/pass1/"
    assert (snap["model"], snap["prompt_version"]) == ("qwen3-vl:8b-instruct", "pass1-v2")


def test_the_pass1_commands(tmp_path):
    r, sp = make(tmp_path)
    run(r)
    argv = {kind: a for kind, a, _ in sp.calls}
    assert argv["export"] == [*R.uv("review", "fleet-review", "export", "--data", str(tmp_path))]
    assert argv["shots"][:5] == ["uv", "run", "--frozen", "--project", str(R.REPO / "segmenter")]
    assert argv["shots"][-8:] == [
        "fleet-segment", "shots", "--data", str(tmp_path), "--chapter", "ch1", "--scene", "ch1-s002",
    ]  # fmt: skip
    e = argv["enqueue"]
    assert e[e.index("--manifest") + 1] == str(tmp_path / "ch1-s002" / "manifest.tsv")
    assert e[e.index("--batch") + 1] == "ch1-s002-pass1" and e[-1] == "--via-broker"
    flags = ("--job-type", "--model", "--prompt-version", "--data-class")
    assert [e[e.index(f) + 1] for f in flags] == [
        "pass1", "qwen3-vl:8b-instruct", "pass1-v2", "footage",
    ]  # fmt: skip
    scope = [
        "--data",
        str(tmp_path),
        "--chapter",
        "ch1",
        "--scene",
        "ch1-s002",
        "--job-type",
        "pass1",
    ]
    assert argv["wait"][-10:] == ["fleet-results", "wait", *scope]
    assert argv["fetch"][-11:] == ["fleet-results", "fetch", "--via-broker", *scope]


def test_pass1_steps_end_with_describe_which_needs_no_token(tmp_path):
    scope = R.Scope(tmp_path, "ch1", "ch1-s002")
    steps = R.steps_for(R.PASS1, R.PASS1.defaults, scope)
    assert [s.key for s in steps][-1] == "describe" and steps[-1].needs_token is False
    cmd = steps[-1].commands[0]
    assert "fleet-describe" in cmd and cmd[cmd.index("--scene") + 1] == scope.scene
    assert cmd[cmd.index("--data") + 1] == str(tmp_path)
    assert "describe" not in [s.key for s in R.steps_for(TOY, TOY.defaults, scope)]


def test_describe_runs_after_fetch_without_the_admin_token(tmp_path):
    r, sp = make(tmp_path)
    snap = run(r)
    assert [c[0] for c in sp.calls][-2:] == ["fetch", "describe"] and snap["state"] == "done"
    assert "FLEET_ADMIN_TOKEN" not in sp.calls[-1][2]
    assert snap["steps"][-1]["key"] == "describe" and snap["steps"][-1]["status"] == "ok"


def test_describe_stopped_at_the_usage_limit_says_to_run_again(tmp_path):
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, fail={"describe": 3}))
    snap = run(r)
    msg = "Stopped at the Claude usage limit: run again later to resume."
    assert snap["state"] == "failed" and snap["message"] == msg
    assert snap["steps"][-1]["status"] == "failed" and snap["steps"][-1]["summary"] == msg


def test_describe_failing_some_pieces_is_an_ordinary_failure(tmp_path):
    spawn = FakeSpawn(tmp_path, fail={"describe": 1}, lines={"describe": [err("2 pieces failed")]})
    snap = run(make(tmp_path, spawn=spawn)[0])
    assert snap["state"] == "failed" and snap["message"] == "Describe: 2 pieces failed"


def test_a_failed_step_stops_the_run_and_the_rest_stay_pending(tmp_path):
    line = "fleet-enqueue: upload failed, no job registered: PUT file 2: HTTP 400"
    r, sp = make(
        tmp_path, spawn=FakeSpawn(tmp_path, fail={"enqueue": 1}, lines={"enqueue": [err(line)]})
    )
    snap = run(r)
    assert [c[0] for c in sp.calls] == ["export", "shots", "enqueue"]
    assert snap["state"] == "failed"
    assert [s["status"] for s in snap["steps"]] == [
        "ok",
        "ok",
        "failed",
        "pending",
        "pending",
        "pending",
    ]
    assert snap["message"] == f"Enqueued: {line}"
    assert line in log_of(tmp_path)


def test_a_failure_shows_the_stderr_reason_not_a_later_stdout_summary(tmp_path):
    reason = "fleet-enqueue: upload failed, no job registered: PUT file 2: HTTP 400"
    lines = {"enqueue": [err(reason), "fleet-enqueue: 0 uploaded, 0 already there"]}
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, fail={"enqueue": 1}, lines=lines))
    assert run(r)["message"] == f"Enqueued: {reason}"


def test_a_gcloud_failure_stops_before_any_command(tmp_path):
    def expired(project):
        raise TokenError(LOGIN)

    r, sp = make(tmp_path, read_token=expired)
    snap = run(r)
    assert sp.calls == []
    assert snap["state"] == "failed" and snap["message"] == LOGIN
    assert snap["steps"][0]["status"] == "failed"


SKIPPED = json.dumps(
    {
        "chapter": "ch1",
        "scenes": [],
        "skipped": [{"scene": "ch1-s002", "reason": "not confirmed in fleet-review"}],
        "runtime_s": 0.1,
    },
    indent=1,
)


def test_a_skipped_scene_fails_with_its_reason_even_beside_a_stale_manifest(tmp_path):
    (tmp_path / "ch1-s002").mkdir()
    (tmp_path / "ch1-s002" / "manifest.tsv").write_text(MANIFEST, encoding="utf-8")
    sp = FakeSpawn(tmp_path, manifest=None, lines={"shots": SKIPPED.splitlines()})
    r, _ = make(tmp_path, spawn=sp)
    snap = run(r)
    assert [c[0] for c in sp.calls] == ["export", "shots"]
    assert snap["state"] == "failed"
    assert snap["message"] == "Cut shots: ch1-s002 skipped: not confirmed in fleet-review"
    assert snap["steps"][1]["status"] == "failed"


def test_another_scene_skipped_does_not_fail_this_one(tmp_path):
    other = json.dumps({"skipped": [{"scene": "ch1-s009", "reason": "x"}]}, indent=1)
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, lines={"shots": other.splitlines()}))
    assert run(r)["state"] == "done"


def test_prepare_without_a_manifest_fails_clearly(tmp_path):
    sp = FakeSpawn(tmp_path, manifest=None)
    r, _ = make(tmp_path, spawn=sp)
    snap = run(r)
    assert [c[0] for c in sp.calls] == ["export", "shots"]
    assert snap["state"] == "failed" and "no manifest rows" in snap["message"]


def test_dead_jobs_fail_the_run_and_are_listed(tmp_path):
    fetched = ["ch1-s002: 2 done, 0 pending, 0 mismatched, 1 dead"]
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, lines={"wait": DEAD, "fetch": fetched}))
    snap = run(r)
    assert snap["dead"] == [{"job_id": "ch1-s002-pass1-abc", "attempts": 3}]
    assert snap["state"] == "failed"
    assert snap["message"] == "1 job(s) dead: requeue them, then press Run again"


def test_nothing_leased_for_five_minutes_hints_at_a_worker(tmp_path):
    now = [0.0]
    hints = []
    quiet = "progress: done=0 leased=0 queued=3 dead=0 cancelled=0 unknown=0"
    busy = "progress: done=0 leased=1 queued=2 dead=0 cancelled=0 unknown=0"

    def spawn(argv, env, on_line):
        kind = FakeSpawn.kind(argv)
        if kind == "shots":
            (tmp_path / "ch1-s002").mkdir(exist_ok=True)
            (tmp_path / "ch1-s002" / "manifest.tsv").write_text(MANIFEST, encoding="utf-8")
        if kind == "wait":
            for at, line in ((0.0, quiet), (301.0, quiet), (302.0, busy)):
                now[0] = at
                on_line(line)
                hints.append(r.snapshot("ch1-s002", "pass1")["hint"])
        return 0

    r = R.Runner(tmp_path, env=ENV, spawn=spawn, read_token=lambda p: TOKEN, clock=lambda: now[0])
    run(r)
    assert hints == [None, "Nothing leased for 5 min: is a footage worker running?", None]


# --- one run per scene ---


def test_one_run_per_scene_whatever_the_type(tmp_path):
    gate = threading.Event()
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, gate=gate), types={**R.TYPES, "toy": TOY})
    r.start("ch1-s002", "ch1", "pass1")
    with pytest.raises(R.AlreadyRunning):
        r.start("ch1-s002", "ch1", "pass1")
    with pytest.raises(R.AlreadyRunning):
        r.start("ch1-s002", "ch1", "toy")
    r.start("ch1-s003", "ch1", "pass1")  # another scene runs beside it
    gate.set()
    r.join("ch1-s002")
    r.join("ch1-s003")
    assert run(r)["state"] == "done"  # finished: Run again is allowed


BAD_SCENES = ["../x", "a/b", "a.b", "", "CH1", "Ch1-S002", "ch1-s1/..", "C:/x", "x" * 64, "con", "NUL",
              "aux", "prn", "com1", "COM9", "lpt1", "Lpt9", "ch1-s002.log"]  # fmt: skip


@pytest.mark.parametrize(
    "scene", ["d1-s006", "ch1-s007", "g2-scene-12", "x" * 63, "console", "com10"]
)
def test_the_project_scene_ids_are_accepted(tmp_path, scene):
    r, _ = make(tmp_path)
    assert r.snapshot(scene, "pass1")["state"] == "none"


@pytest.mark.parametrize("scene", BAD_SCENES)
def test_a_scene_that_could_leave_the_data_folder_is_refused_everywhere(tmp_path, scene):
    r, sp = make(tmp_path)
    with pytest.raises(ValueError, match="scene"):
        r.start(scene, "ch1", "pass1")
    with pytest.raises(ValueError, match="scene"):
        r.snapshot(scene, "pass1")
    with pytest.raises(ValueError, match="scene"):
        r.disk_state(scene, R.PASS1)
    with pytest.raises(ValueError, match="scene"):
        r.requeue(scene, "pass1", "ch1-s002-pass1-abc")
    assert sp.calls == []
    assert not (tmp_path / "review" / "runs").exists()


@pytest.mark.parametrize(
    "chapter", ["../x", "a/b", "a.b", "", "CH1", "con", "NUL", "com1", "x" * 64]
)
def test_a_chapter_that_is_not_a_chapter_id_is_refused(tmp_path, chapter):
    r, sp = make(tmp_path)
    with pytest.raises(ValueError, match="chapter"):
        r.start("ch1-s002", chapter, "pass1")
    assert sp.calls == []


@pytest.mark.parametrize(("chapter", "scene"), [("d1", "d1-s006"), ("ch1", "ch1-s007")])
def test_the_demo_and_the_game_chapters_are_accepted(tmp_path, chapter, scene):
    r, sp = make(tmp_path)
    r.start(scene, chapter, "pass1")
    r.join(scene)
    assert sp.calls and r.snapshot(scene, "pass1")["state"] in ("done", "failed")
    assert chapter in sp.calls[1][1]  # fleet-segment shots got it


# --- the token ---


def test_the_token_reaches_only_the_broker_steps(tmp_path):
    env = {**ENV, "FLEET_ADMIN_TOKEN": "inherited-old-token-0123456789abcdefgh", "PATH": "x"}
    r, sp = make(tmp_path, env=env)
    run(r)
    envs = {kind: e for kind, _, e in sp.calls}
    assert "FLEET_ADMIN_TOKEN" not in envs["export"] and "FLEET_ADMIN_TOKEN" not in envs["shots"]
    assert "FLEET_ADMIN_TOKEN" not in envs["describe"]
    assert all(envs[k]["FLEET_ADMIN_TOKEN"] == TOKEN for k in ("enqueue", "wait", "fetch"))
    assert all(e["FLEET_BROKER_URL"] == "https://broker.test" for e in envs.values())
    # live lines and UTF-8 from every child, token steps or not
    assert all(e["PYTHONUNBUFFERED"] == "1" and e["PYTHONUTF8"] == "1" for e in envs.values())


def test_a_child_that_prints_the_token_leaves_it_nowhere(tmp_path):
    """The planted marker: stdout, stderr, the run's files, the API's JSON and the run object (spec section 8)."""
    lines = {
        "wait": [f"debug {TOKEN}", err(f"fleet-results: boom {TOKEN}"), *WAITED],
        "enqueue": ENQUEUED,
    }
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, fail={"wait": 1}, lines=lines))
    snap = run(r)
    assert snap["state"] == "failed" and "[redacted]" in snap["message"]
    assert TOKEN not in json.dumps(snap)
    assert TOKEN not in repr(vars(r._runs["ch1-s002"]))
    log = log_of(tmp_path)
    assert "debug [redacted]" in log and TOKEN not in log
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert TOKEN not in path.read_text(encoding="utf-8", errors="replace")


def test_raw_output_goes_to_the_local_log_and_never_to_the_snapshot(tmp_path):
    odd = "an invented line the runner does not parse"
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, lines={"fetch": [odd, *FETCHED]}))
    snap = run(r)
    assert odd in log_of(tmp_path) and odd not in json.dumps(snap)
    assert all("tail" not in s for s in snap["steps"])


# --- runner.json ---


CLI_LINES = (
    R.REPO / "broker" / "tests" / "golden" / "runner-cli-lines.json"
)  # the broker tests assert the CLIs print exactly these lines (final review I2)


def test_the_parser_reads_the_lines_the_clis_print(tmp_path):
    golden = json.loads(CLI_LINES.read_text(encoding="utf-8"))
    scene = golden["scene"]
    ids = [f"{scene}-pass1-{n}" for n in range(1, 4)]

    def lines(step):
        out = []
        for line in golden[step]["stdout"]:
            for n, job_id in enumerate(ids, 1):
                line = line.replace(f"<job {n}>", job_id)
            out.append(line)
        return out

    r, _ = make(tmp_path)
    steps = [R.StepState(k, k) for k in ("enqueue", "wait", "fetch")]
    run = R.Run(scene, "pass1", "Pass 1", "m", "v", "footage", steps, tmp_path / "x.log")
    for step in steps:
        for line in lines(step.key):
            r._parse(run, step, line, False)
    want = golden["enqueue"]["parsed"]
    assert run.uploaded == (want["uploaded"], want["already"]) and run.added == want["added"]
    p = golden["wait"]["parsed"]["progress"]
    assert steps[1].summary == (
        f"{p['done']} done · {p['leased']} leased · {p['queued']} queued · {p['dead']} dead"
    )
    assert run.dead == [
        {"job_id": ids[d["job"] - 1], "attempts": d["attempts"]}
        for d in golden["wait"]["parsed"]["dead"]
    ]
    assert run.fetched_done == golden["fetch"]["parsed"]["done"]


def test_without_runner_json_the_defaults_and_the_env_url(tmp_path):
    cfg = R.load_config(tmp_path, ENV)
    assert cfg.broker_url == "https://broker.test" and cfg.gcp_project is None
    assert cfg.types["pass1"] == R.TypeConfig("qwen3-vl:8b-instruct", "pass1-v2", "footage")


def test_runner_json_overrides_the_defaults(tmp_path):
    write_config(
        tmp_path,
        {"gcp_project": "invented-project", "types": {"pass1": {"prompt_version": "pass1-v3"}}},
    )
    cfg = R.load_config(tmp_path, ENV)
    assert (cfg.broker_url, cfg.gcp_project) == ("https://broker.test", "invented-project")
    assert cfg.types["pass1"] == R.TypeConfig("qwen3-vl:8b-instruct", "pass1-v3", "footage")


def test_runner_json_cannot_choose_where_the_admin_token_goes(tmp_path):
    # final review M6: the file sits in the footage folder; the broker URL comes from FLEET_BROKER_URL only
    write_config(tmp_path, {"broker_url": "https://other.test"})
    with pytest.raises(R.ConfigError, match="broker_url is not read from it: set FLEET_BROKER_URL"):
        R.load_config(tmp_path, ENV)


@pytest.mark.parametrize("cls", ["open", "derived", "Footage"])
def test_pass1_is_footage_only_whatever_runner_json_says(tmp_path, cls):
    # final review I1: copyrighted footage goes only to the maintainer's backends; a type's data classes are
    # fixed in code and runner.json cannot widen them
    write_config(tmp_path, {"types": {"pass1": {"data_class": cls}}})
    with pytest.raises(R.ConfigError, match="types.pass1.data_class must be footage"):
        R.load_config(tmp_path, ENV)


def test_a_type_keeps_the_classes_its_code_allows(tmp_path):
    write_config(tmp_path, {"types": {"toy": {"data_class": "open"}}})
    cfg = R.load_config(tmp_path, ENV, {**R.TYPES, "toy": TOY})
    assert cfg.types["toy"].data_class == "open" and cfg.types["pass1"].data_class == "footage"
    write_config(tmp_path, {"types": {"toy": {"data_class": "footage"}}})
    with pytest.raises(R.ConfigError, match="types.toy.data_class must be open"):
        R.load_config(tmp_path, ENV, {**R.TYPES, "toy": TOY})


@pytest.mark.parametrize(
    ("doc", "word"),
    [
        ({"brokerurl": "https://x.test"}, "unknown key"),
        ({"types": {"pass9": {}}}, "unknown job type"),
        ({"types": {"pass1": {"prepare": "invented.exe"}}}, "unknown key"),
        ({"types": {"pass1": {"data_class": "derived"}}}, "data_class"),
        ({"types": {"pass1": {"model": "two words"}}}, "model"),
        ({"gcp_project": "Not A Project"}, "gcp_project"),
        ([], "JSON object"),
    ],
)
def test_a_bad_runner_json_is_a_clear_error(tmp_path, doc, word):
    write_config(tmp_path, doc)
    with pytest.raises(R.ConfigError, match=word):
        R.load_config(tmp_path, ENV)


def test_runner_json_that_is_not_json(tmp_path):
    (tmp_path / "review").mkdir()
    (tmp_path / "review" / "runner.json").write_text("{", encoding="utf-8")
    with pytest.raises(R.ConfigError, match="not valid JSON"):
        R.load_config(tmp_path, ENV)


def test_no_broker_url_is_a_clear_error(tmp_path):
    with pytest.raises(R.ConfigError, match="FLEET_BROKER_URL"):
        R.load_config(tmp_path, {})


def test_a_config_error_starts_nothing(tmp_path):
    write_config(tmp_path, {"oops": 1})
    r, sp = make(tmp_path)
    with pytest.raises(R.ConfigError):
        r.start("ch1-s002", "ch1", "pass1")
    assert sp.calls == [] and r.snapshot("ch1-s002", "pass1")["state"] == "none"


# --- a test-only job type ---


def test_a_test_only_type_runs_through_the_same_steps_with_no_type_specific_code(tmp_path):
    fetched = ["ch1-s002: 2 done, 0 pending, 0 mismatched"]
    sp = FakeSpawn(tmp_path, lines={"fetch": fetched})
    r, _ = make(tmp_path, spawn=sp, types={**R.TYPES, "toy": TOY})
    snap = run(r, type_name="toy")
    assert [c[0] for c in sp.calls] == ["toy-prepare", "enqueue", "wait", "fetch"]
    e = sp.calls[1][1]
    assert e[e.index("--manifest") + 1] == str(tmp_path / "ch1-s002" / "toy.manifest.tsv")
    flags = ("--job-type", "--batch", "--model", "--data-class")
    assert [e[e.index(f) + 1] for f in flags] == ["toy", "ch1-s002-toy", "invented-model", "open"]
    assert snap["label"] == "Toy" and snap["steps"][1]["summary"] == "2 items"
    assert snap["state"] == "done" and snap["fetched"] == "2 of 2 fetched"


# --- after a restart, and requeue ---


def test_the_disk_state_after_a_restart(tmp_path):
    r, _ = make(tmp_path)
    assert r.snapshot("ch1-s002", "pass1")["state"] == "none"
    folder = tmp_path / "ch1-s002"
    (folder / "pass1").mkdir(parents=True)
    (folder / "manifest.tsv").write_text(MANIFEST, encoding="utf-8")
    made = json.dumps({"model": "qwen3-vl:8b-instruct", "prompt_version": "pass1-v2"})
    for i in (1, 2):
        (folder / "pass1" / f"00{i}-1.json").write_text(made, encoding="utf-8")
    assert r.snapshot("ch1-s002", "pass1")["state"] == "none"  # one result is not home yet
    (folder / "pass1" / "003-1.json").write_text(made, encoding="utf-8")
    assert r.snapshot("ch1-s002", "pass1")["state"] == "done"


def test_results_from_another_model_or_prompt_version_are_not_done(tmp_path):
    # final review M7: after a prompt-version bump in runner.json the old results no longer count as done
    r, _ = make(tmp_path)
    folder = tmp_path / "ch1-s002"
    (folder / "pass1").mkdir(parents=True)
    (folder / "manifest.tsv").write_text(MANIFEST, encoding="utf-8")
    made = {"model": "qwen3-vl:8b-instruct", "prompt_version": "pass1-v2"}
    for i in (1, 2, 3):
        (folder / "pass1" / f"00{i}-1.json").write_text(json.dumps(made), encoding="utf-8")
    assert r.snapshot("ch1-s002", "pass1")["state"] == "done"
    no_url, _ = make(tmp_path, env={})  # the dots need no broker URL
    assert no_url.snapshot("ch1-s002", "pass1")["state"] == "done"
    write_config(tmp_path, {"types": {"pass1": {"prompt_version": "pass1-v3"}}})
    assert r.snapshot("ch1-s002", "pass1")["state"] == "none"
    write_config(tmp_path, {"types": {"pass1": {"model": "other-model"}}})
    assert r.snapshot("ch1-s002", "pass1")["state"] == "none"
    write_config(tmp_path, {})
    (folder / "pass1" / "002-1.json").write_text("not json", encoding="utf-8")
    assert r.snapshot("ch1-s002", "pass1")["state"] == "none"
    write_config(tmp_path, {"oops": 1})  # a broken runner.json: it cannot tell, so not done
    (folder / "pass1" / "002-1.json").write_text(json.dumps(made), encoding="utf-8")
    assert r.snapshot("ch1-s002", "pass1")["state"] == "none"


def test_after_a_restart_run_again_reruns_every_step(tmp_path):
    first, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, fail={"wait": 1}))
    assert run(first)["state"] == "failed"
    again, sp = make(tmp_path)  # a new process: nothing in memory
    assert again.snapshot("ch1-s002", "pass1")["state"] == "none"
    assert run(again)["state"] == "done"
    assert [c[0] for c in sp.calls] == ["export", "shots", "enqueue", "wait", "fetch", "describe"]


def test_requeue_runs_fleet_enqueue_requeue_for_a_dead_job_only(tmp_path):
    sp = FakeSpawn(tmp_path, lines={"wait": DEAD})
    r, _ = make(tmp_path, spawn=sp)
    run(r)
    with pytest.raises(LookupError):
        r.requeue("ch1-s002", "pass1", "some-other-id")
    r.requeue("ch1-s002", "pass1", "ch1-s002-pass1-abc")
    kind, argv, env = sp.calls[-1]
    assert kind == "requeue" and argv[-2:] == ["--requeue", "ch1-s002-pass1-abc"]
    assert env["FLEET_ADMIN_TOKEN"] == TOKEN
    snap = r.snapshot("ch1-s002", "pass1")
    assert snap["dead"] == [] and "press Run again" in snap["message"]
    sp.lines["wait"] = WAITED
    assert run(r)["state"] == "done"  # Run again: every step reruns; the requeued job is waited for
    assert [c[0] for c in sp.calls][-6:] == [
        "export",
        "shots",
        "enqueue",
        "wait",
        "fetch",
        "describe",
    ]


def test_a_failed_requeue_says_why_from_stderr_not_the_stdout_summary(tmp_path):
    no = "fleet-enqueue: requeue ch1-s002-pass1-abc: HTTP 409 (not dead)"
    summary = "fleet-enqueue: 0/1 requeued"  # the real CLI prints this last, on stdout
    sp = FakeSpawn(
        tmp_path, lines={"wait": DEAD, "requeue": [err(no), summary]}, fail={"requeue": 1}
    )
    r, _ = make(tmp_path, spawn=sp)
    run(r)
    with pytest.raises(R.RequeueFailed, match="not dead") as e:
        r.requeue("ch1-s002", "pass1", "ch1-s002-pass1-abc")
    assert "0/1" not in str(e.value)
    assert r.snapshot("ch1-s002", "pass1")["dead"] != []  # still dead: nothing was cleared


def test_requeue_waits_for_the_run_lock_before_it_changes_the_run(tmp_path):
    sp = FakeSpawn(tmp_path, lines={"wait": DEAD})
    r, _ = make(tmp_path, spawn=sp)
    run(r)
    state = r._runs["ch1-s002"]
    holding, release = threading.Event(), threading.Event()

    def hold():
        with state.lock:
            holding.set()
            release.wait(5)

    def spy(argv, env, on_line):  # another thread takes the run lock while the CLI "runs"
        threading.Thread(target=hold, daemon=True).start()
        assert holding.wait(5)
        return 0

    r.spawn = spy
    t = threading.Thread(target=r.requeue, args=("ch1-s002", "pass1", "ch1-s002-pass1-abc"))
    t.start()
    t.join(0.3)
    assert t.is_alive()  # blocked on the lock, not clearing the job under the other thread's feet
    assert [d["job_id"] for d in state.dead] == ["ch1-s002-pass1-abc"]
    release.set()
    t.join(5)
    assert not t.is_alive() and state.dead == []


def test_a_double_click_requeues_once_and_does_not_raise(tmp_path):
    sp = FakeSpawn(tmp_path, lines={"wait": DEAD})
    r, _ = make(tmp_path, spawn=sp)
    run(r)
    state = r._runs["ch1-s002"]
    calls = []
    real = r.spawn

    def spy(argv, env, on_line):
        calls.append(argv)
        if len(calls) == 1:  # the second click lands while the first call's CLI is running
            r.requeue("ch1-s002", "pass1", "ch1-s002-pass1-abc")
            with state.lock:
                state.message = "SENTINEL"
        return real(argv, env, on_line)

    r.spawn = spy
    r.requeue("ch1-s002", "pass1", "ch1-s002-pass1-abc")  # the first click: must not raise
    assert len(calls) == 2 and state.dead == []
    assert state.message == "SENTINEL"  # it did not clear and announce the same job a second time


def test_requeue_while_the_scene_is_running_again_is_refused(tmp_path):
    sp = FakeSpawn(tmp_path, lines={"wait": DEAD})
    r, _ = make(tmp_path, spawn=sp)
    run(r)
    sp.gate = threading.Event()
    r.start("ch1-s002", "ch1", "pass1")
    with pytest.raises(LookupError):
        r.requeue("ch1-s002", "pass1", "ch1-s002-pass1-abc")
    sp.gate.set()
    r.join("ch1-s002")


# --- parsing: anchored, stdout only, deduplicated; the log starts afresh ---


def test_a_dead_line_repeated_on_every_poll_is_listed_once(tmp_path):
    lines = {"wait": [*DEAD, *DEAD, DEAD[1]]}
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, lines=lines))
    assert run(r)["dead"] == [{"job_id": "ch1-s002-pass1-abc", "attempts": 3}]


def test_error_text_that_looks_like_a_dead_line_adds_nothing(tmp_path):
    lines = {
        "wait": [*WAITED, err("dead: ch1-s002-pass1-zzz attempts=1"), "note dead: x attempts=2"]
    }
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, lines=lines))
    snap = run(r)
    assert snap["dead"] == [] and snap["state"] == "done"


def test_another_scenes_fetch_line_is_not_this_scenes_count(tmp_path):
    lines = {"fetch": ["ch1-s009: 9 done, 0 pending, 0 mismatched", *FETCHED]}
    r, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, lines=lines))
    assert run(r)["fetched"] == "3 of 3 fetched"


def test_a_new_run_starts_a_new_log(tmp_path):
    first = FakeSpawn(tmp_path, lines={"fetch": ["first-run-only line", *FETCHED]})
    r, _ = make(tmp_path, spawn=first)
    run(r)
    assert "first-run-only line" in log_of(tmp_path)
    first.lines["fetch"] = ["second-run-only line", *FETCHED]
    run(r)
    log = log_of(tmp_path)
    assert "second-run-only line" in log and "first-run-only line" not in log


# --- the real spawn, against real children (only sys.executable runs) ---


def spawn_py(code, on_line, timeout=30):
    """R.spawn of a python -c child in a thread; returns (result_or_exception, finished)."""
    box = []

    def go():
        try:
            box.append(R.spawn([sys.executable, "-c", code], dict(R.os.environ), on_line))
        except Exception as e:  # noqa: BLE001
            box.append(e)

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(timeout)
    return (box[0] if box else None), not t.is_alive()


def test_spawn_drains_both_pipes_tags_stderr_and_returns_the_exit_code():
    code = (
        "import sys\n"
        "for i in range(1500):\n"
        "    sys.stdout.write(f'out {i} ' + 'x' * 60 + chr(10))\n"
        "    sys.stderr.write(f'err {i} ' + 'y' * 60 + chr(10))\n"
        "sys.stdout.flush(); sys.stderr.flush(); sys.exit(3)\n"
    )  # ~190 KiB per pipe: more than a pipe buffer, so a one-pipe reader would deadlock
    got = []
    result, finished = spawn_py(code, lambda line, err=False: got.append((line, err)))
    assert finished and result == 3
    outs = [line for line, e in got if not e]
    errs = [line for line, e in got if e]
    assert len(outs) == 1500 and len(errs) == 1500
    assert all(line.startswith("out ") for line in outs) and all(
        line.startswith("err ") for line in errs
    )
    assert not any(line.endswith("\r") for line, _ in got)


def test_spawn_of_a_program_that_does_not_exist_says_so_once_and_returns_127():
    got = []
    rc = R.spawn(
        ["no-such-program-invented"],
        dict(R.os.environ),
        lambda line, err=False: got.append((line, err)),
    )
    assert rc == 127 and len(got) == 1 and got[0][1] is True
    assert got[0][0].startswith("could not start")


def test_a_raising_on_line_cannot_hang_the_child_or_the_run():
    code = (
        "import sys\nfor i in range(4000):\n    print('line', i, 'x' * 60)\n"  # ~270 KiB on stdout
    )

    def boom(line, err=False):
        raise RuntimeError("invented parser bug")

    result, finished = spawn_py(code, boom, timeout=20)
    assert finished, "spawn hung: the pipe was not drained after on_line raised"
    assert isinstance(result, RuntimeError)


def test_a_reader_failure_ends_the_run_as_failed_not_running(tmp_path):
    def spawn(argv, env, on_line):
        return R.spawn(
            [sys.executable, "-c", "print('hello')"], dict(R.os.environ),
            lambda line, err=False: (_ for _ in ()).throw(RuntimeError("invented")),
        )  # fmt: skip

    r = R.Runner(tmp_path, env=ENV, spawn=spawn, read_token=lambda p: TOKEN)
    snap = run(r)
    assert snap["state"] == "failed" and "runner stopped" in snap["message"]
    r.start("ch1-s002", "ch1", "pass1")  # not locked "running" forever: Run again is allowed
    r.join("ch1-s002")


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
        ).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _kill_pid_tree(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, check=False)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def test_a_failing_line_handler_kills_the_childs_whole_tree():
    """A child (and its own child) that would run for minutes: spawn must not wait for them."""
    code = (
        "import os, subprocess, sys, time\n"
        "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        "print(os.getpid(), g.pid, flush=True)\n"
        "time.sleep(120)\n"
    )
    pids = []

    def on_line(line, err=False):
        pids.extend(int(x) for x in line.split())
        raise RuntimeError("invented handler failure")

    try:
        t0 = time.monotonic()
        result, finished = spawn_py(code, on_line, timeout=30)
        assert finished and isinstance(result, RuntimeError)
        assert time.monotonic() - t0 < 25 and len(pids) == 2
        deadline = time.monotonic() + 5
        while any(_alive(p) for p in pids) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not any(_alive(p) for p in pids)
    finally:  # nothing may be left running, even when an assertion above failed
        for p in pids:
            _kill_pid_tree(p)
