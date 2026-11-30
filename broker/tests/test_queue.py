"""GET /queue: how many jobs a worker could lease now (Q116, Q119). KEDA polls it to scale Kubernetes workers.

It answers with a `scaler` token: a registry entry with role "scaler" that can read this one number and do nothing
else. The count uses the scaler token's own clearance, so a scaler can never learn how much footage is waiting, and
the same "available" test as the claim, so a count of N means N leases would succeed.
"""

import hashlib
import json

import pytest
from conftest import make_store
from fastapi.testclient import TestClient
from fleet_broker.addressing import result_key
from fleet_broker.app import DATA_CLASSES, create_app
from fleet_broker.registry import parse_registry
from tokens import ADMIN

NOW = 1_800_000_000.0
WORKER = "kind-worker-token-0123456789abcdefghijkl"
SCALER = "kind-scaler-token-0123456789abcdefghijkl"
OPEN = frozenset({"open"})
ALL = ["footage", "derived", "open"]
QUERY = {"capability": "v1", "model": "m"}


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def registry(scaler_clearance=("open",)) -> str:
    return json.dumps(
        {
            "tokens": [
                {"name": "kind", "sha256": sha(WORKER), "clearance": ["open"]},
                {
                    "name": "kind-scaler",
                    "sha256": sha(SCALER),
                    "clearance": list(scaler_clearance),
                    "role": "scaler",
                },
            ]
        }
    )


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


def make(db_url, raw=None, clock=None, **jobs):
    """jobs: job_id -> data_class (all v1/m unless the id says otherwise)."""
    store = make_store(db_url)
    for job_id, data_class in jobs.items():
        model = "other" if job_id.startswith("other_model") else "m"
        store.add(job_id, "a" * 64, model, "v1", data_class=data_class)
    reg = parse_registry(raw or registry(), DATA_CLASSES)
    app = create_app(db_url, "", ADMIN, (), registry=reg, clock=clock or Clock())
    return app, store


def as_(app, token):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def count(app, token=SCALER, params=QUERY):
    r = as_(app, token).get("/queue", params=params)
    assert r.status_code == 200, r.text
    return r.json()["claimable"]


# --- the registry role ---


def test_a_scaler_entry_parses_and_a_plain_entry_is_a_worker():
    entries = {e.name: e for e in parse_registry(registry(), DATA_CLASSES)}
    assert entries["kind"].role == "worker"
    assert entries["kind-scaler"].role == "scaler"


@pytest.mark.parametrize("role", ["admin", "", 1, None, ["scaler"]])
def test_an_unknown_role_is_refused(role):
    raw = json.loads(registry())
    raw["tokens"][1]["role"] = role
    with pytest.raises(ValueError, match="role"):
        parse_registry(json.dumps(raw), DATA_CLASSES)


# --- who may ask ---


@pytest.mark.parametrize("token", [WORKER, ADMIN, "", "not-a-token-0123456789abcdefghijklmnop"])
def test_only_a_scaler_token_may_read_the_queue(db_url, token):
    app, _ = make(db_url, a="open")
    assert as_(app, token).get("/queue", params=QUERY).status_code == 401


@pytest.mark.parametrize(
    "path,body",
    [
        ("/lease", {"capabilities": ["v1"], "models": ["m"]}),
        ("/heartbeat", {"job_id": "a", "lease_token": "t"}),
        ("/complete", {"job_id": "a", "lease_token": "t", "result_key": "f" * 64}),
    ],
)
def test_a_scaler_token_is_not_a_worker_token(db_url, path, body):
    app, store = make(db_url, a="open")
    assert as_(app, SCALER).post(path, json=body).status_code == 401
    assert store.get("a")["state"] == "queued"  # nothing was leased


def test_the_query_must_name_a_capability_and_a_model(db_url):
    app, _ = make(db_url, a="open")
    for params in ({}, {"capability": "v1"}, {"model": "m"}):
        assert as_(app, SCALER).get("/queue", params=params).status_code == 422


# --- what is counted ---


def test_counts_only_the_scaler_tokens_clearance(db_url):
    app, _ = make(db_url, a="open", b="open", f="footage", d="derived", n=None)
    assert count(app) == 2  # never the footage, derived or NULL (footage) rows


def test_a_scaler_cleared_for_more_counts_more(db_url):
    app, _ = make(db_url, raw=registry(ALL), a="open", f="footage", n=None)
    assert count(app) == 3


def test_counts_only_the_asked_capability_and_model(db_url):
    app, _ = make(db_url, a="open", other_model_1="open")
    assert count(app) == 1
    assert count(app, params={"capability": "v2", "model": "m"}) == 0
    assert count(app, params=[("capability", "v1"), ("model", "m"), ("model", "other")]) == 2


def test_a_live_lease_is_not_waiting_but_an_expired_one_is(db_url):
    clock = Clock()
    app, store = make(db_url, clock=clock, a="open", b="open")
    store.claim(NOW, 60, OPEN, {"v1"}, {"m"})
    assert count(app) == 1
    clock.now = NOW + 61  # the lease ran out: the claim would hand the job out again
    assert count(app) == 2


def test_a_job_out_of_attempts_is_not_counted(db_url):
    clock = Clock()
    app, store = make(db_url, clock=clock, a="open")
    for i in range(3):  # make_store's max_attempts
        store.claim(NOW + 61 * i, 60, OPEN, {"v1"}, {"m"})
    clock.now = NOW + 61 * 3
    assert count(app) == 0
    assert store.claim(clock.now, 60, OPEN, {"v1"}, {"m"}) is None


def test_done_and_cancelled_jobs_are_not_counted(db_url):
    app, store = make(db_url, a="open", b="open", c="open")
    c = store.claim(NOW, 60, OPEN, {"v1"}, {"m"})
    store.complete(c.job_id, c.lease_token, result_key("a" * 64, "m", "v1"))
    store.cancel("b")
    assert count(app) == 1


def test_the_count_is_exactly_what_the_claim_hands_out(db_url):
    clock = Clock()
    app, store = make(
        db_url, clock=clock, a="open", b="open", c="open", f="footage", other_model_x="open"
    )
    store.claim(NOW, 60, OPEN, {"v1"}, {"m"})  # one live lease
    n = count(app)
    leased = 0
    while store.claim(NOW, 60, OPEN, {"v1"}, {"m"}) is not None:
        leased += 1
    assert n == leased == 2


def test_reading_the_queue_changes_nothing(db_url):
    app, store = make(db_url, a="open")
    for _ in range(3):
        count(app)
    job = store.get("a")
    assert (job["state"], job["attempts"]) == ("queued", 0)


def test_a_flood_of_queue_reads_is_rate_limited(db_url):
    app, _ = make(db_url, a="open")
    c = as_(app, SCALER)
    statuses = {c.get("/queue", params=QUERY).status_code for _ in range(30)}
    assert statuses == {200, 429}


def test_a_scaler_token_cannot_join_a_trace():
    # The broker accepts a caller's traceparent only from workers (ADR 0018): a scaler is not one.
    from fleet_broker.registry import Registry

    reg = Registry(parse_registry(registry(), DATA_CLASSES))
    assert reg.is_worker(f"Bearer {WORKER}")
    assert not reg.is_worker(f"Bearer {SCALER}")
    assert not reg.is_worker("Bearer nobody")
