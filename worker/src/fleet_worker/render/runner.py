"""The `render` runner (blender-v1, ADR 0094): one chunk of a Blender animation in, a zip of its frames out.

  1. The context (render-chunk-v1) names the frame range, the .blend inside the archive and, optionally, a scene.
     The job's model (blender-<version>) names the Blender build; `provision` returns its command.
  2. The archive comes through the input cache (downloaded once per machine, hash-checked) and is extracted into a
     fresh temp dir, refusing any path outside it.
  3. Blender runs headless with -Y, so the file's own scripts never run; the device choice is a --python-expr
     written here: OPTIX, CUDA, HIP, then CPU. A GPU run that fails (a nonzero exit, or a frame missing or empty)
     runs again on the CPU, once, in the time left. Blender never sees a
     FLEET_* variable (the worker token lives there).
  4. Every frame must exist and be non-empty; the zip holds frames/frame_NNNNN.<ext> and manifest.json.
Blender's output goes to the worker log at debug level (Cycles prints a line per sample update); on a failure its
last LOG_TAIL lines are logged as warnings. /fail gets codes and counts only (JobFailed), never Blender's text."""

import atexit
import collections
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import tarfile
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path

from ..loop import JobFailed, Runner
from ..protocol import Job
from .blender import RenderUnavailable, model_name
from .chunk import MAX_RESULT_BYTES, PROMPT_VERSION, RESULT_SCHEMA, BadChunk, Chunk, parse_chunk
from .extract import UnsafeArchive, extract_tar
from .input_cache import InputCache

log = logging.getLogger(__name__)

TEMP_PREFIX = "fleet-render-"
JOB_TIME_LIMIT_SECONDS = (
    6 * 3600.0
)  # a stalled GPU driver must not hold a heartbeated lease for ever
LOG_TAIL = 20
READER_JOIN_SECONDS = (
    5.0  # after the tree is killed the output closes at once; this only bounds a stray holder
)
FORCE_CPU = "FLEET_RENDER_FORCE_CPU"
_DEVICE = "FLEET_DEVICE="
_MOVIE = re.compile(r"frame_\d+-\d+\.[A-Za-z0-9]+")
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)

# Runs inside Blender after the file is loaded (it is not part of the file, so -Y does not block it). The Cycles
# preferences calls are verified on the CPU path by the opt-in smoke test; the GPU path by the maintainer's run.
DEVICE_EXPR = """
import os
import bpy
def _fleet_pick():
    if os.environ.get("FLEET_RENDER_FORCE_CPU") == "1":
        return "CPU"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA", "HIP"):
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        if [d for d in prefs.get_devices_for_type(kind) if d.type == kind]:
            for d in prefs.devices:
                d.use = d.type == kind
            return kind
    return "CPU"
_fleet_kind = _fleet_pick()
for _fleet_scene in bpy.data.scenes:
    _fleet_scene.cycles.device = "CPU" if _fleet_kind == "CPU" else "GPU"
print("FLEET_DEVICE=" + _fleet_kind, flush=True)
"""


def blender_args(blend: Path, out: Path, chunk: Chunk) -> list[str]:
    """Order matters: Blender runs its arguments in order, and -o, -s, -e act on the active scene, so -S comes
    first and -a last."""
    scene = ["-S", chunk.scene] if chunk.scene is not None else []
    return [
        "-b", "-noaudio", "--factory-startup", "-Y", str(blend), *scene,
        "--python-expr", DEVICE_EXPR,
        "-o", str(out / "frame_#####"), "-s", str(chunk.start), "-e", str(chunk.end), "-a",
    ]  # fmt: skip


def _blender_env(force_cpu: bool) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FLEET_")}
    if force_cpu:
        env[FORCE_CPU] = "1"
    return env


# Every Blender this process has running, with the call that stops its tree (I2, ADR 0094). The worker's exit-now
# path (cli.Stopper) and the interpreter's exit kill them: os._exit runs no finally, and a child in its own process
# group no longer gets the console's Ctrl+C. RLock: a signal handler can run on a thread that already holds it.
_LIVE: dict[subprocess.Popen, Callable[[], None]] = {}
_LIVE_LOCK = threading.RLock()
# On Windows a signal handler runs only between waits, so the wait is cut in slices.
WAIT_SLICE_SECONDS = 0.5
_USE_JOB = os.name == "nt"


def kill_live() -> None:
    """Kill the tree of every Blender still running, by PID, never by name. A finished one is skipped: its PID may
    belong to another process by now."""
    with _LIVE_LOCK:
        stops = list(_LIVE.values())
    for stop in stops:
        try:
            stop()
        # The exit path must go on to the next child and to the exit itself.
        except Exception:
            log.warning("could not stop a blender process", exc_info=True)


atexit.register(kill_live)


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _BasicLimit(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [
            (name, ctypes.c_uint64)
            for name in ("Read", "Write", "Other", "ReadBytes", "WriteBytes", "OtherBytes")
        ]

    class _ExtendedLimit(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BasicLimit),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _JOB_EXTENDED_LIMIT_INFORMATION = 9
    _KILL_ON_JOB_CLOSE = 0x2000
    _PROCESS_SET_QUOTA_AND_TERMINATE = 0x0100 | 0x0001
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    ]  # fmt: skip
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

# This process's one Job Object; the kernel closes it, and kills its members, at our exit.
_job: list[int] = []


def _job_handle() -> int:
    if not _job:
        job = _kernel32.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
        if not _kernel32.SetInformationJobObject(
            job, _JOB_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
        ):
            error = ctypes.get_last_error()
            _kernel32.CloseHandle(job)
            raise ctypes.WinError(error)
        _job.append(job)  # never closed by hand: it lives exactly as long as this process
    return _job[0]


def _contain(proc: subprocess.Popen) -> None:
    """Windows: put the child in this process's Job Object (kill on close), so a worker killed from outside
    (Task Manager, TerminateProcess) takes Blender with it. Best effort: the registry still covers every stop that
    runs Python. A helper Blender starts in its first instant, before this call, stays outside the job."""
    if not _USE_JOB:
        return
    try:
        job = _job_handle()
        # The Popen object holds the child's handle, so this PID cannot belong to another process yet.
        handle = _kernel32.OpenProcess(_PROCESS_SET_QUOTA_AND_TERMINATE, False, proc.pid)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not _kernel32.AssignProcessToJobObject(job, handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            _kernel32.CloseHandle(handle)
    except OSError:
        log.warning("could not tie blender to the worker's lifetime (job object)", exc_info=True)


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill the child and everything it started (a wrapper, a Blender helper): its process group on POSIX, its
    tree by PID on Windows. Never by name."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False
        )
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (
        ProcessLookupError,
        PermissionError,
    ):  # gone already, or not ours to signal: nothing left to stop
        pass


def _run(
    cmd: list[str], env: dict[str, str], seconds: float
) -> tuple[int | None, str | None, list[str]]:
    """(exit code or None on timeout, the device it reported, its last LOG_TAIL lines). The run ends at the time
    limit even if a helper that inherited stdout is still alive: the tree is killed, and the reader is joined
    with a bound."""
    tail: collections.deque[str] = collections.deque(maxlen=LOG_TAIL)
    device: list[str | None] = [None]
    if os.name == "nt":
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        group = {"start_new_session": True}
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env, **group,
    )  # fmt: skip
    _contain(proc)
    timed_out = threading.Event()
    # The timer's kill, the exit path's stop and the cleanup never overlap. RLock: the exit path is a signal handler
    # that can run on this thread while it holds the lock.
    lock = threading.RLock()
    finished = [False]

    def stop() -> None:
        with lock:
            if not finished[0] and proc.poll() is None:
                _kill_tree(proc)

    with _LIVE_LOCK:
        _LIVE[proc] = stop

    def read() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            tail.append(line)
            if line.startswith(_DEVICE):
                device[0] = line[len(_DEVICE) :]
            log.debug("blender: %s", line)

    def kill() -> None:
        with lock:
            if finished[0] or proc.poll() is not None:
                return  # it ended on its own: not a timeout, and its PID is no longer ours
            timed_out.set()
            _kill_tree(proc)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    timer = threading.Timer(seconds, kill)
    timer.daemon = True
    timer.start()
    try:
        while True:
            try:
                rc = proc.wait(WAIT_SLICE_SECONDS)
                break
            except subprocess.TimeoutExpired:
                continue
    finally:
        with lock:
            finished[0] = True
            timer.cancel()
            # the tree is killed only while the child still runs (wait() was interrupted): after it has been
            # reaped, its PID may belong to another process by now
            if proc.poll() is None:
                _kill_tree(proc)
                proc.wait()
        with _LIVE_LOCK:
            _LIVE.pop(proc, None)
        reader.join(timeout=READER_JOIN_SECONDS)
    return (None if timed_out.is_set() else rc), device[0], list(tail)


# Blender's reports for a scene that cannot render on any device: the file's fault, so no CPU rerun and no retry.
# An allow-list, not every "ERROR": GPU driver and memory errors must still reach the CPU fallback.
SCENE_ERRORS = ("Cannot render, no camera", "No camera found in scene")


def _scene_error(tail: list[str]) -> JobFailed | None:
    for line in tail:
        for message in SCENE_ERRORS:
            if message in line:
                return JobFailed("bad_input", f"scene: {message}", retryable=False)
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _collect(out: Path, chunk: Chunk) -> list[tuple[int, Path]]:
    names = sorted(p.name for p in out.iterdir()) if out.is_dir() else []
    if any(_MOVIE.fullmatch(n) for n in names):
        raise JobFailed(
            "bad_input",
            "the .blend writes a movie file: set an image format in its output",
            retryable=False,
        )
    frames = []
    for n in range(chunk.start, chunk.end + 1):
        hits = [name for name in names if name.startswith(f"frame_{n:05d}.")]
        if len(hits) != 1:
            raise JobFailed("bad_output", f"frame {n}: {len(hits)} files", retryable=True)
        path = out / hits[0]
        if path.stat().st_size == 0:
            raise JobFailed("bad_output", f"frame {n} is empty", retryable=True)
        frames.append((n, path))
    return frames


def write_result_zip(frames: list[tuple[int, Path]], manifest: dict, dest: Path) -> None:
    """frames/<name> for each frame (stored: PNG and EXR are compressed already) and manifest.json."""
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_STORED) as z:
        for _, path in frames:
            info = zipfile.ZipInfo(f"frames/{path.name}", date_time=_ZIP_TIME)
            info.external_attr = 0o644 << 16
            with path.open("rb") as src, z.open(info, "w") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        info = zipfile.ZipInfo("manifest.json", date_time=_ZIP_TIME)
        info.external_attr = 0o644 << 16
        z.writestr(info, json.dumps(manifest, sort_keys=True, indent=1) + "\n")


def make_render(
    provision: Callable[[str], Sequence[str]],
    versions: Sequence[str],
    cache: InputCache,
    *,
    clock: Callable[[], float] = time.monotonic,
    limit_seconds: float = JOB_TIME_LIMIT_SECONDS,
    force_cpu: bool = False,
) -> Runner:
    """versions: the pinned Blender versions this worker offers; provision(version) returns that Blender's command
    (cli: the cached binary, downloaded on first use; tests: a fake)."""
    by_model = {model_name(v): v for v in versions}

    def render(
        job: Job,
        keepalive: Callable[[], None],
        /,
        fetch_input: Callable[[Path], None] | None = None,
        fetch_context: Callable[[], bytes] | None = None,
    ) -> bytes:
        if fetch_input is None or fetch_context is None:
            raise JobFailed(
                "bad_input", "no input or context available (S3 mode needed)", retryable=False
            )
        if job.context_sha256 is None:
            raise JobFailed("bad_input", "a render job needs a chunk context", retryable=False)
        version = by_model.get(job.model)
        if version is None:
            raise JobFailed("model_error", "blender version not pinned here", retryable=True)
        try:
            chunk = parse_chunk(fetch_context())
        except BadChunk as e:
            raise JobFailed("bad_input", f"context: {e}", retryable=False) from None
        try:
            cmd = list(provision(version))
        except RenderUnavailable:
            raise JobFailed(
                "model_error", f"blender {version} unavailable here", retryable=True
            ) from None
        archive = cache.get(job.input_sha256, fetch_input)
        started = clock()
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX, ignore_cleanup_errors=True) as tmp:
            scene, out = Path(tmp) / "scene", Path(tmp) / "out"
            try:
                extract_tar(archive, scene, links=False)
            except (UnsafeArchive, tarfile.TarError) as e:
                raise JobFailed(
                    "bad_input", f"archive refused ({type(e).__name__})", retryable=False
                ) from None
            blend = scene / chunk.blend
            if not blend.is_file():
                raise JobFailed("bad_input", "the .blend is not in the archive", retryable=False)
            args = blender_args(blend, out, chunk)
            rc, device, tail = _run([*cmd, *args], _blender_env(force_cpu), limit_seconds)
            if rc is not None and (scene := _scene_error(tail)) is not None:
                for line in tail:
                    log.warning("blender: %s", line)
                raise scene
            frames: list[tuple[int, Path]] | None = None
            if rc is not None and device not in (None, "CPU"):
                # A GPU failure: a nonzero exit, or exit 0 with a frame missing or empty (Cycles can log a device
                # error, out of GPU memory, and still exit 0). A movie output is the file's fault: no CPU run.
                failed = rc != 0
                if not failed:
                    try:
                        frames = _collect(out, chunk)
                    except JobFailed as e:
                        if e.reason != "bad_output":
                            raise
                        failed = True
                if failed:
                    for line in tail:
                        log.warning("blender: %s", line)
                    log.warning("blender failed on %s; rendering again on the CPU", device)
                    shutil.rmtree(out, ignore_errors=True)
                    left = max(1.0, limit_seconds - (clock() - started))
                    rc, device, tail = _run([*cmd, *args], _blender_env(True), left)
                    frames = None
            if rc is None:
                raise JobFailed("timeout", "time limit", retryable=True)
            if rc != 0:
                for line in tail:
                    log.warning("blender: %s", line)
                raise JobFailed("model_error", f"blender exit {rc}", retryable=True)
            if frames is None:
                frames = _collect(out, chunk)
            seconds = clock() - started
            manifest = {
                "schema": RESULT_SCHEMA,
                "blender": version,
                "device": device or "unknown",
                "start": chunk.start,
                "end": chunk.end,
                "scene": chunk.scene,
                "seconds_per_frame": round(seconds / len(frames), 3),
                "frames": [{"frame": n, "file": p.name, "sha256": _sha256(p)} for n, p in frames],
            }
            result = Path(tmp) / "result.zip"
            write_result_zip(frames, manifest, result)
            size = result.stat().st_size
            if size > MAX_RESULT_BYTES:
                raise JobFailed(
                    "bad_output",
                    f"result {size // 1024**2} MiB is over {MAX_RESULT_BYTES // 1024**2} MiB: "
                    "submit with a smaller --chunk",
                    retryable=False,
                )
            return result.read_bytes()

    render.prompt_versions = frozenset({PROMPT_VERSION})
    render.models = frozenset(by_model)
    render.wants_input = True
    render.wants_context = True
    return render
