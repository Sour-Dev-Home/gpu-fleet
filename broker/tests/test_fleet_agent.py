"""fleet-agent (ADR 0117): the brief stays on this machine (outbox, by hash), the broker gets a tailnet job, and wait
checks the hand-back in the inbox against the broker's hash."""

import hashlib
import json
import os

import pytest
from fleet_broker import agent, enqueue, transfer
from tokens import ADMIN

BASE = "c" * 40


@pytest.fixture
def env(tmp_path):
    return {
        "FLEET_ADMIN_TOKEN": ADMIN,
        "FLEET_BROKER_URL": "https://broker.example",
        "FLEET_AGENT_OUTBOX": str(tmp_path / "out"),
        "FLEET_AGENT_INBOX": str(tmp_path / "in"),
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


def brief_file(tmp_path, text="Fix the geometry tool."):
    p = tmp_path / "brief.md"
    p.write_text(text, encoding="utf-8")
    return str(p)


def states(monkeypatch, *answers):
    seq = iter(answers)
    asked = []

    def job_states(base_url, token, job_ids, *, sign, allow_http=False):
        asked.append((job_ids, sign))
        return [next(seq)]

    monkeypatch.setattr(transfer, "job_states", job_states)
    return asked


def test_submit_writes_the_brief_by_its_hash_and_queues_a_tailnet_job(
    tmp_path, env, posted, capsys
):
    argv = ["submit", brief_file(tmp_path), "--profile", "metaphor", "--base", BASE, "--requires", "ghidra",
            "--serial-group", "geometry"]  # fmt: skip
    assert agent.main(argv, env) == 0
    job = posted[0]
    sha = job["input_sha256"]
    raw = (tmp_path / "out" / f"{sha}.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == sha
    doc = json.loads(raw)
    assert (doc["schema"], doc["profile"], doc["base_commit"], doc["text"]) == (
        "agent-brief-v1", "metaphor", BASE, "Fix the geometry tool.",
    )  # fmt: skip
    assert doc["requires"] == ["ghidra", "profile:metaphor"]
    assert job == {
        "job_id": f"agent-{sha[:20]}", "input_sha256": sha, "model": "claude-sonnet", "prompt_version": "agent-v1",
        "data_class": "derived", "transport": "tailnet", "requires": ["ghidra", "profile:metaphor"],
        "serial_group": "geometry", "batch": "agent",  # `fleet-progress agent` shows a dead job's reason
    }  # fmt: skip
    assert "geometry tool" not in json.dumps(job)  # the text never goes to the broker
    assert capsys.readouterr().out.strip() == job["job_id"]


def test_two_submits_of_one_brief_are_two_jobs(tmp_path, env, posted):
    for _ in range(2):
        assert (
            agent.main(
                ["submit", brief_file(tmp_path), "--profile", "metaphor", "--base", BASE], env
            )
            == 0
        )
    assert posted[0]["job_id"] != posted[1]["job_id"]


@pytest.mark.parametrize(
    "extra",
    [["--base", "abc"], ["--base", BASE, "--profile", "Bad_Name"], ["--base", BASE, "--model", "gpt"],
     ["--base", BASE, "--requires", "has space"]],
)  # fmt: skip
def test_submit_refuses_bad_arguments(tmp_path, env, posted, extra):
    argv = ["submit", brief_file(tmp_path), "--profile", "metaphor", *extra]
    assert agent.main(argv, env) == 2
    assert posted == [] and not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "content", [b"", b"   \n", b"\xff\xfe not utf-8", b"x" * (1024 * 1024 + 1)]
)
def test_submit_refuses_a_bad_brief_file(tmp_path, env, posted, content):
    p = tmp_path / "brief.md"
    p.write_bytes(content)
    assert agent.main(["submit", str(p), "--profile", "metaphor", "--base", BASE], env) == 2
    assert posted == [] and not (tmp_path / "out").exists()


def test_submit_reports_a_refused_job(tmp_path, env, monkeypatch, capsys):
    monkeypatch.setattr(enqueue, "post_job_with_retries", lambda *a, **k: 422)
    assert (
        agent.main(["submit", brief_file(tmp_path), "--profile", "metaphor", "--base", BASE], env)
        == 1
    )
    assert "422" in capsys.readouterr().err


def handback(tmp_path, job_id, doc=None) -> str:
    raw = json.dumps(doc or {"schema": "agent-handback-v1", "job_id": job_id}).encode()
    (tmp_path / "in").mkdir(exist_ok=True)
    (tmp_path / "in" / f"{job_id}.json").write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_wait_polls_until_done_and_prints_the_hand_back(tmp_path, env, monkeypatch, capsys):
    sha = handback(tmp_path, "agent-1")
    asked = states(
        monkeypatch,
        {"job_id": "agent-1", "state": "queued", "attempts": 0},
        {"job_id": "agent-1", "state": "leased", "attempts": 1},
        {
            "job_id": "agent-1",
            "state": "done",
            "attempts": 1,
            "result_sha256": sha,
            "done_by": "laptop",
        },
    )
    slept = []
    assert agent.main(["wait", "agent-1", "--interval", "5"], env, sleep=slept.append) == 0
    assert slept == [5, 5] and all(sign is False for _, sign in asked)
    assert json.loads(capsys.readouterr().out)["job_id"] == "agent-1"


def test_wait_refuses_a_hand_back_that_does_not_match(tmp_path, env, monkeypatch, capsys):
    handback(tmp_path, "agent-1", {"report": "from a lost attempt"})
    states(
        monkeypatch,
        {
            "job_id": "agent-1",
            "state": "done",
            "attempts": 2,
            "result_sha256": "0" * 64,
            "done_by": "x",
        },
    )
    assert agent.main(["wait", "agent-1"], env, sleep=lambda s: None) == 1
    out = capsys.readouterr()
    assert "does not match" in out.err and "lost attempt" not in out.out + out.err


@pytest.mark.parametrize("state", ["dead", "cancelled", "unknown"])
def test_wait_ends_on_a_job_that_will_not_finish(env, monkeypatch, capsys, state):
    states(monkeypatch, {"job_id": "agent-1", "state": state, "attempts": 3})
    assert agent.main(["wait", "agent-1"], env, sleep=lambda s: None) == 1
    err = capsys.readouterr().err
    assert f"job agent-1 is {state}" in err
    if state != "unknown":  # the broker's reason code is where fleet-progress shows it
        assert "fleet-progress" in err


def done_with(monkeypatch, sha):
    states(
        monkeypatch,
        {"job_id": "agent-1", "state": "done", "attempts": 1, "result_sha256": sha, "done_by": "x"},
    )


def test_wait_on_a_failed_outcome_prints_its_reason_and_exits_4(tmp_path, env, monkeypatch, capsys):
    # ADR 0117: a failure after the worktree exists completes the job with a failure hand-back
    doc = {
        "job_id": "agent-1",
        "outcome": "failed",
        "reason": "bad_output",
        "report": "DERIVED REPORT",
    }
    done_with(monkeypatch, handback(tmp_path, "agent-1", doc))
    assert agent.main(["wait", "agent-1"], env, sleep=lambda s: None) == agent.EXIT_FAILED == 4
    out = capsys.readouterr()
    assert json.loads(out.out)["outcome"] == "failed"  # the hand-back itself, as for a done job
    assert "job agent-1 failed: bad_output" in out.err and "DERIVED" not in out.err


def test_wait_names_only_a_code_as_the_reason(tmp_path, env, monkeypatch, capsys):
    doc = {"job_id": "agent-1", "outcome": "failed", "reason": "free text from somewhere"}
    done_with(monkeypatch, handback(tmp_path, "agent-1", doc))
    assert agent.main(["wait", "agent-1"], env, sleep=lambda s: None) == 4
    err = capsys.readouterr().err
    assert "failed: unknown" in err and "free text" not in err


@pytest.mark.parametrize("doc", [{"job_id": "agent-1", "outcome": "done", "reason": None},
                                 {"job_id": "agent-1"}])  # fmt: skip
def test_wait_on_a_done_outcome_exits_0_and_says_so(tmp_path, env, monkeypatch, capsys, doc):
    done_with(monkeypatch, handback(tmp_path, "agent-1", doc))
    assert agent.main(["wait", "agent-1"], env, sleep=lambda s: None) == 0
    assert "job agent-1 done" in capsys.readouterr().err


def test_wait_gives_up_at_its_timeout(env, monkeypatch):
    states(monkeypatch, *[{"job_id": "agent-1", "state": "leased", "attempts": 1}] * 5)
    now = iter([0.0, 30.0, 61.0, 61.0])
    assert (
        agent.main(
            ["wait", "agent-1", "--timeout", "1"],
            env,
            sleep=lambda s: None,
            clock=lambda: next(now),
        )
        == 3
    )


def test_follow_up_pins_a_new_job_to_the_worker_that_did_the_first(
    tmp_path, env, posted, monkeypatch, capsys
):
    sha = handback(
        tmp_path, "agent-1", {"job_id": "agent-1", "profile": "metaphor", "model": "claude-opus"}
    )
    states(
        monkeypatch,
        {
            "job_id": "agent-1",
            "state": "done",
            "attempts": 1,
            "result_sha256": sha,
            "done_by": "laptop",
        },
    )
    assert agent.main(["follow-up", "agent-1", "the merge queue reports a conflict"], env) == 0
    job = posted[0]
    doc = json.loads((tmp_path / "out" / f"{job['input_sha256']}.json").read_bytes())
    assert (doc["follow_up_of"], doc["message"], doc["profile"]) == (
        "agent-1", "the merge queue reports a conflict", "metaphor",
    )  # fmt: skip
    assert job == {
        "job_id": f"agent-{job['input_sha256'][:20]}", "input_sha256": job["input_sha256"], "model": "claude-opus",
        "prompt_version": "agent-v1", "data_class": "derived", "transport": "tailnet",
        "requires": ["profile:metaphor"], "pinned_to": "laptop", "batch": "agent",
    }  # fmt: skip
    assert capsys.readouterr().out.strip() == job["job_id"]


def test_follow_up_of_a_job_that_is_not_done_is_refused(env, posted, monkeypatch):
    states(monkeypatch, {"job_id": "agent-1", "state": "leased", "attempts": 1})
    assert agent.main(["follow-up", "agent-1", "hello"], env) == 1
    assert posted == []


def test_an_empty_follow_up_message_is_refused_before_asking_the_broker(env, posted, monkeypatch):
    asked = states(monkeypatch)
    assert agent.main(["follow-up", "agent-1", "  "], env) == 2
    assert posted == [] and asked == []


def test_follow_up_of_a_failed_preflight_is_refused(tmp_path, env, posted, monkeypatch, capsys):
    doc = {
        "job_id": "agent-1",
        "profile": "metaphor",
        "model": "claude-opus",
        "outcome": "failed",
        "reason": "setup",
    }
    sha = handback(tmp_path, "agent-1", doc)
    states(monkeypatch, {"job_id": "agent-1", "state": "done", "attempts": 1, "result_sha256": sha, "done_by": "laptop"})  # fmt: skip
    assert agent.main(["follow-up", "agent-1", "try again"], env) == 1
    assert (
        posted == [] and "never ran (preflight failed): submit it again" in capsys.readouterr().err
    )


# ---- list: which agent jobs ran, are running, or how they ended (derived text never printed) ----

MARK = "SECRETMARK-7f3a"


def put_brief(tmp_path, n, mtime, profile="metaphor", base=BASE, **extra):
    doc = {
        "schema": "agent-brief-v1",
        "profile": profile,
        "text": f"{MARK} task {n}",
        "nonce": str(n),
        **extra,
    }
    if base:
        doc["base_commit"] = base
    sha = agent.write_brief(tmp_path / "out", doc)
    os.utime(tmp_path / "out" / f"{sha}.json", (mtime, mtime))
    return sha


def listed(monkeypatch, answer):
    """Fake the broker: answer maps job_id -> state dict; every call is recorded."""
    calls = []

    def job_states(base_url, token, job_ids, *, sign, allow_http=False):
        calls.append((list(job_ids), sign))
        if isinstance(answer, Exception):
            raise answer
        return [answer.get(j, {"job_id": j, "state": "unknown", "attempts": 0}) for j in job_ids]

    monkeypatch.setattr(transfer, "job_states", job_states)
    return calls


def test_list_with_an_empty_outbox_says_so(env, monkeypatch, capsys):
    calls = listed(monkeypatch, {})
    assert agent.main(["list"], env) == 0
    assert "no agent jobs" in capsys.readouterr().out and calls == []


def test_list_is_newest_first_and_limited(tmp_path, env, monkeypatch, capsys):
    shas = [put_brief(tmp_path, n, 1_700_000_000 + n * 3600) for n in range(5)]
    listed(monkeypatch, {})
    assert agent.main(["list", "--limit", "3", "--json"], env) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["job_id"] for r in rows] == [agent.job_id_for(s) for s in reversed(shas[2:])]


def test_list_default_limit_is_20(tmp_path, env, monkeypatch, capsys):
    for n in range(25):
        put_brief(tmp_path, n, 1_700_000_000 + n)
    listed(monkeypatch, {})
    assert agent.main(["list", "--json"], env) == 0
    assert len(json.loads(capsys.readouterr().out)) == 20


def test_list_shows_the_hand_back_outcome_reason_check_pr_and_worker(
    tmp_path, env, monkeypatch, capsys
):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    jid = agent.job_id_for(sha)
    doc = {"job_id": jid, "outcome": "failed", "reason": "bad_output", "worker": "laptop", "profile": "metaphor",
           "pr": {"number": 7, "url": "https://github.com/o/r/pull/7"}, "check": {"passed": False, "summary": MARK},
           "report": MARK}  # fmt: skip
    hb = handback(tmp_path, jid, doc)
    listed(
        monkeypatch,
        {
            jid: {
                "job_id": jid,
                "state": "done",
                "attempts": 1,
                "result_sha256": hb,
                "done_by": "laptop",
            }
        },
    )
    assert agent.main(["list", "--json"], env) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert (row["job_id"], row["profile"], row["base"], row["state"]) == (
        jid,
        "metaphor",
        BASE[:12],
        "done",
    )
    assert (row["outcome"], row["reason"], row["check_passed"], row["worker"]) == (
        "failed",
        "bad_output",
        False,
        "laptop",
    )
    assert row["pr"] == "https://github.com/o/r/pull/7"
    assert agent.main(["list"], env) == 0
    line = capsys.readouterr().out.splitlines()[-1]
    for part in (
        jid,
        "metaphor",
        BASE[:12],
        "done",
        "failed",
        "bad_output",
        "no",
        "pull/7",
        "laptop",
    ):
        assert part in line


def test_list_without_a_hand_back_shows_the_state(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    jid = agent.job_id_for(sha)
    listed(monkeypatch, {jid: {"job_id": jid, "state": "leased", "attempts": 1}})
    assert agent.main(["list"], env) == 0
    out = capsys.readouterr().out
    assert "leased" in out and "mismatch" not in out


def test_list_shows_a_hand_back_that_does_not_match(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    jid = agent.job_id_for(sha)
    handback(tmp_path, jid, {"job_id": jid, "outcome": "done", "report": MARK})
    listed(
        monkeypatch,
        {jid: {"job_id": jid, "state": "done", "attempts": 1, "result_sha256": "0" * 64}},
    )
    assert agent.main(["list"], env) == 0
    out = capsys.readouterr()
    assert "hand-back mismatch" in out.out and MARK not in out.out + out.err


def test_list_asks_the_broker_once_for_all_jobs_without_signing(tmp_path, env, monkeypatch):
    for n in range(4):
        put_brief(tmp_path, n, 1_700_000_000 + n)
    calls = listed(monkeypatch, {})
    assert agent.main(["list"], env) == 0
    assert len(calls) == 1 and len(calls[0][0]) == 4 and calls[0][1] is False


def test_list_degrades_to_a_question_mark_when_the_broker_fails(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    listed(monkeypatch, transfer.TransferError("the broker is unreachable"))
    assert agent.main(["list", "--json"], env) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)[0]["state"] == "?" and agent.job_id_for(sha) in out.out
    assert len(out.err.strip().splitlines()) == 1 and "unreachable" in out.err


def test_list_degrades_when_there_is_no_token(tmp_path, env, monkeypatch, capsys):
    put_brief(tmp_path, 1, 1_700_000_000)
    del env["FLEET_ADMIN_TOKEN"]
    assert agent.main(["list", "--json"], env) == 0
    out = capsys.readouterr()
    assert json.loads(out.out)[0]["state"] == "?" and len(out.err.strip().splitlines()) == 1


def test_list_offline_never_calls_the_broker(tmp_path, env, monkeypatch, capsys):
    put_brief(tmp_path, 1, 1_700_000_000)
    calls = listed(monkeypatch, {})
    assert agent.main(["list", "--offline", "--json"], env) == 0
    assert calls == [] and json.loads(capsys.readouterr().out)[0]["state"] is None


def test_list_never_prints_derived_text(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000, profile=MARK, follow_up_of=MARK, message=MARK)
    jid = agent.job_id_for(sha)
    # a worker is a registry name; free text (it has spaces) is dropped, a bare name-shaped string cannot be told apart
    doc = {"job_id": jid, "outcome": MARK, "reason": MARK, "worker": f"{MARK} is text", "profile": MARK, "report": MARK,
           "pr": {"number": 3, "url": MARK}, "check": {"passed": True, "summary": MARK, "output": MARK},
           "denied_calls": [MARK], "session_id": MARK}  # fmt: skip
    hb = handback(tmp_path, jid, doc)
    listed(monkeypatch, {jid: {"job_id": jid, "state": "done", "attempts": 1, "result_sha256": hb}})
    for extra in ([], ["--json"], ["--offline"]):
        assert agent.main(["list", *extra], env) == 0
        out = capsys.readouterr()
        assert MARK not in out.out + out.err
