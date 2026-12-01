"""Batches (phase 9a, ADR 0038): the `batch` label on jobs, who leased and finished each one, and the
read-only progress view (GET /batches, GET /batches/{batch}) behind the `viewer` registry role.
"""

import hashlib
import json

import psycopg
import pytest
from conftest import make_store
from fastapi.testclient import TestClient
from fleet_broker import progress
from fleet_broker.addressing import result_key
from fleet_broker.app import DATA_CLASSES, create_app
from fleet_broker.registry import parse_registry
from tokens import ADMIN

NOW = 1_800_000_000.0
TTL = 60.0
ALPHA = "alpha-worker-token-0123456789abcdefghij"
BETA = "beta-worker-token-0123456789abcdefghijk"
VIEWER = "viewer-token-0123456789abcdefghijklmnop"
SCALER = "scaler-token-0123456789abcdefghijklmnop"
ALL = ["footage", "derived", "open"]
ANY = {"clearance": ALL, "capabilities": ["v1"], "models": ["m", "m2"]}


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def registry(viewer_clearance=("open", "derived")) -> list:
    return parse_registry(
        json.dumps(
            {
                "tokens": [
                    {"name": "alpha", "sha256": sha(ALPHA), "clearance": ALL},
                    {"name": "beta", "sha256": sha(BETA), "clearance": ALL},
                    {
                        "name": "watch",
                        "sha256": sha(VIEWER),
                        "clearance": list(viewer_clearance),
                        "role": "viewer",
                    },
                    {"name": "kscale", "sha256": sha(SCALER), "clearance": ALL, "role": "scaler"},
                ]
            }
        ),
        DATA_CLASSES,
    )


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


def make(db_url, viewer_clearance=("open", "derived"), clock=None):
    clock = clock or Clock()
    app = create_app(
        db_url, "", ADMIN, (), registry=registry(viewer_clearance), clock=clock, ttl_seconds=TTL
    )
    return app, make_store(db_url), clock


def as_(app, token):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def job(job_id="j", **over):
    body = {
        "job_id": job_id,
        "input_sha256": "a" * 64,
        "model": "m",
        "prompt_version": "v1",
        "data_class": "open",
    }
    return body | over


def seed(store, job_id, *, state, batch="b1", model="m", data_class="open", attempts=1, **cols):
    """A job in exactly the given state, set with plain SQL: the controlled-clock scenarios need rows
    the claim would never produce in this order."""
    store.add(job_id, "a" * 64, model, "v1", data_class=data_class, batch=batch, now=NOW - 5000)
    sets = {"state": state, "attempts": attempts} | cols
    with store.pool.connection() as conn:
        conn.execute(
            "UPDATE jobs SET " + ", ".join(f"{k} = %s" for k in sets) + " WHERE job_id = %s",
            (*sets.values(), job_id),
        )


def seed_scenario(store):
    seed(store, "j1", state="done", done_by="alpha", done_at=NOW - 1990, leased_by="alpha",
         lease_expires_at=NOW - 1930)  # fmt: skip
    seed(store, "j2", state="done", done_by="beta", done_at=NOW - 290, leased_by="beta",
         lease_expires_at=NOW - 340)  # fmt: skip
    seed(store, "j3", state="done", done_by="alpha", done_at=NOW - 100, leased_by="alpha",
         lease_expires_at=NOW - 150, attempts=2)  # fmt: skip
    seed(store, "j4", state="done", done_by="alpha", done_at=NOW - 10, leased_by="alpha",
         lease_expires_at=NOW + 20, model="m2", data_class="derived")  # fmt: skip
    seed(store, "j5", state="leased", leased_by="alpha", lease_expires_at=NOW + 30)
    seed(store, "j6", state="leased", leased_by="beta", lease_expires_at=NOW - 100, attempts=2)
    seed(store, "j7", state="queued", attempts=0)
    seed(store, "j8", state="queued", attempts=0)
    seed(store, "j9", state="dead", leased_by="alpha", lease_expires_at=NOW - 500, attempts=3)
    seed(store, "j10", state="cancelled", attempts=0)
    seed(store, "x1", state="queued", batch="other", attempts=0)
    seed(store, "plain", state="queued", batch=None, attempts=0)


# --- schema ---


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


def test_an_older_database_gains_the_batch_columns_with_nulls_and_the_index(db_url):
    with psycopg.connect(db_url, autocommit=True) as db:
        db.execute(OLD_SCHEMA)
    s = make_store(db_url)  # runs the migration
    row = s.get("old")
    assert (row["batch"], row["leased_by"], row["done_by"]) == (None, None, None)
    with s.pool.connection() as conn:
        names = {r["indexname"] for r in conn.execute("SELECT indexname FROM pg_indexes")}
    assert "jobs_batch_state_idx" in names
    make_store(db_url)  # a second start must not fail


# --- enqueue ---


@pytest.mark.parametrize("batch", ["a", "0", "run-1", "a" * 63, "9-lives"])
def test_a_valid_batch_is_stored(db_url, batch):
    app, store, _ = make(db_url)
    r = as_(app, ADMIN).post("/jobs", json=job(batch=batch))
    assert r.status_code == 201, r.text
    assert store.get("j")["batch"] == batch


@pytest.mark.parametrize(
    "batch", ["", "A", "-a", "a_b", "a" * 64, "a b", "a\n", "a/b", "é", "a.b", 5, ["a"]]
)
def test_an_invalid_batch_is_a_422_and_stores_nothing(db_url, batch):
    app, store, _ = make(db_url)
    assert as_(app, ADMIN).post("/jobs", json=job(batch=batch)).status_code == 422
    assert store.get("j") is None


def test_a_job_without_a_batch_has_none(db_url):
    app, store, _ = make(db_url)
    assert as_(app, ADMIN).post("/jobs", json=job()).status_code == 201
    assert store.get("j")["batch"] is None


# --- who leased and who finished ---


def lease(app, token, **extra):
    return as_(app, token).post("/lease", json={"capabilities": ["v1"], "models": ["m"], **extra})


def finish(app, token, leased, input_sha256="a" * 64):
    key = result_key(input_sha256, "m", "v1", None)
    r = as_(app, token).post("/complete", json={**leased, "result_key": key})
    assert r.status_code == 204, r.text
    return key


def test_leased_by_and_done_by_are_the_token_names(db_url):
    app, store, _ = make(db_url)
    as_(app, ADMIN).post("/jobs", json=job(batch="b1"))
    got = lease(app, BETA).json()
    row = store.get("j")
    assert row["leased_by"] == "beta" and row["done_by"] is None
    finish(app, BETA, {"job_id": got["job_id"], "lease_token": got["lease_token"]})
    row = store.get("j")
    assert (row["leased_by"], row["done_by"]) == ("beta", "beta")


def test_a_worker_cannot_name_itself(db_url):
    app, store, _ = make(db_url)
    as_(app, ADMIN).post("/jobs", json=job())
    assert lease(app, ALPHA, leased_by="beta").status_code == 422  # unknown field refused
    got = lease(app, ALPHA).json()
    r = as_(app, ALPHA).post(
        "/complete",
        json={
            "job_id": "j",
            "lease_token": got["lease_token"],
            "result_key": result_key("a" * 64, "m", "v1", None),
            "done_by": "beta",
        },
    )
    assert r.status_code == 422
    assert store.get("j")["done_by"] is None


def test_a_new_lease_changes_leased_by_and_a_repeat_completion_keeps_done_by(db_url):
    app, store, clock = make(db_url)
    as_(app, ADMIN).post("/jobs", json=job())
    lease(app, ALPHA)
    assert store.get("j")["leased_by"] == "alpha"
    clock.now += TTL + 1  # the lease runs out; another worker takes the job
    got = lease(app, BETA).json()
    assert store.get("j")["leased_by"] == "beta"
    ref = {"job_id": "j", "lease_token": got["lease_token"]}
    finish(app, BETA, ref)
    finish(app, BETA, ref)  # a retry after a lost response
    assert store.get("j")["done_by"] == "beta"
    # A repeat under another registry name (same lease token) is accepted but must not take over
    # done_by: first write wins, so a same-name repeat alone could not tell first from last.
    finish(app, ALPHA, ref)
    assert store.get("j")["done_by"] == "beta"


# --- the viewer role ---


def test_the_viewer_role_parses():
    assert {e.name: e.role for e in registry()}["watch"] == "viewer"


def test_a_viewer_can_read_both_routes(db_url):
    app, store, _ = make(db_url)
    seed_scenario(store)
    v = as_(app, VIEWER)
    assert v.get("/batches").status_code == 200
    assert v.get("/batches/b1").status_code == 200


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/lease", {"capabilities": ["v1"], "models": ["m"]}),
        ("POST", "/heartbeat", {"job_id": "j", "lease_token": "t"}),
        ("POST", "/complete", {"job_id": "j", "lease_token": "t", "result_key": "a" * 64}),
        (
            "POST",
            "/upload-url",
            {
                "job_id": "j",
                "lease_token": "t",
                "result_key": "a" * 64,
                "sha256": "a" * 64,
                "size": 1,
            },
        ),
        ("GET", "/queue?capability=v1&model=m", None),
        ("POST", "/jobs", job()),
        ("POST", "/jobs/j/cancel", None),
        ("POST", "/telemetry/flush", None),
    ],
)
def test_a_viewer_is_refused_everywhere_else(db_url, method, path, body):
    app, *_ = make(db_url)
    r = as_(app, VIEWER).request(method, path, json=body)
    assert r.status_code in (401, 403)


@pytest.mark.parametrize("token", [ALPHA, SCALER, ADMIN, "wrong-" + VIEWER, ""])
def test_other_tokens_cannot_read_batches(db_url, token):
    app, store, _ = make(db_url)
    seed_scenario(store)
    for path in ("/batches", "/batches/b1"):
        assert as_(app, token).get(path).status_code == 401


def test_viewer_requests_are_rate_limited_apart_from_the_scaler(db_url):
    app, *_ = make(db_url)
    v = as_(app, VIEWER)
    codes = [v.get("/batches").status_code for _ in range(12)]
    assert codes[:10] == [200] * 10 and codes[10] == 429  # burst 10, clock frozen
    assert (
        as_(app, SCALER).get("/queue", params={"capability": "v1", "model": "m"}).status_code == 200
    )


# --- the numbers ---


def detail(app, batch="b1", token=VIEWER):
    r = as_(app, token).get(f"/batches/{batch}")
    assert r.status_code == 200, r.text
    return r.json()


def test_counts_rate_eta_workers_and_stuck_signals_on_a_seeded_batch(db_url):
    app, store, _ = make(db_url)
    seed_scenario(store)
    d = detail(app)
    assert d["batch"] == "b1" and d["total"] == 10
    assert d["states"] == {"queued": 2, "leased": 2, "done": 4, "dead": 1, "cancelled": 1}
    assert d["data_classes"] == {"open": 9, "derived": 1}
    assert d["models"] == {"m": 9, "m2": 1}
    # done in the last 15 minutes: j2, j3, j4 (j1 finished 33 minutes ago)
    assert d["done_last_15m"] == 3
    assert d["rate_per_second"] == pytest.approx(3 / 900)
    assert d["eta_seconds"] == pytest.approx(4 / (3 / 900))  # queued 2 + leased 2 = 4 remaining
    workers = {w["name"]: w for w in d["workers"]}
    assert workers["alpha"] == {"name": "alpha", "done": 3, "last_activity": NOW - 10}
    # beta: done j2 at NOW-290; j6 leased at NOW-100-TTL (lease_expires_at - ttl) is the later one
    assert workers["beta"] == {"name": "beta", "done": 1, "last_activity": NOW - 100 - TTL}
    assert d["stuck"]["retried"] == 3  # j3, j6, j9 have attempts >= 2
    assert d["stuck"]["dead"] == [
        {"job_id": "j9", "attempts": 3, "last_leased_by": "alpha", "last_error": None}
    ]
    assert d["stuck"]["expired_leases"] == [{"worker": "beta", "jobs": 1}]  # j6; j5 (alpha) is live


def test_eta_is_null_when_nothing_finished_recently(db_url):
    app, store, _ = make(db_url)
    seed(store, "a", state="done", done_by="alpha", done_at=NOW - 3600)
    seed(store, "b", state="queued", attempts=0)
    d = detail(app)
    assert d["done_last_15m"] == 0 and d["rate_per_second"] == 0
    assert d["eta_seconds"] is None


def test_a_finished_batch_has_an_eta_of_zero_not_null(db_url):
    app, store, _ = make(db_url)
    seed(store, "a", state="done", done_by="alpha", done_at=NOW - 5)
    assert detail(app)["eta_seconds"] == 0


def test_dead_jobs_are_listed_at_most_twenty(db_url):
    app, store, _ = make(db_url)
    for i in range(25):
        seed(store, f"d{i:02}", state="dead", leased_by="beta", attempts=3)
    d = detail(app)
    assert d["states"]["dead"] == 25
    assert len(d["stuck"]["dead"]) == 20


def test_the_batch_list_has_totals_most_recent_activity_first(db_url):
    app, store, _ = make(db_url)
    seed_scenario(store)
    seed(store, "o2", state="done", batch="other", done_by="beta", done_at=NOW - 1)
    seed(store, "q1", state="queued", batch="quiet", attempts=0)
    listed = as_(app, VIEWER).get("/batches").json()["batches"]
    assert [b["batch"] for b in listed] == ["other", "b1", "quiet"]  # NOW-1, NOW-10, NOW-5000
    by_name = {b["batch"]: b for b in listed}
    assert by_name["b1"]["total"] == 10
    assert by_name["b1"]["states"] == {
        "queued": 2,
        "leased": 2,
        "done": 4,
        "dead": 1,
        "cancelled": 1,
    }
    assert by_name["other"]["states"]["done"] == 1


def seed_expired_at_max(store):
    """The last job of the batch ran out of lease at max attempts; no claim has dead-lettered it."""
    seed(store, "a", state="done", done_by="alpha", done_at=NOW - 5)
    seed(store, "z", state="leased", leased_by="beta", lease_expires_at=NOW - 30, attempts=3)


def test_a_lease_expired_at_max_attempts_reads_as_dead_without_a_claim(db_url):
    app, store, _ = make(db_url)
    seed_expired_at_max(store)
    d = detail(app)
    assert d["states"] == {"queued": 0, "leased": 0, "done": 1, "dead": 1, "cancelled": 0}
    assert d["stuck"]["dead"] == [
        {"job_id": "z", "attempts": 3, "last_leased_by": "beta", "last_error": None}
    ]
    assert d["stuck"]["expired_leases"] == []
    assert d["eta_seconds"] == 0  # nothing remains: the batch is finished
    listed = as_(app, VIEWER).get("/batches").json()["batches"]
    assert listed[0]["states"]["dead"] == 1 and listed[0]["states"]["leased"] == 0
    assert store.get("z")["state"] == "leased"  # the read wrote nothing


def test_a_lease_expired_below_max_attempts_is_still_leased_and_expired(db_url):
    app, store, _ = make(db_url)
    seed(store, "z", state="leased", leased_by="beta", lease_expires_at=NOW - 30, attempts=2)
    d = detail(app)
    assert d["states"]["leased"] == 1 and d["states"]["dead"] == 0
    assert d["stuck"]["expired_leases"] == [{"worker": "beta", "jobs": 1}]


def test_watch_exits_when_the_last_job_expired_at_max_attempts(db_url, monkeypatch):
    app, store, _ = make(db_url)
    seed_expired_at_max(store)

    def no_sleep(_):
        raise AssertionError("--watch kept waiting on a batch that can never finish")

    monkeypatch.setattr(progress, "_sleep", no_sleep)
    monkeypatch.setattr(progress, "fetch", lambda *a, **k: (200, detail(app)))
    env = {"FLEET_VIEWER_TOKEN": VIEWER}
    assert progress.main(["b1", "--watch"], env) == 0


def test_the_batch_list_leaves_out_batches_idle_for_over_thirty_days(db_url):
    app, store, _ = make(db_url)
    day = 86400
    seed(store, "old", state="done", batch="old", done_by="alpha", done_at=NOW - 31 * day,
         enqueued_at=NOW - 32 * day)  # fmt: skip
    seed(store, "new", state="done", batch="new", done_by="alpha", done_at=NOW - 29 * day,
         enqueued_at=NOW - 30 * day)  # fmt: skip
    listed = as_(app, VIEWER).get("/batches").json()["batches"]
    assert [b["batch"] for b in listed] == ["new"]
    assert as_(app, VIEWER).get("/batches/old").status_code == 200  # still asked for by name


def test_the_batch_list_shows_at_most_fifty(db_url):
    app, store, _ = make(db_url)
    with store.pool.connection() as conn:
        conn.execute(
            "INSERT INTO jobs (job_id, input_sha256, model, prompt_version, data_class, batch,"
            " enqueued_at) SELECT 'g' || i, 'a', 'm', 'v1', 'open', 'g' || i, %s + i"
            " FROM generate_series(1, 60) AS i",
            (NOW - 5000,),
        )
    listed = as_(app, VIEWER).get("/batches").json()["batches"]
    assert len(listed) == 50
    assert listed[0]["batch"] == "g60"  # the newest first


def test_an_unknown_batch_is_a_404(db_url):
    app, *_ = make(db_url)
    r = as_(app, VIEWER).get("/batches/nope")
    assert r.status_code == 404


def test_a_malformed_batch_in_the_path_is_a_422(db_url):
    app, *_ = make(db_url)
    assert as_(app, VIEWER).get("/batches/Bad_Name").status_code == 422


# --- clearance ---


def seed_mixed(store):
    seed(store, "o", state="queued", batch="mixed", data_class="open", attempts=0)
    seed(store, "d", state="queued", batch="mixed", data_class="derived", attempts=0)
    seed(store, "f", state="queued", batch="mixed", data_class="footage", attempts=0)
    seed(store, "n", state="queued", batch="mixed", data_class=None, attempts=0)  # NULL: footage
    seed(store, "f2", state="queued", batch="secret", data_class="footage", attempts=0)


def test_the_viewer_counts_only_jobs_within_its_clearance(db_url):
    app, store, _ = make(db_url, viewer_clearance=("open",))
    seed_mixed(store)
    d = detail(app, "mixed")
    assert d["total"] == 1 and d["data_classes"] == {"open": 1}
    listed = as_(app, VIEWER).get("/batches").json()["batches"]
    assert [(b["batch"], b["total"]) for b in listed] == [("mixed", 1)]


def test_a_batch_with_nothing_visible_is_a_404_and_unlisted(db_url):
    app, store, _ = make(db_url, viewer_clearance=("open",))
    seed_mixed(store)
    assert as_(app, VIEWER).get("/batches/secret").status_code == 404
    assert "secret" not in json.dumps(as_(app, VIEWER).get("/batches").json())


def test_a_footage_viewer_sees_null_class_jobs_as_footage(db_url):
    app, store, _ = make(db_url, viewer_clearance=("footage",))
    seed_mixed(store)
    d = detail(app, "mixed")
    assert d["total"] == 2 and d["data_classes"] == {"footage": 2}


def test_stuck_signals_respect_clearance_too(db_url):
    app, store, _ = make(db_url, viewer_clearance=("open",))
    seed(
        store,
        "fd",
        state="dead",
        batch="mixed",
        data_class="footage",
        leased_by="alpha",
        attempts=3,
    )
    seed(store, "od", state="dead", batch="mixed", data_class="open", leased_by="beta", attempts=3)
    d = detail(app, "mixed")
    assert [x["job_id"] for x in d["stuck"]["dead"]] == ["od"]
    assert d["stuck"]["retried"] == 1


# --- what the response never holds ---


def test_the_response_has_no_inputs_result_keys_urls_hashes_or_tokens(db_url):
    app, store, _ = make(db_url)
    as_(app, ADMIN).post("/jobs", json=job("j", batch="b1", input_sha256="c" * 64))
    got = lease(app, ALPHA).json()
    key = finish(app, ALPHA, {"job_id": "j", "lease_token": got["lease_token"]}, "c" * 64)
    assert store.get("j")["result_key"] == key
    seed(store, "dead1", state="dead", leased_by="alpha", attempts=3)
    seen = as_(app, VIEWER).get("/batches/b1").text + as_(app, VIEWER).get("/batches").text
    for secret in (key, "c" * 64, "a" * 64, got["lease_token"], ALPHA, VIEWER, "result_key"):
        assert secret not in seen
    assert "http" not in seen and "sha256" not in seen
    assert hashlib.sha256(got["lease_token"].encode()).hexdigest() not in seen
