"""fleet-enqueue --manifest --via-broker (ADR 0069): clips go up through broker-signed PUT URLs asked for per
chunk just before their uploads, never with the caller's AWS login; 412 means already there; a refused PUT
registers nothing; the job record is byte for byte the S3 path's."""

import http.client
import json
import ssl
import urllib.error
from pathlib import Path

import pytest
from fake_broker import BROKER, FakeBroker, Resp
from fleet_broker import enqueue, s3, transfer
from fleet_broker.enqueue import main
from test_enqueue_manifest import BODIES, GOLDEN, MODEL, VERSION, Reading, sha
from test_enqueue_transport import _setup
from tokens import ADMIN

ENV = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": BROKER}


def make_scene(root: Path) -> Path:
    d = root / "ch1-s007"
    (d / "shots").mkdir(parents=True)
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    for b in BODIES:
        (d / "shots" / f"{sha(b)}.mp4").write_bytes(b)
    return d


@pytest.fixture
def scene(tmp_path) -> Path:
    return make_scene(tmp_path)


@pytest.fixture
def broker(monkeypatch) -> FakeBroker:
    b = FakeBroker()
    monkeypatch.setattr(enqueue, "_open", b.open)
    monkeypatch.setattr(enqueue, "_s3_client", lambda: pytest.fail("no AWS client in --via-broker"))
    monkeypatch.setattr(enqueue, "_sleep", b.sleeps.append)
    return b


def argv(scene: Path, *extra) -> list[str]:
    return [
        "--manifest", str(scene / "manifest.tsv"), "--model", MODEL, "--prompt-version", VERSION,
        "--data-class", "footage", "--batch", "ch1-s007-pass1", *extra, "--via-broker",
    ]  # fmt: skip


def keys() -> list[str]:
    return [s3.input_key("footage", sha(b)) for b in BODIES]


def test_urls_are_asked_for_per_chunk_just_before_its_uploads(monkeypatch, scene, broker):
    monkeypatch.setattr(transfer, "UPLOAD_CHUNK", 2)
    assert main(argv(scene), env=ENV) == 0
    assert [e[0] for e in broker.log] == [
        "urls",
        "put",
        "put",
        "urls",
        "put",
        "post",
        "post",
        "post",
    ]
    assert [e for e in broker.log if e[0] == "urls"] == [("urls", 2), ("urls", 1)]
    assert {k: broker.objects[k] for k in keys()} == dict(zip(keys(), BODIES, strict=True))


def test_an_input_already_there_answers_412_and_counts_as_already_there(scene, broker, capsys):
    broker.objects[keys()[0]] = BODIES[0]
    assert main(argv(scene), env=ENV) == 0
    assert "fleet-enqueue: 2 uploaded, 1 already there" in capsys.readouterr().out
    assert len([e for e in broker.log if e[0] == "post"]) == 3


def test_the_summary_lines_are_exact_on_stdout(scene, broker, capsys):
    # the lines fleet-review's runner parses; review/tests/test_runner.py reads the same file (final review I2)
    golden = json.loads(
        (Path(__file__).parent / "golden" / "runner-cli-lines.json").read_text(encoding="utf-8")
    )
    assert main(argv(scene), env=ENV) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line in golden["enqueue"]["stdout"]] == golden["enqueue"][
        "stdout"
    ]


def test_a_fresh_footage_input_is_present_and_gets_no_put(scene, broker, capsys):
    broker.head_footage = True
    broker.objects[keys()[0]] = BODIES[0]
    assert main(argv(scene), env=ENV) == 0
    assert "fleet-enqueue: 2 uploaded, 1 already there" in capsys.readouterr().out
    assert ("put", keys()[0]) not in broker.log
    assert len([e for e in broker.log if e[0] == "put"]) == 2
    assert len([e for e in broker.log if e[0] == "post"]) == 3


def test_a_stale_footage_input_is_deleted_then_signed_and_uploaded(scene, broker, capsys):
    broker.head_footage = True
    broker.objects[keys()[0]] = BODIES[0]
    broker.stale.add(keys()[0])
    assert main(argv(scene), env=ENV) == 0
    assert "fleet-enqueue: 3 uploaded, 0 already there" in capsys.readouterr().out
    assert broker.log.index(("delete", keys()[0])) < broker.log.index(("put", keys()[0]))
    assert broker.objects[keys()[0]] == BODIES[0]


def test_a_checksum_error_stops_the_run_and_records_nothing(scene, broker, capsys):
    broker.put_status[keys()[1]] = 400
    assert main(argv(scene), env=ENV) == 1
    err = capsys.readouterr().err
    assert "no job registered" in err and "PUT file 2: HTTP 400" in err
    assert ("put", keys()[2]) not in broker.log  # the run stopped at the bad clip
    assert not [e for e in broker.log if e[0] == "post"]
    assert not (scene / "pass1-jobs.json").exists()


def test_a_refused_footage_put_registers_nothing(scene, broker, capsys):
    broker.head_footage = True
    broker.put_status[keys()[0]] = 403
    assert main(argv(scene), env=ENV) == 1
    assert "PUT file 1: HTTP 403" in capsys.readouterr().err
    assert not [e for e in broker.log if e[0] == "post"]


def test_the_record_is_the_same_as_the_s3_paths(monkeypatch, tmp_path, broker):
    via_s3 = make_scene(tmp_path / "s3")
    env = _setup(monkeypatch, Reading([]))
    assert main([*argv(via_s3)[:-1], "--upload-inputs", "b"], env=env) == 0
    via_broker = make_scene(tmp_path / "broker")
    monkeypatch.setattr(enqueue, "_open", broker.open)
    assert main(argv(via_broker), env=ENV) == 0
    assert (via_broker / "pass1-jobs.json").read_bytes() == (
        via_s3 / "pass1-jobs.json"
    ).read_bytes()


def test_storage_gets_the_signed_headers_and_never_the_token(scene, broker):
    assert main(argv(scene), env=ENV) == 0
    puts = [h for url, h in broker.headers_seen if url.startswith("https://s3.test/")]
    assert len(puts) == 3
    for h, body in zip(puts, BODIES, strict=True):
        assert "Authorization" not in h
        assert h["X-amz-checksum-sha256"] == s3.b64_digest(sha(body))
        assert h["If-none-match"] == "*" and h["Content-length"] == str(len(body))
    to_broker = [h for url, h in broker.headers_seen if url.startswith(BROKER)]
    assert all(h["Authorization"] == f"Bearer {ADMIN}" for h in to_broker)


@pytest.mark.parametrize(
    "args",
    [
        ["--demo", "2", "--data-class", "open", "--via-broker"],
        ["--files", "x.mp4", "--model", "m", "--prompt-version", "v", "--data-class", "open",
         "--via-broker"],
    ],
)  # fmt: skip
def test_via_broker_goes_with_manifest(broker, args, tmp_path, capsys, monkeypatch):
    (tmp_path / "x.mp4").write_bytes(b"clip")  # so only the --via-broker check can refuse it
    monkeypatch.chdir(tmp_path)
    assert main(args, env=ENV) == 2
    assert broker.log == []
    assert "--via-broker goes with --manifest" in capsys.readouterr().err


def test_via_broker_and_upload_inputs_are_exclusive(scene, broker):
    assert main(argv(scene, "--upload-inputs", "b"), env=ENV) == 2
    assert broker.log == []


def test_a_refused_token_is_one_sentence_without_the_token(scene, broker, capsys):
    broker.broker_status = 401
    assert main(argv(scene), env=ENV) == 1
    out = capsys.readouterr()
    assert "refused the admin token" in out.err
    assert ADMIN not in out.err + out.out
    assert not (scene / "pass1-jobs.json").exists()


@pytest.mark.parametrize("status", [400, 404, 413, 500, 503])
def test_no_failure_text_holds_the_token_or_a_signed_url(scene, broker, capsys, status):
    broker.broker_status = status
    assert main(argv(scene), env=ENV) == 1
    out = capsys.readouterr()
    assert ADMIN not in out.err + out.out


def test_a_refused_put_names_no_url_or_token(scene, broker, capsys):
    broker.put_status[keys()[0]] = 403
    assert main(argv(scene), env=ENV) == 1
    out = capsys.readouterr()
    assert ADMIN not in out.err + out.out and "s3.test" not in out.err + out.out


def tamper(monkeypatch, broker, change):
    """Let the broker answer /inputs/upload-urls, then change its JSON answer with `change(doc)`."""
    real = broker.open

    def open_(req, timeout):
        resp = real(req, timeout)
        if req.full_url.endswith("/inputs/upload-urls"):
            doc = json.loads(resp.read())
            change(doc)
            return Resp(200, json.dumps(doc).encode())
        return resp

    monkeypatch.setattr(enqueue, "_open", open_)


def test_a_plain_http_upload_url_is_never_used(monkeypatch, scene, broker, capsys):
    def to_http(doc):
        doc["items"][0]["url"] = doc["items"][0]["url"].replace("https:", "http:")

    tamper(monkeypatch, broker, to_http)
    assert main(argv(scene), env=ENV) == 1
    assert "not https" in capsys.readouterr().err
    assert not [e for e in broker.log if e[0] in ("put", "post")]


def test_an_answer_in_the_wrong_order_uploads_nothing(monkeypatch, scene, broker, capsys):
    tamper(monkeypatch, broker, lambda doc: doc["items"].reverse())
    assert main(argv(scene), env=ENV) == 1
    assert "do not match" in capsys.readouterr().err
    assert not [e for e in broker.log if e[0] in ("put", "post")]


def test_a_broker_without_s3_says_so(scene, broker, capsys):
    broker.broker_status = 404
    broker.broker_body = b'{"code": "presigned_urls_disabled"}'
    assert main(argv(scene), env=ENV) == 1
    assert "signs no URLs" in capsys.readouterr().err


def test_a_storage_connection_error_names_no_url(monkeypatch, scene, broker, capsys):
    real = broker.open

    def open_(req, timeout):
        if req.full_url.startswith("https://s3.test/"):
            raise urllib.error.URLError(f"cannot reach {req.full_url}")
        return real(req, timeout)

    monkeypatch.setattr(enqueue, "_open", open_)
    assert main(argv(scene), env=ENV) == 1
    err = capsys.readouterr().err
    assert "storage did not answer" in err and "s3.test" not in err


def test_a_malformed_signed_url_is_never_printed(monkeypatch, scene, broker, capsys):
    real = broker.open

    def open_(req, timeout):
        if req.full_url.startswith("https://s3.test/"):
            raise http.client.InvalidURL(f"URL can't contain control characters: {req.full_url}")
        return real(req, timeout)

    monkeypatch.setattr(enqueue, "_open", open_)
    assert main(argv(scene), env=ENV) == 1
    err = capsys.readouterr().err
    assert "no job registered" in err and "s3.test" not in err and "Signature" not in err
    assert not [e for e in broker.log if e[0] == "post"]


def test_the_put_says_octet_stream(scene, broker):
    assert main(argv(scene), env=ENV) == 0
    puts = [h for url, h in broker.headers_seen if url.startswith("https://s3.test/")]
    assert [h["Content-type"] for h in puts] == ["application/octet-stream"] * 3


def test_derived_is_refused_before_any_request(scene, broker, capsys):
    a = argv(scene)
    a[a.index("footage")] = "derived"
    assert main(a, env=ENV) == 2
    assert broker.log == [] and broker.headers_seen == []
    assert "derived" in capsys.readouterr().err


def test_a_rerun_after_a_partial_failure_finishes_without_duplicate_jobs(scene, broker, capsys):
    broker.put_status[keys()[1]] = 400
    assert main(argv(scene), env=ENV) == 1
    assert not [e for e in broker.log if e[0] == "post"]
    del broker.put_status[keys()[1]]
    capsys.readouterr()
    assert main(argv(scene), env=ENV) == 0
    assert "fleet-enqueue: 2 uploaded, 1 already there" in capsys.readouterr().out
    posts = [e[1] for e in broker.log if e[0] == "post"]
    assert len(posts) == 3 and len(set(posts)) == 3
    assert {k: broker.objects[k] for k in keys()} == dict(zip(keys(), BODIES, strict=True))
    assert len(json.loads((scene / "pass1-jobs.json").read_text(encoding="utf-8"))["jobs"]) == 3


@pytest.fixture
def slow(monkeypatch, broker):
    """Each PUT takes 200 virtual seconds on a URL that lives 300: the third starts at 400."""
    monkeypatch.setattr(transfer, "_clock", broker.clock)
    broker.put_seconds = 200
    return broker


def test_urls_that_would_expire_mid_chunk_are_asked_for_again(scene, slow):
    assert main(argv(scene), env=ENV) == 0
    assert [e for e in slow.log if e[0] == "urls"] == [("urls", 3), ("urls", 1)]
    assert {k: slow.objects[k] for k in keys()} == dict(zip(keys(), BODIES, strict=True))


def test_a_resign_never_deletes_an_input_uploaded_in_this_run(scene, slow):
    slow.head_footage = True
    assert main(argv(scene), env=ENV) == 0
    assert [e for e in slow.log if e[0] == "urls"] == [("urls", 3), ("urls", 1)]
    assert not [e for e in slow.log if e[0] == "delete"]
    assert len(slow.objects) == 3


def test_a_resign_keeps_delete_then_sign_for_a_stale_clip(scene, slow):
    slow.head_footage = True
    slow.objects[keys()[2]] = BODIES[2]
    slow.stale.add(keys()[2])
    assert main(argv(scene), env=ENV) == 0
    log = slow.log
    assert log.index(("delete", keys()[2])) < log.index(("put", keys()[2]))
    assert [e for e in log if e[0] == "delete"] == [("delete", keys()[2])]


def test_a_busy_broker_is_retried(scene, broker):
    broker.fail_first = [503]
    assert main(argv(scene), env=ENV) == 0
    assert len(broker.sleeps) == 1


def test_a_clip_over_the_cap_is_refused_before_any_request(monkeypatch, scene, broker, capsys):
    monkeypatch.setattr(enqueue, "MAX_FOOTAGE_BYTES", 5)
    assert main(argv(scene), env=ENV) == 2
    assert broker.log == []
    assert "over" in capsys.readouterr().err


def test_admin_env_is_one_shared_check(monkeypatch):
    assert enqueue.admin_env({"FLEET_ADMIN_TOKEN": " t0k\n", "FLEET_BROKER_URL": BROKER}) == (
        "t0k",
        BROKER,
        False,
    )
    with pytest.raises(ValueError, match="missing FLEET_ADMIN_TOKEN"):
        enqueue.admin_env({"FLEET_BROKER_URL": BROKER})
    with pytest.raises(ValueError, match="spaces or control") as e:
        enqueue.admin_env({"FLEET_ADMIN_TOKEN": "a b", "FLEET_BROKER_URL": BROKER})
    assert "a b" not in str(e.value)
    with pytest.raises(ValueError, match="refusing to send"):
        enqueue.admin_env({"FLEET_ADMIN_TOKEN": "t", "FLEET_BROKER_URL": "http://example.com"})


def test_the_resign_threshold_is_240_not_the_300_lifetime(scene, slow):
    """The third PUT starts 260 s after its URL was signed: over 240, under the 300 the URL lives."""
    slow.put_seconds = 130
    assert main(argv(scene), env=ENV) == 0
    assert [e for e in slow.log if e[0] == "urls"] == [("urls", 3), ("urls", 1)]


def test_a_url_exactly_240_s_old_is_still_used(scene, slow):
    slow.put_seconds = 120  # the third PUT starts at exactly 240
    assert main(argv(scene), env=ENV) == 0
    assert [e for e in slow.log if e[0] == "urls"] == [("urls", 3)]


def test_a_slow_ask_never_loops(monkeypatch, scene, broker):
    """Every clock reading is 241 s after the last: the first URL of a chunk is used however old it looks
    (n > 0), or the run would ask for the same file for ever."""
    state = {"now": 0.0, "calls": 0}

    def clock() -> float:
        state["calls"] += 1
        assert state["calls"] < 60, "re-signing in a loop"
        state["now"] += 241
        return state["now"]

    monkeypatch.setattr(transfer, "_clock", clock)
    assert main(argv(scene), env=ENV) == 0
    assert {k: broker.objects[k] for k in keys()} == dict(zip(keys(), BODIES, strict=True))


@pytest.mark.parametrize(
    "make",
    [
        lambda url: ssl.SSLError(f"EOF occurred in violation of protocol {url}"),
        lambda url: ConnectionResetError(f"reset by peer {url}"),
    ],
)
def test_a_connection_or_ssl_error_during_a_put_keeps_the_sentence_and_no_traceback(
    monkeypatch, scene, broker, capsys, make
):
    real = broker.open

    def open_(req, timeout):
        if req.full_url.startswith("https://s3.test/"):
            raise make(req.full_url)
        return real(req, timeout)

    monkeypatch.setattr(enqueue, "_open", open_)
    assert main(argv(scene), env=ENV) == 1
    err = capsys.readouterr().err
    assert "no job registered" in err and "storage did not answer" in err
    assert "Traceback" not in err and "s3.test" not in err
    assert not [e for e in broker.log if e[0] == "post"]
