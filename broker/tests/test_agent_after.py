"""ADR 0130: a job may name jobs it comes `after`. The broker leases it only once every one is done, refuses unknown ids
and self-references, gives a lease back without counting an attempt, and ends a job whose predecessor will never merge."""

from conftest import make_store
from fleet_broker.app import DATA_CLASSES, create_app
from fleet_broker.registry import parse_registry
from fleet_broker.store import result_key_for
from test_agent_app import AGENT, LAPTOP, as_, enqueue, make
from test_token_registry import entry, registry_json
from tokens import ADMIN

NOW = 1_800_000_000.0


def add(s, job_id, after=None):
    s.add(
        job_id,
        "b" * 64,
        "claude-sonnet",
        "agent-v1",
        data_class="derived",
        now=NOW,
        after=after,
    )


def claim(s, now=NOW, by="w1"):
    return s.claim(now, 60, {"derived"}, {"agent-v1"}, {"claude-sonnet"}, leased_by=by)


def finish(s, got):
    assert s.complete(got.job_id, got.lease_token, result_key_for(s.get(got.job_id)), now=NOW)


# ---- the lease query ----


def test_a_job_waits_while_its_predecessor_is_not_done(db_url):
    s = make_store(db_url)
    add(s, "a")
    add(s, "b", after=["a"])
    got = claim(s)
    assert got.job_id == "a"
    assert claim(s) is None  # a is leased, not done: b stays queued
    finish(s, got)
    assert claim(s).job_id == "b"


def test_a_job_waits_for_every_predecessor(db_url):
    s = make_store(db_url)
    add(s, "a")
    add(s, "b")
    add(s, "c", after=["a", "b"])
    first, second = claim(s), claim(s)
    finish(s, first)
    assert claim(s) is None
    finish(s, second)
    assert claim(s).job_id == "c"


def test_a_dependent_never_leases_behind_a_cancelled_or_dead_predecessor(db_url):
    s = make_store(db_url)
    add(s, "a")
    add(s, "b", after=["a"])
    claim(s)
    assert s.cancel("a") == "cancelled"
    assert claim(s) is None
    assert s.claimable(NOW, {"derived"}, {"agent-v1"}, {"claude-sonnet"}) == 0  # GET /queue agrees


def test_other_jobs_flow_past_a_waiting_dependent(db_url):
    s = make_store(db_url)
    add(s, "a")
    add(s, "b", after=["a"])
    add(s, "c")
    assert [claim(s).job_id, claim(s).job_id, claim(s)] == ["a", "c", None]


def test_a_job_without_after_is_unchanged(db_url):
    s = make_store(db_url)
    add(s, "a")
    assert claim(s).job_id == "a"
    assert s.get("a")["after_jobs"] is None


def test_the_existing_ids_are_found(db_url):
    s = make_store(db_url)
    add(s, "a")
    assert s.existing(["a", "nope"]) == {"a"}


def test_posting_an_existing_job_again_does_not_change_its_after(db_url):
    # A job can only point at jobs that already exist, and re-posting changes nothing (ON CONFLICT DO NOTHING), so
    # an id can never refer forward: a cycle cannot be built.
    s = make_store(db_url)
    add(s, "a")
    add(s, "b", after=["a"])
    add(s, "a", after=["b"])  # the would-be cycle
    assert s.get("a")["after_jobs"] is None
    assert claim(s).job_id == "a"


# ---- releasing a lease ----


def test_a_release_requeues_without_counting_the_attempt(db_url):
    s = make_store(db_url)
    add(s, "a")
    got = claim(s)
    assert s.get("a")["attempts"] == 1
    assert s.release("a", got.lease_token, NOW, 60.0) is True
    row = s.get("a")
    assert (row["state"], row["attempts"], row["lease_token"]) == ("queued", 0, None)


def test_a_released_job_is_not_offered_until_its_delay_is_over(db_url):
    s = make_store(db_url)
    add(s, "a")
    add(s, "b")
    got = claim(s)
    s.release("a", got.lease_token, NOW, 60.0)
    assert claim(s).job_id == "b"  # a does not hold the head of the queue
    assert claim(s, now=NOW + 30) is None
    assert claim(s, now=NOW + 61).job_id == "a"


def test_a_stale_token_cannot_release(db_url):
    s = make_store(db_url)
    add(s, "a")
    got = claim(s)
    assert s.release("a", "not-the-token", NOW, 60.0) is False
    assert s.get("a")["state"] == "leased"
    finish(s, got)
    assert s.release("a", got.lease_token, NOW, 60.0) is False  # done: nothing to give back


# ---- blocked_by_predecessor ----


def test_block_ends_a_dependent_job_at_once(db_url):
    s = make_store(db_url)
    add(s, "a")
    add(s, "b", after=["a"])
    finish(s, claim(s))
    got = claim(s)
    assert s.block("b", got.lease_token, "blocked_by_predecessor: a") == "blocked"
    row = s.get("b")
    assert (row["state"], row["last_error"]) == ("dead", "blocked_by_predecessor: a")


def test_block_refuses_a_job_that_has_no_predecessor(db_url):
    # a worker token must not be able to kill an ordinary job (Q161)
    s = make_store(db_url)
    add(s, "a")
    got = claim(s)
    assert s.block("a", got.lease_token, "blocked_by_predecessor") == "no_predecessor"
    assert s.block("a", "not-the-token", "blocked_by_predecessor") is None
    assert s.get("a")["state"] == "leased"


# ---- through the HTTP API ----


def agent_job(job_id, **kw):
    return {
        "job_id": job_id, "input_sha256": "b" * 64, "model": "claude-sonnet", "prompt_version": "agent-v1",
        "data_class": "derived", "transport": "tailnet", "requires": ["profile:test"], **kw,
    }  # fmt: skip


def test_after_names_existing_jobs_only(db_url):
    app = make(db_url)
    admin = as_(app, ADMIN)
    enqueue(app, agent_job("a1"))
    assert admin.post("/jobs", json=agent_job("b1", after=["a1"])).status_code == 201
    r = admin.post("/jobs", json=agent_job("c1", after=["nope"]))
    assert (r.status_code, r.json()["code"]) == (422, "after_unknown")
    assert (
        as_(app, LAPTOP).post("/lease", json=AGENT).json()["job_id"] == "a1"
    )  # c1 was never queued


def test_after_refuses_self_reference_repeats_and_more_than_ten(db_url):
    app = make(db_url)
    admin = as_(app, ADMIN)
    enqueue(app, agent_job("a1"))
    assert admin.post("/jobs", json=agent_job("s1", after=["s1"])).status_code == 422
    assert admin.post("/jobs", json=agent_job("d1", after=["a1", "a1"])).status_code == 422
    assert admin.post("/jobs", json=agent_job("e1", after=[])).status_code == 422
    many = [f"j{i}" for i in range(11)]
    assert admin.post("/jobs", json=agent_job("m1", after=many)).status_code == 422
    for j in many[:10]:
        enqueue(app, agent_job(j))
    assert admin.post("/jobs", json=agent_job("m2", after=many[:10])).status_code == 201


def test_the_lease_skips_a_dependent_until_the_predecessor_is_done(db_url):
    app = make(db_url)
    enqueue(app, agent_job("a1"))
    enqueue(app, agent_job("b1", after=["a1"]))
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    assert lease["job_id"] == "a1"
    assert w.post("/lease", json=AGENT).status_code == 204
    s = make_store(db_url, migrate=False)
    s.complete("a1", lease["lease_token"], result_key_for(s.get("a1")), now=NOW)
    assert w.post("/lease", json=AGENT).json()["job_id"] == "b1"


def test_release_gives_the_lease_back_without_an_attempt(db_url):
    app = make(db_url)
    enqueue(app, agent_job("a1"))
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    assert lease["attempts"] == 1
    ref = {"job_id": "a1", "lease_token": lease["lease_token"]}
    assert w.post("/release", json=ref).status_code == 204
    assert w.post("/release", json=ref).status_code == 409  # the lease is gone
    assert w.post("/heartbeat", json=ref).status_code == 409


def test_release_needs_the_worker_role(db_url):
    app = make(db_url)
    enqueue(app, agent_job("a1"))
    assert as_(app, ADMIN).post(
        "/release", json={"job_id": "a1", "lease_token": "x" * 22}
    ).status_code in (401, 403)


def test_blocked_by_predecessor_ends_a_dependent_job_from_any_worker_token(db_url):
    app = make(db_url)
    enqueue(app, agent_job("a1"))
    enqueue(app, agent_job("b1", after=["a1"]))
    w = as_(app, LAPTOP)  # a derived-only token: its own retryable false would be ignored (Q161)
    first = w.post("/lease", json=AGENT).json()
    s = make_store(db_url, migrate=False)
    s.complete("a1", first["lease_token"], result_key_for(s.get("a1")), now=NOW)
    second = w.post("/lease", json=AGENT).json()
    body = {"job_id": "b1", "lease_token": second["lease_token"], "reason": "blocked_by_predecessor",
            "detail": "a1", "retryable": False}  # fmt: skip
    assert w.post("/fail", json=body).status_code == 204
    row = s.get("b1")
    assert (row["state"], row["last_error"]) == ("dead", "blocked_by_predecessor")


def test_blocked_by_predecessor_does_nothing_to_a_job_without_one(db_url):
    app = make(db_url)
    enqueue(app, agent_job("a1"))
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    body = {"job_id": "a1", "lease_token": lease["lease_token"], "reason": "blocked_by_predecessor",
            "detail": "", "retryable": False}  # fmt: skip
    r = w.post("/fail", json=body)
    assert (r.status_code, r.json()["code"]) == (
        422,
        "no_predecessor",
    )  # not 409: the lease is fine
    assert make_store(db_url, migrate=False).get("a1")["state"] == "leased"


def test_a_stale_lease_cannot_block_a_job(db_url):
    app = make(db_url)
    enqueue(app, agent_job("a1"))
    enqueue(app, agent_job("b1", after=["a1"]))
    w = as_(app, LAPTOP)
    first = w.post("/lease", json=AGENT).json()
    s = make_store(db_url, migrate=False)
    s.complete("a1", first["lease_token"], result_key_for(s.get("a1")), now=NOW)
    w.post("/lease", json=AGENT)
    body = {"job_id": "b1", "lease_token": "x" * 22, "reason": "blocked_by_predecessor",
            "detail": "", "retryable": False}  # fmt: skip
    assert w.post("/fail", json=body).status_code == 409
    assert s.get("b1")["state"] == "leased"


def test_a_token_cleared_for_open_only_may_not_block_a_job(db_url):
    # ADR 0130's exception to Q161 is for derived or footage tokens: a volunteer's open-only token keeps its limits
    volunteer = "volunteer-worker-token-0123456789abcdefg"  # a test value, not a secret
    reg = registry_json(
        entry("laptop", LAPTOP, ["derived", "open"]), entry("vol", volunteer, ["open"])
    )
    app = create_app(db_url, "", ADMIN, (), registry=parse_registry(reg, DATA_CLASSES), ttl_seconds=60,
                     clock=lambda: 1_800_000_000.0)  # fmt: skip
    enqueue(app, agent_job("a1", data_class="open"))
    enqueue(app, agent_job("b1", data_class="open", after=["a1"]))
    s = make_store(db_url, migrate=False)
    first = as_(app, volunteer).post("/lease", json=AGENT).json()
    s.complete("a1", first["lease_token"], result_key_for(s.get("a1")), now=NOW)
    second = as_(app, volunteer).post("/lease", json=AGENT).json()
    assert second["job_id"] == "b1"
    body = {"job_id": "b1", "lease_token": second["lease_token"], "reason": "blocked_by_predecessor",
            "detail": "", "retryable": False}  # fmt: skip
    r = as_(app, volunteer).post("/fail", json=body)
    assert (r.status_code, r.json()["code"]) == (422, "blocked_needs_clearance")
    assert s.get("b1")["state"] == "leased"  # untouched
