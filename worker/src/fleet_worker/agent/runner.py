"""The agent runner (agent-v1, ADR 0117): a Claude Code brief run headless in its own worktree.

Per job: fetch the brief (the tailnet store checks its hash), make a worktree at the base commit on agent/<job id>
with the profile's git hooks path, run `claude -p --permission-mode auto` there with the profile's Claude config and
none of the worker's FLEET_* variables, run the profile's hand-back checks (on a failure, resume the session with
their output, at most MAX_RESUMES times), and return the hand-back JSON. A follow-up brief resumes the first job's
session in its kept worktree (the broker pins it to this worker). A denied
call returns to the agent as an error; it lists it, and claude's own permission_denials are listed too. The brief,
claude's output and the hand-back are `derived`: never logged; /fail gets codes and counts only."""

import json
import logging
import shutil
import socket
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from ..describe import _LIMIT, child_env
from ..loop import JobFailed, Runner
from ..protocol import Job
from . import builds, worktree
from .brief import BadBrief, Brief, parse_brief
from .github import gh_pr
from .proc import run_command
from .profile import Profile
from .tailnet import SAFE_NAME

log = logging.getLogger(__name__)

PROMPT_VERSION = "agent-v1"
MODEL_ALIASES = {
    "claude-sonnet": "sonnet",
    "claude-opus": "opus",
}  # `claude --model` takes the aliases
HANDBACK_SCHEMA = "agent-handback-v1"
CHECK_SECONDS = 1800.0
SETUP_FAULT_PAUSE_SECONDS = (
    600.0  # claude missing on this worker: stop leasing a while, the job goes elsewhere
)
CHECK_OUTPUT_CHARS = 4000  # per failed check, what a resume shows the agent
ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "check": {
            "type": "object",
            "properties": {"passed": {"type": "boolean"}, "summary": {"type": "string"}},
            "required": ["passed", "summary"],
        },
        "denied_calls": {"type": "array", "items": {"type": "string"}},
        "report": {"type": "string"},
    },
    "required": ["check", "denied_calls", "report"],
}
PREAMBLE = (
    "You are running headless as a fleet agent job, in a git worktree on branch {branch}. Work as a worktree "
    "subagent of the project's main session would: commit, run `{check}`, and open the PR the project's way. A "
    "denied tool call comes back to you as an error: adapt, and list each one in denied_calls. Your final answer "
    "fills the JSON schema you were given: whether the check passed and a one-line summary, the denied calls, and "
    "your report.\n\n"
)


def agent_env(profile: Profile) -> dict[str, str]:
    """The subscription sign-in only (describe.child_env) and none of the worker's FLEET_* variables: the agent runs
    code, and the worker token must not be in reach."""
    env = {k: v for k, v in child_env().items() if not k.upper().startswith("FLEET_")}
    env["CLAUDE_CONFIG_DIR"] = str(profile.claude_config_dir)
    return env


def _left(deadline: float, clock: Callable[[], float]) -> float:
    left = deadline - clock()
    if left <= 0:
        raise JobFailed("timeout", "time limit", retryable=True)
    return left


def _result(stdout: str) -> dict | None:
    """The `--output-format json` result object: the last line that parses as one."""
    doc = None
    for line in stdout.split("\n"):
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "result":
            doc = ev
    return doc


CONTINUE_NOTE = "The usage limit has reset. Continue the task from where you stopped."
_sleep = (
    time.sleep
)  # tests replace it; the worker's heartbeat thread renews the lease while this sleeps


class _UsageLimit(Exception):
    pass


def _claude_once(
    profile: Profile, model: str, session: str, cwd: Path, prompt: str, seconds: float, resume: bool
) -> dict:
    exe = shutil.which(profile.claude[0])
    if exe is None:
        # This worker's setup is wrong, not the job: retry it elsewhere, and pause here rather than burn more leases
        raise JobFailed(
            "model_error",
            "claude is not on PATH",
            retryable=True,
            pause_seconds=SETUP_FAULT_PAUSE_SECONDS,
        )
    cmd = [exe, *profile.claude[1:], "-p", "--permission-mode", "auto", "--model", MODEL_ALIASES[model],
           "--output-format", "json", "--json-schema", json.dumps(ANSWER_SCHEMA)]  # fmt: skip
    cmd += ["--resume", session] if resume else ["--session-id", session]
    try:
        ran = run_command(cmd, prompt, cwd, agent_env(profile), seconds)
    except OSError as e:
        raise JobFailed(
            "model_error", f"claude did not start ({type(e).__name__})", retryable=True
        ) from None
    if ran.timed_out:
        raise JobFailed("timeout", "time limit", retryable=True)
    doc = _result(ran.stdout)
    if doc is None or doc.get("is_error") or doc.get("subtype") != "success":
        said = f"{doc.get('result', '') if isinstance(doc, dict) else ''}\n{ran.stderr}"
        if _LIMIT.search(said):
            raise _UsageLimit()
        raise JobFailed("model_error", f"claude exit {ran.returncode}", retryable=True)
    return doc


def _claude(
    profile: Profile,
    model: str,
    session: str,
    cwd: Path,
    prompt: str,
    deadline: list[float],
    clock: Callable[[], float],
    resume: bool,
) -> tuple[dict, float]:
    """(claude's result, seconds waited at the usage limit). Spec failure table: at the usage limit the job keeps its
    lease and waits, then resumes the same session in the same worktree, so no work is lost and no attempt is spent.
    Waits are excluded and run time counts: each wait pushes the job's deadline (`deadline[0]`, shared with the
    hand-back checks) by its length, and each try gets only the run time left. Only a limit that outlasts
    `usage_max_wait_minutes` fails the job (retryable, pausing the worker)."""
    waited = 0.0
    while True:
        try:
            doc = _claude_once(
                profile, model, session, cwd, prompt, _left(deadline[0], clock), resume
            )
            return doc, waited
        except _UsageLimit:
            step = profile.usage_pause_minutes * 60
            if waited + step > profile.usage_max_wait_minutes * 60:
                raise JobFailed(
                    "model_error",
                    "usage limit",
                    retryable=True,
                    pause_seconds=profile.usage_pause_minutes * 60,
                ) from None
            _sleep(step)
            waited += step
            deadline[0] += step
            prompt, resume = CONTINUE_NOTE, True


def run_checks(profile: Profile, cwd: Path, seconds: float = CHECK_SECONDS) -> tuple[bool, str]:
    """(all passed, the failed checks' output for the agent). Each check gets at most `seconds` (the caller passes
    the job's time left) and at most CHECK_SECONDS. Output stays local: it goes to claude, never to a log."""
    failed = []
    for cmd in profile.handback_checks:
        try:
            ran = run_command(cmd, "", cwd, agent_env(profile), min(CHECK_SECONDS, seconds))
        except OSError as e:
            failed.append(f"$ {' '.join(cmd)}\n({type(e).__name__}: it did not start)")
            continue
        if ran.timed_out:
            failed.append(f"$ {' '.join(cmd)}\n(timed out)")
        elif ran.returncode != 0:
            out = (ran.stdout + ran.stderr)[-CHECK_OUTPUT_CHARS:]
            failed.append(f"$ {' '.join(cmd)} (exit {ran.returncode})\n{out}")
    return not failed, "\n\n".join(failed)


MAX_RESUMES = 2
RESUME_NOTE = (
    "The worker ran the project's hand-back checks after you ended, and they failed. Fix what they report (for a "
    "missing stamp, stamp the change the project's way), commit, and answer the schema again.\n\n"
)
FOLLOW_UP_NOTE = "A follow-up from the project's main session about your PR:\n\n"


def _settle_checks(
    job_id: str,
    profile: Profile,
    model: str,
    session: str,
    path: Path,
    deadline: list[float],
    clock: Callable[[], float],
    keepalive: Callable[[], None],
    doc: dict,
) -> tuple[dict, dict, float]:
    """Run the hand-back checks; on a failure resume the session with their output, at most MAX_RESUMES times.
    Resumes count against the time limit (each gets only the time left on the shared deadline); usage waits during
    them do not. (the last claude answer, the stamp facts, seconds waited at the usage limit in the resumes)."""
    passed, output = run_checks(profile, path, _left(deadline[0], clock))
    needed, resumes, waited = not passed, 0, 0.0
    while not passed:
        if resumes == MAX_RESUMES:
            raise JobFailed(
                "bad_output", f"hand-back check failed after {MAX_RESUMES} resumes", retryable=False
            )
        resumes += 1
        # the output goes to claude only: it can quote the agent's work, so it is never logged
        log.info("agent session resumed for the hand-back checks", extra={"job_id": job_id})
        doc, w = _claude(
            profile, model, session, path, RESUME_NOTE + output, deadline, clock, resume=True
        )
        waited += w
        keepalive()
        passed, output = run_checks(profile, path, _left(deadline[0], clock))
    return doc, {"needed": needed, "stamped": True, "resumes": resumes}, waited


def _handback(job: Job, brief: Brief, profile: Profile, doc: dict, path: Path, session: str, pr: dict | None,
              stamp: dict, worker: str, waited_seconds: float = 0.0) -> bytes:  # fmt: skip
    answer = doc.get("structured_output") if isinstance(doc.get("structured_output"), dict) else {}
    check = answer.get("check") if isinstance(answer.get("check"), dict) else {}
    calls = answer.get("denied_calls") if isinstance(answer.get("denied_calls"), list) else []
    denials = (
        doc.get("permission_denials") if isinstance(doc.get("permission_denials"), list) else []
    )
    out = {
        "schema": HANDBACK_SCHEMA,
        "job_id": job.job_id,
        "follow_up_of": brief.follow_up_of,
        "profile": profile.name,
        "model": job.model,
        "pr": {"number": pr["number"], "url": pr["url"]} if pr else None,
        "head_commit": worktree.head(path),
        "auto_merge": bool(pr and pr["auto_merge"]),
        "check": {"passed": check.get("passed") is True, "summary": str(check.get("summary", ""))},
        "stamp": stamp,
        "denied_calls": [c for c in calls if isinstance(c, str)],
        "denied_tools": sorted(
            {
                d["tool_name"]
                for d in denials
                if isinstance(d, dict) and isinstance(d.get("tool_name"), str)
            }
        ),
        "report": str(answer.get("report", doc.get("result", ""))),
        "session_id": session,
        "worker": worker,
        "usage_wait_minutes": waited_seconds
        / 60,  # the spec: a job that waited at the usage limit says so
    }
    return json.dumps(out, ensure_ascii=False, indent=2).encode("utf-8")


def make_agent(
    profiles: dict[str, Profile],
    *,
    pr_lookup: Callable[[Path], dict | None] = gh_pr,
    worker_name: str | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Runner:
    if not profiles:
        raise SystemExit("fleet-worker: FLEET_AGENT_PROFILES names no profile")
    name = worker_name or socket.gethostname()

    def agent(
        job: Job,
        keepalive: Callable[[], None],
        /,
        fetch_input: Callable[[Path], None] | None = None,
    ) -> bytes:
        if not SAFE_NAME.fullmatch(job.job_id):
            raise JobFailed("bad_input", "job id is not a safe file name", retryable=False)
        if job.model not in MODEL_ALIASES:
            raise JobFailed("bad_input", "unknown model", retryable=False)
        if fetch_input is None:
            raise JobFailed("bad_input", "no tailnet input for this job", retryable=False)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "brief.json"
            fetch_input(dest)
            raw = dest.read_bytes()
        try:
            brief = parse_brief(raw)
        except BadBrief as e:
            raise JobFailed("bad_input", f"brief: {e.code}", retryable=False) from None
        profile = profiles.get(brief.profile)
        if profile is None:
            raise JobFailed("bad_input", "brief names a profile this worker lacks", retryable=False)
        deadline = [clock() + profile.time_limit_minutes * 60]  # a usage-limit wait pushes it
        registry = worktree.Registry(profile.worktrees / "registry.json")
        if brief.follow_up_of is not None:
            # pinned to this worker by the broker: the same session in the first job's kept worktree
            entry = registry.get(brief.follow_up_of)
            if (
                not isinstance(entry, dict)
                or entry.get("profile") != profile.name
                or not isinstance(entry.get("session_id"), str)
                or not Path(str(entry.get("path", ""))).is_dir()
            ):
                raise JobFailed(
                    "bad_input", "no kept worktree for the job followed up", retryable=False
                )
            path, session = Path(entry["path"]), entry["session_id"]
            registry.put(
                job.job_id, **{**entry, "model": job.model}
            )  # the same worktree and session
            log.info("agent session resumed for a follow-up", extra={"job_id": job.job_id})
            prompt, resume = FOLLOW_UP_NOTE + brief.message, True
        else:
            path, branch = worktree.add(
                profile.repo, profile.worktrees, job.job_id, brief.base_commit, profile.hooks_path
            )
            session = str(uuid.uuid4())  # ours, so a crash still leaves a session id to resume
            registry.put(job.job_id, path=str(path), branch=branch, session_id=session, profile=profile.name,
                         model=job.model, repo=str(profile.repo))  # fmt: skip
            wanted = {r.split(":", 1)[0] for r in brief.requires}
            for b in profile.builds:
                if b.name in wanted:
                    # one shared deadline: a build takes at most the time left; a failure ends the job before claude
                    builds.refresh(
                        b, path, brief.base_commit, agent_env(profile), _left(deadline[0], clock)
                    )
                    keepalive()
            log.info("agent session started", extra={"job_id": job.job_id})
            prompt = (
                PREAMBLE.format(branch=branch, check=profile.check or "the project's check")
                + brief.text
            )
            resume = False
        doc, waited = _claude(profile, job.model, session, path, prompt, deadline, clock, resume)
        keepalive()
        doc, stamp, resumed_wait = _settle_checks(
            job.job_id, profile, job.model, session, path, deadline, clock, keepalive, doc
        )
        waited += resumed_wait
        pr = pr_lookup(path)
        if pr is not None:
            registry.put(job.job_id, pr=pr["number"])
        log.info("agent session ended", extra={"job_id": job.job_id})
        return _handback(job, brief, profile, doc, path, session, pr, stamp, name, waited)

    agent.prompt_versions = frozenset({PROMPT_VERSION})
    agent.models = frozenset(MODEL_ALIASES)
    agent.wants_input = True
    agent.holds = frozenset(
        {p.hold for p in profiles.values()}
        | {h for p in profiles.values() for b in p.builds for h in builds.static_holds(b)}
    )
    return agent
