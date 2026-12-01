"""FLEET_RUNNER=pass1: configuration and the startup model check."""

import httpx
import pytest
from fleet_worker import cli, pass1
from fleet_worker.smoke import ModelServerUnavailable

ENV = {
    "FLEET_BROKER_URL": "http://127.0.0.1:8000",
    "FLEET_WORKER_TOKEN": "test-worker-token-0123456789abcdefghij",  # a test value, not a secret
    "FLEET_RUNNER": "pass1",
}
LOCK = pass1.load_model_lock()


def server(models: list[dict]):
    return httpx.Client(
        base_url="http://model",
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"models": models})),
    )


def test_pass1_is_a_runner_and_needs_a_model_url():
    assert "pass1" in cli.RUNNERS and "pass1" in cli.NEEDS_MODEL_SERVER
    with pytest.raises(SystemExit, match="FLEET_MODEL_URL"):
        cli.Config(ENV)
    cli.Config(ENV | {"FLEET_MODEL_URL": "http://model"})


def test_the_runner_is_built_for_the_locked_model_when_the_digest_matches(monkeypatch):
    ((name, digest),) = LOCK.items()
    monkeypatch.setattr(
        cli, "_model_client", lambda config: server([{"name": name, "digest": digest}])
    )
    runner = cli.RUNNERS["pass1"](cli.Config(ENV | {"FLEET_MODEL_URL": "http://model"}))
    assert runner.models == frozenset({name}) and runner.prompt_versions == {"pass1-v1"}


def test_the_worker_refuses_to_start_on_a_digest_mismatch(monkeypatch):
    ((name, _),) = LOCK.items()
    monkeypatch.setattr(
        cli, "_model_client", lambda config: server([{"name": name, "digest": "0" * 64}])
    )
    with pytest.raises(ModelServerUnavailable, match="models.lock"):
        cli.RUNNERS["pass1"](cli.Config(ENV | {"FLEET_MODEL_URL": "http://model"}))


def test_the_worker_refuses_to_start_when_the_model_is_absent(monkeypatch):
    monkeypatch.setattr(cli, "_model_client", lambda config: server([]))
    with pytest.raises(ModelServerUnavailable, match="ollama pull"):
        cli.RUNNERS["pass1"](cli.Config(ENV | {"FLEET_MODEL_URL": "http://model"}))
