"""When a worker should leave on its own (Q105, ADR 0030): `--idle-exit` and `--stop-claiming-after`.

Both are off by default and generic: a Colab session (a 12 h runtime cap) and a Cloud Run Job
(a task timeout) end the same way. The clock is injected, so tests move time without sleeping.

The policy is only asked before each new lease (`should_stop`), never in the middle of a job:
a job in hand finishes, its heartbeats continue, and its result is reported before the exit.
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
    ) -> None:
        self.idle_exit = idle_exit
        self.stop_claiming_after = stop_claiming_after
        self.clock = clock
        self.started = self.last_active = clock()
        self.reason: str | None = None  # why should_stop said yes, for the exit log line

    def record(self, outcome: Literal["ran", "cached"] | None) -> None:
        """Called after every poll. A lease (a job, run or cached) is activity; an empty poll is not."""
        if outcome is not None:
            self.last_active = self.clock()

    def should_stop(self) -> bool:
        now = self.clock()
        if self.stop_claiming_after is not None and now - self.started >= self.stop_claiming_after:
            self.reason = f"stop-claiming-after {format_duration(self.stop_claiming_after)} reached"
            return True
        if self.idle_exit is not None and now - self.last_active >= self.idle_exit:
            self.reason = f"idle for {format_duration(self.idle_exit)}"
            return True
        return False
