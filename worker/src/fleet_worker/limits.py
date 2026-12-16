"""The subscription's 5-hour and weekly readings, from the `rate_limit_event` lines in Claude Code's stream (ADR 0111).

`rate_limit_event` is documented (SDKRateLimitEvent); `unifiedWindows` is not, so every field is optional and
untrusted. Only the two windows' utilization (0 to 1), reset (epoch seconds) and status are kept: no account ids, no
scopes. A reading is printed for fleet-review only when the parent sets FLEET_PROGRESS=1, and nothing here may fail or
slow a run: a bad line means no reading."""

import json
import math
import os

PREFIX = "::limits "
WINDOWS = ("five_hour", "seven_day")


def _number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _window(w) -> dict | None:
    if not isinstance(w, dict):
        return None
    used, reset, status = w.get("utilization"), w.get("resetsAt"), w.get("status")
    if not (_number(used) and 0 <= used <= 1 and _number(reset) and reset > 0):
        return None
    if status is None:
        return {"utilization": used, "resetsAt": reset}
    if not isinstance(status, str) or len(status) > 40:
        return None
    return {"utilization": used, "resetsAt": reset, "status": status}


def read(stdout: str) -> dict | None:
    """The last reading in a stream: {"five_hour": {...}, "seven_day": {...}} with the windows that were sound."""
    found = None
    for line in stdout.split("\n"):  # not splitlines: JSON text may hold U+2028 and the like
        if '"rate_limit_event"' not in line:
            continue
        try:
            ev = json.loads(line)
            if ev.get("type") != "rate_limit_event":
                continue
            wins = ev["rate_limit_info"]["unifiedWindows"]
            got = {k: w for k in WINDOWS if (w := _window(wins.get(k))) is not None}
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
        found = got or found
    return found


def report(stdout: str) -> None:
    """Print the reading as one line for the program that draws this command's progress."""
    try:
        if os.environ.get("FLEET_PROGRESS") != "1":
            return
        if got := read(stdout):
            print(PREFIX + json.dumps(got), flush=True)
    except Exception:  # noqa: BLE001 - a reading is a nicety; it must never fail a call
        return
