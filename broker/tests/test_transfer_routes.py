"""The admin transfer routes (ADR 0069): POST /inputs/upload-urls and POST /results/download-urls. Admin only,
job-type neutral, a GET URL only for a done job. The bucket is test_presigned's fake (it records what was signed);
the real signature is checked once with test_s3's offline boto3 client."""

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from conftest import make_store
from fastapi.testclient import TestClient
from fleet_broker import enqueue, limits, s3
from fleet_broker.addressing import result_key
from fleet_broker.app import MAX_BODY_BYTES, create_app
from fleet_broker.limits import MAX_FOOTAGE_BYTES
from test_batches import ALPHA, VIEWER, registry
from test_presigned import FakeBucket
from test_s3 import BUCKET, make_client
from tokens import ADMIN

NOW = 1_800_000_000.0
A = "a" * 64
RK = result_key(A, "m", "v1")
UPLOAD = "/inputs/upload-urls"
DOWNLOAD = "/results/download-urls"


class Clock:
    def __call__(self) -> float:
        return NOW


def make(db_url, bucket=None):
    return create_app(
        db_url, "", ADMIN, (), registry=registry(), clock=Clock(), ttl_seconds=60, bucket=bucket
    )


def as_(app, token=ADMIN) -> TestClient:
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def items(n: int, size: int = 10) -> list[dict]:
    return [{"sha256": f"{i:064x}", "size": size} for i in range(n)]


def add(c: TestClient, job_id: str, data_class: str = "footage") -> None:
    body = {
        "job_id": job_id,
        "input_sha256": A,
        "model": "m",
        "prompt_version": "v1",
        "data_class": data_class,
    }
    assert c.post("/jobs", json=body).status_code == 201


def set_job(db_url, job_id: str, **cols) -> None:
    sets = ", ".join(f"{k} = %({k})s" for k in cols)
    with make_store(db_url).pool.connection() as conn:
        conn.execute(
            f"UPDATE jobs SET {sets} WHERE job_id = %(job_id)s", {**cols, "job_id": job_id}
        )


@pytest.fixture
def bucket() -> FakeBucket:
    return FakeBucket()


# --- who may ask ---


@pytest.mark.parametrize("token", [ALPHA, VIEWER, "", "wrong-" + ADMIN])
@pytest.mark.parametrize(
    ("path", "body"),
    [(UPLOAD, {"data_class": "footage", "items": items(1)}), (DOWNLOAD, {"job_ids": ["j"]})],
)
def test_only_the_admin_token_may_ask(db_url, bucket, token, path, body):
    r = as_(make(db_url, bucket), token).post(path, json=body)
    assert r.status_code == 401  # the existing admin check (ruling 1)
    assert bucket.targets == []


# --- POST /inputs/upload-urls ---


def test_each_item_gets_a_put_url_for_its_own_input_key_in_order(db_url, bucket):
    asked = items(3, size=1234)
    r = as_(make(db_url, bucket)).post(UPLOAD, json={"data_class": "footage", "items": asked})
    assert r.status_code == 200
    got = r.json()["items"]
    assert [i["sha256"] for i in got] == [i["sha256"] for i in asked]
    assert [i["url"] for i in got] == [
        f"https://fake.s3/put/inputs/footage/{i['sha256']}" for i in asked
    ]
    assert got[0]["headers"] == {"x-amz-checksum-sha256": s3.b64_digest(asked[0]["sha256"])}
    assert bucket.targets == [(f"inputs/footage/{i['sha256']}", i["sha256"], 1234) for i in asked]
    assert bucket.heads == [f"inputs/footage/{i['sha256']}" for i in asked]  # one HEAD per item


def test_open_inputs_go_under_the_open_prefix(db_url, bucket):
    r = as_(make(db_url, bucket)).post(UPLOAD, json={"data_class": "open", "items": items(1)})
    assert r.status_code == 200
    assert bucket.targets[0][0] == f"inputs/open/{items(1)[0]['sha256']}"


# --- footage refresh (ADR 0069, decision A): the 14-day expiry restarts only by delete + re-upload ---

DAY = 86400


def stored(bucket, data_class: str, age_days: float, sha: str = A) -> str:
    key = f"inputs/{data_class}/{sha}"
    bucket.objects[key] = s3.ObjectInfo(
        10, None, last_modified=datetime.fromtimestamp(NOW - age_days * DAY, UTC)
    )
    return key


def ask(db_url, bucket, data_class="footage", n=1):
    body = {"data_class": data_class, "items": [{"sha256": A, "size": 10}][:n]}
    return as_(make(db_url, bucket)).post(UPLOAD, json=body)


def test_a_footage_input_written_under_seven_days_ago_is_present_and_not_signed(db_url, bucket):
    stored(bucket, "footage", 6.9)
    r = ask(db_url, bucket)
    assert r.status_code == 200
    assert r.json()["items"] == [{"sha256": A, "present": True}]
    assert bucket.targets == [] and bucket.deleted == []


def test_a_footage_input_seven_days_old_is_deleted_then_signed(db_url, bucket):
    key = stored(bucket, "footage", 7)
    r = ask(db_url, bucket)
    assert r.status_code == 200
    (item,) = r.json()["items"]
    assert item["url"] == f"https://fake.s3/put/{key}" and "present" not in item
    assert bucket.deleted == [key]
    assert [t[0] for t in bucket.targets] == [key]


def test_a_footage_input_of_unknown_age_is_kept_as_present_never_deleted(db_url, bucket):
    # fail safe: a delete needs evidence the input is stale (infra review of be87444)
    bucket.objects[f"inputs/footage/{A}"] = s3.ObjectInfo(10, None, last_modified=None)
    (item,) = ask(db_url, bucket).json()["items"]
    assert item == {"sha256": A, "present": True}
    assert bucket.deleted == [] and bucket.targets == []


def test_an_absent_footage_input_is_signed_without_a_delete(db_url, bucket):
    r = ask(db_url, bucket)
    assert "url" in r.json()["items"][0]
    assert bucket.deleted == []


def test_a_mix_of_fresh_stale_and_absent_keeps_the_order(db_url, bucket):
    shas = [f"{i:064x}" for i in range(3)]
    stored(bucket, "footage", 1, shas[0])
    stored(bucket, "footage", 10, shas[1])
    body = {"data_class": "footage", "items": [{"sha256": s, "size": 10} for s in shas]}
    got = as_(make(db_url, bucket)).post(UPLOAD, json=body).json()["items"]
    assert [i["sha256"] for i in got] == shas
    assert ["url" in i for i in got] == [False, True, True]
    assert bucket.deleted == [f"inputs/footage/{shas[1]}"]


def test_open_inputs_are_never_headed_or_deleted(db_url, bucket):
    stored(bucket, "open", 100)
    r = ask(db_url, bucket, "open")
    assert "url" in r.json()["items"][0]  # signed as before; a 412 on the PUT means already there
    assert bucket.heads == [] and bucket.deleted == []


def test_a_failed_head_is_503_and_signs_nothing(db_url, bucket):
    bucket.unavailable = True
    r = ask(db_url, bucket)
    assert r.status_code == 503 and r.json()["code"] == "storage_unavailable"
    assert bucket.targets == []


def test_a_failed_delete_is_503_and_signs_nothing(db_url, bucket):
    stored(bucket, "footage", 10)
    bucket.delete_down = True
    r = ask(db_url, bucket)
    assert r.status_code == 503 and r.json()["code"] == "storage_unavailable"
    assert bucket.targets == []


def test_a_hundred_items_at_the_largest_size_fit_the_body_limit(db_url, bucket):
    body = {"data_class": "footage", "items": items(100, MAX_FOOTAGE_BYTES)}
    assert len(json.dumps(body).encode()) < MAX_BODY_BYTES
    assert as_(make(db_url, bucket)).post(UPLOAD, json=body).status_code == 200


@pytest.mark.parametrize("n", [0, 101])  # literals: the mutation check moves the constant
def test_zero_or_more_than_100_items_is_400(db_url, bucket, n):
    r = as_(make(db_url, bucket)).post(UPLOAD, json={"data_class": "footage", "items": items(n)})
    assert r.status_code == 400 and r.json()["code"] == "item_count"
    assert bucket.targets == []


@pytest.mark.parametrize(
    "item",
    [
        {"sha256": "A" * 64, "size": 10},
        {"sha256": "a" * 63, "size": 10},
        {"sha256": "g" * 64, "size": 10},
        {"sha256": "a" * 64, "size": 0},
        {"sha256": "a" * 64, "size": MAX_FOOTAGE_BYTES + 1},
    ],
)
def test_a_bad_hash_or_size_is_400_and_nothing_is_signed(db_url, bucket, item):
    body = {"data_class": "footage", "items": [*items(2), item]}
    r = as_(make(db_url, bucket)).post(UPLOAD, json=body)
    assert r.status_code == 400 and r.json()["code"] == "bad_item"
    assert "item 2" in r.json()["detail"]
    assert bucket.targets == []


def test_the_largest_size_is_allowed(db_url, bucket):
    body = {"data_class": "footage", "items": [{"sha256": A, "size": MAX_FOOTAGE_BYTES}]}
    assert as_(make(db_url, bucket)).post(UPLOAD, json=body).status_code == 200


@pytest.mark.parametrize("data_class", ["secret", "derived", ""])
def test_a_data_class_the_broker_cannot_write_is_400(db_url, bucket, data_class):
    r = as_(make(db_url, bucket)).post(UPLOAD, json={"data_class": data_class, "items": items(1)})
    assert r.status_code == 400 and r.json()["code"] == "bad_data_class"
    assert bucket.targets == []


@pytest.mark.parametrize(
    "body",
    [
        {"items": items(1)},
        {"data_class": "footage"},
        {"data_class": "footage", "items": [{"sha256": A, "size": "10"}]},
        {"data_class": "footage", "items": [{"sha256": A, "size": 10, "url": "x"}]},
        {"data_class": "footage", "items": items(1), "extra": 1},
    ],
)
def test_a_body_that_is_not_the_shape_is_422(db_url, bucket, body):
    assert as_(make(db_url, bucket)).post(UPLOAD, json=body).status_code == 422


def test_the_put_url_is_signed_for_length_checksum_and_if_none_match(db_url):
    real = s3.ResultBucket(make_client(), BUCKET)
    # `open`: signing is local, so no S3 request (a footage item is HEADed first, which a fake key cannot do)
    body = {"data_class": "open", "items": [{"sha256": A, "size": 1234}]}
    item = as_(make(db_url, real)).post(UPLOAD, json=body).json()["items"][0]
    url = urlsplit(item["url"])
    q = parse_qs(url.query)
    assert url.path.endswith(f"/inputs/open/{A}")
    signed = set(q["X-Amz-SignedHeaders"][0].split(";"))
    assert {"content-length", "x-amz-checksum-sha256", "if-none-match"} <= signed
    assert q["X-Amz-Expires"] == ["300"]
    assert item["headers"] == {"x-amz-checksum-sha256": s3.b64_digest(A), "If-None-Match": "*"}


def test_the_footage_cap_is_the_one_fleet_enqueue_reads():
    assert limits.MAX_FOOTAGE_BYTES == 200 * 1024 * 1024
    assert enqueue.MAX_FOOTAGE_BYTES == limits.MAX_FOOTAGE_BYTES
    assert limits.MAX_TRANSFER_ITEMS == 100


# --- POST /results/download-urls ---


def test_states_and_attempts_for_every_id_and_a_url_only_for_done_jobs(db_url, bucket):
    c = as_(make(db_url, bucket))
    for j in ("d", "q", "l", "x", "c"):
        add(c, j)
    set_job(db_url, "d", state="done", attempts=2, result_key=RK)
    set_job(db_url, "l", state="leased", attempts=1, lease_expires_at=NOW + 60)
    set_job(db_url, "x", state="dead", attempts=3)
    set_job(db_url, "c", state="cancelled")
    r = c.post(DOWNLOAD, json={"job_ids": ["d", "q", "l", "x", "c", "nope"]})
    assert r.status_code == 200
    assert r.json() == {
        "jobs": [
            {
                "job_id": "d",
                "state": "done",
                "attempts": 2,
                "url": f"https://fake.s3/get/results/footage/{RK}?exp=600",
            },
            {"job_id": "q", "state": "queued", "attempts": 0},
            {"job_id": "l", "state": "leased", "attempts": 1},
            {"job_id": "x", "state": "dead", "attempts": 3},
            {"job_id": "c", "state": "cancelled", "attempts": 0},
            {"job_id": "nope", "state": "unknown", "attempts": 0},
        ]
    }


def test_a_lease_that_ran_out_at_max_attempts_is_dead(db_url, bucket):
    c = as_(make(db_url, bucket))
    add(c, "l2")
    set_job(db_url, "l2", state="leased", attempts=3, lease_expires_at=NOW - 1)
    assert c.post(DOWNLOAD, json={"job_ids": ["l2"]}).json()["jobs"][0]["state"] == "dead"


def test_sign_false_gives_states_and_no_url(db_url, bucket):
    c = as_(make(db_url, bucket))
    add(c, "d")
    set_job(db_url, "d", state="done", attempts=1, result_key=RK)
    jobs = c.post(DOWNLOAD, json={"job_ids": ["d"], "sign": False}).json()["jobs"]
    assert jobs == [{"job_id": "d", "state": "done", "attempts": 1}]


def test_a_done_derived_job_gets_no_url(db_url, bucket):
    c = as_(make(db_url, bucket))
    add(c, "dd", data_class="derived")
    set_job(db_url, "dd", state="done", attempts=1, result_key=RK)
    assert "url" not in c.post(DOWNLOAD, json={"job_ids": ["dd"]}).json()["jobs"][0]


@pytest.mark.parametrize(
    ("ids", "code"),
    [([], "item_count"), (["j"] * 101, "item_count"), (["has space"], "bad_job_id")],
)
def test_bad_job_ids_are_400(db_url, bucket, ids, code):
    r = as_(make(db_url, bucket)).post(DOWNLOAD, json={"job_ids": ids})
    assert r.status_code == 400 and r.json()["code"] == code


def test_sign_must_be_a_boolean(db_url, bucket):
    r = as_(make(db_url, bucket)).post(DOWNLOAD, json={"job_ids": ["j"], "sign": "yes"})
    assert r.status_code == 422


def test_a_broker_without_s3_signs_nothing_but_still_answers_states(db_url):
    c = as_(make(db_url, None))
    add(c, "q")
    up = c.post(UPLOAD, json={"data_class": "footage", "items": items(1)})
    assert up.status_code == 404 and up.json()["code"] == s3.DISABLED
    signed = c.post(DOWNLOAD, json={"job_ids": ["q"]})
    assert signed.status_code == 404 and signed.json()["code"] == s3.DISABLED
    states = c.post(DOWNLOAD, json={"job_ids": ["q"], "sign": False})
    assert states.json() == {"jobs": [{"job_id": "q", "state": "queued", "attempts": 0}]}


def test_a_job_id_with_a_trailing_newline_is_refused(db_url, bucket):
    r = as_(make(db_url, bucket)).post(DOWNLOAD, json={"job_ids": ["j\n"]})
    assert r.status_code == 400 and r.json()["code"] == "bad_job_id"


def _no_url_no_traceback(r) -> None:
    assert r.status_code == 503
    assert r.json() == {"detail": "storage unavailable", "code": "storage_unavailable"}
    assert "http" not in r.text and "Traceback" not in r.text


def test_down_credentials_are_503_on_upload_before_anything_is_signed(db_url, bucket):
    bucket.credentials_down = True
    r = as_(make(db_url, bucket)).post(UPLOAD, json={"data_class": "footage", "items": items(2)})
    _no_url_no_traceback(r)
    assert bucket.targets == []


def test_a_signing_failure_is_503_on_upload(db_url, bucket):
    def boom(*a, **k):
        raise s3.BucketUnavailable("RuntimeError")

    bucket.put_target = boom  # FakeBucket.put_target has no failure switch of its own
    r = as_(make(db_url, bucket)).post(UPLOAD, json={"data_class": "footage", "items": items(2)})
    _no_url_no_traceback(r)


@pytest.mark.parametrize("flag", ["credentials_down", "presign_down"])
def test_a_bucket_that_cannot_sign_is_503_on_download(db_url, bucket, flag):
    c = as_(make(db_url, bucket))
    add(c, "d")
    set_job(db_url, "d", state="done", attempts=1, result_key=RK)
    setattr(bucket, flag, True)
    _no_url_no_traceback(c.post(DOWNLOAD, json={"job_ids": ["d"]}))


def test_sign_false_needs_no_bucket_credentials(db_url, bucket):
    c = as_(make(db_url, bucket))
    add(c, "q")
    bucket.credentials_down = True
    r = c.post(DOWNLOAD, json={"job_ids": ["q"], "sign": False})
    assert r.status_code == 200


def test_a_done_open_job_gets_a_url_under_results_open(db_url, bucket):
    c = as_(make(db_url, bucket))
    add(c, "o", data_class="open")
    set_job(db_url, "o", state="done", attempts=1, result_key=RK)
    url = c.post(DOWNLOAD, json={"job_ids": ["o"]}).json()["jobs"][0]["url"]
    assert url == f"https://fake.s3/get/results/open/{RK}?exp=600"


def test_posting_the_same_job_twice_makes_one_job(db_url, bucket):
    c = as_(make(db_url, bucket))
    add(c, "twice")
    add(c, "twice")  # both 201 (add asserts it): enqueue is idempotent
    jobs = c.post(DOWNLOAD, json={"job_ids": ["twice"], "sign": False}).json()["jobs"]
    assert jobs == [{"job_id": "twice", "state": "queued", "attempts": 0}]
    with make_store(db_url).pool.connection() as conn:
        n = conn.execute("SELECT count(*) AS n FROM jobs WHERE job_id = 'twice'").fetchone()["n"]
    assert n == 1
