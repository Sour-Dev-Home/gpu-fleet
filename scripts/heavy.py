#!/usr/bin/env python3
"""The memory gate (ADR 0122): runs one heavy step when the PC has room for it.

    scripts/heavy <step> [--max-wait-min N] -- <command...>

Admits the step when `free - reserve - warming costs >= cost`, otherwise waits and says why once a minute. After
--max-wait-min (default 20) it exits 75 and prints how to send the step to the laptop. Costs: observability/step-costs.json.
Stdlib only, so it runs as `python scripts/heavy.py` or `uv run`.

Environment: FLEET_GATE_RESERVE_GB (default 4), FLEET_GATE_DIR (ledger folder; default %LOCALAPPDATA%/fleet/gate).
Test hooks, live only with FLEET_GATE_TEST=1: FLEET_GATE_TEST_FREE_MB, _POLL_S, _HOLD_MS, _SHUTDOWN_LOG.
"""

import contextlib
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COSTS_FILE = ROOT / "observability" / "step-costs.json"
WARMUP_S = 180
EXIT_TIMEOUT = 75
EXIT_USAGE = 2


def load_doc():
    return json.loads(COSTS_FILE.read_text(encoding="utf-8"))


def load_costs():
    return load_doc()["steps"]


def machine_name():
    """This machine's name for the per-machine costs (ADR 0130): FLEET_MACHINE if set, else the host name, lowercased."""
    return (os.environ.get("FLEET_MACHINE", "").strip() or socket.gethostname()).lower()


def step_cost(doc, step, machine):
    """A step's cost in MB for `machine` (ADR 0130): the machine's own number in the `machines` map if there is one,
    else the highest number known for the step, from the top level or any machine. None if no one knows the step.
    Until a step is measured on a machine, that machine takes the biggest known figure (the safe side)."""
    machines = {k.lower(): v for k, v in (doc.get("machines") or {}).items()}
    own = (machines.get(machine.lower()) or {}).get(step)
    if own is not None:
        return int(own)
    known = [int(m[step]) for m in machines.values() if step in m]
    if step in doc.get("steps", {}):
        known.append(int(doc["steps"][step]["cost_mb"]))
    return max(known) if known else None


# ---- the machine ----

_warned_hooks = False


def hook_value(name):
    """A FLEET_GATE_TEST_<name> value, only when FLEET_GATE_TEST=1 is set too, so a stray variable cannot fake the
    machine in real use. Says so once on stderr whenever a hook is read."""
    global _warned_hooks
    if os.environ.get("FLEET_GATE_TEST") != "1":
        return None
    value = os.environ.get(f"FLEET_GATE_TEST_{name}")
    if value and not _warned_hooks:
        _warned_hooks = True
        print(
            "heavy: test hook active (FLEET_GATE_TEST=1); not for real use",
            file=sys.stderr,
            flush=True,
        )
    return value or None


def _kernel32():
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return k32


def free_mb():
    """Available physical memory in MB (AvailPhys: the same counter as measure-step's Available MBytes, standby
    included). One function, so tests replace it (FLEET_GATE_TEST_FREE_MB)."""
    fake = hook_value("FREE_MB")
    if fake:
        return int(float(fake))
    if sys.platform == "win32":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        st = MemoryStatus()
        st.dwLength = ctypes.sizeof(st)
        if not ctypes.WinDLL("kernel32", use_last_error=True).GlobalMemoryStatusEx(
            ctypes.byref(st)
        ):
            raise OSError("GlobalMemoryStatusEx failed")
        return int(st.ullAvailPhys // (1024 * 1024))
    with open("/proc/meminfo", encoding="utf-8") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    raise OSError("no memory reading on this OS")


def pid_alive(pid):
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = _kernel32()
        handle = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: it exists
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def proc_start(pid):
    """The process creation time as an int (FILETIME on Windows, /proc stat field 22 elsewhere); None if unreadable.
    With the pid it tells a live entry from a recycled pid."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            k32 = _kernel32()
            handle = k32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                return None
            try:
                t = [wintypes.FILETIME() for _ in range(4)]
                if not k32.GetProcessTimes(handle, *(ctypes.byref(x) for x in t)):
                    return None
                return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
            finally:
                k32.CloseHandle(handle)
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8") as f:
            return int(
                f.read().rpartition(")")[2].split()[19]
            )  # field 22; fields 1-2 end at the ")"
    except (OSError, ValueError, IndexError):
        return None


# ---- the ledger ----


class LockTimeout(TimeoutError):
    """The ledger lock stayed held past the caller's deadline."""


def gate_dir():
    d = os.environ.get("FLEET_GATE_DIR")
    if d:
        return Path(d)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "state")
    return Path(base) / "fleet" / "gate"


def _try_lock(f):
    if sys.platform == "win32":
        import msvcrt

        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(f):
    if sys.platform == "win32":
        import msvcrt

        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def ledger_lock(d, deadline=None, on_wait=None):
    """An exclusive OS lock on a side file; held for one read-modify-write. The OS frees it if the holder dies.
    Waits until `deadline` (time.monotonic) and then raises LockTimeout; `on_wait()` is called once a minute while blocked."""
    d.mkdir(parents=True, exist_ok=True)
    f = open(d / "admitted.lock", "a+b")  # noqa: SIM115
    try:
        next_note = 0.0
        while True:
            try:
                _try_lock(f)
                break
            except OSError:
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    raise LockTimeout("the ledger lock stayed held") from None
                if on_wait and now >= next_note:
                    on_wait()
                    next_note = now + 60
                time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(f)
    finally:
        f.close()


def _read(d):
    """(entries whose process is still the one that wrote them, whether any were dropped)."""
    p = d / "admitted.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], False
    if not isinstance(raw, list):
        return [], True
    alive = []
    for e in raw:
        if not isinstance(e, dict) or not pid_alive(e.get("pid", -1)):
            continue
        started = e.get("started")
        if started is not None and proc_start(e["pid"]) not in (None, started):
            continue  # the pid was reused by another process
        alive.append(e)
    return alive, len(alive) != len(raw)


def read_ledger(d):
    """Entries whose process is still alive."""
    return _read(d)[0]


def write_ledger(d, entries):
    tmp = d / "admitted.json.tmp"
    tmp.write_text(json.dumps(entries, indent=1), encoding="utf-8")
    os.replace(tmp, d / "admitted.json")


def warming_mb(entries, now):
    return sum(int(e["cost_mb"]) for e in entries if now - float(e["admitted_at"]) < WARMUP_S)


def reserve_mb():
    return int(float(os.environ.get("FLEET_GATE_RESERVE_GB", "4")) * 1024)


def lock_note():
    say(
        "heavy: waiting for the ledger lock (another gate holds it; a build-server shutdown can take 30 s)"
    )


def try_admit(d, step, cost, deadline=None):
    """Under the lock: admit (write our entry) or report why not. Returns (admitted, free, reserve, warming)."""
    with ledger_lock(d, deadline, lock_note):
        entries, dropped = _read(d)
        now = (
            time.time()
        )  # wall clock: admitted_at is compared across processes, which monotonic() does not allow
        free, reserve, warming = free_mb(), reserve_mb(), warming_mb(entries, now)
        if free - reserve - warming < cost:
            if dropped:
                write_ledger(d, entries)  # persists the dropped dead entries
            return False, free, reserve, warming
        hold = hook_value("HOLD_MS")
        if hold:  # test hook: widen the window between deciding and writing
            time.sleep(int(hold) / 1000)
        entries.append(
            {
                "pid": os.getpid(),
                "step": step,
                "cost_mb": cost,
                "admitted_at": now,
                "started": proc_start(os.getpid()),
            }
        )
        write_ledger(d, entries)
        return True, free, reserve, warming


def release(d, then=None, deadline=None):
    """Remove our entry. `then(entries)` runs under the same lock, with the entries that remain."""
    with ledger_lock(d, deadline, lock_note):
        entries = [e for e in read_ledger(d) if e.get("pid") != os.getpid()]
        write_ledger(d, entries)
        if then:
            then(entries)


# ---- C# builds ----

_M_FLAG = re.compile(r"^(--?|/)(m|maxcpucount)(:\d+|=\d+)?$", re.IGNORECASE)


def dotnet_args(cmd):
    """Adds -m:4 -nodeReuse:false to `dotnet build|test|restore` that names no -m. The shared compiler stays on."""
    if (
        len(cmd) < 2
        or Path(cmd[0]).stem.lower() != "dotnet"
        or cmd[1].lower() not in ("build", "test", "restore")
    ):
        return cmd
    head = cmd[: cmd.index("--")] if "--" in cmd else cmd
    if any(_M_FLAG.match(a) for a in head):
        return cmd
    extra = ["-m:4"]
    if not any(
        a.lower().startswith(("-nodereuse", "--nodereuse", "/nodereuse", "-nr:", "--nr:", "/nr:"))
        for a in head
    ):
        extra.append("-nodeReuse:false")
    return [*cmd[:2], *extra, *cmd[2:]]


def shutdown_build_server(entries):
    """After a dotnet step: stop the shared compiler, only if no other dotnet step is left in the ledger. Runs under
    the ledger lock (no gated dotnet step can start meanwhile), so it is capped at 30 s."""
    if any(e.get("step") == "dotnet" for e in entries):
        return
    log = hook_value("SHUTDOWN_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write("dotnet build-server shutdown\n")
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            ["dotnet", "build-server", "shutdown"], capture_output=True, timeout=30, check=False
        )


# ---- main ----


def say(msg):
    print(msg, file=sys.stderr, flush=True)


def overflow_hint(step, cost):
    say(
        f"heavy: no room for '{step}' ({cost} MB) after the wait. Send it to the laptop as an agent job (ADR 0117):\n"
        "  uv run --project broker fleet-agent submit brief.md --profile <profile> --base <40-hex commit>\n"
        "  uv run --project broker fleet-agent wait <job id>"
    )


def parse(argv):
    """step [--max-wait-min N] [--] command... (PowerShell drops the first `--`, so it is optional here)."""
    if not argv or argv[0].startswith("-"):
        return None
    step, wait, rest = argv[0], 20.0, argv[1:]
    if rest[:1] == ["--max-wait-min"]:
        try:
            wait = float(rest[1])
        except (IndexError, ValueError):
            return None
        rest = rest[2:]
    if rest[:1] == ["--"]:
        rest = rest[1:]
    return (step, wait, rest) if rest else None


class NoBash(Exception):
    """A .sh step on Windows with no Git Bash to run it."""


def find_bash(path=None, platform=sys.platform):
    """Git Bash on Windows. `bash` on the PATH is often System32's WSL launcher or a Store stub, so those are skipped.
    With `path` given, only that PATH is searched; otherwise PATH and the usual Git for Windows folders."""
    exe = "bash.exe" if platform == "win32" else "bash"
    dirs = (path if path is not None else os.environ.get("PATH", "")).split(os.pathsep)
    if path is None:
        for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                sub = ("Programs", "Git") if var == "LOCALAPPDATA" else ("Git",)
                dirs.append(str(Path(base, *sub, "bin")))
    for dirname in dirs:
        if not dirname:
            continue
        low = dirname.replace("\\", "/").lower()
        if "/windows/system32" in low or "/windows/sysnative" in low or "windowsapps" in low:
            continue
        candidate = Path(dirname) / exe
        if candidate.is_file():
            return str(candidate)
    return None


def with_shell(cmd, platform=sys.platform, finder=find_bash):
    """Windows cannot start a .sh directly (WinError 193): run it with Git Bash. A bare `bash`/`sh` is Git Bash too:
    CreateProcess would resolve it to System32's bash, which is WSL. An explicit path to a bash is left alone."""
    if platform != "win32":
        return cmd
    first = cmd[0].lower()
    is_script = first.endswith(".sh")
    is_bare_shell = first in ("bash", "bash.exe", "sh", "sh.exe")
    if is_script or is_bare_shell:
        bash = finder()
        if not bash:
            raise NoBash(
                "heavy: cannot run a bash/.sh step on Windows: no Git Bash found (System32's WSL bash and Store stubs "
                "are skipped). Install Git for Windows or put its bin folder on PATH."
            )
        return [bash, *cmd[1:]] if is_bare_shell else [bash, *cmd]
    return cmd


def main(argv):
    parsed = parse(argv)
    if parsed is None:
        say("usage: heavy <step> [--max-wait-min N] -- <command...>")
        return EXIT_USAGE
    step, wait_min, cmd = parsed
    doc = load_doc()
    costs = doc["steps"]
    if step not in costs:
        say(
            f"heavy: unknown step '{step}'. Known: {', '.join(sorted(costs))}. Measure a new step first (runbook, ADR 0122)."
        )
        return EXIT_USAGE
    try:
        cmd = with_shell(dotnet_args(cmd) if step == "dotnet" else cmd)
    except NoBash as e:
        say(str(e))
        return EXIT_USAGE
    cost = step_cost(doc, step, machine_name())
    d = gate_dir()
    poll = float(hook_value("POLL_S") or "5")
    # monotonic is right here: the deadline is this process's own. Ledger times (admitted_at) stay wall-clock.
    deadline = time.monotonic() + wait_min * 60
    next_line = 0.0
    while True:
        try:
            ok, free, reserve, warming = try_admit(d, step, cost, deadline)
        except LockTimeout:
            overflow_hint(step, cost)
            return EXIT_TIMEOUT
        if ok:
            break
        now = time.monotonic()
        if now >= deadline:
            overflow_hint(step, cost)
            return EXIT_TIMEOUT
        if now >= next_line:
            say(
                f"heavy: waiting: {free} MB free, {reserve} MB reserve, {warming} MB warming, needs {cost} MB"
            )
            next_line = now + 60
        time.sleep(poll)
    code = 1
    try:
        code = subprocess.run(cmd, check=False).returncode
    except FileNotFoundError:
        say(f"heavy: command not found: {cmd[0]}")
        code = 127
    except OSError as e:
        say(f"heavy: cannot start {cmd[0]}: {e}")
        code = 126
    except KeyboardInterrupt:
        code = 130
    finally:
        try:
            release(d, shutdown_build_server if step == "dotnet" else None, time.monotonic() + 60)
        except (
            OSError
        ) as e:  # never mask the child's exit code; a dead pid's entry is dropped by the next gate
            say(f"heavy: could not release the ledger entry ({type(e).__name__}: {e})")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
