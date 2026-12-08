"""One worker, several job kinds (ADR 0094): FLEET_RUNNER takes a comma list, the worker declares the union, and
each leased job goes to the runner of its prompt version. A runner that cannot set up is dropped with one line."""

import logging

import pytest
from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker import cli
from fleet_worker.cli import Config, build, build_runner, echo
from fleet_worker.loop import Worker
from fleet_worker.multi import MultiRunner
from fleet_worker.protocol import Job, Lease
from fleet_worker.render.blender import RenderUnavailable

TOKEN = "test-worker-token-0123456789abcdefghij"  # a test value, not a secret
ENV = {"FLEET_BROKER_URL": "http://127.0.0.1:8000", "FLEET_WORKER_TOKEN": TOKEN}


def plain(version, model):
    def runner(job, keepalive):
        runner.calls.append(job.job_id)
        return b"plain"

    runner.calls = []
    return declares(runner, version, models=(model,))


def file_wanting(version, model):
    def runner(job, keepalive, fetch_input=None):
        runner.calls.append((job.job_id, fetch_input))
        return b"file"

    runner.calls, runner.wants_input = [], True
    return declares(runner, version, models=(model,))


class CheckingStore(FakeStore):
    """A store with both input paths, to see which one the loop takes for each job."""

    def __init__(self):
        super().__init__()
        self.checked = 0

    def fetch_inputs(self):
        self.checked += 1

    def fetch_input_to(self, dest):
        pass

    def fetch_context(self):
        return b"ctx"


def test_the_union_of_kinds_and_models_is_declared():
    m = MultiRunner([plain("echo-v1", "echo"), file_wanting("blender-v1", "blender-9")])
    assert m.prompt_versions == {"echo-v1", "blender-v1"}
    assert m.models == {"echo", "blender-9"}


def test_two_runners_for_one_kind_are_refused():
    with pytest.raises(ValueError, match="echo-v1"):
        MultiRunner([plain("echo-v1", "a"), plain("echo-v1", "b")])


def test_each_leased_job_goes_to_its_runner_with_that_runners_input_path():
    a, b = plain("echo-v1", "echo"), file_wanting("blender-v1", "blender-9")
    clock, store = FakeClock(), CheckingStore()
    jobs = [Job("e1", "a" * 64, "echo", "echo-v1"), Job("r1", "b" * 64, "blender-9", "blender-v1")]
    broker = FakeBroker([Lease(j, "t", 60, clock()) for j in jobs], store, clock)
    worker = Worker(broker, store, MultiRunner([a, b]), clock)
    assert (worker.run_once(), worker.run_once()) == ("ran", "ran")
    assert a.calls == ["e1"]
    assert [(j, f is not None) for j, f in b.calls] == [("r1", True)]
    assert store.checked == 1  # only the echo job went through fetch_inputs


def test_through_a_multi_runner_render_gets_fetch_context_and_pass1_does_not():
    """The seam render depends on (T5): Worker._target reads the routed runner's own wants_context."""
    pass1 = file_wanting(
        "pass1-v2", "qwen"
    )  # pass 1's signature: an extra keyword would be a TypeError

    def render(job, keepalive, fetch_input=None, fetch_context=None):
        render.calls.append((job.job_id, fetch_input is not None, fetch_context()))
        return b"zip"

    render.calls, render.wants_input, render.wants_context = [], True, True
    declares(render, "blender-v1", models=("blender-9",))
    clock, store = FakeClock(), CheckingStore()
    jobs = [Job("p1", "a" * 64, "qwen", "pass1-v2"), Job("r1", "b" * 64, "blender-9", "blender-v1")]
    broker = FakeBroker([Lease(j, "t", 60, clock()) for j in jobs], store, clock)
    worker = Worker(broker, store, MultiRunner([pass1, render]), clock)
    assert (worker.run_once(), worker.run_once()) == ("ran", "ran")
    assert [j for j, _ in pass1.calls] == ["p1"]
    assert render.calls == [("r1", True, b"ctx")]


def test_a_comma_list_names_several_runners():
    assert Config(ENV | {"FLEET_RUNNER": "echo, render"}).runner_names == ["echo", "render"]
    assert Config(ENV).runner_names == ["echo"]


@pytest.mark.parametrize("raw", ["echo,", ",echo", "echo,,render", "echo,echo", "echo,nope"])
def test_a_malformed_list_is_refused(raw):
    with pytest.raises(SystemExit, match="FLEET_RUNNER"):
        Config(ENV | {"FLEET_RUNNER": raw})


def test_a_list_with_a_model_runner_needs_the_model_url():
    with pytest.raises(SystemExit, match="FLEET_MODEL_URL"):
        Config(ENV | {"FLEET_RUNNER": "echo,smoke"})


def broken(config):
    raise RenderUnavailable("fleet-worker: no pinned Blender build for darwin/arm64; render is off")


def test_a_runner_whose_setup_fails_is_dropped_with_one_log_line(monkeypatch, caplog):
    monkeypatch.setitem(cli.RUNNERS, "render", broken)
    with caplog.at_level(logging.WARNING, logger="fleet_worker"):
        runner = build_runner(Config(ENV | {"FLEET_RUNNER": "echo,render"}))
    assert runner is echo
    lines = [r.getMessage() for r in caplog.records if "is off:" in r.getMessage()]
    assert lines == [
        "runner render is off: fleet-worker: no pinned Blender build for darwin/arm64; render is off"
    ]


def test_when_every_runner_fails_the_worker_exits(monkeypatch):
    monkeypatch.setitem(cli.RUNNERS, "render", broken)
    monkeypatch.setitem(cli.RUNNERS, "echo", broken)
    with pytest.raises(SystemExit, match="no runner"):
        build_runner(Config(ENV | {"FLEET_RUNNER": "echo,render"}))


def test_a_single_runner_still_stops_with_its_own_message(monkeypatch):
    monkeypatch.setitem(cli.RUNNERS, "render", broken)
    with pytest.raises(RenderUnavailable, match="darwin"):
        build_runner(Config(ENV | {"FLEET_RUNNER": "render"}))


def test_the_worker_declares_the_union_to_the_broker(monkeypatch, tmp_path):
    monkeypatch.setitem(
        cli.RUNNERS, "render", lambda config: file_wanting("blender-v1", "blender-9")
    )
    env = ENV | {"FLEET_RUNNER": "echo,render", "FLEET_RESULTS_DIR": str(tmp_path)}
    worker, clients = build(Config(env))
    clients.close()
    assert worker.broker.capabilities == ["blender-v1", "echo-v1"]
    assert worker.broker.models == ["blender-9", "echo"]


def test_render_is_a_runner_built_from_the_pins(monkeypatch, tmp_path):
    from fleet_worker.render import blender

    seen = []
    monkeypatch.setattr(blender, "platform_key", lambda: "linux-x64")
    monkeypatch.setattr(
        blender, "ensure_blender", lambda env, version: seen.append((env, version)) or tmp_path
    )
    assert "render" in cli.RUNNERS and "render" not in cli.NEEDS_MODEL_SERVER
    runner = cli.RUNNERS["render"](
        Config(ENV | {"FLEET_RUNNER": "render", "FLEET_CACHE": str(tmp_path)})
    )
    assert runner.models == {blender.model_name(v) for v in blender.PINS}
    assert seen == [
        ({"FLEET_CACHE": str(tmp_path)}, "5.2.3")
    ]  # the default, provisioned at startup
