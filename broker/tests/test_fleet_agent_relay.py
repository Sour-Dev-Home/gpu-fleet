"""fleet-agent relay (ADR 0128): a request file in the queue folder becomes a job, or a refusal that posts nothing."""

import hashlib
import http.client
import json
import os
import ssl
import subprocess
import sys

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
    sent = request(tmp_path, "a", submit_doc(requires=["ghidra"], serial_group="geometry"))
    sent_sha = hashlib.sha256(sent.read_bytes()).hexdigest()
    code, _ = relay(env)
    assert code == 0
    job = posted[0]
    assert job["requires"] == ["ghidra", "profile:metaphor"]
    assert (job["transport"], job["data_class"], job["batch"]) == ("tailnet", "derived", "agent")
    assert job["serial_group"] == "geometry" and job["model"] == "claude-sonnet"
    assert job["prompt_version"] == "agent-v3"
    assert result(tmp_path, "a") == {"job_id": job["job_id"], "in_reply_to": sent_sha}  # N5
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


@pytest.mark.parametrize("value", [True, False])
def test_a_submit_request_may_say_report_only(tmp_path, env, posted, value):
    request(tmp_path, "a", submit_doc(report_only=value))  # ADR 0148
    relay(env)
    doc = json.loads((tmp_path / "out" / f"{posted[0]['input_sha256']}.json").read_bytes())
    assert doc.get("report_only", False) is value
    assert ("report_only" in doc) is value  # false is a normal brief, with the same keys as before
    assert "report_only" not in posted[0]


@pytest.mark.parametrize("value", ["true", 1, 0, None, []])
def test_report_only_in_a_request_is_a_strict_boolean(tmp_path, env, posted, value):
    request(tmp_path, "a", submit_doc(report_only=value))
    relay(env)
    assert posted == [] and not (tmp_path / "out").exists()
    assert result(tmp_path, "a")["error"] == "report_only is true or false"


def test_a_follow_up_request_cannot_say_report_only(tmp_path, env, posted):
    request(tmp_path, "a", {"kind": "follow_up", "job_id": "agent-x", "message": "m",
                            "report_only": True})  # fmt: skip
    relay(env)
    assert posted == []
    assert result(tmp_path, "a")["error"] == "a follow_up request takes only: job_id, kind, message"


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
    assert [j["prompt_version"] for j in posted] == [
        "agent-v3",
        "agent-v3",
    ]  # ADR 0141: both post paths
    assert result(tmp_path, "f") == {
        "job_id": posted[1]["job_id"],
        "in_reply_to": hashlib.sha256(
            json.dumps(
                {"kind": "follow_up", "job_id": posted[0]["job_id"], "message": "again"}
            ).encode()
        ).hexdigest(),
    }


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
    a = result(tmp_path, "a")  # an exception from the post: the job may exist (N3)
    assert a["job_id"] == calls[0]["job_id"] and a["error"].startswith("unconfirmed:")
    assert "unreachable" not in a["error"]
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


def done_state(tmp_path, monkeypatch, doc):
    """The broker says done; the hand-back `doc` is in the inbox under its hash."""
    raw = json.dumps(doc).encode()
    (tmp_path / "in").mkdir(exist_ok=True)

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        (tmp_path / "in" / f"{ids[0]}.json").write_bytes(raw)
        return [{"job_id": ids[0], "state": "done", "done_by": "laptop",
                 "result_sha256": hashlib.sha256(raw).hexdigest()}]  # fmt: skip

    monkeypatch.setattr(transfer, "job_states", job_states)


def test_a_done_job_that_needs_a_decision_is_announced_once_without_its_text(
    tmp_path, env, posted, monkeypatch, capsys
):
    # ADR 0129: the relay window says a decision is waiting, and never echoes the derived question
    request(tmp_path, "a", submit_doc())
    question = {"question": "SECRET-QUESTION?", "options": ["SECRET-OPTION"], "recommendation": "SECRET-REC",
                "context": "SECRET-CONTEXT"}  # fmt: skip
    done_state(
        tmp_path, monkeypatch, {"outcome": "needs_decision", "reason": None, "decision": question}
    )
    relay(env, hours="0.05")
    out = capsys.readouterr()
    assert out.out.count(f"{posted[0]['job_id']}: needs a decision") == 1
    assert "SECRET" not in out.out + out.err


def test_a_done_job_that_finished_normally_prints_no_decision_line(
    tmp_path, env, posted, monkeypatch, capsys
):
    request(tmp_path, "a", submit_doc())
    done_state(tmp_path, monkeypatch, {"outcome": "done", "reason": None})
    relay(env, hours="0.05")
    assert "needs a decision" not in capsys.readouterr().out


def test_a_hand_back_that_cannot_be_read_does_not_stop_the_status_poll(
    tmp_path, env, posted, monkeypatch
):
    request(tmp_path, "a", submit_doc())
    monkeypatch.setattr(
        transfer, "job_states",
        lambda *a, **k: [{"job_id": posted[0]["job_id"], "state": "done", "result_sha256": "0" * 64}],
    )  # fmt: skip
    code, _ = relay(env, hours="0.05")
    status = tmp_path / "queue" / "status" / f"{posted[0]['job_id']}.json"
    assert code == 0 and json.loads(status.read_text())["state"] == "done"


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


# --- fix round (review of ADR 0128's relay) ---------------------------------------------------------------------


GOOD_HANDBACK = {"schema": "agent-handback-v1", "profile": "metaphor", "model": "claude-sonnet"}


def job_id_of(tmp_path):
    return result(tmp_path, "a")["job_id"]


def run_with_follow_up(tmp_path, env, monkeypatch, handback, *extra, bare_state=False):
    """Submit request `a`; once it is filed drop follow-up `f`; the broker says `a` is done with `handback`."""
    request(tmp_path, "a", submit_doc())
    (tmp_path / "in").mkdir(exist_ok=True)
    raw = json.dumps(handback).encode()

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        (tmp_path / "in" / f"{ids[0]}.json").write_bytes(raw)
        if bare_state:
            return [{"job_id": ids[0]}]
        return [{"job_id": ids[0], "state": "done", "done_by": "laptop",
                 "result_sha256": hashlib.sha256(raw).hexdigest()}]  # fmt: skip

    monkeypatch.setattr(transfer, "job_states", job_states)
    t = Time()
    seen = {}

    def sleep(s):
        t.sleep(s)
        if "f" not in seen and (tmp_path / "queue" / "done" / "a.result.json").exists():
            seen["f"] = 1
            request(
                tmp_path, "f", {"kind": "follow_up", "job_id": job_id_of(tmp_path), "message": "m"}
            )

    argv = ["relay", "--profile", "metaphor", "--hours", "0.01", *extra]
    return agent.main(argv, env, sleep, t.clock)


def failing_done(real):
    def broken(path, doc):
        if path.parent.name == "done":
            raise OSError("disk says no")
        real(path, doc)

    return broken


def test_a_request_whose_filing_fails_is_posted_once_and_stays_claimed(
    tmp_path, env, posted, monkeypatch
):
    """I1 + N2: the result write raises every time; no re-post, and the claim keeps its name and job id."""
    real = agent._atomic_json
    monkeypatch.setattr(agent, "_atomic_json", failing_done(real))
    request(tmp_path, "a", submit_doc())
    code, t = relay(env)
    assert code == 0 and len(t.sleeps) > 5 and len(posted) == 1
    assert not (tmp_path / "queue" / "a.json").exists()
    work = tmp_path / "queue" / "work"
    assert len(list(work.glob("*--a.json"))) == 1
    (state,) = work.glob("*--a.state.json")
    assert json.loads(state.read_text())["job_id"] == posted[0]["job_id"]
    # the next start recovers it: an interrupted result with the job id, never a second post
    monkeypatch.setattr(agent, "_atomic_json", real)
    relay(env)
    got = result(tmp_path, "a")
    assert got["job_id"] == posted[0]["job_id"] and got["error"].startswith("interrupted:")
    assert len(posted) == 1 and list(work.iterdir()) == []
    assert (tmp_path / "queue" / "done" / "a.json").exists()


UID = "1" * 32


def plant_claim(tmp_path, name, doc=None, job_id=None, uid=UID):
    work = tmp_path / "queue" / "work"
    work.mkdir(parents=True, exist_ok=True)
    claim = work / f"{uid}--{name}.json"
    claim.write_bytes(json.dumps(doc or submit_doc()).encode())
    if job_id:
        (work / f"{uid}--{name}.state.json").write_text(json.dumps({"job_id": job_id}))
    return claim


def test_a_claim_left_by_a_dead_relay_is_filed_as_interrupted_and_never_reposted(
    tmp_path, env, posted, monkeypatch
):
    """N2: start-up recovery, with a known job id (polled) and without one."""
    jid = "agent-" + "a" * 20
    claim = plant_claim(tmp_path, "a", job_id=jid)
    raw_sha = hashlib.sha256(claim.read_bytes()).hexdigest()
    plant_claim(tmp_path, "b", uid="2" * 32)
    asked = []

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        asked.append(ids[0])
        return [{"job_id": ids[0], "state": "leased"}]

    monkeypatch.setattr(transfer, "job_states", job_states)
    code, _ = relay(env, hours="0.05")
    assert code == 0 and posted == []
    a, b = result(tmp_path, "a"), result(tmp_path, "b")
    assert (
        a["job_id"] == jid and a["error"].startswith("interrupted:") and a["in_reply_to"] == raw_sha
    )
    assert "job_id" not in b and b["error"].startswith("interrupted:")
    assert list((tmp_path / "queue" / "work").iterdir()) == []
    assert (tmp_path / "queue" / "done" / "a.json").exists()
    assert set(asked) == {jid}
    assert (
        json.loads((tmp_path / "queue" / "status" / f"{jid}.json").read_text())["state"] == "leased"
    )


def test_a_recovered_claim_never_overwrites_a_result_of_the_same_name(tmp_path, env, posted):
    done = tmp_path / "queue" / "done"
    done.mkdir(parents=True)
    (done / "a.result.json").write_text('{"job_id": "agent-first"}')
    plant_claim(tmp_path, "a")
    relay(env)
    assert json.loads((done / "a.result.json").read_text()) == {"job_id": "agent-first"}
    (other,) = done.glob("a-dup-*.result.json")
    assert json.loads(other.read_text())["error"].startswith("interrupted:")


def test_an_existing_result_is_never_overwritten(tmp_path, env, posted):
    """M1: a second request with the same name is refused and the first result stays."""
    done = tmp_path / "queue" / "done"
    done.mkdir(parents=True)
    (done / "a.result.json").write_text('{"job_id": "agent-first"}')
    request(tmp_path, "a", submit_doc())
    relay(env)
    assert posted == []
    assert json.loads((done / "a.result.json").read_text()) == {"job_id": "agent-first"}
    refused = list(done.glob("a-dup-*.result.json"))
    assert len(refused) == 1 and "unique" in json.loads(refused[0].read_text())["error"]


@pytest.mark.parametrize("name", ["a.result", "has space", ".hidden", "x" * 101, "-dash"])
def test_a_badly_named_request_is_refused_and_cannot_hit_another_result(
    tmp_path, env, posted, name
):
    """M1: `a.result.json` would otherwise write over request a's result."""
    request(tmp_path, "a", submit_doc())
    relay(env)
    first = result(tmp_path, "a")
    request(tmp_path, name, submit_doc())
    relay(env)
    assert result(tmp_path, "a") == first and len(posted) == 1
    assert not (tmp_path / "queue" / f"{name}.json").exists()
    rejected = list((tmp_path / "queue" / "done").glob("rejected-*.result.json"))
    assert len(rejected) == 1 and "name" in json.loads(rejected[0].read_text())["error"]


def test_an_unanswered_post_is_unconfirmed_counted_and_polled(tmp_path, env, monkeypatch):
    """I2: status 0 may mean the broker inserted the job."""
    calls = []
    monkeypatch.setattr(
        enqueue,
        "post_job_with_retries",
        lambda url, tok, job, allow_http=False: calls.append(job) or 0,
    )
    asked = []

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        asked.append(ids[0])
        return [{"job_id": ids[0], "state": "unknown"}]

    monkeypatch.setattr(transfer, "job_states", job_states)
    request(tmp_path, "a", submit_doc())
    request(tmp_path, "b", submit_doc())
    code, _ = relay(env, "--max-jobs", "1", hours="0.05")
    assert code == 0 and len(calls) == 1  # the second request is refused: the attempt counted
    a = result(tmp_path, "a")
    assert a["job_id"] == calls[0]["job_id"] and a["error"].startswith("unconfirmed:")
    assert "max-jobs" in result(tmp_path, "b")["error"]
    assert asked and set(asked) == {a["job_id"]}
    status = tmp_path / "queue" / "status" / f"{a['job_id']}.json"
    assert json.loads(status.read_text())["state"] == "unknown"


def test_a_follow_up_whose_post_is_unanswered_is_unconfirmed_too(tmp_path, env, monkeypatch):
    calls = []

    def post(url, tok, job, allow_http=False):
        calls.append(job)
        return 201 if len(calls) == 1 else 0

    monkeypatch.setattr(enqueue, "post_job_with_retries", post)
    assert run_with_follow_up(tmp_path, env, monkeypatch, GOOD_HANDBACK) == 0
    f = result(tmp_path, "f")
    assert f["job_id"] == calls[1]["job_id"] and f["error"].startswith("unconfirmed:")


def test_the_cap_counts_follow_ups(tmp_path, env, posted, monkeypatch):
    """M7."""
    assert run_with_follow_up(tmp_path, env, monkeypatch, GOOD_HANDBACK, "--max-jobs", "1") == 0
    assert len(posted) == 1 and "max-jobs" in result(tmp_path, "f")["error"]


def test_a_follow_up_with_a_profile_outside_the_allowlist_is_refused(
    tmp_path, env, posted, monkeypatch
):
    """M5: the hand-back is a file on disk; its profile is checked again."""
    run_with_follow_up(tmp_path, env, monkeypatch, {**GOOD_HANDBACK, "profile": "other"})
    assert len(posted) == 1 and "profile" in result(tmp_path, "f")["error"]


@pytest.mark.parametrize("state", ["done", "dead", "cancelled"])
def test_a_final_job_is_not_polled_again(tmp_path, env, posted, monkeypatch, state):
    """M7: three intervals pass, the broker is asked once."""
    asked = []

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        asked.append(ids)
        return [{"job_id": ids[0], "state": state}]

    monkeypatch.setattr(transfer, "job_states", job_states)
    request(tmp_path, "a", submit_doc())
    relay(env, hours="0.05")
    assert len(asked) == 1
    status = tmp_path / "queue" / "status" / f"{posted[0]['job_id']}.json"
    assert json.loads(status.read_text())["state"] == state


def test_a_queue_with_a_symlinked_done_folder_stops_the_relay(tmp_path, env, posted, capsys):
    """I3: nothing is moved through the link."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "settings.json").write_text("keep")
    (tmp_path / "queue").mkdir()
    try:
        (tmp_path / "queue" / "done").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    request(tmp_path, "settings", submit_doc(profile="other"))
    code, _ = relay(env)
    assert code == 2 and posted == []
    assert sorted(p.name for p in outside.iterdir()) == ["settings.json"]
    assert (outside / "settings.json").read_text() == "keep"
    assert "link" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform != "win32", reason="mklink /J is Windows")
def test_a_real_junction_as_done_stops_the_relay_and_moves_nothing(tmp_path, env, posted):
    """I3 with the real thing: a junction needs no admin rights."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "settings.json").write_text("keep")
    (tmp_path / "queue").mkdir()
    made = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(tmp_path / "queue" / "done"), str(outside)],
        capture_output=True,
        check=False,
    )
    if made.returncode != 0:
        pytest.skip("junctions cannot be created here")
    request(tmp_path, "settings", submit_doc(profile="other"))
    code, _ = relay(env)
    assert code == 2 and posted == []
    assert sorted(p.name for p in outside.iterdir()) == ["settings.json"]
    assert (tmp_path / "queue" / "settings.json").exists()


@pytest.mark.parametrize("leaf", ["done", "status", "work"])
def test_a_reparse_point_folder_stops_the_relay(tmp_path, env, posted, monkeypatch, capsys, leaf):
    """I3: a Windows junction is no symlink; the helper that spots reparse points is patched here."""
    real = agent._is_link
    monkeypatch.setattr(agent, "_is_link", lambda p: p.name == leaf or real(p))
    request(tmp_path, "a", submit_doc())
    code, _ = relay(env)
    assert code == 2 and posted == []
    assert (tmp_path / "queue" / "a.json").exists()
    assert "reparse" in capsys.readouterr().err


def test_a_folder_that_turns_into_a_link_while_running_stops_the_relay(
    tmp_path, env, posted, monkeypatch
):
    t = Time()
    real = agent._is_link
    flip = {"on": False}
    monkeypatch.setattr(agent, "_is_link", lambda p: (flip["on"] and p.name == "done") or real(p))

    def sleep(s):
        t.sleep(s)
        if t.now >= 4:
            flip["on"] = True
            request(tmp_path, "late", submit_doc())

    code = agent.main(["relay", "--profile", "metaphor", "--hours", "0.01"], env, sleep, t.clock)
    assert code == 2 and posted == []


def test_the_link_check_reads_the_windows_reparse_attribute(tmp_path, monkeypatch):
    class FakeStat:
        st_file_attributes = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT
        st_mode = 0o040000

    monkeypatch.setattr(agent.os, "lstat", lambda p: FakeStat())
    assert agent._is_link(tmp_path)


def test_a_symlinked_request_file_is_skipped(tmp_path, env, posted):
    """I3: is_file() follows links; the target must be neither read nor moved."""
    target = tmp_path / "secret.json"
    target.write_text(json.dumps(submit_doc()))
    (tmp_path / "queue").mkdir()
    try:
        (tmp_path / "queue" / "link.json").symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    relay(env)
    assert posted == [] and target.exists()
    assert (tmp_path / "queue" / "link.json").is_symlink()


def test_a_reparse_point_request_file_is_skipped(tmp_path, env, posted, monkeypatch):
    real = agent._is_link
    monkeypatch.setattr(agent, "_is_link", lambda p: p.name == "j.json" or real(p))
    p = request(tmp_path, "j", submit_doc())
    relay(env)
    assert posted == [] and p.exists()


class Boom(Exception):
    pass


@pytest.mark.parametrize(
    "exc", [http.client.IncompleteRead(b"x"), Boom("secret-brief-marker"), ssl.SSLError("x")]
)
def test_a_post_that_raises_is_unconfirmed_with_its_job_id_and_polled(
    tmp_path, env, monkeypatch, capsys, exc
):
    """M3 + N3: after the attempt was counted, any exception from the post means the job may exist."""
    calls = []

    def post(url, tok, job, allow_http=False):
        calls.append(job)
        if len(calls) == 1:
            raise exc
        return 201

    asked = []

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        asked.append(ids[0])
        return [{"job_id": ids[0], "state": "unknown"}]

    monkeypatch.setattr(transfer, "job_states", job_states)
    monkeypatch.setattr(enqueue, "post_job_with_retries", post)
    request(tmp_path, "a", submit_doc())
    request(tmp_path, "b", submit_doc())
    code, _ = relay(env, hours="0.05")
    assert code == 0 and "job_id" in result(tmp_path, "b")
    a = result(tmp_path, "a")
    assert a["job_id"] == calls[0]["job_id"] and a["error"].startswith("unconfirmed:")
    assert calls[0]["job_id"] in asked
    assert (tmp_path / "queue" / "status" / f"{a['job_id']}.json").exists()
    out = capsys.readouterr()
    assert "secret-brief-marker" not in out.out + out.err + a["error"]


def test_an_exception_before_any_post_is_an_internal_error_without_a_job_id(
    tmp_path, env, posted, monkeypatch, capsys
):
    """M3 + N3: nothing was posted, so nothing is unconfirmed."""

    def boom(*a, **k):
        raise Boom("secret-brief-marker")

    monkeypatch.setattr(agent, "write_brief", boom)
    request(tmp_path, "a", submit_doc())
    relay(env)
    assert posted == [] and result(tmp_path, "a") == {
        "error": "internal error: Boom",
        "in_reply_to": hashlib.sha256(
            (tmp_path / "queue" / "done" / "a.json").read_bytes()
        ).hexdigest(),
    }
    out = capsys.readouterr()
    assert "secret-brief-marker" not in out.out + out.err


def test_a_follow_up_survives_a_hand_back_that_is_no_object(tmp_path, env, posted, monkeypatch):
    """M3: AttributeError on a JSON list."""
    assert run_with_follow_up(tmp_path, env, monkeypatch, [1, 2]) == 0
    assert result(tmp_path, "f")["error"] == "internal error: AttributeError"


def test_a_follow_up_survives_a_broker_answer_without_a_state(tmp_path, env, posted, monkeypatch):
    """M3: KeyError on st["state"]."""
    assert run_with_follow_up(tmp_path, env, monkeypatch, GOOD_HANDBACK, bare_state=True) == 0
    assert result(tmp_path, "f")["error"] == "internal error: KeyError"


def test_an_oserror_never_puts_a_local_path_into_the_result_or_stdout(
    tmp_path, env, monkeypatch, capsys
):
    """M4."""

    def post(url, tok, job, allow_http=False):
        raise OSError(2, "gone", "C:\\Users\\someone\\private\\file.json")

    monkeypatch.setattr(enqueue, "post_job_with_retries", post)
    request(tmp_path, "a", submit_doc())
    relay(env)
    out = capsys.readouterr()
    text = (tmp_path / "queue" / "done" / "a.result.json").read_text() + out.out + out.err
    assert "someone" not in text and "private" not in text
    assert result(tmp_path, "a")["error"].startswith("unconfirmed:")  # N3: raised by the post

    def before_post(*a, **k):
        raise OSError(2, "gone", "C:\\Users\\someone\\private\\file.json")

    monkeypatch.setattr(agent, "write_brief", before_post)  # raised before any post: a file error
    request(tmp_path, "b", submit_doc())
    relay(env)
    assert result(tmp_path, "b")["error"] == "file error: FileNotFoundError"


def test_a_brief_just_under_the_limit_full_of_newlines_is_accepted(tmp_path, env, posted):
    """M6: the JSON-escaped request is about twice the brief."""
    request(tmp_path, "a", submit_doc(brief="\n" * (agent.MAX_BRIEF_BYTES - 10) + "x"))
    relay(env)
    assert len(posted) == 1 and "job_id" in result(tmp_path, "a")


def test_a_brief_over_the_limit_is_still_refused(tmp_path, env, posted):
    request(tmp_path, "a", submit_doc(brief="x" * (agent.MAX_BRIEF_BYTES + 1)))
    relay(env)
    assert posted == [] and "over" in result(tmp_path, "a")["error"]


# --- second fix round (N1-N6) ------------------------------------------------------------------------------------


def victim_file(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    return victim


def link_to(victim, where):
    try:
        os.link(victim, where)
    except (OSError, NotImplementedError):
        pytest.skip("hard links cannot be created here")


def test_a_hardlink_planted_at_the_old_temp_name_of_a_result_is_not_written_through(
    tmp_path, env, monkeypatch
):
    """N1: done/.a.result.json.tmp was a predictable name; writing to it overwrote the victim."""
    victim = victim_file(tmp_path)

    def post(url, tok, job, allow_http=False):
        link_to(victim, tmp_path / "queue" / "done" / ".a.result.json.tmp")
        return 201

    monkeypatch.setattr(enqueue, "post_job_with_retries", post)
    request(tmp_path, "a", submit_doc())
    relay(env)
    assert victim.read_text() == "keep"
    assert "job_id" in result(tmp_path, "a")


def test_a_hardlink_planted_in_the_status_folder_is_not_written_through(
    tmp_path, env, posted, monkeypatch
):
    """N1: both the old temp name and the final name of status/<id>.json."""
    victim = victim_file(tmp_path)

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        status = tmp_path / "queue" / "status"
        for name in (f".{ids[0]}.json.tmp", f"{ids[0]}.json"):
            if not (status / name).exists():
                link_to(victim, status / name)
        return [{"job_id": ids[0], "state": "leased"}]

    monkeypatch.setattr(transfer, "job_states", job_states)
    request(tmp_path, "a", submit_doc())
    relay(env, hours="0.05")
    assert victim.read_text() == "keep"
    status = tmp_path / "queue" / "status" / f"{posted[0]['job_id']}.json"
    assert json.loads(status.read_text())["state"] == "leased"  # replaced, not written through


def test_atomic_json_replaces_a_hardlinked_destination_without_writing_through(tmp_path):
    victim = victim_file(tmp_path)
    dest = tmp_path / "d" / "x.json"
    dest.parent.mkdir()
    link_to(victim, dest)
    agent._atomic_json(dest, {"a": 1})
    assert victim.read_text() == "keep" and json.loads(dest.read_text()) == {"a": 1}


def test_atomic_json_refuses_a_symlink_destination(tmp_path):
    victim = victim_file(tmp_path)
    dest = tmp_path / "x.json"
    try:
        dest.symlink_to(victim)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    with pytest.raises(OSError, match="link"):
        agent._atomic_json(dest, {"a": 1})
    assert victim.read_text() == "keep"


def test_atomic_json_refuses_a_reparse_point_destination(tmp_path, monkeypatch):
    dest = tmp_path / "x.json"
    dest.write_text("keep")
    real = agent._is_link
    monkeypatch.setattr(agent, "_is_link", lambda p: p.name == "x.json" or real(p))
    with pytest.raises(OSError, match="link"):
        agent._atomic_json(dest, {"a": 1})
    assert dest.read_text() == "keep"


def test_atomic_json_removes_its_temp_file_when_it_fails(tmp_path, monkeypatch):
    def broken(src, dst):
        raise OSError("no")

    monkeypatch.setattr(agent.os, "replace", broken)
    with pytest.raises(OSError, match="no"):
        agent._atomic_json(tmp_path / "x.json", {"a": 1})
    assert list(tmp_path.iterdir()) == []


def flip_link(monkeypatch, leaf):
    """Make `leaf` look like a link from the moment flag['on'] is set."""
    real = agent._is_link
    flag = {"on": False}
    monkeypatch.setattr(agent, "_is_link", lambda p: (flag["on"] and p.name == leaf) or real(p))
    return flag


def test_done_turning_into_a_link_during_the_post_stops_the_relay_before_filing(
    tmp_path, env, monkeypatch
):
    """N4: the check before filing."""
    flag = flip_link(monkeypatch, "done")
    jobs = []

    def post(url, tok, job, allow_http=False):
        jobs.append(job)
        flag["on"] = True
        return 201

    monkeypatch.setattr(enqueue, "post_job_with_retries", post)
    request(tmp_path, "a", submit_doc())
    code, _ = relay(env)
    assert code == 2 and len(jobs) == 1
    assert list((tmp_path / "queue" / "done").iterdir()) == []


def test_done_turning_into_a_link_after_a_request_stops_the_relay_before_the_next_claim(
    tmp_path, env, posted, monkeypatch
):
    """N4: the check before the claim: request b is neither claimed nor posted."""
    flag = flip_link(monkeypatch, "done")
    real = agent._atomic_json

    def flipping(path, doc):
        real(path, doc)
        if path.name == "a.result.json":
            flag["on"] = True

    monkeypatch.setattr(agent, "_atomic_json", flipping)
    request(tmp_path, "a", submit_doc())
    request(tmp_path, "b", submit_doc())
    code, _ = relay(env)
    assert code == 2 and len(posted) == 1
    assert (tmp_path / "queue" / "b.json").exists()
    assert list((tmp_path / "queue" / "work").iterdir()) == []


def test_status_turning_into_a_link_during_a_poll_stops_the_relay_before_the_write(
    tmp_path, env, posted, monkeypatch
):
    """N4: the check before the status write."""
    flag = flip_link(monkeypatch, "status")

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        flag["on"] = True
        return [{"job_id": ids[0], "state": "leased"}]

    monkeypatch.setattr(transfer, "job_states", job_states)
    request(tmp_path, "a", submit_doc())
    code, _ = relay(env, hours="0.05")
    assert code == 2
    assert list((tmp_path / "queue" / "status").iterdir()) == []


def test_every_result_names_the_sha256_of_its_request_even_a_refusal(tmp_path, env, posted):
    """N5."""
    good = request(tmp_path, "a", submit_doc())
    bad = request(tmp_path, "bad", b"{not json")
    shas = {p.stem: hashlib.sha256(p.read_bytes()).hexdigest() for p in (good, bad)}
    relay(env)
    assert result(tmp_path, "a")["in_reply_to"] == shas["a"]
    assert result(tmp_path, "bad")["in_reply_to"] == shas["bad"]


def test_a_failed_status_poll_prints_its_type_once_per_job_and_type_and_never_a_body(
    tmp_path, env, posted, monkeypatch, capsys
):
    """N6."""
    calls = []

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        calls.append(ids[0])
        if len(calls) <= 3:
            raise transfer.TransferError("secret-brief-marker body")
        raise KeyError("secret-brief-marker body")

    monkeypatch.setattr(transfer, "job_states", job_states)
    request(tmp_path, "a", submit_doc())
    relay(env, hours="0.1")
    assert len(calls) >= 5
    err = capsys.readouterr().err
    assert err.count("fleet-agent: status poll failed: TransferError\n") == 1
    assert err.count("fleet-agent: status poll failed: KeyError\n") == 1
    assert "secret-brief-marker" not in err


def test_a_planted_sidecar_job_id_is_not_a_job_this_relay_submitted(
    tmp_path, env, posted, monkeypatch
):
    """I1: recovery polls a sidecar's job id, but a follow-up for it is refused and nothing is posted."""
    jid = "agent-" + "a" * 20
    plant_claim(tmp_path, "a", job_id=jid)
    asked = []

    def job_states(base_url, token, ids, *, sign, allow_http=False):
        asked.append(ids[0])
        return [{"job_id": ids[0], "state": "leased"}]

    monkeypatch.setattr(transfer, "job_states", job_states)
    request(tmp_path, "f", {"kind": "follow_up", "job_id": jid, "message": "hi"})
    relay(env, hours="0.05")
    assert posted == []
    assert "this relay" in result(tmp_path, "f")["error"]
    assert set(asked) == {jid}  # still status-polled


def test_only_max_jobs_recovered_ids_are_polled_but_every_claim_is_filed(
    tmp_path, env, posted, monkeypatch
):
    """I1: the cap on polled recovered ids."""
    ids = {n: "agent-" + str(n) * 20 for n in (1, 2, 3)}
    for n, jid in ids.items():
        plant_claim(tmp_path, f"r{n}", job_id=jid, uid=str(n) * 32)
    asked = []

    def job_states(base_url, token, ids_, *, sign, allow_http=False):
        asked.append(ids_[0])
        return [{"job_id": ids_[0], "state": "leased"}]

    monkeypatch.setattr(transfer, "job_states", job_states)
    relay(env, "--max-jobs", "2", hours="0.05")
    assert set(asked) == {ids[1], ids[2]}
    for n in (1, 2, 3):
        assert result(tmp_path, f"r{n}")["job_id"] == ids[n]
    assert list((tmp_path / "queue" / "work").iterdir()) == []


def test_a_lone_sidecar_is_deleted_not_filed_and_a_state_name_is_refused(tmp_path, env, posted):
    """M1: work/<uid>--x.state.json with no claim; a request named foo.state."""
    work = tmp_path / "queue" / "work"
    work.mkdir(parents=True)
    (work / f"{UID}--x.state.json").write_text(json.dumps({"job_id": "agent-" + "a" * 20}))
    request(tmp_path, "foo.state", submit_doc())
    relay(env)
    assert posted == []
    assert list(work.iterdir()) == []
    done = tmp_path / "queue" / "done"
    assert not list(done.glob("x*"))
    assert not list(done.glob("foo.state*"))
    (res,) = done.glob("rejected-*.result.json")
    assert "request name" in json.loads(res.read_text())["error"]


def test_a_sidecar_that_cannot_be_written_posts_nothing_and_keeps_the_attempt_count(
    tmp_path, env, posted, monkeypatch
):
    """M3: the work/ write raises OSError once; request a is a file error, and with --max-jobs 1 b still posts."""
    real = agent._atomic_json
    calls = []

    def flaky(path, doc):
        if path.parent.name == "work" and not calls:
            calls.append(path)
            raise OSError("disk says no")
        real(path, doc)

    monkeypatch.setattr(agent, "_atomic_json", flaky)
    request(tmp_path, "a", submit_doc())
    request(tmp_path, "b", submit_doc())
    relay(env, "--max-jobs", "1")
    assert result(tmp_path, "a")["error"] == "file error: OSError"
    assert "job_id" not in result(tmp_path, "a")
    assert len(posted) == 1 and result(tmp_path, "b")["job_id"] == posted[0]["job_id"]


def test_the_request_is_parsed_from_the_bytes_that_were_hashed(tmp_path, env, posted, monkeypatch):
    """M4: the claim changes after the first read; in_reply_to and the post both stay the bytes read."""
    sent = request(tmp_path, "a", submit_doc())
    sha = hashlib.sha256(sent.read_bytes()).hexdigest()
    real = agent._parse_request

    def swapped(arg):
        (claim,) = (tmp_path / "queue" / "work").glob("*--a.json")
        claim.write_text(json.dumps(submit_doc(brief="changed after the read")))
        return real(arg)

    monkeypatch.setattr(agent, "_parse_request", swapped)
    relay(env)
    assert len(posted) == 1
    assert result(tmp_path, "a")["in_reply_to"] == sha
    out = list((tmp_path / "out").glob("*.json"))
    assert len(out) == 1 and "changed after the read" not in out[0].read_text()
