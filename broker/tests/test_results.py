"""fleet-results fetch (ADR 0052): results home with the caller's own credentials; pending is not an
error; a result that doesn't belong to its job is never written."""

import io
import json
import os
import sys
import tomllib
from pathlib import Path

import botocore.exceptions
import pytest
from botocore.exceptions import ClientError
from fake_broker import BROKER, FakeBroker
from fleet_broker import enqueue, results
from fleet_broker.enqueue import manifest_jobs
from fleet_broker.manifest import parse_manifest, write_job_record
from fleet_broker.results import main
from tokens import ADMIN

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "segmenter" / "tests" / "golden" / "manifest.tsv"
MODEL, VERSION = "qwen3-vl:8b-instruct", "pass1-v2"
VIA = "s3"  # set per test by the `via` fixture


def pytest_generate_tests(metafunc):
    """Every fetch test runs with the caller's AWS login and --via-broker (ADR 0069), except those marked
    s3_only: they test the AWS login itself, or S3's own answers."""
    if "via" in metafunc.fixturenames:
        s3_only = metafunc.definition.get_closest_marker("s3_only") is not None
        metafunc.parametrize("via", ["s3"] if s3_only else ["s3", "broker"], indirect=True)


@pytest.fixture(autouse=True)
def via(request, monkeypatch):
    monkeypatch.setitem(globals(), "VIA", request.param)
    return request.param


def broker_for(data: Path, client: "FakeS3") -> FakeBroker:
    """The broker's view of the same objects: a job is done when its result object exists."""
    b = FakeBroker()
    b.objects = client.objects
    b.on_get = client.gets.append
    for rec in data.glob("*/pass1-jobs.json"):
        for e in json.loads(rec.read_text(encoding="utf-8"))["jobs"]:
            stored = f"results/{e['data_class']}/{e['result_key']}" in client.objects
            b.jobs[e["job_id"]] = {
                "state": "done" if stored else "queued",
                "attempts": 1,
                "data_class": e["data_class"],
                "result_key": e["result_key"],
            }
    return b


def error(status: int, code: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "GetObject"
    )


class FakeS3:
    def __init__(self, objects=None, fail=None):
        self.objects, self.fail, self.gets = dict(objects or {}), fail, []

    def get_object(self, Bucket, Key):
        self.gets.append(Key)
        if self.fail is not None:
            raise self.fail
        if Key not in self.objects:
            raise error(404, "NoSuchKey")
        return {"Body": io.BytesIO(self.objects[Key])}


@pytest.fixture
def data(tmp_path) -> Path:
    """ch1-s007 with the golden manifest and a record from --manifest (clips are not needed to fetch)."""
    d = tmp_path / "ch1-s007"
    d.mkdir()
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    _, entries = manifest_jobs(
        parse_manifest(d / "manifest.tsv"),
        "ch1-s007",
        MODEL,
        VERSION,
        data_class="footage",
        batch="b",
    )
    write_job_record(d / "pass1-jobs.json", "ch1-s007", entries)
    return tmp_path


def entries(data: Path) -> list[dict]:
    return json.loads((data / "ch1-s007" / "pass1-jobs.json").read_text(encoding="utf-8"))["jobs"]


def key(entry: dict) -> str:
    return f"results/footage/{entry['result_key']}"


def body(entry: dict, **over) -> bytes:
    doc = {
        "prompt_version": entry["prompt_version"],
        "model": entry["model"],
        "input_sha256": entry["input_sha256"],
        "observation": {"invented": True},
        **over,
    }
    return (json.dumps(doc, sort_keys=True) + "\n").encode()


def fetch(monkeypatch, data, client, *extra):
    if VIA == "broker":
        monkeypatch.setattr(enqueue, "_open", broker_for(data, client).open)
        monkeypatch.setattr(
            results, "_s3_client", lambda: pytest.fail("an S3 client in broker mode")
        )
        env = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": BROKER}
        argv = ["fetch", "--data", str(data), "--chapter", "ch1", "--via-broker", *extra]
        return main(argv, env=env)
    monkeypatch.setattr(results, "_s3_client", lambda: client)
    return main(["fetch", "--data", str(data), "--chapter", "ch1", "--bucket", "b", *extra], env={})


@pytest.mark.s3_only
def test_done_pending_and_mismatched_per_scene(monkeypatch, data, capsys):
    e1, e2, e3 = entries(data)
    client = FakeS3({key(e1): body(e1), key(e3): body(e3, input_sha256="0" * 64)})
    assert fetch(monkeypatch, data, client) == 1
    out = capsys.readouterr()
    assert "ch1-s007: 1 done, 1 pending, 1 mismatched" in out.out
    assert "002-2.json: input_sha256 differs" in out.err
    folder = data / "ch1-s007" / "pass1"
    assert (folder / "001-1.json").read_bytes() == body(e1)
    assert not (folder / "002-1.json").exists() and not (folder / "002-2.json").exists()
    assert client.gets == [key(e1), key(e2), key(e3)]


def test_only_pending_is_exit_0(monkeypatch, data, capsys):
    assert fetch(monkeypatch, data, FakeS3()) == 0
    assert "0 done, 3 pending, 0 mismatched" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("make", "problem"),
    [
        (lambda e: body(e, prompt_version="pass1-v1"), "prompt_version differs"),
        (lambda e: b"not json", "not JSON"),
        (lambda e: b"[1]", "not a JSON object"),
    ],
)
def test_a_result_that_is_not_this_jobs_is_not_written(monkeypatch, data, capsys, make, problem):
    e1 = entries(data)[0]
    assert fetch(monkeypatch, data, FakeS3({key(e1): make(e1)})) == 1
    assert problem in capsys.readouterr().err
    assert not (data / "ch1-s007" / "pass1" / "001-1.json").exists()


def test_a_rerun_downloads_only_what_is_missing(monkeypatch, data):
    e1, e2, _ = entries(data)
    fetch(monkeypatch, data, FakeS3({key(e1): body(e1)}))
    client = FakeS3({key(e1): body(e1), key(e2): body(e2)})
    fetch(monkeypatch, data, client)
    assert key(e1) not in client.gets and key(e2) in client.gets


def test_a_local_result_of_another_job_is_removed(monkeypatch, data):
    e1 = entries(data)[0]
    stale = data / "ch1-s007" / "pass1" / "001-1.json"
    stale.parent.mkdir()
    stale.write_bytes(body(e1, prompt_version="pass1-v1"))
    fetch(monkeypatch, data, FakeS3())
    assert not stale.exists()


def put(data: Path, name: str, raw: bytes, scene: str = "ch1-s007") -> Path:
    path = data / scene / "pass1" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return path


def test_a_local_result_of_an_old_clip_is_removed_when_its_row_has_no_entry(
    monkeypatch, data, capsys
):
    """Final review #1: a recut clip (new sha) not enqueued yet; the old clip's result must not count."""
    jobs = entries(data)
    old = {**jobs[0], "input_sha256": "1" * 64}
    old["result_key"] = results.addressing.result_key(old["input_sha256"], MODEL, VERSION)
    write_job_record(data / "ch1-s007" / "pass1-jobs.json", "ch1-s007", [old, *jobs[1:]])
    stale = put(data, "001-1.json", body(old))
    fetch(monkeypatch, data, FakeS3())
    assert not stale.exists()
    assert "0 done, 2 pending, 0 mismatched, 1 not enqueued" in capsys.readouterr().out


def test_a_local_result_is_removed_when_the_record_key_is_wrong(monkeypatch, data):
    jobs = entries(data)
    stale = put(data, "001-1.json", body(jobs[0]))
    jobs[0]["result_key"] = "e" * 64
    write_job_record(data / "ch1-s007" / "pass1-jobs.json", "ch1-s007", jobs)
    fetch(monkeypatch, data, FakeS3())
    assert not stale.exists()


def test_result_files_no_row_names_are_removed_and_nothing_else(monkeypatch, data):
    e1 = entries(data)[0]
    orphan = put(data, "009-1.json", body(e1))
    kept = [put(data, n, b"x") for n in ("notes.txt", "009-1.json.bak", "9-1.json", "009-x.json")]
    outside = data / "ch1-s007" / "009-1.json"
    outside.write_bytes(b"x")
    fetch(monkeypatch, data, FakeS3({key(e1): body(e1)}))
    assert not orphan.exists()
    assert all(p.exists() for p in kept) and outside.exists()
    assert (data / "ch1-s007" / "pass1" / "001-1.json").exists()


def _link(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))  # no privilege needed


def test_a_pass1_link_is_not_followed(monkeypatch, data, capsys):
    elsewhere = data / "elsewhere"
    elsewhere.mkdir()
    victim = elsewhere / "009-1.json"
    victim.write_bytes(b"x")
    _link(data / "ch1-s007" / "pass1", elsewhere)
    e1 = entries(data)[0]
    client = FakeS3({key(e1): body(e1)})
    assert fetch(monkeypatch, data, client) == 1
    assert victim.exists() and not (elsewhere / "001-1.json").exists()
    assert client.gets == []
    out = capsys.readouterr()
    assert "ch1-s007: not fetched" in out.out and "link" in out.err
    assert str(data) not in out.err


def test_a_result_name_that_is_a_link_is_never_trusted(monkeypatch, data, capsys):
    e1 = entries(data)[0]
    elsewhere = data / "elsewhere"
    elsewhere.mkdir()
    (data / "ch1-s007" / "pass1").mkdir()
    _link(data / "ch1-s007" / "pass1" / "001-1.json", elsewhere)
    assert fetch(monkeypatch, data, FakeS3({key(e1): body(e1)})) == 1
    assert elsewhere.is_dir()
    assert "001-1.json is not a plain file" in capsys.readouterr().err


def test_an_orphan_result_name_that_is_a_link_is_reported_not_removed(monkeypatch, data, capsys):
    elsewhere = data / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_bytes(b"x")
    (data / "ch1-s007" / "pass1").mkdir()
    link = data / "ch1-s007" / "pass1" / "009-1.json"
    _link(link, elsewhere)
    assert fetch(monkeypatch, data, FakeS3()) == 1
    assert os.path.lexists(link) and (elsewhere / "keep.txt").exists()
    assert "009-1.json is not a plain file" in capsys.readouterr().err


def test_a_local_result_of_another_model_is_downloaded_again(monkeypatch, data):
    """Final review #2: a model comparison keeps the prompt version; the old model's file isn't done."""
    e1 = entries(data)[0]
    local = put(data, "001-1.json", body(e1, model="invented-model:1b"))
    client = FakeS3({key(e1): body(e1)})
    fetch(monkeypatch, data, client)
    assert key(e1) in client.gets
    assert local.read_bytes() == body(e1)


def test_a_local_result_of_another_model_is_removed_while_the_new_one_is_pending(
    monkeypatch, data, capsys
):
    e1 = entries(data)[0]
    local = put(data, "001-1.json", body(e1, model="invented-model:1b"))
    fetch(monkeypatch, data, FakeS3())
    assert not local.exists()
    assert "0 done, 3 pending" in capsys.readouterr().out


def test_a_downloaded_result_of_another_model_is_mismatched(monkeypatch, data, capsys):
    e1 = entries(data)[0]
    assert fetch(monkeypatch, data, FakeS3({key(e1): body(e1, model="invented-model:1b")})) == 1
    assert "001-1.json: model differs" in capsys.readouterr().err


def test_a_scene_with_a_manifest_but_no_record_is_reported_not_enqueued(monkeypatch, data, capsys):
    """Final review #3: a recut scene (record deleted) is a line, not silence; it is pending, exit 0."""
    other = data / "ch1-s008"
    other.mkdir()
    (other / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    stale = put(data, "001-1.json", b"{}", scene="ch1-s008")
    assert fetch(monkeypatch, data, FakeS3()) == 0
    out = capsys.readouterr().out
    assert "ch1-s008: not enqueued" in out and "ch1-s007: 0 done, 3 pending" in out
    assert not stale.exists()


def test_a_hand_cut_scene_that_was_never_enqueued_is_skipped_by_name(monkeypatch, data, capsys):
    """A drill scene with a hand-cut manifest (old header) and no record must not stop the chapter,
    and its files are left alone."""
    hand = data / "ch1-s006"
    hand.mkdir()
    (hand / "manifest.tsv").write_text("shot\tstart\tlength\n001\t1.000\t2.000\n", encoding="utf-8")
    kept = put(data, "001-1.json", b"{}", scene="ch1-s006")
    assert fetch(monkeypatch, data, FakeS3()) == 0
    out = capsys.readouterr()
    assert "ch1-s006: skipped (not a fleet-segment manifest)" in out.out
    assert "ch1-s007: 0 done, 3 pending" in out.out
    assert kept.read_bytes() == b"{}"


def test_an_enqueued_scene_with_a_broken_manifest_names_the_scene(monkeypatch, data, capsys):
    (data / "ch1-s007" / "manifest.tsv").write_text("shot\tstart\n", encoding="utf-8")
    assert fetch(monkeypatch, data, FakeS3()) == 2
    assert "fleet-results: ch1-s007: " in capsys.readouterr().err


@pytest.mark.parametrize(
    ("patch", "file", "kind"),
    [
        ("parse_manifest", "manifest.tsv", "its manifest"),
        ("read_job_record", "pass1-jobs.json", "its job record"),
    ],
)
def test_a_file_error_names_the_file_kind(monkeypatch, data, capsys, patch, file, kind):
    def broken(*_a, **_k):
        raise PermissionError(13, "invented", str(data / "ch1-s007" / file))

    monkeypatch.setattr(results, patch, broken)
    assert fetch(monkeypatch, data, FakeS3()) == 2
    err = capsys.readouterr().err
    assert f"ch1-s007: cannot read or write {kind}" in err and str(data) not in err


def test_a_tampered_record_key_is_mismatched_and_not_fetched(monkeypatch, data, capsys):
    jobs = entries(data)
    jobs[0]["result_key"] = "e" * 64
    write_job_record(data / "ch1-s007" / "pass1-jobs.json", "ch1-s007", jobs)
    client = FakeS3()
    assert fetch(monkeypatch, data, client) == 1
    assert f"results/footage/{'e' * 64}" not in client.gets
    assert "001-1.json: the job record's result key is not this job's" in capsys.readouterr().err


def test_entries_of_old_clips_are_ignored(monkeypatch, data, capsys):
    jobs = entries(data)
    jobs[0]["input_sha256"] = "1" * 64  # a clip from before a recut
    write_job_record(data / "ch1-s007" / "pass1-jobs.json", "ch1-s007", jobs)
    fetch(monkeypatch, data, FakeS3())
    assert "0 done, 2 pending, 0 mismatched, 1 not enqueued" in capsys.readouterr().out


def test_the_last_entry_for_a_row_wins(monkeypatch, data):
    jobs = entries(data)
    newer = {**jobs[0], "prompt_version": "pass1-v3", "job_id": "c-x"}
    newer["result_key"] = results.addressing.result_key(newer["input_sha256"], MODEL, "pass1-v3")
    write_job_record(data / "ch1-s007" / "pass1-jobs.json", "ch1-s007", [*jobs, newer])
    # Both stored (both jobs done in --via-broker): reading the superseded one would show in client.gets.
    client = FakeS3({key(newer): body(newer), key(jobs[0]): body(jobs[0])})
    fetch(monkeypatch, data, client)
    assert key(newer) in client.gets and key(jobs[0]) not in client.gets


@pytest.mark.s3_only
def test_a_403_names_the_allow_list_and_exits_1(monkeypatch, data, capsys):
    assert fetch(monkeypatch, data, FakeS3(fail=error(403, "AccessDenied"))) == 1
    err = capsys.readouterr().err
    assert "403" in err and "allow list" in err and err.count("\n") == 1


@pytest.mark.s3_only
def test_an_expired_session_is_exit_2(monkeypatch, data, capsys):
    assert fetch(monkeypatch, data, FakeS3(fail=error(400, "ExpiredToken"))) == 2
    assert "aws login" in capsys.readouterr().err


@pytest.mark.parametrize(
    "make",
    [
        lambda: botocore.exceptions.LoginRefreshRequired(),
        lambda: botocore.exceptions.LoginTokenLoadError(error_msg="invented"),
        lambda: botocore.exceptions.SSOTokenLoadError(error_msg="invented"),
    ],
)
@pytest.mark.s3_only
def test_an_expired_aws_login_session_is_one_sentence_and_exit_2(monkeypatch, data, capsys, make):
    # what botocore's `aws login` and SSO providers raise when the session has run out
    assert fetch(monkeypatch, data, FakeS3(fail=make())) == 2
    err = capsys.readouterr().err
    assert "aws login" in err and err.count("\n") == 1


@pytest.mark.parametrize("code", ["InvalidAccessKeyId", "SignatureDoesNotMatch", "ExpiredToken"])
@pytest.mark.s3_only
def test_a_403_for_bad_credentials_says_log_in_not_allow_list(monkeypatch, data, capsys, code):
    assert fetch(monkeypatch, data, FakeS3(fail=error(403, code))) == 2
    err = capsys.readouterr().err
    assert "aws login" in err and "allow list" not in err


@pytest.mark.s3_only
def test_an_unknown_profile_is_one_sentence_and_exit_2(monkeypatch, data, capsys):
    def client():
        raise botocore.exceptions.ProfileNotFound(profile="invented-profile")

    monkeypatch.setattr(results, "_s3_client", client)
    code = main(["fetch", "--data", str(data), "--chapter", "ch1", "--bucket", "b"], env={})
    err = capsys.readouterr().err
    assert code == 2 and "aws login" in err and err.count("\n") == 1
    assert "invented-profile" not in err


def test_a_result_over_the_size_cap_is_not_written(monkeypatch, data, capsys):
    e1 = entries(data)[0]
    monkeypatch.setattr(results, "DEFAULT_MAX_RESULT_BYTES", len(body(e1)) - 1)
    assert fetch(monkeypatch, data, FakeS3({key(e1): body(e1)})) == 1
    assert "001-1.json: the result is over the size cap" in capsys.readouterr().err
    assert not (data / "ch1-s007" / "pass1" / "001-1.json").exists()


def test_a_file_that_cannot_be_written_is_one_sentence_and_exit_2(monkeypatch, data, capsys):
    e1 = entries(data)[0]
    (data / "ch1-s007" / "pass1").write_bytes(b"")  # a file where the results folder goes
    assert fetch(monkeypatch, data, FakeS3({key(e1): body(e1)})) == 2
    err = capsys.readouterr().err
    assert "ch1-s007" in err and err.count("\n") == 1
    assert str(data) not in err


@pytest.mark.s3_only
def test_no_aws_credentials_is_one_sentence_and_exit_2(monkeypatch, data, capsys):
    # the real boto3 client: conftest points the config files at nothing; no instance metadata either
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    for name in (
        "AWS_CONTAINER_CREDENTIALS_FULL_URI",
        "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
        "AWS_WEB_IDENTITY_TOKEN_FILE",
        "AWS_ROLE_ARN",
    ):
        monkeypatch.delenv(name, raising=False)
    code = main(["fetch", "--data", str(data), "--chapter", "ch1", "--bucket", "b"], env={})
    err = capsys.readouterr().err
    assert code == 2 and "aws login" in err and err.count("\n") == 1


@pytest.mark.parametrize(
    ("args", "env", "word"),
    [
        (["--chapter", "one", "--bucket", "b"], {}, "chapter"),
        (["--chapter", "ch1"], {}, "bucket"),
        (["--chapter", "ch2", "--bucket", "b"], {}, "fleet-enqueue --manifest"),
    ],
)
@pytest.mark.s3_only
def test_usage_problems_exit_2(monkeypatch, data, capsys, args, env, word):
    monkeypatch.setattr(results, "_s3_client", lambda: pytest.fail("no S3 call expected"))
    assert main(["fetch", "--data", str(data), *args], env=env) == 2
    assert word in capsys.readouterr().err


@pytest.mark.s3_only
def test_the_bucket_falls_back_to_the_inputs_bucket(monkeypatch, data):
    seen = []

    class Client(FakeS3):
        def get_object(self, Bucket, Key):
            seen.append(Bucket)
            return super().get_object(Bucket, Key)

    monkeypatch.setattr(results, "_s3_client", lambda: Client())
    main(["fetch", "--data", str(data), "--chapter", "ch1"], env={"FLEET_INPUTS_BUCKET": "in"})
    assert set(seen) == {"in"}


@pytest.mark.s3_only
def test_the_console_script_is_installed():
    doc = tomllib.loads((ROOT / "broker" / "pyproject.toml").read_text(encoding="utf-8"))
    assert doc["project"]["scripts"]["fleet-results"] == "fleet_broker.results:main"
