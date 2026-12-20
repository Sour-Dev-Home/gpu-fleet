"""Which agent jobs this worker takes at once (ADR 0130): by predicted memory, up to a ceiling.

Before each lease the worker asks `Admission.admit()`: free memory, minus the reserve, minus the full cost of every
running job that has not yet reached its peak, must cover the next job's predicted peak. A job's peak is its profile's
`peak_step` cost from observability/step-costs.json (the machine's own number, else the highest known) plus the agent's
own process tree. A job has reached its peak once its hand-back checks have run: from then on free memory already
shows it, so its cost is dropped from the sum (the gate's warm-up rule, ADR 0122, stretched to a whole job).
`max_jobs` is a hard ceiling whatever the memory says: every job spends the one Claude subscription.

Stdlib only. The free-memory read is the gate's (scripts/heavy.py): Windows AvailPhys, else /proc/meminfo MemAvailable."""

import json
import logging
import os
import socket
import sys
import threading
from collections.abc import Callable, Mapping
from pathlib import Path

from .profile import Profile

log = logging.getLogger(__name__)

AGENT_TREE_MB = 250  # a Claude process tree at its peak, measured (ADR 0130)
DEFAULT_RESERVE_GB = 4.0  # as on the desktop gate (FLEET_GATE_RESERVE_GB)
DEFAULT_MAX_JOBS = 3
HOLD_POLL_SECONDS = 5.0  # how often a held worker asks again


def free_mb() -> int:
    """Available physical memory in MB: Windows AvailPhys (standby included, the gate's counter), else MemAvailable."""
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


def machine_name(env: Mapping[str, str] | None = None) -> str:
    """The key of this machine in step-costs.json `machines`: FLEET_MACHINE if set, else the host name, lowercase."""
    env = os.environ if env is None else env
    return (env.get("FLEET_MACHINE", "").strip() or socket.gethostname()).lower()


def step_cost(doc: dict, step: str, machine: str) -> int | None:
    """The same rule as scripts/heavy.py: the machine's own number, else the highest known for the step."""
    machines = {k.lower(): v for k, v in (doc.get("machines") or {}).items()}
    own = (machines.get(machine.lower()) or {}).get(step)
    if own is not None:
        return int(own)
    known = [int(m[step]) for m in machines.values() if step in m]
    if step in doc.get("steps", {}):
        known.append(int(doc["steps"][step]["cost_mb"]))
    return max(known) if known else None


def costs_path(env: Mapping[str, str]) -> Path | None:
    """FLEET_STEP_COSTS, else observability/step-costs.json of the checkout this package runs from (an editable
    install); None when neither exists."""
    given = env.get("FLEET_STEP_COSTS", "").strip()
    if given:
        return Path(given)
    guess = Path(__file__).resolve().parents[4] / "observability" / "step-costs.json"
    return guess if guess.is_file() else None


def load_costs(env: Mapping[str, str]) -> dict:
    """The step-costs document, or {} (with a warning) when it cannot be found or read."""
    path = costs_path(env)
    if path is None:
        log.warning(
            "agent admission: no step-costs.json (set FLEET_STEP_COSTS): predicted peaks are the agent tree only"
        )
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning(
            "agent admission: step-costs.json unreadable (%s): predicted peaks are the agent tree only",
            type(e).__name__,
        )
        return {}
    return doc if isinstance(doc, dict) else {}


def reserve_mb(env: Mapping[str, str]) -> int:
    raw = env.get("FLEET_GATE_RESERVE_GB", "").strip()
    try:
        gb = float(raw) if raw else DEFAULT_RESERVE_GB
    except ValueError:
        raise SystemExit(f"fleet-worker: FLEET_GATE_RESERVE_GB is not a number: {raw!r}") from None
    if gb < 0:
        raise SystemExit("fleet-worker: FLEET_GATE_RESERVE_GB is not negative")
    return int(gb * 1024)


class Admission:
    """Thread-safe. The loop calls admit() before a lease, begin() when one arrives and end() when its thread is done;
    the runner calls set_peak() once it knows the job's profile and reached() when the hand-back checks have run."""

    def __init__(
        self,
        profiles: Callable[[], Mapping[str, Profile]],
        *,
        max_jobs: int = DEFAULT_MAX_JOBS,
        reserve_mb: int = int(DEFAULT_RESERVE_GB * 1024),
        free: Callable[[], int] = free_mb,
        costs: dict | None = None,
        machine: str | None = None,
    ) -> None:
        if max_jobs < 1:
            raise ValueError("max_jobs is at least 1")
        self.max_jobs = max_jobs
        self.reserve_mb = reserve_mb
        self._profiles, self._free = profiles, free
        self._costs = costs or {}
        self.machine = machine or machine_name()
        self._machine = self.machine
        self._lock = threading.Lock()
        self._held: dict[str, int] = {}  # job id -> MB not yet reached (0: reached)
        self._state: str | None = None  # the last state logged: "admit", "hold" or "ceiling"
        self._warned: set[str] = set()

    # ---- the prediction ----

    def peak_mb(self, profile: Profile) -> int:
        """The predicted peak of a job on `profile`: its peak_step's cost plus the agent tree."""
        step = profile.peak_step
        cost = step_cost(self._costs, step, self._machine) if step else None
        if step and cost is None and step not in self._warned:
            self._warned.add(step)
            log.warning(
                "agent admission: profile %s peak_step %r is not in step-costs.json: counting the agent tree only",
                profile.name,
                step,
            )
        return (cost or 0) + AGENT_TREE_MB

    def next_peak_mb(self) -> int:
        """What the next job may need: the biggest peak among the profiles (its own is known only after the lease)."""
        peaks = [self.peak_mb(p) for p in self._profiles().values()]
        return max(peaks, default=AGENT_TREE_MB)

    # ---- the decision ----

    def running(self) -> int:
        with self._lock:
            return len(self._held)

    def unreached_mb(self) -> int:
        with self._lock:
            return sum(self._held.values())

    def admit(self) -> bool:
        """May the worker lease another job now? Logs one INFO line per change of state, not one per poll."""
        need = self.next_peak_mb()
        with self._lock:
            running, held = len(self._held), sum(self._held.values())
        if running >= self.max_jobs:
            self._say("ceiling", f"holding: {running} agent jobs running (ceiling {self.max_jobs})")
            return False
        try:
            free = self._free()
        except OSError as e:
            self._say("hold", f"holding: free memory cannot be read ({type(e).__name__})")
            return False
        if free - self.reserve_mb - held >= need:
            self._say("admit", f"admitting: {free} MB free, needs {need} MB")
            return True
        self._say(
            "hold",
            f"holding: {free} MB free, needs {need} MB ({self.reserve_mb} MB reserve, {held} MB held for "
            f"{running} running jobs)",
        )
        return False

    def _say(self, state: str, line: str) -> None:
        with self._lock:
            changed = state != self._state
            self._state = state
        if changed:
            log.info(line)

    # ---- the bookkeeping ----

    def begin(self, job_id: str) -> None:
        """A lease arrived: hold the biggest possible peak until the job's profile is known."""
        peak = self.next_peak_mb()
        with self._lock:
            self._held[job_id] = peak

    def set_peak(self, job_id: str, peak_mb: int) -> None:
        """The runner knows the job's profile now: hold exactly its peak (unless it is already reached)."""
        with self._lock:
            if self._held.get(job_id):  # still unreached
                self._held[job_id] = peak_mb

    def reached(self, job_id: str) -> None:
        """The hand-back checks have run: free memory shows the job now, so stop holding its cost back."""
        with self._lock:
            if job_id in self._held:
                self._held[job_id] = 0

    def end(self, job_id: str) -> None:
        with self._lock:
            self._held.pop(job_id, None)
