"""ADR 0029 (Q102): named worker tokens, each with its own clearance, loaded from a hashed registry."""

import hashlib
import json
import logging

import pytest
from conftest import make_store
from fastapi.testclient import TestClient
from fleet_broker import telemetry
from fleet_broker.app import DATA_CLASSES, _from_env, create_app
from fleet_broker.claimability import Claimability
from fleet_broker.registry import parse_registry
from tokens import ADMIN, WORKER

PC = "pc-worker-token-0123456789abcdefghijklm"
COLAB = "colab-worker-token-0123456789abcdefghijk"
CAPS = {"capabilities": ["v1"], "models": ["m"]}
ALL = ["footage", "derived", "open"]


def sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def entry(name, token, clearance):
    return {"name": name, "sha256": sha(token), "clearance": clearance}


def registry_json(*entries) -> str:
    return json.dumps({"tokens": list(entries)})


TWO = registry_json(entry("pc", PC, ALL), entry("colab", COLAB, ["open"]))


def job(job_id, data_class):
    return {
        "job_id": job_id,
        "input_sha256": "a" * 64,
        "model": "m",
        "prompt_version": "v1",
        "data_class": data_class,
    }


def make(db_url, raw=TWO, **kw):
    reg = parse_registry(raw, DATA_CLASSES)
    return create_app(db_url, "", ADMIN, (), registry=reg, **kw)


def client(app, token):
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def lease(app, token):
    return client(app, token).post("/lease", json=CAPS)


# --- clearance per token ---


def test_two_tokens_with_different_clearance_get_different_jobs(db_url):
    app = make(db_url)
    admin = client(app, ADMIN)
    assert admin.post("/jobs", json=job("f", "footage")).status_code == 201
    assert admin.post("/jobs", json=job("o", "open")).status_code == 201
    # the open-only token skips the older footage job; the full token then takes the footage job
    r = lease(app, COLAB)
    assert (r.status_code, r.json()["job_id"]) == (200, "o")
    assert lease(app, COLAB).status_code == 204
    r = lease(app, PC)
    assert (r.status_code, r.json()["job_id"]) == (200, "f")


def test_unknown_token_is_401_and_the_admin_token_is_not_a_worker_token(db_url):
    app = make(db_url)
    for token in ("x" * 40, ADMIN, WORKER):
        assert lease(app, token).status_code == 401
    assert TestClient(app).post("/lease", json=CAPS).status_code == 401


def test_a_revoked_entry_gets_401(db_url):
    both = make(db_url)
    assert lease(both, COLAB).status_code == 204
    revoked = make(db_url, registry_json(entry("pc", PC, ALL)))
    assert lease(revoked, COLAB).status_code == 401
    assert lease(revoked, PC).status_code == 204


def test_presigned_signing_follows_the_presenting_tokens_clearance(db_url):
    # the second guard in /lease is per token too: _signable is not the global clearance
    from test_presigned import FakeBucket

    app = make(db_url, bucket=FakeBucket())
    client(app, ADMIN).post("/jobs", json=job("o", "open"))
    assert lease(app, COLAB).status_code == 200


# --- claimability per clearance ---


def test_claimability_is_per_clearance():
    now = [0.0]
    c = Claimability(lambda: now[0], {"open"})
    c.record(["m"], ["v1"], {"open"})
    waiting = {("m", "v1", "footage"): 2, ("m", "v1", "open"): 1}
    assert c.unclaimable(waiting) == {("m", "v1"): 2}
    c.record(["m"], ["v1"], {"footage"})
    assert c.unclaimable(waiting) == {("m", "v1"): 0}


def test_lease_requests_are_recorded_with_the_presenting_tokens_clearance(db_url):
    seen = Claimability(lambda: 0.0, ALL)  # the default is the widest: only the token narrows it
    app = make(db_url, claimability=seen)
    waiting = {("m", "v1", "footage"): 1}
    assert lease(app, COLAB).status_code == 204
    assert seen.unclaimable(waiting) == {("m", "v1"): 1}  # an open-only token declared it
    assert lease(app, PC).status_code == 204
    assert seen.unclaimable(waiting) == {("m", "v1"): 0}


def test_a_token_whose_hash_is_the_empty_strings_still_needs_a_bearer_token(db_url):
    # sha256("") is a valid registry entry; "no token" must never hash its way into it
    app = make(db_url, registry_json(entry("empty", "", ALL)))
    for header in ("", "Bearer", "Bearer ", "Basic abc", "bearer "):
        r = TestClient(app).post("/lease", json=CAPS, headers={"Authorization": header})
        assert r.status_code == 401, header


# --- registry validation: a bad registry stops startup ---

H = sha(PC)
BAD = {
    "not json": "{",
    "not an object": "[]",
    "no tokens key": "{}",
    "extra top-level key": '{"tokens": [], "x": 1}',
    "empty": '{"tokens": []}',
    "entry not an object": '{"tokens": ["x"]}',
    "missing field": json.dumps({"tokens": [{"name": "a", "sha256": H}]}),
    "extra field": registry_json({**entry("a", PC, ALL), "note": "x"}),
    "uppercase name": registry_json(entry("PC", PC, ALL)),
    "empty name": registry_json(entry("", PC, ALL)),
    "underscore name": registry_json(entry("a_b", PC, ALL)),
    "long name": registry_json(entry("a" * 33, PC, ALL)),
    "non-string name": registry_json({**entry("a", PC, ALL), "name": 1}),
    "duplicate name": registry_json(entry("a", PC, ALL), entry("a", COLAB, ALL)),
    "short hash": registry_json({**entry("a", PC, ALL), "sha256": "ab" * 31}),
    "uppercase hash": registry_json({**entry("a", PC, ALL), "sha256": H.upper()}),
    "non-hex hash": registry_json({**entry("a", PC, ALL), "sha256": "z" * 64}),
    "duplicate hash": registry_json(entry("a", PC, ALL), entry("b", PC, ALL)),
    "empty clearance": registry_json(entry("a", PC, [])),
    "unknown class": registry_json(entry("a", PC, ["secret"])),
    "clearance not a list": registry_json({**entry("a", PC, ALL), "clearance": "open"}),
    "max_leases zero": registry_json({**entry("a", PC, ALL), "max_leases": 0}),
    "max_leases negative": registry_json({**entry("a", PC, ALL), "max_leases": -1}),
    "max_leases string": registry_json({**entry("a", PC, ALL), "max_leases": "1"}),
    "max_leases float": registry_json({**entry("a", PC, ALL), "max_leases": 1.0}),
    "max_leases bool": registry_json({**entry("a", PC, ALL), "max_leases": True}),
    "max_leases null": registry_json({**entry("a", PC, ALL), "max_leases": None}),
    "max_leases too big": registry_json({**entry("a", PC, ALL), "max_leases": 1001}),
    "max_leases on a scaler": registry_json(
        {**entry("a", PC, ALL), "role": "scaler", "max_leases": 1}
    ),
}


@pytest.mark.parametrize("raw", BAD.values(), ids=BAD.keys())
def test_a_bad_registry_is_refused(raw):
    with pytest.raises(ValueError) as exc:
        parse_registry(raw, DATA_CLASSES)
    assert H not in str(exc.value)  # the text is never echoed


@pytest.mark.parametrize("raw", BAD.values(), ids=BAD.keys())
def test_a_bad_registry_stops_the_broker_and_leaves_no_pool(monkeypatch, db_url, raw):
    import conftest

    before = len(conftest._POOLS)
    monkeypatch.setenv("FLEET_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("FLEET_DATABASE_URL", db_url)
    monkeypatch.setenv("FLEET_WORKER_TOKENS", raw)
    monkeypatch.delenv("FLEET_WORKER_TOKEN", raising=False)
    monkeypatch.delenv("FLEET_WORKER_CLEARANCE", raising=False)
    with pytest.raises(ValueError):
        _from_env()
    assert all(p.closed for p in conftest._POOLS[before:])


def test_a_good_registry_parses():
    entries = parse_registry(TWO, DATA_CLASSES)
    assert [(e.name, sorted(e.clearance)) for e in entries] == [
        ("pc", sorted(ALL)),
        ("colab", ["open"]),
    ]


def test_max_leases_is_optional_and_parsed():
    # ADR 0044: a contributor's entry carries "max_leases": 1; the maintainer's own have none.
    raw = registry_json(
        {**entry("friend", PC, ["open"]), "max_leases": 1}, entry("colab", COLAB, ["open"])
    )
    friend, colab = parse_registry(raw, DATA_CLASSES)
    assert (friend.max_leases, colab.max_leases) == (1, None)


def test_the_admin_token_may_not_also_be_a_registered_worker(db_url):
    raw = registry_json(entry("pc", ADMIN, ALL))
    with pytest.raises(ValueError, match="differ"):
        make(db_url, raw)


def test_a_registry_and_a_legacy_token_together_are_refused(db_url):
    reg = parse_registry(TWO, DATA_CLASSES)
    with pytest.raises(ValueError, match="both"):
        create_app(db_url, WORKER, ADMIN, ALL, registry=reg)


def test_from_env_refuses_both_sources(monkeypatch, db_url):
    monkeypatch.setenv("FLEET_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("FLEET_DATABASE_URL", db_url)
    monkeypatch.setenv("FLEET_WORKER_TOKENS", TWO)
    monkeypatch.setenv("FLEET_WORKER_TOKEN", WORKER)
    monkeypatch.setenv("FLEET_WORKER_CLEARANCE", "open")
    with pytest.raises(ValueError, match="both"):
        _from_env()


# --- from_env: registry mode and legacy mode ---


def test_from_env_loads_the_registry_and_ignores_the_global_clearance(monkeypatch, db_url):
    monkeypatch.setenv("FLEET_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("FLEET_DATABASE_URL", db_url)
    monkeypatch.setenv("FLEET_WORKER_TOKENS", TWO)
    monkeypatch.delenv("FLEET_WORKER_TOKEN", raising=False)
    monkeypatch.delenv("FLEET_WORKER_CLEARANCE", raising=False)  # per-token clearance is enough
    app = _from_env()
    try:
        assert [e.name for e in app.state.worker_registry.entries] == ["pc", "colab"]
        assert lease(app, PC).status_code == 204
        assert lease(app, WORKER).status_code == 401
    finally:
        app.state.pool.close()


def test_legacy_mode_is_a_single_default_entry(db_url):
    app = create_app(db_url, WORKER, ADMIN, {"open"}, previous_worker_token=PC)
    assert [(e.name, sorted(e.clearance)) for e in app.state.worker_registry.entries] == [
        ("default", ["open"]),
        ("default", ["open"]),
    ]
    client(app, ADMIN).post("/jobs", json=job("f", "footage"))
    client(app, ADMIN).post("/jobs", json=job("o", "open"))
    for token in (WORKER, PC):
        assert lease(app, token).status_code in (200, 204)
    assert lease(app, COLAB).status_code == 401


def test_legacy_mode_from_env_is_unchanged(monkeypatch, db_url):
    monkeypatch.setenv("FLEET_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("FLEET_DATABASE_URL", db_url)
    monkeypatch.setenv("FLEET_WORKER_TOKEN", WORKER)
    monkeypatch.setenv("FLEET_WORKER_CLEARANCE", "open")
    monkeypatch.delenv("FLEET_WORKER_TOKENS", raising=False)
    app = _from_env()
    try:
        client(app, ADMIN).post("/jobs", json=job("f", "footage"))
        assert lease(app, WORKER).status_code == 204  # footage is outside the global clearance
    finally:
        app.state.pool.close()


# --- observability: the name, never the token ---


class Spy(telemetry.Metrics):
    def __init__(self):
        self.seen = []

    def leased(self, claim, token=""):
        self.seen.append(("leased", token))

    def completed(self, done, token=""):
        self.seen.append(("completed", token))

    def limited(self, token=""):
        self.seen.append(("limited", token))


def test_metrics_hooks_get_the_token_name(db_url):
    spy = Spy()
    app = make(db_url, metrics=spy, worker_burst=1, worker_rate=0.01)
    client(app, ADMIN).post("/jobs", json=job("o", "open"))
    r = lease(app, COLAB)
    assert r.status_code == 200
    assert lease(app, COLAB).status_code == 429
    assert spy.seen == [("leased", "colab"), ("limited", "colab")]


def test_the_completed_counter_carries_the_token_label(db_url):
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader

    reader = InMemoryMetricReader()
    metrics = telemetry.OtelMetrics(
        MeterProvider(metric_readers=[reader]), lambda: (0.0, make_store(db_url).stats(0.0))
    )
    app = make(db_url, metrics=metrics)
    client(app, ADMIN).post("/jobs", json=job("o", "open"))
    got = lease(app, COLAB).json()
    from fleet_broker.store import result_key_for

    key = result_key_for(make_store(db_url).upload_facts(got["job_id"], got["lease_token"]))
    done = client(app, COLAB).post(
        "/complete", json={"job_id": "o", "lease_token": got["lease_token"], "result_key": key}
    )
    assert done.status_code == 204
    points = [
        p.attributes
        for m in reader.get_metrics_data().resource_metrics[0].scope_metrics[0].metrics
        if m.name == "fleet.jobs.completed"
        for p in m.data.data_points
    ]
    assert [a["token"] for a in points] == ["colab"]


def test_logs_carry_the_name_and_no_plaintext(db_url, caplog):
    caplog.set_level(logging.DEBUG)
    app = make(db_url, worker_burst=1, worker_rate=0.01)
    lease(app, "x" * 40)  # a 401 with a stranger's token
    lease(app, PC)
    lease(app, PC)  # 429
    client(app, PC).post(
        "/complete", json={"job_id": "j", "lease_token": "t", "result_key": "a" * 64}
    )
    text = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for secret in (PC, COLAB, ADMIN, "x" * 40):
        assert secret not in text
    named = [r for r in caplog.records if getattr(r, "token", None) == "pc"]
    assert named, "a log line from an authenticated request names its token"


def test_spans_in_a_workers_trace_carry_the_token_name(db_url):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    spans = InMemorySpanExporter()
    app = make(
        db_url,
        tracing=lambda a: telemetry.trace_app(
            a,
            {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:1"},
            exporter=spans,
            is_worker=lambda auth: a.state.worker_registry.is_worker(auth),
        ),
    )
    traceparent = "00-" + "ab" * 16 + "-" + "cd" * 8 + "-01"
    with TestClient(app) as c:
        c.post(
            "/lease",
            json=CAPS,
            headers={"Authorization": f"Bearer {COLAB}", "traceparent": traceparent},
        )
    named = [s for s in spans.get_finished_spans() if s.attributes.get("token")]
    assert [s.attributes["token"] for s in named] == ["colab"]
    assert PC not in str([s.attributes for s in spans.get_finished_spans()])


def test_no_route_path_ends_in_z(db_url):
    # Cloud Run's front end reserves some paths ending in "z" (Q106)
    app = make(db_url)
    assert [r.path for r in app.routes if r.path.endswith("z")] == []
    assert TestClient(app).get("/health").status_code == 204
    assert TestClient(app).get("/healthz").status_code == 404


@pytest.mark.parametrize(
    "kw", [{"worker_token": "café" + "x" * 40}, {"previous_worker_token": "é" * 40}]
)
def test_a_non_ascii_legacy_worker_token_stops_startup(db_url, kw):
    kw = {"worker_token": WORKER, **kw}
    with pytest.raises(ValueError, match="ASCII"):
        create_app(db_url, kw.pop("worker_token"), ADMIN, ALL, **kw)


def test_each_token_has_its_own_rate_bucket(db_url):
    # ADR 0044, docs/security.md: one token hot-looping on /lease empties only its own bucket.
    app = make(db_url, worker_burst=2, clock=lambda: 1_800_000_000.0)
    assert [lease(app, PC).status_code for _ in range(3)] == [204, 204, 429]
    assert lease(app, COLAB).status_code == 204
