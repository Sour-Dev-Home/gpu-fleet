"""ADR 0137: the memory of a job's processes is found by launch-time membership, not by parent links."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from fleet_worker.agent import jobmem
from fleet_worker.agent.proc import run_command

HOLD = "b=bytearray(200*1024*1024); b[::4096]=b'x'*len(b[::4096]); import time; time.sleep({s})"


def holder(seconds):
    return [sys.executable, "-c", HOLD.format(s=seconds)]


def run_in_thread(job_id, cmd, seconds=30.0):
    def body():
        with jobmem.bind(job_id):
            run_command(cmd, "", Path.cwd(), dict(os.environ), seconds)

    t = threading.Thread(target=body)
    t.start()
    return t


def wait_for(read, enough, timeout=20.0):
    end = time.monotonic() + timeout
    got = None
    while time.monotonic() < end:
        got = read()
        if got is not None and enough(got):
            return got
        time.sleep(0.2)
    return got


def test_a_launched_process_is_counted_for_its_job():
    t = run_in_thread("jm-1", holder(6))
    try:
        got = wait_for(lambda: jobmem.in_use("jm-1"), lambda mb: mb >= 150)
        assert got is not None and got >= 150
    finally:
        t.join()
    assert jobmem.in_use("jm-1") is None  # released when the job ends


def test_a_grandchild_started_by_the_child_is_counted():
    spawn = (
        "import subprocess,sys;"
        f"subprocess.run([sys.executable,'-c',{HOLD.format(s=6)!r}])"  # the parent waits: both are alive
    )
    t = run_in_thread("jm-2", [sys.executable, "-c", spawn])
    try:
        got = wait_for(lambda: jobmem.in_use("jm-2"), lambda mb: mb >= 150)
        assert got is not None and got >= 150
    finally:
        t.join()


@pytest.mark.skipif(sys.platform != "win32", reason="the Job Object reason: a dead parent")
def test_a_grandchild_whose_parent_has_exited_is_still_counted():
    spawn = (
        "import subprocess,sys;"
        f"subprocess.Popen([sys.executable,'-c',{HOLD.format(s=8)!r}])"  # the parent exits at once
    )
    t = run_in_thread("jm-3", [sys.executable, "-c", spawn])
    try:
        got = wait_for(lambda: jobmem.in_use("jm-3"), lambda mb: mb >= 150)
        assert got is not None and got >= 150
    finally:
        t.join()


def test_a_process_with_no_job_bound_is_not_tracked():
    assert jobmem.current_job() is None
    run_command([sys.executable, "-c", "pass"], "", Path.cwd(), dict(os.environ), 30.0)
    assert jobmem._jobs == {}


def test_an_unknown_job_reads_as_none():
    assert jobmem.in_use("never-bound") is None


def test_register_without_a_bound_job_does_nothing():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        jobmem.register(p)
        assert jobmem._jobs == {}
    finally:
        p.wait()


# ---- findings of the review: pid reuse, handle reuse, call sites ----

LINUX = pytest.mark.skipif(sys.platform == "win32", reason="the Linux path (session ids)")


class Launched:
    def __init__(self, pid):
        self.pid = pid


def fake_proc(root, pid, session, start, rss_mb=0):
    d = root / str(pid)
    d.mkdir(exist_ok=True)
    # after "(comm)": state ppid pgrp session, 15 more fields, then field 22 (start time)
    fields = ["S", "1", str(session), str(session)] + ["0"] * 15 + [str(start)] + ["0"] * 5
    (d / "stat").write_text(f"{pid} (a b) " + " ".join(fields), encoding="utf-8")
    (d / "status").write_text(f"Name:\tx\nRssAnon:\t{rss_mb * 1024} kB\n", encoding="utf-8")


@pytest.fixture
def proc_root(tmp_path, monkeypatch):
    root = tmp_path / "proc"
    root.mkdir()
    monkeypatch.setattr(jobmem, "_PROC", str(root), raising=False)
    monkeypatch.setattr(jobmem, "_jobs", {})
    return root


def register_as(job_id, pid):
    # as register() does for a bound job, without bind(), which releases the job when its block ends
    jobmem._local.job_id = job_id
    try:
        jobmem.register(Launched(pid))
    finally:
        jobmem._local.job_id = None


@LINUX
def test_a_reused_session_id_is_not_counted_under_a_second_job(proc_root):
    fake_proc(proc_root, 100, 100, start=5, rss_mb=300)
    register_as("A", 100)
    # A's session ends; the kernel hands pid 100 to the next launch, job B's, with a new start time
    fake_proc(proc_root, 100, 100, start=99, rss_mb=200)
    register_as("B", 100)
    assert jobmem.in_use_many(["A", "B"]) == {"A": 0, "B": 200}


@LINUX
def test_a_session_whose_leader_has_exited_is_not_counted_and_is_forgotten(proc_root):
    # Without its leader nothing proves the members are the job's own: the job holds its full peak (stricter).
    fake_proc(proc_root, 100, 100, start=5, rss_mb=10)
    register_as("A", 100)
    (
        proc_root / "100" / "stat"
    ).unlink()  # the leader is gone; a member (pid 101) lives on in session 100
    fake_proc(proc_root, 101, 100, start=7, rss_mb=300)
    assert jobmem.in_use("A") == 0
    fake_proc(
        proc_root, 100, 100, start=5, rss_mb=10
    )  # even an identical leader later cannot bring it back
    assert jobmem.in_use("A") == 0


@LINUX
def test_a_reused_session_whose_new_leader_exited_is_not_credited_to_the_old_job(proc_root):
    # Review NEW-1: A's session 100 empties, pid 100 is reused by a new session leader that exits, its child lives on.
    fake_proc(proc_root, 100, 100, start=5, rss_mb=10)
    register_as("A", 100)
    (proc_root / "100" / "stat").unlink()
    fake_proc(
        proc_root, 101, 100, start=9, rss_mb=300
    )  # the stranger's child, in a session numbered 100
    assert jobmem.in_use("A") == 0


@LINUX
def test_an_empty_session_is_forgotten_so_its_number_cannot_match_later(proc_root):
    fake_proc(proc_root, 100, 100, start=5, rss_mb=10)
    register_as("A", 100)
    (proc_root / "100" / "stat").unlink()
    assert jobmem.in_use("A") == 0
    assert jobmem._jobs["A"] == {}
    fake_proc(proc_root, 100, 100, start=99, rss_mb=400)  # a later process reuses the number
    assert jobmem.in_use("A") == 0


@LINUX
def test_one_scan_of_proc_serves_every_job(proc_root, monkeypatch):
    for pid in (100, 200, 300):
        fake_proc(proc_root, pid, pid, start=pid, rss_mb=10)
        register_as(f"J{pid}", pid)
    listed = []
    real = os.listdir
    monkeypatch.setattr(os, "listdir", lambda p: listed.append(p) or real(p))
    assert jobmem.in_use_many(["J100", "J200", "J300"]) == {"J100": 10, "J200": 10, "J300": 10}
    assert len(listed) == 1


def test_register_swallows_any_failure(monkeypatch, caplog):
    def boom(job_id, proc):
        raise RuntimeError("not an OSError")

    name = "_register_windows" if sys.platform == "win32" else "_register_linux"
    monkeypatch.setattr(jobmem, name, boom, raising=False)
    with jobmem.bind("jm-boom"):
        jobmem.register(Launched(1))  # must not raise
    assert "could not track" in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="Job Object handles")
def test_a_release_during_a_read_waits_for_it(monkeypatch):
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    outcome = {}
    try:
        jobmem._register_windows("jm-rel", p)

        def during_read(handle):
            t = threading.Thread(target=jobmem.release, args=("jm-rel",))
            t.start()
            t.join(0.5)
            outcome[
                "released_mid_read"
            ] = not t.is_alive()  # the handle must still be open while it is read
            outcome["thread"] = t
            return 0

        monkeypatch.setattr(jobmem, "_read_windows", during_read)
        assert jobmem.in_use("jm-rel") == 0
        outcome["thread"].join(5)
        assert outcome["released_mid_read"] is False
        assert jobmem.in_use("jm-rel") is None  # and it did release afterwards
    finally:
        p.kill()
        p.wait()
        jobmem.release("jm-rel")


@pytest.mark.parametrize("launch", ["run_command", "run_to_file"])
def test_both_launchers_register_their_process(launch, tmp_path):
    from fleet_worker.agent.proc import run_to_file

    def body():
        with jobmem.bind("jm-both"):
            if launch == "run_command":
                run_command(holder(6), "", Path.cwd(), dict(os.environ), 30.0)
            else:
                run_to_file(holder(6), Path.cwd(), dict(os.environ), 30.0, tmp_path / "out.log")

    t = threading.Thread(target=body)
    t.start()
    try:
        got = wait_for(lambda: jobmem.in_use("jm-both"), lambda mb: mb >= 150)
        assert got is not None and got >= 150
    finally:
        t.join()


@pytest.mark.skipif(sys.platform != "win32", reason="Job Object nesting")
def test_a_bound_launch_is_in_the_workers_job_and_in_its_own():
    import ctypes
    from ctypes import wintypes

    from fleet_worker.render.runner import _job_handle

    k = jobmem._kernel32
    k.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]

    def pids_of(job):
        pids = jobmem._PidList()
        k.QueryInformationJobObject(
            job,
            jobmem._JOB_OBJECT_BASIC_PROCESS_ID_LIST,
            ctypes.byref(pids),
            ctypes.sizeof(pids),
            None,
        )
        return [pids.ProcessIdList[i] for i in range(pids.NumberOfProcessIdsInList)]

    t = run_in_thread("jm-nest", holder(8))
    try:
        pids = wait_for(
            lambda: pids_of(jobmem._jobs["jm-nest"]) if "jm-nest" in jobmem._jobs else None, bool
        )
        handle = k.OpenProcess(jobmem._PROCESS_QUERY_LIMITED_INFORMATION, False, pids[0])
        try:
            for job in (_job_handle(), jobmem._jobs["jm-nest"]):
                inside = wintypes.BOOL()
                assert k.IsProcessInJob(handle, job, ctypes.byref(inside))
                assert inside.value
        finally:
            k.CloseHandle(handle)
    finally:
        t.join()
