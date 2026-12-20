"""fleet-agent relay (ADR 0128): a request file in the queue folder becomes a job, or a refusal that posts nothing."""

import hashlib
import json

import pytest
from fleet_broker import agent, enqueue, transfer
from tokens import ADMIN

BASE = "c" * 40
SECRET_TEXT = "Rewrite the geometry tool, secret-brief-marker."


@pytest.fixture
def env(tmp_path):
    return {
        "FLEET_ADMIN_TOKEN": ADMIN,
        "FLEET_BROKER_URL": "https://broker.example",
        "FLEET_AGENT_OUTBOX": str(tmp_path / "out"),
        "FLEET_AGENT_INBOX": str(tmp_path / "in"),
        "FLEET_AGENT_QUEUE": str(tmp_path / "queue"),
    }


@pytest.fixture
def posted(monkeypatch):
    jobs = []
    monkeypatch.setattr(
        enqueue,
        "post_job_with_retries",
        lambda url, tok, job, allow_http=False: jobs.append(job) or 201,
    )
    return jobs


class Time:
    """A clock the fake sleep advances, so the loop runs without real time."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def request(tmp_path, name, doc, ext="json"):
    q = tmp_path / "queue"
    q.mkdir(exist_ok=True)
    p = q / f"{name}.{ext}"
    p.write_bytes(doc if isinstance(doc, bytes) else json.dumps(doc).encode())
    return p


def submit_doc(**over):
    doc = {"kind": "submit", "brief": SECRET_TEXT, "base": BASE, "profile": "metaphor"}
    doc.update(over)
    return doc


def relay(env, *extra, hours="0.01", t=None):
    t = t or Time()
    argv = ["relay", "--profile", "metaphor", "--hours", hours, *extra]
    return agent.main(argv, env, t.sleep, t.clock), t


def result(tmp_path, name):
    return json.loads((tmp_path / "queue" / "done" / f"{name}.result.json").read_text())


def test_a_valid_submit_posts_a_tailnet_derived_job(tmp_path, env, posted, capsys):
    request(tmp_path, "a", submit_doc(requires=["ghidra"], serial_group="geometry"))
    code, _ = relay(env)
    assert code == 0
    job = posted[0]
    assert job["requires"] == ["ghidra", "profile:metaphor"]
    assert (job["transport"], job["data_class"], job["batch"]) == ("tailnet", "derived", "agent")
    assert job["serial_group"] == "geometry" and job["model"] == "claude-sonnet"
    assert result(tmp_path, "a") == {"job_id": job["job_id"]}
    assert (tmp_path / "queue" / "done" / "a.json").exists()
    assert not (tmp_path / "queue" / "a.json").exists()
    sha = job["input_sha256"]
    doc = json.loads((tmp_path / "out" / f"{sha}.json").read_bytes())
    assert doc["text"] == SECRET_TEXT and doc["base_commit"] == BASE
    assert capsys.readouterr().out.strip() == f"a.json: {job['job_id']}"


def test_a_profile_outside_the_allowlist_is_refused_without_a_post(tmp_path, env, posted):
    request(tmp_path, "a", submit_doc(profile="other"))
    relay(env)
    assert posted == []
    assert "profile" in result(tmp_path, "a")["error"]
    assert not (tmp_path / "out").exists()


def test_the_same_checks_as_submit_apply(tmp_path, env, posted):
    request(tmp_path, "base", submit_doc(base="abc"))
    request(tmp_path, "empty", submit_doc(brief="  \n"))
    request(tmp_path, "model", submit_doc(model="gpt"))
    request(tmp_path, "req", submit_doc(requires=["has space"]))
    relay(env)
    assert posted == []
    for name in ("base", "empty", "model", "req"):
        assert "error" in result(tmp_path, name)


def test_a_tmp_file_is_ignored(tmp_path, env, posted):
    p = request(tmp_path, "a", submit_doc(), ext="tmp")
    relay(env)
    assert posted == [] and p.exists()
    assert not (tmp_path / "queue" / "done").exists() or not list(
        (tmp_path / "queue" / "done").iterdir()
    )


def test_the_job_cap_refuses_the_rest_without_crashing(tmp_path, env, posted, capsys):
    for n in range(3):
        request(tmp_path, f"r{n}", submit_doc())
    code, _ = relay(env, "--max-jobs", "2")
    assert code == 0 and len(posted) == 2
    errors = [result(tmp_path, f"r{n}") for n in range(3)]
    assert sum("job_id" in r for r in errors) == 2
    refused = next(r for r in errors if "error" in r)
    assert "max-jobs" in refused["error"]


def test_the_relay_exits_by_itself_after_its_hours(tmp_path, env, posted):
    t = Time()
    code, _ = relay(env, "--poll", "2", hours="1", t=t)
    assert code == 0
    assert 3600 <= t.now < 3600 + 2 + 1e-9  # stopped at the lifetime, not before and not much after


def test_a_request_arriving_late_is_still_served(tmp_path, env, posted):
    t = Time()
    real_sleep = t.sleep

    def sleep(s):
        real_sleep(s)
        if t.now == 4.0:
            request(tmp_path, "late", submit_doc())

    argv = ["relay", "--profile", "metaphor", "--hours", "0.01"]
    assert agent.main(argv, env, sleep, t.clock) == 0
    assert len(posted) == 1


def test_a_follow_up_for_an_unknown_job_is_refused(tmp_path, env, posted, monkeypatch):
    monkeypatch.setattr(
        transfer, "job_states", lambda *a, **k: pytest.fail("the broker must not be asked")
    )
    request(tmp_path, "f", {"kind": "follow_up", "job_id": "agent-" + "a" * 20, "message": "hi"})
    relay(env)
    assert posted == []
    assert "this relay" in result(tmp_path, "f")["error"]


def test_a_follow_up_for_a_job_this_relay_submitted_is_posted(tmp_path, env, posted, monkeypatch):
    request(tmp_path, "a", submit_doc())
    t = Time()
    real_sleep = t.sleep
    seen = {}

    raw = json.dumps(
        {"schema": "agent-handback-v1", "profile": "metaphor", "model": "claude-sonnet"}
    ).encode()
    (tmp_path / "in").mkdir()

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        (tmp_path / "in" / f"{ids[0]}.json").write_bytes(raw)
        return [{"job_id": ids[0], "state": "done", "done_by": "laptop",
                 "result_sha256": hashlib.sha256(raw).hexdigest()}]  # fmt: skip

    monkeypatch.setattr(transfer, "job_states", job_states)

    def sleep(s):
        real_sleep(s)
        if posted and "f" not in seen:
            seen["f"] = 1
            request(
                tmp_path,
                "f",
                {"kind": "follow_up", "job_id": posted[0]["job_id"], "message": "again"},
            )

    assert (
        agent.main(["relay", "--profile", "metaphor", "--hours", "0.01"], env, sleep, t.clock) == 0
    )
    assert len(posted) == 2 and posted[1]["pinned_to"] == "laptop"
    assert result(tmp_path, "f") == {"job_id": posted[1]["job_id"]}


@pytest.mark.parametrize(
    "content",
    [
        b"{not json",
        b"\xff\xfe",
        b"[]",
        b"x" * (1024 * 1024 + 1),
        json.dumps(submit_doc(extra=1)).encode(),
        json.dumps(submit_doc(brief=5)).encode(),
        json.dumps(submit_doc(requires="ghidra")).encode(),
        json.dumps({"kind": "cancel", "job_id": "x"}).encode(),
        json.dumps({"kind": "follow_up", "job_id": "agent-x", "message": "m", "x": 1}).encode(),
    ],
)
def test_malformed_requests_are_refused_without_a_post(tmp_path, env, posted, content):
    request(tmp_path, "bad", content)
    code, _ = relay(env)
    assert code == 0 and posted == []
    assert "error" in result(tmp_path, "bad")
    assert (tmp_path / "queue" / "done" / "bad.json").exists()


def test_the_brief_and_the_message_never_reach_stdout_or_stderr(tmp_path, env, posted, capsys):
    request(tmp_path, "a", submit_doc())
    request(tmp_path, "b", submit_doc(profile="other"))
    request(tmp_path, "c", {"kind": "follow_up", "job_id": "agent-x", "message": SECRET_TEXT})
    request(tmp_path, "d", submit_doc(extra=SECRET_TEXT))
    relay(env)
    out = capsys.readouterr()
    assert "secret-brief-marker" not in out.out + out.err
    assert len(out.out.strip().splitlines()) == 4  # one line per request


def test_a_broker_failure_is_that_requests_error_and_the_loop_goes_on(tmp_path, env, monkeypatch):
    calls = []

    def post(url, tok, job, allow_http=False):
        calls.append(job)
        if len(calls) == 1:
            raise enqueue.UploadFailed("the broker is unreachable")
        return 201

    monkeypatch.setattr(enqueue, "post_job_with_retries", post)
    request(tmp_path, "a", submit_doc())
    request(tmp_path, "b", submit_doc())
    code, _ = relay(env)
    assert code == 0 and len(calls) == 2
    assert "unreachable" in result(tmp_path, "a")["error"]
    assert "job_id" in result(tmp_path, "b")


def test_status_files_are_written_every_interval(tmp_path, env, posted, monkeypatch):
    request(tmp_path, "a", submit_doc())
    asked = []

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        asked.append(ids)
        return [{"job_id": ids[0], "state": "leased"}]

    monkeypatch.setattr(transfer, "job_states", job_states)
    relay(env, hours="0.05")  # 180 s: three 60 s polls
    status = tmp_path / "queue" / "status" / f"{posted[0]['job_id']}.json"
    doc = json.loads(status.read_text())
    assert doc["state"] == "leased" and doc["updated"]
    assert 2 <= len(asked) <= 4
    assert not list((tmp_path / "queue" / "status").glob("*.tmp"))


def test_a_status_poll_failure_does_not_stop_the_relay(tmp_path, env, posted, monkeypatch):
    request(tmp_path, "a", submit_doc())

    def job_states(*a, **k):
        raise transfer.TransferError("down")

    monkeypatch.setattr(transfer, "job_states", job_states)
    code, _ = relay(env, hours="0.05")
    assert code == 0


def test_a_missing_token_stops_the_relay_at_start(tmp_path, env, posted):
    del env["FLEET_ADMIN_TOKEN"]
    request(tmp_path, "a", submit_doc())
    code, t = relay(env)
    assert code == 2 and posted == [] and t.sleeps == []
    assert (tmp_path / "queue" / "a.json").exists()


def test_ctrl_c_exits_cleanly(tmp_path, env, posted):
    def sleep(_):
        raise KeyboardInterrupt

    assert agent.main(["relay", "--profile", "metaphor"], env, sleep, Time().clock) == 0


def test_nothing_secret_is_written_to_the_queue_folder(tmp_path, env, posted):
    request(tmp_path, "a", submit_doc())
    relay(env, hours="0.05")
    for p in (tmp_path / "queue").rglob("*"):
        if p.is_file():
            data = p.read_text()
            assert ADMIN not in data and "broker.example" not in data
