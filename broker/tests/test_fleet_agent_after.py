"""ADR 0130 in fleet-agent: `--after`, base "after", the relay's `after` key, and `list` showing `blocked by` and elapsed."""

import hashlib
import json
import os

import pytest
from fleet_broker import agent, enqueue, transfer
from tokens import ADMIN

BASE = "c" * 40
PRE = "agent-" + "1" * 20
PRE2 = "agent-" + "2" * 20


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


def brief_file(tmp_path):
    p = tmp_path / "brief.md"
    p.write_text("Do the next part.", encoding="utf-8")
    return str(p)


# ---- submit ----


def test_submit_after_posts_the_ids_and_puts_them_in_the_brief(tmp_path, env, posted):
    argv = ["submit", brief_file(tmp_path), "--profile", "metaphor", "--base", "after",
            "--after", PRE, "--after", PRE2]  # fmt: skip
    assert agent.main(argv, env) == 0
    job = posted[0]
    assert job["after"] == [PRE, PRE2]
    doc = json.loads((tmp_path / "out" / f"{job['input_sha256']}.json").read_bytes())
    assert (doc["base_commit"], doc["after"]) == ("after", [PRE, PRE2])


def test_submit_with_after_defaults_the_base_to_after(tmp_path, env, posted):
    argv = ["submit", brief_file(tmp_path), "--profile", "metaphor", "--after", PRE]
    assert agent.main(argv, env) == 0
    doc = json.loads((tmp_path / "out" / f"{posted[0]['input_sha256']}.json").read_bytes())
    assert doc["base_commit"] == "after"


def test_a_job_without_after_posts_exactly_what_it_did(tmp_path, env, posted):
    assert (
        agent.main(["submit", brief_file(tmp_path), "--profile", "metaphor", "--base", BASE], env)
        == 0
    )
    assert "after" not in posted[0]
    doc = json.loads((tmp_path / "out" / f"{posted[0]['input_sha256']}.json").read_bytes())
    assert "after" not in doc


@pytest.mark.parametrize(
    "extra",
    [
        ["--base", "after"],  # "after" with nothing to wait for
        ["--base", BASE, "--after", "not-a-job-id"],
        ["--base", BASE, "--after", PRE, "--after", PRE],  # a repeat
        ["--base", "main", "--after", PRE],
    ]
    + [["--base", BASE] + [a for n in range(11) for a in ("--after", "agent-" + f"{n:020x}")]],
)
def test_submit_refuses_a_bad_after(tmp_path, env, posted, extra):
    argv = ["submit", brief_file(tmp_path), "--profile", "metaphor", *extra]
    assert agent.main(argv, env) == 2
    assert posted == [] and not (tmp_path / "out").exists()


def test_submit_without_a_base_or_after_is_refused(tmp_path, env, posted):
    assert agent.main(["submit", brief_file(tmp_path), "--profile", "metaphor"], env) == 2
    assert posted == []


# ---- the relay ----


class Time:
    def __init__(self):
        self.now = 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def request(tmp_path, name, doc):
    q = tmp_path / "queue"
    q.mkdir(exist_ok=True)
    (q / f"{name}.json").write_bytes(json.dumps(doc).encode())


def relay(env):
    t = Time()
    return agent.main(["relay", "--profile", "metaphor", "--hours", "0.01"], env, t.sleep, t.clock)


def submit_doc(**over):
    return {"kind": "submit", "brief": "Part two.", "base": "after", "profile": "metaphor"} | over


def result(tmp_path, name):
    return json.loads((tmp_path / "queue" / "done" / f"{name}.result.json").read_text())


def test_the_relay_chains_onto_a_job_it_submitted_in_this_run(tmp_path, env, posted):
    request(tmp_path, "a", submit_doc(base=BASE))
    t = Time()
    chained = []

    def sleep(seconds):  # the session reads a's result, then writes b after it
        t.sleep(seconds)
        if not chained and (tmp_path / "queue" / "done" / "a.result.json").exists():
            chained.append(result(tmp_path, "a")["job_id"])
            request(tmp_path, "b", submit_doc(after=chained[:]))

    assert (
        agent.main(["relay", "--profile", "metaphor", "--hours", "0.01"], env, sleep, t.clock) == 0
    )
    assert len(posted) == 2 and posted[1]["after"] == [posted[0]["job_id"]]


def test_the_relay_refuses_after_a_job_it_did_not_submit_in_this_run(tmp_path, env, posted):
    request(tmp_path, "a", submit_doc(after=[PRE]))  # a well-formed id, but not one of this run's
    assert relay(env) == 0
    assert posted == []
    assert "this relay did not submit" in result(tmp_path, "a")["error"]


@pytest.mark.parametrize(
    "doc",
    [
        submit_doc(),  # base "after" without an after list
        submit_doc(after=[]),
        submit_doc(after="agent-1"),  # text, not a list
        submit_doc(after=[1]),
        submit_doc(after=["nope"]),
        submit_doc(after=[PRE, PRE]),
        submit_doc(after=[f"agent-{n:020x}" for n in range(11)]),
        submit_doc(base="main", after=[PRE]),
    ],
)
def test_the_relay_refuses_a_bad_after_without_a_post(tmp_path, env, posted, doc):
    request(tmp_path, "a", doc)
    relay(env)
    assert posted == []
    assert "error" in result(tmp_path, "a")


def test_a_follow_up_request_still_takes_no_after(tmp_path, env, posted):
    request(tmp_path, "a", {"kind": "follow_up", "job_id": PRE, "message": "x", "after": [PRE]})
    relay(env)
    assert posted == []
    assert "error" in result(tmp_path, "a")


# ---- list ----

MARK = "SECRETMARK-9c1d"


def put_brief(tmp_path, n, mtime, **extra):
    doc = {"schema": "agent-brief-v1", "profile": "metaphor", "text": f"{MARK} {n}", "nonce": str(n),
           "base_commit": BASE, **extra}  # fmt: skip
    sha = agent.write_brief(tmp_path / "out", doc)
    os.utime(tmp_path / "out" / f"{sha}.json", (mtime, mtime))
    return sha


def listed(monkeypatch, answer):
    calls = []

    def job_states(base_url, token, job_ids, *, sign, allow_http=False):
        calls.append(list(job_ids))
        return [answer.get(j, {"job_id": j, "state": "unknown", "attempts": 0}) for j in job_ids]

    monkeypatch.setattr(transfer, "job_states", job_states)
    return calls


def test_list_says_which_predecessor_blocks_a_queued_job(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000, base_commit="after", after=[PRE, PRE2])
    jid = agent.job_id_for(sha)
    calls = listed(monkeypatch, {jid: {"job_id": jid, "state": "queued"},
                                 PRE: {"job_id": PRE, "state": "done"},
                                 PRE2: {"job_id": PRE2, "state": "leased"}})  # fmt: skip
    assert agent.main(["list"], env) == 0
    out = capsys.readouterr().out
    assert f"blocked by {PRE2}" in out and f"blocked by {PRE}" not in out
    assert PRE in calls[0] and PRE2 in calls[0]  # one request, with the predecessors in it


def test_list_json_carries_blocked_by(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000, base_commit="after", after=[PRE])
    jid = agent.job_id_for(sha)
    listed(
        monkeypatch,
        {jid: {"job_id": jid, "state": "queued"}, PRE: {"job_id": PRE, "state": "dead"}},
    )
    assert agent.main(["list", "--json"], env) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert (row["state"], row["blocked_by"]) == ("queued", PRE)


def test_list_does_not_block_a_job_whose_predecessors_are_done(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000, base_commit="after", after=[PRE])
    jid = agent.job_id_for(sha)
    listed(
        monkeypatch,
        {jid: {"job_id": jid, "state": "queued"}, PRE: {"job_id": PRE, "state": "done"}},
    )
    assert agent.main(["list", "--json"], env) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["blocked_by"] is None


def test_list_ignores_an_after_that_is_not_a_job_id(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000, after=["../../etc", MARK])
    jid = agent.job_id_for(sha)
    calls = listed(monkeypatch, {jid: {"job_id": jid, "state": "queued"}})
    assert agent.main(["list"], env) == 0
    assert calls[0] == [jid] and MARK not in capsys.readouterr().out.replace("SECRETMARK", "")


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (42, "42s"),
        (303, "5m03s"),
        (3720, "1h02m"),
        (0, "0s"),
        (-1, None),
        (True, None),
        ("9", None),
    ],
)
def test_list_shows_the_elapsed_time(tmp_path, env, monkeypatch, capsys, seconds, text):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    jid = agent.job_id_for(sha)
    raw = json.dumps({"job_id": jid, "outcome": "done", "elapsed_seconds": seconds}).encode()
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / f"{jid}.json").write_bytes(raw)
    listed(
        monkeypatch,
        {jid: {"job_id": jid, "state": "done", "result_sha256": hashlib.sha256(raw).hexdigest()}},
    )
    assert agent.main(["list", "--json"], env) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["elapsed"] == text
