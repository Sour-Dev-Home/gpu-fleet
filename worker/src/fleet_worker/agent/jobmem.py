"""The private resident memory of an agent job's processes, for admission (ADR 0137).

Parent links cannot find a job's processes (Git Bash starts native programs through a short-lived process, so a
job's pytest or dotnet has a dead parent: ADR 0133), so membership is recorded at launch.

- Windows: one Job Object per job id, nested in the worker's (the process joins the worker's job first, in
  `_contain`, then this one). Descendants join it whatever happens to their parent. Memory: the pids from
  JobObjectBasicProcessIdList, each one's PrivateWorkingSetSize.
- Linux: every launch starts a new session, so the job records the session ids. Memory: RssAnon of every process
  whose session is one of them.

Shared pages are left out, so the same page is never subtracted twice. Stdlib only. A process launched with no job
bound (preflight, the clean-up on the loop thread) is not tracked."""

import contextlib
import logging
import os
import subprocess
import sys
import threading
from collections.abc import Iterable, Iterator

log = logging.getLogger(__name__)

_MB = 1024 * 1024
_local = threading.local()  # .job_id: the job the current thread runs
_lock = threading.Lock()
_jobs: dict[
    str, object
] = {}  # job id -> a Job Object handle (Windows) or {session id: its leader's start time} (Linux)
_PROC = "/proc"  # tests point it at a fake tree

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    _kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
    ]  # fmt: skip
    _kernel32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    _kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    _ASSIGN_ACCESS = 0x0100 | 0x0001  # PROCESS_SET_QUOTA | PROCESS_TERMINATE, as _contain
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
    _MAX_PIDS = 4096

    class _PidList(ctypes.Structure):
        _fields_ = [
            ("NumberOfAssignedProcesses", wintypes.DWORD),
            ("NumberOfProcessIdsInList", wintypes.DWORD),
            ("ProcessIdList", ctypes.c_size_t * _MAX_PIDS),
        ]

    class _MemoryCountersEx2(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            *((name, ctypes.c_size_t) for name in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
                "PrivateUsage", "PrivateWorkingSetSize",
            )),
            ("SharedCommitUsage", ctypes.c_uint64),
        ]  # fmt: skip


def current_job() -> str | None:
    return getattr(_local, "job_id", None)


@contextlib.contextmanager
def bind(job_id: str) -> Iterator[None]:
    """Processes this thread launches through agent.proc belong to `job_id` until the block ends; then the job's
    tracking (its Job Object handle) is released."""
    _local.job_id = job_id
    try:
        yield
    finally:
        _local.job_id = None
        release(job_id)


def register(proc: subprocess.Popen) -> None:
    """Add a just-launched process to the current job's tracking. Nothing is bound: nothing is tracked. Best effort:
    a failure leaves the job undercounted, and admission then holds more, never less."""
    job_id = current_job()
    if job_id is None:
        return
    try:
        if sys.platform == "win32":
            _register_windows(job_id, proc)
        else:
            _register_linux(job_id, proc)
    except Exception:  # the child is launched and contained already: nothing may escape from here
        log.warning("could not track a process of job %s for admission", job_id, exc_info=True)


def release(job_id: str) -> None:
    with _lock:
        entry = _jobs.pop(job_id, None)
        if entry is not None and sys.platform == "win32":
            # Under the lock: a read holds it too, and handle values are reused at once after a close, so a read
            # after this close could otherwise see another job's processes.
            _kernel32.CloseHandle(entry)


def in_use(job_id: str) -> int | None:
    """MB of private resident memory the job's processes use now; None when the job has no tracked process or the
    read fails (the caller then holds the job's full peak)."""
    return in_use_many([job_id])[job_id]


def in_use_many(job_ids: Iterable[str]) -> dict[str, int | None]:
    """`in_use` for several jobs from one pass (one scan of /proc on Linux)."""
    ids = list(job_ids)
    try:
        return _read_windows_jobs(ids) if sys.platform == "win32" else _read_linux_jobs(ids)
    except Exception:  # noqa: BLE001 - an unreadable read holds the full peak
        return dict.fromkeys(ids)


# ---- Windows ----


def _read_windows_jobs(job_ids: list[str]) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for job_id in job_ids:
        # The lock is held across the read (milliseconds) so release() cannot close the handle under it.
        with _lock:
            handle = _jobs.get(job_id)
            try:
                out[job_id] = None if handle is None else _read_windows(handle) // _MB  # type: ignore[arg-type]
            except (OSError, ValueError):
                out[job_id] = None
    return out


def _register_windows(job_id: str, proc: subprocess.Popen) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            job = _kernel32.CreateJobObjectW(None, None)
            if not job:
                raise ctypes.WinError(ctypes.get_last_error())
            _jobs[job_id] = job
    handle = _kernel32.OpenProcess(_ASSIGN_ACCESS, False, proc.pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        # After _contain put it in the worker's job: this nests the per-job job inside it (Windows 8+).
        if not _kernel32.AssignProcessToJobObject(job, handle):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _kernel32.CloseHandle(handle)


def _read_windows(job: int) -> int:
    pids = _PidList()
    if not _kernel32.QueryInformationJobObject(
        job, _JOB_OBJECT_BASIC_PROCESS_ID_LIST, ctypes.byref(pids), ctypes.sizeof(pids), None
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    total = 0
    for i in range(pids.NumberOfProcessIdsInList):
        handle = _kernel32.OpenProcess(
            _PROCESS_QUERY_LIMITED_INFORMATION, False, pids.ProcessIdList[i]
        )
        if not handle:
            continue  # gone since the list: it uses nothing (an undercount only holds more)
        try:
            counters = _MemoryCountersEx2()
            counters.cb = ctypes.sizeof(counters)
            if _kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                total += counters.PrivateWorkingSetSize
        finally:
            _kernel32.CloseHandle(handle)
    return total


# ---- Linux ----


def _stat_fields(pid: int | str) -> tuple[int, int]:
    """(session id, start time) of a process, from /proc/<pid>/stat. Raises OSError, ValueError or IndexError."""
    with open(f"{_PROC}/{pid}/stat", encoding="utf-8", errors="replace") as f:
        stat = f.read()
    # "pid (comm) state ppid pgrp session ...": comm may hold spaces and parentheses; field 22 is the start time
    rest = stat[stat.rindex(")") + 2 :].split()
    return int(rest[3]), int(rest[19])


def _register_linux(job_id: str, proc: subprocess.Popen) -> None:
    # start_new_session: the session id is the pid. Its start time tells it from a later process that reuses the pid.
    _session, started = _stat_fields(proc.pid)
    with _lock:
        sessions = _jobs.setdefault(job_id, {})
        assert isinstance(sessions, dict)
        sessions[proc.pid] = started


def _read_linux_jobs(job_ids: list[str]) -> dict[str, int | None]:
    """One scan of /proc for all the jobs. A session id counts only while its registered leader is alive with the
    same start time: a pid reused by a newer process, most likely another job's launch, would otherwise be counted
    under two jobs. A session whose leader is gone or replaced is forgotten, so a later reuse of its number cannot
    match; members a dead leader left behind are then held at the full peak (stricter, ADR 0137). Race-free: a
    session is registered after its leader has exec'd, and `tracked` is snapshotted before the scan."""
    with _lock:
        tracked = {j: dict(e) for j in job_ids if isinstance(e := _jobs.get(j), dict)}
    wanted = {sid for sessions in tracked.values() for sid in sessions}
    members: dict[int, int] = {}  # session id -> bytes of RssAnon of its live members
    leader_started: dict[int, int] = {}
    for name in os.listdir(_PROC):
        if not name.isdigit():
            continue
        try:
            session, started = _stat_fields(name)
            if session not in wanted:
                continue
            rss = 0
            with open(f"{_PROC}/{name}/status", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("RssAnon:"):
                        rss = int(line.split()[1]) * 1024
                        break
        except (OSError, ValueError, IndexError):
            continue  # exited while we looked
        if int(name) == session:
            leader_started[session] = started
        members[session] = members.get(session, 0) + rss
    out: dict[str, int | None] = dict.fromkeys(job_ids)
    forget: list[tuple[str, int, int]] = []
    for job_id, sessions in tracked.items():
        total = 0
        for sid, started in sessions.items():
            # Only the registered leader, alive with the same start time, proves the members are this job's own;
            # without it (exited, or its pid reused) the session is forgotten and its members held at full peak.
            if leader_started.get(sid) == started:
                total += members.get(sid, 0)
            else:
                forget.append((job_id, sid, started))
        out[job_id] = total // _MB
    with _lock:
        for job_id, sid, started in forget:
            sessions = _jobs.get(job_id)
            if isinstance(sessions, dict) and sessions.get(sid) == started:
                del sessions[sid]
    return out
