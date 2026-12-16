"""Run a job type's steps for one scene from fleet-review (ADR 0069, spec sections 5 and 6).

A job type is registered here, in code (TYPES): its prepare commands, its file names, its default model, prompt
version and data class. <data>/review/runner.json may change those three and the broker URL, never a command, so it
cannot name a program to run. Steps: Signed in (the admin token, read live from Secret Manager), the type's prepare,
enqueue --via-broker, wait, fetch --via-broker. Each command is a subprocess of a CLI the maintainer can also run by
hand; its exit code decides.

What the API and the page show is a per-step summary this module builds from parsed counts and ids, plus one
failure line (the CLIs' own error sentence). The raw output goes to <data>/review/runs/<scene>.log: local, never
served, token redacted.

One run per scene, whatever the type (pass 2 reads pass 1's results). Runs live in this process only: after a
restart the panel shows what is on disk and Run starts again; every step is rerun-safe.

The admin token goes only into the environment of the steps that talk to the broker. It is never logged, written,
kept on a Run or sent to the browser; a line in which a child prints it has it replaced by [redacted].
"""

import functools
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .gcloud import PROJECT, TokenError, kill_tree, read_admin_token

REPO = Path(__file__).resolve().parents[3]  # the checkout: review/src/fleet_review/runner.py
CONFIG = "runner.json"
RUNS = "runs"  # <data>/review/runs/<scene>.log
QUIET_SECONDS = 300.0  # "Nothing leased for 5 min"
# Copies of broker rules (the review package cannot import fleet_broker): NAME is broker/src/fleet_broker/app.py:71
# plus a length bound; ITEM_ID is fleet_broker.jobtypes.ITEM_ID.
NAME = re.compile(r"[A-Za-z0-9._:/+@-]{1,200}")  # a model or prompt version
ITEM_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
# The scene id rule of ADR 0039, copied from segmenter/src/fleet_segment/cutting.py:26 (this package cannot import
# the segmenter). It has no dot, slash or colon; DEVICE adds the Windows device names that the rule would let
# become <data>/con or runs/con.log.
SCENE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
DEVICE = re.compile(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", re.IGNORECASE)
UPLOADABLE = ("open", "footage")  # the data classes the broker signs uploads for

# Anchored, and applied to stdout lines only: error text on stderr cannot add a phantom dead job.
_UPLOADED = re.compile(r"^fleet-enqueue: (\d+) uploaded, (\d+) already there")
_ADDED = re.compile(r"^fleet-enqueue: (\d+)/(\d+) jobs added")
_PROGRESS = re.compile(r"^progress: done=(\d+) leased=(\d+) queued=(\d+) dead=(\d+)")
_DEAD = re.compile(r"^dead: (\S+) attempts=(\d+)")


def _fetched(scene: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(scene)}: (\d+) done, (\d+) pending, (\d+) mismatched")


def _check_id(value: str, what: str, example: str) -> None:
    if not SCENE.fullmatch(value) or DEVICE.fullmatch(value):
        raise ValueError(f"{what} is not a {what} id such as {example}")


def check_scene(scene: str) -> None:
    _check_id(scene, "scene", "ch1-s007")


def check_chapter(chapter: str) -> None:
    _check_id(chapter, "chapter", "ch1 or d1")


class ConfigError(Exception):
    """runner.json is unusable; the message says why and names no secret."""


class AlreadyRunning(Exception):
    """A run for this scene is still going."""


class RequeueFailed(Exception):
    """fleet-enqueue --requeue refused; the message is its stderr reason."""


DESCRIBE_LIMIT_EXIT = (
    3  # fleet-describe stopped at a Claude usage limit; pieces done so far are kept
)
DESCRIBE_LIMIT = "Stopped at the Claude usage limit: run again later to resume."


def uv(package: str, *args: str) -> list[str]:
    """A CLI of one of the checkout's packages, run with its own locked environment."""
    return ["uv", "run", "--frozen", "--project", str(REPO / package), *args]


@dataclass(frozen=True)
class Scope:
    data: Path
    chapter: str
    scene: str

    @property
    def folder(self) -> Path:
        return self.data / self.scene


@dataclass(frozen=True)
class TypeConfig:
    model: str
    prompt_version: str
    data_class: str


@dataclass(frozen=True)
class RunnerConfig:
    broker_url: str
    gcp_project: str | None
    types: dict[str, TypeConfig]


@dataclass(frozen=True)
class JobType:
    name: str
    label: str  # "Pass 1"
    noun: str  # what a manifest row is, for the prepare summary: "shots"
    prepare_label: str  # "Cut shots"
    prepare: Callable[[Scope], list[list[str]]]  # commands that write the scope's manifest
    defaults: TypeConfig
    # The data classes this type may run as, fixed here in code: runner.json may pick among them, never widen them
    # (final review I1: pass 1 cuts game footage, which goes only to the maintainer's own backends).
    data_classes: tuple[str, ...]
    manifest: str
    results: str
    ids: Callable[[Path], list[str]]  # the manifest's item ids, = the result files' stems
    describe: bool = (
        False  # a Describe step after Fetch: fleet-describe writes each shot's prose (ADR 0104)
    )


def _rows(path: Path) -> tuple[list[str], list[list[str]]]:
    lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines:
        return [], []
    return lines[0].split("\t"), [line.split("\t") for line in lines[1:]]


def pass1_ids(path: Path) -> list[str]:
    """manifest.tsv's <shot, 3 digits>-<piece> ids (fleet_broker.jobtypes.Pass1)."""
    header, rows = _rows(path)
    if header[:2] != ["shot", "piece"]:
        return []
    return [f"{int(r[0]):03d}-{int(r[1])}" for r in rows]


def generic_ids(path: Path) -> list[str]:
    """A generic manifest's `id` column."""
    header, rows = _rows(path)
    if "id" not in header:
        return []
    i = header.index("id")
    return [r[i] for r in rows if len(r) > i and ITEM_ID.fullmatch(r[i])]


def _pass1_prepare(s: Scope) -> list[list[str]]:
    # fleet-segment cuts only scenes in borders.confirmed.json, which export writes (ruling 6).
    return [
        uv("review", "fleet-review", "export", "--data", str(s.data)),
        uv(
            "segmenter", "fleet-segment", "shots",
            "--data", str(s.data), "--chapter", s.chapter, "--scene", s.scene,
        ),
    ]  # fmt: skip


PASS1 = JobType(
    name="pass1",
    label="Pass 1",
    noun="shots",
    prepare_label="Cut shots",
    prepare=_pass1_prepare,
    defaults=TypeConfig("qwen3-vl:8b-instruct", "pass1-v2", "footage"),
    data_classes=("footage",),
    manifest="manifest.tsv",
    results="pass1",
    ids=pass1_ids,
    describe=True,
)
TYPES: dict[str, JobType] = {PASS1.name: PASS1}


def load_config(
    data: Path,
    env: Mapping[str, str],
    types: Mapping[str, JobType] = TYPES,
    *,
    need_url: bool = True,
) -> RunnerConfig:
    """<data>/review/runner.json over the registered defaults; a missing file is the defaults. Any key it does not
    know is an error, so it can never name a command. The broker URL, where the admin token is sent, comes from
    FLEET_BROKER_URL only: the file sits in the footage folder (final review M6). A type's data class is one of
    the classes its code allows (final review I1)."""
    path = data / "review" / CONFIG
    doc: object = {}
    if path.is_file():
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise ConfigError(f"review/{CONFIG} is not valid JSON") from None
    if not isinstance(doc, dict):
        raise ConfigError(f"review/{CONFIG} must be a JSON object")
    if "broker_url" in doc:
        raise ConfigError(
            f"review/{CONFIG}: broker_url is not read from it: set FLEET_BROKER_URL instead, "
            "and remove the key"
        )
    unknown = set(doc) - {"gcp_project", "types"}
    if unknown:
        raise ConfigError(f"review/{CONFIG}: unknown key(s) {', '.join(sorted(unknown))}")
    broker_url = env.get("FLEET_BROKER_URL", "")
    if need_url and not broker_url.strip():  # the dots' disk state reads the types only
        raise ConfigError("no broker URL: set FLEET_BROKER_URL")
    project = doc.get("gcp_project")
    if project is not None and not (isinstance(project, str) and PROJECT.fullmatch(project)):
        raise ConfigError(f"review/{CONFIG}: gcp_project must be a Google Cloud project id")
    raw = doc.get("types", {})
    if not isinstance(raw, dict):
        raise ConfigError(f"review/{CONFIG}: types must be an object")
    for name in raw:
        if name not in types:
            raise ConfigError(
                f"review/{CONFIG}: unknown job type {name!r} (registered: {', '.join(types)})"
            )
    out: dict[str, TypeConfig] = {}
    for name, t in types.items():
        entry = raw.get(name, {})
        if not isinstance(entry, dict):
            raise ConfigError(f"review/{CONFIG}: types.{name} must be an object")
        bad = set(entry) - {"model", "prompt_version", "data_class"}
        if bad:
            raise ConfigError(
                f"review/{CONFIG}: types.{name}: unknown key(s) {', '.join(sorted(bad))}"
            )
        merged = {**asdict(t.defaults), **entry}
        for k in ("model", "prompt_version"):
            if not (isinstance(merged[k], str) and NAME.fullmatch(merged[k])):
                raise ConfigError(
                    f"review/{CONFIG}: types.{name}.{k} is 1 to 200 of A-Z a-z 0-9 . _ : / + @ -"
                )
        allowed = [c for c in t.data_classes if c in UPLOADABLE]  # never derived (ADR 0043)
        if merged["data_class"] not in allowed:
            raise ConfigError(
                f"review/{CONFIG}: types.{name}.data_class must be {' or '.join(allowed)}"
            )
        out[name] = TypeConfig(**merged)
    return RunnerConfig(broker_url.strip(), project, out)


@dataclass(frozen=True)
class PlannedStep:
    key: str
    label: str
    commands: list[list[str]]
    needs_token: bool


def steps_for(t: JobType, cfg: TypeConfig, s: Scope) -> list[PlannedStep]:
    """The type's prepare, then the shared steps (spec section 5's contract)."""
    scope = [
        "--data",
        str(s.data),
        "--chapter",
        s.chapter,
        "--scene",
        s.scene,
        "--job-type",
        t.name,
    ]
    enqueue = uv(
        "broker", "fleet-enqueue", "--manifest", str(s.folder / t.manifest), "--job-type", t.name,
        "--model", cfg.model, "--prompt-version", cfg.prompt_version, "--data-class", cfg.data_class,
        "--batch", f"{s.scene}-{t.name}", "--via-broker",
    )  # fmt: skip
    steps = [
        PlannedStep("prepare", t.prepare_label, t.prepare(s), False),
        PlannedStep("enqueue", "Enqueued", [enqueue], True),
        PlannedStep("wait", "Running", [uv("broker", "fleet-results", "wait", *scope)], True),
        PlannedStep(
            "fetch", "Fetch", [uv("broker", "fleet-results", "fetch", "--via-broker", *scope)], True
        ),
    ]
    if t.describe:  # Claude Code on the maintainer's machine: no broker, so no admin token
        cmd = uv("worker", "fleet-describe", "--data", str(s.data), "--scene", s.scene)
        steps.append(PlannedStep("describe", "Describe", [cmd], False))
    return steps


@dataclass
class StepState:
    key: str
    label: str
    status: str = "pending"  # pending | running | ok | failed
    summary: str = ""
    last: str = (
        ""  # the last output line; the reason shown when the step fails (never served otherwise)
    )
    last_err: str = ""  # the last stderr line: what a CLI says when it refuses


@dataclass
class Run:
    scene: str
    kind: str  # the job type's name
    label: str
    model: str
    prompt_version: str
    data_class: str
    steps: list[StepState]
    log: Path
    state: str = "running"  # running | done | failed
    message: str | None = None
    hint: str | None = None
    dead: list[dict] = field(default_factory=list)
    fetched: str | None = None
    total: int = 0
    added: int = 0
    uploaded: tuple[int, int] = (0, 0)
    fetched_done: int = 0
    last_done: int = 0
    last_activity: float = 0.0
    thread: threading.Thread | None = field(default=None, repr=False)
    lock: threading.Lock = field(
        default_factory=threading.Lock, repr=False
    )  # the run lock: all state above


# on_line(line, err): err is True for a line the child printed on stderr
OnLine = Callable[..., None]
Spawn = Callable[[list[str], Mapping[str, str], OnLine], int]


SHUTTING_DOWN = "fleet-review is shutting down: the step was not started"
CLOSED_RC = 125


class Children:
    """The children a Runner's spawn has started and not yet reaped: what Runner.close() kills at shutdown (M11).
    A child such as `fleet-results wait` polls for hours with the admin token in its environment; it must not
    outlive fleet-review. One lock guards the live set and the closing flag, so once close() has started no child
    is added (m-d): spawn refuses before Popen, and a child that started as close() ran is killed at once."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._live: set[subprocess.Popen] = set()
        self.closing = False

    def live(self) -> list[subprocess.Popen]:
        with self._lock:
            return list(self._live)

    def add(self, proc: subprocess.Popen) -> bool:
        """Register proc; False (not registered) once closing."""
        with self._lock:
            if self.closing:
                return False
            self._live.add(proc)
            return True

    def discard(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._live.discard(proc)

    def close(self) -> list[subprocess.Popen]:
        """Set the closing flag; the children live at that moment, for the caller to kill (outside the lock)."""
        with self._lock:
            self.closing = True
            return list(self._live)


def spawn(
    argv: list[str], env: Mapping[str, str], on_line: OnLine, *, children: Children | None = None
) -> int:
    """Run argv from the checkout; each output line goes to on_line(line, err) as it comes (err: from stderr).
    With `children`, the child is registered there while it runs, and nothing starts once it is closing."""
    if children is not None and children.closing:
        on_line(SHUTTING_DOWN, True)
        return CLOSED_RC
    try:
        proc = subprocess.Popen(
            argv,
            cwd=REPO,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            # POSIX: its own process group, so kill_tree can end the whole tree. Windows: taskkill /T walks it.
            start_new_session=sys.platform != "win32",
        )
    except OSError as e:
        on_line(f"could not start {Path(argv[0]).name}: {type(e).__name__}", True)
        return 127
    gate = threading.Lock()
    failures: list[BaseException] = []

    def pump(stream, is_err: bool) -> None:
        # An on_line that raises must not stop the draining: a pipe nobody reads blocks the child, and the run
        # would hang. Keep the first error, read to EOF, and raise it from spawn once the child has exited.
        for line in stream:
            if failures:
                continue
            try:
                with gate:
                    on_line(line.rstrip("\r\n"), is_err)
            except Exception as e:  # noqa: BLE001
                failures.append(e)
                kill_tree(proc)  # the run is failing: stop the child (and its children) now, by PID

    if children is not None and not children.add(proc):
        kill_tree(
            proc
        )  # close() ran between the check above and Popen: this child must not outlive the app
        with proc:
            proc.communicate()  # drain the pipes and reap it
        on_line(SHUTTING_DOWN, True)
        return CLOSED_RC
    try:
        with proc:
            readers = [
                threading.Thread(target=pump, args=(proc.stdout, False), daemon=True),
                threading.Thread(target=pump, args=(proc.stderr, True), daemon=True),
            ]
            for t in readers:
                t.start()
            for t in readers:
                t.join()
            code = proc.wait()
    finally:
        if children is not None:
            children.discard(proc)
    if failures:
        raise failures[0]
    return code


def scrubber(token: str | None, broker_url: str) -> Callable[[str], str]:
    """What a child's line becomes before it is parsed, logged or shown: the token as [redacted], and the broker's
    URL and host (a CLI's error sentence, such as check_url's, may name them) as [broker], case-insensitively."""
    host = urllib.parse.urlsplit(broker_url).hostname or ""
    names = [n for n in (broker_url.rstrip("/"), host) if n]
    pattern = re.compile("|".join(re.escape(n) for n in names), re.IGNORECASE) if names else None

    def scrub(line: str) -> str:
        if token:
            line = line.replace(token, "[redacted]")
        return pattern.sub("[broker]", line) if pattern else line

    return scrub


def _skipped_reason(stdout: list[str], scene: str) -> str | None:
    """fleet-segment shots prints one JSON report; a scene it skipped is listed with its reason."""
    try:
        doc = json.loads("\n".join(stdout))
    except ValueError:
        return None
    skipped = doc.get("skipped") if isinstance(doc, dict) else None
    for entry in skipped if isinstance(skipped, list) else []:
        if isinstance(entry, dict) and entry.get("scene") == scene:
            return f"{scene} skipped: {entry.get('reason', 'no reason given')}"
    return None


class Runner:
    def __init__(
        self,
        data: Path,
        *,
        env: Mapping[str, str] | None = None,
        spawn: Spawn = spawn,
        read_token: Callable[[str | None], str] = read_admin_token,
        clock: Callable[[], float] = time.monotonic,
        types: Mapping[str, JobType] | None = None,
    ) -> None:
        self.data = data
        self.env = dict(os.environ if env is None else env)
        self.children = Children()  # this runner's live children, killed by close()
        if spawn is globals()["spawn"]:  # the real spawn registers its children with this runner
            spawn = functools.partial(spawn, children=self.children)
        self.spawn, self.read_token, self.clock = spawn, read_token, clock
        self.types: dict[str, JobType] = dict(TYPES if types is None else types)
        self._log_lock = threading.Lock()  # one writer at a time to the run logs
        self._lock = threading.Lock()  # the table of runs; each Run has its own lock for its state
        self._runs: dict[str, Run] = {}  # by scene: one run per scene, whatever the type

    def start(self, scene: str, chapter: str, type_name: str) -> Run:
        """Start a run in a thread. KeyError for an unregistered type, ConfigError for a bad runner.json,
        ValueError for a scene id that is not a plain id, AlreadyRunning while this scene has a run going."""
        check_scene(scene)
        check_chapter(chapter)
        t = self.types[type_name]
        cfg = load_config(self.data, self.env, self.types)
        tc = cfg.types[type_name]
        scope = Scope(self.data, chapter, scene)
        plan = steps_for(t, tc, scope)
        with self._lock:
            current = self._runs.get(scene)
            if current is not None:
                with current.lock:
                    busy = current.state == "running"
            else:
                busy = False
            if busy:
                raise AlreadyRunning(f"{current.label} is already running for {scene}")
            steps = [StepState("token", "Signed in")] + [StepState(p.key, p.label) for p in plan]
            log = self.data / "review" / RUNS / f"{scene}.log"
            run = Run(
                scene, t.name, t.label, tc.model, tc.prompt_version, tc.data_class, steps, log
            )
            self._runs[scene] = run
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("", encoding="utf-8")  # a new run, a new log
        except OSError:
            pass  # the log is a convenience; the run goes on without it
        run.thread = threading.Thread(
            target=self._execute, args=(run, t, cfg, scope, plan), daemon=True, name=f"run-{scene}"
        )
        run.thread.start()
        return run

    def close(self) -> None:
        """At shutdown (the app's lifespan): kill every live child's whole tree, by PID (gcloud.kill_tree). Its
        run then fails on the exit code, as any killed step does. From here on no new child starts (m-d)."""
        for proc in self.children.close():
            kill_tree(proc)

    def _get(self, scene: str) -> Run | None:
        with self._lock:
            return self._runs.get(scene)

    def join(self, scene: str, timeout: float = 10.0) -> None:
        run = self._get(scene)
        if run is not None and run.thread is not None:
            run.thread.join(timeout)

    def _env(self, token: str | None, cfg: RunnerConfig) -> dict[str, str]:
        env = {k: v for k, v in self.env.items() if k != "FLEET_ADMIN_TOKEN"}
        env["FLEET_BROKER_URL"] = cfg.broker_url
        # live progress lines (a pipe is block-buffered otherwise) and UTF-8 on Windows pipes (not cp1252)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONUTF8"] = "1"
        if token is not None:
            env["FLEET_ADMIN_TOKEN"] = token
        return env

    @staticmethod
    def _fail(run: Run, step: StepState, message: str) -> None:
        with run.lock:
            step.status = "failed"
            run.message = message
            run.state = "failed"

    @staticmethod
    def _set(run: Run, step: StepState, status: str, summary: str | None = None) -> None:
        with run.lock:
            step.status = status
            if summary is not None:
                step.summary = summary

    def _execute(
        self, run: Run, t: JobType, cfg: RunnerConfig, scope: Scope, plan: list[PlannedStep]
    ) -> None:
        current = run.steps[0]
        try:
            self._set(run, current, "running")
            try:
                token = self.read_token(cfg.gcp_project)
            except TokenError as e:
                self._fail(run, current, str(e))
                return
            self._set(run, current, "ok", "Secret Manager")
            scrub = scrubber(token, cfg.broker_url)
            for step, planned in zip(run.steps[1:], plan, strict=True):
                current = step
                self._set(run, step, "running")
                if step.key == "wait":
                    with run.lock:
                        run.last_activity, run.last_done = self.clock(), 0
                env = self._env(token if planned.needs_token else None, cfg)
                for argv in planned.commands:
                    out: list[str] = []  # this command's stdout, for a prepare that prints a report

                    def on_line(line: str, err: bool = False, step=step, out=out) -> None:
                        self._line(run, step, line, err, scrub)
                        if step.key == "prepare" and not err:
                            out.append(scrub(line))

                    rc = self.spawn(argv, env, on_line)
                    if rc == DESCRIBE_LIMIT_EXIT and step.key == "describe":
                        step.summary = DESCRIBE_LIMIT
                        self._fail(run, step, DESCRIBE_LIMIT)
                        return
                    if rc != 0:
                        with run.lock:
                            last = step.last_err or step.last or f"exit {rc}"
                        self._fail(run, step, f"{step.label}: {last}")
                        return
                    if step.key == "prepare" and (why := _skipped_reason(out, scope.scene)):
                        self._fail(run, step, f"{step.label}: {why}")
                        return
                if not self._finish(run, t, scope, step):
                    return
            with run.lock:
                if run.dead:
                    run.message = f"{len(run.dead)} job(s) dead: requeue them, then press Run again"
                    run.state = "failed"
                else:
                    run.state = "done"
        except Exception as e:  # noqa: BLE001 - a runner bug must not leave the scene locked
            self._fail(run, current, f"the runner stopped: {type(e).__name__}")

    def _line(
        self, run: Run, step: StepState, line: str, err: bool, scrub: Callable[[str], str]
    ) -> None:
        line = scrub(line)
        with run.lock:
            self._parse(run, step, line, err)
        try:  # outside the run lock: the panel's polls must not wait for a disk (or a virus scanner)
            with self._log_lock, run.log.open("a", encoding="utf-8") as f:
                f.write(f"[{step.key}{' err' if err else ''}] {line}\n")
        except OSError:
            pass

    def _parse(self, run: Run, step: StepState, line: str, err: bool) -> None:
        step.last = line
        if err:
            step.last_err = line
            return  # the counts and ids come from stdout only
        if step.key == "enqueue":
            if m := _UPLOADED.match(line):
                run.uploaded = (int(m[1]), int(m[2]))
            elif m := _ADDED.match(line):
                run.added = int(m[1])
        elif step.key == "wait":
            if m := _PROGRESS.match(line):
                done, leased, queued, dead = (int(x) for x in m.groups())
                step.summary = f"{done} done · {leased} leased · {queued} queued · {dead} dead"
                now = self.clock()
                if leased or done > run.last_done:
                    run.last_activity = now
                run.last_done = done
                quiet = queued and not leased and now - run.last_activity >= QUIET_SECONDS
                run.hint = (
                    f"Nothing leased for {QUIET_SECONDS / 60:.0f} min: "
                    f"is a {run.data_class} worker running?"
                    if quiet
                    else None
                )
            elif (m := _DEAD.match(line)) and m[1] not in {d["job_id"] for d in run.dead}:
                run.dead.append({"job_id": m[1], "attempts": int(m[2])})
        elif step.key == "fetch" and (m := _fetched(run.scene).match(line)):
            run.fetched_done = int(m[1])

    def _finish(self, run: Run, t: JobType, scope: Scope, step: StepState) -> bool:
        """The step's summary once its commands exited 0; False (and the run failed) if its output is unusable."""
        summary: str | None = None
        if step.key == "prepare":
            try:
                total = len(t.ids(scope.folder / t.manifest))
            except (OSError, ValueError, IndexError):
                total = 0
            with run.lock:
                run.total = total
            if total == 0:
                self._fail(
                    run,
                    step,
                    f"{step.label}: no manifest rows for {scope.scene} "
                    "(is it confirmed? the log has the output)",
                )
                return False
            summary = f"{total} {t.noun}"
        elif step.key == "enqueue":
            with run.lock:
                up, already = run.uploaded
                summary = f"{run.added} jobs · {up} uploaded · {already} already there"
        elif step.key == "wait":
            with run.lock:
                run.hint = None
        elif step.key == "fetch":
            with run.lock:
                summary = f"{run.fetched_done} of {run.total} fetched"
                run.fetched = summary
        self._set(run, step, "ok", summary)
        return True

    def disk_state(self, scene: str, t: JobType) -> str:
        """After a restart: done when every current manifest item has a result made by the configured model and
        prompt version (final review M7: a prompt-version bump makes the scene "not run" again), else none. A
        runner.json that cannot be read cannot say which version counts, so nothing is done. The input hash is
        not compared here: fetch checks it, and keeps only results for the current manifest."""
        done, total = self.disk_counts(scene, t)
        return "done" if total and done == total else "none"

    def disk_counts(self, scene: str, t: JobType) -> tuple[int, int]:
        """(results made by the configured model and prompt version, manifest items), by disk_state's rule."""
        check_scene(scene)
        folder = self.data / scene
        try:
            ids = t.ids(folder / t.manifest)
        except (OSError, ValueError, IndexError):
            return 0, 0
        try:
            want = load_config(self.data, self.env, self.types, need_url=False).types[t.name]
        except (OSError, ConfigError, KeyError):
            return 0, len(ids)

        def made_by_config(path: Path) -> bool:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            return (
                isinstance(doc, dict)
                and doc.get("model") == want.model
                and doc.get("prompt_version") == want.prompt_version
            )

        return sum(made_by_config(folder / t.results / f"{i}.json") for i in ids), len(ids)

    def busy(self) -> list[str]:
        """The scenes with a run going."""
        with self._lock:
            runs = list(self._runs.values())
        out = []
        for run in runs:
            with run.lock:
                if run.state == "running":
                    out.append(run.scene)
        return sorted(out)

    def snapshot(self, scene: str, type_name: str) -> dict:
        """What the panel and the chapter dots show; never the token, never raw output."""
        check_scene(scene)
        t = self.types[type_name]
        run = self._get(scene)
        base = {"type": t.name, "label": t.label, "results": f"{scene}/{t.results}/"}
        if run is None or run.kind != type_name:
            return base | {
                "state": self.disk_state(scene, t),
                "model": None,
                "prompt_version": None,
                "steps": [],
                "dead": [],
                "hint": None,
                "message": None,
                "fetched": None,
            }
        with run.lock:
            return base | {
                "state": run.state,
                "model": run.model,
                "prompt_version": run.prompt_version,
                "steps": [
                    {"key": s.key, "label": s.label, "status": s.status, "summary": s.summary}
                    for s in run.steps
                ],
                "dead": [dict(d) for d in run.dead],
                "hint": run.hint,
                "message": run.message,
                "fetched": run.fetched,
            }

    def requeue(self, scene: str, type_name: str, job_id: str) -> None:
        """POST /jobs/{id}/requeue through `fleet-enqueue --requeue`, for a dead job of this scene's last run
        only. The token is read again (it is never kept). The run's state changes under its lock. A second call
        for the same job (a double click) that finds it already cleared returns without a second change."""
        check_scene(scene)
        run = self._get(scene)
        self._check_dead(run, type_name, job_id)
        cfg = load_config(self.data, self.env, self.types)
        token = self.read_token(cfg.gcp_project)
        lines: list[str] = []
        errs: list[str] = []

        scrub = scrubber(token, cfg.broker_url)

        def on_line(line: str, err: bool = False) -> None:
            line = scrub(line)
            lines.append(line)
            if err:
                errs.append(line)

        rc = self.spawn(
            uv("broker", "fleet-enqueue", "--requeue", job_id), self._env(token, cfg), on_line
        )
        if rc != 0:
            # stderr has the reason; stdout's last line is only the "0/1 requeued" summary
            raise RequeueFailed((errs or lines or [f"fleet-enqueue exit {rc}"])[-1])
        with run.lock:
            if job_id not in {d["job_id"] for d in run.dead}:
                return  # a double click: the first call cleared it and said so
            run.dead = [d for d in run.dead if d["job_id"] != job_id]
            run.message = "Requeued: press Run again to wait for it and fetch the results"

    @staticmethod
    def _check_dead(run: Run | None, type_name: str, job_id: str) -> None:
        if run is None:
            raise LookupError("that job is not dead in this scene's last run")
        with run.lock:
            if (
                run.kind != type_name
                or run.state == "running"
                or job_id not in {d["job_id"] for d in run.dead}
            ):
                raise LookupError("that job is not dead in this scene's last run")
