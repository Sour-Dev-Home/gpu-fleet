"""Job timeline: when each job's latest lease started (`leased_at`), the service-time metric
built on it, and the viewer's GET /batches/{batch}/timeline (swimlane data)."""

import psycopg
import pytest
from conftest import make_store
from fleet_broker import store as store_mod
from fleet_broker import telemetry
from fleet_broker.addressing import result_key
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from test_batches import (
    ALL,
    ALPHA,
    NOW,
    TTL,
    VIEWER,
    as_,
    make,
    seed,
)

ANY = {"clearance": ALL, "capabilities": ["v1"], "models": ["m"]}
KEY = result_key("a" * 64, "m", "v1")


def leased_at(store, job_id):
    return store.get(job_id)["leased_at"]


# --- the column ---


def test_claim_sets_leased_at_and_heartbeat_does_not_move_it(open_store):
    store = open_store()
    store.add("j", "a" * 64, "m", "v1")
    assert leased_at(store, "j") is None
    c = store.claim(NOW, TTL, **ANY, leased_by="alpha")
    assert leased_at(store, "j") == NOW
    assert store.heartbeat("j", c.lease_token, NOW + 30, TTL)
    assert leased_at(store, "j") == NOW


def test_a_release_after_expiry_sets_a_newer_leased_at(open_store):
    store = open_store()
    store.add("j", "a" * 64, "m", "v1")
    store.claim(NOW, TTL, **ANY, leased_by="alpha")
    store.claim(NOW + TTL + 5, TTL, **ANY, leased_by="beta")
    row = store.get("j")
    assert (row["leased_at"], row["leased_by"]) == (NOW + TTL + 5, "beta")


def test_requeue_and_cancel_leave_leased_at_alone(open_store):
    store = open_store()
    store.add("j", "a" * 64, "m", "v1")
    store.claim(NOW, TTL, **ANY, leased_by="alpha")
    store.cancel("j")
    assert leased_at(store, "j") == NOW
    seed(store, "d", state="dead", attempts=3, leased_by="alpha", leased_at=NOW - 50)
    assert store.requeue("d", NOW) == "requeued"
    row = store.get("d")
    assert (row["state"], row["leased_at"]) == ("queued", NOW - 50)


OLD_SCHEMA = """
CREATE TABLE jobs (
    seq BIGINT GENERATED ALWAYS AS IDENTITY,
    job_id TEXT PRIMARY KEY, input_sha256 TEXT NOT NULL, model TEXT NOT NULL,
    prompt_version TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
    attempts INTEGER NOT NULL DEFAULT 0, lease_token TEXT, lease_expires_at DOUBLE PRECISION,
    result_key TEXT
);
INSERT INTO jobs (job_id, input_sha256, model, prompt_version) VALUES ('old', 'a', 'm', 'v1');
"""


def test_an_older_database_gains_leased_at_as_null(db_url):
    with psycopg.connect(db_url, autocommit=True) as db:
        db.execute(OLD_SCHEMA)
    assert make_store(db_url).get("old")["leased_at"] is None
    make_store(db_url)  # a second start is a no-op


# --- the service-time metric ---


def metrics_rig(db_url):
    reader = InMemoryMetricReader()
    store = make_store(db_url)
    metrics = telemetry.OtelMetrics(
        MeterProvider(metric_readers=[reader]), lambda: (NOW, store.stats(NOW))
    )
    return store, metrics, reader


def points(reader):
    out = {}
    data = reader.get_metrics_data()
    for rm in data.resource_metrics if data else []:
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                out[m.name] = list(m.data.data_points)
    return out


def done_of(store, token, now, by):
    return store.complete("j", token, KEY, now=now, done_by=by)


def test_service_time_is_recorded_for_the_lease_holder(db_url):
    store, metrics, reader = metrics_rig(db_url)
    store.add("j", "a" * 64, "m", "v1", data_class="open", now=NOW - 100)
    c = store.claim(NOW, TTL, **ANY, leased_by="alpha")
    metrics.completed(done_of(store, c.lease_token, NOW + 42, "alpha"), "alpha")
    p = points(reader)
    (svc,) = p["fleet.job.service_time"]
    assert svc.count == 1 and svc.sum == 42
    assert dict(svc.attributes) == {
        "model": "m",
        "prompt_version": "v1",
        "data_class": "open",
        "token": "alpha",
    }
    (turn,) = p["fleet.job.turnaround"]
    assert turn.sum == 142  # turnaround is still enqueue to done


def test_service_time_is_skipped_when_the_completion_is_credited_to_another_name(db_url):
    # Defence in depth: complete() takes only the current lease token, and the app credits the
    # same registry name it leased under, so this cannot happen through the API today. If it
    # ever did, leased_at would be another worker's start and must not be recorded.
    store, metrics, reader = metrics_rig(db_url)
    store.add("j", "a" * 64, "m", "v1", data_class="open", now=NOW - 100)
    c = store.claim(NOW, TTL, **ANY, leased_by="beta")
    metrics.completed(done_of(store, c.lease_token, NOW + 99, "alpha"), "alpha")
    p = points(reader)
    assert "fleet.job.service_time" not in p
    assert p["fleet.job.turnaround"][0].count == 1


# --- the endpoint ---


def seed_timeline(store):
    seed(store, "c", state="done", batch="t", done_by="beta", done_at=NOW - 5, leased_by="beta",
         leased_at=NOW - 20, scene="s2", shot=1, result_key="RESULT-KEY",
         last_error="boom: secret detail")  # fmt: skip
    seed(store, "b", state="leased", batch="t", leased_by="alpha", leased_at=NOW - 3,
         lease_expires_at=NOW + 50, scene="s1", shot=2)  # fmt: skip
    seed(store, "a", state="queued", batch="t", attempts=0, scene="s1", shot=1)
    seed(store, "z", state="queued", batch="t", attempts=0)


KEYS = {
    "job_id", "scene", "shot", "state", "attempts", "model", "prompt_version", "data_class",
    "enqueued_at", "leased_at", "lease_expires_at", "leased_by", "done_at", "done_by",
}  # fmt: skip


def test_the_timeline_lists_jobs_in_scene_shot_order_with_exactly_these_fields(db_url):
    app, store, _ = make(db_url)
    seed_timeline(store)
    r = as_(app, VIEWER).get("/batches/t/timeline")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"batch", "jobs", "truncated"}
    assert body["batch"] == "t" and body["truncated"] is False
    assert [j["job_id"] for j in body["jobs"]] == ["a", "b", "c", "z"]  # NULL scene last
    assert all(set(j) == KEYS for j in body["jobs"])
    by_id = {j["job_id"]: j for j in body["jobs"]}
    assert by_id["c"] == {
        "job_id": "c", "scene": "s2", "shot": 1, "state": "done", "attempts": 1, "model": "m",
        "prompt_version": "v1", "data_class": "open", "enqueued_at": NOW - 5000,
        "leased_at": NOW - 20, "lease_expires_at": None, "leased_by": "beta", "done_at": NOW - 5,
        "done_by": "beta",
    }  # fmt: skip
    assert by_id["b"]["lease_expires_at"] == NOW + 50  # a live lease: the chart draws it open
    text = r.text
    assert "RESULT-KEY" not in text and "boom" not in text


def test_the_timeline_shows_a_lapsed_last_attempt_as_dead(db_url):
    app, store, _ = make(db_url)
    seed(store, "d", state="leased", batch="t", attempts=3, lease_expires_at=NOW - 1)
    (j,) = as_(app, VIEWER).get("/batches/t/timeline").json()["jobs"]
    assert j["state"] == "dead"


def test_the_timeline_only_has_jobs_within_the_viewers_clearance(db_url):
    app, store, _ = make(db_url, viewer_clearance=("open",))
    seed(store, "o", state="queued", batch="m", data_class="open", attempts=0)
    seed(store, "f", state="queued", batch="m", data_class="footage", attempts=0)
    seed(store, "n", state="queued", batch="m", data_class=None, attempts=0)
    seed(store, "f2", state="queued", batch="secret", data_class="footage", attempts=0)
    jobs = as_(app, VIEWER).get("/batches/m/timeline").json()["jobs"]
    assert [j["job_id"] for j in jobs] == ["o"]
    secret = as_(app, VIEWER).get("/batches/secret/timeline")
    missing = as_(app, VIEWER).get("/batches/nope/timeline")
    assert secret.status_code == 404 == missing.status_code
    assert secret.json() == missing.json() == {"detail": "no such batch", "code": "batch_not_found"}


@pytest.mark.parametrize("token", [ALPHA, "wrong-" + VIEWER, ""])
def test_other_tokens_cannot_read_a_timeline(db_url, token):
    app, store, _ = make(db_url)
    seed_timeline(store)
    assert as_(app, token).get("/batches/t/timeline").status_code == 401


def test_a_bad_batch_name_is_a_422(db_url):
    app, *_ = make(db_url)
    assert as_(app, VIEWER).get("/batches/Bad_Name/timeline").status_code == 422


def test_the_timeline_says_when_it_was_cut_at_the_limit(db_url, monkeypatch):
    app, store, _ = make(db_url)
    for i in range(3):
        seed(store, f"j{i}", state="queued", batch="t", attempts=0, scene="s", shot=i)
    monkeypatch.setattr(store_mod, "TIMELINE_LIMIT", 3)
    body = as_(app, VIEWER).get("/batches/t/timeline").json()
    assert len(body["jobs"]) == 3 and body["truncated"] is False
    monkeypatch.setattr(store_mod, "TIMELINE_LIMIT", 2)
    body = as_(app, VIEWER).get("/batches/t/timeline").json()
    assert [j["job_id"] for j in body["jobs"]] == ["j0", "j1"] and body["truncated"] is True
