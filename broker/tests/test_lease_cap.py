"""ADR 0044: a registry entry's max_leases caps the unexpired leases its token holds at once.
At the cap, POST /lease answers 204, the same as an empty queue."""

import threading

import psycopg
import pytest
from conftest import make_store
from fastapi.testclient import TestClient
from fleet_broker.app import DATA_CLASSES, create_app
from fleet_broker.registry import parse_registry
from fleet_broker.store import LEASE_CAP_LOCK_SPACE, result_key_for
from test_token_registry import CAPS, PC, entry, job, registry_json
from tokens import ADMIN

FRIEND = "friend-worker-token-0123456789abcdefghi"  # a test value, not a secret
NOW = 1_800_000_000.0
REG = registry_json(
    {**entry("friend", FRIEND, ["open"]), "max_leases": 1},
    entry("pc", PC, ["footage", "derived", "open"]),
)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


def make(db_url, clock):
    reg = parse_registry(REG, DATA_CLASSES)
    return create_app(db_url, "", ADMIN, (), registry=reg, ttl_seconds=60, clock=clock)


def as_(app, token):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def enqueue(app, *ids):
    admin = as_(app, ADMIN)
    for job_id in ids:
        assert admin.post("/jobs", json=job(job_id, "open")).status_code == 201


def test_a_capped_token_gets_no_second_job_while_it_holds_one(db_url):
    app = make(db_url, Clock())
    enqueue(app, "a", "b")
    first = as_(app, FRIEND).post("/lease", json=CAPS)
    assert (first.status_code, first.json()["job_id"]) == (200, "a")
    assert as_(app, FRIEND).post("/lease", json=CAPS).status_code == 204  # as for an empty queue
    # the cap is the token's, not the queue's: an uncapped token still gets b
    assert as_(app, PC).post("/lease", json=CAPS).json()["job_id"] == "b"


def test_an_uncapped_token_holds_several(db_url):
    app = make(db_url, Clock())
    enqueue(app, "a", "b")
    pc = as_(app, PC)
    assert [pc.post("/lease", json=CAPS).status_code for _ in range(2)] == [200, 200]


def test_a_finished_job_frees_the_slot(db_url):
    app = make(db_url, Clock())
    enqueue(app, "a", "b")
    w = as_(app, FRIEND)
    got = w.post("/lease", json=CAPS).json()
    key = result_key_for(make_store(db_url).upload_facts(got["job_id"], got["lease_token"]))
    done = w.post(
        "/complete",
        json={"job_id": got["job_id"], "lease_token": got["lease_token"], "result_key": key},
    )
    assert done.status_code == 204
    assert w.post("/lease", json=CAPS).json()["job_id"] == "b"


def test_an_expired_lease_does_not_count(db_url):
    # A contributor whose PC crashed gets a job again one TTL later, not never.
    clock = Clock()
    app = make(db_url, clock)
    enqueue(app, "a", "b")
    w = as_(app, FRIEND)
    assert w.post("/lease", json=CAPS).json()["job_id"] == "a"
    clock.now += 60  # expires_at == now: expired (AVAILABLE_SQL treats <= now as free)
    again = w.post("/lease", json=CAPS)
    assert (again.status_code, again.json()["job_id"]) == (200, "a")  # the oldest available


def _claim(store, name):
    return store.claim(NOW, 60, ["open"], ["v1"], ["m"], leased_by=name, max_leases=1)


def test_two_lease_requests_of_one_capped_token_take_turns(db_url):
    # READ COMMITTED would let two concurrent claims both count 0 before either writes its lease.
    store = make_store(db_url)
    store.add("a", "a" * 64, "m", "v1", data_class="open")
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute(
            "SELECT pg_advisory_lock(%s::integer, hashtext(%s))", (LEASE_CAP_LOCK_SPACE, "friend")
        )
        got = []
        t = threading.Thread(target=lambda: got.append(_claim(store, "friend")))
        t.start()
        t.join(0.5)
        assert t.is_alive(), "the capped claim did not wait for its token's lock"
        holder.execute(
            "SELECT pg_advisory_unlock(%s::integer, hashtext(%s))", (LEASE_CAP_LOCK_SPACE, "friend")
        )
        t.join(5)
        assert not t.is_alive() and got[0] is not None and got[0].job_id == "a"
    finally:
        holder.close()


def test_an_uncapped_claim_takes_no_lock(db_url):
    store = make_store(db_url)
    store.add("a", "a" * 64, "m", "v1", data_class="open")
    holder = psycopg.connect(db_url, autocommit=True)
    try:
        holder.execute(
            "SELECT pg_advisory_lock(%s::integer, hashtext(%s))", (LEASE_CAP_LOCK_SPACE, "pc")
        )
        got = []
        t = threading.Thread(
            target=lambda: got.append(store.claim(NOW, 60, ["open"], ["v1"], ["m"], leased_by="pc"))
        )
        t.start()
        t.join(5)
        assert not t.is_alive() and got[0] is not None  # the maintainer's workers never wait
    finally:
        holder.close()


def test_a_cap_without_a_name_is_refused(db_url):
    with pytest.raises(ValueError, match="name"):
        make_store(db_url).claim(NOW, 60, ["open"], ["v1"], ["m"], max_leases=1)
