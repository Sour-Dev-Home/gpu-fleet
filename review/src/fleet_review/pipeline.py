"""Run a chapter's steps from fleet-review, video to export (ADR 0110).

The nine steps and their commands are fixed here, in code: a request names a step, never a command. Each command is a
CLI the maintainer can also run by hand. One step runs at a time, over all chapters: every one of them is heavy on
something (the CPU, the GPU, the Claude subscription). Whether a step is done is read from disk (pipeline_state);
only its time and how it last ended are saved, in <data>/review/pipeline/<chapter>.json.

What the API shows is parsed counts and ids plus one failure line, as for a scene's run (ADR 0069). Raw output goes to
<data>/review/runs/<chapter>.<step>.log: local, never served, the admin token redacted.
"""

import functools
import hashlib
import json
import math
import os
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import listen, pipeline_state
from .gcloud import TokenError, kill_tree, read_admin_token
from .pipeline_state import PIPELINE
from .runner import (
    _DEAD,
    _PROGRESS,
    DESCRIBE_LIMIT,
    DESCRIBE_LIMIT_EXIT,
    PASS1,
    QUIET_SECONDS,
    REPO,
    RUNS,
    AlreadyRunning,
    Children,
    RunnerConfig,
    Scope,
    load_config,
    scrubber,
    spawn,
    steps_for,
    uv,
)

HOOK = "::progress "  # fleet_segment.progress and fleet_worker.progress
LIMITS_HOOK = (
    "::limits "  # fleet_worker.limits: the subscription's 5-hour and weekly readings (ADR 0111)
)
RESTARTED = "fleet-review was closed while this ran. What finished is kept."
STEPS = (
    ("video", "Add video", "videos"),
    ("scenes", "Find scenes", "scenes"),
    ("borders", "Confirm borders", "scenes and leftovers settled"),
    ("pass1", "Pass 1", "shots read"),
    ("describe", "Describe shots", "shots described"),
    ("cast", "Cast and names", "characters"),
    ("pass2", "Pass 2", "scenes written"),
    ("review", "Review and listen", "scenes reviewed"),
    ("export", "Export", "scenes exported"),
)
LABELS = {key: label for key, label, _ in STEPS}
# a command that does two things in a row names each in its hook lines
HOOK_PHASES = {"transcribe": "Listening", "place": "Placing scenes"}
MACHINE = ("scenes", "pass1", "describe", "cast", "pass2", "export")


class NotReady(Exception):
    """The step cannot start now; the message says what it waits for."""


@dataclass(frozen=True)
class Command:
    argv: list[str]
    scene: str | None = None
    token: bool = False
    ok: tuple[int, ...] = (0,)
    go_on: bool = False  # exit 1 fails the step only after the commands behind it have run
    requeues: bool = (
        False  # puts the last run's dead jobs back; until it has run they are remembered
    )
    # what the output says was left out, "<scene>: <reason>" each: these commands exit 0 all the same
    left_out: Callable[[list[str]], list[str]] | None = None
    # asked when its turn comes: the scenes to give with --scene; none, and the command does not run. NotReady fails
    # the step
    only: Callable[[], tuple[str, ...]] | None = None
    writes: bool = (
        False  # `only` names the scenes written: the run records their inputs and no others
    )


def _uncut(out: list[str]) -> list[str]:
    """The scenes `fleet-segment shots` skipped, from the JSON report it prints."""
    try:
        skipped = json.loads("\n".join(out))["skipped"]
        return [f"{s['scene']}: {s['reason']}" for s in skipped]
    except (ValueError, KeyError, TypeError):
        return []


_LEFT_OUT = re.compile(r"(\S+): (?:skipped|failed):? ?(.*)")


def _with_jobs(items: list[dict], jobs: dict) -> list[dict]:
    """Pass 1's shots as read by a worker, whether or not their files are here yet."""
    return [{**i, "done": max(i["done"], min(i["total"], jobs.get(i["scene"], 0)))} for i in items]


def _cuts(data: Path, scenes) -> dict[str, str | None]:
    """Which cut of each scene its saved count belongs to: the shot list's hash, None without one."""
    out = {}
    for s in scenes:
        try:
            out[s] = hashlib.sha256((data / s / PASS1.manifest).read_bytes()).hexdigest()
        except OSError:
            out[s] = None
    return out


def _still(data: Path, jobs: dict, cuts: dict) -> dict:
    """The counts whose scene is still cut as it was when they were made; new shots have been read by nothing."""
    now = _cuts(data, jobs)
    return {s: n for s, n in jobs.items() if s in cuts and cuts[s] == now[s]}


def _unwritten(scenes: list[str], out: list[str]) -> list[str]:
    """The scenes `fleet-pass2 run` skipped or failed, from its one line per scene. `scenes`: those it should write."""
    found = [_LEFT_OUT.fullmatch(line) for line in out]
    return [f"{m[1]}: {m[2] or 'no reason given'}" for m in found if m and m[1] in scenes]


def _shut_says(shut: dict) -> str:
    return f"{shut['scene']} {shut['why']}" if shut["scene"] else shut["why"]


HOUR_S = 3600
WINDOW_S = {"five_hour": 5 * HOUR_S, "seven_day": 7 * 24 * HOUR_S}


def _num(x) -> bool:
    # an integer is always finite, and one too long for a float makes isfinite raise
    return (
        isinstance(x, int) and not isinstance(x, bool) or isinstance(x, float) and math.isfinite(x)
    )


def _windows(text: str) -> dict[str, dict]:
    """A `::limits` line's two windows, each only if sound: the worker's reading is checked here again, since a line
    from a command is no more trusted than Claude's output. Utilization 0 to 1, a reset in epoch seconds, a status
    string or none. Nothing else is kept."""
    try:
        doc = json.loads(text)
    except ValueError:
        return {}
    out = {}
    for key in WINDOW_S:
        w = doc.get(key) if isinstance(doc, dict) else None
        if not isinstance(w, dict):
            continue
        used, reset, status = w.get("utilization"), w.get("resetsAt"), w.get("status")
        if (
            _num(used)
            and 0 <= used <= 1
            and _num(reset)
            and reset > 0
            and (status is None or isinstance(status, str))
        ):
            out[key] = {"utilization": used, "resetsAt": reset, "status": status or "allowed"}
    return out


@dataclass(frozen=True)
class Phase:
    label: str
    commands: list[Command]
    count: str = (
        # what moves the bar: "hook" lines, the broker's "jobs", the files on "disk", or "written": hook lines of a
        # run over part of the chapter, counted with the scenes already written
        "disk"
    )


@dataclass
class ChapterRun:
    chapter: str
    step: str
    phases: list[Phase]
    log: Path
    started: float
    base: int  # what was done before this run, so the time left is not flattered by it
    children: Children = field(default_factory=Children)
    phase: Phase | None = None
    label: str = "Starting"
    phase_started: float = 0.0
    hook: tuple[int, int] = (0, 0)
    item: str = ""
    jobs: dict[str, int] = field(default_factory=dict)  # scene -> jobs done, from the broker
    cuts: dict[str, str | None] = field(default_factory=dict)  # scene -> the cut that count is of
    dead: list[str] = field(
        default_factory=list
    )  # from the last run until requeued, then this one's
    inputs: dict[str, str] = field(default_factory=dict)  # pass 2: what each scene was written from
    passed: set[str] = field(default_factory=set)  # pass 2: scenes it has gone past
    left_out: set[str] = field(default_factory=set)  # pass 2: of those, the ones it did not write
    limits: dict[str, dict] = field(
        default_factory=dict
    )  # this run's latest 5-hour and weekly readings, checked
    last_activity: float = 0.0
    hint: str | None = None
    state: str = "running"  # running | done | failed | stopped
    message: str | None = None
    last_err: str = ""
    last: str = ""
    stopped: bool = False
    thread: threading.Thread | None = field(default=None, repr=False)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


def _time_left(elapsed: float, base: int, done: int, total: int) -> int | None:
    """At the pace so far. None until two items are in: one item's pace says little."""
    if done - base < 2 or total <= done:
        return None
    return round(elapsed / (done - base) * (total - done))


class ChapterRunner:
    def __init__(
        self,
        data: Path,
        table: Path | None,
        facts: Callable[[str], dict[str, pipeline_state.Fact]],
        *,
        env: Mapping[str, str] | None = None,
        spawn: Callable[..., int] = spawn,
        read_token: Callable[[str | None], str] = read_admin_token,
        clock: Callable[[], float] = time.monotonic,
        busy: Callable[[], list[str]] = list,
        wall: Callable[[], float] = time.time,
        after: Callable[[str, str], None] | None = None,
    ) -> None:
        """`busy`: scenes the scene runner is working on. `after(chapter, step)`: called when a step ends well."""
        self.data, self.table, self.facts = data, table, facts
        self.env = dict(os.environ if env is None else env)
        self.spawn, self.read_token, self.clock = spawn, read_token, clock
        self.busy, self.after, self.wall = busy, after, wall
        self._lock = threading.Lock()  # _run, and the saved files
        self._run: ChapterRun | None = None

    # ---- what is saved ----
    def _saved(self, chapter: str) -> dict:
        return pipeline_state._doc(self.data / "review" / PIPELINE / f"{chapter}.json")

    def _save(self, chapter: str, step: str, **values) -> None:
        with self._lock:
            doc = self._saved(chapter)
            old = doc.get(step)
            doc[step] = {**(old if isinstance(old, dict) else {}), **values}
            try:
                listen.write_json_atomic(self.data / "review" / PIPELINE / f"{chapter}.json", doc)
            except OSError:
                pass  # the times are a convenience; the files on disk say what is done

    # ---- what each step runs ----
    def _phases(self, chapter: str, step: str, cfg: RunnerConfig | None, dead: list[str]) -> list[Phase]:  # fmt: skip
        data = str(self.data)
        export = Command(uv("review", "fleet-review", "export", "--data", data))
        if step == "export":
            return [Phase("Writing the files", [export])]
        facts = self.facts(chapter)
        if step == "describe":
            return [
                Phase("Describing", [
                    Command(uv("worker", "fleet-describe", "--data", data, "--scene", i["scene"]),
                            scene=i["scene"], go_on=True)
                    for i in facts["describe"].items if i["done"] < i["total"]
                ])
            ]  # fmt: skip
        if step == "pass1":
            assert cfg is not None
            scenes = [
                i["scene"] for i in facts["pass1"].items if not i["total"] or i["done"] < i["total"]
            ]
            tc = cfg.types[PASS1.name]
            plans = {
                s: {p.key: p for p in steps_for(PASS1, tc, Scope(self.data, chapter, s))}
                for s in scenes
            }

            def each(key: str, go_on: bool = False) -> list[Command]:
                return [
                    Command(argv, scene=s, token=plans[s][key].needs_token, go_on=go_on)
                    for s in scenes
                    for argv in plans[s][key].commands
                ]

            only = [x for s in scenes for x in ("--scene", s)]
            cut = uv("segmenter", "fleet-segment", "shots", "--data", data, "--chapter", chapter, *only)  # fmt: skip
            # the same batch gives the same job ids, so a dead job stays dead until it is put back
            # exit 1: one was no longer dead (requeued elsewhere). A job still dead is reported by the wait again
            again = [
                Command(
                    uv("broker", "fleet-enqueue", *(x for d in dead for x in ("--requeue", d))),
                    token=True,
                    ok=(0, 1),
                    requeues=True,
                )
            ]
            # one scene's cancelled jobs must not keep the other scenes' results from coming home
            return [
                Phase("Cutting shots", [export, Command(cut, left_out=_uncut)], "hook"),
                Phase("Uploading", each("enqueue") + (again if dead else [])),
                Phase("Reading shots", each("wait", go_on=True), "jobs"),
                Phase("Fetching results", each("fetch", go_on=True)),
            ]
        if self.table is None:
            raise NotReady("no script table: start fleet-review with --table")
        table = ["--table", str(self.table)]
        if step == "scenes":
            source = pipeline_state.source_of(self.data, chapter)
            if source is None:
                raise NotReady("the chapter's video is not in the data folder")
            argv = uv("segmenter", "fleet-segment", "run", "--data", data, "--chapter", chapter, "--source", str(source), *table)  # fmt: skip
            at = argv.index("fleet-segment")
            return [Phase("Listening", [Command([*argv[:at], "--extra", "transcribe", *argv[at:]])], "hook")]  # fmt: skip
        if step == "cast":
            more = []
            for flag, path in (("--evt-dir", self.data / "evt"), ("--lore", self.data / "lore" / "tribes.json")):  # fmt: skip
                if path.exists():
                    more += [flag, str(path)]
            argv = uv("worker", "fleet-pass2", "bible", "--data", data, "--chapter", chapter, *table, *more)  # fmt: skip
            lore = argv.index("--lore") if "--lore" in argv else len(argv)
            seen = [*argv[:lore], "--seen", "--movies"]
            # exit 3: some speakers were skipped; their cards are there for the reviewer to write
            return [
                Phase("Preparing", [export]),
                Phase("Drafting the cast", [Command(argv, ok=(0, 3))], "hook"),
                # whatever happens here the draft is ready; the Cast row names a movie with no answer (_cast)
                Phase("Looking for silent characters", [Command(seen, ok=(0, 1, 3))]),
            ]
        assert step == "pass2"
        argv = uv("worker", "fleet-pass2", "run", "--data", data, "--chapter", chapter, *table)
        told = [i["scene"] for i in facts["pass2"].items]

        # ADR 0151: only the scenes the page counts as still to write, the set its gate checked. Without --scene the
        # worker would also rewrite a written scene whose key changed
        def to_write() -> tuple[str, ...]:
            fact = self.facts(chapter)["pass2"]
            found = tuple(i["scene"] for i in fact.items if i["done"] < i["total"])
            if found and fact.shut:  # it can have shut since Start
                raise NotReady(_shut_says(fact.shut))
            return found

        write = Command(argv, left_out=functools.partial(_unwritten, told), only=to_write, writes=True)  # fmt: skip
        # ADR 0145: movie cues where what they name is on screen. Whatever happens the texts are ready for review; a
        # movie with no record is named in the Pass 2 row (pipeline_state)
        # only scenes that need it and hold no saved review: timing changes pass2.json (pipeline_state.to_time)
        timing = Command(uv("worker", "fleet-pass2", "timing", "--data", data, "--chapter", chapter, *table), ok=(0, 1, 3),
                         only=lambda: self.facts(chapter)["pass2"].to_time)  # fmt: skip
        return [Phase("Preparing", [export]), Phase("Writing", [write], "written"),
                Phase("Timing cues", [timing], "hook")]  # fmt: skip

    # ---- start and stop ----
    def start(self, chapter: str, step: str) -> None:
        """KeyError for a step no machine runs, NotReady or AlreadyRunning when it may not start, ConfigError for a
        bad runner.json or no broker URL (pass 1 only)."""
        if step not in MACHINE:
            raise KeyError(step)
        with self._lock:
            self._refuse_if_busy()
        row = next(s for s in self.snapshot(chapter)["steps"] if s["key"] == step)
        if row["status"] not in ("ready", "failed", "stopped"):
            why = {"done": "is already done", "yours": "waits for you"}
            raise NotReady(f"{row['label']} {why.get(row['status'], 'waits for the step before it')}")  # fmt: skip
        if shut := row["shut"]:
            raise NotReady(_shut_says(shut))
        cfg = load_config(self.data, self.env) if step == "pass1" else None
        saved = self._saved(chapter).get(step)
        dead = saved.get("dead") if isinstance(saved, dict) else None
        dead = list(dead) if isinstance(dead, list) else []
        phases = self._phases(chapter, step, cfg, dead)
        log = self.data / "review" / RUNS / f"{chapter}.{step}.log"
        run = ChapterRun(chapter, step, phases, log, self.clock(), row["done"], dead=dead)
        if (
            step == "pass1"
        ):  # taken up again: what was read stays read, but not for a scene cut anew
            run.jobs = {i["scene"]: i["done"] for i in row["items"] if i["total"] and i["done"]}
            run.cuts = _cuts(self.data, run.jobs)
        if (
            step == "pass2"
        ):  # read before the run, so a change made while it writes is not taken as read
            scenes = [i["scene"] for i in row["items"]]
            run.inputs = {s: pipeline_state.pass2_inputs(self.data, chapter, s) for s in scenes}
        with self._lock:
            self._refuse_if_busy()  # two clicks at once: the second one finds the first
            self._run = run
        self._save(chapter, step, status="running", message=None)
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text("", encoding="utf-8")
        except OSError:
            pass
        run.thread = threading.Thread(
            target=self._execute, args=(run, cfg), daemon=True, name=f"chapter-{chapter}-{step}"
        )
        run.thread.start()

    def _refuse_if_busy(self) -> None:
        if why := self.going():
            raise AlreadyRunning(why)
        if scenes := self.busy():
            raise AlreadyRunning(f"a run is going for {', '.join(scenes)}")

    def going(self) -> str | None:
        """What runs now, in words."""
        run = self.running()
        return f"{LABELS[run.step]} is running for {run.chapter}" if run is not None else None

    def running(self) -> ChapterRun | None:
        run = self._run
        if run is None:
            return None
        with run.lock:
            return run if run.state == "running" else None

    def stop(self, chapter: str, step: str) -> None:
        """End the running step's whole child tree. Pass 1 jobs already queued stay queued: Start waits for them."""
        run = self.running()
        if run is None or (run.chapter, run.step) != (chapter, step):
            raise LookupError("that step is not running")
        self._end(run)

    def _end(self, run: ChapterRun) -> None:
        with run.lock:
            run.stopped = True
        for (
            proc
        ) in run.children.close():  # its own registry: a child starting right now is killed too
            kill_tree(proc)

    def close(self) -> None:
        """At shutdown. A step cut off here reads as stopped the next time."""
        if (run := self.running()) is not None:
            self._end(run)

    def join(self, timeout: float = 10.0) -> None:
        if self._run is not None and self._run.thread is not None:
            self._run.thread.join(timeout)

    # ---- running ----
    def _execute(self, run: ChapterRun, cfg: RunnerConfig | None) -> None:
        state, message = "failed", None
        try:
            state, message = self._work(run, cfg)
        except TokenError as e:
            message = str(e)
        except Exception as e:  # noqa: BLE001 - a bug here must not leave the chapter locked
            message = f"the runner stopped: {type(e).__name__}"
        if run.stopped:
            state, message = "stopped", "Stopped. What finished is kept."
        saved = self._saved(run.chapter).get(run.step)
        before = saved.get("seconds", 0) if isinstance(saved, dict) else 0
        seconds = round(before + self.clock() - run.started, 1)
        message = self._private(message) if message else None
        more = {}
        if run.step == "pass1":
            more |= {"jobs": run.jobs, "cuts": run.cuts}
        if (
            run.inputs
        ):  # a run that ended early keeps what it wrote; the next one goes on from there
            old = saved.get("inputs") if isinstance(saved, dict) else None
            wrote = run.inputs if state == "done" else {s: run.inputs[s] for s in run.passed - run.left_out}  # fmt: skip
            more["inputs"] = {**(old if isinstance(old, dict) else {}), **wrote}
        self._save(run.chapter, run.step, status=state, message=message, seconds=seconds, dead=run.dead, **more)  # fmt: skip
        with run.lock:
            run.state, run.message = state, message
        if state == "done" and self.after is not None:
            self.after(run.chapter, run.step)

    def _private(self, message: str) -> str:
        """A command's own error line, without this PC's folders: an uncaught error names the whole path."""
        for folder, name in ((self.data, "[data]"), (REPO, "[repo]"), (Path.home(), "[home]")):
            for shown in {repr(str(folder))[1:-1], str(folder), folder.as_posix()}:
                message = re.sub(re.escape(shown), name, message, flags=re.IGNORECASE)
        return message

    def _work(self, run: ChapterRun, cfg: RunnerConfig | None) -> tuple[str, str | None]:
        token = None
        if any(c.token for p in run.phases for c in p.commands):
            assert cfg is not None
            token = self.read_token(cfg.gcp_project)
        scrub = scrubber(token, cfg.broker_url) if cfg is not None else lambda line: line
        late: dict[str | None, str] = {}
        for phase in run.phases:
            with run.lock:
                run.phase, run.label, run.phase_started = phase, phase.label, self.clock()
                run.hook, run.item, run.hint = (0, 0), "", None
                run.last_activity = run.phase_started
            for cmd in phase.commands:
                with run.lock:
                    if run.stopped:
                        return "stopped", None
                    run.item, run.last, run.last_err = cmd.scene or "", "", ""

                out: list[str] = []  # kept only for a command whose output says what it left out

                def on_line(line: str, err: bool = False, cmd=cmd, out=out) -> None:
                    line = scrub(line)
                    self._line(run, cmd, line, err)
                    if (
                        cmd.left_out is not None
                        and not err
                        and not line.startswith((HOOK, LIMITS_HOOK))
                    ):
                        out.append(line)

                argv = cmd.argv
                if cmd.only is not None:
                    try:
                        found = cmd.only()
                    except NotReady as e:
                        return "failed", str(e)
                    if cmd.writes:
                        with run.lock:
                            run.inputs = {
                                s: run.inputs.get(s)
                                or pipeline_state.pass2_inputs(self.data, run.chapter, s)
                                for s in found
                            }
                    if not found:
                        continue
                    argv = [*argv, *(x for s in found for x in ("--scene", s))]
                rc = self.spawn(argv,self._env(cfg, token if cmd.token else None), on_line, children=run.children)  # fmt: skip
                if cmd.requeues and rc in cmd.ok:
                    run.dead = []
                missing = cmd.left_out(out) if cmd.left_out is not None else []
                if rc in cmd.ok and not missing:
                    continue
                if rc == DESCRIBE_LIMIT_EXIT and run.step in ("describe", "pass2"):
                    return "failed", DESCRIBE_LIMIT
                if missing:
                    return "failed", "; ".join(missing)
                with run.lock:
                    why = run.last_err or run.last or f"exit {rc}"
                why = f"{cmd.scene}: {why}" if cmd.scene else why
                if not (cmd.go_on and rc == 1):
                    return "failed", why
                late.setdefault(cmd.scene, why)  # a scene's first reason is the cause of its next
        if late:
            return "failed", "; ".join(late.values())
        if run.dead:
            return "failed", f"{len(run.dead)} job(s) failed on every try."
        return "done", None

    def _env(self, cfg: RunnerConfig | None, token: str | None) -> dict[str, str]:
        env = {k: v for k, v in self.env.items() if k != "FLEET_ADMIN_TOKEN"}
        env |= {"PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1", "FLEET_PROGRESS": "1"}
        if cfg is not None:
            env["FLEET_BROKER_URL"] = cfg.broker_url
        if token is not None:
            env["FLEET_ADMIN_TOKEN"] = token
        return env

    def _line(self, run: ChapterRun, cmd: Command, line: str, err: bool) -> None:
        with run.lock:
            if not err and line.startswith(HOOK):
                self._hook(run, line)
                return  # counts, not log lines
            if not err and line.startswith(LIMITS_HOOK):
                run.limits = _windows(line[len(LIMITS_HOOK) :]) or run.limits
                return  # a reading, not a log line
            if err:
                run.last_err = line if line.strip() else run.last_err
            else:
                run.last = line
                self._jobs(run, cmd, line)
                if run.inputs and (m := _LEFT_OUT.fullmatch(line)):
                    run.left_out.add(m[1])
        try:
            with run.log.open("a", encoding="utf-8") as f:
                f.write(f"[{cmd.scene or run.step}{' err' if err else ''}] {line}\n")
        except OSError:
            pass

    def _hook(self, run: ChapterRun, line: str) -> None:
        try:
            doc = json.loads(line[len(HOOK) :])
            done, total, item = int(doc["done"]), int(doc["total"]), str(doc["item"])
        except (ValueError, KeyError, TypeError):
            return
        if run.phase is None or run.phase.count not in ("hook", "written"):
            return  # counted from the files; its items are shots, and the command's scene says more
        if run.item in run.inputs and run.item != item:
            run.passed.add(run.item)
        run.hook = (done, total)
        label = HOOK_PHASES.get(str(doc.get("step")), run.label)
        if label != run.label:
            run.label, run.phase_started = label, self.clock()
        if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", item):  # an id; anything else is not shown
            run.item = item

    def _jobs(self, run: ChapterRun, cmd: Command, line: str) -> None:
        if run.phase is None or run.phase.count != "jobs" or cmd.scene is None:
            return
        if m := _PROGRESS.match(line):
            done, leased, queued, _ = (int(x) for x in m.groups())
            now = self.clock()
            if leased or done > run.jobs.get(cmd.scene, 0):
                run.last_activity = now
            run.jobs[cmd.scene] = done
            run.cuts |= _cuts(self.data, [cmd.scene])
            quiet = queued and not leased and now - run.last_activity >= QUIET_SECONDS
            run.hint = (
                "No worker has taken a shot for 5 minutes. Is one running?" if quiet else None
            )
        elif (m := _DEAD.match(line)) and m[1] not in run.dead:
            run.dead.append(m[1])

    # ---- what the page polls ----
    def snapshot(self, chapter: str) -> dict:
        # in this order: a step that ends in between is then seen running, or ended with the files it left
        run = self.running()
        saved = self._saved(chapter)
        facts = self.facts(chapter)
        here = run if run is not None and run.chapter == chapter else None
        rows, open_ = [], True  # open_: every step before this one is done
        for key, label, unit in STEPS:
            fact = facts.get(key) or pipeline_state.Fact(0, 0)
            last = saved.get(key)
            last = last if isinstance(last, dict) else {}
            row = {"key": key, "label": label, "unit": unit, "done": fact.done, "total": fact.total,
                   "items": [dict(i) for i in fact.items], "url": None, "message": fact.note,
                   "seconds": last.get("seconds"), "phase": None, "item": None, "left": None,
                   "tokens": self._tokens(chapter, key, fact), "limits": None}  # fmt: skip
            if here is not None and here.step == key:
                row |= {"status": "running", "message": None, **self._live(here, row)}
                row["limits"] = self._limits(here)
            elif fact.complete:
                row |= {"status": "done", "url": fact.url}
            elif not open_:
                row |= {"status": "waiting", "message": None}
            elif fact.url is not None:
                row |= {"status": "yours", "url": fact.url}
            elif key == "video" and fact.note:  # it had one; only putting the file back helps
                row |= {"status": "failed"}
            elif last.get("status") in ("failed", "stopped"):
                row |= {"status": last["status"], "message": last.get("message")}
                if key == "pass1" and isinstance(last.get("jobs"), dict):
                    jobs = _still(self.data, last["jobs"], last.get("cuts") or {})
                    row["items"] = _with_jobs(row["items"], jobs)
                    row["done"] = sum(i["done"] for i in row["items"])
            elif last.get("status") == "running":  # saved as running, but nothing runs
                row |= {"status": "stopped", "message": RESTARTED}
            elif last.get("status") == "done":  # it ended well and still left something out
                row |= {"status": "ready", "message": fact.note or "The last run left some out."}
            else:
                row |= {"status": "ready"}
            # ADR 0151: it could start but for this; the reason line beside Start says it and links the scene
            row["shut"] = fact.shut if row["status"] in ("ready", "failed", "stopped") else None
            open_ = open_ and row["status"] == "done"
            rows.append(row)
        busy = None
        if run is not None and here is None:
            busy = f"{LABELS[run.step]} is running for {run.chapter}."
        elif run is None and (scenes := self.busy()):
            busy = f"A run is going for {', '.join(scenes)}."
        return {"chapter": chapter, "busy": busy, "steps": rows}

    def _tokens(self, chapter: str, key: str, fact: pipeline_state.Fact) -> int | None:
        """What a Claude step has spent on the chapter, from its files (ADR 0111). None for any other step."""
        if key == "describe":
            return pipeline_state.describe_tokens(self.data, [i["scene"] for i in fact.items])
        if key == "pass2":
            return pipeline_state.pass2_tokens(self.data, chapter)
        return None

    def _limits(self, run: ChapterRun) -> list[dict] | None:
        """The windows read in this run, while a Claude step runs, without one whose reset has
        passed or is further off than the window is long (a changed unit, not a reading)."""
        if run.step not in ("describe", "pass2"):
            return None
        with run.lock:
            read = dict(run.limits)
        now = self.wall()
        out = [
            {"key": k, "percent": round(100 * w["utilization"]), "resets_at": w["resetsAt"],
             "near": w["status"] != "allowed" or round(100 * w["utilization"]) >= 80}
            for k, w in read.items() if now < w["resetsAt"] <= now + WINDOW_S[k] + HOUR_S
        ]  # fmt: skip
        return out or None

    def _live(self, run: ChapterRun, row: dict) -> dict:
        with run.lock:
            now, phase = self.clock(), run.phase
            done, total, base = row["done"], row["total"], run.base
            # run.jobs is empty outside pass 1
            items = _with_jobs(row["items"], _still(self.data, run.jobs, run.cuts))
            if phase is not None and phase.count in ("hook", "written"):
                if phase.count == "hook":
                    (done, total), base = run.hook, 0
                elif run.hook[1]:  # the run's own counts leave out the scenes already written
                    base = total - run.hook[1]
                    done = base + run.hook[0]
                wrote = run.passed - run.left_out
                items = [{**i, "done": i["total"]} if i["scene"] in wrote else i for i in items]
            elif run.step == "pass1":
                done = sum(i["done"] for i in items)
                if phase is None or phase.count != "jobs":
                    base = done  # uploading and fetching have no pace to go by
            elapsed = now - run.phase_started if phase is not None else 0.0
            return {
                "phase": run.label,
                "item": run.item or None,
                "done": done,
                "total": total,
                "items": items,
                "seconds": round(now - run.started, 1),
                "left": _time_left(elapsed, base, done, total),
                "message": run.hint,
            }


def for_app(
    data: Path, table: Path | None, store, runner, redo, after, *, stale_names
) -> ChapterRunner:
    """The chapter runner that shares a scene runner's environment, token reader and checks."""
    return ChapterRunner(
        data,
        table,
        lambda chapter: pipeline_state.facts(data, chapter, store, runner, redo, stale_names),
        env=runner.env,
        spawn=spawn,
        read_token=runner.read_token,
        busy=runner.busy,
        after=after,
    )
