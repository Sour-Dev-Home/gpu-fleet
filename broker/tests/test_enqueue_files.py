"""fleet-enqueue --files (phase 9b, Q158, ADR 0039): real inputs, in order, uploaded under the input key,
with job ids from the content hash and never from the file name."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from fleet_broker import enqueue, s3
from fleet_broker.app import create_app
from fleet_broker.enqueue import main
from test_enqueue_transport import _FakeS3, _setup
from tokens import ADMIN, WORKER

ALL = {"footage", "derived", "open"}
CLIPS = {"Secret Title - Final Boss.mp4": b"clip-zero", "scene7_shot2.mp4": b"clip-one"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def clips(tmp_path):
    paths = []
    for name, data in CLIPS.items():
        (tmp_path / name).write_bytes(data)
        paths.append(str(tmp_path / name))
    return paths


def argv(paths, *extra, data_class="footage"):
    return [
        "--files", *paths,
        "--model", "qwen3-vl:8b", "--prompt-version", "pass1-v1",
        "--data-class", data_class, "--upload-inputs", "b", *extra,
    ]  # fmt: skip


class Reading(_FakeS3):
    def put_object(self, Bucket, Key, Body, **kw):
        super().put_object(Bucket, Key, Body.read())  # a file handle: log its bytes, not its repr


def run(monkeypatch, args):
    log = []
    fake = Reading(log)
    env = _setup(monkeypatch, fake)
    return main(args, env=env), log, fake.posted


def test_each_file_is_a_job_in_order_with_its_position_as_shot(monkeypatch, clips):
    code, _, posted = run(monkeypatch, argv(clips, "--batch", "ch1-cut3", "--scene", "ch1-s007"))
    assert code == 0
    assert [j["shot"] for j in posted] == [0, 1]
    assert [j["input_sha256"] for j in posted] == [sha(d) for d in CLIPS.values()]
    assert posted[0] == {
        "job_id": f"ch1-cut3-{sha(b'clip-zero')[:16]}",
        "input_sha256": sha(b"clip-zero"),
        "model": "qwen3-vl:8b",
        "prompt_version": "pass1-v1",
        "data_class": "footage",
        "shot": 0,
        "batch": "ch1-cut3",
        "scene": "ch1-s007",
    }


def test_the_order_given_is_the_shot_order(monkeypatch, clips):
    _, _, posted = run(monkeypatch, argv(clips[::-1], "--batch", "b"))
    assert [(j["shot"], j["input_sha256"]) for j in posted] == [
        (0, sha(b"clip-one")),
        (1, sha(b"clip-zero")),
    ]


def test_no_file_name_reaches_a_job_id_or_the_request(monkeypatch, clips):
    code, log, posted = run(monkeypatch, argv(clips, "--batch", "b"))
    assert code == 0
    wire = json.dumps(posted).lower()
    for stem in ("secret", "title", "final", "boss", "scene7", "shot2", "mp4"):
        assert stem not in wire
    for job in posted:
        assert job["job_id"] == f"b-{job['input_sha256'][:16]}"
    assert not any("secret" in str(entry).lower() for entry in log)  # nor the S3 keys


def test_without_a_batch_or_scene_those_fields_are_absent(monkeypatch, clips):
    _, _, posted = run(monkeypatch, argv(clips))
    assert all("batch" not in j and "scene" not in j for j in posted)
    assert posted[0]["job_id"] == f"file-{sha(b'clip-zero')[:16]}"


def test_files_are_uploaded_under_the_input_key_before_any_job_is_posted(
    monkeypatch, clips, tmp_path
):
    log = []
    env = _setup(monkeypatch, Reading(log))
    assert main(argv(clips), env=env) == 0
    puts = [e for e in log if e[0] == "put"]
    assert puts == [
        ("put", s3.input_key("footage", sha(b"clip-zero")), b"clip-zero"),
        ("put", s3.input_key("footage", sha(b"clip-one")), b"clip-one"),
    ]
    kinds = [e[0] for e in log]
    assert kinds.index("post") > max(i for i, k in enumerate(kinds) if k == "put")


def test_an_existing_object_is_not_uploaded_again(monkeypatch, clips, capsys):
    log = []
    fake = _FakeS3(log, existing={s3.input_key("footage", sha(b"clip-zero"))})
    env = _setup(monkeypatch, fake)
    assert main(argv(clips), env=env) == 0
    assert [e[1] for e in log if e[0] == "put"] == [s3.input_key("footage", sha(b"clip-one"))]
    assert "1/2 files uploaded" in capsys.readouterr().out


def test_a_failed_upload_registers_no_job(monkeypatch, clips, capsys):
    log = []
    env = _setup(monkeypatch, Reading(log, fail_on=s3.input_key("footage", sha(b"clip-one"))))
    assert main(argv(clips), env=env) == 1
    assert ("post",) not in log
    assert "PUT file 1" in capsys.readouterr().err


def test_the_cap_is_200_mb():
    assert enqueue.MAX_FOOTAGE_BYTES == 200 * 1024 * 1024


def test_a_footage_file_over_the_cap_is_refused_and_nothing_is_uploaded(monkeypatch, clips, capsys):
    monkeypatch.setattr(
        enqueue, "MAX_FOOTAGE_BYTES", len(b"clip-zero")
    )  # clip-one is 8 bytes: fits
    code, log, posted = run(monkeypatch, argv(clips[::-1]))
    assert code == 0 and len(posted) == 2  # exactly at the cap is fine
    monkeypatch.setattr(enqueue, "MAX_FOOTAGE_BYTES", len(b"clip-zero") - 1)
    code, log, posted = run(monkeypatch, argv(clips[::-1]))
    assert code == 2 and posted == []
    assert not [e for e in log if e[0] in ("put", "post")]
    err = capsys.readouterr().err
    assert "item 1 is over" in err and "cut-clip" in err


@pytest.mark.parametrize("data_class", ["derived", "open"])
def test_the_cap_is_for_footage_only(monkeypatch, clips, data_class):
    monkeypatch.setattr(enqueue, "MAX_FOOTAGE_BYTES", 1)
    code, _, posted = run(monkeypatch, argv(clips, data_class=data_class))
    assert code == 0 and len(posted) == 2


def test_a_missing_file_refuses_the_whole_run(monkeypatch, clips, tmp_path, capsys):
    code, log, posted = run(monkeypatch, argv([clips[0], str(tmp_path / "nope.mp4")]))
    assert code == 2 and posted == []
    assert not [e for e in log if e[0] in ("put", "post")]
    assert "item 1 is not a file" in capsys.readouterr().err


@pytest.mark.parametrize("scene", ["Ch1", "ch1 s7", "-x", "s" * 64, "Chapter 1: The Gate"])
def test_a_bad_scene_is_refused_before_anything_happens(monkeypatch, clips, scene):
    code, log, posted = run(monkeypatch, argv(clips, f"--scene={scene}"))
    assert code == 2 and log == [] and posted == []


def test_scene_needs_files_mode(monkeypatch):
    sent = []
    monkeypatch.setattr(enqueue, "post_job", lambda *a: sent.append(a) or 201)
    code = main(
        ["--demo", "1", "--data-class", "open", "--scene", "ch1-s007"],
        env={"FLEET_ADMIN_TOKEN": ADMIN},
    )
    assert code == 2 and sent == []


@pytest.mark.parametrize("drop", ["--model", "--prompt-version"])
def test_files_mode_needs_an_explicit_model_and_prompt_version(monkeypatch, clips, drop):
    args = argv(clips)
    i = args.index(drop)
    del args[i : i + 2]
    code, log, posted = run(monkeypatch, args)
    assert code == 2 and log == [] and posted == []


def test_files_mode_needs_an_inputs_bucket(monkeypatch, clips):
    log = []
    env = _setup(monkeypatch, _FakeS3(log))
    args = argv(clips)
    i = args.index("--upload-inputs")
    del args[i : i + 2]
    assert main(args, env=env) == 2
    assert log == []


def test_demo_and_files_are_mutually_exclusive(monkeypatch, clips):
    with pytest.raises(SystemExit):
        main(["--demo", "1", *argv(clips)], env={"FLEET_ADMIN_TOKEN": ADMIN})


def test_a_listing_with_no_mode_is_refused():
    with pytest.raises(SystemExit):
        main(["--data-class", "open"], env={"FLEET_ADMIN_TOKEN": ADMIN})


def test_file_jobs_are_accepted_by_the_real_api(db_url, clips):
    app = create_app(db_url, WORKER, ADMIN, ALL)
    admin = TestClient(app, headers={"Authorization": f"Bearer {ADMIN}"})
    files = enqueue.read_files(clips, "footage")
    jobs = enqueue.file_jobs(
        files, "qwen3-vl:8b", "pass1-v1", data_class="footage", batch="ch1-cut3", scene="ch1-s007"
    )
    for job in jobs:
        assert admin.post("/jobs", json=job).status_code == 201
