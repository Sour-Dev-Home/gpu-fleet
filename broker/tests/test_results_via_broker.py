"""fleet-results fetch --via-broker and fleet-results wait (ADR 0069): job states and signed GET URLs from the
broker's admin route, never the caller's S3 reads; pending comes from the job's state, not from a 403."""

import http.client
import json
import ssl
from pathlib import Path

import pytest
from fake_broker import BROKER, FakeBroker, Resp
from fleet_broker import enqueue, results, s3, transfer
from fleet_broker.enqueue import manifest_jobs
from fleet_broker.manifest import parse_manifest, write_job_record
from fleet_broker.results import main
from test_jobtypes import toy_scene
from test_results import GOLDEN, MODEL, VERSION, FakeS3, body, key
from tokens import ADMIN

ENV = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": BROKER}
# The lines fleet-review's runner parses; review/tests/test_runner.py reads the same file (final review I2).
CLI_LINES = json.loads(
    (Path(__file__).parent / "golden" / "runner-cli-lines.json").read_text(encoding="utf-8")
)


def golden_lines(step: str, job_ids: list[str]) -> list[str]:
    """The golden stdout of `step`, with <job N> as the Nth record entry's job id."""
    out = []
    for line in CLI_LINES[step]["stdout"]:
        for n, job_id in enumerate(job_ids, 1):
            line = line.replace(f"<job {n}>", job_id)
        out.append(line)
    return out


def scene(root: Path, name: str = "ch1-s007") -> Path:
    d = root / name
    d.mkdir()
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    _, entries = manifest_jobs(
        parse_manifest(d / "manifest.tsv"), name, MODEL, VERSION, data_class="footage", batch=name
    )
    write_job_record(d / "pass1-jobs.json", name, entries)
    return d


@pytest.fixture
def data(tmp_path) -> Path:
    scene(tmp_path)
    return tmp_path


def entries(data: Path, name: str = "ch1-s007") -> list[dict]:
    return json.loads((data / name / "pass1-jobs.json").read_text(encoding="utf-8"))["jobs"]


@pytest.fixture
def broker(monkeypatch, data) -> FakeBroker:
    b = FakeBroker()
    for e in entries(data):
        b.jobs[e["job_id"]] = {
            "state": "queued",
            "attempts": 0,
            "data_class": "footage",
            "result_key": e["result_key"],
        }
    monkeypatch.setattr(enqueue, "_open", b.open)
    monkeypatch.setattr(enqueue, "_sleep", b.sleeps.append)

    def nap(seconds: float) -> None:
        b.sleeps.append(seconds)
        assert len(b.sleeps) < 200, "wait polls for ever"  # a deleted timeout fails, never hangs

    monkeypatch.setattr(results, "_sleep", nap)
    monkeypatch.setattr(results, "_s3_client", lambda: pytest.fail("no AWS client in broker mode"))
    return b


def fetch(data: Path, *extra) -> int:
    argv = ["fetch", "--data", str(data), "--chapter", "ch1", "--via-broker", *extra]
    return main(argv, env=ENV)


def wait(data: Path, *extra) -> int:
    argv = ["wait", "--data", str(data), "--chapter", "ch1", "--scene", "ch1-s007", *extra]
    return main(argv, env=ENV)


# --- fetch --via-broker ---


def test_pending_comes_from_the_job_state_and_no_object_is_asked_for(data, broker, capsys):
    broker.missing_status = 403  # what S3 would answer without ListBucket
    assert fetch(data) == 0
    assert "ch1-s007: 0 done, 3 pending, 0 mismatched" in capsys.readouterr().out
    assert [e for e in broker.log if e[0] == "get"] == []
    assert [e for e in broker.log if e[0] == "states"] == [("states", 3, True)]


def test_done_pending_and_mismatched_download_only_the_done_jobs(data, broker, capsys):
    e1, _, e3 = entries(data)
    broker.finish(e1["job_id"], body(e1))
    broker.finish(e3["job_id"], body(e3, input_sha256="0" * 64))
    assert fetch(data) == 1
    assert "ch1-s007: 1 done, 1 pending, 1 mismatched" in capsys.readouterr().out
    assert [e[1] for e in broker.log if e[0] == "get"] == [key(e1), key(e3)]
    assert (data / "ch1-s007" / "pass1" / "001-1.json").read_bytes() == body(e1)


def test_a_done_job_whose_object_is_refused_is_an_error_not_pending(data, broker, capsys):
    e1 = entries(data)[0]
    broker.jobs[e1["job_id"]]["state"] = "done"  # done, but no object stored
    broker.missing_status = 403
    assert fetch(data) == 1
    assert "GET a result: HTTP 403" in capsys.readouterr().err


def test_dead_jobs_are_counted_apart_from_pending(data, broker, capsys):
    broker.jobs[entries(data)[1]["job_id"]]["state"] = "dead"
    assert fetch(data) == 0
    assert "ch1-s007: 0 done, 2 pending, 0 mismatched, 1 dead" in capsys.readouterr().out


def test_a_refused_token_is_one_sentence(data, broker, capsys):
    broker.broker_status = 401
    assert fetch(data) == 1
    err = capsys.readouterr().err
    assert "refused the admin token" in err and ADMIN not in err


def test_via_broker_and_bucket_are_exclusive(data, broker):
    assert fetch(data, "--bucket", "b") == 2
    assert broker.log == []


def test_a_missing_token_is_exit_2(data, broker, capsys):
    argv = ["fetch", "--data", str(data), "--chapter", "ch1", "--via-broker"]
    assert main(argv, env={"FLEET_BROKER_URL": BROKER}) == 2
    assert "FLEET_ADMIN_TOKEN" in capsys.readouterr().err


def test_scene_limits_fetch_to_one_folder(data, broker, capsys):
    scene(data, "ch1-s008")
    assert fetch(data, "--scene", "ch1-s007") == 0
    out = capsys.readouterr().out
    assert "ch1-s007:" in out and "ch1-s008" not in out


def test_the_scene_line_is_exact(data, broker, capfd):
    e1 = entries(data)[0]
    broker.finish(e1["job_id"], body(e1))
    assert fetch(data, "--scene", "ch1-s007") == 0
    assert CLI_LINES["scene"] == "ch1-s007"
    assert capfd.readouterr().out.splitlines() == golden_lines("fetch", [])


def test_states_are_asked_for_in_chunks_of_100_in_order(broker):
    ids = [f"j{i}" for i in range(150)]
    for j in ids:
        broker.jobs[j] = {
            "state": "queued",
            "attempts": 0,
            "data_class": "footage",
            "result_key": "r",
        }
    got = transfer.job_states(BROKER, ADMIN, ids, sign=False)
    assert [g["job_id"] for g in got] == ids
    assert [e for e in broker.log if e[0] == "states"] == [
        ("states", 100, False),
        ("states", 50, False),
    ]


def test_broker_from_env_is_the_shared_admin_check(monkeypatch):
    seen = []
    real = enqueue.admin_env
    monkeypatch.setattr(enqueue, "admin_env", lambda env: seen.append(env) or real(env))
    assert transfer.broker_from_env(ENV) == (BROKER, ADMIN, False)
    assert seen == [ENV]
    with pytest.raises(ValueError, match="missing FLEET_ADMIN_TOKEN"):
        transfer.broker_from_env({"FLEET_BROKER_URL": BROKER})


def test_dead_is_asked_of_the_source_for_each_missing_result(monkeypatch, data):
    asked = []
    monkeypatch.setattr(
        results.S3Source, "dead", lambda self, e: asked.append(e["job_id"]) or False
    )

    c = results.fetch_scene(FakeS3(), "b", data / "ch1-s007")
    assert c.pending == 3 and c.dead == 0
    assert asked == [e["job_id"] for e in entries(data)]
    assert results.S3Source(None, "b").dead({"job_id": "x"}) is False


# --- downloads that outlive their URLs ---


@pytest.fixture
def slow_get(monkeypatch, broker, data):
    """Each GET takes 350 virtual seconds on a URL that lives s3.GET_SECONDS (600): the third starts at 700."""
    monkeypatch.setattr(transfer, "_clock", broker.clock)
    broker.get_seconds = 350
    for e in entries(data):
        broker.finish(e["job_id"], body(e))
    return broker


def test_download_urls_that_would_expire_are_asked_for_again(data, slow_get, capsys):
    assert fetch(data) == 0
    assert "ch1-s007: 3 done, 0 pending, 0 mismatched" in capsys.readouterr().out
    assert [e for e in slow_get.log if e[0] == "states"] == [
        ("states", 3, True),
        ("states", 1, True),
    ]


def test_the_download_resign_threshold_is_under_the_url_lifetime():
    assert transfer.RESIGN_GET_AFTER == s3.GET_SECONDS - 60 == 540
    assert transfer.RESIGN_AFTER == s3.PUT_SECONDS - 60 == 240


def test_an_expired_download_url_is_an_error_that_names_no_url(monkeypatch, data, slow_get, capsys):
    monkeypatch.setattr(
        transfer, "RESIGN_GET_AFTER", 10_000
    )  # never re-signed: the third GET is refused
    assert fetch(data) == 1
    err = capsys.readouterr().err
    assert "GET a result: HTTP 403" in err and "s3.test" not in err and "Signature" not in err


# --- wait ---


def test_wait_polls_until_every_job_is_done_or_dead(data, broker, capsys):
    e1, e2, e3 = (e["job_id"] for e in entries(data))
    broker.jobs[e2]["attempts"] = 3
    broker.script = [{}, {e1: "done", e2: "leased"}, {e2: "dead", e3: "done"}]
    assert wait(data) == 0
    out = capsys.readouterr().out
    assert out.count("progress: ") == 3
    assert "progress: done=2 leased=0 queued=0 dead=1 cancelled=0 unknown=0" in out
    assert f"dead: {e2} attempts=3" in out
    assert broker.sleeps == [15.0, 15.0]
    assert {e[2] for e in broker.log if e[0] == "states"} == {False}  # never signs while waiting


def test_wait_lines_are_exact_and_exit_0_when_only_dead_jobs_remain(data, broker, capfd):
    e1, e2, e3 = (e["job_id"] for e in entries(data))
    broker.jobs[e1]["state"] = "done"
    broker.jobs[e2]["state"] = "dead"
    broker.jobs[e2]["attempts"] = 4
    broker.jobs[e3]["state"] = "dead"
    assert wait(data) == 0
    assert capfd.readouterr().out.splitlines() == golden_lines("wait", [e1, e2, e3])


def test_wait_gives_up_after_max_minutes(data, broker, capsys):
    assert wait(data, "--max-minutes", "0") == 1
    assert "still waiting" in capsys.readouterr().err
    assert broker.sleeps == []


@pytest.mark.parametrize(
    "args, word",
    [
        (["--every", "0"], "--every"),
        (["--every", "-3"], "--every"),
        (["--every", "nan"], "--every"),
        (["--every", "inf"], "--every"),
        (["--max-minutes", "-1"], "--max-minutes"),
        (["--max-minutes", "nan"], "--max-minutes"),
        (["--max-minutes", "inf"], "--max-minutes"),
    ],
)
def test_wait_refuses_a_bad_interval_or_limit(data, broker, capsys, args, word):
    assert wait(data, *args) == 2
    assert word in capsys.readouterr().err
    assert broker.log == []


def test_wait_exits_1_when_a_job_was_cancelled(data, broker, capsys):
    e1, e2, e3 = (e["job_id"] for e in entries(data))
    broker.jobs[e1]["state"] = "done"
    broker.jobs[e2]["state"] = "done"
    broker.jobs[e3]["state"] = "cancelled"
    assert wait(data) == 1
    captured = capsys.readouterr()
    assert "progress: done=2 leased=0 queued=0 dead=0 cancelled=1 unknown=0" in captured.out
    # final review M4: the same batch gives the same job id, which stays cancelled; only a new batch works
    advice = (
        "fleet-results: 1 job(s) cancelled: a cancelled job keeps its id, so enqueuing the same batch again "
        "changes nothing; enqueue the scene by hand with a new --batch (such as ch1-s007-pass1-2), then wait "
        "and fetch again"
    )
    assert captured.err.splitlines() == [advice]


def test_wait_retries_a_busy_broker_then_says_so(data, broker, capsys):
    broker.broker_status = 503
    assert wait(data) == 1
    assert "HTTP 503" in capsys.readouterr().err
    assert len(broker.sleeps) == enqueue.MAX_ATTEMPTS - 1


def test_wait_unknown_jobs_are_exit_1(data, broker, capsys):
    broker.jobs.clear()
    assert wait(data) == 1
    assert capsys.readouterr().err.splitlines() == [
        "fleet-results: 3 job(s) unknown to the broker: enqueue the scene again"
    ]


def test_wait_needs_a_scene(data, broker):
    assert main(["wait", "--data", str(data), "--chapter", "ch1"], env=ENV) == 2


def test_wait_never_prints_the_token(data, broker, capsys):
    broker.broker_status = 401
    assert wait(data) == 1
    out, err = capsys.readouterr()
    assert ADMIN not in out + err


# --- a test-only job type, end to end ---


def test_a_test_only_type_runs_through_enqueue_wait_and_fetch(monkeypatch, tmp_path, capsys):
    d = toy_scene(tmp_path)
    b = FakeBroker()
    monkeypatch.setattr(enqueue, "_open", b.open)
    monkeypatch.setattr(results, "_sleep", b.sleeps.append)
    args = [
        "--manifest", str(d / "toy.manifest.tsv"), "--job-type", "toy", "--model", MODEL,
        "--prompt-version", "toy-v1", "--data-class", "open", "--batch", "ch1-s007-toy",
        "--via-broker",
    ]  # fmt: skip
    assert enqueue.main(args, env=ENV) == 0
    for e in json.loads((d / "toy-jobs.json").read_text(encoding="utf-8"))["jobs"]:
        doc = {"input_sha256": e["input_sha256"], "model": MODEL, "prompt_version": "toy-v1"}
        b.finish(e["job_id"], json.dumps(doc).encode())
    common = [
        "--data",
        str(tmp_path),
        "--chapter",
        "ch1",
        "--scene",
        "ch1-s007",
        "--job-type",
        "toy",
    ]
    assert main(["wait", *common], env=ENV) == 0
    assert main(["fetch", "--via-broker", *common], env=ENV) == 0
    assert sorted(p.name for p in (d / "toy").iterdir()) == ["a.json", "b-2.json"]
    assert not (d / "pass1").exists() and not (d / "pass1-jobs.json").exists()
    assert "ch1-s007: 2 done, 0 pending, 0 mismatched" in capsys.readouterr().out


# --- derived results never come through the broker (ADR 0043) ---


def test_derived_results_are_reported_per_scene_and_the_rest_of_the_chapter_is_fetched(
    data, broker, capsys
):
    scene(data, "ch1-s008")
    for e in entries(data, "ch1-s008"):
        broker.jobs[e["job_id"]] = {
            "state": "queued",
            "attempts": 0,
            "data_class": "footage",
            "result_key": e["result_key"],
        }
    e1, e2, e3 = entries(data)
    rec = data / "ch1-s007" / "pass1-jobs.json"
    changed = [{**e3, "data_class": "derived"} if e is e3 else e for e in (e1, e2, e3)]
    write_job_record(rec, "ch1-s007", changed)
    broker.jobs[e3["job_id"]]["data_class"] = "derived"
    for e in (e1, e2, e3):
        broker.finish(e["job_id"], body(e))
    for e in entries(data, "ch1-s008"):
        broker.finish(e["job_id"], body(e))
    assert fetch(data) == 1
    captured = capsys.readouterr()
    assert "ch1-s007: 2 done, 0 pending, 0 mismatched" in captured.out
    assert "ch1-s008: 3 done, 0 pending, 0 mismatched" in captured.out
    assert "1 derived result(s) stay on the broker side (ADR 0043)" in captured.err
    assert "ADR 0043" not in captured.out
    assert not [g for g in broker.log if g[0] == "get" and "derived" in g[1]]
    assert [g[1] for g in broker.log if g[0] == "states"] == [2, 3]  # derived is never asked for
    assert not (data / "ch1-s007" / "pass1" / "003-1.json").exists()


def test_the_fake_signs_what_the_real_route_signs(monkeypatch):
    from fleet_broker import app

    assert tuple(app.SIGNABLE) == ("open", "footage") == tuple(s3.SIGNABLE)
    b = FakeBroker()
    monkeypatch.setattr(enqueue, "_open", b.open)
    for j, klass in (("d", "derived"), ("o", "open")):
        b.jobs[j] = {"state": "done", "attempts": 1, "data_class": klass, "result_key": "r"}
    got = transfer.job_states(BROKER, ADMIN, ["d", "o"], sign=True)
    assert "url" not in got[0] and "url" in got[1]


# --- results already on disk are not signed again ---


def test_a_rerun_asks_for_no_url_when_every_result_is_on_disk(data, broker, capsys):
    for e in entries(data):
        broker.finish(e["job_id"], body(e))
    assert fetch(data) == 0
    assert fetch(data) == 0
    assert "ch1-s007: 3 done, 0 pending, 0 mismatched" in capsys.readouterr().out
    assert [g for g in broker.log if g[0] == "states"] == [("states", 3, True)]
    assert len([g for g in broker.log if g[0] == "get"]) == 3


def test_only_the_missing_results_are_signed(data, broker):
    e1, e2, e3 = entries(data)
    for e in (e1, e2, e3):
        broker.finish(e["job_id"], body(e))
    (data / "ch1-s007" / "pass1").mkdir()
    (data / "ch1-s007" / "pass1" / "001-1.json").write_bytes(body(e1))
    assert fetch(data) == 0
    assert [g for g in broker.log if g[0] == "states"] == [("states", 2, True)]


# --- URLs signed long before the first download ---


def test_every_url_is_judged_by_when_its_own_chunk_was_signed(monkeypatch, broker):
    """150 done jobs are 2 states requests of 100 and 50, each taking 100 virtual seconds; each GET takes 5. The
    first chunk's URLs are 200 s old when the first download starts, and the 80th GET of it starts at 600."""
    monkeypatch.setattr(transfer, "_clock", broker.clock)
    broker.states_seconds, broker.get_seconds = 100, 5
    ids = [f"j{i:03d}" for i in range(150)]
    for j in ids:
        broker.jobs[j] = {"state": "queued", "attempts": 0, "data_class": "open", "result_key": j}
        broker.finish(j, b"{}")
    src = results.BrokerSource(BROKER, ADMIN, False)
    src.load(ids)
    for j in ids:
        assert src.get({"job_id": j}, "unused") == b"{}"


# --- download() never puts the signed URL in a message ---


@pytest.mark.parametrize(
    "make",
    [
        lambda url: ssl.SSLError(f"EOF occurred {url}"),
        lambda url: ValueError(f"unknown url type: {url}"),
        lambda url: http.client.InvalidURL(f"bad {url}"),
        lambda url: ConnectionResetError(f"reset {url}"),
    ],
    ids=["ssl", "value", "invalid-url", "reset"],
)
def test_a_failed_download_is_a_sentence_without_the_url_or_a_traceback(
    monkeypatch, data, broker, capsys, make
):
    e1 = entries(data)[0]
    broker.finish(e1["job_id"], body(e1))
    real = broker.open

    def open_(req, timeout):
        if req.full_url.startswith("https://s3.test/"):
            raise make(req.full_url)
        return real(req, timeout)

    monkeypatch.setattr(enqueue, "_open", open_)
    assert fetch(data) == 1
    err = capsys.readouterr().err
    assert "GET a result" in err
    assert "s3.test" not in err and "Traceback" not in err and "cannot read or write" not in err


def test_a_body_cut_short_is_a_transfer_error_not_a_mismatch(monkeypatch, data, broker, capsys):
    e1 = entries(data)[0]
    broker.finish(e1["job_id"], body(e1))
    real = broker.open

    def open_(req, timeout):
        if req.full_url.startswith("https://s3.test/"):
            r = Resp(200, body(e1)[:20])
            r.headers["Content-Length"] = str(len(body(e1)))
            return r
        return real(req, timeout)

    monkeypatch.setattr(enqueue, "_open", open_)
    assert fetch(data) == 1
    captured = capsys.readouterr()
    assert "cut short" in captured.err and "mismatched" not in captured.err
    assert not (data / "ch1-s007" / "pass1" / "001-1.json").exists()


def test_a_slow_ask_never_makes_the_download_ask_again_for_ever(monkeypatch, broker):
    """The ask takes 550 s: its URLs look older than 540 s at the first download. That download is never
    checked (n == 0), or the source would ask, wait 550 s and ask again without end."""
    monkeypatch.setattr(transfer, "_clock", broker.clock)
    broker.states_seconds = 550
    broker.jobs["j"] = {"state": "queued", "attempts": 0, "data_class": "open", "result_key": "j"}
    broker.finish("j", b"{}")
    real = transfer.job_states
    calls = []

    def counted(*a, **k):
        calls.append(1)
        assert len(calls) < 10, "asking again for ever"
        return real(*a, **k)

    monkeypatch.setattr(transfer, "job_states", counted)
    src = results.BrokerSource(BROKER, ADMIN, False)
    src.load(["j"])
    assert src.get({"job_id": "j"}, "unused") == b"{}"
    assert len(calls) == 1


def _raising_open(monkeypatch, broker, make):
    real = broker.open

    def open_(req, timeout):
        if req.full_url.startswith("https://s3.test/"):
            raise make(req.full_url)
        return real(req, timeout)

    monkeypatch.setattr(enqueue, "_open", open_)


def test_an_incomplete_read_is_cut_short(monkeypatch, data, broker, capsys):
    e1 = entries(data)[0]
    broker.finish(e1["job_id"], body(e1))
    _raising_open(monkeypatch, broker, lambda url: http.client.IncompleteRead(b"{", 50))
    assert fetch(data) == 1
    err = capsys.readouterr().err
    assert "GET a result: the answer was cut short" in err and "Traceback" not in err


def test_an_invalid_url_is_malformed_not_not_http(monkeypatch, data, broker, capsys):
    e1 = entries(data)[0]
    broker.finish(e1["job_id"], body(e1))
    _raising_open(monkeypatch, broker, lambda url: http.client.InvalidURL(f"bad {url}"))
    assert fetch(data) == 1
    err = capsys.readouterr().err
    assert "the signed URL was malformed" in err and "not HTTP" not in err and "s3.test" not in err


def test_the_first_download_uses_the_newest_urls(monkeypatch, broker):
    """350 jobs are 4 chunks, 200 virtual seconds each. The first download is not age-checked, so it must not
    use the first-signed URLs: 800 s old, past the 600 they live."""
    monkeypatch.setattr(transfer, "_clock", broker.clock)
    broker.states_seconds = 200
    ids = [f"j{i:03d}" for i in range(350)]
    for j in ids:
        broker.jobs[j] = {"state": "queued", "attempts": 0, "data_class": "open", "result_key": j}
        broker.finish(j, b"{}")
    src = results.BrokerSource(BROKER, ADMIN, False)
    src.load(ids)
    for j in ids:
        assert src.get({"job_id": j}, "unused") == b"{}"
