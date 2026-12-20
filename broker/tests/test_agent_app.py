"""ADR 0117 through the HTTP API: holds, pins and tailnet jobs, in local and S3 mode."""

import hashlib

from fastapi.testclient import TestClient
from fleet_broker.app import DATA_CLASSES, create_app
from fleet_broker.registry import parse_registry
from test_app import key_for
from test_presigned import FakeBucket
from test_token_registry import PC, entry, registry_json
from tokens import ADMIN

LAPTOP = "laptop-worker-token-0123456789abcdefghi"  # a test value, not a secret
REG = registry_json(
    entry("laptop", LAPTOP, ["derived", "open"]), entry("pc", PC, ["footage", "derived", "open"])
)
AGENT = {"capabilities": ["agent-v1"], "models": ["claude-sonnet"], "holds": ["profile:test"]}
HANDBACK = b'{"schema": "agent-handback-v1"}'
SHA = hashlib.sha256(HANDBACK).hexdigest()


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def make(db_url, bucket=None):
    reg = parse_registry(REG, DATA_CLASSES)
    return create_app(
        db_url, "", ADMIN, (), registry=reg, ttl_seconds=60, clock=Clock(), bucket=bucket
    )


def as_(app, token):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def agent_job(job_id="a1", **kw):
    return {
        "job_id": job_id, "input_sha256": "b" * 64, "model": "claude-sonnet", "prompt_version": "agent-v1",
        "data_class": "derived", "transport": "tailnet", "requires": ["profile:test"], **kw,
    }  # fmt: skip


def enqueue(app, job):
    assert as_(app, ADMIN).post("/jobs", json=job).status_code == 201
    return job


def complete(w, lease, job, **extra):
    body = {
        "job_id": lease["job_id"],
        "lease_token": lease["lease_token"],
        "result_key": key_for(job),
        **extra,
    }
    return w.post("/complete", json=body)


def test_a_job_with_requirements_waits_for_a_worker_that_holds_them(db_url):
    app = make(db_url)
    enqueue(app, agent_job(requires=["profile:metaphor"]))
    w = as_(app, LAPTOP)
    assert w.post("/lease", json=AGENT).status_code == 204
    assert w.post("/lease", json=AGENT | {"holds": ["profile:metaphor"]}).status_code == 200


def test_holds_are_names_and_at_most_32(db_url):
    w = as_(make(db_url), LAPTOP)
    assert w.post("/lease", json=AGENT | {"holds": [f"h{i}" for i in range(33)]}).status_code == 422
    assert w.post("/lease", json=AGENT | {"holds": ["has space"]}).status_code == 422


def test_a_pinned_job_goes_only_to_its_worker(db_url):
    app = make(db_url)
    enqueue(app, agent_job(pinned_to="laptop"))
    assert as_(app, PC).post("/lease", json=AGENT).status_code == 204
    assert as_(app, LAPTOP).post("/lease", json=AGENT).status_code == 200


def test_a_tailnet_job_needs_requirements(db_url):
    # Without `requires` any worker could lease an agent job (a repo checkout and a shell) it was never set up for.
    admin = as_(make(db_url), ADMIN)
    for bad in ({"requires": []}, {"requires": None}):
        r = admin.post("/jobs", json=agent_job(**bad))
        assert r.status_code == 422, bad
    no_key = {k: v for k, v in agent_job().items() if k != "requires"}
    assert admin.post("/jobs", json=no_key).status_code == 422


def test_a_tailnet_job_must_name_a_profile(db_url):
    # The routing intent: the job waits for a worker holding that profile; a bare tool name does not say which.
    admin = as_(make(db_url), ADMIN)
    assert admin.post("/jobs", json=agent_job(requires=["ghidra"])).status_code == 422
    assert (
        admin.post("/jobs", json=agent_job("p1", requires=["ghidra", "profile:x"])).status_code
        == 201
    )
    # the name must have the worker's profile shape, else no worker could ever lease the job
    for bad in ("profile:", "profile:Metaphor", "profile:-x", "profile:" + "a" * 41):
        r = admin.post("/jobs", json=agent_job(requires=[bad]))
        assert r.status_code == 422, bad
    # not only for tailnet jobs: other transports may use any requirement
    other = agent_job("o1", requires=["ghidra"]) | {"transport": None}
    assert admin.post("/jobs", json=other).status_code == 201


def test_requirements_are_not_repeated(db_url):
    admin = as_(make(db_url), ADMIN)
    r = admin.post("/jobs", json=agent_job(requires=["ghidra", "profile:metaphor", "ghidra"]))
    assert r.status_code == 422
    # not only for tailnet jobs
    plain = agent_job(requires=["x", "x"]) | {"transport": None}
    assert admin.post("/jobs", json=plain).status_code == 422


def test_the_shapes_fleet_agent_sends_are_accepted(db_url):
    admin = as_(make(db_url), ADMIN)
    submit = agent_job("s1", requires=["ghidra", "profile:metaphor"], serial_group="geometry")
    follow_up = agent_job("f1", requires=["profile:metaphor"], pinned_to="laptop", batch="agent")
    for job in (submit, follow_up):
        assert admin.post("/jobs", json=job).status_code == 201


def test_only_tailnet_is_a_transport(db_url):
    assert as_(make(db_url), ADMIN).post("/jobs", json=agent_job(transport="s3")).status_code == 422


def test_a_tailnet_lease_in_s3_mode_carries_no_urls(db_url):
    bucket = FakeBucket()
    app = make(db_url, bucket)
    enqueue(app, agent_job())
    lease = as_(app, LAPTOP).post("/lease", json=AGENT).json()
    assert lease["transport"] == "tailnet"
    assert "input_url" not in lease and "context_url" not in lease


def test_a_tailnet_job_completes_with_its_hash_and_no_stored_object(db_url):
    bucket = FakeBucket()
    app = make(db_url, bucket)
    job = enqueue(app, agent_job(data_class="open"))  # open: a class the broker would sign
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    assert complete(w, lease, job, sha256=SHA, size=len(HANDBACK)).status_code == 204
    assert bucket.heads == []  # S3 was never asked
    answer = (
        as_(app, ADMIN)
        .post("/results/download-urls", json={"job_ids": ["a1"], "sign": True})
        .json()
    )
    assert answer["jobs"] == [
        {"job_id": "a1", "state": "done", "attempts": 1, "result_sha256": SHA, "done_by": "laptop"}
    ]


def test_a_tailnet_job_in_local_mode_completes_too(db_url):
    app = make(db_url)
    job = enqueue(app, agent_job())
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    assert complete(w, lease, job, sha256=SHA, size=len(HANDBACK)).status_code == 204


def test_a_tailnet_completion_needs_its_hash_and_size(db_url):
    app = make(db_url, FakeBucket())
    job = enqueue(app, agent_job())
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    r = complete(w, lease, job)
    assert (r.status_code, r.json()["code"]) == (422, "result_undeclared")


def test_a_tailnet_job_gets_no_upload_url(db_url):
    app = make(db_url, FakeBucket())
    job = enqueue(app, agent_job())
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    r = w.post(
        "/upload-url",
        json={
            "job_id": "a1",
            "lease_token": lease["lease_token"],
            "result_key": key_for(job),
            "sha256": SHA,
            "size": 5,
        },
    )
    assert (r.status_code, r.json()["code"]) == (422, "tailnet_job")


def test_a_job_without_a_transport_keeps_the_stored_result_check(db_url):
    # Regression: only tailnet jobs skip the S3 check (ADR 0025).
    app = make(db_url, FakeBucket())
    job = enqueue(app, {k: v for k, v in agent_job().items() if k != "transport"})
    w = as_(app, LAPTOP)
    lease = w.post("/lease", json=AGENT).json()
    assert lease["input_url"]
    r = complete(w, lease, job, sha256=SHA, size=len(HANDBACK))
    assert (r.status_code, r.json()["code"]) == (422, "result_missing")


def test_a_dead_agent_job_shows_its_reason_in_the_agent_batch(db_url):
    # fleet-agent wait says only "dead"; the runbook sends the operator to `fleet-progress agent` for the reason
    from fleet_broker.agent import BATCH

    viewer = "viewer-token-0123456789abcdefghijklmnop"  # a test value, not a secret
    reg = registry_json(entry("pc", PC, ["footage", "derived", "open"]),
                        {**entry("watch", viewer, ["derived"]), "role": "viewer"})  # fmt: skip
    app = create_app(db_url, "", ADMIN, (), registry=parse_registry(reg, DATA_CLASSES), ttl_seconds=60,
                     clock=Clock())  # fmt: skip
    enqueue(app, agent_job(batch=BATCH))
    w = as_(app, PC)
    lease = w.post("/lease", json=AGENT).json()
    body = {"job_id": "a1", "lease_token": lease["lease_token"], "reason": "bad_input",
            "detail": "brief: not_json", "retryable": False}  # fmt: skip
    assert w.post("/fail", json=body).status_code in (200, 204)
    (dead,) = as_(app, viewer).get(f"/batches/{BATCH}").json()["stuck"]["dead"]
    assert (dead["job_id"], dead["last_error"]) == ("a1", "bad_input: brief: not_json")
