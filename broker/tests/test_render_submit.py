"""fleet-render submit (ADR 0094): pack with the local Blender, refuse before uploading when a file is missing,
upload a deterministic tar and one context per chunk as `open` inputs, queue one blender-v1 job per chunk."""

import hashlib
import io
import json
import os
import sys
import tarfile
from pathlib import Path

import pytest
from fake_broker import BROKER, FakeBroker
from fleet_broker import enqueue, render, s3
from fleet_worker.render.blender import DEFAULT_VERSION, model_name
from fleet_worker.render.chunk import Chunk, encode_chunk
from tokens import ADMIN

ENV = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": BROKER}
FAKE = Path(__file__).with_name("fake_blender_pack.py")
DEFAULT_REPORT = {
    "missing": [],
    "external": [],
    "unsupported": [],
    "caches": [],
    "fps": 24,
    "scenes": ["Scene", "Overlay"],
}


@pytest.fixture
def broker(monkeypatch) -> FakeBroker:
    b = FakeBroker()
    b.versions: list[str] = []
    monkeypatch.setattr(enqueue, "_open", b.open)
    monkeypatch.setattr(enqueue, "_sleep", b.sleeps.append)
    monkeypatch.setattr(
        render,
        "_blender_cmd",
        lambda env, version: b.versions.append(version) or [sys.executable, str(FAKE)],
    )
    return b


@pytest.fixture
def scene(tmp_path) -> Path:
    d = tmp_path / "proj"
    (d / "tex").mkdir(parents=True)
    (d / "shot.blend").write_bytes(b"BLENDER-v1 fake scene")
    (d / "tex" / "clip.mp4").write_bytes(b"movie clip bytes")
    return d / "shot.blend"


def report(monkeypatch, **doc) -> None:
    monkeypatch.setenv("FAKE_PACK_REPORT", json.dumps(DEFAULT_REPORT | doc))


def run(scene: Path, out: Path, *extra) -> int:
    argv = ["submit", str(scene), "--frames", "1-25", "--chunk", "10", "--out", str(out), *extra]
    return render.main(argv, env=ENV)


def test_missing_files_are_listed_and_nothing_is_uploaded(
    monkeypatch, broker, scene, tmp_path, capsys
):
    report(monkeypatch, missing=["/textures/wood.png"])
    assert run(scene, tmp_path / "out") == 1
    err = capsys.readouterr().err
    assert "missing: /textures/wood.png" in err and "nothing was uploaded" in err
    assert broker.log == []


def test_a_sequence_is_refused_before_upload(monkeypatch, broker, scene, tmp_path, capsys):
    report(monkeypatch, unsupported=["/renders/smoke_0001.vdb"])
    assert run(scene, tmp_path / "out") == 1
    assert "not supported" in capsys.readouterr().err and broker.log == []


def test_a_simulation_cache_on_disk_is_refused_before_upload(
    monkeypatch, broker, scene, tmp_path, capsys
):
    """A fluid cache, a geometry-nodes bake or a disk point cache is a folder outside the .blend: without it Blender
    renders the frames without the simulation and no error (I4), so submit refuses, like a sequence."""
    report(monkeypatch, caches=["Domain: fluid cache /proj/cache_fluid"])
    assert run(scene, tmp_path / "out") == 1
    err = capsys.readouterr().err
    assert "simulation cache on disk" in err and "Domain: fluid cache /proj/cache_fluid" in err
    assert "nothing was uploaded" in err and broker.log == []


def test_an_external_file_outside_the_folder_is_refused(
    monkeypatch, broker, scene, tmp_path, capsys
):
    other = tmp_path / "elsewhere.vdb"
    other.write_bytes(b"v")
    report(monkeypatch, external=[str(other)])
    assert run(scene, tmp_path / "out") == 1
    assert "outside the .blend's folder" in capsys.readouterr().err and broker.log == []


def test_a_failed_pack_is_reported_with_blenders_last_lines(
    monkeypatch, broker, scene, tmp_path, capsys
):
    monkeypatch.setenv("FAKE_PACK_FAIL", "1")
    assert run(scene, tmp_path / "out") == 1
    assert "fake pack failure" in capsys.readouterr().err and broker.log == []


def test_the_pack_copy_never_stays_beside_the_blend(monkeypatch, broker, scene, tmp_path):
    report(monkeypatch, missing=["/x.png"])
    run(scene, tmp_path / "out1")
    report(monkeypatch)
    assert run(scene, tmp_path / "out2") == 0
    assert sorted(p.name for p in scene.parent.iterdir()) == ["shot.blend", "tex"]


def test_blender_never_sees_a_fleet_variable(monkeypatch, broker, scene, tmp_path):
    seen = tmp_path / "seen.txt"
    monkeypatch.setenv("FLEET_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("FAKE_PACK_SEEN", str(seen))
    report(monkeypatch)
    assert run(scene, tmp_path / "out") == 0
    text = seen.read_text(encoding="utf-8")
    assert "FAKE_PACK_SEEN=" in text  # the fake ran, with the parent's other variables
    assert [line for line in text.splitlines() if line.startswith("FLEET_")] == []
    assert ADMIN not in text


def test_a_submit_uploads_one_archive_and_a_context_per_chunk_and_queues_a_job_each(
    monkeypatch, broker, scene, tmp_path, capsys
):
    report(monkeypatch, external=[str(scene.parent / "tex" / "clip.mp4")])
    assert run(scene, tmp_path / "out") == 0
    record = json.loads((tmp_path / "out" / "jobs.json").read_text(encoding="utf-8"))
    assert [(c["start"], c["end"]) for c in record["chunks"]] == [(1, 10), (11, 20), (21, 25)]
    sha = record["input_sha256"]
    tar_bytes = broker.objects[s3.input_key("open", sha)]
    assert hashlib.sha256(tar_bytes).hexdigest() == sha
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tf:
        assert tf.getnames() == ["shot.blend", "tex/clip.mp4"]
        assert {m.mtime for m in tf.getmembers()} == {0}
    version = DEFAULT_VERSION
    assert version == "5.2.3"
    assert (record["blender"], record["model"], record["fps"]) == (version, model_name(version), 24)
    for i, c in enumerate(record["chunks"]):
        raw = encode_chunk(Chunk(c["start"], c["end"], "shot.blend"))
        ctx = hashlib.sha256(raw).hexdigest()
        assert broker.objects[s3.input_key("open", ctx)] == raw
        assert broker.posted[c["job_id"]] == {
            "job_id": c["job_id"], "input_sha256": sha, "model": model_name(version),
            "prompt_version": "blender-v1", "context_sha256": ctx, "data_class": "open",
            "batch": record["batch"], "shot": i,
        }  # fmt: skip
    assert record["batch"] == f"render-{sha[:12]}"
    assert capsys.readouterr().out.strip().splitlines()[-1] == record["batch"]
    assert broker.versions == [version]


def test_dash_dash_blender_selects_a_pinned_version_and_its_model(
    monkeypatch, broker, scene, tmp_path
):
    from fleet_worker.render import blender

    # A second pin is one more row: the model and the packing Blender follow it.
    monkeypatch.setitem(blender.PINS, "9.9.9", blender.PINS[DEFAULT_VERSION])
    report(monkeypatch)
    assert run(scene, tmp_path / "out", "--blender", "9.9.9") == 0
    record = json.loads((tmp_path / "out" / "jobs.json").read_text(encoding="utf-8"))
    assert (record["blender"], record["model"]) == ("9.9.9", "blender-9.9.9")
    assert broker.versions == ["9.9.9"]  # the pack runs in the same Blender the workers will use


@pytest.mark.parametrize("version", ["5.1.0", "5.2", "5.2.4"])
def test_an_unpinned_blender_version_is_refused_before_anything_runs(
    broker, scene, tmp_path, capsys, version
):
    assert run(scene, tmp_path / "out", "--blender", version) == 2
    err = capsys.readouterr().err
    assert f"no pinned Blender '{version}'" in err and "5.2.3" in err
    assert broker.versions == [] and broker.log == []


def test_a_named_scene_goes_into_every_context(monkeypatch, broker, scene, tmp_path):
    report(monkeypatch)
    assert run(scene, tmp_path / "out", "--scene", "Overlay") == 0
    record = json.loads((tmp_path / "out" / "jobs.json").read_text(encoding="utf-8"))
    first = record["chunks"][0]
    raw = encode_chunk(Chunk(first["start"], first["end"], "shot.blend", "Overlay"))
    assert first["context_sha256"] == hashlib.sha256(raw).hexdigest()
    assert record["scene"] == "Overlay"


def test_a_scene_the_file_does_not_have_is_refused(monkeypatch, broker, scene, tmp_path, capsys):
    report(monkeypatch)
    assert run(scene, tmp_path / "out", "--scene", "Nope") == 1
    assert "has no scene 'Nope'" in capsys.readouterr().err and broker.log == []


def test_a_scene_that_is_not_a_plain_name_is_a_usage_error(broker, scene, tmp_path):
    assert run(scene, tmp_path / "out", "--scene", "-P evil.py") == 2
    assert broker.versions == []


def test_the_same_file_and_range_give_the_same_jobs_under_any_batch_name(
    monkeypatch, broker, scene, tmp_path
):
    report(monkeypatch)
    run(scene, tmp_path / "a", "--batch", "first")
    run(scene, tmp_path / "b", "--batch", "second")
    ids = [
        [c["job_id"] for c in json.loads((tmp_path / d / "jobs.json").read_text())["chunks"]]
        for d in "ab"
    ]
    assert ids[0] == ids[1]
    assert all(i.startswith("render-") for i in ids[0])


def test_an_archive_over_the_input_cap_is_refused_before_upload(
    monkeypatch, broker, scene, tmp_path, capsys
):
    report(monkeypatch)
    monkeypatch.setattr(render, "MAX_FOOTAGE_BYTES", 10)
    assert run(scene, tmp_path / "out") == 1
    assert "MAX_FOOTAGE_BYTES" in capsys.readouterr().err and broker.log == []


@pytest.mark.parametrize("frames", ["1-", "5-1", "a-b", "1-100000"])
def test_bad_frames_are_a_usage_error(broker, scene, tmp_path, frames):
    argv = ["submit", str(scene), "--frames", frames, "--out", str(tmp_path / "out")]
    assert render.main(argv, env=ENV) == 2
    assert broker.versions == []


def test_build_tar_is_deterministic(tmp_path):
    a, b = tmp_path / "a.bin", tmp_path / "b.bin"
    a.write_bytes(b"A")
    b.write_bytes(b"B")
    first = render.build_tar([("x/b.bin", b), ("a.bin", a)], tmp_path / "1.tar")
    os.utime(a, (1, 1))
    second = render.build_tar([("a.bin", a), ("x/b.bin", b)], tmp_path / "2.tar")
    assert first == second == hashlib.sha256((tmp_path / "1.tar").read_bytes()).hexdigest()


def test_a_transfer_error_on_submit_still_says_no_job_was_registered(tmp_path, monkeypatch, capsys):
    blend = tmp_path / "shot.blend"
    blend.write_bytes(b"x")

    def fake_pack(cmd, blend, copy, report):
        copy.write_bytes(b"packed")
        return render.PackReport([], [], [], 24.0, ["Scene"], [])

    def refused(*args, **kwargs):
        raise render.transfer.TransferError("POST /uploads: the broker refused")

    monkeypatch.setattr(render, "pack", fake_pack)
    monkeypatch.setattr(render, "_blender_cmd", lambda env, version: ["blender"])
    monkeypatch.setattr(render.transfer, "upload_via_broker", refused)
    rc = render.main(
        ["submit", str(blend), "--frames", "1-2", "--out", str(tmp_path / "out")], env=ENV
    )
    assert rc == 1
    assert "upload failed, no job registered: POST /uploads" in capsys.readouterr().err
