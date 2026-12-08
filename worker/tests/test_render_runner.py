"""The render runner (blender-v1, ADR 0094), against a fake blender executable."""

import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.protocol import Job
from fleet_worker.render import runner as render_runner
from fleet_worker.render.blender import RenderUnavailable
from fleet_worker.render.chunk import Chunk, encode_chunk
from fleet_worker.render.input_cache import InputCache
from fleet_worker.render.runner import make_render

FAKE = Path(__file__).with_name("fake_blender.py")
VERSIONS = ["9.8.1", "9.9.9"]
MODEL = "blender-9.9.9"


def scene_tar(entries=None) -> bytes:
    entries = [("scene.blend", b"BLENDER-fake")] if entries is None else entries
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Setup:
    def __init__(self, tmp_path, archive=None, chunk=None, model=MODEL, **kw):
        self.archive = scene_tar() if archive is None else archive
        self.ctx = encode_chunk(chunk or Chunk(1, 3, "scene.blend"))
        self.job = Job("j1", sha(self.archive), model, "blender-v1", sha(self.ctx))
        self.fetches, self.provisioned = 0, []
        self.runner = make_render(self.provision, VERSIONS, InputCache(tmp_path / "cache"), **kw)

    def provision(self, version):
        self.provisioned.append(version)
        return [sys.executable, str(FAKE)]

    def fetch_input(self, dest: Path) -> None:
        self.fetches += 1
        dest.write_bytes(self.archive)

    def __call__(self, job=None) -> bytes:
        return self.runner(
            job or self.job,
            lambda: None,
            fetch_input=self.fetch_input,
            fetch_context=lambda: self.ctx,
        )


def unzip(raw: bytes):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        frames = {n: z.read(n) for n in z.namelist() if n.startswith("frames/")}
        return json.loads(z.read("manifest.json")), frames


@pytest.fixture(autouse=True)
def fake_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "ok")
    monkeypatch.setenv("FAKE_BLENDER_RECORD", str(tmp_path / "calls.jsonl"))


def calls(tmp_path) -> list[dict]:
    path = tmp_path / "calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def failure(tmp_path, **kw) -> JobFailed:
    with pytest.raises(JobFailed) as e:
        Setup(tmp_path, **kw)()
    return e.value


def test_the_runner_declares_its_kind_every_pinned_version_and_its_wants(tmp_path):
    runner = Setup(tmp_path).runner
    assert runner.prompt_versions == {"blender-v1"}
    assert runner.models == {"blender-9.8.1", "blender-9.9.9"}
    assert runner.wants_input is True and runner.wants_context is True


def test_a_chunk_renders_every_frame_into_a_zip_with_a_manifest(tmp_path):
    manifest, frames = unzip(Setup(tmp_path)())
    assert sorted(frames) == [f"frames/frame_0000{n}.png" for n in (1, 2, 3)]
    assert [f["frame"] for f in manifest["frames"]] == [1, 2, 3]
    for f in manifest["frames"]:
        assert f["sha256"] == sha(frames[f"frames/{f['file']}"])
    assert (manifest["schema"], manifest["blender"], manifest["device"]) == (
        "render-result-v1",
        "9.9.9",
        "CPU",
    )
    assert (manifest["start"], manifest["end"]) == (1, 3)


def test_the_jobs_model_selects_the_blender_version(tmp_path):
    s = Setup(tmp_path, model="blender-9.8.1")
    assert unzip(s())[0]["blender"] == "9.8.1"
    assert s.provisioned == ["9.8.1"]


def test_a_model_this_worker_has_no_pin_for_is_left_for_another_worker(tmp_path):
    f = failure(tmp_path, model="blender-0.0.1")
    assert (f.reason, f.retryable) == ("model_error", True)


def test_a_version_that_cannot_be_provisioned_fails_the_job_not_the_worker(tmp_path):
    s = Setup(tmp_path)

    def broken(version):
        raise RenderUnavailable("fleet-worker: Blender download failed (HTTP 503)")

    s.runner = make_render(broken, VERSIONS, InputCache(tmp_path / "cache"))
    with pytest.raises(JobFailed) as e:
        s()
    assert (e.value.reason, e.value.retryable) == ("model_error", True)


def test_blender_runs_headless_with_scripts_off_and_renders_last(tmp_path):
    Setup(tmp_path)()
    (only,) = calls(tmp_path)
    args = only["args"]
    assert args[:4] == ["-b", "-noaudio", "--factory-startup", "-Y"]
    assert args[4].endswith("scene.blend")
    assert args[5] == "--python-expr" and "FLEET_DEVICE=" in args[6]
    assert (args[args.index("-s") + 1], args[args.index("-e") + 1]) == ("1", "3")
    assert "-S" not in args
    assert args[-1] == "-a"


def test_a_named_scene_is_selected_before_the_output_and_range(tmp_path):
    Setup(tmp_path, chunk=Chunk(1, 3, "scene.blend", "Overlay"))()
    args = calls(tmp_path)[0]["args"]
    assert args[args.index("-S") + 1] == "Overlay"
    assert (
        args.index("-S") < args.index("-o") < args.index("-s") < args.index("-e") < args.index("-a")
    )


def test_the_worker_token_never_reaches_blender(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_WORKER_TOKEN", "test-token-not-a-secret")
    Setup(tmp_path)()
    assert not [k for k in calls(tmp_path)[0]["env"] if k.startswith("FLEET_")]


def test_a_failed_gpu_render_is_run_again_on_the_cpu(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "gpu-fails")
    monkeypatch.setenv("FAKE_BLENDER_DEVICE", "HIP")
    manifest, _ = unzip(Setup(tmp_path)())
    assert manifest["device"] == "CPU"
    first, second = calls(tmp_path)
    assert (
        "FLEET_RENDER_FORCE_CPU" not in first["env"] and "FLEET_RENDER_FORCE_CPU" in second["env"]
    )


def test_a_gpu_run_that_exits_0_without_frames_is_run_again_on_the_cpu(tmp_path, monkeypatch):
    """Cycles can log a device error (out of GPU memory) and still exit 0 without writing a frame (I3)."""
    monkeypatch.setenv("FAKE_BLENDER_MODE", "gpu-silent")
    monkeypatch.setenv("FAKE_BLENDER_DEVICE", "OPTIX")
    manifest, frames = unzip(Setup(tmp_path)())
    assert manifest["device"] == "CPU" and len(frames) == 3
    first, second = calls(tmp_path)
    assert "FLEET_RENDER_FORCE_CPU" not in first["env"]
    assert "FLEET_RENDER_FORCE_CPU" in second["env"]


def test_a_gpu_run_with_an_empty_frame_is_run_again_on_the_cpu(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "empty:2")
    monkeypatch.setenv("FAKE_BLENDER_DEVICE", "CUDA")
    f = failure(tmp_path)  # the fake writes the empty frame on the CPU too
    assert (f.reason, f.detail) == ("bad_output", "frame 2 is empty")
    assert len(calls(tmp_path)) == 2


def test_a_movie_from_the_gpu_is_bad_input_without_a_cpu_run(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "movie")
    monkeypatch.setenv("FAKE_BLENDER_DEVICE", "HIP")
    f = failure(tmp_path)
    assert (f.reason, f.retryable) == ("bad_input", False)
    assert len(calls(tmp_path)) == 1


@pytest.mark.parametrize("rc", [0, 1])
def test_a_scene_without_a_camera_is_bad_input_without_a_cpu_run_or_a_retry(
    tmp_path, monkeypatch, caplog, rc
):
    """The 2026-12-08 Colab run: no camera failed on OPTIX, again on the CPU, and the broker re-leased it as a
    model_error. A scene error fails the same way on every device and every attempt."""
    monkeypatch.setenv("FAKE_BLENDER_MODE", f"no-camera:{rc}")
    monkeypatch.setenv("FAKE_BLENDER_DEVICE", "OPTIX")
    f = failure(tmp_path)
    assert (f.reason, f.detail, f.retryable) == (
        "bad_input",
        "scene: Cannot render, no camera",
        False,
    )
    assert len(calls(tmp_path)) == 1
    assert "rendering again on the CPU" not in caplog.text
    assert "Cannot render, no camera" in caplog.text


def test_force_cpu_renders_on_the_cpu_from_the_start(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_DEVICE", "HIP")
    assert unzip(Setup(tmp_path, force_cpu=True)())[0]["device"] == "CPU"
    assert len(calls(tmp_path)) == 1


def test_a_nonzero_exit_on_the_cpu_reports_the_exit_code_and_logs_the_tail(
    tmp_path, monkeypatch, caplog
):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "fail")
    f = failure(tmp_path)
    assert (f.reason, f.detail, f.retryable) == ("model_error", "blender exit 1", True)
    assert "blender: Error: fake failure" in caplog.text
    assert len(calls(tmp_path)) == 1  # the CPU already failed: no second run


@pytest.mark.parametrize(
    "mode, detail", [("skip:2", "frame 2: 0 files"), ("empty:3", "frame 3 is empty")]
)
def test_a_missing_or_empty_frame_fails_the_job(tmp_path, monkeypatch, mode, detail):
    monkeypatch.setenv("FAKE_BLENDER_MODE", mode)
    f = failure(tmp_path)
    assert (f.reason, f.detail, f.retryable) == ("bad_output", detail, True)


def test_a_blend_that_writes_a_movie_is_bad_input_and_not_retried(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "movie")
    f = failure(tmp_path)
    assert (f.reason, f.retryable) == ("bad_input", False)
    assert "image format" in f.detail


def test_an_archive_that_escapes_its_folder_is_refused_before_blender_runs(tmp_path):
    f = failure(tmp_path, archive=scene_tar([("scene.blend", b"B"), ("../escaped.txt", b"x")]))
    assert (f.reason, f.retryable) == ("bad_input", False)
    assert calls(tmp_path) == []


def test_a_blend_missing_from_the_archive_is_bad_input(tmp_path):
    f = failure(tmp_path, chunk=Chunk(1, 3, "other.blend"))
    assert (f.reason, f.retryable) == ("bad_input", False)


def test_without_s3_mode_the_runner_refuses(tmp_path):
    s = Setup(tmp_path)
    with pytest.raises(JobFailed) as e:
        s.runner(s.job, lambda: None)
    assert e.value.reason == "bad_input"


def test_a_bad_context_is_bad_input(tmp_path):
    s = Setup(tmp_path)
    with pytest.raises(JobFailed) as e:
        s.runner(s.job, lambda: None, fetch_input=s.fetch_input, fetch_context=lambda: b"{}")
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


def test_a_hung_blender_times_out(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "hang")
    f = failure(tmp_path, limit_seconds=1.0)
    assert (f.reason, f.retryable) == ("timeout", True)


def _alive(pid: int) -> bool:
    if os.name == "nt":
        listing = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
        )
        return f" {pid} " in listing.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _kill_by_pid(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, check=False)
    else:
        os.kill(pid, 9)


def test_a_helper_that_holds_the_output_cannot_hold_the_run(tmp_path, monkeypatch):
    """The timeout kills Blender and the helper it started: the run ends and no helper is left (ADR 0094)."""
    pid_file = tmp_path / "helper.pid"
    monkeypatch.setenv("FAKE_BLENDER_MODE", "grandchild")
    monkeypatch.setenv("FAKE_BLENDER_GRANDCHILD_PIDFILE", str(pid_file))
    started = time.monotonic()
    try:
        f = failure(tmp_path, limit_seconds=1.0)
        elapsed = time.monotonic() - started
    finally:
        pid = int(pid_file.read_text()) if pid_file.exists() else None
        if pid is not None and _alive(pid):
            _kill_by_pid(pid)  # cleanup only: a failing run must not leave the helper behind
    assert (f.reason, f.retryable) == ("timeout", True)
    assert elapsed < 10, f"the run took {elapsed:.1f} s: the helper held the output"
    assert pid is not None and not _alive(pid)


def _record_tree_kills(monkeypatch) -> list[int]:
    killed: list[int] = []
    real = render_runner._kill_tree

    def record(proc):
        killed.append(proc.pid)
        real(proc)

    monkeypatch.setattr(render_runner, "_kill_tree", record)
    return killed


def test_a_clean_run_never_kills_the_tree(tmp_path, monkeypatch):
    """After the child has exited, no tree kill runs: the PID could already belong to another process (N1)."""
    killed = _record_tree_kills(monkeypatch)
    Setup(tmp_path)()
    assert killed == []


def test_a_timed_out_run_kills_the_tree_exactly_once(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "hang")
    killed = _record_tree_kills(monkeypatch)
    failure(tmp_path, limit_seconds=1.0)
    assert len(killed) == 1


def _wait_until(check, seconds=10.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return check()


def _hanging_args(tmp_path, python=sys.executable) -> list[str]:
    return [python, str(FAKE), "-o", str(tmp_path / "out" / "frame_#####"), "-s", "1", "-e", "1"]


def test_exiting_now_kills_a_running_blender(tmp_path, monkeypatch):
    """A second Ctrl+C (or SIGBREAK) ends the worker with os._exit, which runs no finally: the exit path itself
    kills every live Blender tree first (ADR 0094), by PID."""
    from fleet_worker.cli import EXIT_INTERRUPTED, Stopper

    monkeypatch.setenv("FAKE_BLENDER_MODE", "hang")
    thread = threading.Thread(
        target=render_runner._run,
        args=(_hanging_args(tmp_path), dict(os.environ), 60.0),
        daemon=True,
    )
    thread.start()
    assert _wait_until(lambda: bool(render_runner._LIVE))
    pid = next(iter(render_runner._LIVE)).pid
    try:
        exits: list[int] = []
        stopper = Stopper(exit_now=exits.append)
        stopper.handle(signal.SIGINT)  # the first: finish the job in hand
        assert _alive(pid)
        stopper.handle(signal.SIGINT)  # the second: exit now
        assert exits == [EXIT_INTERRUPTED]
        assert _wait_until(lambda: not _alive(pid))
        thread.join(10)
        assert not thread.is_alive()
    finally:
        if _alive(pid):
            _kill_by_pid(pid)  # cleanup only


def test_a_finished_blender_is_deregistered_and_never_killed(tmp_path, monkeypatch):
    killed = _record_tree_kills(monkeypatch)
    Setup(tmp_path)()
    assert render_runner._LIVE == {}
    render_runner.kill_live()
    assert killed == []


# A stand-in worker: runs a hanging fake Blender through _run on a thread, prints its PID once Blender's device line
# has been read (ending earlier would kill it by a broken pipe, not by the code under test), then ends as told.
_PARENT = """
import logging, os, sys, threading, time
from fleet_worker.render import runner
runner._USE_JOB = {use_job}
cmd = {cmd!r}
seen = threading.Event()
class Seen(logging.Handler):
    def emit(self, record):
        if "FLEET_DEVICE=" in record.getMessage():
            seen.set()
runner.log.setLevel(logging.DEBUG)
runner.log.addHandler(Seen())
threading.Thread(target=runner._run, args=(cmd, dict(os.environ), 60.0), daemon=True).start()
assert seen.wait(30)
print(next(iter(runner._LIVE)).pid, flush=True)
if {exit_now}:
    sys.exit(0)
time.sleep(60)
"""


def _stand_in_worker(tmp_path, monkeypatch, *, use_job: bool, exit_now: bool):
    """On the base interpreter, not the venv's python.exe: on Windows that is a launcher whose own job object kills
    every descendant when it ends, which would hide whether the code under test did it."""
    monkeypatch.setenv("FAKE_BLENDER_MODE", "hang")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(p for p in sys.path if p))
    python = sys._base_executable
    code = _PARENT.format(use_job=use_job, cmd=_hanging_args(tmp_path, python), exit_now=exit_now)
    parent = subprocess.Popen([python, "-c", code], stdout=subprocess.PIPE, text=True)
    assert parent.stdout is not None
    return parent, int(parent.stdout.readline())


def test_a_normal_interpreter_exit_kills_a_running_blender(tmp_path, monkeypatch):
    parent, pid = _stand_in_worker(tmp_path, monkeypatch, use_job=False, exit_now=True)
    try:
        assert parent.wait(30) == 0
        assert _wait_until(lambda: not _alive(pid)), "atexit did not kill the live Blender"
    finally:
        if parent.poll() is None:
            parent.kill()
        if _alive(pid):
            _kill_by_pid(pid)  # cleanup only


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Objects")
def test_a_hard_killed_worker_takes_blender_with_it_on_windows(tmp_path, monkeypatch):
    """TerminateProcess (Task Manager, a killed console) runs no Python at all: the Job Object, closed by the kernel
    with the worker's last handle, ends Blender (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)."""
    parent, pid = _stand_in_worker(tmp_path, monkeypatch, use_job=True, exit_now=False)
    try:
        parent.kill()  # TerminateProcess: no atexit, no finally
        parent.wait(30)
        assert _wait_until(lambda: not _alive(pid)), "Blender outlived the hard-killed worker"
    finally:
        if parent.poll() is None:
            parent.kill()
        if _alive(pid):
            _kill_by_pid(pid)  # cleanup only


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_a_group_the_worker_may_not_signal_is_not_an_error(monkeypatch):
    def denied(pgid, sig):
        raise PermissionError(1, "not permitted")

    monkeypatch.setattr(render_runner.os, "killpg", denied)
    render_runner._kill_tree(SimpleNamespace(pid=1))


def test_a_result_over_the_cap_is_refused_with_a_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(render_runner, "MAX_RESULT_BYTES", 10)
    f = failure(tmp_path)
    assert (f.reason, f.retryable) == ("bad_output", False)
    assert "smaller --chunk" in f.detail


def test_two_chunks_of_one_scene_download_the_archive_once(tmp_path):
    s = Setup(tmp_path)
    s()
    s(Job("j2", s.job.input_sha256, MODEL, "blender-v1", s.job.context_sha256))
    assert s.fetches == 1
