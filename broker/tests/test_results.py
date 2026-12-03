"""fleet-results fetch (ADR 0052): results home with the caller's own credentials; pending is not an
error; a result that doesn't belong to its job is never written."""

import io
import json
import tomllib
from pathlib import Path

import botocore.exceptions
import pytest
from botocore.exceptions import ClientError
from fleet_broker import results
from fleet_broker.enqueue import manifest_jobs
from fleet_broker.manifest import parse_manifest, write_job_record
from fleet_broker.results import main

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "segmenter" / "tests" / "golden" / "manifest.tsv"
MODEL, VERSION = "qwen3-vl:8b-instruct", "pass1-v2"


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
    monkeypatch.setattr(results, "_s3_client", lambda: client)
    return main(["fetch", "--data", str(data), "--chapter", "ch1", "--bucket", "b", *extra], env={})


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
    client = FakeS3()
    fetch(monkeypatch, data, client)
    assert key(newer) in client.gets and key(jobs[0]) not in client.gets


def test_a_403_names_the_allow_list_and_exits_1(monkeypatch, data, capsys):
    assert fetch(monkeypatch, data, FakeS3(fail=error(403, "AccessDenied"))) == 1
    err = capsys.readouterr().err
    assert "403" in err and "allow list" in err and err.count("\n") == 1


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
def test_an_expired_aws_login_session_is_one_sentence_and_exit_2(monkeypatch, data, capsys, make):
    # what botocore's `aws login` and SSO providers raise when the session has run out
    assert fetch(monkeypatch, data, FakeS3(fail=make())) == 2
    err = capsys.readouterr().err
    assert "aws login" in err and err.count("\n") == 1


@pytest.mark.parametrize("code", ["InvalidAccessKeyId", "SignatureDoesNotMatch", "ExpiredToken"])
def test_a_403_for_bad_credentials_says_log_in_not_allow_list(monkeypatch, data, capsys, code):
    assert fetch(monkeypatch, data, FakeS3(fail=error(403, code))) == 2
    err = capsys.readouterr().err
    assert "aws login" in err and "allow list" not in err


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
def test_usage_problems_exit_2(monkeypatch, data, capsys, args, env, word):
    monkeypatch.setattr(results, "_s3_client", lambda: pytest.fail("no S3 call expected"))
    assert main(["fetch", "--data", str(data), *args], env=env) == 2
    assert word in capsys.readouterr().err


def test_the_bucket_falls_back_to_the_inputs_bucket(monkeypatch, data):
    seen = []

    class Client(FakeS3):
        def get_object(self, Bucket, Key):
            seen.append(Bucket)
            return super().get_object(Bucket, Key)

    monkeypatch.setattr(results, "_s3_client", lambda: Client())
    main(["fetch", "--data", str(data), "--chapter", "ch1"], env={"FLEET_INPUTS_BUCKET": "in"})
    assert set(seen) == {"in"}


def test_the_console_script_is_installed():
    doc = tomllib.loads((ROOT / "broker" / "pyproject.toml").read_text(encoding="utf-8"))
    assert doc["project"]["scripts"]["fleet-results"] == "fleet_broker.results:main"
