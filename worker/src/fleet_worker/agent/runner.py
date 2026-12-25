"""The agent runner (agent-v1, ADR 0117): a Claude Code brief run headless in its own worktree.

Per job: fetch the brief (the tailnet store checks its hash), make a worktree at the base commit on agent/<job id>
with the profile's git hooks path, run `claude -p --permission-mode auto` there with the profile's Claude config and
none of the worker's FLEET_* variables, run the profile's hand-back checks (on a failure, resume the session with
their output, at most MAX_RESUMES times), and return the hand-back JSON. Once claude has run in the worktree, a failure
(the checks, the time limit, a claude error) is a hand-back too, with outcome "failed" and a reason code; /fail is
for what comes before (a bad brief, a build, claude that never started) and for the usage limit past its wait. A
follow-up brief resumes the first job's session in its kept worktree (the broker pins it to this worker). A denied
call returns to the agent as an error; it lists it, and claude's own permission_denials are listed too. A report-only
job (ADR 0148) delivers a report and no PR, and the worker pushes nothing for it. The brief,
claude's output and the hand-back are `derived`: never logged; /fail gets codes and counts only."""

import json
import logging
import shutil
import socket
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from ..describe import _LIMIT, child_env
from ..loop import JobFailed, Runner
from ..protocol import Job
from . import after, builds, jobmem, progress, timeline, worktree
from .admission import Admission
from .brief import AFTER_BASE, BadBrief, Brief, parse_brief
from .github import gh_agent_prs, gh_pr, gh_stop_pr
from .proc import run_command
from .profile import Profile, ProfileSource
from .tailnet import SAFE_NAME

log = logging.getLogger(__name__)

PROMPT_VERSION = "agent-v3"  # ADR 0141: a refused action is not done another way
ACCEPTED_VERSIONS = frozenset(
    {"agent-v1", "agent-v2", PROMPT_VERSION}
)  # v1 and v2 jobs still drain
MODEL_ALIASES = {
    "claude-sonnet": "sonnet",
    "claude-opus": "opus",
}  # `claude --model` takes the aliases
HANDBACK_SCHEMA = "agent-handback-v1"
# ADR 0140: the PR comment when the seed scan could not run; no path in it, as the scan never got to one
UNCHECKED_SEED_COMMENT = (
    "Closed by the fleet worker: the seed-file check could not run. Its contents must not merge until a person "
    "checks the branch."
)
CHECK_SECONDS = 1800.0
SETUP_FAULT_PAUSE_SECONDS = (
    600.0  # claude missing on this worker: stop leasing a while, the job goes elsewhere
)
PREFLIGHT_SECONDS = 60.0  # per preflight command
AFTER_JOB_SECONDS = 30.0  # per after_job command (ADR 0124)
START_OUTPUT_CHARS = (
    200  # the last output line of a non-zero exit, kept in the local start-up warning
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
        # ADR 0129: set only to stop and ask; the worker then pushes the work so far (not for a report-only job,
        # ADR 0148) and opens no PR
        "decision": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "maxLength": 1000},
                "options": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 500},
                    "minItems": 1,
                    "maxItems": 6,
                },
                "recommendation": {"type": "string", "maxLength": 1000},
                "context": {"type": "string", "maxLength": 4000},
            },
            "required": ["question", "options", "recommendation", "context"],
        },
    },
    "required": ["check", "denied_calls", "report"],
}
LEGACY_VERSION = "agent-v1"
PREAMBLE_V1 = (  # what an agent-v1 job still gets: no decision policy
    "You are running headless as a fleet agent job, in a git worktree on branch {branch}. Work as a worktree "
    "subagent of the project's main session would: commit, run `{check}`, and open the PR the project's way. A "
    "denied tool call comes back to you as an error: adapt, and list each one in denied_calls. Your final answer "
    "fills the JSON schema you were given: whether the check passed and a one-line summary, the denied calls, and "
    "your report.\n\n"
)
_WHEN_TO_ASK = (
    "Decide within the brief's stated bounds. For anything outside them, or when the options differ "
    "in cost, data class, scope or a hard-to-undo step, do not guess: stop and fill the optional `decision` "
    "field (question, options, your recommendation, context). "
)
_DECISION_POLICY = (
    _WHEN_TO_ASK
    + "Your work so far is pushed without a PR and the maintainer's answer resumes this session.\n\n"
)
REFUSAL_RULE = (  # ADR 0141: a refusal means "not by any route"; the preamble and an agent-v3 follow-up both carry it
    "A denied tool call comes back to you as an error. It means the result it would have produced is not "
    "allowed: do not reach it another way (another command, a script, a different tool). Take an approach that "
    "does not need it, or stop and fill `decision`. List each denied call in denied_calls."
)
PREAMBLE = (  # agent-v3 (ADR 0141)
    "You are running headless as a fleet agent job, in a git worktree on branch {branch}. Work as a worktree "
    "subagent of the project's main session would: commit, run `{check}`, and open the PR the project's way. "
    + REFUSAL_RULE
    + " Your final answer fills the JSON schema you were given: whether the check passed and a one-line summary, "
    "the denied calls, and your report. " + _DECISION_POLICY
)
PREAMBLE_V2 = (  # what a queued agent-v2 job still gets (ADR 0129's text)
    "You are running headless as a fleet agent job, in a git worktree on branch {branch}. Work as a worktree "
    "subagent of the project's main session would: commit, run `{check}`, and open the PR the project's way. A "
    "denied tool call comes back to you as an error: adapt, and list each one in denied_calls. Your final answer "
    "fills the JSON schema you were given: whether the check passed and a one-line summary, the denied calls, and "
    "your report. Decide within the brief's stated bounds. For anything outside them, or when the options differ "
    "in cost, data class, scope or a hard-to-undo step, do not guess: stop and fill the optional `decision` "
    "field (question, options, your recommendation, context). Your work so far is pushed without a PR and "
    "the maintainer's answer resumes this session.\n\n"
)
REPORT_ONLY_RULE = (  # ADR 0148: the preamble and a report-only job's follow-up both carry it
    "This job is report-only: deliver a report, push nothing and open no PR, whatever the project's usual way is. "
    "`check.passed` means that everything the brief asked for was done."
)
PREAMBLE_REPORT_ONLY = (  # ADR 0148: what a report-only job gets, whatever its prompt version
    "You are running headless as a fleet agent job, in a git worktree on branch {branch}. "
    + REPORT_ONLY_RULE
    + " "
    + REFUSAL_RULE
    + " Your final answer fills the JSON schema you were given: check.passed and a one-line summary, the denied "
    "calls, and your report. "
    + _WHEN_TO_ASK
    + "Your work so far stays in this worktree and the maintainer's answer resumes this session.\n\n"
)
DECISION_FIELDS = {"question": 1000, "recommendation": 1000, "context": 4000}
MAX_OPTIONS, MAX_OPTION_CHARS = 6, 500


def _has_decision(doc: dict) -> bool:
    answer = doc.get("structured_output")
    return isinstance(answer, dict) and answer.get("decision") is not None


def parse_decision(raw: object) -> dict | None:
    """The `decision` object with only its four fields, or None when it breaks the schema's types or caps."""
    if not isinstance(raw, dict):
        return None
    out: dict = {}
    for name, cap in DECISION_FIELDS.items():
        value = raw.get(name)
        if not isinstance(value, str) or len(value) > cap:
            return None
        out[name] = value
    options = raw.get("options")
    if (
        not isinstance(options, list)
        or not 1 <= len(options) <= MAX_OPTIONS
        or not all(isinstance(o, str) and len(o) <= MAX_OPTION_CHARS for o in options)
    ):
        return None
    out["options"] = options
    return {k: out[k] for k in ("question", "options", "recommendation", "context")}


def agent_env(profile: Profile) -> dict[str, str]:
    """The subscription sign-in only (describe.child_env) and none of the worker's FLEET_* variables: the agent runs
    code, and the worker token must not be in reach."""
    env = {k: v for k, v in child_env().items() if not k.upper().startswith("FLEET_")}
    env["CLAUDE_CONFIG_DIR"] = str(profile.claude_config_dir)
    return env


class ClaudeNotStarted(JobFailed):
    """claude never ran: missing on PATH or refused to start. Before any run, nothing is in the worktree to keep."""


class UsageLimitExceeded(JobFailed):
    """The usage limit outlasted usage_max_wait_minutes: a capacity problem, not the brief's, so a retryable /fail."""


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
        raise ClaudeNotStarted(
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
        raise ClaudeNotStarted(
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
    *,
    waited: list[float],
) -> dict:
    """claude's result; the seconds waited at the usage limit are added to `waited[0]` as they pass, so a failure
    hand-back still reports them. Spec failure table: at the usage limit the job keeps its lease and waits, then
    resumes the same session in the same worktree, so no work is lost and no attempt is spent. Waits are excluded
    and run time counts: each wait pushes the job's deadline (`deadline[0]`, shared with the hand-back checks) by its
    length, and each try gets only the run time left. Only a limit that outlasts `usage_max_wait_minutes` fails the
    job (UsageLimitExceeded: retryable, pausing the worker)."""
    this_call = 0.0
    while True:
        try:
            return _claude_once(
                profile, model, session, cwd, prompt, _left(deadline[0], clock), resume
            )
        except ClaudeNotStarted as e:
            if this_call == 0:
                raise
            # claude ran before the wait, so the worktree may hold work: an ordinary failure, not "never started"
            raise JobFailed(e.reason, e.detail, e.retryable) from None
        except _UsageLimit:
            step = profile.usage_pause_minutes * 60
            if this_call + step > profile.usage_max_wait_minutes * 60:
                raise UsageLimitExceeded(
                    "model_error",
                    "usage limit",
                    retryable=True,
                    pause_seconds=profile.usage_pause_minutes * 60,
                ) from None
            _sleep(step)
            this_call += step
            waited[0] += step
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


def _preflight_failure(
    profile: Profile, cmd: Sequence[str], cwd: Path, *, catch_all: bool = False
) -> tuple[str, str, bool] | None:
    """Run one preflight command. None when it passes; else (cause, output tail, did_not_start). The one runner
    behind both the per-job check and the start-up report (ADR 0123). catch_all: a start-up report must never raise."""
    try:
        ran = run_command(cmd, "", cwd, agent_env(profile), PREFLIGHT_SECONDS)
    except OSError as e:
        return f"did not start ({type(e).__name__})", "", True
    except Exception as e:
        if not catch_all:
            raise
        return f"could not be run ({type(e).__name__})", "", False
    if ran.timed_out:
        return f"timed out after {PREFLIGHT_SECONDS:g}s", "", False
    if ran.returncode != 0:
        lines = [ln.strip() for ln in (ran.stdout + ran.stderr).splitlines() if ln.strip()]
        return f"exit {ran.returncode}", (lines[-1][-START_OUTPUT_CHARS:] if lines else ""), False
    return None


def run_preflight(profile: Profile, cwd: Path) -> str | None:
    """Run the profile's preflight commands in the new worktree, before claude. None when all pass; else a short
    report naming the first failure (its command and exit code, never its output)."""
    for cmd in profile.preflight:
        failed = _preflight_failure(profile, cmd, cwd)
        if failed:
            return f"preflight failed: `{' '.join(cmd)}` {failed[0]}"
    return None


def run_after_job(profile: Profile, cwd: Path, *, others_running: bool) -> None:
    """ADR 0124: run the profile's after_job commands (the snapshot the job ran with) in `cwd`, one 30 s try each.
    Never raises and never touches the job's outcome. A failure warns with the argv and the cause, never the output.
    Skipped while another agent job runs on this worker: its build may be using what these commands stop."""
    if not profile.after_job:
        return
    if others_running:
        log.info("after-job: profile %s: skipped, another agent job is running", profile.name)
        return
    if not cwd.is_dir():
        cwd = profile.repo  # a setup failure removed the job's worktree
    ok = 0
    for cmd in profile.after_job:
        try:
            ran = run_command(cmd, "", cwd, agent_env(profile), AFTER_JOB_SECONDS)
            if ran.timed_out:
                cause = f"timed out after {AFTER_JOB_SECONDS:g}s"
            elif ran.returncode != 0:
                cause = f"exit {ran.returncode}"
            else:
                ok += 1
                continue
        except OSError as e:
            cause = f"did not start ({type(e).__name__})"
        except Exception as e:  # noqa: BLE001 - clean-up must never fail the job
            cause = f"could not be run ({type(e).__name__})"
        log.warning("after-job: profile %s: `%s` %s", profile.name, " ".join(cmd), cause)
    log.info(
        "after-job: profile %s: %d of %d commands ran ok", profile.name, ok, len(profile.after_job)
    )


def preflight_at_start(profiles: dict[str, Profile], version: str) -> None:
    """ADR 0123: run every profile's preflight once, in its repo (there is no job worktree yet), and say what
    happened. Only reports: a failure never stops the worker; the per-job preflight still fails those jobs."""
    log.info(
        "running preflight for %d profiles (up to %g s per command)",
        len(profiles),
        PREFLIGHT_SECONDS,
    )
    for name, profile in profiles.items():
        if not profile.repo.is_dir():
            log.warning(
                "preflight skipped at start: profile %s: repo directory not found: %s",
                name,
                profile.repo,
            )
            continue
        passed = 0
        for cmd in profile.preflight:
            failed = _preflight_failure(profile, cmd, profile.repo, catch_all=True)
            if failed is None:
                passed += 1
                continue
            cause, tail, did_not_start = failed
            hint = (
                " and the worker restarted" if did_not_start else ""
            )  # a missing program: a stale PATH
            log.warning(
                "preflight failed at start: profile %s: %s %s%s; jobs for this profile will fail at setup "
                "until this is fixed%s",
                name,
                json.dumps(list(cmd), separators=(",", ":")),
                cause,
                f" (last output: {tail})" if tail else "",
                hint,
            )
        log.info(
            "preflight at start: profile %s (version %s): %d of %d checks passed",
            name,
            version,
            passed,
            len(profile.preflight),
        )


MAX_RESUMES = 2
RESUME_NOTE = (
    "The worker ran the project's hand-back checks after you ended, and they failed. Fix what they report (for a "
    "missing stamp, stamp the change the project's way), commit, and answer the schema again.\n\n"
)
FOLLOW_UP_NOTE = "A follow-up from the project's main session about your PR:\n\n"
DECISION_ANSWER_NOTE = (
    "The maintainer's answer to the decision you stopped for. Continue from where you stopped:\n\n"
)
REPORT_FOLLOW_UP_NOTE = "A follow-up from the project's main session about your report:\n\n"


def _settle_checks(
    job_id: str,
    profile: Profile,
    model: str,
    session: str,
    path: Path,
    deadline: list[float],
    clock: Callable[[], float],
    keepalive: Callable[[], None],
    seen: dict,
    waited: list[float],
    decisions: bool = False,
    on_checked: Callable[[], None] | None = None,
    on_resume: Callable[[], None] | None = None,
) -> None:
    """Run the hand-back checks (`on_checked` runs after each run of them, `on_resume` before each resume, ADR 0130); on a failure resume the session with their output, at most MAX_RESUMES times.
    Resumes count against the time limit (each gets only the time left on the shared deadline); usage waits during
    them do not. `seen` holds claude's last answer ("doc") and is given the stamp facts ("stamp") as they become
    known, so a failure part-way still hands back what happened; stamped is False when the checks still fail."""

    def checked() -> tuple[bool, str]:
        began = clock()
        try:
            return run_checks(profile, path, _left(deadline[0], clock))
        finally:
            seen["checks_seconds"] = seen.get("checks_seconds", 0.0) + (clock() - began)  # ADR 0139
            if on_checked is not None:
                on_checked()  # also when they could not run: nothing more of them is coming

    passed, output = checked()
    seen["stamp"] = {"needed": not passed, "stamped": passed, "resumes": 0}
    while not passed and seen["stamp"]["resumes"] < MAX_RESUMES:
        seen["stamp"]["resumes"] += 1
        if on_resume is not None:
            on_resume()  # the checks will run again: they are the job's peak, so hold it again until they have
        # the output goes to claude only: it can quote the agent's work, so it is never logged
        log.info("agent session resumed for the hand-back checks", extra={"job_id": job_id})
        seen["doc"] = _claude(profile, model, session, path, RESUME_NOTE + output, deadline, clock, resume=True,
                              waited=waited)  # fmt: skip
        keepalive()
        if decisions and _has_decision(seen["doc"]):
            # a stop in the middle of the hand-back checks: the work is delivered or it is not, so this is a failure
            raise JobFailed("bad_output", "decision during a check resume", retryable=False)
        passed, output = checked()
        seen["stamp"]["stamped"] = passed


def _handback(job: Job, brief: Brief, profile: Profile, doc: dict, path: Path, session: str, pr: dict | None,
              stamp: dict | None, worker: str, waited_seconds: float, outcome: str, reason: str | None,
              decision: dict | None = None, pushed: bool = False, timing: dict | None = None,
              stop_tried: bool = False, pr_stopped: bool | None = None,
              pr_state: str | None = None) -> bytes:  # fmt: skip
    """The job's result. outcome "done", "needs_decision" (ADR 0129: the `decision` and whether the work was pushed
    are added, the reason is null), or "failed" with a reason code, a `[a-z_]` code and never text: a
    FAIL_REASONS name, or setup / not_delivered / check_failed (ADR 0119), or no_report / unexpected_pr /
    pr_unknown for a report-only job (ADR 0148). A failure
    after the worktree exists completes the job with this instead of a /fail, so it is not rerun on a new branch and
    a follow-up can resume its session. stamp is None when the hand-back checks never ran."""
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
        "outcome": outcome,
        "reason": reason,
    }
    if outcome == "needs_decision":
        out["decision"], out["pushed"] = decision, pushed
    elif outcome == "failed" and reason == "timeout":
        out["pushed"] = (
            pushed  # ADR 0142: whether the branch's commits reached origin at the time limit
        )
    if pr_state is not None:
        # ADR 0148, report-only jobs only: "none" (gh confirmed it), "found" or "unknown", over every attempt's branch
        out["pr_state"] = pr_state
        if outcome == "failed" and decision is not None:
            out["decision"] = decision  # it asked, but has a PR: the question is not lost
    if stop_tried:
        # ADR 0140: the worker tried to stop the job's PR (a seed, or a seed check that could not run). true: gh says
        # no PR of the branch is open, merged or set to auto-merge; false: one still is; null: gh could not tell, so
        # one may be open. Only true is safe to trust.
        out["pr_stopped"] = pr_stopped
    if timing is not None:
        out.update(
            timing
        )  # ADR 0130: started, finished (UTC ISO times) and elapsed_seconds, usage waits included
    return json.dumps(out, ensure_ascii=False, indent=2).encode("utf-8")


def make_agent(
    profiles: dict[str, Profile] | ProfileSource,
    *,
    # (worktree, the attempt's branch)
    pr_lookup: Callable[[Path, str | None], dict | None] = gh_pr,
    # (worktree, the attempt's branch, the comment): ADR 0140, stops the open PR of a job that committed a seed
    pr_stop: Callable[[Path, str | None, str], dict | None] = gh_stop_pr,
    worker_name: str | None = None,
    clock: Callable[[], float] = time.monotonic,
    progress_interval: float = progress.INTERVAL_SECONDS,
    admission: Admission | None = None,
    wall: Callable[[], float] = time.time,
    pr_list: Callable[[Path, str], list[dict] | None] = gh_agent_prs,
    fetch_main: Callable[[Path], str | None] = worktree.fetch_origin_main,
) -> Runner:
    # A ProfileSource re-reads an edited file; each job takes one snapshot, so an edit applies from the next job
    # (ADR 0121). The advertised holds below come from the profiles at start: changing a hold needs a restart.
    source = profiles
    current = profiles.current if isinstance(profiles, ProfileSource) else (lambda: profiles)
    at_start = current()
    if not at_start:
        raise SystemExit("fleet-worker: FLEET_AGENT_PROFILES names no profile")

    def version() -> str:
        return source.fingerprint if isinstance(source, ProfileSource) else "unversioned"

    preflight_at_start(
        at_start, version()
    )  # ADR 0123: environment problems show in the start-up output
    preflighted = [version()]  # the last profile version whose preflight was reported
    name = worker_name or socket.gethostname()

    running = [
        0
    ]  # agent jobs in flight on this worker (ADR 0124); several at once with an admission (ADR 0130)
    running_lock = threading.Lock()
    source_lock = (
        threading.Lock()
    )  # one job at a time takes the profile snapshot and runs a version's preflight
    pending: dict[
        str, tuple[Profile, Path]
    ] = {}  # job id -> the clean-up it needs (profile snapshot, cwd)

    def agent(
        job: Job,
        keepalive: Callable[[], None],
        /,
        fetch_input: Callable[[Path], None] | None = None,
        send_progress: Callable[[bytes], None] | None = None,
    ) -> bytes:
        ctx: dict = {}  # filled once the job has a profile and a worktree path
        with running_lock:
            running[0] += 1
        try:
            with jobmem.bind(job.job_id):  # ADR 0137: its processes are tracked for admission
                return _run(job, keepalive, fetch_input, send_progress, ctx)
        finally:
            with running_lock:
                running[0] -= 1
                if "profile" in ctx:
                    # ADR 0124: kept for after_delivery, which the loop calls once the result is delivered.
                    # The profile is this job's snapshot.
                    pending[job.job_id] = (ctx["profile"], ctx["path"])

    def after_delivery(job: Job) -> None:
        """ADR 0124: run (and forget) the clean-up this job recorded. Called by the loop after complete or fail."""
        with running_lock:
            todo = pending.pop(job.job_id, None)
            others = running[0] > 0
        if admission is not None:
            # a job leased but not yet in `running` counts too: the admission knows every lease (this job is one)
            others = others or admission.running() > 1
        if todo is None:
            return
        try:
            run_after_job(todo[0], todo[1], others_running=others)
        except Exception as e:  # noqa: BLE001 - nothing here may mask the job's result
            log.warning(
                "after-job: profile %s: clean-up failed (%s)", todo[0].name, type(e).__name__
            )

    def _run(
        job: Job,
        keepalive: Callable[[], None],
        fetch_input: Callable[[Path], None] | None,
        send_progress: Callable[[bytes], None] | None,
        ctx: dict,
    ) -> bytes:
        job_started, wall_started = clock(), wall()

        def timing() -> dict:
            """ADR 0130: when this job began on this worker and when it handed back, and the seconds between."""
            return {
                "started": datetime.fromtimestamp(wall_started, UTC).isoformat(timespec="seconds"),
                "finished": datetime.fromtimestamp(wall(), UTC).isoformat(timespec="seconds"),
                "elapsed_seconds": round(max(0.0, clock() - job_started), 1),
            }

        with source_lock:  # jobs start on several threads: one takes the snapshot, and a reload's preflight, at a time
            profiles = current()  # this job's snapshot: a later edit does not reach it
            if version() != preflighted[0]:
                # A version nobody has preflighted yet. The admission also reloads the file (on the main thread, before
                # the lease), so this job may not be the one that loaded it: compare with the last version
                # preflighted, not with a read taken a moment ago (ADR 0123). Other jobs may be running; it only reports.
                preflighted[0] = version()
                preflight_at_start(profiles, version())
            if isinstance(source, ProfileSource):
                source.log_job(job.job_id)  # which version, and a warning if it is stale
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
        if profile is None and brief.profile in at_start:
            # advertised at start, gone from the file now: the broker still routes it here, so retry (not permanent)
            raise JobFailed(
                "bad_input",
                "the profile file changed: this profile was removed or renamed since the worker started",
                retryable=True,
                # without a pause this worker re-leases it at once and the broker's 3 attempts go in seconds
                pause_seconds=SETUP_FAULT_PAUSE_SECONDS,
            )
        if profile is None:
            raise JobFailed("bad_input", "brief names a profile this worker lacks", retryable=False)
        if admission is not None:
            # the job's own profile now says what it may need: replace the biggest guess made at the lease (ADR 0130)
            admission.set_peak(job.job_id, admission.peak_mb(profile))
        deadline = [clock() + profile.time_limit_minutes * 60]  # a usage-limit wait pushes it
        registry = worktree.Registry(profile.worktrees / "registry.json")
        if brief.follow_up_of is not None:
            # pinned to this worker by the broker: the same session in the first job's kept worktree
            # the newest attempt of that job with a session: a rerun's, not the one it replaced
            entry = registry.latest(brief.follow_up_of)
            if (
                not isinstance(entry, dict)
                or entry.get("profile") != profile.name
                or not Path(str(entry.get("path", ""))).is_dir()
            ):
                raise JobFailed(
                    "bad_input", "no kept worktree for the job followed up", retryable=False
                )
            path, session, branch = Path(entry["path"]), entry["session_id"], entry.get("branch")
            base = entry.get("base")  # a follow-up brief names none: the first attempt recorded it
            # ADR 0148: from the record, never the submitter; an entry without it is a normal job
            report_only = entry.get("report_only") is True
            # the first job of the chain: its branch names are where a report-only job's PRs are looked for
            origin = entry.get("origin") or brief.follow_up_of
            fresh = False
        else:
            report_only = brief.report_only
            origin = job.job_id
            base = brief.base_commit
            if base == AFTER_BASE:
                # ADR 0130: the predecessors' PRs must be merged: origin/main then, else the lease goes back
                # (ReleaseLease) or the job is blocked (JobFailed blocked_by_predecessor). Before any worktree.
                base = after.resolve_base(
                    profile.repo, brief.after, prs=pr_list, fetch_main=fetch_main
                )
                log.info("agent base taken from origin/main", extra={"job_id": job.job_id})
            path, branch = worktree.add(
                profile.repo,
                profile.worktrees,
                job.job_id,
                base,
                profile.hooks_path,
                profile.seed_files,
            )
            session = str(uuid.uuid4())  # ours, so a crash still leaves a session id to resume
            fresh = True
        ctx.update(profile=profile, path=path)
        # an attempt of its own: a rerun or a follow-up never merges into an older record (its PR, its outcome)
        attempt = registry.add(job.job_id, path=str(path), branch=branch, session_id=session, profile=profile.name,
                               model=job.model, repo=str(profile.repo), follow_up_of=brief.follow_up_of, base=base,
                               **({"report_only": True, "origin": origin} if report_only else {}))  # fmt: skip

        def listed_pr(r: dict) -> dict:
            # the list has no url and no auto-merge flag: an open PR counts as having it on. "head": whose PR it is
            return {"number": r["number"], "url": "", "auto_merge": r["state"] == "OPEN", "head": r["head"]}  # fmt: skip

        def report_prs() -> tuple[bool | None, dict | None, list[dict], bool]:
            """A report-only job's PRs (ADR 0148), over every branch of the first job: open_pr's answer, the PRs the
            list shows open, and whether every lookup answered. Never raises: a lookup that does did not answer."""
            unanswered = []

            def ask(query):
                try:
                    answer, failed = query(), False
                except Exception as err:  # noqa: BLE001 - "cannot tell", never a lost hand-back
                    log.warning(
                        "agent PR lookup failed (%s)",
                        type(err).__name__,
                        extra={"job_id": job.job_id},
                    )
                    answer, failed = None, True
                unanswered.append(failed)
                return answer

            own = ask(lambda: pr_lookup(path, branch))
            # The first job's id finds every branch through the search, which can lag behind a new PR. Its exact
            # query covers agent/<id> only, so the attempts' own -N branches are asked about by name too.
            recorded = ask(lambda: [a.get("branch") for a in registry.attempts(origin)]) or []
            names = [origin] + [b.removeprefix("agent/") for b in [*recorded, branch] if b]
            rows = []
            for listed in dict.fromkeys(names):
                answer = ask(lambda listed=listed: pr_list(profile.repo, listed))
                if answer is None:
                    unanswered.append(True)
                rows += after.of_job(answer or [], origin)
            opened = [listed_pr(r) for r in rows if r["state"] == "OPEN"]
            sure = not any(unanswered)
            # this branch's own (it has the url), unless the list says it is no longer open and another one is
            if own and (
                not opened
                or own["number"] in {p["number"] for p in opened}
                or own["number"] not in {r["number"] for r in rows}
            ):
                return True, own, opened, sure
            if rows:
                return True, opened[0] if opened else listed_pr(rows[0]), opened, sure
            return (False if sure else None), None, opened, sure

        def open_pr() -> tuple[bool | None, dict | None]:
            """Whether the job has a PR (any state): True, False (confirmed none) or None (gh cannot say), and the PR
            when there is one. A normal job's is the attempt's branch's. A report-only job's is that of any branch of
            the first job (ADR 0148): an earlier attempt may have opened one before it crashed or hit the usage limit.
            `gh pr view` answers None for "no PR" and for a gh failure alike, so an empty answer is confirmed by the
            job's PR list, which tells the two apart. A follow-up's own job id never names the list, as the branch is
            the first job's. Shared by the two pushes of the worker that must not land on a PR with auto-merge on, a
            decision stop (ADR 0129) and a time limit (ADR 0142), and by the hand-back of a report-only job."""
            if report_only:
                return report_prs()[:2]
            found = pr_lookup(path, branch)
            if found is not None:
                return True, found
            listed = branch.removeprefix("agent/") if branch else job.job_id
            rows = pr_list(profile.repo, listed)
            for r in rows or []:
                if r["head"] == branch:
                    return True, listed_pr(r)
            return (None if rows is None else False), None

        def pr_state_of(has_pr: bool | None, pr: dict | None) -> str:
            return "found" if pr else "unknown" if has_pr is None else "none"

        def abandon() -> None:
            """claude never ran in this attempt: forget it and, for a fresh worktree, remove it and its branch."""
            try:
                registry.forget(job.job_id, attempt)
                if fresh:
                    worktree.discard(profile.repo, path, branch)
            except Exception as e:  # noqa: BLE001 - the job's own failure is the one to report
                log.warning(
                    "agent worktree discard failed (%s)",
                    type(e).__name__,
                    extra={"job_id": job.job_id},
                )

        if brief.follow_up_of is not None:
            log.info("agent session resumed for a follow-up", extra={"job_id": job.job_id})
            note = (
                DECISION_ANSWER_NOTE
                if entry.get("outcome") == "needs_decision"
                else REPORT_FOLLOW_UP_NOTE
                if report_only
                else FOLLOW_UP_NOTE
            )
            if report_only:
                note += REPORT_ONLY_RULE + "\n\n"
            if job.prompt_version not in (LEGACY_VERSION, "agent-v2"):
                # ADR 0141: the session may have started under the old wording, so the rule is restated here
                note += REFUSAL_RULE + "\n\n"
            prompt, resume = note + brief.message, True
        else:
            try:
                problem = run_preflight(profile, path)
                if problem is not None:
                    # the machine cannot do this job (a tool missing): claude never runs, and nothing of the agent's is
                    # kept. A hand-back, not a /fail: the brief is fine and a rerun elsewhere is the caller's call.
                    seen_doc = {"result": problem}
                    pr, pr_state = None, None
                    if report_only:  # a rerun's first attempt may have left one
                        has_pr, pr = open_pr()
                        pr_state = pr_state_of(has_pr, pr)
                    hand = _handback(
                        job,
                        brief,
                        profile,
                        seen_doc,
                        path,
                        session,
                        pr,
                        None,
                        name,
                        0.0,
                        "failed",
                        "setup",
                        timing=timing(),
                        pr_state=pr_state,
                    )
                    abandon()
                    log.info(
                        "agent preflight failed", extra={"job_id": job.job_id, "status": "setup"}
                    )
                    return hand
                wanted = {r.split(":", 1)[0] for r in brief.requires}
                for b in profile.builds:
                    if b.name in wanted:
                        # one shared deadline: a build takes at most the time left; a failure ends the job before
                        # claude, with a /fail as before the worktree existed
                        builds.refresh(
                            b,
                            path,
                            base,
                            agent_env(profile),
                            _left(deadline[0], clock),
                        )
                        keepalive()
                _left(deadline[0], clock)  # the builds may have used it all: still before claude
            except Exception:
                abandon()
                raise
            log.info("agent session started", extra={"job_id": job.job_id})
            preamble = {LEGACY_VERSION: PREAMBLE_V1, "agent-v2": PREAMBLE_V2}.get(
                job.prompt_version, PREAMBLE
            )
            if report_only:
                preamble = PREAMBLE_REPORT_ONLY
            prompt = (
                preamble.format(branch=branch, check=profile.check or "the project's check")
                + brief.text
            )
            resume = False

        waited = [0.0]  # seconds at the usage limit, kept as they pass
        seen: dict = {"doc": {}, "stamp": None}
        decisions = (
            job.prompt_version != LEGACY_VERSION
        )  # an agent-v1 job has no decision to give (ADR 0129)

        def finish(outcome: str, reason: str | None, *, delivery: bool = False, decision: dict | None = None,
                   pushed: bool = False, pr: dict | None = None, stop: dict | None = None,
                   looked: tuple[bool | None, dict | None] | None = None) -> bytes:  # fmt: skip
            # a decision opens no PR; a PR the worker just closed (a seed, ADR 0140) is the one to record
            has_pr, pr_state = None, None
            if report_only:
                # ADR 0148: every ending says what gh says about every attempt's branch; "no PR" must be confirmed.
                # `looked` is the answer a decision stop already got.
                has_pr, found, opened, sure = (*looked, [], True) if looked else report_prs()
                pr = pr or found
                if stop is not None:
                    # the stop saw this attempt's branch only: another open PR means the job's PRs are not stopped. It
                    # is the one to name, unless the stop's own may be open too: that one holds the seed.
                    other = next((p for p in opened if p["number"] != stop.get("number")), None)
                    if other:
                        pr = other if stop.get("stopped") is True else pr
                        stop = {**stop, "stopped": False}
                    elif stop.get("stopped") is True and not sure:
                        stop = {**stop, "stopped": None}  # another branch could not be asked about
                pr_state = pr_state_of(has_pr, pr)
            else:
                pr = pr or (None if decision else pr_lookup(path, branch))
            if (
                delivery
            ):  # "done" is a PR and a passed check; the one gh lookup decides which failure it is
                answer = seen["doc"].get("structured_output")
                answer = answer if isinstance(answer, dict) else {}
                check = answer.get("check")
                passed = isinstance(check, dict) and check.get("passed") is True
                if report_only:
                    # ADR 0148: done is a report, a passed check and no PR. In this order: what was published first
                    report = answer.get("report")
                    if has_pr:
                        outcome, reason = "failed", "unexpected_pr"
                    elif has_pr is None:
                        outcome, reason = "failed", "pr_unknown"
                    elif not (isinstance(report, str) and report.strip()):
                        outcome, reason = "failed", "no_report"
                    elif not passed:
                        outcome, reason = "failed", "check_failed"
                elif pr is None:
                    outcome, reason = "failed", "not_delivered"
                elif not passed:
                    outcome, reason = "failed", "check_failed"
            # cleanup goes by the recorded PR, so a report-only attempt records only its own branch's (ADR 0148); a
            # PR with no "head" came from a lookup of this branch
            mine = pr and (not report_only or pr.get("head", branch) == branch)
            registry.update(
                job.job_id, attempt, outcome=outcome, **({"pr": pr["number"]} if mine else {})
            )
            log.info(
                "agent session ended", extra={"job_id": job.job_id, "status": reason or outcome}
            )
            # ADR 0139: where the time went; the overhead is this worker's clock, the rest is read from the session log
            overhead = {"to_first_claude_seconds": seen.get("first_claude", 0.0),
                        "checks_seconds": seen.get("checks_seconds", 0.0)}  # fmt: skip
            return _handback(job, brief, profile, seen["doc"], path, session, pr, seen["stamp"], name, waited[0],
                             outcome, reason, decision, pushed,
                             {**timing(), "timeline": timeline.build_timeline(profile.claude_config_dir, session,
                                                                              overhead, job.job_id,
                                                                              wall_started)},
                             stop_tried=stop is not None,
                             pr_stopped=stop.get("stopped") if stop else None, pr_state=pr_state)  # fmt: skip

        def stop_and_fail(reason: str, detail: str, message: str) -> bytes:
            """Stop the branch's PR, then end the job as a failed hand-back. The stop never raises, and its answer
            is only believed when it says so: anything else is "could not tell" (pr_stopped null)."""
            log.warning(
                "agent seed check failed: %s: %s", reason, detail, extra={"job_id": job.job_id}
            )
            try:
                stop = pr_stop(path, branch, message)
            except Exception as e:  # noqa: BLE001 - never hides the failure
                log.warning(
                    "agent PR stop failed (%s)", type(e).__name__, extra={"job_id": job.job_id}
                )
                stop = None
            if (
                not isinstance(stop, dict) or type(stop.get("stopped")) is not bool
            ):  # 1 == True: not a bool
                stop = {**(stop if isinstance(stop, dict) else {}), "stopped": None}
            pr = None
            if isinstance(stop.get("number"), int):
                pr = {"number": stop["number"], "url": stop.get("url") or "",
                      "auto_merge": stop.get("auto_merge") is not False}  # fmt: skip
            return finish("failed", reason, pr=pr, stop=stop)

        def seed_hand_back(also: str | None = None) -> bytes | None:
            """ADR 0140: a seed (a private, git-ignored input) in any commit of the job ends it as a failed hand-back
            (bad_input) before any push by the worker, and stops the PR the agent may already have opened. When the
            scan cannot run (no recorded base, a git failure or timeout), the PR is stopped the same way and the
            job ends with the scan's own reason: its contents are unchecked. Only the path is named. None when the
            job carries no seed. HEAD is always scanned; `also` is a commit about to be pushed (ADR 0142), for when
            HEAD is not on the job's branch."""
            if not profile.seed_files:
                return None
            try:
                if not base:  # an entry from before the base was recorded
                    raise JobFailed(
                        "bad_input", "cannot check seeds: no base recorded", retryable=False
                    )
                found = worktree.committed_seed(path, base, profile.seed_files)
                if found is None and also:
                    found = worktree.committed_seed(path, base, profile.seed_files, also)
            except JobFailed as e:
                return stop_and_fail(e.reason, str(e), UNCHECKED_SEED_COMMENT)
            if found is None:
                return None
            return stop_and_fail(
                "bad_input",
                f"seed file committed: {found}",
                f"Closed by the fleet worker: a seed file was committed (path: {found}). "
                "Its contents must not merge.",
            )

        def failed_with(e: JobFailed) -> bytes:
            """The failure hand-back. At the time limit (ADR 0142; claude's process tree is already stopped) the
            branch's tip is resolved once to a SHA; the seed check (of HEAD and of that SHA) comes first, as for any
            push of the worker's; then, unless the branch has an open PR or gh cannot say, that SHA is pushed: the
            branch's existing commits, without a PR and without committing what the agent left uncommitted. A push
            that does not happen or fails changes nothing: the commits stay in the worktree for the follow-up."""
            if e.reason != "timeout":
                return finish("failed", e.reason)
            sha = worktree.branch_sha(path, branch)
            if (stopped := seed_hand_back(sha)) is not None:
                return stopped
            if report_only:  # ADR 0148: the commits stay in the worktree
                return finish("failed", e.reason, pushed=False)
            pushed = False
            if sha is not None and sha != base:  # no empty branch is created
                try:
                    state = open_pr()[0]
                except Exception as err:  # noqa: BLE001 - a lookup that fails is "cannot tell"
                    log.warning(
                        "agent PR lookup failed (%s)",
                        type(err).__name__,
                        extra={"job_id": job.job_id},
                    )
                    state = None
                if state is False:
                    pushed = worktree.push_commits(path, branch, sha, base)
                else:  # fail closed: a PR with auto-merge on could merge half-done commits
                    log.warning(
                        "agent commits not pushed at the time limit: the branch has a PR or gh cannot say",
                        extra={"job_id": job.job_id},
                    )
                    return finish("failed", e.reason, pushed=False)
            if not pushed:
                log.warning(
                    "agent commits not pushed at the time limit", extra={"job_id": job.job_id}
                )
            return finish("failed", e.reason, pushed=pushed)

        def work() -> bytes:
            # Spec failure table: from here a failure completes the job with a failure hand-back, so it is not rerun
            # on a new branch (each able to open a PR) and a follow-up can resume the session. Two exceptions fail it
            # instead: claude never started (nothing to keep), and the usage limit past its wait (capacity).
            try:
                seen["first_claude"] = (
                    clock() - job_started
                )  # ADR 0139: the lease to claude's start
                seen["doc"] = _claude(profile, job.model, session, path, prompt, deadline, clock, resume,
                                      waited=waited)  # fmt: skip
            except ClaudeNotStarted:
                abandon()
                raise
            except UsageLimitExceeded:
                raise  # the attempt stays recorded with its worktree; cleanup takes it after 7 days without a PR
            except JobFailed as e:
                return failed_with(e)
            if (stopped := seed_hand_back()) is not None:
                return stopped
            decision = None
            may_push = True
            if decisions and _has_decision(seen["doc"]):
                # ADR 0129: the agent stopped to ask. Neither done nor failed: no PR, no checks, no resume loop.
                decision = parse_decision(seen["doc"]["structured_output"]["decision"])
                if decision is None:
                    return finish("failed", "bad_output")
                looked = open_pr()
                state = looked[0]  # see there: True, False, or None when gh cannot say
                if state is True and report_only:
                    # ADR 0148: it should have no PR, so this is unexpected_pr, whatever it asked. The question goes
                    # back with it, and the hand-back checks do not resume a session that stopped to ask
                    return finish("failed", "unexpected_pr", decision=decision, looked=looked)
                if state is True:
                    # a PR exists: the agent is delivering, so the stop is dropped and the normal path decides
                    log.warning(
                        "agent decision ignored: the job already has a PR",
                        extra={"job_id": job.job_id},
                    )
                    decision = None
                elif state is None:
                    # Fail closed: a PR with auto-merge on may exist, and a WIP commit pushed onto its branch could
                    # merge half-done work (a report-only job is pushed nothing anyway; its hand-back says
                    # pr_state "unknown"). The question still reaches the maintainer; the work stays in the worktree.
                    log.warning(
                        "agent decision: could not check for a PR, so the work is not pushed",
                        extra={"job_id": job.job_id},
                    )
                    may_push = False
            if decision is not None:
                pushed = False
                if may_push and not report_only:  # ADR 0148: nothing committed or pushed for it
                    pushed = worktree.save_and_push(path, branch, base, profile.seed_files)
                    if not pushed:
                        if (
                            stopped := seed_hand_back()
                        ) is not None:  # the worker's own commit may carry one
                            return stopped
                        log.warning(
                            "agent work could not be pushed for a decision",
                            extra={"job_id": job.job_id},
                        )
                return finish(
                    "needs_decision", None, decision=decision, pushed=pushed, looked=looked
                )
            try:
                keepalive()
                _settle_checks(
                    job.job_id,
                    profile,
                    job.model,
                    session,
                    path,
                    deadline,
                    clock,
                    keepalive,
                    seen,
                    waited,
                    decisions=decisions,
                    # ADR 0130: the checks are the job's peak; once they have run, free memory shows it
                    on_checked=(lambda: admission.reached(job.job_id)) if admission else None,
                    on_resume=(lambda: admission.unreach(job.job_id)) if admission else None,
                )
            except UsageLimitExceeded:
                raise
            except JobFailed as e:
                return failed_with(e)
            if (
                stopped := seed_hand_back()
            ) is not None:  # the resumed agent may have committed one
                return stopped
            if not seen["stamp"]["stamped"]:
                if clock() >= deadline[0]:
                    # the limit was reached inside the last check run: a timeout like any other (ADR 0142)
                    return failed_with(JobFailed("timeout", "time limit", retryable=True))
                return finish(
                    "failed", "bad_output"
                )  # the checks still fail after MAX_RESUMES resumes
            return finish("done", None, delivery=True)

        started = clock()
        attempt_no = len(registry.attempts(job.job_id))

        def build_report() -> bytes:
            return progress.build_progress(job_id=job.job_id, attempt=attempt_no, elapsed=clock() - started,
                                           config_dir=profile.claude_config_dir, session=session, cwd=path,
                                           base=base)  # fmt: skip

        with progress.reporting(build_report, send_progress, progress_interval, job.job_id):
            return work()

    agent.prompt_versions = ACCEPTED_VERSIONS
    agent.models = frozenset(MODEL_ALIASES)
    agent.wants_input = True
    agent.wants_progress = True
    agent.after_delivery = after_delivery
    if admission is not None:
        agent.admission = admission  # ADR 0130: the loop leases while it says there is room
    agent.holds = frozenset(
        {p.hold for p in at_start.values()}
        | {h for p in at_start.values() for b in p.builds for h in builds.static_holds(b)}
    )
    return agent
