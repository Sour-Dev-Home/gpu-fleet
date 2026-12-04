"""fleet-dash's invented demo batch (ADR 0057): three invented workers, two invented scenes."""

import itertools

from fleet_broker.dash import demo


def test_the_demo_batch_has_its_cast():
    jobs = demo.schedule()
    assert len(jobs) == 24
    assert {j["worker"] for j in jobs} == set(demo.WORKERS)
    assert {j["scene"] for j in jobs} == set(demo.SCENES)
    assert next(j for j in jobs if j["state"] == "dead")["attempts"] == 3
    assert any(j["state"] == "done" and j["attempts"] == 2 for j in jobs)
    assert demo.schedule() == jobs  # deterministic


def test_a_worker_runs_one_job_at_a_time():
    for w in demo.WORKERS:
        mine = sorted((j["lease"], j["end"]) for j in demo.schedule() if j["worker"] == w)
        assert all(a[1] <= b[0] for a, b in itertools.pairwise(mine))


def test_finished_batch_is_final():
    detail, tl, now = demo.finished_batch()
    assert {j["state"] for j in tl["jobs"]} == {"done", "dead"}
    assert (
        detail["total"] == 24 and detail["states"]["done"] == 23 and detail["states"]["dead"] == 1
    )
    assert now >= max(j["done_at"] or 0 for j in tl["jobs"])


def test_mid_batch_has_running_and_queued_jobs():
    t0 = 1_700_000_000.0
    now = t0 + demo.END / 2
    jobs = demo.timeline_at(t0, now)["jobs"]
    assert any(j["state"] == "leased" and j["lease_expires_at"] > now for j in jobs)
    assert any(j["state"] == "queued" for j in jobs)
