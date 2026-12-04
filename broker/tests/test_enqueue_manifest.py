"""fleet-enqueue --manifest (ADR 0052): one job per row of a scene's manifest.tsv, scene = the folder,
shot = the manifest's 1-based number; the accepted jobs are recorded in pass1-jobs.json with their
result keys."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fleet_broker import addressing, enqueue, s3
from fleet_broker.app import create_app
from fleet_broker.enqueue import main
from fleet_broker.manifest import parse_manifest
from test_enqueue_transport import _FakeS3, _setup
from tokens import ADMIN, WORKER

GOLDEN = Path(__file__).resolve().parents[2] / "segmenter" / "tests" / "golden" / "manifest.tsv"
BODIES = [b"invented clip 001-1", b"invented clip 002-1", b"invented clip 002-2"]
MODEL, VERSION = "qwen3-vl:8b-instruct", "pass1-v2"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Reading(_FakeS3):
    def put_object(self, Bucket, Key, Body, **kw):
        super().put_object(Bucket, Key, Body.read())


@pytest.fixture
def scene(tmp_path) -> Path:
    d = tmp_path / "ch1-s007"
    (d / "shots").mkdir(parents=True)
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    for body in BODIES:
        (d / "shots" / f"{sha(body)}.mp4").write_bytes(body)
    return d


def argv(manifest: Path, *extra):
    return [
        "--manifest", str(manifest), "--model", MODEL, "--prompt-version", VERSION,
        "--data-class", "footage", "--upload-inputs", "b", *extra,
    ]  # fmt: skip


def run(monkeypatch, args):
    log = []
    fake = Reading(log)
    env = _setup(monkeypatch, fake)
    return main(args, env=env), log, fake.posted


def record(scene: Path) -> list[dict]:
    return json.loads((scene / "pass1-jobs.json").read_text(encoding="utf-8"))["jobs"]


def test_each_row_is_a_job_with_the_folder_as_scene_and_the_manifest_shot(monkeypatch, scene):
    code, _, posted = run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "ch1-s007-pass1"))
    assert code == 0
    assert [(j["scene"], j["shot"], j["input_sha256"]) for j in posted] == [
        ("ch1-s007", 1, sha(BODIES[0])),
        ("ch1-s007", 2, sha(BODIES[1])),
        ("ch1-s007", 2, sha(BODIES[2])),
    ]
    assert posted[0] == {
        "job_id": "ch1-s007-pass1-dacb9e6b3445a390",
        "input_sha256": sha(BODIES[0]),
        "model": MODEL,
        "prompt_version": VERSION,
        "data_class": "footage",
        "shot": 1,
        "batch": "ch1-s007-pass1",
        "scene": "ch1-s007",
    }


def test_clips_are_uploaded_under_the_input_key_before_any_job(monkeypatch, scene):
    _, log, _ = run(monkeypatch, argv(scene / "manifest.tsv"))
    assert [e[1] for e in log if e[0] == "put"] == [s3.input_key("footage", sha(b)) for b in BODIES]
    kinds = [e[0] for e in log]
    assert kinds.index("post") > max(i for i, k in enumerate(kinds) if k == "put")


def test_the_record_holds_one_entry_per_row_with_the_broker_result_key(monkeypatch, scene):
    run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "ch1-s007-pass1"))
    jobs = record(scene)
    assert [(e["shot"], e["piece"]) for e in jobs] == [(1, 1), (2, 1), (2, 2)]
    # pinned: the same digest the worker stores the result under (ADR 0003/0012)
    assert (
        jobs[0]["result_key"] == "bfafbacf234b2f10f09af1e762bbde95e22447a274326b8d53e9e05d3ea6f539"
    )
    for e, body in zip(jobs, BODIES, strict=True):
        assert e == {
            "shot": e["shot"],
            "piece": e["piece"],
            "job_id": f"ch1-s007-pass1-{enqueue._id_hash(sha(body), MODEL, VERSION)}",
            "input_sha256": sha(body),
            "model": MODEL,
            "prompt_version": VERSION,
            "data_class": "footage",
            "result_key": addressing.result_key(sha(body), MODEL, VERSION),
        }


def test_the_result_key_comes_from_the_broker_function(monkeypatch, scene):
    monkeypatch.setattr(addressing, "result_key", lambda *a, **k: "f" * 64)
    run(monkeypatch, argv(scene / "manifest.tsv"))
    assert {e["result_key"] for e in record(scene)} == {"f" * 64}


def test_a_rerun_merges_by_job_id(monkeypatch, scene):
    run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "a"))
    run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "a"))
    assert len(record(scene)) == 3  # the same jobs again replace their entries
    run(monkeypatch, argv(scene / "manifest.tsv", "--batch", "b"))
    jobs = record(scene)
    assert len(jobs) == 6 and [e["job_id"][:2] for e in jobs] == ["a-"] * 3 + ["b-"] * 3


def test_a_recut_clip_gets_its_own_job_and_result_key_and_the_old_entry_stays_distinguishable(
    monkeypatch, scene
):
    """Task 3 review: entries are keyed by the clip's sha256, so a recut (new bytes) is a new job
    and never paired with the old result; the old entry keeps its old sha for the reader to skip."""
    manifest = scene / "manifest.tsv"
    run(monkeypatch, argv(manifest, "--batch", "a"))
    old = {(e["shot"], e["piece"]): e for e in record(scene)}
    recut = b"invented clip 001-1 recut"
    (scene / "shots" / f"{sha(recut)}.mp4").write_bytes(recut)
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(sha(BODIES[0]), sha(recut)), encoding="utf-8"
    )
    run(monkeypatch, argv(manifest, "--batch", "a"))
    entries = [e for e in record(scene) if (e["shot"], e["piece"]) == (1, 1)]
    assert {e["input_sha256"] for e in entries} == {sha(BODIES[0]), sha(recut)}
    new = next(e for e in entries if e["input_sha256"] == sha(recut))
    assert new["job_id"] != old[(1, 1)]["job_id"]
    assert new["result_key"] == addressing.result_key(sha(recut), MODEL, VERSION)
    assert new["result_key"] != old[(1, 1)]["result_key"]


def test_a_refused_job_is_not_recorded(monkeypatch, scene, capsys):
    _setup(monkeypatch, Reading([]))
    first = f"file-{enqueue._id_hash(sha(BODIES[0]), MODEL, VERSION)}"
    monkeypatch.setattr(
        enqueue,
        "post_job_with_retries",
        lambda url, tok, job, h: 201 if job["job_id"] == first else 422,
    )
    env = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": "https://example.com"}
    assert main(argv(scene / "manifest.tsv"), env=env) == 1
    assert [e["job_id"] for e in record(scene)] == [first]


def test_a_damaged_clip_refuses_the_whole_run(monkeypatch, scene, capsys):
    (scene / "shots" / f"{sha(BODIES[1])}.mp4").write_bytes(b"damaged")
    code, log, posted = run(monkeypatch, argv(scene / "manifest.tsv"))
    assert code == 2 and log == [] and posted == []
    assert "run fleet-segment shots again" in capsys.readouterr().err
    assert not (scene / "pass1-jobs.json").exists()


def test_a_hand_cut_manifest_is_refused(monkeypatch, scene, capsys):
    (scene / "manifest.tsv").write_text("shot\tstart\tlength\tsha256\tfile\n001\t1\t2\tx\ty\n")
    code, log, posted = run(monkeypatch, argv(scene / "manifest.tsv"))
    assert code == 2 and log == [] and posted == []
    assert "header" in capsys.readouterr().err


def test_a_folder_that_is_not_a_scene_id_is_refused_without_naming_it(monkeypatch, scene, capsys):
    titled = scene.parent / "Secret Title"
    # Copy, not rename: on Windows a rename fails with PermissionError while a scanner holds a file open.
    shutil.copytree(scene, titled)
    code, _log, posted = run(monkeypatch, argv(titled / "manifest.tsv"))
    assert code == 2 and posted == []
    assert "Secret" not in capsys.readouterr().err


def test_an_unreadable_record_refuses_before_any_upload(monkeypatch, scene, capsys):
    (scene / "pass1-jobs.json").write_text("not json", encoding="utf-8")
    code, log, posted = run(monkeypatch, argv(scene / "manifest.tsv"))
    assert code == 2 and log == [] and posted == []
    assert "move it aside" in capsys.readouterr().err


def test_scene_flag_is_refused_with_manifest(monkeypatch, scene):
    code, _log, posted = run(monkeypatch, argv(scene / "manifest.tsv", "--scene", "ch1-s001"))
    assert code == 2 and posted == []


@pytest.mark.parametrize("drop", ["--model", "--prompt-version", "--upload-inputs"])
def test_manifest_needs_model_prompt_version_and_bucket(monkeypatch, scene, drop):
    args = argv(scene / "manifest.tsv")
    i = args.index(drop)
    del args[i : i + 2]
    code, log, posted = run(monkeypatch, args)
    assert code == 2 and log == [] and posted == []


def test_manifest_and_files_are_mutually_exclusive(scene):
    with pytest.raises(SystemExit):
        main([*argv(scene / "manifest.tsv"), "--files", "x"], env={"FLEET_ADMIN_TOKEN": ADMIN})


def test_rows_with_the_same_clip_share_one_job_and_are_all_recorded(monkeypatch, scene):
    """Task 6 review #1: a repeated clip (two identical pieces) is one POST, but every row is in the
    record, so fetch never calls it "not enqueued"."""
    manifest = scene / "manifest.tsv"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(sha(BODIES[2]), sha(BODIES[1])),
        encoding="utf-8",
    )
    code, _, posted = run(monkeypatch, argv(manifest, "--batch", "a"))
    assert code == 0 and len(posted) == 2
    jobs = record(scene)
    assert [(e["shot"], e["piece"]) for e in jobs] == [(1, 1), (2, 1), (2, 2)]
    assert jobs[1]["job_id"] == jobs[2]["job_id"] and jobs[1]["result_key"] == jobs[2]["result_key"]


def test_the_same_manifest_twice_records_every_row_against_the_real_api(
    db_url, monkeypatch, scene, capsys
):
    """Task 4 review: the real POST /jobs answers 201 for a job it already has (ON CONFLICT DO
    NOTHING), so a rerun records every row again."""
    app = create_app(db_url, WORKER, ADMIN, {"footage", "derived", "open"})
    admin = TestClient(app, headers={"Authorization": f"Bearer {ADMIN}"})
    env = _setup(monkeypatch, Reading([]))
    monkeypatch.setattr(
        enqueue,
        "post_job_with_retries",
        lambda url, tok, job, h: admin.post("/jobs", json=job).status_code,
    )
    for _ in range(2):
        (scene / "pass1-jobs.json").unlink(missing_ok=True)
        assert main(argv(scene / "manifest.tsv", "--batch", "a"), env=env) == 0
        assert [(e["shot"], e["piece"]) for e in record(scene)] == [(1, 1), (2, 1), (2, 2)]
    assert "3/3 rows recorded" in capsys.readouterr().out


def test_manifest_jobs_are_accepted_by_the_real_api(db_url, scene):
    app = create_app(db_url, WORKER, ADMIN, {"footage", "derived", "open"})
    admin = TestClient(app, headers={"Authorization": f"Bearer {ADMIN}"})
    rows = parse_manifest(scene / "manifest.tsv")
    jobs, _ = enqueue.manifest_jobs(
        rows, "ch1-s007", MODEL, VERSION, data_class="footage", batch="b"
    )
    for job in jobs:
        assert admin.post("/jobs", json=job).status_code == 201
