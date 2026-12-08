"""A stand-in for the broker's admin routes and for S3 behind its signed URLs (ADR 0069), at urllib's level: tests
patch fleet_broker.enqueue._open with FakeBroker.open, so the real request code runs. Invented hosts:
https://broker.test for the broker, https://s3.test/<key> for the signed URLs."""

import hashlib
import io
import json
import urllib.error
from email.message import Message
from urllib.parse import urlsplit

from fleet_broker import addressing, s3
from fleet_broker.app import SIGNABLE  # the real route's rule, not a copy

BROKER = "https://broker.test"


class Resp:
    def __init__(self, status: int = 200, body: bytes = b"") -> None:
        self.status, self._body, self.headers = status, io.BytesIO(body), Message()

    def read(self, n: int = -1) -> bytes:
        return self._body.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(url: str, code: int, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, "invented", Message(), io.BytesIO(body))


class FakeBroker:
    def __init__(self) -> None:
        self.log: list[
            tuple
        ] = []  # ("urls", n) ("put", key) ("post", id) ("states", n, sign) ("get", key) ("delete", key)
        self.objects: dict[str, bytes] = {}  # S3 key -> bytes
        self.jobs: dict[str, dict] = {}  # job_id -> state, attempts, data_class, result_key
        self.put_status: dict[str, int] = {}  # S3 key -> the status its PUT gets instead of storing
        self.missing_status = 404  # what a GET of a missing object answers
        self.broker_status: int | None = None  # every broker request answers this
        self.fail_first: list[int] = []  # statuses for the next broker requests, one each
        self.script: list[
            dict[str, str]
        ] = []  # per states request: {job_id: new state} applied first
        self.headers_seen: list[tuple[str, dict]] = []
        self.sleeps: list[float] = []
        self.on_get = None  # called with each GET's key
        # Footage freshness, as the real route does it (Task 2): off by default, so a stored input is just
        # signed and its PUT answers 412. On: a stored footage input is {"present": true} (no URL), unless its
        # key is in `stale`, which the broker deletes before signing.
        self.head_footage = False
        self.stale: set[str] = set()
        # A virtual clock: each PUT takes `put_seconds` and each GET `get_seconds`; a URL used more than the real
        # lifetime (s3.PUT_SECONDS, s3.GET_SECONDS) after it was signed answers 403, like S3, when the request
        # starts. Tests patch transfer._clock with self.clock.
        self.now = 0.0
        self.put_seconds = 0.0
        self.get_seconds = 0.0
        self.states_seconds = (
            0.0  # each states request takes this long; its URLs are signed when it starts
        )
        self.signed_at: dict[str, float] = {}
        self.broker_body = b""  # the JSON body of a broker_status answer
        self.posted: dict[str, dict] = {}  # job_id -> the first POST /jobs body

    def clock(self) -> float:
        return self.now

    def finish(self, job_id: str, raw: bytes) -> None:
        """The job is done and its result is stored where a worker would have put it."""
        job = self.jobs[job_id]
        job.update(state="done", attempts=max(1, job["attempts"]))
        self.objects[s3.result_object_key(job["data_class"], job["result_key"])] = raw

    def open(self, req, timeout):
        url = req.full_url
        self.headers_seen.append((url, dict(req.header_items())))
        parts = urlsplit(url)
        if parts.netloc == "broker.test":
            if self.fail_first:
                raise http_error(url, self.fail_first.pop(0))
            if self.broker_status is not None:
                raise http_error(url, self.broker_status, self.broker_body)
            return self._broker(parts.path, json.loads(req.data or b"{}"))
        if parts.netloc == "s3.test":
            return self._s3(req.get_method(), parts.path.lstrip("/"), req, url)
        raise AssertionError(f"a request to an unexpected host: {parts.netloc}")

    def _upload_item(self, data_class: str, sha256: str) -> dict:
        key = s3.input_key(data_class, sha256)
        if self.head_footage and data_class == "footage" and key in self.objects:
            if key not in self.stale:
                return {"sha256": sha256, "present": True}
            del self.objects[key]
            self.log.append(("delete", key))
        self.signed_at[key] = self.now
        return {
            "sha256": sha256,
            "url": f"https://s3.test/{key}",
            "headers": {
                "x-amz-checksum-sha256": s3.b64_digest(sha256),
                "If-None-Match": "*",
            },
        }

    def _broker(self, path: str, body: dict) -> Resp:
        if path == "/inputs/upload-urls":
            if body["data_class"] not in ("open", "footage"):
                raise http_error(
                    BROKER + path, 400, json.dumps({"code": "bad_data_class"}).encode()
                )
            self.log.append(("urls", len(body["items"])))
            items = [self._upload_item(body["data_class"], i["sha256"]) for i in body["items"]]
            return Resp(200, json.dumps({"items": items}).encode())
        if path == "/results/download-urls":
            sign = body.get("sign", True)
            self.log.append(("states", len(body["job_ids"]), sign))
            if self.script:
                for job_id, state in self.script.pop(0).items():
                    self.jobs[job_id]["state"] = state
            out = []
            for job_id in body["job_ids"]:
                job = self.jobs.get(job_id)
                if job is None:
                    out.append({"job_id": job_id, "state": "unknown", "attempts": 0})
                    continue
                o = {"job_id": job_id, "state": job["state"], "attempts": job["attempts"]}
                if sign and job["state"] == "done" and job["data_class"] in SIGNABLE:
                    key = s3.result_object_key(job["data_class"], job["result_key"])
                    o["url"] = f"https://s3.test/{key}"
                    self.signed_at[key] = self.now
                out.append(o)
            self.now += self.states_seconds
            return Resp(200, json.dumps({"jobs": out}).encode())
        if path == "/jobs":
            self.log.append(("post", body["job_id"]))
            self.posted.setdefault(body["job_id"], body)
            key = addressing.result_key(
                body["input_sha256"],
                body["model"],
                body["prompt_version"],
                body.get("context_sha256"),
            )
            self.jobs.setdefault(
                body["job_id"],
                {
                    "state": "queued",
                    "attempts": 0,
                    "data_class": body["data_class"],
                    "result_key": key,
                },
            )
            return Resp(201)
        raise AssertionError(f"an unexpected broker path: {path}")

    def _s3(self, method: str, key: str, req, url: str) -> Resp:
        if method == "PUT":
            data = req.data.read()
            self.log.append(("put", key))
            started = self.now
            self.now += self.put_seconds
            if started - self.signed_at.get(key, started) > s3.PUT_SECONDS:
                raise http_error(url, 403)  # the signature has expired
            if key in self.put_status:
                raise http_error(url, self.put_status[key])
            if key in self.objects:
                raise http_error(url, 412)  # If-None-Match: the object is there
            if req.get_header("X-amz-checksum-sha256") != s3.b64_digest(
                hashlib.sha256(data).hexdigest()
            ):
                raise http_error(url, 400)
            self.objects[key] = data
            return Resp(200)
        self.log.append(("get", key))
        started = self.now
        self.now += self.get_seconds
        if started - self.signed_at.get(key, started) > s3.GET_SECONDS:
            raise http_error(url, 403)  # the signature has expired
        if self.on_get is not None:
            self.on_get(key)
        if key not in self.objects:
            raise http_error(url, self.missing_status)
        return Resp(200, self.objects[key])
