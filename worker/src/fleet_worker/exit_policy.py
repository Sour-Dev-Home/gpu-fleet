"""When a worker should leave on its own: `--idle-exit` and `--stop-claiming-after` (Q105,
ADR 0030), and `--max-consecutive-failures` (ADR 0044).

All are off by default and generic: a Colab session (a 12 h runtime cap), a Cloud Run Job (a task
timeout) and a contributor's PC end the same way. The clock is injected, so tests move time
without sleeping.

The policy is only asked before each new lease (`should_stop`), never in the middle of a job:
a job in hand finishes, its heartbeats continue, and its result is reported before the exit.

The breaker counts leased jobs in a row that this worker gave up on: the runner failed the job or
returned an invalid result, or the input could not be fetched (loop.GAVE_UP). A lost lease or a
broker outage is not this PC's fault and counts like a finished job; the loop's backoff handles
outages. A finished job resets the count; an empty poll changes nothing. On 2026-12-01 a broken
setup cost 3 attempts on each of 89 jobs; with N = 3 each worker stops after 3.
"""

import re
from collections.abc import Callable
from typing import Literal

_DURATION = re.compile(r"^(\d+(?:\.\d+)?)([smh])$")
_UNITS = {"s": 1, "m": 60, "h": 3600}


def parse_duration(text: str) -> float:
    """`90s`, `15m`, `11h` (a decimal like `1.5h` works) to seconds. ValueError otherwise."""
    m = _DURATION.match(text.strip())
    seconds = float(m[1]) * _UNITS[m[2]] if m else 0.0
    if seconds <= 0:
        raise ValueError(f"not a duration: {text!r} (use e.g. 90s, 15m, 11h)")
    return seconds


def format_duration(seconds: float) -> str:
    for unit, size in (("h", 3600), ("m", 60)):
        if seconds % size == 0:
            return f"{int(seconds // size)}{unit}"
    return f"{seconds:g}s"


class ExitPolicy:
    def __init__(
        self,
        idle_exit: float | None = None,
        stop_claiming_after: float | None = None,
        clock: Callable[[], float] = lambda: 0.0,
        max_consecutive_failures: int | None = None,
    ) -> None:
        self.idle_exit = idle_exit
        self.stop_claiming_after = stop_claiming_after
        self.max_consecutive_failures = max_consecutive_failures
        self.clock = clock
        self.started = self.last_active = clock()
        self.failures = 0  # leased jobs in a row that this worker gave up on
        self.broken = False  # the breaker tripped: main() exits with EXIT_BROKEN, not 0
        self.reason: str | None = None  # why should_stop said yes, for the exit log line

    def record(self, outcome: Literal["ran", "cached", "failed"] | None) -> None:
        """Called after every poll. A lease (a job run, cached or failed) is activity; an empty poll
        is not. A failed job adds to the breaker's count, a finished one resets it."""
        if outcome is None:
            return
        self.last_active = self.clock()
        self.failures = self.failures + 1 if outcome == "failed" else 0

    def touch(self) -> None:
        """A job is running, or was just leased (ADR 0130: several run at once): the worker is not idle. Unlike
        record(), it leaves the failure count alone."""
        self.last_active = self.clock()

    def should_stop(self) -> bool:
        limit = self.max_consecutive_failures
        if limit is not None and self.failures >= limit:
            self.broken = True
            self.reason = (
                f"max-consecutive-failures {limit} reached: {self.failures} jobs in a row failed"
            )
            return True
        now = self.clock()
        if self.stop_claiming_after is not None and now - self.started >= self.stop_claiming_after:
            self.reason = f"stop-claiming-after {format_duration(self.stop_claiming_after)} reached"
            return True
        if self.idle_exit is not None and now - self.last_active >= self.idle_exit:
            self.reason = f"idle for {format_duration(self.idle_exit)}"
            return True
        return False
