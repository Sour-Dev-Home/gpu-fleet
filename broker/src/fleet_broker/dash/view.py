"""fleet-dash's trimmed view (ADR 0057): the only fields that leave the local server or enter a snapshot.

Built field by field (an allow-list), so anything the broker adds later stays out until it is added here.
Job ids, result keys, hashes, models, prompt versions, data classes, lease expiries, error texts, the broker
URL and the token never appear. Strings are cleaned of control characters and capped. Pure functions.
"""

import statistics

from .. import progress, timeline

STATES = ("queued", "leased", "done", "dead", "cancelled")
JOB_KEYS = frozenset(
    {
        "scene",
        "shot",
        "state",
        "worker",
        "enqueued_at",
        "leased_at",
        "done_at",
        "stopped_at",
        "attempts",
    }
)
VIEW_KEYS = frozenset(
    {
        "title",
        "caption",
        "live",
        "now",
        "total",
        "states",
        "truncated",
        "jobs",
        "workers",
        "headline",
    }
)
NAME_MAX = 64
RATE_WINDOW = 600.0  # live shots per minute: the last 10 minutes
_num = timeline._num


def _text(value, limit: int = NAME_MAX) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    value = progress.clean(value)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _count(value) -> int:
    return int(value) if _num(value) and value >= 0 else 0


def _states(detail: dict | None, jobs: list[dict]) -> tuple[int, dict[str, int]]:
    """Counts by state: the batch answer's when there is one (it sees past the timeline's 2000-job cap),
    else counted from the jobs (a saved timeline has no batch answer)."""
    if (
        isinstance(detail, dict)
        and isinstance(detail.get("states"), dict)
        and _num(detail.get("total"))
    ):
        return _count(detail["total"]), {k: _count(detail["states"].get(k)) for k in STATES}
    states = dict.fromkeys(STATES, 0)
    for j in jobs:
        if j.get("state") in states:
            states[j["state"]] += 1
    return len(jobs), states


def worker_names(
    jobs: list[dict], now: float, labels: dict[str, str], anonymize: bool
) -> dict[str, str]:
    """Raw worker name -> the name shown, in order of first lease. A label wins; with `anonymize`,
    every unlabelled worker becomes "GPU 1", "GPU 2"... (only unlabelled workers are counted)."""
    first: dict[str, float] = {}
    for j in jobs:
        _, worker = timeline._classify(j, now)
        if worker is not None and (worker not in first or j["leased_at"] < first[worker]):
            first[worker] = j["leased_at"]
    names: dict[str, str] = {}
    n = 0
    for worker in sorted(first, key=lambda w: (first[w], w)):
        if worker in labels:
            names[worker] = _text(labels[worker]) or "?"
        elif anonymize:
            n += 1
            names[worker] = f"GPU {n}"
        else:
            names[worker] = _text(worker) or "?"
    return names


def worker_stats(jobs: list[dict], order: list[str]) -> list[dict]:
    out = []
    for name in order:
        mine = [j for j in jobs if j["worker"] == name]
        secs = [j["done_at"] - j["leased_at"] for j in mine if j["state"] == "done"]
        out.append(
            {
                "name": name,
                "done": len(secs),
                "median_seconds": round(statistics.median(secs), 1) if secs else None,
                "failures": sum(1 for j in mine if j["state"] == "dead"),
            }
        )
    return out


def headline(jobs: list[dict], total: int, states: dict[str, int], now: float, live: bool) -> dict:
    h = {
        "done": states["done"], "total": total, "elapsed_seconds": None, "per_minute": None,
        "eta_seconds": None, "duration_seconds": None,
    }  # fmt: skip
    starts = [j["leased_at"] for j in jobs if j["worker"] is not None]
    if not starts:
        return h
    start = min(starts)
    finishes = [j["done_at"] for j in jobs if j["state"] == "done"]
    if live:
        elapsed = max(0.0, now - start)
        window = min(RATE_WINDOW, elapsed)
        h["elapsed_seconds"] = elapsed
        if window > 0:
            per_second = sum(1 for t in finishes if t > now - window) / window
            h["per_minute"] = round(per_second * 60, 2)
            left = states["queued"] + states["leased"]
            h["eta_seconds"] = 0.0 if left == 0 else (left / per_second if per_second else None)
    else:
        end = max(finishes, default=start)
        h["duration_seconds"] = end - start
        if end > start:
            h["per_minute"] = round(len(finishes) / ((end - start) / 60), 2)
    return h


def trim(
    detail: dict | None,
    tl: dict,
    now: float,
    *,
    labels: dict[str, str] | None = None,
    anonymize: bool = False,
    live: bool = True,
    title: str | None = None,
    caption: str | None = None,
) -> dict:
    """The view the page draws. `live=False` (a snapshot) makes every time relative to the first event."""
    raw = [j for j in tl.get("jobs") or [] if isinstance(j, dict)]
    names = worker_names(raw, now, labels or {}, anonymize)
    events = [j[k] for j in raw for k in ("enqueued_at", "leased_at", "done_at") if _num(j.get(k))]
    shift = 0.0 if live else min(events, default=now)

    def at(value):
        return value - shift if _num(value) else None

    jobs = []
    for j in raw:
        kind, worker = timeline._classify(j, now)
        stopped = None
        if kind in ("stalled", "dead"):
            expiry = j.get("lease_expires_at")
            stopped = max(min(expiry, now), j["leased_at"]) if _num(expiry) else j["leased_at"]
        jobs.append(
            {
                "scene": _text(timeline._scene(j)),
                "shot": timeline._shot(j),
                "state": "unknown" if kind == "nolease" else kind,
                "worker": names[worker] if worker is not None else None,
                "enqueued_at": at(j.get("enqueued_at")),
                "leased_at": at(j.get("leased_at")),
                "done_at": at(j.get("done_at")) if kind == "done" else None,
                "stopped_at": at(stopped),
                "attempts": timeline._attempts(j),
            }
        )
    total, states = _states(detail, raw)
    shown_now = now - shift
    return {
        "title": title if title is not None else (_text(tl.get("batch")) or "batch"),
        "caption": caption,
        "live": live,
        "now": shown_now,
        "total": total,
        "states": states,
        "truncated": tl.get("truncated") is True,
        "jobs": jobs,
        "workers": worker_stats(jobs, list(dict.fromkeys(names.values()))),
        "headline": headline(jobs, total, states, shown_now, live),
    }
