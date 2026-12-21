"""ADR 0130: what several agent jobs on one worker share stays safe: the registry file, worktree creation, a Local
build, the after-job clean-up, the process list that Ctrl+C kills; and the worker's flags that size the pool."""

import os
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from agent_fixtures import GIT_ENV, brief_bytes, make_repo, write_profiles
from fleet_worker import cli
from fleet_worker.agent import builds, proc, worktree
from fleet_worker.agent.admission import Admission
from fleet_worker.agent.profile import Build, ProfileSource, load_profiles
from fleet_worker.agent.runner import make_agent
from fleet_worker.loop import Worker
from fleet_worker.protocol import Job
from fleet_worker.render import runner as render_runner
from test_agent_after_job import OK, Spy
from test_agent_runner import PR, env  # noqa: F401 - env is a fixture
from test_agent_runner import run as run_job


def in_threads(n, fn):
    errors = []

    def wrap(i):
        try:
            fn(i)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=wrap, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert errors == []


def test_registry_writes_from_several_jobs_are_not_lost(tmp_path):
    reg = worktree.Registry(tmp_path / "registry.json")
    in_threads(8, lambda i: [reg.add(f"job-{i}-{n}", path="p", session_id="s") for n in range(25)])
    assert len(reg.items()) == 200


def test_registry_updates_from_several_jobs_are_not_lost(tmp_path):
    reg = worktree.Registry(tmp_path / "registry.json")
    attempts = {f"job-{i}": reg.add(f"job-{i}", path="p") for i in range(8)}

    def work(i):
        for n in range(20):
            reg.update(f"job-{i}", attempts[f"job-{i}"], step=n)

    in_threads(8, work)
    assert [a["step"] for _, a in reg.items()] == [19] * 8


def test_several_worktrees_are_made_at_once(tmp_path, monkeypatch):
    for k, v in GIT_ENV.items():
        monkeypatch.setenv(k, v)
    repo, base = make_repo(tmp_path)
    made = []
    in_threads(
        5,
        lambda i: made.append(
            worktree.add(
                repo, tmp_path / "wt", f"agent-{i}", base, "hooks"
            )  # hooks: git config too
        ),
    )
    assert sorted(b for _, b in made) == [f"agent/agent-{i}" for i in range(5)]
    assert all(p.is_dir() for p, _ in made)


class Overlap:
    """Counts how many threads are inside a patched call at once."""

    def __init__(self):
        self.now = self.most = 0
        self._lock = threading.Lock()

    def enter(self):
        with self._lock:
            self.now += 1
            self.most = max(self.most, self.now)
        time.sleep(0.03)
        with self._lock:
            self.now -= 1


def test_worktree_creation_and_the_origin_fetch_never_overlap(tmp_path, monkeypatch):
    """_ADD_LOCK: `git worktree add`, its config writes and `fetch` rewrite shared refs and config files."""
    seen = Overlap()

    def fake_git(*args):
        seen.enter()
        out = "d" * 40 if "origin/main^{commit}" in args else ""
        # a branch does not exist yet (rev-parse --verify refs/heads/...), everything else succeeds
        code = 1 if args[2:4] == ("rev-parse", "--verify") and "refs/heads" in args[-1] else 0
        return subprocess.CompletedProcess(args, code, stdout=out, stderr="")

    monkeypatch.setattr(worktree, "_git", fake_git)

    def add(i):
        worktree.add(tmp_path / "repo", tmp_path / "wt", f"agent-{i}", "c" * 40, "hooks")

    in_threads(5, lambda i: add(i) if i < 3 else worktree.fetch_origin_main(tmp_path / "repo"))
    assert seen.most == 1


def test_profile_reloads_from_several_jobs_never_overlap(tmp_path):
    """ProfileSource's lock: one reload at a time."""
    path = write_profiles(tmp_path / "p.json", tmp_path / "repo", tmp_path)
    src = ProfileSource(path)
    seen, counter = Overlap(), [0]

    class Slow:
        name = "p.json"

        def stat(self):
            counter[0] += 1  # every look finds a new version
            return SimpleNamespace(st_mtime_ns=counter[0], st_size=counter[0])

        def read_bytes(self):
            seen.enter()
            return path.read_bytes()

    src.path = Slow()
    in_threads(4, lambda i: src.current())
    assert seen.most == 1


def test_two_jobs_needing_the_same_local_build_build_it_once(tmp_path):
    repo, base = make_repo(tmp_path)
    log = tmp_path / "runs.txt"
    code = (
        f"import pathlib, time; p = pathlib.Path({str(log)!r}); time.sleep(0.5); "
        "p.write_text(p.read_text() + 'x' if p.exists() else 'x')"
    )
    build = Build(
        "b", tmp_path / "bdir", repo_paths=("README.md",), command=(sys.executable, "-c", code)
    )
    in_threads(3, lambda i: builds.refresh(build, repo, base, dict(os.environ), 60))
    assert log.read_text() == "x"  # the second and third waited, then found the key already built


def test_ctrl_c_stops_every_running_job(tmp_path):
    """The second Ctrl+C (cli.Stopper) kills every live process: with two agent jobs running, both."""
    sleeper = [sys.executable, "-c", "import time; time.sleep(120)"]
    ended = []

    def run(i):
        proc.run_command(sleeper, "", tmp_path, dict(os.environ), 120)
        ended.append(i)

    ts = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(2)]
    for t in ts:
        t.start()
    deadline = time.monotonic() + 30
    while len(render_runner._LIVE) < 2:
        assert time.monotonic() < deadline, "the two processes did not start"
        time.sleep(0.05)
    started = time.monotonic()
    render_runner.kill_live()  # what Stopper's second Ctrl+C does
    for t in ts:
        t.join(30)
    assert sorted(ended) == [0, 1] and time.monotonic() - started < 30
    assert len(render_runner._LIVE) == 0


def test_the_clean_up_is_skipped_while_another_job_is_leased_even_before_it_starts(
    env,  # noqa: F811
    monkeypatch,
):
    """Between a lease and the runner's first line the other job is not yet in `running`: the admission knows it."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    repo, base = make_repo(env)
    profiles = load_profiles(write_profiles(env / "profiles.json", repo, env, after_job=[OK]))
    adm = Admission(lambda: profiles, free=lambda: 10**6, costs={}, machine="m")
    runner = make_agent(
        profiles, pr_lookup=lambda wt, branch: PR, worker_name="laptop", admission=adm
    )
    spy = Spy(monkeypatch)
    first, second = "agent-0001", "agent-0002"
    adm.begin(first)
    adm.begin(second)  # leased, its thread not yet in the runner
    run_job(runner, brief_bytes(base), first)
    runner.after_delivery(Job(first, "a" * 64, "claude-sonnet", "agent-v2"))
    assert spy.after(OK) == []  # skipped: the second is leased
    adm.end(first)
    run_job(runner, brief_bytes(base), second)
    runner.after_delivery(Job(second, "b" * 64, "claude-sonnet", "agent-v2"))
    assert len(spy.after(OK)) == 1  # nobody else is leased now: it runs its own


class SpyAdmission(Admission):
    """Records what the runner tells the admission, in order."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.events: list[str] = []

    def set_peak(self, job_id, peak_mb):
        self.events.append("set_peak")
        super().set_peak(job_id, peak_mb)

    def reached(self, job_id):
        self.events.append("reached")
        super().reached(job_id)

    def unreach(self, job_id):
        self.events.append("unreach")
        super().unreach(job_id)


@pytest.mark.parametrize(
    ("mode", "events"),
    [
        ("ok", ["set_peak", "reached"]),  # the checks ran once: the peak is behind it
        (
            "stamp-on-resume",
            ["set_peak", "reached", "unreach", "reached"],
        ),  # M2: held again for the re-run
    ],
)
def test_the_runner_tells_the_admission_about_the_peak_and_the_checks(
    env,  # noqa: F811
    monkeypatch,
    mode,
    events,
):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    repo, base = make_repo(env)
    profiles = load_profiles(write_profiles(env / "profiles.json", repo, env, peak_step="heavy"))
    adm = SpyAdmission(
        lambda: profiles,
        free=lambda: 10**6,
        costs={"steps": {"heavy": {"cost_mb": 3000}}},
        machine="m",
    )
    runner = make_agent(
        profiles, pr_lookup=lambda wt, branch: PR, worker_name="laptop", admission=adm
    )
    adm.begin("agent-0001")
    assert adm.unreached_mb() == 3250
    run_job(runner, brief_bytes(base), "agent-0001")
    assert adm.events == events
    assert adm.unreached_mb() == 0  # and it ends reached


# ---- the flags and the wiring ----

ENV = {
    "FLEET_BROKER_URL": "http://127.0.0.1:8000",
    "FLEET_WORKER_TOKEN": "t" * 40,
    "FLEET_RUNNER": "agent",
}


def test_max_agent_jobs_defaults_to_three_and_takes_a_flag_or_a_variable():
    assert cli.Config(ENV).max_agent_jobs == 3
    assert cli.Config(ENV, ["--max-agent-jobs", "2"]).max_agent_jobs == 2
    assert cli.Config(ENV | {"FLEET_MAX_AGENT_JOBS": "5"}).max_agent_jobs == 5
    assert (
        cli.Config(ENV | {"FLEET_MAX_AGENT_JOBS": "5"}, ["--max-agent-jobs", "1"]).max_agent_jobs
        == 1
    )


def test_max_agent_jobs_has_an_upper_limit_of_eight():
    assert cli.Config(ENV, ["--max-agent-jobs", "8"]).max_agent_jobs == 8
    with pytest.raises(SystemExit, match="at most 8"):
        cli.Config(ENV, ["--max-agent-jobs", "9"])
    with pytest.raises(SystemExit, match="at most 8"):
        cli.Config(ENV | {"FLEET_MAX_AGENT_JOBS": "20"})


@pytest.mark.parametrize("bad", ["0", "-1", "two", "1.5"])
def test_a_bad_max_agent_jobs_stops_the_worker(bad):
    with pytest.raises(SystemExit, match="max-agent-jobs"):
        cli.Config(ENV, ["--max-agent-jobs", bad])


def test_the_agent_runner_is_built_with_an_admission_from_the_flags_and_the_environment(tmp_path):
    repo, _ = make_repo(tmp_path)
    profiles = write_profiles(tmp_path / "p.json", repo, tmp_path, peak_step="heavy")
    costs = tmp_path / "costs.json"
    costs.write_text(
        '{"steps": {"heavy": {"cost_mb": 2000}}, "machines": {"box": {"heavy": 3000}}}'
    )
    environ = ENV | {"FLEET_AGENT_PROFILES": str(profiles), "FLEET_GATE_RESERVE_GB": "2",
                     "FLEET_STEP_COSTS": str(costs), "FLEET_MACHINE": "BOX"}  # fmt: skip
    runner = cli.build_runner(cli.Config(environ, ["--max-agent-jobs", "2"]))
    adm = runner.admission
    assert (adm.max_jobs, adm.reserve_mb, adm.machine) == (2, 2048, "box")
    assert adm.next_peak_mb() == 3000 + 250  # the box's own number, plus the agent tree


def test_a_worker_for_the_agent_runner_runs_the_pool(tmp_path):
    repo, _ = make_repo(tmp_path)
    profiles = write_profiles(tmp_path / "p.json", repo, tmp_path)
    environ = ENV | {"FLEET_AGENT_PROFILES": str(profiles), "FLEET_AGENT_SUBMITTER": "desktop",
                     "FLEET_RESULTS_DIR": str(tmp_path / "results")}  # fmt: skip
    worker, clients = cli.build(cli.Config(environ))
    with clients:
        assert isinstance(worker, Worker) and worker.runner.admission is not None
