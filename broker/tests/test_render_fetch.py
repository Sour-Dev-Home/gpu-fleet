"""fleet-render fetch (ADR 0094): download the finished chunks, check each frame against its manifest hash, write
the frames in order, list what is missing, and exit 3 until every frame is there (scripts poll it)."""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from fake_broker import BROKER, FakeBroker
from fleet_broker import enqueue, render, transfer
from fleet_worker.render.runner import write_result_zip
from tokens import ADMIN

ENV = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": BROKER}
CHUNKS = ((1, 3), (4, 6), (7, 8))


@pytest.fixture
def broker(monkeypatch) -> FakeBroker:
    b = FakeBroker()
    monkeypatch.setattr(enqueue, "_open", b.open)
    monkeypatch.setattr(enqueue, "_sleep", b.sleeps.append)
    monkeypatch.setattr(transfer, "_clock", b.clock)
    return b


def result_zip(
    tmp_path: Path, start: int, end: int, *, bad_hash=False, name=None, manifest_range=None
) -> bytes:
    d = tmp_path / f"z{start}"
    d.mkdir()
    frames = []
    for n in range(start, end + 1):
        p = d / f"frame_{n:05d}.png"
        p.write_bytes(f"png {n}".encode())
        frames.append((n, p))
    s, e = manifest_range or (start, end)
    manifest = {
        "schema": "render-result-v1", "blender": "9.9.9", "device": "CPU", "start": s, "end": e,
        "scene": None, "seconds_per_frame": 1.0,
        "frames": [{"frame": n, "file": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                   for n, p in frames],
    }  # fmt: skip
    if bad_hash:
        manifest["frames"][0]["sha256"] = "0" * 64
    if name:
        manifest["frames"][0]["file"] = name
    dest = d / "r.zip"
    write_result_zip(frames, manifest, dest)
    return dest.read_bytes()


def jid(start: int) -> str:
    return f"render-{start:05d}-0123456789abcdef"


def setup(tmp_path, broker, states=None, **zip_kw) -> Path:
    out = tmp_path / "out"
    out.mkdir()
    record = {
        "batch": "b1", "blend": "shot.blend", "blender": "9.9.9", "input_sha256": "a" * 64,
        "model": "blender-9.9.9", "prompt_version": "blender-v1", "fps": 24, "scene": None,
        "chunks": [{"job_id": jid(s), "start": s, "end": e, "context_sha256": "c" * 64} for s, e in CHUNKS],
    }  # fmt: skip
    (out / "jobs.json").write_text(json.dumps(record), encoding="utf-8")
    states = states or {}
    for s, e in CHUNKS:
        key = hashlib.sha256(jid(s).encode()).hexdigest()
        broker.jobs[jid(s)] = {
            "state": "queued",
            "attempts": 0,
            "data_class": "open",
            "result_key": key,
        }
        if states.get(s, "done") == "done":
            broker.finish(jid(s), result_zip(tmp_path, s, e, **(zip_kw if s == 1 else {})))
        else:
            broker.jobs[jid(s)]["state"] = states[s]
    return out


def fetch(out: Path, *extra) -> int:
    return render.main(["fetch", "b1", "--out", str(out), *extra], env=ENV)


def frames(out: Path) -> list[str]:
    return sorted(p.name for p in (out / "frames").iterdir())


def test_every_done_chunk_is_written_in_order_and_fetch_exits_0(tmp_path, broker):
    out = setup(tmp_path, broker)
    assert fetch(out) == 0
    assert frames(out) == [f"frame_{n:05d}.png" for n in range(1, 9)]
    assert (out / "frames" / "frame_00005.png").read_bytes() == b"png 5"


def test_a_pending_chunk_is_listed_and_fetch_exits_3_so_scripts_can_poll(tmp_path, broker, capsys):
    out = setup(tmp_path, broker, states={4: "leased"})
    assert fetch(out) == 3
    assert "frames still missing: 4-6" in capsys.readouterr().out
    (tmp_path / "later").mkdir()
    broker.finish(jid(4), result_zip(tmp_path / "later", 4, 6))
    assert fetch(out) == 0


def test_a_dead_chunk_names_the_requeue_command(tmp_path, broker, capsys):
    out = setup(tmp_path, broker, states={7: "dead"})
    assert fetch(out) == 3
    assert f"fleet-enqueue --requeue {jid(7)}" in capsys.readouterr().out


def test_a_frame_that_does_not_match_its_hash_is_not_written(tmp_path, broker, capsys):
    out = setup(tmp_path, broker, bad_hash=True)
    assert fetch(out) == 1
    assert "does not match its manifest hash" in capsys.readouterr().err
    assert not [n for n in frames(out) if n <= "frame_00003.png"]  # nothing of that chunk


@pytest.mark.parametrize(
    "name",
    [
        "../evil.png",
        "/tmp/evil.png",
        "..\\evil.png",
        "frames/frame_00001.png",
        "frame_00001.png\\x",
        "frame_00002.png",  # a name for another frame of the chunk
        "frame_1.png",
        "frame_00001.",
    ],
)
def test_a_frame_name_that_could_escape_or_is_not_a_frame_is_refused(
    tmp_path, broker, name, capsys
):
    out = setup(tmp_path, broker, name=name)
    assert fetch(out) == 1
    assert "is not in the result" in capsys.readouterr().err
    assert not [p for p in out.rglob("*") if p.name.endswith(".png") and "evil" in p.name]
    assert not [n for n in frames(out) if n <= "frame_00003.png"]


def test_a_result_for_another_range_is_refused(tmp_path, broker):
    out = setup(tmp_path, broker, manifest_range=(10, 12))
    assert fetch(out) == 1


def test_a_chunk_already_on_disk_is_not_downloaded_again(tmp_path, broker):
    out = setup(tmp_path, broker)
    fetch(out)
    broker.log.clear()
    assert fetch(out) == 0
    assert not [e for e in broker.log if e[0] in ("get", "states")]


def test_a_leftover_part_file_beside_complete_frames_does_not_trigger_a_download(tmp_path, broker):
    out = setup(tmp_path, broker)
    assert fetch(out) == 0
    (out / "frames" / "frame_00001.png.part").write_bytes(b"interrupted")
    broker.log.clear()
    assert fetch(out) == 0
    assert not [e for e in broker.log if e[0] in ("get", "states")]


def test_each_download_gets_a_freshly_signed_url(tmp_path, broker):
    out = setup(tmp_path, broker)
    broker.get_seconds = (
        400.0  # three downloads take 1200 s: one signing up front would expire (600 s)
    )
    assert fetch(out) == 0
    signed = [e for e in broker.log if e[0] == "states" and e[2] is True]
    assert len(signed) == 3


def test_mp4_waits_for_every_frame(tmp_path, broker, monkeypatch):
    out = setup(tmp_path, broker, states={4: "queued"})
    ran = []
    monkeypatch.setattr(render, "_ffmpeg", lambda: ["ffmpeg"])
    monkeypatch.setattr(render.subprocess, "run", lambda args, **kw: ran.append(args))
    assert fetch(out, "--mp4") == 3
    assert ran == []


def test_mp4_encodes_from_the_first_frame_at_the_files_frame_rate(tmp_path, broker, monkeypatch):
    out = setup(tmp_path, broker)
    ran = []
    monkeypatch.setattr(render, "_ffmpeg", lambda: ["ffmpeg"])
    monkeypatch.setattr(
        render.subprocess,
        "run",
        lambda args, **kw: ran.append(args) or subprocess.CompletedProcess(args, 0),
    )
    assert fetch(out, "--mp4") == 0
    (args,) = ran
    assert (
        args[args.index("-framerate") + 1] == "24" and args[args.index("-start_number") + 1] == "1"
    )
    assert args[args.index("-i") + 1] == str(out / "frames" / "frame_%05d.png")
    assert args[-1] == str(out / "b1.mp4")


def test_mp4_without_ffmpeg_says_so_and_exits_1(tmp_path, broker, monkeypatch, capsys):
    out = setup(tmp_path, broker)
    monkeypatch.setattr(render, "_ffmpeg", lambda: None)
    assert fetch(out, "--mp4") == 1
    assert "--mp4 needs ffmpeg on PATH" in capsys.readouterr().err


def test_an_ffmpeg_failure_exits_1(tmp_path, broker, monkeypatch, capsys):
    out = setup(tmp_path, broker)
    monkeypatch.setattr(render, "_ffmpeg", lambda: ["ffmpeg"])
    monkeypatch.setattr(
        render.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 4)
    )
    assert fetch(out, "--mp4") == 1
    assert "ffmpeg exit 4" in capsys.readouterr().err


def test_without_a_record_fetch_is_a_usage_error(tmp_path, broker, capsys):
    assert fetch(tmp_path / "nowhere") == 2
    assert "run `fleet-render submit` first" in capsys.readouterr().err
