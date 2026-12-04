"""Invented data for `fleet-dash demo` and `fleet-dash snapshot --demo` (ADR 0057): three invented
workers, two invented scenes, 24 shots, one retried and one failed. Generated, not recorded; the
broker-only fields (job ids, model, prompt version, data class) are here so the tests and the browser
check can prove the trim drops them."""

import time

WORKERS = ("atlas", "birch", "cedar")
SCENES = ("demo-s1", "demo-s2")
BATCH = "demo-batch"
_SPEED = {"atlas": 18.0, "birch": 25.0, "cedar": 34.0}  # seconds per shot


def schedule() -> list[dict]:
    """Each job's worker, lease start and end as offsets in seconds from the first lease."""
    clocks = {w: 2.0 * i for i, w in enumerate(WORKERS)}
    shots = dict.fromkeys(SCENES, 0)
    jobs = []
    for n in range(24):
        worker = min(WORKERS, key=lambda w: (clocks[w], w))
        scene = SCENES[0] if n < 14 else SCENES[1]
        shots[scene] += 1
        took = _SPEED[worker] * (1.0 + 0.15 * ((n * 7) % 5) / 4)
        jobs.append(
            {
                "job_id": f"demo-{n:02d}", "scene": scene, "shot": shots[scene], "worker": worker,
                "lease": clocks[worker], "end": clocks[worker] + took,
                "state": "dead" if n == 17 else "done",
                "attempts": 3 if n == 17 else 2 if n == 5 else 1,
            }
        )  # fmt: skip
        clocks[worker] += took + 1.0
    return jobs


END = max(j["end"] for j in schedule())


def timeline_at(t0: float, now: float) -> dict:
    """The broker's timeline answer for the demo batch as it stands at `now` (first lease at `t0`)."""
    out = []
    for s in schedule():
        lease, end = t0 + s["lease"], t0 + s["end"]
        j = {
            "job_id": s["job_id"], "scene": s["scene"], "shot": s["shot"], "state": "queued",
            "attempts": s["attempts"], "model": "demo-model", "prompt_version": "demo-v1",
            "data_class": "open", "enqueued_at": t0 - 5.0, "leased_at": None,
            "lease_expires_at": None, "leased_by": None, "done_at": None, "done_by": None,
        }  # fmt: skip
        if now >= lease:
            j.update(
                state="leased", leased_at=lease, leased_by=s["worker"], lease_expires_at=now + 60
            )
            if now >= end and s["state"] == "done":
                j.update(state="done", done_at=end, done_by=s["worker"])
            elif now >= end:
                j.update(state="dead", lease_expires_at=end)
        out.append(j)
    return {"batch": BATCH, "jobs": out, "truncated": False}


def detail_at(t0: float, now: float) -> dict:
    states = dict.fromkeys(("queued", "leased", "done", "dead", "cancelled"), 0)
    for j in timeline_at(t0, now)["jobs"]:
        states[j["state"]] += 1
    return {"batch": BATCH, "total": sum(states.values()), "states": states, "as_of": now}


def fetcher(t0: float, clock=time.time):
    """A fetch(path) for Poller that answers like the broker, from the clock."""

    def fetch(path: str) -> tuple[int, dict]:
        now = clock()
        return 200, (timeline_at(t0, now) if path.endswith("/timeline") else detail_at(t0, now))

    return fetch


def finished_batch(t0: float = 1_700_000_000.0) -> tuple[dict, dict, float]:
    now = t0 + END + 10.0
    return detail_at(t0, now), timeline_at(t0, now), now
