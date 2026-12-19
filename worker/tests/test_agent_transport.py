"""ADR 0117: an agent job's brief and hand-back move over the tailnet (scp), checked by hash; the broker gets the
hand-back's hash and size at /complete."""

import hashlib
import json
import subprocess

import httpx
import pytest
from fakes import DeclaringBroker, FakeBroker, FakeClock, FakeStore, declares
from fleet_worker.agent.tailnet import (
    FolderTailnet,
    ScpTailnet,
    TailnetError,
    TailnetStore,
    scp_tailnet_from_env,
)
from fleet_worker.backoff import Backoff
from fleet_worker.http_broker import HttpBroker
from fleet_worker.loop import JobFailed, TransientError, Worker
from fleet_worker.multi import MultiRunner
from fleet_worker.protocol import Job, Lease

BRIEF = b'{"schema": "agent-brief-v1"}'
SHA = hashlib.sha256(BRIEF).hexdigest()
OUTBOX = "AppData/Local/fleet/agent/outbox"
INBOX = "AppData/Local/fleet/agent/inbox"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tailnet_lease(clock, job_id="agent-1", input_sha=SHA) -> Lease:
    return Lease(
        Job(job_id, input_sha, "claude-sonnet", "agent-v1"),
        "tok",
        600,
        clock(),
        transport="tailnet",
    )


def folders(tmp_path) -> FolderTailnet:
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / f"{SHA}.json").write_bytes(BRIEF)
    return FolderTailnet(tmp_path / "out", tmp_path / "in")


# --- scp ---


def test_scp_tailnet_copies_from_the_outbox_and_to_the_inbox(tmp_path):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    t = ScpTailnet("desktop", OUTBOX, INBOX, run=run)
    t.fetch(f"{SHA}.json", tmp_path / "b.json")
    t.send(tmp_path / "h.json", "agent-1.json")
    opts = ["scp", "-q", "-B", "-o", "ConnectTimeout=15"]
    assert calls == [
        [*opts, f"desktop:{OUTBOX}/{SHA}.json", str(tmp_path / "b.json")],
        [*opts, str(tmp_path / "h.json"), f"desktop:{INBOX}/agent-1.json"],
    ]


def test_a_failed_scp_is_a_tailnet_error(tmp_path):
    t = ScpTailnet(
        "desktop",
        OUTBOX,
        INBOX,
        run=lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "x"),
    )
    with pytest.raises(TailnetError, match="scp exit 1"):
        t.fetch("a.json", tmp_path / "a.json")


def test_the_tailnet_comes_from_the_environment_with_default_folders():
    t = scp_tailnet_from_env({"FLEET_AGENT_SUBMITTER": "desktop"})
    assert (t.host, t.outbox, t.inbox) == ("desktop", OUTBOX, INBOX)


@pytest.mark.parametrize("host", ["", "-oProxyCommand=x", "a b", "desk:top"])
def test_a_submitter_that_could_be_an_scp_option_is_refused(host):
    with pytest.raises(SystemExit, match="FLEET_AGENT_SUBMITTER"):
        scp_tailnet_from_env({"FLEET_AGENT_SUBMITTER": host})


# --- the store ---


def test_the_store_fetches_the_brief_and_checks_its_hash(tmp_path):
    store = TailnetStore(tailnet_lease(FakeClock()), folders(tmp_path))
    store.fetch_input_to(tmp_path / "got.json")
    assert (tmp_path / "got.json").read_bytes() == BRIEF


def test_a_brief_that_does_not_match_its_hash_is_refused_for_good(tmp_path):
    store = TailnetStore(tailnet_lease(FakeClock(), input_sha="0" * 64), folders(tmp_path))
    (tmp_path / "out" / f"{'0' * 64}.json").write_bytes(b"something else")
    with pytest.raises(JobFailed) as e:
        store.fetch_input_to(tmp_path / "got.json")
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


def test_an_unreachable_submitter_fails_retryable(tmp_path):
    class Down:
        def fetch(self, name, dest):
            raise TailnetError("scp exit 255")

    with pytest.raises(JobFailed) as e:
        TailnetStore(tailnet_lease(FakeClock()), Down()).fetch_input_to(tmp_path / "got.json")
    assert (e.value.reason, e.value.retryable) == ("bad_input", True)


@pytest.mark.parametrize("job_id", ["../x", "a/b", "a:b", "a b"])
def test_an_unsafe_job_id_is_refused_before_any_copy(tmp_path, job_id):
    with pytest.raises(JobFailed) as e:
        TailnetStore(tailnet_lease(FakeClock(), job_id=job_id), folders(tmp_path)).fetch_input_to(
            tmp_path / "g"
        )
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert not (tmp_path / "g").exists()


def test_put_copies_the_hand_back_to_the_inbox_and_declares_it(tmp_path):
    store = TailnetStore(tailnet_lease(FakeClock()), folders(tmp_path))
    assert store.exists("k") is False and store.declared is None
    store.put("k", b"hand-back")
    assert (tmp_path / "in" / "agent-1.json").read_bytes() == b"hand-back"
    assert store.declared == (sha(b"hand-back"), 9)


def test_a_failed_hand_back_copy_is_transient(tmp_path):
    class Down:
        def send(self, src, name):
            raise TailnetError("scp exit 255")

    with pytest.raises(TransientError):
        TailnetStore(tailnet_lease(FakeClock()), Down()).put("k", b"x")


# --- the loop ---


def test_a_tailnet_job_runs_through_the_loop_and_completes_with_the_declared_hash(tmp_path):
    clock = FakeClock()
    lease = tailnet_lease(clock)
    broker = DeclaringBroker([lease], clock)

    def runner(job, keepalive, /, fetch_input=None):
        dest = tmp_path / "got.json"
        fetch_input(dest)
        return b"hand-back for " + dest.read_bytes()

    runner.wants_input = True
    declares(runner, "agent-v1", models=("claude-sonnet",))
    tailnet = folders(tmp_path)
    w = Worker(
        broker, FakeStore(), runner, clock=clock, tailnet_store=lambda l: TailnetStore(l, tailnet)
    )
    assert w.run_once() == "ran"
    out = (tmp_path / "in" / "agent-1.json").read_bytes()
    assert out == b"hand-back for " + BRIEF
    assert broker.declared_completions == [(lease, lease.job.result_key, (sha(out), len(out)))]


def test_a_tailnet_lease_without_a_tailnet_store_stops_the_worker():
    clock = FakeClock()
    runner = declares(lambda job, keepalive: b"x", "agent-v1", models=("claude-sonnet",))
    w = Worker(DeclaringBroker([tailnet_lease(clock)], clock), FakeStore(), runner, clock=clock)
    with pytest.raises(RuntimeError, match="tailnet"):
        w.run_once()


def test_a_failure_with_a_pause_waits_at_least_that_long():
    clock = FakeClock()
    broker = FakeBroker(
        [Lease(Job("j", "a" * 64, "m", "v1"), "t", 60, clock())], FakeStore(), clock
    )

    def runner(job, keepalive, /):
        raise JobFailed("model_error", "usage limit", retryable=True, pause_seconds=3600)

    declares(runner, "v1", models=("m",))
    slept, polls = [], iter([False, True])
    Worker(broker, FakeStore(), runner, clock=clock).run(
        should_stop=lambda: next(polls), sleep=slept.append, backoff=Backoff(rng=lambda: 0.5)
    )
    assert slept == [3600]
    assert broker.failed[0][1:] == ("model_error", "usage limit", True)


# --- HTTP and MultiRunner ---

LEASE_BODY = {
    "job_id": "agent-1", "input_sha256": SHA, "model": "claude-sonnet", "prompt_version": "agent-v1",
    "lease_token": "t", "ttl_seconds": 60, "attempts": 1,
}  # fmt: skip


def http(handler, holds=()):
    client = httpx.Client(base_url="http://broker", transport=httpx.MockTransport(handler))
    return HttpBroker(
        client, {"agent-v1"}, {"claude-sonnet"}, clock=FakeClock(), allow_http=True, holds=holds
    )


def test_lease_sends_holds_and_reads_the_transport():
    seen = []

    def handler(r):
        seen.append(json.loads(r.content))
        return httpx.Response(200, json=LEASE_BODY | {"transport": "tailnet"})

    lease = http(handler, holds={"profile:metaphor", "ghidra"}).lease()
    assert seen == [
        {
            "capabilities": ["agent-v1"],
            "models": ["claude-sonnet"],
            "holds": ["ghidra", "profile:metaphor"],
        }
    ]
    assert lease.transport == "tailnet" and lease.input_url is None


def test_complete_with_a_declared_result_sends_its_hash_and_size():
    seen = []

    def handler(r):
        seen.append(json.loads(r.content))
        return httpx.Response(204)

    b = http(handler)
    lease = tailnet_lease(FakeClock())
    b.complete(lease, "k" * 64, declared=("s" * 64, 12))
    b.complete(lease, "k" * 64)
    assert seen == [
        {
            "job_id": "agent-1",
            "lease_token": "tok",
            "result_key": "k" * 64,
            "sha256": "s" * 64,
            "size": 12,
        },
        {"job_id": "agent-1", "lease_token": "tok", "result_key": "k" * 64},
    ]


def test_a_multirunner_holds_what_its_runners_hold():
    a = declares(lambda job, keepalive: b"", "v1")
    b = declares(lambda job, keepalive: b"", "agent-v1")
    b.holds = frozenset({"profile:metaphor"})
    assert MultiRunner([a, b]).holds == frozenset({"profile:metaphor"})


# --- fix round 1 ---


def test_scp_runs_through_the_tree_killing_runner_by_default():
    from fleet_worker.proc import run_tree

    assert ScpTailnet("desktop", OUTBOX, INBOX).run is run_tree


def test_a_timeout_kills_the_whole_process_tree(tmp_path):
    import os
    import sys
    import time

    from fleet_worker.proc import run_tree

    pidfile = tmp_path / "child.pid"
    script = tmp_path / "parent.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(c.pid))\n"
        "time.sleep(60)\n"
    )
    # 10 s: the parent must start Python twice and write the pid before the kill, even on a loaded machine
    with pytest.raises(subprocess.TimeoutExpired):
        run_tree([sys.executable, str(script)], timeout=10)
    pid = None
    for _ in range(50):  # bounded: the pid is written well before the timeout
        try:
            pid = int(pidfile.read_text())
            break
        except (OSError, ValueError):
            time.sleep(0.1)
    assert pid is not None, "the parent never wrote the grandchild's pid"

    def alive() -> bool:
        if os.name == "nt":
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                check=False,
                capture_output=True,
                text=True,
            ).stdout
            return str(pid) in out
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    try:
        for _ in range(50):
            if not alive():
                break
            time.sleep(0.1)
        assert not alive()
    finally:
        if alive():  # cleanup only: a failing run must not leave the grandchild behind
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(pid)], check=False, capture_output=True
                )
            else:
                os.kill(pid, 9)


@pytest.mark.parametrize("sha_", ["../x", "A" * 64, "a" * 63, ""])
def test_a_malformed_input_hash_never_reaches_scp(tmp_path, sha_):
    calls = []

    class Spy:
        def fetch(self, name, dest):
            calls.append(name)

    with pytest.raises(JobFailed) as e:
        TailnetStore(tailnet_lease(FakeClock(), input_sha=sha_), Spy()).fetch_input_to(
            tmp_path / "g"
        )
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)
    assert calls == []


def test_a_failed_fetch_leaves_no_partial_brief(tmp_path):
    class Half:
        def fetch(self, name, dest):
            dest.write_bytes(b"par")
            raise TailnetError("scp exit 255")

    dest = tmp_path / "got.json"
    with pytest.raises(JobFailed):
        TailnetStore(tailnet_lease(FakeClock()), Half()).fetch_input_to(dest)
    assert not dest.exists()
