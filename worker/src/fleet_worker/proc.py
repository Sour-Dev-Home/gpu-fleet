"""Process helpers shared by the render runner and the agent transport: stop a child together with everything it
started (scp starts ssh, a wrapper starts Blender). Never by name."""

import os
import signal
import subprocess


def kill_tree(proc: subprocess.Popen) -> None:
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


def run_tree(
    argv: list[str],
    capture_output: bool = True,
    text: bool = True,
    timeout: float | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess:
    """subprocess.run, except a timeout kills the whole process tree, not just the child (subprocess.run leaves
    a grandchild such as ssh running). Raises subprocess.TimeoutExpired like subprocess.run."""
    if os.name == "nt":
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        group = {"start_new_session": True}
    pipe = subprocess.PIPE if capture_output else None
    proc = subprocess.Popen(
        argv, stdin=subprocess.DEVNULL, stdout=pipe, stderr=pipe, text=text, **group
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        proc.communicate()
        raise
    except BaseException:
        kill_tree(proc)
        proc.wait()
        raise
    if check and proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, argv, out, err)
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)
