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
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from . import jobmem
from .profile import Profile

log = logging.getLogger(__name__)

AGENT_TREE_MB = 250  # a Claude process tree at its peak, measured (ADR 0130)
DEFAULT_RESERVE_GB = 4.0  # as on the desktop gate (FLEET_GATE_RESERVE_GB)
DEFAULT_MAX_JOBS = 3
HOLD_POLL_SECONDS = 5.0  # how often a held worker asks again
HOLD_WARN_SECONDS = 600.0  # a hold with nothing running this long is a WARNING


def free_mb() -> int:
    """Available physical memory in MB: Windows AvailPhys (standby included, the gate's counter), else MemAvailable."""
    return _memory()[0]


def total_mb() -> int:
    """Total physical memory in MB."""
    return _memory()[1]


def _memory() -> tuple[int, int]:
    """(available, total) physical memory in MB."""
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
        return int(st.ullAvailPhys // (1024 * 1024)), int(st.ullTotalPhys // (1024 * 1024))
    found: dict[str, int] = {}
    with open("/proc/meminfo", encoding="utf-8") as f:
        for line in f:
            key, _, rest = line.partition(":")
            if key in ("MemAvailable", "MemTotal"):
                found[key] = int(rest.split()[0]) // 1024
    if len(found) != 2:
        raise OSError("no memory reading on this OS")
    return found["MemAvailable"], found["MemTotal"]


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
        total: Callable[[], int] = total_mb,
        clock: Callable[[], float] = time.monotonic,
        in_use: Callable[[str], int | None] | None = None,
        in_use_many: Callable[[Sequence[str]], Mapping[str, int | None]] = jobmem.in_use_many,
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
        self._total, self._clock = total, clock
        if (
            in_use is not None
        ):  # a per-job read (tests): asked job by job, a failing one holds only its own peak

            def one_by_one(ids: Sequence[str]) -> dict[str, int | None]:
                out: dict[str, int | None] = {}
                for j in ids:
                    try:
                        out[j] = in_use(j)
                    except Exception:  # noqa: BLE001
                        out[j] = None
                return out

            in_use_many = one_by_one
        self._in_use_many = in_use_many
        self._hold_since: float | None = None  # since when it has held with nothing running
        self._hold_warned = False
        self._peaks: dict[str, int] = {}  # job id -> its predicted peak
        self._held: dict[str, int] = {}  # job id -> MB not yet reached (0: reached)
        self._state: str | None = None  # the last state logged: "admit", "hold" or "ceiling"
        self._warned: set[str] = set()

    # ---- the prediction ----

    def peak_mb(self, profile: Profile) -> int:
        """The predicted peak of a job on `profile`: its peak_step's cost plus the agent tree."""
        step = profile.peak_step
        cost = step_cost(self._costs, step, self._machine) if step else None
        return (
            cost or 0
        ) + AGENT_TREE_MB  # unmeasured: the ceiling is cut to 1 (effective_max_jobs)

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

    def unmeasured(self) -> str | None:
        """Why the memory prediction cannot be trusted, or None. A profile without a `peak_step`, a step missing from
        the costs, or no costs file at all: the prediction would be the agent tree alone (250 MB), which admits the
        whole ceiling. Then the worker runs one job at a time until it is fixed."""
        if not self._costs.get("steps") and not self._costs.get("machines"):
            return "the step costs file is missing or empty"
        for p in self._profiles().values():
            if not p.peak_step:
                return f"profile {p.name} has no peak_step"
            if step_cost(self._costs, p.peak_step, self.machine) is None:
                return f"profile {p.name} peak_step {p.peak_step!r} is not in the step costs"
        return None

    def effective_max_jobs(self) -> int:
        reason = self.unmeasured()
        if reason is None:
            return self.max_jobs
        if reason not in self._warned:
            self._warned.add(reason)
            log.warning(
                "agent admission: %s: running one agent job at a time (the ceiling is %d) until it is fixed",
                reason,
                self.max_jobs,
            )
        return 1

    def check_start(self) -> None:
        """At start: warn if this machine could never admit a job (total memory less the reserve is below the
        biggest predicted peak), so the worker would hold for ever."""
        try:
            total = self._total()
        except OSError:
            return
        need = self.next_peak_mb()
        if total - self.reserve_mb < need:
            log.warning(
                "agent admission: %d MB of memory less the %d MB reserve is below the biggest predicted peak "
                "(%d MB): this worker could never admit a job; lower FLEET_GATE_RESERVE_GB or fix the costs",
                total,
                self.reserve_mb,
                need,
            )

    def admit(self) -> bool:
        """May the worker lease another job now? Logs one INFO line per change of state, not one per poll; a hold
        with nothing running for HOLD_WARN_SECONDS is a WARNING (nothing is going to free the memory)."""
        need = self.next_peak_mb()
        ceiling = self.effective_max_jobs()
        with self._lock:
            running, unreached = len(self._held), dict(self._held)
        if running >= ceiling:  # first: nothing is measured for a hold that needs no number
            self._say("ceiling", f"holding: {running} agent jobs running (ceiling {ceiling})")
            self._holding(False)
            return False
        peak_sum = sum(unreached.values())
        try:
            # Free memory is read before and after the trees and the lower one counts: a process that exits in
            # between would otherwise be subtracted as in use while free memory already shows it gone.
            free_before = self._free()
            in_use_sum = self._in_use_sum(unreached)
            free = min(free_before, self._free())
        except OSError as e:
            self._say("hold", f"holding: free memory cannot be read ({type(e).__name__})")
            self._holding(running == 0)
            return False
        held = peak_sum - in_use_sum
        if free - self.reserve_mb - held >= need:
            self._say("admit", f"admitting: {free} MB free, needs {need} MB")
            self._holding(False)
            return True
        self._say(
            "hold",
            f"holding: {free} MB free, needs {need} MB ({self.reserve_mb} MB reserve, {peak_sum} MB peak, "
            f"{in_use_sum} MB already in use, {held} MB held for {running} running jobs)",
        )
        self._holding(running == 0, free, need)
        return False

    def _in_use_sum(self, unreached: Mapping[str, int]) -> int:
        """How much of the unreached peaks the jobs' processes already show in free memory (ADR 0137): each job's
        private resident memory, at most its peak. Unreadable (None, or an error): 0, so the full peak is held. An
        error makes admission stricter, never looser. A reached job is already in free memory: not measured."""
        peaks = {job_id: peak for job_id, peak in unreached.items() if peak > 0}
        if not peaks:
            return 0
        try:
            used = self._in_use_many(list(peaks))
        except Exception:  # noqa: BLE001 - any failure of the read holds the full peaks
            return 0
        total = 0
        for job_id, peak in peaks.items():
            mb = used.get(job_id)
            total += 0 if mb is None else min(peak, max(0, mb))
        return total

    def _holding(self, idle: bool, free: int = 0, need: int = 0) -> None:
        """Track a hold with nothing running; after HOLD_WARN_SECONDS say so once, as a WARNING."""
        now = self._clock()
        if not idle:
            self._hold_since, self._hold_warned = None, False
            return
        if self._hold_since is None:
            self._hold_since = now
        if not self._hold_warned and now - self._hold_since >= HOLD_WARN_SECONDS:
            self._hold_warned = True
            log.warning(
                "holding for %d minutes with no agent job running: %d MB free, needs %d MB; nothing here will free "
                "it (close something, or lower FLEET_GATE_RESERVE_GB)",
                HOLD_WARN_SECONDS // 60,
                free,
                need,
            )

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
            self._held[job_id] = self._peaks[job_id] = peak

    def set_peak(self, job_id: str, peak_mb: int) -> None:
        """The runner knows the job's profile now: hold exactly its peak (unless it is already reached)."""
        with self._lock:
            if job_id in self._peaks:
                self._peaks[job_id] = peak_mb
                if self._held.get(job_id):  # still unreached
                    self._held[job_id] = peak_mb

    def reached(self, job_id: str) -> None:
        """The hand-back checks have run: free memory shows the job now, so stop holding its cost back."""
        with self._lock:
            if job_id in self._held:
                self._held[job_id] = 0

    def unreach(self, job_id: str) -> None:
        """The job's session is resumed to fix a failed check, and the checks will run again: they are its peak, so
        hold the cost once more until they have (`reached`). Free memory shows the first run no longer."""
        with self._lock:
            if job_id in self._held:
                self._held[job_id] = self._peaks.get(job_id, 0)

    def end(self, job_id: str) -> None:
        with self._lock:
            self._held.pop(job_id, None)
            self._peaks.pop(job_id, None)
