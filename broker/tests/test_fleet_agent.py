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
        "job_id": f"agent-{sha[:20]}", "input_sha256": sha, "model": "claude-sonnet", "prompt_version": "agent-v3",
        "data_class": "derived", "transport": "tailnet", "requires": ["ghidra", "profile:metaphor"],
        "serial_group": "geometry", "batch": "agent",  # `fleet-progress agent` shows a dead job's reason
    }  # fmt: skip
    assert "geometry tool" not in json.dumps(job)  # the text never goes to the broker
    assert capsys.readouterr().out.strip() == job["job_id"]


def test_submit_report_only_marks_the_brief_and_nothing_else(tmp_path, env, posted):
    argv = ["submit", brief_file(tmp_path), "--profile", "metaphor", "--base", BASE]
    assert agent.main(argv, env) == 0
    assert agent.main([*argv, "--report-only"], env) == 0  # ADR 0148
    normal, report = (
        json.loads((tmp_path / "out" / f"{job['input_sha256']}.json").read_bytes())
        for job in posted
    )
    assert report["report_only"] is True and "report_only" not in normal
    assert set(report) - set(normal) == {
        "report_only"
    }  # a normal brief has the same keys as before
    assert set(posted[0]) == set(posted[1])  # the job at the broker says nothing new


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
        "prompt_version": "agent-v3", "data_class": "derived", "transport": "tailnet",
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
    assert row["pr"] == "o/r#7"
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
        "o/r#7",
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
    assert len(out.err.strip().splitlines()) == 1 and "TransferError" in out.err
    assert "unreachable" not in out.err  # the message text is never printed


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


def done_job(tmp_path, monkeypatch, doc, n=1, mtime=1_700_000_000):
    sha = put_brief(tmp_path, n, mtime)
    jid = agent.job_id_for(sha)
    hb = handback(tmp_path, jid, {"job_id": jid, **doc})
    listed(monkeypatch, {jid: {"job_id": jid, "state": "done", "attempts": 1, "result_sha256": hb}})
    return jid


@pytest.mark.parametrize(
    "url",
    [
        f"https://github.com/o/r/pull/7?q={MARK}",
        f"https://github.com/o/r/pull/7#{MARK}",
        f"https://example.com/{MARK}/o/r/pull/7",
        f"https://github.com/o/r/pull/7/{MARK}",
        f"https://github.com/o/{MARK} x/pull/7",
    ],
)
def test_list_prints_the_pr_as_owner_repo_number_only(tmp_path, env, monkeypatch, capsys, url):
    done_job(tmp_path, monkeypatch, {"outcome": "done", "pr": {"number": 7, "url": url}})
    for extra in ([], ["--json"]):
        assert agent.main(["list", *extra], env) == 0
        out = capsys.readouterr()
        assert MARK not in out.out + out.err
        assert "#7" in out.out and "http" not in out.out


def test_list_pr_from_a_real_url_and_without_one(tmp_path, env, monkeypatch, capsys):
    done_job(
        tmp_path,
        monkeypatch,
        {"pr": {"number": 7, "url": "https://github.com/Sour-Dev-Home/g_p.f/pull/12"}},
    )
    assert agent.main(["list", "--json"], env) == 0
    assert json.loads(capsys.readouterr().out)[0]["pr"] == "Sour-Dev-Home/g_p.f#12"


def test_list_pr_is_null_without_a_number_or_url(tmp_path, env, monkeypatch, capsys):
    done_job(tmp_path, monkeypatch, {"pr": {"number": MARK, "url": MARK}})
    assert agent.main(["list", "--json"], env) == 0
    assert json.loads(capsys.readouterr().out)[0]["pr"] is None


def test_list_an_oversized_inbox_file_is_unreadable_and_not_read(
    tmp_path, env, monkeypatch, capsys
):
    a = put_brief(tmp_path, 1, 1_700_000_000)
    b = put_brief(tmp_path, 2, 1_700_000_100)
    ja, jb = agent.job_id_for(a), agent.job_id_for(b)
    (tmp_path / "in").mkdir()
    big = tmp_path / "in" / f"{ja}.json"
    big.write_bytes(b" " * (agent.MAX_BRIEF_BYTES + 1))
    reads = []
    real = type(big).open
    monkeypatch.setattr(
        type(big), "open", lambda self, *a, **k: reads.append(self.name) or real(self, *a, **k)
    )
    listed(monkeypatch, {ja: {"job_id": ja, "state": "done", "result_sha256": "0" * 64}})
    assert agent.main(["list"], env) == 0
    out = capsys.readouterr().out
    assert "hand-back unreadable" in out and jb in out and ja in out
    assert big.name not in reads


def test_read_small_never_reads_more_than_the_limit_plus_one_even_if_stat_lies():
    import io
    from types import SimpleNamespace

    asked = []

    class Fake:
        def stat(self):
            return SimpleNamespace(st_size=10)  # small at the check; it grew before the read

        def open(self, mode):
            assert mode == "rb"
            buf = io.BytesIO(b" " * (agent.MAX_BRIEF_BYTES * 3))
            real = buf.read
            buf.read = lambda n=-1: asked.append(n) or real(n)
            return buf

    with pytest.raises(OSError):
        agent._read_small(Fake())
    assert asked and all(0 <= n <= agent.MAX_BRIEF_BYTES + 1 for n in asked)


def test_list_a_brief_that_cannot_be_stat_ed_still_lists_the_others(
    tmp_path, env, monkeypatch, capsys
):
    a = put_brief(tmp_path, 1, 1_700_000_000)
    b = put_brief(tmp_path, 2, 1_700_000_100)
    listed(monkeypatch, {})
    victim = f"{a}.json"
    real = type(tmp_path).stat

    def stat(self, *args, **kwargs):
        if self.name == victim:
            raise FileNotFoundError(victim)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "stat", stat)
    assert agent.main(["list", "--json"], env) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["job_id"] for r in rows] == [agent.job_id_for(b), agent.job_id_for(a)]


def test_list_pr_owner_is_at_most_39_characters_with_no_dots_or_underscores(
    tmp_path, env, monkeypatch, capsys
):
    long_owner = "a" * 40
    done_job(
        tmp_path,
        monkeypatch,
        {"pr": {"number": 7, "url": f"https://github.com/{long_owner}/r/pull/7"}},
    )
    assert agent.main(["list", "--json"], env) == 0
    assert json.loads(capsys.readouterr().out)[0]["pr"] == "#7"
    ok = "a" * 39
    assert agent._PR_URL.fullmatch(f"https://github.com/{ok}/r/pull/7")
    assert agent._PR_URL.fullmatch("https://github.com/Sour-Dev-Home/gpu-fleet/pull/12")
    assert not agent._PR_URL.fullmatch("https://github.com/a.b/r/pull/7")
    assert not agent._PR_URL.fullmatch("https://github.com/a_b/r/pull/7")


@pytest.mark.parametrize("payload", ["[" * 200000, "{" * 200000, '{"a": ' * 100000])
def test_list_a_deeply_nested_file_does_not_crash(tmp_path, env, monkeypatch, capsys, payload):
    a = put_brief(tmp_path, 1, 1_700_000_000)
    b = put_brief(tmp_path, 2, 1_700_000_100)
    ja, jb = agent.job_id_for(a), agent.job_id_for(b)
    raw = payload.encode()
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / f"{ja}.json").write_bytes(raw)
    (tmp_path / "out" / f"{b}.json").write_bytes(raw)  # the other brief is nested too
    listed(
        monkeypatch,
        {ja: {"job_id": ja, "state": "done", "result_sha256": hashlib.sha256(raw).hexdigest()}},
    )
    assert agent.main(["list", "--json"], env) == 0
    rows = {r["job_id"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows[ja]["handback"] == "unreadable" and rows[jb]["brief"] == "unreadable"
    assert rows[ja]["brief"] == "ok"


def test_list_a_corrupt_or_oversized_outbox_brief_is_one_unreadable_row(
    tmp_path, env, monkeypatch, capsys
):
    good = put_brief(tmp_path, 1, 1_700_000_000)
    bad = "a" * 64
    huge = "b" * 64
    (tmp_path / "out" / f"{bad}.json").write_text("{" + MARK, encoding="utf-8")
    (tmp_path / "out" / f"{huge}.json").write_bytes(b" " * (agent.MAX_BRIEF_BYTES + 1))
    listed(monkeypatch, {})
    for extra in ([], ["--json"]):
        assert agent.main(["list", *extra], env) == 0
        out = capsys.readouterr()
        assert MARK not in out.out + out.err
        assert agent.job_id_for(good) in out.out and agent.job_id_for(bad) in out.out
        assert agent.job_id_for(huge) in out.out
    assert agent.main(["list"], env) == 0
    assert capsys.readouterr().out.count("brief unreadable") == 2


@pytest.mark.parametrize("content", ["[1, 2]", '"text"', "null"])
def test_list_a_hand_back_that_is_not_an_object_is_unreadable_not_a_mismatch(
    tmp_path, env, monkeypatch, capsys, content
):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    jid = agent.job_id_for(sha)
    (tmp_path / "in").mkdir()
    raw = content.encode()
    (tmp_path / "in" / f"{jid}.json").write_bytes(raw)
    listed(
        monkeypatch,
        {jid: {"job_id": jid, "state": "done", "result_sha256": hashlib.sha256(raw).hexdigest()}},
    )
    assert agent.main(["list"], env) == 0
    out = capsys.readouterr().out
    assert "hand-back unreadable" in out and "mismatch" not in out


def test_list_a_garbage_inbox_file_never_prints_its_content(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    jid = agent.job_id_for(sha)
    (tmp_path / "in").mkdir()
    raw = f"\xff{MARK} not json".encode("latin-1")
    (tmp_path / "in" / f"{jid}.json").write_bytes(raw)
    listed(
        monkeypatch,
        {jid: {"job_id": jid, "state": "done", "result_sha256": hashlib.sha256(raw).hexdigest()}},
    )
    for extra in ([], ["--json"]):
        assert agent.main(["list", *extra], env) == 0
        out = capsys.readouterr()
        assert MARK not in out.out + out.err and "unreadable" in out.out


@pytest.mark.parametrize(
    "error", [transfer.TransferError(MARK), ValueError(MARK), enqueue.UploadFailed(MARK)]
)
def test_list_a_broker_error_prints_only_its_type(tmp_path, env, monkeypatch, capsys, error):
    put_brief(tmp_path, 1, 1_700_000_000)
    listed(monkeypatch, error)
    assert agent.main(["list"], env) == 0
    out = capsys.readouterr()
    assert MARK not in out.out + out.err and type(error).__name__ in out.err


def test_list_caps_the_worker_at_64_characters(tmp_path, env, monkeypatch, capsys):
    done_job(tmp_path, monkeypatch, {"worker": "w" * 65})
    assert agent.main(["list", "--json"], env) == 0
    assert json.loads(capsys.readouterr().out)[0]["worker"] is None
    done_job(tmp_path, monkeypatch, {"worker": "w" * 64})
    assert agent.main(["list", "--json"], env) == 0
    assert json.loads(capsys.readouterr().out)[0]["worker"] == "w" * 64


@pytest.mark.parametrize("base", ["C" * 40, "xyz", "c" * 11, ["c" * 12], {"a": MARK}, 123456789012])
def test_list_base_is_12_lowercase_hex_or_nothing(tmp_path, env, monkeypatch, capsys, base):
    put_brief(tmp_path, 1, 1_700_000_000, base=None, base_commit=base)
    listed(monkeypatch, {})
    assert agent.main(["list", "--json"], env) == 0
    out = capsys.readouterr().out
    assert json.loads(out)[0]["base"] is None and MARK not in out


def test_list_ignores_outbox_names_that_are_not_a_64_hex_hash(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    for name in ("notes.json", ("A" * 64) + ".json", ("a" * 63) + ".json", ("a" * 64) + ".txt"):
        (tmp_path / "out" / name).write_text("{}", encoding="utf-8")
    listed(monkeypatch, {})
    assert agent.main(["list", "--json"], env) == 0
    assert [r["job_id"] for r in json.loads(capsys.readouterr().out)] == [agent.job_id_for(sha)]


def test_list_a_directory_named_like_a_brief_does_not_crash(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    d = "d" * 64
    (tmp_path / "out" / f"{d}.json").mkdir()
    listed(monkeypatch, {})
    assert agent.main(["list", "--json"], env) == 0
    ids = [r["job_id"] for r in json.loads(capsys.readouterr().out)]
    assert agent.job_id_for(sha) in ids


def test_list_limit_zero_is_refused(tmp_path, env, monkeypatch, capsys):
    put_brief(tmp_path, 1, 1_700_000_000)
    calls = listed(monkeypatch, {})
    assert agent.main(["list", "--limit", "0"], env) == 2
    assert "at least 1" in capsys.readouterr().err and calls == []


def test_list_a_hand_back_is_unverified_when_the_broker_is_down(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    jid = agent.job_id_for(sha)
    handback(tmp_path, jid, {"job_id": jid, "outcome": "done"})
    listed(monkeypatch, transfer.TransferError("down"))
    assert agent.main(["list", "--json"], env) == 0
    row = json.loads(capsys.readouterr().out)[0]
    assert row["handback"] == "unverified" and row["outcome"] == "done"


# --- ADR 0129: needs_decision, progress, watch ---

DECISION_DOC = {
    "outcome": "needs_decision", "reason": None, "worker": "laptop",
    "decision": {"question": "Use cheap or exact?", "options": ["cheap", "exact"], "recommendation": "exact",
                 "context": "exact costs two hours"},
}  # fmt: skip
PROGRESS = {
    "schema": "agent-progress-v1", "elapsed_seconds": 750, "updated": "2026-12-20T10:00:00Z", "attempt": 1,
    "tool_calls": 12, "last_tool": "Edit", "todo": "wire the thing", "commits": 3, "changed": [],
}  # fmt: skip


def put_progress(tmp_path, jid, doc=None):
    (tmp_path / "in").mkdir(exist_ok=True)
    body = json.dumps({"job_id": jid, **(doc or PROGRESS)})
    (tmp_path / "in" / f"{jid}.progress.json").write_text(body, encoding="utf-8")


def test_wait_on_needs_decision_exits_5(tmp_path, env, monkeypatch, capsys):
    done_with(monkeypatch, handback(tmp_path, "agent-1", {"job_id": "agent-1", **DECISION_DOC}))
    assert agent.main(["wait", "agent-1"], env, sleep=lambda s: None) == agent.EXIT_DECISION == 5
    out = capsys.readouterr()
    assert json.loads(out.out)["outcome"] == "needs_decision"
    assert "needs a decision" in out.err and "cheap or exact" not in out.err


@pytest.mark.parametrize(
    "doc, code",
    [
        ({"outcome": "done"}, 0),
        ({"outcome": "failed", "reason": "bad_output"}, 4),
        (DECISION_DOC, 5),
    ],
)
def test_watch_exits_with_the_outcome_and_needs_no_broker_token(
    tmp_path, env, monkeypatch, capsys, doc, code
):
    monkeypatch.setattr(
        transfer, "job_states", lambda *a, **k: pytest.fail("watch must not ask the broker")
    )
    env = {k: v for k, v in env.items() if k != "FLEET_ADMIN_TOKEN"}
    put_progress(tmp_path, "agent-1")
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        handback(tmp_path, "agent-1", {"job_id": "agent-1", **doc})  # the hand-back arrives

    assert agent.main(["watch", "agent-1", "--interval", "7"], env, sleep=sleep) == code
    out = capsys.readouterr().out
    assert slept == [7]
    assert (
        "12m" in out and "Edit" in out and "3 commits" in out and "wire the thing" in out
    )  # the progress line
    assert f"outcome: {doc['outcome']}" in out
    if code == 5:
        assert "Use cheap or exact?" in out and "1. cheap" in out and "2. exact" in out
        assert "recommendation: exact" in out
    else:
        assert "Use cheap or exact?" not in out


@pytest.mark.parametrize(
    "extra, line",
    [
        ({"pr_state": "unknown", "pr": None}, "pr: unknown (gh could not say whether one exists)"),
        ({"pr_state": "found", "pr": {"number": 9, "url": ""}}, "pr: found (#9)"),
        ({"pr_state": "none", "pr": None}, None),
        ({"pr": {"number": 9, "url": ""}}, None),  # a normal job's hand-back has no pr_state
    ],
)
def test_watch_says_when_a_report_only_job_has_or_may_have_a_pr(tmp_path, env, capsys, extra, line):
    handback(
        tmp_path,
        "agent-1",
        {"job_id": "agent-1", "outcome": "failed", "reason": "timeout", **extra},
    )
    assert agent.main(["watch", "agent-1"], env) == 4  # ADR 0148
    out = capsys.readouterr().out
    assert [ln for ln in out.splitlines() if ln.startswith("pr:")] == ([line] if line else [])


def test_watch_without_progress_or_hand_back_says_so_and_keeps_waiting(tmp_path, env, capsys):
    steps = iter([lambda: None, lambda: handback(tmp_path, "agent-1", {"outcome": "done"})])
    assert agent.main(["watch", "agent-1"], env, sleep=lambda s: next(steps)()) == 0
    assert "no progress report yet" in capsys.readouterr().out


def test_watch_ignores_a_half_copied_hand_back(tmp_path, env):
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "agent-1.json").write_text('{"outcome": "do', encoding="utf-8")
    arrives = iter([lambda: handback(tmp_path, "agent-1", {"outcome": "done"})])
    assert agent.main(["watch", "agent-1"], env, sleep=lambda s: next(arrives)()) == 0


def test_watch_exits_1_on_an_outcome_it_does_not_know(tmp_path, env, capsys):
    handback(tmp_path, "agent-1", {"job_id": "agent-1", "outcome": "something_new"})
    assert agent.main(["watch", "agent-1"], env, sleep=lambda s: None) == 1
    assert "outcome: unknown" in capsys.readouterr().out
    handback(tmp_path, "agent-2", {"job_id": "agent-2"})  # no outcome at all
    assert agent.main(["watch", "agent-2"], env, sleep=lambda s: None) == 1


def test_watch_has_a_default_timeout_of_24_hours(env, capsys):
    ticks = {"now": 0.0}

    def sleep(seconds):
        ticks["now"] += seconds
        assert ticks["now"] <= 25 * 3600, "watch has no default timeout"  # fail, never hang

    # a job that died before the agent ran never gets a hand-back: watch must stop, with exit 3
    code = agent.main(
        ["watch", "agent-1", "--interval", "3600"], env, sleep=sleep, clock=lambda: ticks["now"]
    )
    assert code == 3 and ticks["now"] == 24 * 3600
    assert "wait" in capsys.readouterr().err  # points at `wait` for dead or cancelled jobs


def test_watch_gives_up_at_its_timeout(env):
    now = iter([0.0, 30.0, 61.0, 61.0])
    code = agent.main(
        ["watch", "agent-1", "--timeout", "1"], env, sleep=lambda s: None, clock=lambda: next(now)
    )
    assert code == 3


def test_watch_rejects_an_unsafe_job_id(env):
    assert agent.main(["watch", "../x"], env, sleep=lambda s: None) == 2


def test_list_shows_needs_decision_as_the_outcome(tmp_path, env, monkeypatch, capsys):
    done_job(tmp_path, monkeypatch, DECISION_DOC)
    assert agent.main(["list"], env) == 0
    out = capsys.readouterr().out
    assert "needs_decision" in out and "Use cheap" not in out  # the question is never in the table
    assert agent.main(["list", "--json"], env) == 0
    assert json.loads(capsys.readouterr().out)[0]["outcome"] == "needs_decision"


def test_list_shows_the_latest_progress_of_a_running_job(tmp_path, env, monkeypatch, capsys):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    jid = agent.job_id_for(sha)
    put_progress(tmp_path, jid)
    listed(monkeypatch, {jid: {"job_id": jid, "state": "leased", "attempts": 1}})
    assert agent.main(["list", "--json"], env) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["progress"] == {
        "elapsed_seconds": 750,
        "last_tool": "Edit",
        "todo": "wire the thing",
        "commits": 3,
    }
    assert agent.main(["list"], env) == 0
    line = capsys.readouterr().out.splitlines()[-1]
    assert "12m" in line and "Edit" in line and "wire the thing" in line and "3c" in line


def test_list_shows_no_progress_for_a_job_with_a_hand_back(tmp_path, env, monkeypatch, capsys):
    jid = done_job(tmp_path, monkeypatch, {"outcome": "done"})
    put_progress(tmp_path, jid)  # a stale last report
    assert agent.main(["list", "--json"], env) == 0
    assert json.loads(capsys.readouterr().out)[0]["progress"] is None


def test_list_progress_keeps_only_codes_numbers_and_one_clean_line(
    tmp_path, env, monkeypatch, capsys
):
    sha = put_brief(tmp_path, 1, 1_700_000_000)
    jid = agent.job_id_for(sha)
    put_progress(tmp_path, jid, {**PROGRESS, "last_tool": "not a tool name!", "commits": "many",
                                 "elapsed_seconds": -5, "todo": "line\x1b[31m one\ntwo", "changed": [{"file": MARK}]})  # fmt: skip
    listed(monkeypatch, {jid: {"job_id": jid, "state": "leased", "attempts": 1}})
    assert agent.main(["list", "--json"], env) == 0
    out = capsys.readouterr().out
    (row,) = json.loads(out)
    assert row["progress"] == {
        "elapsed_seconds": None,
        "last_tool": None,
        "todo": "line[31m onetwo",
        "commits": None,
    }
    assert MARK not in out and "\\u001b" not in out


def follow_up_pair(tmp_path):
    """An original job that stopped for a decision, answered by two follow-ups (the newer one wins)."""
    first = agent.job_id_for(put_brief(tmp_path, 1, 1_700_000_000))
    older = agent.job_id_for(put_brief(tmp_path, 2, 1_700_000_600, base=None, follow_up_of=first))
    newer = agent.job_id_for(put_brief(tmp_path, 3, 1_700_001_200, base=None, follow_up_of=first))
    handback(
        tmp_path,
        first,
        {"job_id": first, "outcome": "needs_decision", "decision": {"question": MARK}},
    )
    return first, older, newer


def test_list_links_a_job_to_its_newest_follow_up_and_back(tmp_path, env, monkeypatch, capsys):
    first, older, newer = follow_up_pair(tmp_path)
    assert agent.main(["list", "--offline", "--json"], env) == 0
    rows = {r["job_id"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows[first]["followed_by"] == newer and rows[first]["follow_up_of"] is None
    assert rows[newer]["follow_up_of"] == first and rows[older]["follow_up_of"] == first
    assert agent.main(["list", "--offline"], env) == 0
    out = capsys.readouterr().out
    assert f"-> {newer}" in out and f"<- {first}" in out and MARK not in out


def test_watch_moves_on_from_an_answered_decision_to_its_follow_up(tmp_path, env, capsys):
    first, _, newer = follow_up_pair(tmp_path)
    arrives = iter([lambda: handback(tmp_path, newer, {"job_id": newer, "outcome": "done"})])
    assert agent.main(["watch", first], env, sleep=lambda s: next(arrives)()) == 0
    out = capsys.readouterr().out
    assert f"watching its follow-up {newer}" in out and f"{newer}: outcome: done" in out
    assert MARK not in out  # the answered question is not printed again


@pytest.mark.parametrize("status, kept", [(409, False), (0, True)])
def test_a_refused_follow_up_leaves_no_brief_and_an_unconfirmed_one_keeps_it(
    tmp_path, env, monkeypatch, status, kept
):
    # list and watch follow a job's newest follow-up brief; a job the broker refused must not be one of them
    sha = handback(
        tmp_path, "agent-1", {"job_id": "agent-1", "profile": "metaphor", "model": "claude-opus"}
    )
    states(monkeypatch, {"job_id": "agent-1", "state": "done", "attempts": 1, "result_sha256": sha,
                         "done_by": "laptop"})  # fmt: skip
    monkeypatch.setattr(enqueue, "post_job_with_retries", lambda *a, **k: status)
    with pytest.raises(agent.Refused):
        agent._follow_up_job(env, "agent-1", "the answer")
    assert bool(list((tmp_path / "out").glob("*.json"))) is kept


def test_watch_does_not_loop_on_follow_ups_that_point_back(tmp_path, env):
    # a brief's name is its hash and holds the id it follows, so a real cycle cannot exist; planted files can
    x, y = "a" * 64, "b" * 64
    (tmp_path / "out").mkdir(exist_ok=True)
    for name, of in ((x, y), (y, x)):
        doc = {
            "schema": "agent-brief-v1",
            "profile": "metaphor",
            "follow_up_of": agent.job_id_for(of),
        }
        (tmp_path / "out" / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
        jid = agent.job_id_for(name)
        handback(
            tmp_path,
            jid,
            {"job_id": jid, "outcome": "needs_decision", "decision": {"question": "q"}},
        )
    assert (
        agent.main(["watch", agent.job_id_for(x)], env, sleep=lambda s: None) == agent.EXIT_DECISION
    )


def test_a_follow_up_of_that_is_not_a_job_id_is_ignored(tmp_path, env, capsys):
    put_brief(tmp_path, 1, 1_700_000_000, base=None, follow_up_of="see ../../etc and SECRETMARK")
    assert agent.main(["list", "--offline", "--json"], env) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["follow_up_of"] is None and row["followed_by"] is None


def test_watch_on_an_unanswered_decision_still_stops_there(tmp_path, env, capsys):
    first = agent.job_id_for(put_brief(tmp_path, 1, 1_700_000_000))
    handback(
        tmp_path,
        first,
        {"job_id": first, "outcome": "needs_decision", "decision": {"question": "q"}},
    )
    assert agent.main(["watch", first], env, sleep=lambda s: None) == agent.EXIT_DECISION


# --- ADR 0139: where a job's time went ---

TIMELINE = {
    "model_seconds": 600.0, "tool_seconds": 400.0,
    "by_kind": {"build": {"calls": 3, "seconds": 300.0}, "Read": {"calls": 40, "seconds": 20.0}},
    "slowest": [{"kind": "build", "seconds": 120.0}, {"kind": "check", "seconds": 90.5}],
    "overhead": {"to_first_claude_seconds": 12.0, "checks_seconds": 50.0},
}  # fmt: skip


def test_timeline_prints_model_against_tool_kinds_slowest_and_overhead(tmp_path, env, capsys):
    handback(tmp_path, "agent-1", {"outcome": "done", "timeline": TIMELINE})
    assert agent.main(["timeline", "agent-1"], env) == 0
    out = capsys.readouterr().out
    assert "model 600.0 s (60%)" in out and "tools 400.0 s (40%)" in out
    assert "can overlap" in out  # model and tool spans may overlap, so the shares are of their sum
    assert out.index("build") < out.index("Read")  # by_kind, biggest first
    assert "3 calls" in out and "300.0 s" in out
    assert "slowest" in out and "check" in out and "90.5 s" in out
    assert "to first claude 12.0 s" in out and "checks 50.0 s" in out


def test_timeline_says_so_when_the_hand_back_has_none(tmp_path, env, capsys):
    handback(tmp_path, "agent-1", {"outcome": "done", "timeline": None})
    handback(tmp_path, "agent-2", {"outcome": "done"})
    for jid in ("agent-1", "agent-2"):
        assert agent.main(["timeline", jid], env) == 0
        assert "no timeline" in capsys.readouterr().out


def test_timeline_without_a_hand_back_is_refused(tmp_path, env, capsys):
    assert agent.main(["timeline", "agent-9"], env) == 1
    assert "no hand-back" in capsys.readouterr().err
