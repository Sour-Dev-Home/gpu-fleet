"""FLEET_RUNNER=auto (ADR 0095): every runner but the test ones, each dropped if it can't set up."""

import logging
import sys

import pytest
from fakes import declares
from fleet_worker import cli
from fleet_worker.cli import Config, build_runner, runner_names
from fleet_worker.render.blender import RenderUnavailable
from fleet_worker.smoke import ModelServerUnavailable

TOKEN = "test-worker-token-0123456789abcdefghij"  # a test value, not a secret
ENV = {"FLEET_BROKER_URL": "http://127.0.0.1:8000", "FLEET_WORKER_TOKEN": TOKEN}
AUTO = ENV | {"FLEET_RUNNER": "auto"}


def stub(version):
    return declares(lambda job, keepalive: b"", version, models=("m",))


def down(config):
    raise ModelServerUnavailable(
        "fleet-worker: model server at http://127.0.0.1:9 unreachable (ConnectError)"
    )


def no_blender(config):
    raise RenderUnavailable("fleet-worker: no pinned Blender build for darwin/arm64; render is off")


def test_auto_offers_every_runner_but_the_test_ones():
    assert runner_names("auto") == ["pass1", "render"]
    assert runner_names(" auto ") == ["pass1", "render"]
    assert Config(AUTO).runner_names == ["pass1", "render"]


def test_auto_follows_runners_added_later(monkeypatch):
    monkeypatch.setitem(cli.RUNNERS, "newkind", stub("new-v1"))
    assert runner_names("auto") == ["pass1", "render", "newkind"]


@pytest.mark.parametrize("raw", ["auto,render", "render,auto"])
def test_auto_stands_alone(raw):
    with pytest.raises(SystemExit, match="auto"):
        Config(ENV | {"FLEET_RUNNER": raw})


def test_auto_without_a_model_url_drops_pass1_and_keeps_render(monkeypatch, caplog):
    render = stub("blender-v1")
    monkeypatch.setitem(cli.RUNNERS, "render", lambda config: render)
    config = Config(AUTO)  # no FLEET_MODEL_URL: not an error under auto
    with caplog.at_level(logging.WARNING, logger="fleet_worker"):
        assert build_runner(config) is render
    lines = [r.getMessage() for r in caplog.records if "is off:" in r.getMessage()]
    assert lines == ["runner pass1 is off: fleet-worker: missing FLEET_MODEL_URL"]


def test_auto_with_an_unreachable_model_server_drops_pass1(monkeypatch):
    render = stub("blender-v1")
    monkeypatch.setitem(cli.RUNNERS, "pass1", down)
    monkeypatch.setitem(cli.RUNNERS, "render", lambda config: render)
    assert build_runner(Config(AUTO | {"FLEET_MODEL_URL": "http://127.0.0.1:9"})) is render


def test_auto_with_nothing_left_exits_with_each_reason(monkeypatch):
    monkeypatch.setitem(cli.RUNNERS, "pass1", down)
    monkeypatch.setitem(cli.RUNNERS, "render", no_blender)
    with pytest.raises(SystemExit) as e:
        build_runner(Config(AUTO | {"FLEET_MODEL_URL": "http://127.0.0.1:9"}))
    message = str(e.value)
    assert message.startswith("fleet-worker: no runner in FLEET_RUNNER could start: ")
    assert "pass1: fleet-worker: model server at http://127.0.0.1:9 unreachable" in message
    assert "render: fleet-worker: no pinned Blender build for darwin/arm64" in message


def test_auto_with_no_runner_to_offer_says_so(monkeypatch):
    monkeypatch.setattr(cli, "RUNNERS", {"echo": stub("echo-v1"), "smoke": stub("smoke-v1")})
    with pytest.raises(SystemExit) as e:
        build_runner(Config(AUTO))
    assert str(e.value) == "fleet-worker: FLEET_RUNNER=auto has no runner to offer"


def test_auto_without_the_pass1_extra_names_the_extra_not_an_explicit_choice(monkeypatch, caplog):
    import fleet_worker

    monkeypatch.delattr(fleet_worker, "pass1", raising=False)
    monkeypatch.setitem(sys.modules, "fleet_worker.pass1", None)  # PyAV's extra not installed
    render = stub("blender-v1")
    monkeypatch.setitem(cli.RUNNERS, "render", lambda config: render)
    with caplog.at_level(logging.WARNING, logger="fleet_worker"):
        assert build_runner(Config(AUTO | {"FLEET_MODEL_URL": "http://127.0.0.1:9"})) is render
    (line,) = [r.getMessage() for r in caplog.records if "is off:" in r.getMessage()]
    assert line.startswith(
        "runner pass1 is off: fleet-worker: the pass1 runner needs the [pass1] extra ("
    )
    assert "FLEET_RUNNER=pass1" not in line


def test_an_explicit_list_still_needs_the_model_url_and_echo_stays_the_default():
    with pytest.raises(SystemExit, match="FLEET_MODEL_URL"):
        Config(ENV | {"FLEET_RUNNER": "pass1,render"})
    assert Config(ENV).runner_names == ["echo"]
