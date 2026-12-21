"""Long-lived subprocesses of the agent runner (claude, the hand-back checks, local builds): their own process group,
inside the worker's Job Object on Windows, killed as a tree at their time limit or when the worker exits now. Built
on the shared tree kill (fleet_worker.proc.kill_tree) and the render runner's live registry and Job Object (ADR 0094),
so cli.Stopper's exit-now path stops these too. Their output is `derived`: returned to the caller, never logged."""

import os
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ..proc import kill_tree
from ..render.runner import _LIVE, _LIVE_LOCK, WAIT_SLICE_SECONDS, _contain
from . import jobmem

DRAIN_SECONDS = 10.0  # after a kill, how long to wait for pipes a grandchild may still hold


@dataclass(frozen=True)
class Ran:
    returncode: int | None  # None: killed at the time limit
    stdout: str
    stderr: str
    timed_out: bool


def _group() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def run_to_file(
    cmd: Sequence[str], cwd: Path, env: dict[str, str], seconds: float, log_path: Path
) -> int | None:
    """Run with stdout and stderr into `log_path`; the exit code, or None when killed at the time limit."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(list(cmd), cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log_file,
                                stderr=subprocess.STDOUT, **_group())  # fmt: skip
        _contain(proc, Path(cmd[0]).name)
        # after _contain: the job's own Job Object nests in the worker's (ADR 0137)
        jobmem.register(proc)

        def stop() -> None:
            if proc.poll() is None:
                kill_tree(proc)

        with _LIVE_LOCK:
            _LIVE[proc] = stop
        deadline = time.monotonic() + seconds
        try:
            while True:
                try:
                    return proc.wait(max(0.0, min(WAIT_SLICE_SECONDS, deadline - time.monotonic())))
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        kill_tree(proc)
                        proc.wait()
                        return None
        finally:
            if proc.poll() is None:
                kill_tree(proc)
                proc.wait()
            with _LIVE_LOCK:
                _LIVE.pop(proc, None)


def run_command(
    cmd: Sequence[str], stdin_text: str, cwd: Path | None, env: dict[str, str], seconds: float
) -> Ran:
    proc = subprocess.Popen(
        list(cmd), cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", **_group(),
    )  # fmt: skip
    _contain(proc, Path(cmd[0]).name)
    # after _contain: the job's own Job Object nests in the worker's (ADR 0137)
    jobmem.register(proc)

    def stop() -> None:
        if proc.poll() is None:
            kill_tree(proc)

    with _LIVE_LOCK:
        _LIVE[proc] = stop
    deadline = time.monotonic() + seconds
    pending: str | None = stdin_text  # communicate() takes the input on its first call only
    try:
        while True:
            left = deadline - time.monotonic()
            try:
                out, err = proc.communicate(
                    pending, timeout=max(0.0, min(WAIT_SLICE_SECONDS, left))
                )
                return Ran(proc.returncode, out or "", err or "", False)
            except subprocess.TimeoutExpired:
                pending = None
                if time.monotonic() >= deadline:
                    kill_tree(proc)
                    try:
                        out, err = proc.communicate(timeout=DRAIN_SECONDS)
                    except subprocess.TimeoutExpired:
                        out, err = "", ""
                    return Ran(None, out or "", err or "", True)
    finally:
        if proc.poll() is None:
            kill_tree(proc)
            proc.wait()
        with _LIVE_LOCK:
            _LIVE.pop(proc, None)
