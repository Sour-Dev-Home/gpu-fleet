"""fleet-results fetch --via-broker and fleet-results wait (ADR 0069): job states and signed GET URLs from the
broker's admin route, never the caller's S3 reads; pending comes from the job's state, not from a 403."""

import json
from pathlib import Path

import pytest
from fake_broker import BROKER, FakeBroker
from fleet_broker import enqueue, results, s3, transfer
from fleet_broker.enqueue import manifest_jobs
from fleet_broker.manifest import parse_manifest, write_job_record
from fleet_broker.results import main
from test_jobtypes import toy_scene
from test_results import GOLDEN, MODEL, VERSION, FakeS3, body, key
from tokens import ADMIN

ENV = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": BROKER}


def scene(root: Path, name: str = "ch1-s007") -> Path:
    d = root / name
    d.mkdir()
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    _, entries = manifest_jobs(
        parse_manifest(d / "manifest.tsv"), name, MODEL, VERSION, data_class="footage", batch="b"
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
    monkeypatch.setattr(results, "_sleep", b.sleeps.append)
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


def test_the_scene_line_is_exact_and_flushed(data, broker, capfd):
    e1 = entries(data)[0]
    broker.finish(e1["job_id"], body(e1))
    assert fetch(data, "--scene", "ch1-s007") == 0
    assert capfd.readouterr().out.splitlines() == ["ch1-s007: 1 done, 2 pending, 0 mismatched"]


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


def test_wait_lines_are_exact_flushed_and_exit_0_when_only_dead_jobs_remain(data, broker, capfd):
    e1, e2, e3 = (e["job_id"] for e in entries(data))
    broker.jobs[e1]["state"] = "done"
    broker.jobs[e2]["state"] = "dead"
    broker.jobs[e2]["attempts"] = 4
    broker.jobs[e3]["state"] = "dead"
    assert wait(data) == 0
    assert capfd.readouterr().out.splitlines() == [
        "progress: done=1 leased=0 queued=0 dead=2 cancelled=0 unknown=0",
        f"dead: {e2} attempts=4",
        f"dead: {e3} attempts=0",
    ]


def test_wait_gives_up_after_max_minutes(data, broker, capsys):
    assert wait(data, "--max-minutes", "0") == 1
    assert "still waiting" in capsys.readouterr().err


def test_wait_retries_a_busy_broker_then_says_so(data, broker, capsys):
    broker.broker_status = 503
    assert wait(data) == 1
    assert "HTTP 503" in capsys.readouterr().err
    assert len(broker.sleeps) == enqueue.MAX_ATTEMPTS - 1


def test_wait_unknown_jobs_are_exit_1(data, broker, capsys):
    broker.jobs.clear()
    assert wait(data) == 1
    assert "enqueue the scene again" in capsys.readouterr().err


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
