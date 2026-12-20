#!/usr/bin/env python3
"""The memory gate (ADR 0122): runs one heavy step when the PC has room for it.

    scripts/heavy <step> [--max-wait-min N] -- <command...>

Admits the step when `free - reserve - warming costs >= cost`, otherwise waits and says why once a minute. After
--max-wait-min (default 20) it exits 75 and prints how to send the step to the laptop. Costs: observability/step-costs.json.
Stdlib only, so it runs as `python scripts/heavy.py` or `uv run`.

Environment: FLEET_GATE_RESERVE_GB (default 4), FLEET_GATE_DIR (ledger folder; default %LOCALAPPDATA%/fleet/gate).
Test hooks: FLEET_GATE_TEST_FREE_MB, FLEET_GATE_TEST_POLL_S, FLEET_GATE_TEST_HOLD_MS, FLEET_GATE_TEST_SHUTDOWN_LOG.
"""

import contextlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COSTS_FILE = ROOT / "observability" / "step-costs.json"
WARMUP_S = 180
EXIT_TIMEOUT = 75
EXIT_USAGE = 2


def load_costs():
    return json.loads(COSTS_FILE.read_text(encoding="utf-8"))["steps"]


# ---- the machine ----


def free_mb():
    """Available physical memory in MB. One function, so tests replace it (FLEET_GATE_TEST_FREE_MB)."""
    fake = os.environ.get("FLEET_GATE_TEST_FREE_MB")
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
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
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

        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = ctypes.c_void_p
        handle = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return (
                ctypes.get_last_error() == 5 or k32.GetLastError() == 5
            )  # access denied: it exists
        try:
            code = ctypes.c_ulong()
            if not k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# ---- the ledger ----


def gate_dir():
    d = os.environ.get("FLEET_GATE_DIR")
    if d:
        return Path(d)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "state")
    return Path(base) / "fleet" / "gate"


@contextlib.contextmanager
def ledger_lock(d):
    """An exclusive OS lock on a side file; held for one read-modify-write. The OS frees it if the holder dies."""
    d.mkdir(parents=True, exist_ok=True)
    f = open(d / "admitted.lock", "a+b")  # noqa: SIM115
    try:
        if sys.platform == "win32":
            import msvcrt

            while True:
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if sys.platform == "win32":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        f.close()


def read_ledger(d):
    """Entries whose process is still alive."""
    p = d / "admitted.json"
    try:
        entries = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [e for e in entries if isinstance(e, dict) and pid_alive(e.get("pid", -1))]


def write_ledger(d, entries):
    tmp = d / "admitted.json.tmp"
    tmp.write_text(json.dumps(entries, indent=1), encoding="utf-8")
    os.replace(tmp, d / "admitted.json")


def warming_mb(entries, now):
    return sum(int(e["cost_mb"]) for e in entries if now - float(e["admitted_at"]) < WARMUP_S)


def reserve_mb():
    return int(float(os.environ.get("FLEET_GATE_RESERVE_GB", "4")) * 1024)


def try_admit(d, step, cost):
    """Under the lock: admit (write our entry) or report why not. Returns (admitted, free, reserve, warming)."""
    with ledger_lock(d):
        entries = read_ledger(d)
        now = time.time()
        free, reserve, warming = free_mb(), reserve_mb(), warming_mb(entries, now)
        if free - reserve - warming < cost:
            write_ledger(d, entries)  # persists the dropped dead entries
            return False, free, reserve, warming
        hold = os.environ.get("FLEET_GATE_TEST_HOLD_MS")
        if hold:  # test hook: widen the window between deciding and writing
            time.sleep(int(hold) / 1000)
        entries.append({"pid": os.getpid(), "step": step, "cost_mb": cost, "admitted_at": now})
        write_ledger(d, entries)
        return True, free, reserve, warming


def release(d, then=None):
    """Remove our entry. `then(entries)` runs under the same lock, with the entries that remain."""
    with ledger_lock(d):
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
    if not any(a.lower().startswith(("-nodereuse", "/nodereuse")) for a in head):
        extra.append("-nodeReuse:false")
    return [*cmd[:2], *extra, *cmd[2:]]


def shutdown_build_server(entries):
    """After a dotnet step: stop the shared compiler, only if no other dotnet step is left in the ledger."""
    if any(e.get("step") == "dotnet" for e in entries):
        return
    log = os.environ.get("FLEET_GATE_TEST_SHUTDOWN_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write("dotnet build-server shutdown\n")
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        subprocess.run(
            ["dotnet", "build-server", "shutdown"], capture_output=True, timeout=120, check=False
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


def main(argv):
    parsed = parse(argv)
    if parsed is None:
        say("usage: heavy <step> [--max-wait-min N] -- <command...>")
        return EXIT_USAGE
    step, wait_min, cmd = parsed
    costs = load_costs()
    if step not in costs:
        say(
            f"heavy: unknown step '{step}'. Known: {', '.join(sorted(costs))}. Measure a new step first (runbook, ADR 0122)."
        )
        return EXIT_USAGE
    cost = int(costs[step]["cost_mb"])
    d = gate_dir()
    poll = float(os.environ.get("FLEET_GATE_TEST_POLL_S", "5"))
    deadline = time.monotonic() + wait_min * 60
    next_line = 0.0
    while True:
        ok, free, reserve, warming = try_admit(d, step, cost)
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
    if step == "dotnet":
        cmd = dotnet_args(cmd)
    code = 1
    try:
        code = subprocess.run(cmd, check=False).returncode
    except FileNotFoundError:
        say(f"heavy: command not found: {cmd[0]}")
        code = 127
    except KeyboardInterrupt:
        code = 130
    finally:
        release(d, shutdown_build_server if step == "dotnet" else None)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
