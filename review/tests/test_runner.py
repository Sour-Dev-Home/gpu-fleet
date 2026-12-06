"""The runner (ADR 0069, spec section 5): a job type's steps as subprocesses in order, a failure stops the rest,
one run per scene, the admin token only in the broker steps' environment, runner.json read with defaults and
refused when it names anything else. A fake spawn records the commands; nothing runs."""

import json
import threading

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
    assert [c[0] for c in sp.calls] == ["export", "shots", "enqueue", "wait", "fetch"]
    assert snap["state"] == "done"
    assert [(s["key"], s["status"]) for s in snap["steps"]] == [
        ("token", "ok"),
        ("prepare", "ok"),
        ("enqueue", "ok"),
        ("wait", "ok"),
        ("fetch", "ok"),
    ]
    assert [s["summary"] for s in snap["steps"]] == [
        "Secret Manager",
        "3 shots",
        "3 jobs · 3 uploaded · 0 already there",
        "3 done · 0 leased · 0 queued · 0 dead",
        "3 of 3 fetched",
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


def test_a_failed_step_stops_the_run_and_the_rest_stay_pending(tmp_path):
    line = "fleet-enqueue: upload failed, no job registered: PUT file 2: HTTP 400"
    r, sp = make(
        tmp_path, spawn=FakeSpawn(tmp_path, fail={"enqueue": 1}, lines={"enqueue": [err(line)]})
    )
    snap = run(r)
    assert [c[0] for c in sp.calls] == ["export", "shots", "enqueue"]
    assert snap["state"] == "failed"
    assert [s["status"] for s in snap["steps"]] == ["ok", "ok", "failed", "pending", "pending"]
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


@pytest.mark.parametrize("scene", ["../x", "a/b", "", "CH1", "x" * 64])
def test_a_scene_that_could_leave_the_data_folder_is_refused(tmp_path, scene):
    r, sp = make(tmp_path)
    with pytest.raises(ValueError, match="scene"):
        r.start(scene, "ch1", "pass1")
    assert sp.calls == []


# --- the token ---


def test_the_token_reaches_only_the_broker_steps(tmp_path):
    env = {**ENV, "FLEET_ADMIN_TOKEN": "inherited-old-token-0123456789abcdefgh", "PATH": "x"}
    r, sp = make(tmp_path, env=env)
    run(r)
    envs = {kind: e for kind, _, e in sp.calls}
    assert "FLEET_ADMIN_TOKEN" not in envs["export"] and "FLEET_ADMIN_TOKEN" not in envs["shots"]
    assert all(envs[k]["FLEET_ADMIN_TOKEN"] == TOKEN for k in ("enqueue", "wait", "fetch"))
    assert all(e["FLEET_BROKER_URL"] == "https://broker.test" for e in envs.values())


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


def test_without_runner_json_the_defaults_and_the_env_url(tmp_path):
    cfg = R.load_config(tmp_path, ENV)
    assert cfg.broker_url == "https://broker.test" and cfg.gcp_project is None
    assert cfg.types["pass1"] == R.TypeConfig("qwen3-vl:8b-instruct", "pass1-v2", "footage")


def test_runner_json_overrides_the_defaults(tmp_path):
    write_config(
        tmp_path,
        {
            "broker_url": "https://other.test",
            "gcp_project": "invented-project",
            "types": {"pass1": {"prompt_version": "pass1-v3"}},
        },
    )
    cfg = R.load_config(tmp_path, ENV)
    assert (cfg.broker_url, cfg.gcp_project) == ("https://other.test", "invented-project")
    assert cfg.types["pass1"] == R.TypeConfig("qwen3-vl:8b-instruct", "pass1-v3", "footage")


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
    for i in (1, 2):
        (folder / "pass1" / f"00{i}-1.json").write_text("{}", encoding="utf-8")
    assert r.snapshot("ch1-s002", "pass1")["state"] == "none"  # one result is not home yet
    (folder / "pass1" / "003-1.json").write_text("{}", encoding="utf-8")
    assert r.snapshot("ch1-s002", "pass1")["state"] == "done"


def test_after_a_restart_run_again_reruns_every_step(tmp_path):
    first, _ = make(tmp_path, spawn=FakeSpawn(tmp_path, fail={"wait": 1}))
    assert run(first)["state"] == "failed"
    again, sp = make(tmp_path)  # a new process: nothing in memory
    assert again.snapshot("ch1-s002", "pass1")["state"] == "none"
    assert run(again)["state"] == "done"
    assert [c[0] for c in sp.calls] == ["export", "shots", "enqueue", "wait", "fetch"]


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
    assert [c[0] for c in sp.calls][-5:] == ["export", "shots", "enqueue", "wait", "fetch"]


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


def test_requeue_mutates_run_state_under_the_run_lock(tmp_path):
    sp = FakeSpawn(tmp_path, lines={"wait": DEAD})
    r, _ = make(tmp_path, spawn=sp)
    run(r)
    held = []
    real_spawn = r.spawn

    def spy(argv, env, on_line):
        rc = real_spawn(argv, env, on_line)
        held.append(r._runs["ch1-s002"].lock.locked())  # the spawn itself runs outside the lock
        return rc

    r.spawn = spy
    r.requeue("ch1-s002", "pass1", "ch1-s002-pass1-abc")
    assert held == [False]
    lock = r._runs["ch1-s002"].lock
    lock.acquire()
    done = threading.Event()
    other = threading.Thread(
        target=lambda: (r.snapshot("ch1-s002", "pass1"), done.set()), daemon=True
    )
    other.start()
    assert not done.wait(0.2)  # snapshot waits for the run lock: readers and writers share it
    lock.release()
    assert done.wait(2)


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
