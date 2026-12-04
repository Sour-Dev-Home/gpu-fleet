"""fleet-dash's trimmed view (ADR 0057): the allow-list, worker naming, relative times and the numbers.
Plain dicts in, plain dicts out: no broker, no network. All data here is invented."""

import json

import pytest
from fleet_broker.dash import view

NOW = 1_800_000_000.0
T0 = NOW - 1000.0
SECRETS = (
    "JOB-SENTINEL", "MODEL-SENTINEL", "PV-SENTINEL", "CLASS-SENTINEL", "EXTRA-SENTINEL",
    "ERR-SENTINEL", "HASH-SENTINEL",
)  # fmt: skip


def job(n, state="done", by="atlas", leased_at=T0, done_at=None, **kw):
    if done_at is None and state == "done" and leased_at is not None:
        done_at = leased_at + 30
    j = {
        "job_id": f"JOB-SENTINEL-{n}", "scene": "ch1-s7", "shot": n, "state": state, "attempts": 1,
        "model": "MODEL-SENTINEL", "prompt_version": "PV-SENTINEL", "data_class": "CLASS-SENTINEL",
        "enqueued_at": T0 - 10, "leased_at": leased_at, "lease_expires_at": None,
        "leased_by": by, "done_at": done_at, "done_by": by if state == "done" else None,
        "input_sha256": "HASH-SENTINEL", "unknown_field": "EXTRA-SENTINEL",
    }  # fmt: skip
    j.update(kw)
    return j


def detail(**states):
    s = {"queued": 0, "leased": 0, "done": 0, "dead": 0, "cancelled": 0, **states}
    return {
        "batch": "b1", "total": sum(s.values()), "states": s, "as_of": NOW,
        "models": {"MODEL-SENTINEL": 1}, "data_classes": {"CLASS-SENTINEL": 1},
        "workers": [{"name": "atlas", "done": 1, "last_activity": NOW}],
        "stuck": {"retried": 0, "expired_leases": [], "dead": [
            {"job_id": "JOB-SENTINEL-9", "last_error": "ERR-SENTINEL", "attempts": 3, "last_leased_by": "atlas"}]},
        "unknown_top": "EXTRA-SENTINEL",
    }  # fmt: skip


def tl(*jobs, truncated=False):
    return {
        "batch": "b1",
        "jobs": list(jobs),
        "truncated": truncated,
        "unknown_top": "EXTRA-SENTINEL",
    }


def test_only_allow_listed_fields_leave():
    jobs = (job(1), job(2, by="birch"), job(3, state="dead", lease_expires_at=T0 + 50))
    v = view.trim(detail(done=2, dead=1), tl(*jobs), NOW)
    text = json.dumps(v)
    for secret in SECRETS:
        assert secret not in text
    assert set(v) == view.VIEW_KEYS
    assert all(set(j) == view.JOB_KEYS for j in v["jobs"])
    assert view.JOB_KEYS == {
        "scene", "shot", "state", "worker", "enqueued_at", "leased_at", "done_at", "stopped_at", "attempts",
    }  # fmt: skip


def test_snapshot_anonymizes_in_order_of_first_lease():
    jobs = (
        job(1, by="cedar", leased_at=T0 + 20),
        job(2, by="birch", leased_at=T0 + 40),
        job(3, by="atlas"),
    )
    v = view.trim(None, tl(*jobs), NOW, anonymize=True, live=False)
    assert [w["name"] for w in v["workers"]] == ["GPU 1", "GPU 2", "GPU 3"]
    assert [j["worker"] for j in v["jobs"]] == ["GPU 2", "GPU 3", "GPU 1"]
    for raw in ("cedar", "birch", "atlas"):
        assert raw not in json.dumps(v)


def test_a_label_wins_and_numbering_counts_unlabelled_workers_only():
    jobs = (job(1, by="a"), job(2, by="b", leased_at=T0 + 10), job(3, by="c", leased_at=T0 + 20))
    v = view.trim(None, tl(*jobs), NOW, labels={"a": "Main PC"}, anonymize=True, live=False)
    assert [w["name"] for w in v["workers"]] == ["Main PC", "GPU 1", "GPU 2"]


def test_live_keeps_raw_names_unless_labelled():
    v = view.trim(
        None, tl(job(1, by="a"), job(2, by="b", leased_at=T0 + 5)), NOW, labels={"b": "Laptop"}
    )
    assert [w["name"] for w in v["workers"]] == ["a", "Laptop"]


def test_two_workers_with_one_label_share_a_lane():
    v = view.trim(None, tl(job(1, by="a"), job(2, by="b")), NOW, labels={"a": "Same", "b": "Same"})
    assert v["workers"] == [{"name": "Same", "done": 2, "median_seconds": 30.0, "failures": 0}]


def test_snapshot_times_are_relative_to_the_first_event():
    v = view.trim(None, tl(job(1)), NOW, live=False)
    j = v["jobs"][0]
    assert (j["enqueued_at"], j["leased_at"], j["done_at"]) == (0.0, 10.0, 40.0)
    assert v["now"] == NOW - (T0 - 10)


def test_live_times_stay_absolute():
    v = view.trim(None, tl(job(1)), NOW)
    assert v["jobs"][0]["leased_at"] == T0
    assert v["now"] == NOW


def test_running_stalled_and_dead_from_the_lease_expiry():
    jobs = (
        job(1, state="leased", lease_expires_at=NOW + 60),
        job(2, state="leased", lease_expires_at=NOW - 5),
        job(
            3, state="dead", lease_expires_at=NOW + 100
        ),  # died by /fail: the old expiry may be ahead
        job(4, state="dead"),  # no expiry at all
    )
    got = [(j["state"], j["stopped_at"]) for j in view.trim(None, tl(*jobs), NOW)["jobs"]]
    assert got == [("running", None), ("stalled", NOW - 5), ("dead", NOW), ("dead", T0)]


def test_queued_jobs_are_counted_not_drawn():
    v = view.trim(None, tl(job(1, state="queued", leased_at=None, leased_by=None)), NOW)
    assert v["workers"] == []
    assert v["jobs"][0]["worker"] is None and v["jobs"][0]["state"] == "queued"
    assert v["states"]["queued"] == 1 and v["total"] == 1
    assert v["headline"]["elapsed_seconds"] is None and v["headline"]["per_minute"] is None


def test_states_come_from_the_batch_answer_when_there_is_one():
    v = view.trim(detail(done=5000, queued=10), tl(job(1), truncated=True), NOW)
    assert v["total"] == 5010 and v["states"]["done"] == 5000
    assert v["truncated"] is True


def test_malformed_jobs_do_not_crash():
    jobs = [
        {}, job(1, leased_at="yesterday", done_at=T0), job(2, shot=True, attempts=-1, scene=5),
        "not a job",
    ]  # fmt: skip
    v = view.trim(None, {"batch": "b1", "jobs": jobs}, NOW)
    assert len(v["jobs"]) == 3
    assert [(j["state"], j["worker"]) for j in v["jobs"][:2]] == [
        ("unknown", None),
        ("unknown", None),
    ]
    assert v["jobs"][1]["leased_at"] is None
    assert (
        v["jobs"][2]["shot"] is None
        and v["jobs"][2]["attempts"] is None
        and v["jobs"][2]["scene"] is None
    )
    assert [w["name"] for w in v["workers"]] == ["atlas"]


def test_names_are_cleaned_and_capped():
    v = view.trim(None, tl(job(1, by="\x1b[31m" + "x" * 100)), NOW)
    name = v["workers"][0]["name"]
    assert "\x1b" not in name and len(name) == view.NAME_MAX


def test_headline_live_rate_over_the_elapsed_time_and_eta():
    start = NOW - 300
    done = [job(n, leased_at=start + 10 * n, done_at=start + 10 * n + 40) for n in range(6)]
    v = view.trim(detail(done=6, queued=3, leased=1), tl(*done), NOW)
    h = v["headline"]
    assert h["elapsed_seconds"] == 300 and h["per_minute"] == 1.2
    assert h["eta_seconds"] == pytest.approx(200)
    assert h["done"] == 6 and h["total"] == 10 and h["duration_seconds"] is None


def test_headline_live_rate_counts_the_last_10_minutes_only():
    old = job(1, leased_at=NOW - 1200, done_at=NOW - 900)
    recent = [job(n, leased_at=NOW - 500, done_at=NOW - 100 * n) for n in (2, 3, 4)]
    h = view.trim(detail(done=4, queued=3), tl(old, *recent), NOW)["headline"]
    assert h["per_minute"] == 0.3 and h["eta_seconds"] == pytest.approx(600)


def test_headline_snapshot_duration_and_rate():
    jobs = (job(1, done_at=T0 + 30), job(2, leased_at=T0 + 30, done_at=T0 + 90))
    h = view.trim(None, tl(*jobs), NOW, live=False)["headline"]
    assert h["duration_seconds"] == 90 and h["per_minute"] == 1.33
    assert h["elapsed_seconds"] is None and h["eta_seconds"] is None


def test_worker_stats_median_and_failures():
    jobs = (
        job(1, done_at=T0 + 10), job(2, done_at=T0 + 20), job(3, done_at=T0 + 60),
        job(4, state="dead", lease_expires_at=T0 + 5),
    )  # fmt: skip
    assert view.trim(None, tl(*jobs), NOW)["workers"] == [
        {"name": "atlas", "done": 3, "median_seconds": 20.0, "failures": 1}
    ]
