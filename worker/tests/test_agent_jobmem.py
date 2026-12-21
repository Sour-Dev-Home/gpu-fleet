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
