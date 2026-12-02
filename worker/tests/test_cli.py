import os
import signal
import threading
import time

import pytest
from fakes import FakeBroker, FakeClock, FakeStore
from fleet_worker import cli
from fleet_worker.backoff import Backoff
from fleet_worker.cli import Config, Stopper, build, echo
from fleet_worker.dir_store import DirStore
from fleet_worker.loop import Worker
from fleet_worker.protocol import Job

KEY = "f" * 64
TOKEN = "test-worker-token-0123456789abcdefghij"  # a test value, not a secret
ENV = {"FLEET_BROKER_URL": "http://127.0.0.1:8000", "FLEET_WORKER_TOKEN": TOKEN}


# --- DirStore ---


def test_dir_store_round_trip_and_overwrite(tmp_path):
    s = DirStore(tmp_path / "results")
    assert not s.exists(KEY)
    s.put(KEY, b"one")
    s.put(KEY, b"one")  # a duplicate run overwrites identical bytes: harmless
    assert s.exists(KEY)
    assert (tmp_path / "results" / KEY).read_bytes() == b"one"


@pytest.mark.parametrize("key", ["../../escape", "F" * 64, "", "a" * 63])
def test_dir_store_rejects_anything_but_a_result_key(tmp_path, key):
    with pytest.raises(ValueError):
        DirStore(tmp_path).put(key, b"x")


def test_a_failed_write_leaves_no_result_and_no_temp_file(tmp_path, monkeypatch):
    s = DirStore(tmp_path)

    def crash(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(OSError):
        s.put(KEY, b"half")
    assert not s.exists(KEY)  # exists() must never see a partial result
    assert list(tmp_path.iterdir()) == []


# --- Config ---


@pytest.mark.parametrize("drop", ["FLEET_BROKER_URL", "FLEET_WORKER_TOKEN"])
def test_missing_settings_stop_with_a_clear_message(drop):
    env = {k: v for k, v in ENV.items() if k != drop}
    with pytest.raises(SystemExit, match=drop):
        Config(env)


def test_unknown_runner_is_refused():
    with pytest.raises(SystemExit, match="FLEET_RUNNER"):
        Config(ENV | {"FLEET_RUNNER": "nope"})


def test_config_never_shows_the_token():
    assert TOKEN not in repr(Config(ENV))


def test_plain_http_to_a_service_name_needs_an_explicit_opt_in(tmp_path):
    env = ENV | {"FLEET_BROKER_URL": "http://broker:8000", "FLEET_RESULTS_DIR": str(tmp_path)}
    with pytest.raises(ValueError, match="refusing"):
        build(Config(env))
    _, client = build(Config(env | {"FLEET_ALLOW_HTTP": "1"}))
    client.close()


def test_the_worker_declares_its_runners_capabilities_to_the_broker(tmp_path):
    worker, client = build(Config(ENV | {"FLEET_RESULTS_DIR": str(tmp_path)}))
    client.close()
    assert worker.broker.capabilities == ["echo-v1"]
    assert worker.broker.models == ["echo"]


def test_the_url_store_uses_a_client_that_never_carries_the_worker_token(tmp_path):
    # Presigned URLs point at S3: the broker's bearer token must not go along (ADR 0025).
    from fleet_worker.protocol import Lease

    worker, client = build(Config(ENV | {"FLEET_RESULTS_DIR": str(tmp_path)}))
    client.close()
    store = worker.url_store(
        Lease(Job("j", "a" * 64, "echo", "echo-v1"), "t", 60.0, 0.0, "https://s3/x")
    )
    assert "authorization" not in store.http.headers
    assert store.http is not client.clients[0]  # the broker's client is the one with the token
    assert "authorization" in client.clients[0].headers


def test_the_url_store_is_pinned_to_the_configured_bucket_host(tmp_path):
    from fleet_worker.protocol import Lease

    env = ENV | {
        "FLEET_RESULTS_DIR": str(tmp_path),
        "FLEET_RESULTS_HOST": " Fleet-Results-ABC.s3.amazonaws.com ",
        "FLEET_ALLOW_HTTP": "1",  # must not loosen it
    }
    worker, clients = build(Config(env))
    clients.close()
    lease = Lease(Job("j", "a" * 64, "echo", "echo-v1"), "t", 60.0, 0.0, "https://x/y")
    assert worker.url_store(lease).results_host == "fleet-results-abc.s3.amazonaws.com"


def test_without_fleet_results_host_the_worker_refuses_every_presigned_url(tmp_path):
    from fleet_worker.protocol import Lease

    worker, clients = build(Config(ENV | {"FLEET_RESULTS_DIR": str(tmp_path)}))
    clients.close()
    lease = Lease(Job("j", "a" * 64, "echo", "echo-v1"), "t", 60.0, 0.0, "https://x/y")
    with pytest.raises(ValueError, match="FLEET_RESULTS_HOST"):
        worker.url_store(lease).fetch_inputs()


@pytest.mark.parametrize("bad", ["https://h.s3.amazonaws.com", "h/s3", "h:443", "a b", "h@x"])
def test_a_malformed_results_host_stops_the_worker_at_startup(bad):
    with pytest.raises(SystemExit, match="FLEET_RESULTS_HOST"):
        Config(ENV | {"FLEET_RESULTS_HOST": bad})


def test_echo_runner_is_deterministic():
    job = Job("j", "a" * 64, "m", "v1")
    assert echo(job, lambda: None) == echo(job, lambda: None)


# --- graceful stop ---


def test_sigterm_wakes_an_idle_worker_immediately():
    stopper = Stopper()
    clock, store = FakeClock(), FakeStore()
    worker = Worker(FakeBroker([], store, clock), store, echo, clock)
    # Idle, it backs off for 30 s (pinned, no jitter). A stop must cut that short.
    long_wait = Backoff(base=30, cap=60, rng=lambda: 1.0)
    threading.Timer(0.2, stopper.handle, args=(15,)).start()
    started = time.monotonic()
    worker.run(should_stop=stopper.should_stop, sleep=stopper.sleep, backoff=long_wait)
    assert time.monotonic() - started < 2.0


# --- the install ID is made only when telemetry is exported (ADR 0026) ---


class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None


def run_main(monkeypatch, tmp_path, **extra):
    """main() with the worker loop and telemetry stubbed; returns the instance ID telemetry got."""
    from types import SimpleNamespace

    from fleet_worker import cli

    seen = []
    runner = SimpleNamespace(prompt_versions={"echo-v1"}, models={"echo"})
    fake = SimpleNamespace(runner=runner, run=lambda **kw: None)
    monkeypatch.setattr(cli.jsonlog, "setup", lambda: None)
    monkeypatch.setattr(cli.Stopper, "install", lambda self: None)
    monkeypatch.setattr(cli, "build", lambda config, metrics: (fake, _Ctx()))

    def metrics(env, instance_id):
        seen.append(instance_id)
        return object(), lambda: None

    monkeypatch.setattr(cli.telemetry, "setup_metrics", metrics)
    monkeypatch.setattr(cli.telemetry, "setup", lambda env, instance_id: lambda: None)
    env = (
        ENV
        | {
            "APPDATA": str(tmp_path / "appdata"),
            "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
            "HOME": str(tmp_path / "home"),
            "USERPROFILE": str(tmp_path / "home"),
        }
        | extra
    )
    assert cli.main(env) == 0
    return seen[0]


def test_without_a_telemetry_endpoint_nothing_is_written_to_disk(monkeypatch, tmp_path):
    assert run_main(monkeypatch, tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_with_telemetry_disabled_nothing_is_written_to_disk(monkeypatch, tmp_path):
    env = {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318", "OTEL_SDK_DISABLED": "True"}
    assert run_main(monkeypatch, tmp_path, **env) is None
    assert list(tmp_path.iterdir()) == []


def test_with_a_telemetry_endpoint_the_install_id_is_made_and_kept(monkeypatch, tmp_path):
    env = {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318"}
    first = run_main(monkeypatch, tmp_path, **env)
    stored = list(tmp_path.rglob("worker-id"))
    assert len(stored) == 1 and stored[0].read_text(encoding="utf-8").strip() == first
    assert run_main(monkeypatch, tmp_path, **env) == first


# --- Windows stop signals (ADR 0044) ---


def test_a_second_ctrl_c_exits_at_once():
    exits = []
    stopper = Stopper(exit_now=exits.append)
    stopper.handle(signal.SIGINT)
    assert stopper.should_stop() and exits == []  # the first finishes the job in hand
    stopper.handle(signal.SIGINT)
    assert exits == [cli.EXIT_INTERRUPTED] == [130]


def test_sigterm_twice_still_finishes_the_job():
    # docker stop, Cloud Run and Kubernetes send SIGTERM, then SIGKILL: no change for them.
    exits = []
    stopper = Stopper(exit_now=exits.append)
    stopper.handle(signal.SIGTERM)
    stopper.handle(signal.SIGTERM)
    assert exits == [] and stopper.should_stop()


def test_sleep_waits_in_short_slices_so_a_windows_ctrl_c_is_seen():
    # On Windows a signal handler runs only between Python bytecodes, and Event.wait does not return for one:
    # a single 60 s wait left an idle worker deaf to Ctrl+C for up to a minute (Windows Sandbox drill).
    timeouts = []

    class Recording(threading.Event):
        def wait(self, timeout=None):
            timeouts.append(timeout)
            return super().wait(timeout)  # never set: waits the slice out

    stopper = Stopper()
    stopper.event = Recording()
    stopper.sleep(1.2)
    assert len(timeouts) >= 3 and max(timeouts) <= cli.STOP_CHECK_SECONDS == 0.5
    assert sum(timeouts) == pytest.approx(1.2, abs=0.2)  # the whole sleep, not one slice


def test_sleep_ends_at_once_when_stopped():
    stopper = Stopper()
    stopper.handle(signal.SIGTERM)
    started = time.monotonic()
    stopper.sleep(30)
    assert time.monotonic() - started < 0.2


def test_sigbreak_exits_at_once(monkeypatch):
    monkeypatch.setattr(signal, "SIGBREAK", 21, raising=False)  # Windows' value
    exits = []
    Stopper(exit_now=exits.append).handle(21)
    assert exits == [cli.EXIT_INTERRUPTED]


def test_install_adds_sigbreak_only_where_it_exists(monkeypatch):
    seen = []
    monkeypatch.setattr(signal, "signal", lambda sig, handler: seen.append(sig))
    monkeypatch.delattr(signal, "SIGBREAK", raising=False)
    Stopper().install()
    assert seen == [signal.SIGTERM, signal.SIGINT]
    seen.clear()
    monkeypatch.setattr(signal, "SIGBREAK", 21, raising=False)
    Stopper().install()
    assert seen == [signal.SIGTERM, signal.SIGINT, 21]
