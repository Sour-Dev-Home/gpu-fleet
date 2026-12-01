"""POST /fail (phase 9b, Q151, ADR 0039): a worker reports a failed attempt, with a reason and a short
code-plus-counts detail, and the broker requeues or dead-letters the job at once."""

import hashlib
import json

import psycopg
import pytest
from conftest import make_store
from fastapi.testclient import TestClient
from fleet_broker import telemetry
from fleet_broker.app import DATA_CLASSES, create_app
from fleet_broker.registry import parse_registry
from tokens import ADMIN, WORKER

NOW = 1_800_000_000.0
TTL = 60.0
ALL = {"footage", "derived", "open"}
LEASE = {"capabilities": ["v1"], "models": ["m"]}
JOB = {
    "job_id": "j",
    "input_sha256": "a" * 64,
    "model": "m",
    "prompt_version": "v1",
    "data_class": "open",
    "batch": "b1",
}
VIEWER = "viewer-token-0123456789abcdefghijklmnop"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


class Counting(telemetry.Metrics):
    def __init__(self) -> None:
        self.fails: list[tuple] = []

    def failed(self, reason, outcome, token=""):
        self.fails.append((reason, outcome, token))


def setup(db_url, max_attempts=3, metrics=None):
    clock = Clock()
    registry = parse_registry(
        json.dumps(
            {
                "tokens": [
                    {
                        "name": "pc",
                        "sha256": hashlib.sha256(WORKER.encode()).hexdigest(),
                        "clearance": sorted(ALL),
                    },
                    {
                        "name": "watch",
                        "sha256": hashlib.sha256(VIEWER.encode()).hexdigest(),
                        "clearance": sorted(ALL),
                        "role": "viewer",
                    },
                ]
            }
        ),
        DATA_CLASSES,
    )
    app = create_app(
        db_url, "", ADMIN, (), registry=registry, clock=clock, ttl_seconds=TTL,
        max_attempts=max_attempts, metrics=metrics,
    )  # fmt: skip

    def as_(token):
        return TestClient(app, headers={"Authorization": f"Bearer {token}"})

    admin, worker, viewer = as_(ADMIN), as_(WORKER), as_(VIEWER)
    assert admin.post("/jobs", json=JOB).status_code == 201
    return admin, worker, viewer, clock, make_store(db_url)


def lease(worker):
    r = worker.post("/lease", json=LEASE)
    assert r.status_code == 200, r.text
    return r.json()


def body(leased, **over):
    return {
        "job_id": leased["job_id"],
        "lease_token": leased["lease_token"],
        "reason": "bad_output",
        "detail": "json parse failed at char 412",
        "retryable": True,
    } | over


# --- the transitions ---


def test_a_retryable_fail_requeues_the_job_and_stores_the_error(db_url):
    _, worker, _, _, store = setup(db_url)
    leased = lease(worker)
    r = worker.post("/fail", json=body(leased))
    assert r.status_code == 204 and r.content == b""
    row = store.get("j")
    assert row["state"] == "queued"
    assert row["last_error"] == "bad_output: json parse failed at char 412"
    assert row["attempts"] == 1  # the claim counted this attempt; the fail adds nothing
    again = lease(worker)  # claimable at once, no wait for the lease to run out
    assert again["attempts"] == 2 and again["lease_token"] != leased["lease_token"]


def test_a_retryable_fail_at_max_attempts_is_dead(db_url):
    _, worker, _, _, store = setup(db_url, max_attempts=2)
    assert worker.post("/fail", json=body(lease(worker))).status_code == 204
    assert store.get("j")["state"] == "queued"
    assert worker.post("/fail", json=body(lease(worker))).status_code == 204  # attempt 2 of 2
    row = store.get("j")
    assert (row["state"], row["attempts"]) == ("dead", 2)
    assert worker.post("/lease", json=LEASE).status_code == 204  # never leased again


def test_a_non_retryable_fail_is_dead_at_once(db_url):
    _, worker, _, _, store = setup(db_url)
    leased = lease(worker)
    r = worker.post("/fail", json=body(leased, reason="bad_input", retryable=False))
    assert r.status_code == 204
    row = store.get("j")
    assert (row["state"], row["attempts"]) == ("dead", 1)
    assert row["last_error"] == "bad_input: json parse failed at char 412"


def test_an_empty_detail_stores_just_the_reason(db_url):
    _, worker, _, _, store = setup(db_url)
    assert worker.post("/fail", json=body(lease(worker), detail="")).status_code == 204
    assert store.get("j")["last_error"] == "bad_output"


def test_leased_by_is_unchanged_by_a_fail(db_url):
    _, worker, _, _, store = setup(db_url)
    worker.post("/fail", json=body(lease(worker)))
    assert store.get("j")["leased_by"] == "pc"


# --- refusals ---


def test_a_repeat_fail_with_the_same_lease_is_the_lost_lease_409(db_url):
    _, worker, _, _, store = setup(db_url)
    leased = lease(worker)
    assert worker.post("/fail", json=body(leased)).status_code == 204
    r = worker.post("/fail", json=body(leased, reason="oom", detail="again"))
    assert (r.status_code, r.json()) == (409, {"detail": "lease lost"})
    assert (
        store.get("j")["last_error"] == "bad_output: json parse failed at char 412"
    )  # not replaced


def test_the_lost_lease_refusal_is_the_same_as_heartbeats(db_url):
    _, worker, _, _, _ = setup(db_url)
    leased = lease(worker)
    ref = {"job_id": leased["job_id"], "lease_token": "x" * 22}
    hb = worker.post("/heartbeat", json=ref)
    fail = worker.post("/fail", json=body(leased, lease_token="x" * 22))
    assert (fail.status_code, fail.json()) == (hb.status_code, hb.json()) == (409, hb.json())


def test_a_stale_lease_after_a_re_lease_is_409_and_changes_nothing(db_url):
    _, worker, _, clock, store = setup(db_url)
    old = lease(worker)
    clock.now += TTL + 1  # the lease ran out; the next claim re-leases it
    new = lease(worker)
    assert worker.post("/fail", json=body(old)).status_code == 409
    row = store.get("j")
    assert row["state"] == "leased" and row["last_error"] is None
    assert worker.post("/fail", json=body(new)).status_code == 204


def test_an_unknown_job_is_409_like_any_lost_lease(db_url):
    _, worker, _, _, _ = setup(db_url)
    r = worker.post("/fail", json={**body(lease(worker)), "job_id": "nope"})
    assert (r.status_code, r.json()) == (409, {"detail": "lease lost"})


def test_a_cancelled_job_cannot_be_failed(db_url):
    admin, worker, _, _, store = setup(db_url)
    leased = lease(worker)
    admin.post("/jobs/j/cancel")
    assert worker.post("/fail", json=body(leased)).status_code == 409
    assert store.get("j")["state"] == "cancelled"


def test_a_done_job_cannot_be_failed(db_url):
    _, worker, _, _, store = setup(db_url)
    leased = lease(worker)
    with store.pool.connection() as conn:
        conn.execute("UPDATE jobs SET state = 'done' WHERE job_id = 'j'")
    assert worker.post("/fail", json=body(leased)).status_code == 409


@pytest.mark.parametrize("token", [ADMIN, VIEWER, "wrong-token-0123456789abcdefghijklmnopqr", ""])
def test_only_a_worker_token_may_fail(db_url, token):
    _, worker, _, _, store = setup(db_url)
    leased = lease(worker)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    other = TestClient(worker.app, headers=headers)
    assert other.post("/fail", json=body(leased)).status_code == 401
    assert store.get("j")["state"] == "leased"


# --- validation ---


@pytest.mark.parametrize("reason", ["", "other", "BAD_OUTPUT", "oom ", None, 3])
def test_an_unknown_reason_is_422(db_url, reason):
    _, worker, _, _, store = setup(db_url)
    r = worker.post("/fail", json=body(lease(worker), reason=reason))
    assert r.status_code == 422
    assert store.get("j")["state"] == "leased"


@pytest.mark.parametrize("reason", ["bad_output", "bad_input", "model_error", "oom", "timeout"])
def test_every_documented_reason_is_accepted(db_url, reason):
    _, worker, _, _, store = setup(db_url)
    assert worker.post("/fail", json=body(lease(worker), reason=reason)).status_code == 204
    assert store.get("j")["last_error"].startswith(reason + ": ")


def test_a_detail_of_200_characters_is_accepted_and_201_is_422(db_url):
    _, worker, _, _, store = setup(db_url)
    leased = lease(worker)
    assert worker.post("/fail", json=body(leased, detail="x" * 201)).status_code == 422
    assert store.get("j")["state"] == "leased"
    assert worker.post("/fail", json=body(leased, detail="x" * 200)).status_code == 204


@pytest.mark.parametrize(
    "detail",
    ["tab\there", "line\nbreak", "esc\x1b[31m", "\x7f", "café", "☃", "nul\x00", "\x9b"],
)
def test_a_detail_must_be_printable_ascii(db_url, detail):
    _, worker, _, _, store = setup(db_url)
    r = worker.post("/fail", json=body(lease(worker), detail=detail))
    assert r.status_code == 422
    assert store.get("j")["last_error"] is None


def test_a_missing_or_extra_field_is_422(db_url):
    _, worker, _, _, _ = setup(db_url)
    leased = lease(worker)
    for field in ("job_id", "lease_token", "reason", "detail", "retryable"):
        partial = {k: v for k, v in body(leased).items() if k != field}
        assert worker.post("/fail", json=partial).status_code == 422, field
    assert worker.post("/fail", json=body(leased) | {"model_text": "hi"}).status_code == 422
    assert worker.post("/fail", json=body(leased, retryable="maybe")).status_code == 422


# --- telemetry ---


def test_fails_are_counted_by_reason_and_outcome(db_url):
    metrics = Counting()
    _, worker, _, _, _ = setup(db_url, max_attempts=2, metrics=metrics)
    worker.post("/fail", json=body(lease(worker), reason="oom"))
    worker.post("/fail", json=body(lease(worker), reason="timeout"))  # attempt 2 of 2: dead
    assert metrics.fails == [("oom", "requeued", "pc"), ("timeout", "dead", "pc")]


def test_a_refused_fail_is_not_counted(db_url):
    metrics = Counting()
    _, worker, _, _, _ = setup(db_url, metrics=metrics)
    leased = lease(worker)
    worker.post("/fail", json=body(leased, lease_token="x" * 22))
    assert metrics.fails == []


def test_the_otel_counter_has_only_low_cardinality_labels():
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    reader = InMemoryMetricReader()
    m = telemetry.OtelMetrics(MeterProvider(metric_readers=[reader]), stats=lambda: (0.0, None))
    m.failed("oom", "dead", "pc")
    points = [
        p
        for rm in reader.get_metrics_data().resource_metrics
        for sm in rm.scope_metrics
        for metric in sm.metrics
        if metric.name == "fleet.jobs.failed"
        for p in metric.data.data_points
    ]
    assert len(points) == 1 and points[0].value == 1
    assert dict(points[0].attributes) == {"reason": "oom", "outcome": "dead", "token": "pc"}


# --- the progress view ---


def test_the_batch_view_shows_last_error_next_to_each_dead_job(db_url):
    _, worker, viewer, _, _ = setup(db_url)
    worker.post("/fail", json=body(lease(worker), reason="oom", detail="frames=8", retryable=False))
    dead = viewer.get("/batches/b1").json()["stuck"]["dead"]
    assert dead == [
        {"job_id": "j", "attempts": 1, "last_leased_by": "pc", "last_error": "oom: frames=8"}
    ]


def test_a_dead_job_without_a_reported_error_has_a_null_last_error(db_url):
    _, worker, viewer, clock, _ = setup(db_url, max_attempts=1)
    lease(worker)
    clock.now += TTL + 1  # the lease ran out at max attempts: dead by lazy expiry, never reported
    dead = viewer.get("/batches/b1").json()["stuck"]["dead"]
    assert dead[0]["last_error"] is None


# --- the migration ---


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


def test_an_older_database_gains_last_error_scene_and_shot_as_nulls(db_url):
    with psycopg.connect(db_url, autocommit=True) as db:
        db.execute(OLD_SCHEMA)
    row = make_store(db_url).get("old")
    assert (row["last_error"], row["scene"], row["shot"]) == (None, None, None)
    make_store(db_url)  # a second start is a no-op
