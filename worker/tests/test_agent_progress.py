"""ADR 0129: a running agent job copies `<job id>.progress.json` to the desktop inbox: metadata only, and a failed
build or copy never touches the job."""

import json
import logging

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, git, make_repo, sha, write_profiles
from fakes import DeclaringBroker, FakeClock, FakeStore
from fleet_worker.agent import progress
from fleet_worker.agent.profile import load_profiles
from fleet_worker.agent.runner import make_agent
from fleet_worker.agent.tailnet import FolderTailnet, TailnetError, TailnetStore
from fleet_worker.loop import Worker
from fleet_worker.protocol import Job, Lease

SECRET = "SECRET-MARKER"


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "slow")
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "1.5")
    return tmp_path


def slow_runner(env, interval=0.2, **kw):
    repo, base = make_repo(env)
    profiles = load_profiles(write_profiles(env / "profiles.json", repo, env))
    return make_agent(profiles, pr_lookup=lambda wt, branch: {"number": 7, "url": "https://x.invalid/pull/7", "auto_merge": False},
                      worker_name="laptop", progress_interval=interval, **kw), base  # fmt: skip


def transcript(tmp_path, lines):
    folder = tmp_path / "cfg" / "projects" / "enc"
    folder.mkdir(parents=True)
    (folder / "sess-1.jsonl").write_text(
        "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8"
    )


def use(name, inp):
    return {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "name": name, "input": inp}]},
    }


def test_the_report_has_only_the_allowed_keys_and_never_a_tool_input(tmp_path):
    repo, base = make_repo(tmp_path)
    (repo / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "x", cwd=repo)
    (repo / "README.md").write_text("changed\n", encoding="utf-8")  # uncommitted
    transcript(tmp_path, [
        use("Bash", {"command": f"echo {SECRET}"}),
        use("TodoWrite", {"todos": [{"content": "old", "status": "completed"}, {"content": "T" * 300, "status": "in_progress"}]}),
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": SECRET}]}},
        use("Edit", {"new_string": SECRET}),
    ])  # fmt: skip
    raw = progress.build_progress(job_id="agent-1", attempt=2, elapsed=61.9, config_dir=tmp_path / "cfg",
                                  session="sess-1", cwd=repo, base=base)  # fmt: skip
    doc = json.loads(raw)
    assert set(doc) == progress.ALLOWED_KEYS and SECRET not in raw.decode()
    assert (doc["job_id"], doc["attempt"], doc["elapsed_seconds"]) == ("agent-1", 2, 61)
    assert (doc["tool_calls"], doc["last_tool"], doc["commits"]) == (3, "Edit", 1)
    assert doc["todo"] == "T" * 200
    assert sorted((c["file"], c["added"], c["removed"]) for c in doc["changed"]) == [
        ("README.md", 1, 1),
        ("a.txt", 2, 0),
    ]


def test_the_tool_name_and_todo_are_cleaned_of_control_and_bidi_characters(tmp_path):
    rlo, lri = (
        chr(0x202E),
        chr(0x2066),
    )  # bidi override and isolate: they can reorder what a terminal shows
    transcript(tmp_path, [
        use("TodoWrite", {"todos": [{"content": f"ev{rlo}il{lri} \x1b[0m\ntitle", "status": "in_progress"}]}),
        use(f"Ba\x1b[31md{rlo}tool", {}),
    ])  # fmt: skip
    repo, base = make_repo(tmp_path)
    doc = json.loads(progress.build_progress(job_id="a", attempt=1, elapsed=0, config_dir=tmp_path / "cfg",
                                             session="sess-1", cwd=repo, base=base))  # fmt: skip
    assert doc["last_tool"] == "Ba31mdtool"  # only [A-Za-z0-9_:.-] survives
    assert doc["todo"] == "evil [0mtitle"


def test_the_progress_git_calls_never_take_the_index_lock(tmp_path, monkeypatch):
    repo, base = make_repo(tmp_path)
    seen = []
    real = progress.subprocess.run

    def spy(argv, **kw):
        seen.append((argv, kw.get("env") or {}))
        return real(argv, **kw)

    monkeypatch.setattr(progress.subprocess, "run", spy)
    progress.git_facts(repo, base)
    assert seen and all(env.get("GIT_OPTIONAL_LOCKS") == "0" for _, env in seen)
    assert not any("diff" in a for a, _ in seen)  # `git diff` refreshes (writes) the index
    assert any("diff-index" in a for a, _ in seen)


def test_changed_files_are_capped_at_fifty(tmp_path):
    repo, base = make_repo(tmp_path)
    for i in range(60):
        (repo / f"f{i}.txt").write_text("x\n", encoding="utf-8")
    git("add", "-A", cwd=repo)
    commits, changed = progress.git_facts(repo, base)
    assert len(changed) == 50 and commits == 0


def test_a_missing_transcript_gives_empty_counts_and_does_not_raise(tmp_path):
    repo, base = make_repo(tmp_path)
    doc = json.loads(progress.build_progress(job_id="a", attempt=1, elapsed=0, config_dir=tmp_path / "nowhere",
                                             session="s", cwd=repo, base=base))  # fmt: skip
    assert (doc["tool_calls"], doc["last_tool"], doc["todo"]) == (0, None, None)


def test_a_running_job_sends_reports_with_no_brief_text_or_tool_input(env, monkeypatch):
    runner, base = slow_runner(env)
    sent = []
    raw = brief_bytes(base, text="BRIEF-TEXT-NOT-FOR-REPORTS")
    hb = json.loads(runner(Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1"), lambda: None,
                           fetch_input=lambda dest: dest.write_bytes(raw), send_progress=sent.append))  # fmt: skip
    assert hb["outcome"] in ("done", "failed")
    assert sent, "no progress report went out while claude ran"
    docs = [json.loads(b) for b in sent]
    assert all(set(d) == progress.ALLOWED_KEYS for d in docs)
    last = docs[-1]
    assert (last["tool_calls"], last["last_tool"], last["todo"], last["attempt"]) == (
        3,
        "Edit",
        "wire the thing",
        1,
    )
    assert last["elapsed_seconds"] >= 0
    everything = b"".join(sent).decode()
    assert SECRET not in everything and "BRIEF-TEXT-NOT-FOR-REPORTS" not in everything


def test_a_failing_report_warns_once_and_the_job_is_unaffected(env, caplog):
    runner, base = slow_runner(env, interval=0.1)
    attempts = []

    def broken(data):
        attempts.append(1)
        raise TailnetError("scp exit 255 to secret-host")

    with caplog.at_level(logging.WARNING):
        hb = run_with(runner, base, broken)
    assert len(attempts) >= 2  # it kept trying, and the job still finished
    assert hb["outcome"] == "done"
    warns = [r for r in caplog.records if "progress report failed" in r.getMessage()]
    assert len(warns) == 1 and "secret-host" not in warns[0].getMessage()


def test_a_failing_build_is_skipped_too(tmp_path, caplog):
    sent = []

    def build():
        raise RuntimeError("boom")

    with (
        caplog.at_level(logging.WARNING),
        progress.reporting(build, sent.append, 3600, "agent-1") as tick,
    ):
        tick()
        tick()
    assert (
        sent == []
        and len([r for r in caplog.records if "progress report failed" in r.getMessage()]) == 1
    )


def test_no_sender_means_no_reports_and_no_error(env):
    runner, base = slow_runner(env)
    assert run_with(runner, base, None)["outcome"] == "done"


def run_with(runner, base, send):
    raw = brief_bytes(base)
    return json.loads(runner(Job("agent-0123", sha(raw), "claude-sonnet", "agent-v1"), lambda: None,
                             fetch_input=lambda dest: dest.write_bytes(raw), send_progress=send))  # fmt: skip


def loop_worker(env, runner, base, tailnet):
    raw = brief_bytes(base)
    (env / "out").mkdir(exist_ok=True)
    (env / "out" / f"{sha(raw)}.json").write_bytes(raw)
    clock = FakeClock()
    lease = Lease(
        Job("agent-0123", sha(raw), "claude-sonnet", "agent-v2"),
        "tok",
        600,
        clock(),
        transport="tailnet",
    )
    return Worker(DeclaringBroker([lease], clock), FakeStore(), runner, clock=clock,
                  tailnet_store=lambda l: TailnetStore(l, tailnet))  # fmt: skip


def test_through_the_loop_the_report_lands_in_the_inbox_beside_the_hand_back(env):
    runner, base = slow_runner(env)
    tailnet = FolderTailnet(env / "out", env / "in")
    assert loop_worker(env, runner, base, tailnet).run_once() == "ran"
    report = json.loads((env / "in" / "agent-0123.progress.json").read_text(encoding="utf-8"))
    assert report["job_id"] == "agent-0123" and set(report) == progress.ALLOWED_KEYS
    assert (
        json.loads((env / "in" / "agent-0123.json").read_text(encoding="utf-8"))["outcome"]
        == "done"
    )


def test_through_the_loop_a_failed_report_copy_leaves_the_hand_back_alone(env):
    runner, base = slow_runner(env)
    inner = FolderTailnet(env / "out", env / "in")

    class NoProgress:
        def fetch(self, name, dest):
            inner.fetch(name, dest)

        def send(self, src, name):
            if name.endswith(".progress.json"):
                raise TailnetError("scp exit 255")
            inner.send(src, name)

    assert loop_worker(env, runner, base, NoProgress()).run_once() == "ran"
    assert not (env / "in" / "agent-0123.progress.json").exists()
    assert (
        json.loads((env / "in" / "agent-0123.json").read_text(encoding="utf-8"))["outcome"]
        == "done"
    )


def test_the_transcript_is_found_whatever_the_folder_is_called(tmp_path):
    transcript(tmp_path, [use("Bash", {})])
    assert progress.find_transcript(tmp_path / "cfg", "sess-1").name == "sess-1.jsonl"
    assert progress.find_transcript(tmp_path / "cfg", "other") is None
