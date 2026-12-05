"""fleet-enqueue sends the admin token: never in cleartext to a remote host, never onto a redirect."""

import hashlib
import http.server
import json
import threading

import pytest
from botocore.exceptions import ClientError
from fleet_broker import enqueue, s3
from fleet_broker.enqueue import main
from tokens import ADMIN


class _Resp:
    status = 201

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "http://10.0.0.5:8000",
        "http://127.0.0.1.evil.com",
        "ftp://127.0.0.1",
        # The guard and urllib must agree on the host: these two fooled urlsplit().hostname.
        "http://evil.com\\@127.0.0.1",
        "http://evil.com%2f@127.0.0.1",
        "http://user@127.0.0.1",
        "http://[::1%2f]:8000",  # a %-escape with no '@': ip_address() reads it as a scope id
        "http://user:pw@localhost:8000",
    ],
)
def test_plain_http_to_a_remote_host_is_refused(monkeypatch, url):
    monkeypatch.setattr(enqueue, "_open", lambda *a, **k: pytest.fail("request was sent"))
    with pytest.raises(ValueError, match="refusing"):
        enqueue.post_job(url, "t", {"job_id": "j"})


@pytest.mark.parametrize(
    "url",
    ["http://evil.com", "http://10.0.0.5", "http://[::2]", "http://167772161", "http://a.b"],
)
def test_the_opt_in_covers_only_single_label_hostnames(monkeypatch, url):
    monkeypatch.setattr(enqueue, "_open", lambda *a, **k: pytest.fail("request was sent"))
    with pytest.raises(ValueError, match="refusing"):
        enqueue.post_job(url, "t", {"job_id": "j"}, allow_http=True)


def test_main_strips_the_admin_token(monkeypatch):
    sent = []
    monkeypatch.setattr(enqueue, "_open", lambda req, timeout: sent.append(req) or _Resp())
    env = {"FLEET_ADMIN_TOKEN": ADMIN + "\n", "FLEET_BROKER_URL": "https://example.com"}
    assert main(["--demo", "1", "--data-class", "open"], env=env) == 0
    assert sent[0].get_header("Authorization") == f"Bearer {ADMIN}"


def test_a_malformed_token_never_reaches_the_output(monkeypatch, capsys):
    monkeypatch.setattr(enqueue, "_open", lambda *a, **k: pytest.fail("request was sent"))
    # http.client would raise "Invalid header value b'Bearer <token>'": the secret in a traceback.
    bad = ADMIN[:10] + "\n" + ADMIN[10:]
    env = {"FLEET_ADMIN_TOKEN": bad, "FLEET_BROKER_URL": "http://127.0.0.1:1"}
    assert main(["--demo", "1", "--data-class", "open"], env=env) == 2
    out = capsys.readouterr()
    for text in (out.out, out.err):
        assert ADMIN[:10] not in text and ADMIN[10:] not in text


def test_a_header_error_from_the_transport_names_no_token(monkeypatch):
    def boom(req, timeout):
        raise ValueError(f"Invalid header value {req.get_header('Authorization')!r}")

    monkeypatch.setattr(enqueue, "_open", boom)
    with pytest.raises(ValueError) as e:
        enqueue.post_job("https://example.com", ADMIN, {"job_id": "j"})
    assert ADMIN not in str(e.value) and e.value.__suppress_context__


def test_main_exits_2_for_a_refused_url(monkeypatch, capsys):
    monkeypatch.delenv("FLEET_ALLOW_HTTP", raising=False)
    env = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": "http://example.com"}
    assert main(["--demo", "1", "--data-class", "open"], env=env) == 2
    assert "refusing" in capsys.readouterr().err


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:1",
        "http://127.0.0.1:1",
        "http://127.1.2.3:1",
        "http://[::1]:1",
        "https://example.com",
    ],
)
def test_loopback_and_https_are_allowed(monkeypatch, url):
    monkeypatch.delenv("FLEET_ALLOW_HTTP", raising=False)
    sent = []
    monkeypatch.setattr(enqueue, "_open", lambda req, timeout: sent.append(req) or _Resp())
    assert enqueue.post_job(url, "t", {"job_id": "j"}) == 201
    assert sent


def test_the_opt_in_allows_plain_http_to_a_service_name(monkeypatch):
    monkeypatch.setattr(enqueue, "_open", lambda req, timeout: _Resp())
    assert enqueue.post_job("http://broker:8000", "t", {"job_id": "j"}, allow_http=True) == 201


def test_post_job_ignores_the_process_environment(monkeypatch):
    # The opt-in is read once, from main's env, and passed down.
    monkeypatch.setenv("FLEET_ALLOW_HTTP", "1")
    monkeypatch.setattr(enqueue, "_open", lambda *a, **k: pytest.fail("request was sent"))
    with pytest.raises(ValueError, match="refusing"):
        enqueue.post_job("http://broker:8000", "t", {"job_id": "j"})


def test_main_honours_the_opt_in_from_its_env(monkeypatch):
    monkeypatch.setattr(enqueue, "_open", lambda req, timeout: _Resp())
    env = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": "http://broker:8000"}
    assert main(["--demo", "1", "--data-class", "open"], env=env) == 2
    assert main(["--demo", "1", "--data-class", "open"], env=env | {"FLEET_ALLOW_HTTP": "1"}) == 0
    evil = env | {"FLEET_ALLOW_HTTP": "1", "FLEET_BROKER_URL": "http://evil.com"}
    assert main(["--demo", "1", "--data-class", "open"], env=evil) == 2


def test_a_redirect_is_reported_not_followed(monkeypatch):
    seen = {"target": [], "origin": 0}

    class Target(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen["target"].append(self.headers.get("Authorization"))
            self.send_response(201)
            self.end_headers()

        do_GET = do_POST

        def log_message(self, *a):
            pass

    target = http.server.HTTPServer(("127.0.0.1", 0), Target)

    class Origin(Target):
        def do_POST(self):
            seen["origin"] += 1
            # Read the request body first: replying and closing with it unread makes Windows send a reset
            # (WinError 10053) that can reach the client before the 302 does.
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/jobs")
            self.end_headers()

    origin = http.server.HTTPServer(("127.0.0.1", 0), Origin)
    for s in (target, origin):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        status = enqueue.post_job(
            f"http://127.0.0.1:{origin.server_port}", "secret", {"job_id": "j"}
        )
    finally:
        for s in (target, origin):
            s.shutdown()
            s.server_close()
    assert status == 302
    assert seen == {"target": [], "origin": 1}


class _FakeS3:
    """A stub boto3 client; every call is appended to a log shared with the HTTP stub."""

    def __init__(self, log, existing=(), fail_on=None, head_status=404):
        self.log, self.existing, self.fail_on = log, set(existing), fail_on
        self.head_status, self.posted = head_status, []

    def head_object(self, Bucket, Key):
        self.log.append(("head", Key))
        if Key in self.existing:
            return {}
        code = "404" if self.head_status == 404 else "AccessDenied"
        raise ClientError(
            {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": self.head_status}},
            "HeadObject",
        )

    def put_object(self, Bucket, Key, Body, **kw):
        self.log.append(("put", Key, Body))
        if Key == self.fail_on:
            raise RuntimeError("upload failed")


def _setup(monkeypatch, s3):
    def post(req, timeout):
        s3.log.append(("post",))
        s3.posted.append(json.loads(req.data))
        return _Resp()

    monkeypatch.setattr(enqueue, "_open", post)
    monkeypatch.setattr(enqueue, "_s3_client", lambda: s3)
    return {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": "https://example.com"}


def _key(i, data_class="open"):
    return s3.input_key(data_class, hashlib.sha256(f"demo-input-{i}".encode()).hexdigest())


def test_inputs_are_uploaded_before_any_job_is_registered(monkeypatch):
    log = []
    env = _setup(monkeypatch, _FakeS3(log))
    assert main(["--demo", "2", "--data-class", "open", "--upload-inputs", "b"], env=env) == 0
    kinds = [e[0] for e in log]
    assert kinds.index("post") > max(i for i, k in enumerate(kinds) if k == "put")
    assert [e for e in log if e[0] == "put"] == [
        ("put", _key(0), b"demo-input-0"),
        ("put", _key(1), b"demo-input-1"),
    ]


def test_an_input_that_already_exists_is_not_uploaded_again(monkeypatch, capsys):
    log = []
    env = _setup(monkeypatch, _FakeS3(log, existing={_key(0)}))
    assert main(["--demo", "2", "--data-class", "open", "--upload-inputs", "b"], env=env) == 0
    assert [e[1] for e in log if e[0] == "put"] == [_key(1)]
    assert "1/2 inputs uploaded" in capsys.readouterr().out


def _precondition(status: int, code: str):
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "PutObject"
    )


def test_every_put_sends_if_none_match(monkeypatch):
    # The bucket policy refuses an unconditional PutObject for everyone, the maintainer's login included.
    seen = []

    class Recording(_FakeS3):
        def put_object(self, Bucket, Key, Body, **kw):
            seen.append(kw)
            super().put_object(Bucket, Key, Body, **kw)

    env = _setup(monkeypatch, Recording([]))
    assert main(["--demo", "2", "--data-class", "open", "--upload-inputs", "b"], env=env) == 0
    assert [k["IfNoneMatch"] for k in seen] == ["*"] * 2


def test_every_put_carries_the_sha256_so_s3_verifies_the_bytes(monkeypatch):
    seen = []

    class Recording(_FakeS3):
        def put_object(self, Bucket, Key, Body, **kw):
            seen.append((Key, kw.get("ChecksumSHA256")))
            super().put_object(Bucket, Key, Body, **kw)

    env = _setup(monkeypatch, Recording([]))
    assert main(["--demo", "2", "--data-class", "open", "--upload-inputs", "b"], env=env) == 0
    assert seen == [
        (_key(i), s3.b64_digest(hashlib.sha256(f"demo-input-{i}".encode()).hexdigest()))
        for i in range(2)
    ]


def test_a_file_put_carries_the_sha256_of_the_file(monkeypatch, tmp_path):
    seen = []

    class Recording(_FakeS3):
        def put_object(self, Bucket, Key, Body, **kw):
            seen.append(kw.get("ChecksumSHA256"))

    f = tmp_path / "clip.bin"
    f.write_bytes(b"clip bytes")
    env = _setup(monkeypatch, Recording([]))
    assert (
        main(
            [
                "--files",
                str(f),
                "--model",
                "m",
                "--prompt-version",
                "v",
                "--data-class",
                "open",
                "--batch",
                "b1",
                "--scene",
                "s1",
                "--upload-inputs",
                "b",
            ],
            env=env,
        )
        == 0
    )
    assert seen == [s3.b64_digest(hashlib.sha256(b"clip bytes").hexdigest())]


@pytest.mark.parametrize(
    "status,code", [(412, "PreconditionFailed"), (409, "ConditionalRequestConflict")]
)
def test_a_precondition_failure_on_put_counts_as_already_there(monkeypatch, capsys, status, code):
    class Raced(_FakeS3):
        def put_object(self, Bucket, Key, Body, **kw):
            super().put_object(Bucket, Key, Body, **kw)
            if Key == _key(0):
                raise _precondition(status, code)

    env = _setup(monkeypatch, Raced([]))
    assert main(["--demo", "2", "--data-class", "open", "--upload-inputs", "b"], env=env) == 0
    assert "1/2 inputs uploaded" in capsys.readouterr().out


def test_a_failed_upload_registers_no_job(monkeypatch, capsys):
    log = []
    env = _setup(monkeypatch, _FakeS3(log, fail_on=_key(1)))
    assert main(["--demo", "2", "--data-class", "open", "--upload-inputs", "b"], env=env) == 1
    assert ("post",) not in log
    assert "upload" in capsys.readouterr().err


def test_a_403_on_head_is_not_missing_and_registers_nothing(monkeypatch, capsys):
    # Anything but "not found" must fail closed: a 403 means we cannot tell whether the object exists.
    log = []
    fake = _FakeS3(log, head_status=403)
    env = _setup(monkeypatch, fake)
    assert main(["--demo", "2", "--data-class", "open", "--upload-inputs", "b"], env=env) == 1
    assert not [e for e in log if e[0] in ("put", "post")]
    err = capsys.readouterr().err
    assert "HEAD input 0: 403 AccessDenied" in err
    assert "data-plane allow list" in err


def test_a_failed_put_names_the_step(monkeypatch, capsys):
    log = []
    env = _setup(monkeypatch, _FakeS3(log, fail_on=_key(1)))
    assert main(["--demo", "2", "--data-class", "open", "--upload-inputs", "b"], env=env) == 1
    assert "PUT input 1" in capsys.readouterr().err


def test_uploaded_bytes_and_keys_match_the_registered_jobs(monkeypatch):
    log = []
    fake = _FakeS3(log)
    env = _setup(monkeypatch, fake)
    assert main(["--demo", "3", "--data-class", "derived", "--upload-inputs", "b"], env=env) == 0
    puts = {e[1]: e[2] for e in log if e[0] == "put"}
    assert len(fake.posted) == 3 and len(puts) == 3
    for job in fake.posted:
        key = s3.input_key("derived", job["input_sha256"])
        assert hashlib.sha256(puts[key]).hexdigest() == job["input_sha256"]


def test_the_bucket_may_come_from_the_environment(monkeypatch):
    log = []
    env = _setup(monkeypatch, _FakeS3(log)) | {"FLEET_INPUTS_BUCKET": "b"}
    assert main(["--demo", "1", "--data-class", "open"], env=env) == 0
    assert any(e[0] == "put" for e in log)


def test_without_a_bucket_nothing_is_uploaded(monkeypatch):
    log = []
    env = _setup(monkeypatch, _FakeS3(log))
    assert main(["--demo", "1", "--data-class", "open"], env=env) == 0
    assert log == [("post",)]


def test_the_aws_login_credential_provider_can_load():
    # `--upload-inputs` uses the caller's own credentials, and docs/workstation.md signs in with `aws login`.
    # botocore reads those sessions only with its CRT extra; without it boto3.client("s3") raised
    # MissingDependencyException in the 2026-11-29 revocation drill (ADR 0031, amendment).
    from botocore.compat import HAS_CRT

    assert HAS_CRT
