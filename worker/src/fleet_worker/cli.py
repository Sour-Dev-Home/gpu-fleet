"""`fleet-worker`: run a worker configured entirely by environment variables.

  FLEET_BROKER_URL    broker base URL (https, or http to loopback / with FLEET_ALLOW_HTTP=1)
  FLEET_WORKER_TOKEN  bearer token (from the vault or the platform's secret store)
  FLEET_RESULTS_DIR   where results are written (default: results)
  FLEET_RUNNER        which runners to use, one name or a comma list (echo,render): echo (default, no GPU),
                      smoke (asks the model server), pass1 (describes one mp4 shot; needs the [pass1] extra and
                      S3 mode, and refuses a model whose digest differs from models.lock) or render (renders a
                      chunk of a Blender animation; downloads the pinned Blender into FLEET_CACHE, ADR 0094).
                      A listed runner that cannot start is left out with one log line; none left stops the
                      worker. Or `auto`: every runner but echo and smoke (today pass1 and render); a runner
                      that cannot set up, including pass1 without a reachable model server, is left out with
                      one log line.
  FLEET_CACHE         where render keeps Blender builds and job inputs (default: the platform's cache folder)
  FLEET_INPUT_CACHE_GB
                      the cap on cached render inputs, in GB (default 5)
  FLEET_MODEL_URL     model server base URL, for runners that use one (smoke, pass1)
  FLEET_MODEL         the model the startup check expects on the model server (default: qwen3:8b);
                      each job names the model it is run with
  Each runner implements fixed prompt versions (echo: echo-v1, smoke: smoke-v1, pass1: pass1-v2, render:
  blender-v1); a job with
  another prompt_version stops the worker (misconfiguration, ADR 0014 amendment).
  FLEET_RESULTS_HOST  the results bucket's host, e.g. <bucket>.s3.amazonaws.com (us-east-1) or
                      <bucket>.s3.<region>.amazonaws.com. Required for S3 mode: the worker refuses a
                      presigned URL for any other host (SSRF), and FLEET_ALLOW_HTTP never loosens it.
  FLEET_WORKER_ID     overrides the install ID (default: a random one kept in the user's config folder,
                      see identity.py); the OTel service.instance.id of traces and metrics
  FLEET_ALLOW_HTTP    1 to allow plain http to a non-loopback host, e.g. the broker's
                      service name on a private Docker network. Never on a public network.

  FLEET_IDLE_EXIT     same as --idle-exit DURATION: exit 0 after this long with no lease (e.g. 15m)
  FLEET_STOP_CLAIMING_AFTER
                      same as --stop-claiming-after DURATION: after this much uptime (e.g. 11h) take
                      no new lease, finish the job in hand (heartbeats continue), exit 0
  FLEET_MAX_CONSECUTIVE_FAILURES
                      same as --max-consecutive-failures N: take no new lease after N leased jobs
                      in a row failed here (the runner failed or returned an invalid result, or the input
                      could not be fetched; a lost lease does not count), and exit with status 3
                      (ADR 0044)
  Durations are 90s, 15m, 11h. All three are off by default; a flag wins over its variable
  (ADR 0030).

  FLEET_MAX_AGENT_JOBS
                      same as --max-agent-jobs N: the agent runner takes at most N jobs at once (default 3),
                      fewer when predicted memory is short (ADR 0130). FLEET_GATE_RESERVE_GB (default 4),
                      FLEET_STEP_COSTS (a step-costs.json) and FLEET_MACHINE (this machine's name there)
                      feed that prediction.

The same image runs locally, in Compose, on Cloud Run or on Kubernetes: only these change.

Exit status: 0 for a stop (a signal, --idle-exit, --stop-claiming-after), 3 when --max-consecutive-failures
tripped, 4 when the broker refused the token (401), 130 for a second Ctrl+C or a closed console (ADR 0044),
1 for anything else.
"""

import argparse
import logging
import os
import re
import signal
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Self

import httpx

from . import identity, jsonlog, telemetry
from .dir_store import DirStore
from .exit_policy import ExitPolicy, parse_duration
from .http_broker import HttpBroker
from .loop import Runner, Worker
from .multi import MultiRunner
from .protocol import Job
from .smoke import check_model_server, make_smoke
from .url_store import UrlStore

log = logging.getLogger("fleet_worker")
_HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")  # a bare DNS name: no scheme, port, path
MAX_AGENT_JOBS_LIMIT = 8  # the most --max-agent-jobs may be (ADR 0130)
EXIT_BROKEN = 3  # --max-consecutive-failures tripped: something is wrong here or in the fleet
EXIT_TOKEN_REFUSED = 4  # the broker answered 401: the token was revoked or is wrong
EXIT_INTERRUPTED = 130  # a second Ctrl+C, or the console window closed (128 + SIGINT)
STOP_CHECK_SECONDS = (
    0.5  # the longest an idle worker on Windows takes to notice a Ctrl+C (Stopper.sleep)
)


def echo(job: Job, keepalive: Callable[[], None]) -> bytes:
    """Demo runner: no model, no GPU. Proves the plumbing end to end."""
    return f"echo {job.model} {job.prompt_version} {job.input_sha256}\n".encode()


# Its own prompt version, so echo bytes never land under a smoke (or real) Result key.
echo.prompt_versions = frozenset({"echo-v1"})
# echo uses no model; jobs for it name the placeholder model "echo" (ADR 0015).
echo.models = frozenset({"echo"})


def _model_client(config: "Config") -> httpx.Client:
    # Generation can take a while on a busy GPU; the heartbeat thread covers the lease.
    return httpx.Client(base_url=config.model_url, timeout=httpx.Timeout(10.0, read=300.0))


def _need_model_url(config: "Config") -> None:
    # Under auto, Config lets a missing FLEET_MODEL_URL through: the runner that needs it is the one dropped.
    if not config.model_url.strip():
        raise SystemExit("fleet-worker: missing FLEET_MODEL_URL")


def _smoke(config: "Config") -> Runner:
    _need_model_url(config)
    client = _model_client(config)
    names = check_model_server(client, config.model)  # the models this worker can run
    return make_smoke(client, names)


def _pass1(config: "Config") -> Runner:
    _need_model_url(config)
    try:
        from . import pass1  # PyAV is the [pass1] extra: only this runner needs it
    except ImportError as e:
        raise SystemExit(
            f"fleet-worker: the pass1 runner needs the [pass1] extra ({e}); "
            "install `fleet-worker[pass1]`"
        ) from None
    client = _model_client(config)
    # The models are the ones pinned in models.lock, not FLEET_MODEL: a different build is refused.
    digests = pass1.check_models(client, pass1.load_model_lock())
    return pass1.make_pass1(client, digests)


def _render(config: "Config") -> Runner:
    from .render import blender  # module attributes, so tests can replace ensure_blender
    from .render.input_cache import InputCache, max_bytes_from_env
    from .render.paths import cache_root
    from .render.runner import make_render

    blender.platform_key()  # RenderUnavailable on a platform with no pinned build
    # The default (5.2.3) is provisioned now, so a bad download stops render before any lease; any other pinned
    # version downloads on its first job.
    blender.ensure_blender(config.cache_env, version=blender.DEFAULT_VERSION)
    cache = InputCache(
        cache_root(config.cache_env) / "inputs", max_bytes_from_env(config.cache_env)
    )
    return make_render(
        lambda version: [str(blender.ensure_blender(config.cache_env, version=version))],
        sorted(blender.PINS),
        cache,
    )


def _agent(config: "Config") -> Runner:
    from .agent.admission import Admission, load_costs, machine_name, reserve_mb
    from .agent.profile import BadProfiles, ProfileSource
    from .agent.runner import make_agent

    path = config.agent_env.get("FLEET_AGENT_PROFILES", "").strip()
    if not path:
        raise SystemExit(
            "fleet-worker: the agent runner needs FLEET_AGENT_PROFILES (a profile file, ADR 0117)"
        )
    try:
        source = ProfileSource(Path(path))
        profiles = source.current()
    except BadProfiles as e:
        raise SystemExit(f"fleet-worker: FLEET_AGENT_PROFILES: {e}") from None
    from .agent import github, worktree

    # spec decision 11: a worktree goes once its PR is merged or closed, or 7 days after a failed attempt without one
    for p in profiles.values():
        try:
            removed = worktree.cleanup(
                worktree.Registry(p.worktrees / "registry.json"), github.gh_pr_state
            )
        except Exception as e:  # noqa: BLE001 - an unreadable registry must not stop the worker
            log.warning("agent worktree cleanup skipped for a profile (%s)", type(e).__name__)
            continue
        if removed:
            log.info(
                "removed the agent worktrees of %d jobs (PR merged or closed, or failed and stale)",
                len(removed),
            )
    # ADR 0130: take as many jobs at once as predicted memory allows, up to --max-agent-jobs
    env = config.admission_env
    admission = Admission(
        source.current,
        max_jobs=config.max_agent_jobs,
        reserve_mb=reserve_mb(env),
        costs=load_costs(env),
        machine=machine_name(env),
    )
    admission.check_start()
    log.info(
        "agent admission: up to %d jobs at once, %d MB reserve, machine %s",
        admission.max_jobs,
        admission.reserve_mb,
        admission.machine,
    )
    return make_agent(source, admission=admission)


# Each entry builds its runner from the config, so runners that need a model server get one.
RUNNERS: dict[str, Callable[["Config"], Runner]] = {
    "echo": lambda config: echo,
    "smoke": _smoke,
    "pass1": _pass1,
    "render": _render,
    "agent": _agent,
}
NEEDS_MODEL_SERVER = {"smoke", "pass1"}
# Never offered by FLEET_RUNNER=auto (ADR 0095): checks and stand-ins, not job kinds a volunteer serves.
TEST_RUNNERS = {"echo", "smoke"}
EXPLICIT_ONLY = {
    "agent"
}  # never offered by auto: it runs code with the maintainer's Claude login (ADR 0117)
AUTO = "auto"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fleet-worker", description="Fleet worker")
    p.add_argument("--idle-exit", metavar="DURATION", help="exit 0 after this long with no lease")
    p.add_argument(
        "--stop-claiming-after",
        metavar="DURATION",
        help="after this much uptime take no new lease, finish the job in hand, exit 0",
    )
    p.add_argument(
        "--max-consecutive-failures",
        metavar="N",
        help="exit with status 3 after N leased jobs in a row failed here",
    )
    p.add_argument(
        "--max-agent-jobs",
        metavar="N",
        help="the agent runner's ceiling: at most N agent jobs at once (default 3, ADR 0130)",
    )
    return p


def _duration(flag: str, given: str | None, from_env: str | None) -> float | None:
    """The flag if given, else its environment variable, else None (off)."""
    text = given if given is not None else (from_env or "").strip() or None
    if text is None:
        return None
    try:
        return parse_duration(text)
    except ValueError as e:
        raise SystemExit(f"fleet-worker: {flag}: {e}") from None


def _count(flag: str, given: str | None, from_env: str | None) -> int | None:
    """A whole number of 1 or more: the flag if given, else its environment variable, else None."""
    text = (given if given is not None else (from_env or "")).strip()
    if given is None and not text:
        return None
    if not (text.isascii() and text.isdigit()) or int(text) < 1:
        raise SystemExit(f"fleet-worker: {flag}: not a whole number of 1 or more: {text!r}")
    return int(text)


# What render reads from the environment to find its cache; the rest of the environment (the token) stays out.
CACHE_ENV = (
    "FLEET_CACHE",
    "FLEET_INPUT_CACHE_GB",
    "LOCALAPPDATA",
    "XDG_CACHE_HOME",
    "HOME",
    "USERPROFILE",
)


def runner_names(raw: str) -> list[str]:
    """FLEET_RUNNER: one name, a comma list (ADR 0094), or `auto`: every runner but the test ones (ADR 0095).
    Empty names, repeats, unknown names and `auto` inside a list stop the worker."""
    if raw.strip() == AUTO:
        return [n for n in RUNNERS if n not in TEST_RUNNERS | EXPLICIT_ONLY]
    names = [n.strip() for n in raw.split(",")]
    if any(not n for n in names):
        raise SystemExit(f"fleet-worker: FLEET_RUNNER has an empty name: {raw!r}")
    if AUTO in names:
        raise SystemExit(f"fleet-worker: FLEET_RUNNER=auto stands alone, not in a list: {raw!r}")
    if len(set(names)) != len(names):
        raise SystemExit(f"fleet-worker: FLEET_RUNNER names a runner twice: {raw!r}")
    for n in names:
        if n not in RUNNERS:
            raise SystemExit(f"fleet-worker: unknown FLEET_RUNNER {n!r}; have {sorted(RUNNERS)}")
    return names


class Config:
    def __init__(self, env: Mapping[str, str], argv: Sequence[str] = ()) -> None:
        raw = env.get("FLEET_RUNNER", "echo")
        names = runner_names(raw)
        self.auto = raw.strip() == AUTO
        required = ["FLEET_BROKER_URL", "FLEET_WORKER_TOKEN"]
        # An explicit model runner needs the URL now; under auto the runner is dropped instead (build_runner).
        if not self.auto and any(n in NEEDS_MODEL_SERVER for n in names):
            required.append("FLEET_MODEL_URL")
        missing = [n for n in required if not env.get(n, "").strip()]
        if missing:
            raise SystemExit(f"fleet-worker: missing {', '.join(missing)}")
        self.broker_url = env["FLEET_BROKER_URL"]
        self.token = env["FLEET_WORKER_TOKEN"].strip()  # "token\n" from a secret store
        self.results_dir = env.get("FLEET_RESULTS_DIR", "results")
        self.runner_names = names
        self.runner_name = ",".join(names)
        self.cache_env = {k: env[k] for k in CACHE_ENV if k in env}
        # The agent runner's settings (ADR 0117): the profile file and the tailnet submitter; nothing else reaches it.
        self.agent_env = {k: v for k, v in env.items() if k.startswith("FLEET_AGENT_")}
        # What the agent runner's admission reads (ADR 0130): the gate's reserve, the costs file, this machine's name
        self.admission_env = {
            k: env[k]
            for k in ("FLEET_GATE_RESERVE_GB", "FLEET_STEP_COSTS", "FLEET_MACHINE")
            if k in env
        }
        self.model_url = env.get("FLEET_MODEL_URL", "")
        self.model = env.get("FLEET_MODEL", "qwen3:8b")
        self.allow_http = env.get("FLEET_ALLOW_HTTP") == "1"
        # The only host presigned URLs may point at (url_store.check_url). Empty: none may.
        self.results_host = env.get("FLEET_RESULTS_HOST", "").strip().lower()
        if self.results_host and not _HOST.match(self.results_host):
            raise SystemExit("fleet-worker: FLEET_RESULTS_HOST must be a bare host name")

        args = _parser().parse_args(list(argv))
        self.idle_exit = _duration("--idle-exit", args.idle_exit, env.get("FLEET_IDLE_EXIT"))
        self.stop_claiming_after = _duration(
            "--stop-claiming-after", args.stop_claiming_after, env.get("FLEET_STOP_CLAIMING_AFTER")
        )
        self.max_consecutive_failures = _count(
            "--max-consecutive-failures",
            args.max_consecutive_failures,
            env.get("FLEET_MAX_CONSECUTIVE_FAILURES"),
        )
        self.max_agent_jobs = (
            _count("--max-agent-jobs", args.max_agent_jobs, env.get("FLEET_MAX_AGENT_JOBS")) or 3
        )
        if self.max_agent_jobs > MAX_AGENT_JOBS_LIMIT:
            raise SystemExit(
                f"fleet-worker: --max-agent-jobs: at most {MAX_AGENT_JOBS_LIMIT} (every job spends the one Claude "
                f"subscription), not {self.max_agent_jobs}"
            )

    @property
    def results_mode(self) -> str:
        """`local`, or `s3 <host>` when FLEET_RESULTS_HOST is set (the bucket's bare host name)."""
        return f"s3 {self.results_host}" if self.results_host else "local"

    def __repr__(self) -> str:  # never print the token, even by accident
        return (
            f"Config(broker_url={self.broker_url!r}, runner={self.runner_name!r}, "
            f"model_url={self.model_url!r}, results_dir={self.results_dir!r})"
        )


def _kill_children() -> None:
    """Kill every Blender this worker started (ADR 0094) before an exit that runs no cleanup. Only once render was
    loaded: a worker that never rendered has none, and the exit path should not import anything."""
    runner = sys.modules.get("fleet_worker.render.runner")
    if runner is not None:
        runner.kill_live()


class Stopper:
    """Turns SIGTERM / SIGINT into a clean stop, and on a console a second Ctrl+C into an exit now.

    docker stop, Cloud Run scale-in and Kubernetes evictions send SIGTERM, then SIGKILL
    after a grace period (10 s in Docker). The worker finishes the job in hand, takes no
    new lease, and exits. Backoff sleeps wait on an Event, so a stop wakes them at once
    instead of after up to 60 s. A SIGKILL mid-job is still safe: the lease just expires.

    On a console (the contributor installer, ADR 0044) a second Ctrl+C exits at once, and so
    does SIGBREAK on Windows: Ctrl+Break, or the console window closing (Windows then ends the
    process within seconds anyway), after killing any Blender it started (os._exit runs no finally;
    ADR 0094). The unfinished job returns when its lease expires. Python
    runs the handler when the main thread next runs Python code, so on Windows "at once" can
    wait for the model request in flight. For the same reason sleep() waits in short slices:
    on Windows an Event.wait does not return for a signal, so one 60 s backoff wait left an
    idle worker deaf to Ctrl+C for up to a minute (the Windows Sandbox drill).
    """

    def __init__(
        self,
        exit_now: Callable[[int], object] = os._exit,
        kill_children: Callable[[], None] | None = None,
    ) -> None:
        self.event = threading.Event()
        self.exit_now = exit_now  # os._exit: no cleanup, the point is to stop now
        self.kill_children = kill_children or _kill_children

    def install(self) -> None:
        signals = [signal.SIGTERM, signal.SIGINT]
        if hasattr(signal, "SIGBREAK"):  # Windows only
            signals.append(signal.SIGBREAK)
        for sig in signals:
            signal.signal(sig, self.handle)

    def handle(self, signum: int, frame: object = None) -> None:
        again = signum == signal.SIGINT and self.event.is_set()
        if again or signum == getattr(signal, "SIGBREAK", None):
            log.warning(
                "received signal %s: exiting now; the job in hand returns when its lease expires",
                signum,
            )
            try:
                self.kill_children()
            finally:
                self.exit_now(EXIT_INTERRUPTED)
            return
        log.info("received signal %s: stopping after the current job", signum)
        self.event.set()

    def should_stop(self) -> bool:
        return self.event.is_set()

    def sleep(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            if self.event.wait(min(left, STOP_CHECK_SECONDS)):
                return


class _Clients:
    """Closes the broker client and the transfer client together (`with` or close())."""

    def __init__(self, *clients: httpx.Client) -> None:
        self.clients = clients

    def close(self) -> None:
        for c in self.clients:
            c.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def build_runner(config: Config) -> Runner:
    """The runner for FLEET_RUNNER. One name: built as before, and its setup error stops the worker. A list: a
    runner whose setup fails (Ollama unreachable, RenderUnavailable) is left out with one log line; none left stops
    the worker; two or more are joined in a MultiRunner."""
    if len(config.runner_names) == 1 and not config.auto:
        return RUNNERS[config.runner_names[0]](config)
    if not config.runner_names:
        raise SystemExit("fleet-worker: FLEET_RUNNER=auto has no runner to offer")
    built, reasons = [], []
    for name in config.runner_names:
        try:
            built.append(RUNNERS[name](config))
        except SystemExit as e:
            log.warning("runner %s is off: %s", name, e)
            reasons.append(f"{name}: {e}")
    if not built:
        raise SystemExit(
            "fleet-worker: no runner in FLEET_RUNNER could start: " + "; ".join(reasons)
        )
    return built[0] if len(built) == 1 else MultiRunner(built)


def build(config: Config, metrics: telemetry.Metrics | None = None) -> tuple[Worker, _Clients]:
    client = httpx.Client(
        base_url=config.broker_url,
        headers={"Authorization": f"Bearer {config.token}"},
        timeout=10.0,
    )
    runner = build_runner(config)
    tailnet_store = None
    if "agent" in config.runner_names:
        from .agent.tailnet import TailnetStore, scp_tailnet_from_env

        tailnet = scp_tailnet_from_env(config.agent_env)
        tailnet_store = lambda lease: TailnetStore(lease, tailnet)
    broker = HttpBroker(
        client, runner.prompt_versions, runner.models, allow_http=config.allow_http,
        holds=getattr(runner, "holds", frozenset()),
    )  # fmt: skip
    # For S3 transfers by presigned URL (ADR 0025), used only for leases that carry URLs. Its own
    # client: no base URL and, above all, no Authorization header, because the URLs point at S3.
    # Generation can be slow but a transfer is not: a long read timeout covers a big input.
    transfers = httpx.Client(timeout=httpx.Timeout(10.0, read=300.0))
    worker = Worker(
        broker,
        DirStore(config.results_dir),
        runner,
        url_store=lambda lease: UrlStore(
            broker, lease, transfers, config.results_host, metrics=metrics
        ),
        metrics=metrics,
        tailnet_store=tailnet_store,
    )
    return worker, _Clients(client, transfers)


def main(env: Mapping[str, str] = os.environ, argv: Sequence[str] = ()) -> int:
    jsonlog.setup()  # one JSON object per line on stdout (ADR 0018)
    config = Config(env, argv)
    # One ID per install, for traces and metrics: so only a worker that exports them makes one.
    # Otherwise nothing is read or written (a notebook, a test, a worker with nowhere to send it).
    exporting = bool(env.get("OTEL_EXPORTER_OTLP_ENDPOINT")) and (
        env.get("OTEL_SDK_DISABLED", "").strip().lower() != "true"
    )
    instance_id = None
    if exporting:
        try:
            instance_id = identity.install_id(env)
        except ValueError as e:
            raise SystemExit(f"fleet-worker: {e}") from None
    # Both are no-ops unless the [otel] extra and OTEL_EXPORTER_OTLP_ENDPOINT are there.
    metrics, flush_metrics = telemetry.setup_metrics(env, instance_id)
    worker, client = build(config, metrics)
    stopper = Stopper()
    stopper.install()
    policy = ExitPolicy(
        config.idle_exit,
        config.stop_claiming_after,
        time.monotonic,
        config.max_consecutive_failures,
    )
    flush_traces = telemetry.setup(env, instance_id)
    # Labels only (ADR 0026, Q85): no token, and no URL with credentials (the broker URL has none
    # by check; a presigned URL never appears here, only the bucket's host).
    log.info(
        "worker started: %r prompt_versions=%s models=%s results=%s",
        config,
        ",".join(sorted(worker.runner.prompt_versions)),
        ",".join(sorted(worker.runner.models)),
        config.results_mode,
    )
    try:
        with client:
            worker.run(
                should_stop=lambda: stopper.should_stop() or policy.should_stop(),
                sleep=stopper.sleep,
                on_outcome=policy.record,
                on_activity=policy.touch,
            )
    except httpx.HTTPStatusError as e:
        if e.response.status_code != 401:
            raise
        # Still no retry (ADR 0007: a 401 stops the worker), but a plain line and an exit status of
        # its own, so a launcher can say "this invite is no longer valid" (ADR 0044).
        log.error("the broker refused this worker's token (HTTP 401): revoked or wrong; exiting")
        return EXIT_TOKEN_REFUSED
    finally:
        flush_traces()  # the last job's spans, before the process exits
        flush_metrics()  # and the last metrics window
    log.info("worker stopped; exiting: %s", policy.reason or "signal")
    return EXIT_BROKEN if policy.broken else 0


def entry() -> int:
    """The `fleet-worker` console script: the command-line flags, then main()."""
    return main(os.environ, sys.argv[1:])


if __name__ == "__main__":
    sys.exit(entry())
