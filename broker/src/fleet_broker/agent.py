"""fleet-agent (ADR 0117): hand a Claude Code brief to a fleet worker, wait for its hand-back, send a follow-up.

    fleet-agent submit BRIEF --profile P --base COMMIT [--model claude-sonnet] [--requires NAME ...] [--serial-group G]
    fleet-agent wait JOB_ID [--interval SECONDS] [--timeout MINUTES]   (exit 4: the agent's outcome is failed)
    fleet-agent follow-up JOB_ID MESSAGE
    fleet-agent list [--limit N] [--offline] [--json]   (the outbox's jobs, newest first; never prints text)

The brief and the hand-back are `derived` text: they stay in this machine's outbox and inbox (FLEET_AGENT_OUTBOX,
FLEET_AGENT_INBOX; default under LOCALAPPDATA, never in a repo) and the worker copies them over the tailnet by SSH.
The broker gets the brief's hash, never its text, and records the hand-back's hash, which wait checks."""

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

from . import enqueue, transfer
from .enqueue import UploadFailed

PROMPT_VERSION = "agent-v1"
BRIEF_SCHEMA = "agent-brief-v1"
MODELS = ("claude-sonnet", "claude-opus")
# Every agent job's batch label: `fleet-progress agent` lists dead ones with their reason codes (a viewer cleared for
# `derived`), which the job-state query does not carry.
BATCH = "agent"
MAX_BRIEF_BYTES = 1024 * 1024
MAX_REQUIRES = 31  # the broker takes 32 names, one of them the profile
_COMMIT = re.compile(r"[0-9a-f]{40}")
_PROFILE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_NAME = re.compile(r"[A-Za-z0-9._:/+@-]{1,200}")  # the broker's Name (app.py NAME)
_CODE = re.compile(r"[a-z_]{1,40}")  # a hand-back's reason: a failure code, never text
EXIT_FAILED = 4  # wait: the hand-back's outcome is failed


class Refused(Exception):
    """A refusal to report on one line; never holds the brief, the hand-back or the token."""


def folder(env: dict[str, str], name: str, leaf: str) -> Path:
    given = env.get(name, "").strip()
    if given:
        return Path(given)
    base = env.get("LOCALAPPDATA", "").strip() or str(Path.home() / ".local" / "share")
    return Path(base) / "fleet" / "agent" / leaf


def write_brief(outbox: Path, doc: dict) -> str:
    """Write the brief as <sha256>.json (atomically) and return the sha256: the job's input_sha256."""
    raw = json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8")
    sha = hashlib.sha256(raw).hexdigest()
    outbox.mkdir(parents=True, exist_ok=True)
    tmp = outbox / f".{sha}.tmp"
    tmp.write_bytes(raw)
    os.replace(tmp, outbox / f"{sha}.json")
    return sha


def job_id_for(sha: str) -> str:
    return f"agent-{sha[:20]}"


def _post(env: dict[str, str], job: dict) -> None:
    base_url, token, allow_http = transfer.broker_from_env(env)
    status = enqueue.post_job_with_retries(base_url, token, job, allow_http)
    if status != 201:
        raise Refused(f"the broker answered {int(status)} to POST /jobs; the job is not queued")


def _state(env: dict[str, str], job_id: str) -> dict:
    base_url, token, allow_http = transfer.broker_from_env(env)
    return transfer.job_states(base_url, token, [job_id], sign=False, allow_http=allow_http)[0]


def read_handback(env: dict[str, str], job_id: str, sha: str) -> dict:
    path = folder(env, "FLEET_AGENT_INBOX", "inbox") / f"{job_id}.json"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise Refused(f"job {job_id} is done but its hand-back is not in the inbox") from None
    if hashlib.sha256(raw).hexdigest() != sha:
        raise Refused(
            f"the hand-back of job {job_id} in the inbox does not match the broker's hash"
        )
    return json.loads(raw)


def _read_brief(path: str) -> str:
    raw = Path(path).read_bytes()
    if len(raw) > MAX_BRIEF_BYTES:
        raise ValueError(f"the brief is over {MAX_BRIEF_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("the brief is not UTF-8") from None
    if not text.strip():
        raise ValueError("the brief is empty")
    return text


def submit(a: argparse.Namespace, env: dict[str, str]) -> int:
    if not _COMMIT.fullmatch(a.base):
        raise ValueError("--base is a full 40-character commit id (git rev-parse origin/main)")
    if not _PROFILE.fullmatch(a.profile):
        raise ValueError("--profile is lowercase letters, digits and -")
    if a.model not in MODELS:
        raise ValueError(f"--model is one of {', '.join(MODELS)}")
    if len(a.requires) > MAX_REQUIRES or not all(_NAME.fullmatch(r) for r in a.requires):
        raise ValueError(
            f"--requires takes up to {MAX_REQUIRES} names of A-Z a-z 0-9 . _ : / + @ -"
        )
    if a.serial_group is not None and not _NAME.fullmatch(a.serial_group):
        raise ValueError("--serial-group is a name of A-Z a-z 0-9 . _ : / + @ -")
    text = _read_brief(a.brief)
    transfer.broker_from_env(env)  # a missing token stops us before anything is written
    requires = sorted({f"profile:{a.profile}", *a.requires})
    doc = {"schema": BRIEF_SCHEMA, "profile": a.profile, "base_commit": a.base, "requires": requires,
           "text": text, "nonce": secrets.token_hex(8)}  # fmt: skip
    sha = write_brief(folder(env, "FLEET_AGENT_OUTBOX", "outbox"), doc)
    job = {"job_id": job_id_for(sha), "input_sha256": sha, "model": a.model, "prompt_version": PROMPT_VERSION,
           "data_class": "derived", "transport": "tailnet", "requires": requires, "batch": BATCH}  # fmt: skip
    if a.serial_group is not None:
        job["serial_group"] = a.serial_group
    _post(env, job)
    print(job["job_id"], flush=True)
    return 0


def wait(a: argparse.Namespace, env: dict[str, str], sleep, clock) -> int:
    """Exit 0: the hand-back's outcome is done. 4 (EXIT_FAILED): the agent ran and failed; the hand-back says why
    (a reason code) and can be followed up. 1: dead, cancelled, unknown or a refused hand-back. 3: --timeout."""
    deadline = clock() + a.timeout * 60 if a.timeout else None
    while True:
        st = _state(env, a.job_id)
        if st["state"] == "done":
            doc = read_handback(env, a.job_id, str(st.get("result_sha256") or ""))
            print(json.dumps(doc, indent=2, ensure_ascii=False), flush=True)
            if doc.get("outcome") == "failed":
                # a code only: the hand-back is derived text, and stderr lands in the main session's log
                reason = doc.get("reason")
                code = reason if isinstance(reason, str) and _CODE.fullmatch(reason) else "unknown"
                print(f"fleet-agent: job {a.job_id} failed: {code}", file=sys.stderr)
                return EXIT_FAILED
            print(f"fleet-agent: job {a.job_id} done", file=sys.stderr)
            return 0
        if st["state"] in ("dead", "cancelled"):
            print(f"fleet-agent: job {a.job_id} is {st['state']}; fleet-progress shows its reason code",
                  file=sys.stderr)  # fmt: skip
            return 1
        if st["state"] == "unknown":
            print(f"fleet-agent: job {a.job_id} is unknown", file=sys.stderr)
            return 1
        if deadline is not None and clock() >= deadline:
            print(f"fleet-agent: job {a.job_id} is still {st['state']}", file=sys.stderr)
            return 3
        sleep(a.interval)


def follow_up(a: argparse.Namespace, env: dict[str, str]) -> int:
    """A note for the same session on the same worker: a new job pinned (pinned_to) to the worker that did the first,
    which resumes that session in the kept worktree. Only a done job, whose hand-back is in the inbox, has one."""
    if not a.message.strip():
        raise ValueError("the message is empty")
    st = _state(env, a.job_id)
    if st["state"] != "done" or not st.get("done_by"):
        raise Refused(f"job {a.job_id} is {st['state']}: only a done job can be followed up")
    original = read_handback(env, a.job_id, str(st.get("result_sha256") or ""))
    if original.get("reason") == "setup":
        raise Refused(f"job {a.job_id} never ran (preflight failed): submit it again")
    profile, model = original.get("profile"), original.get("model")
    if not (isinstance(profile, str) and _PROFILE.fullmatch(profile)) or model not in MODELS:
        raise Refused(f"the hand-back of job {a.job_id} names no profile or model")
    requires = [f"profile:{profile}"]
    doc = {"schema": BRIEF_SCHEMA, "profile": profile, "follow_up_of": a.job_id, "message": a.message,
           "nonce": secrets.token_hex(8)}  # fmt: skip
    sha = write_brief(folder(env, "FLEET_AGENT_OUTBOX", "outbox"), doc)
    job = {"job_id": job_id_for(sha), "input_sha256": sha, "model": model, "prompt_version": PROMPT_VERSION,
           "data_class": "derived", "transport": "tailnet", "requires": requires, "pinned_to": st["done_by"],
           "batch": BATCH}  # fmt: skip
    _post(env, job)
    print(job["job_id"], flush=True)
    return 0


_SHA12 = re.compile(r"[0-9a-f]{12}")
_STATES = ("queued", "leased", "done", "dead", "cancelled", "unknown")
_OUTCOMES = ("done", "failed")
# The hand-back's pr.url is `gh pr view`'s url: https://github.com/<owner>/<repo>/pull/<n>. Only owner/repo#n is
# printed, so a query, a fragment or another host never reaches the screen.
_PR_URL = re.compile(
    r"https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})/pull/([0-9]{1,9})"
)
_WORKER = re.compile(r"[A-Za-z0-9._:/+@-]{1,64}")
_COLUMNS = (
    "submitted",
    "job_id",
    "profile",
    "base",
    "state",
    "outcome",
    "reason",
    "check",
    "pr",
    "worker",
)


def _pick(value: object, pattern: re.Pattern[str]) -> str | None:
    """The value only if it is a short code of the shape `pattern`; a hand-back or brief is derived text, so
    anything else (free text) becomes None and is never printed."""
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _read_small(path: Path) -> bytes:
    """The file's bytes; OSError if it cannot be read or is over MAX_BRIEF_BYTES. The stat is an early exit
    only; the read itself is capped, so a file that grows in between is never read whole."""
    if path.stat().st_size > MAX_BRIEF_BYTES:
        raise OSError("over the size limit")
    with path.open("rb") as f:
        raw = f.read(MAX_BRIEF_BYTES + 1)
    if len(raw) > MAX_BRIEF_BYTES:
        raise OSError("over the size limit")
    return raw


def _list_row(env: dict[str, str], path: Path, state: dict | None) -> dict:
    sha = path.stem
    job_id = job_id_for(sha)
    brief_ok = True
    try:
        brief = json.loads(_read_small(path))
    except (OSError, ValueError, RecursionError):  # a bad file is one unreadable row, never a crash
        brief, brief_ok = {}, False
    if not isinstance(brief, dict):
        brief, brief_ok = {}, False
    try:
        submitted = time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime))
    except OSError:
        submitted = None
    base = brief.get("base_commit")
    base = base[:12] if isinstance(base, str) else None
    row: dict = {
        "submitted": submitted,
        "job_id": job_id,
        "brief": "ok" if brief_ok else "unreadable",
        "profile": _pick(brief.get("profile"), _PROFILE),
        "base": _pick(base, _SHA12),
        "state": None if state is None else (state.get("state") if state.get("state") in _STATES else "?"),
        "handback": None, "outcome": None, "reason": None, "check_passed": None, "pr": None, "worker": None,
    }  # fmt: skip
    inbox_file = folder(env, "FLEET_AGENT_INBOX", "inbox") / f"{job_id}.json"
    try:
        raw = _read_small(inbox_file)
    except FileNotFoundError:
        return row
    except OSError:
        row["handback"] = "unreadable"
        return row
    expected = state.get("result_sha256") if state else None
    if expected is not None and hashlib.sha256(raw).hexdigest() != expected:
        row["handback"] = "mismatch"
        return row
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        doc = None
    if not isinstance(doc, dict):
        row["handback"] = "unreadable"
        return row
    row["handback"] = "ok" if expected is not None else "unverified"
    row["outcome"] = doc.get("outcome") if doc.get("outcome") in _OUTCOMES else None
    row["reason"] = _pick(doc.get("reason"), _CODE)
    check = doc.get("check")
    passed = check.get("passed") if isinstance(check, dict) else None
    row["check_passed"] = passed if isinstance(passed, bool) else None
    pr = doc.get("pr")
    if isinstance(pr, dict):
        number = pr.get("number")
        url = pr.get("url")
        m = _PR_URL.fullmatch(url) if isinstance(url, str) else None
        if m:
            row["pr"] = f"{m[1]}/{m[2]}#{m[3]}"
        elif isinstance(number, int) and not isinstance(number, bool) and 0 <= number < 10**9:
            row["pr"] = f"#{number}"
    row["worker"] = _pick(doc.get("worker"), _WORKER)
    return row


def _cell(row: dict, col: str) -> str:
    if col == "check":
        return {True: "yes", False: "no", None: "-"}[row["check_passed"]]
    if col == "profile" and row["brief"] == "unreadable":
        return "brief unreadable"
    if col == "outcome" and row["handback"] in ("mismatch", "unreadable"):
        return f"hand-back {row['handback']}"
    value = row.get(col)
    if value is None:
        return "-"
    return str(value)


def list_jobs(a: argparse.Namespace, env: dict[str, str]) -> int:
    """The jobs in the outbox, newest first, one line each: ids, enums, booleans, numbers, times and the PR
    reference only. The brief's text and the hand-back's summary, report and check output are derived text and
    are never printed. The broker is asked once for every state; if it fails, the state is `?`."""
    if a.limit < 1:
        raise ValueError("--limit is at least 1")
    outbox = folder(env, "FLEET_AGENT_OUTBOX", "outbox")
    files = (
        [p for p in outbox.glob("*.json") if re.fullmatch(r"[0-9a-f]{64}", p.stem)]
        if outbox.is_dir()
        else []
    )

    def mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except (
            OSError
        ):  # deleted or unreadable since the glob: it sorts last and shows as unreadable
            return 0.0

    files.sort(key=mtime, reverse=True)
    files = files[: a.limit]
    if not files:
        print("no agent jobs in the outbox" if not a.json else "[]", flush=True)
        return 0
    states: dict[str, dict] = {}
    if not a.offline:
        ids = [job_id_for(p.stem) for p in files]
        try:
            base_url, token, allow_http = transfer.broker_from_env(env)
            answers = transfer.job_states(base_url, token, ids, sign=False, allow_http=allow_http)
            states = {s["job_id"]: s for s in answers}
        except (UploadFailed, transfer.TransferError, ValueError, OSError, KeyError) as e:
            # Only the type name: an error's text may carry a broker answer or a path, never printed here.
            print(
                f"fleet-agent: the broker's states are not available ({type(e).__name__}); showing ?",
                file=sys.stderr,
            )
            states = {i: {"state": "?"} for i in ids}
    rows = [
        _list_row(env, p, None if a.offline else states.get(job_id_for(p.stem), {"state": "?"}))
        for p in files
    ]
    if a.json:
        print(json.dumps(rows, indent=2), flush=True)
        return 0
    table = [list(_COLUMNS)] + [[_cell(r, c) for c in _COLUMNS] for r in rows]
    widths = [max(len(line[i]) for line in table) for i in range(len(_COLUMNS))]
    for line in table:
        print("  ".join(cell.ljust(w) for cell, w in zip(line, widths)).rstrip(), flush=True)
    return 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fleet-agent", description="Run a Claude Code brief on a fleet worker."
    )
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("submit", help="queue a brief; prints the job id")
    s.add_argument("brief", help="a UTF-8 text file")
    s.add_argument("--profile", required=True, help="the worker's project profile, e.g. metaphor")
    s.add_argument("--base", required=True, help="the commit the worktree starts from (40 hex)")
    s.add_argument(
        "--model", default="claude-sonnet", help="claude-sonnet (default) or claude-opus"
    )
    s.add_argument(
        "--requires", nargs="*", default=[], help="requirement names, e.g. ghidra game:<16 hex>"
    )
    s.add_argument("--serial-group", help="at most one job of this group runs at a time")
    w = sub.add_parser(
        "wait", help="block until the hand-back is back; prints it (exit 4: outcome failed)"
    )
    w.add_argument("job_id")
    w.add_argument(
        "--interval", type=float, default=30.0, help="seconds between polls (default 30)"
    )
    w.add_argument("--timeout", type=float, help="give up after this many minutes (exit 3)")
    f = sub.add_parser(
        "follow-up",
        help="send a note to the same session on the same worker; prints the new job id",
    )
    f.add_argument("job_id")
    f.add_argument("message")
    ls = sub.add_parser(
        "list", help="the jobs in the outbox, newest first (ids and outcomes, never text)"
    )
    ls.add_argument("--limit", type=int, default=20, help="how many jobs (default 20)")
    ls.add_argument("--offline", action="store_true", help="do not ask the broker for states")
    ls.add_argument("--json", action="store_true", help="a JSON array instead of a table")
    return p


def main(
    argv: list[str] | None = None,
    env: dict[str, str] | None = None,
    sleep=time.sleep,
    clock=time.monotonic,
) -> int:
    env = dict(os.environ) if env is None else env
    a = _parser().parse_args(argv)
    try:
        if a.command == "submit":
            return submit(a, env)
        if a.command == "list":
            return list_jobs(a, env)
        if a.command == "follow-up":
            return follow_up(a, env)
        return wait(a, env, sleep, clock)
    except Refused as e:
        print(f"fleet-agent: {e}", file=sys.stderr)
        return 1
    except (UploadFailed, transfer.TransferError) as e:
        print(f"fleet-agent: {e}", file=sys.stderr)
        return 1
    except (
        ValueError,
        OSError,
    ) as e:  # bad arguments, an unreadable brief; messages never hold the token
        print(f"fleet-agent: {e}", file=sys.stderr)
        return 2
