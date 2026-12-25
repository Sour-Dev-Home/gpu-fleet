"""fleet-agent (ADR 0117): hand a Claude Code brief to a fleet worker, wait for its hand-back, send a follow-up.

    fleet-agent submit BRIEF --profile P --base COMMIT [--model claude-sonnet] [--requires NAME ...] [--serial-group G]
                       [--after JOB_ID ...]   (ADR 0130: start once those jobs are done and merged; --base "after")
                       [--report-only]   (ADR 0148: a report and no PR; its follow-ups stay report-only)
    fleet-agent wait JOB_ID [--interval SECONDS] [--timeout MINUTES]   (exit 4: failed, 5: needs a decision)
    fleet-agent watch JOB_ID [--interval SECONDS] [--timeout MINUTES]  (inbox files only, no token; same exits;
        an answered decision is followed to its follow-up job)
    fleet-agent follow-up JOB_ID MESSAGE   (also how a needs_decision job is answered; the answer runs as a new job,
        which `list` links: "-> id" on the original, "<- id" on the follow-up)
    fleet-agent list [--limit N] [--offline] [--json]   (the outbox's jobs, newest first; never prints text)
    fleet-agent relay --profile P [--profile Q ...] [--max-jobs 10] [--hours 12]   (ADR 0128: serves FLEET_AGENT_QUEUE)

The brief and the hand-back are `derived` text: they stay in this machine's outbox and inbox (FLEET_AGENT_OUTBOX,
FLEET_AGENT_INBOX; default under LOCALAPPDATA, never in a repo) and the worker copies them over the tailnet by SSH.
The broker gets the brief's hash, never its text, and records the hand-back's hash, which wait checks."""

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import time
import uuid
from pathlib import Path

from . import enqueue, transfer
from .enqueue import UploadFailed

PROMPT_VERSION = (
    "agent-v3"  # ADR 0141; the worker still accepts agent-v1 and agent-v2 jobs while old ones drain
)
BRIEF_SCHEMA = "agent-brief-v1"
MODELS = ("claude-sonnet", "claude-opus")
# Every agent job's batch label: `fleet-progress agent` lists dead ones with their reason codes (a viewer cleared for
# `derived`), which the job-state query does not carry.
BATCH = "agent"
MAX_BRIEF_BYTES = 1024 * 1024
# A request is JSON: a brief of MAX_BRIEF_BYTES grows up to 6x when escaped (\u00XX per control byte); _check_text
# enforces the brief's own limit.
MAX_REQUEST_BYTES = 6 * MAX_BRIEF_BYTES + 4096
MAX_REQUIRES = 31  # the broker takes 32 names, one of them the profile
MAX_AFTER = 10  # the broker's limit on `after` (ADR 0130)
AFTER_BASE = (
    "after"  # base_commit when the worker takes origin/main once the `after` jobs' PRs are merged
)
_COMMIT = re.compile(r"[0-9a-f]{40}")
_PROFILE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_NAME = re.compile(r"[A-Za-z0-9._:/+@-]{1,200}")  # the broker's Name (app.py NAME)
_CODE = re.compile(r"[a-z_]{1,40}")  # a hand-back's reason: a failure code, never text
EXIT_FAILED = 4  # wait, watch: the hand-back's outcome is failed
EXIT_DECISION = 5  # wait, watch: the agent stopped and needs a decision (ADR 0129)
_FILE_ID = re.compile(
    r"[A-Za-z0-9_][A-Za-z0-9._-]{0,199}"
)  # a file name in the inbox: no separator, no drive
_TOOL = re.compile(r"[A-Za-z0-9_:.-]{1,100}")
TODO_CHARS = 200
WATCH_TIMEOUT_MINUTES = 24 * 60.0  # a job that died before the agent ran never gets a hand-back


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


class Unconfirmed(Refused):
    """The broker did not answer the POST (status 0): the job may or may not exist. Carries its id."""

    def __init__(self, job_id: str):
        super().__init__(
            f"the broker did not answer POST /jobs; job {job_id} may be queued: check it before resubmitting"
        )
        self.job_id = job_id


def _post(env: dict[str, str], job: dict, before_post=None) -> None:
    base_url, token, allow_http = transfer.broker_from_env(env)
    if before_post is not None:
        before_post(job["job_id"])  # the id is known before the post: the relay records it first
    status = enqueue.post_job_with_retries(base_url, token, job, allow_http)
    if status == 0:
        raise Unconfirmed(job["job_id"])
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


def _check_submit(
    base: str,
    profile: str,
    model: str,
    requires: list[str],
    serial_group: str | None,
    after: list[str] | None = None,
) -> None:
    """The arguments' checks, shared by `submit` and the relay (ADR 0128). ValueError names the argument."""
    after = after or []
    if len(after) > MAX_AFTER or len(set(after)) != len(after):
        raise ValueError(f"--after takes up to {MAX_AFTER} different job ids")
    if not all(_JOB_ID.fullmatch(a) for a in after):
        raise ValueError("--after takes job ids (agent-<20 hex>)")
    if base == AFTER_BASE:
        if not after:
            raise ValueError(
                '--base "after" needs --after (the jobs whose work the base must hold)'
            )
    elif not _COMMIT.fullmatch(base):
        raise ValueError(
            '--base is a full 40-character commit id (git rev-parse origin/main), or "after" with --after'
        )
    if not _PROFILE.fullmatch(profile):
        raise ValueError("--profile is lowercase letters, digits and -")
    if model not in MODELS:
        raise ValueError(f"--model is one of {', '.join(MODELS)}")
    if len(requires) > MAX_REQUIRES or not all(_NAME.fullmatch(r) for r in requires):
        raise ValueError(
            f"--requires takes up to {MAX_REQUIRES} names of A-Z a-z 0-9 . _ : / + @ -"
        )
    if serial_group is not None and not _NAME.fullmatch(serial_group):
        raise ValueError("--serial-group is a name of A-Z a-z 0-9 . _ : / + @ -")


def _check_text(text: str) -> str:
    if len(text.encode("utf-8")) > MAX_BRIEF_BYTES:
        raise ValueError(f"the brief is over {MAX_BRIEF_BYTES} bytes")
    if not text.strip():
        raise ValueError("the brief is empty")
    return text


def _submit_job(env: dict[str, str], text: str, base: str, profile: str, model: str, requires: list[str],
                serial_group: str | None, before_post=None, after: list[str] | None = None,
                report_only: bool = False) -> str:  # fmt: skip
    """Write the brief to the outbox and post its job; returns the job id. The one path for CLI and relay.
    `after` (ADR 0130) goes in the brief too (without it the worker cannot find the predecessors' branches).
    `report_only` (ADR 0148) goes in the brief alone."""
    transfer.broker_from_env(env)  # a missing token stops us before anything is written
    requires = sorted({f"profile:{profile}", *requires})
    doc = {"schema": BRIEF_SCHEMA, "profile": profile, "base_commit": base, "requires": requires,
           "text": text, "nonce": secrets.token_hex(8)}  # fmt: skip
    if after:
        doc["after"] = list(after)  # only when given: a brief without it hashes as before
    if report_only:
        doc["report_only"] = True  # likewise
    sha = write_brief(folder(env, "FLEET_AGENT_OUTBOX", "outbox"), doc)
    job = {"job_id": job_id_for(sha), "input_sha256": sha, "model": model, "prompt_version": PROMPT_VERSION,
           "data_class": "derived", "transport": "tailnet", "requires": requires, "batch": BATCH}  # fmt: skip
    if serial_group is not None:
        job["serial_group"] = serial_group
    if after:
        job["after"] = list(after)
    _post(env, job, before_post)
    return job["job_id"]


def submit(a: argparse.Namespace, env: dict[str, str]) -> int:
    after = a.after or []
    base = a.base or (AFTER_BASE if after else None)
    if base is None:
        raise ValueError("--base is required (a 40-character commit id)")
    _check_submit(base, a.profile, a.model, a.requires, a.serial_group, after)
    text = _read_brief(a.brief)
    job_id = _submit_job(env, text, base, a.profile, a.model, a.requires, a.serial_group, after=after,
                         report_only=a.report_only)  # fmt: skip
    print(job_id, flush=True)
    return 0


def wait(a: argparse.Namespace, env: dict[str, str], sleep, clock) -> int:
    """Exit 0: the hand-back's outcome is done. 4 (EXIT_FAILED): the agent ran and failed; the hand-back says why
    (a reason code) and can be followed up. 5 (EXIT_DECISION): the agent stopped to ask; follow up with the answer. 1: dead, cancelled, unknown or a refused hand-back. 3: --timeout."""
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
            if doc.get("outcome") == "needs_decision":
                print(f"fleet-agent: job {a.job_id} needs a decision; answer with fleet-agent follow-up",
                      file=sys.stderr)  # fmt: skip
                return EXIT_DECISION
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


def _follow_up_job(env: dict[str, str], job_id: str, message: str, allowed: list[str] | None = None,
                   before_post=None) -> str:  # fmt: skip
    """A note for the same session on the same worker: a new job pinned (pinned_to) to the worker that did the first,
    which resumes that session in the kept worktree. Only a done job, whose hand-back is in the inbox, has one.
    Returns the new job id. The one path for CLI and relay."""
    if not message.strip():
        raise ValueError("the message is empty")
    st = _state(env, job_id)
    if st["state"] != "done" or not st.get("done_by"):
        raise Refused(f"job {job_id} is {st['state']}: only a done job can be followed up")
    original = read_handback(env, job_id, str(st.get("result_sha256") or ""))
    if original.get("reason") == "setup":
        raise Refused(f"job {job_id} never ran (preflight failed): submit it again")
    profile, model = original.get("profile"), original.get("model")
    if not (isinstance(profile, str) and _PROFILE.fullmatch(profile)) or model not in MODELS:
        raise Refused(f"the hand-back of job {job_id} names no profile or model")
    if allowed is not None and profile not in allowed:
        raise Refused(f"profile {profile} is not one of this relay's --profile values")
    requires = [f"profile:{profile}"]
    doc = {"schema": BRIEF_SCHEMA, "profile": profile, "follow_up_of": job_id, "message": message,
           "nonce": secrets.token_hex(8)}  # fmt: skip
    outbox = folder(env, "FLEET_AGENT_OUTBOX", "outbox")
    sha = write_brief(outbox, doc)
    job = {"job_id": job_id_for(sha), "input_sha256": sha, "model": model, "prompt_version": PROMPT_VERSION,
           "data_class": "derived", "transport": "tailnet", "requires": requires, "pinned_to": st["done_by"],
           "batch": BATCH}  # fmt: skip
    try:
        _post(env, job, before_post)
    except Unconfirmed:
        raise  # it may be queued: the brief stays, so the job's hand-back can still be checked
    except Refused:
        # certainly not queued: `list` and `watch` follow a job's newest follow-up brief, so drop this one
        _remove(outbox / f"{sha}.json")
        raise
    return job["job_id"]


def follow_up(a: argparse.Namespace, env: dict[str, str]) -> int:
    print(_follow_up_job(env, a.job_id, a.message), flush=True)
    return 0


_SUBMIT_KEYS = {"kind", "brief", "base", "profile", "requires", "serial_group", "model", "after",
                "report_only"}  # fmt: skip
_FOLLOW_UP_KEYS = {"kind", "job_id", "message"}


def _atomic_json(path: Path, doc: dict) -> None:
    """Write `doc` to a random, exclusively created temp name beside `path`, then replace `path` with it. A
    planted hard link or symlink at a predictable name is never written through; a destination that is a link is
    refused, and a hard-linked one is swapped as a directory entry (the other name keeps its bytes)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if _is_link(path):
        raise OSError("the destination is a link")
    tmp = path.with_name(f".{uuid.uuid4().hex}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps(doc).encode("utf-8"))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _parse_request(raw: bytes | None) -> dict:
    """A queue file's request from the bytes read once (None: unreadable or too big), or ValueError with a fixed
    reason: the file's content is derived text and is never echoed, not even in a parse error."""
    if raw is None or len(raw) > MAX_REQUEST_BYTES:
        raise ValueError("the request file is unreadable or over the size limit")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):  # UnicodeDecodeError is a ValueError
        raise ValueError("the request is not UTF-8 JSON") from None
    if not isinstance(doc, dict):
        raise ValueError("the request is not a JSON object")  # noqa: TRY004 (a refusal, caught as ValueError)
    kind = doc.get("kind")
    keys = (
        {"submit": _SUBMIT_KEYS, "follow_up": _FOLLOW_UP_KEYS}.get(kind)
        if isinstance(kind, str)
        else None
    )
    if keys is None:
        raise ValueError("kind is submit or follow_up")
    if set(doc) - keys:
        raise ValueError(f"a {kind} request takes only: {', '.join(sorted(keys))}")
    required = {"submit": ("brief", "base", "profile"), "follow_up": ("job_id", "message")}[kind]
    for key in required:
        if not isinstance(doc.get(key), str):
            raise ValueError(f"{key} is required and is text")  # noqa: TRY004
    for key in ("serial_group", "model"):
        if key in doc and not isinstance(doc[key], str):
            raise ValueError(f"{key} is text")
    if "requires" in doc and not (
        isinstance(doc["requires"], list) and all(isinstance(r, str) for r in doc["requires"])
    ):
        raise ValueError("requires is a list of text")
    if "after" in doc and not (
        isinstance(doc["after"], list) and all(isinstance(r, str) for r in doc["after"])
    ):
        raise ValueError("after is a list of text")
    if "report_only" in doc and type(doc["report_only"]) is not bool:  # 1 == True: not a bool
        raise ValueError("report_only is true or false")
    return doc


_REQUEST_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_UNCONFIRMED = (
    "unconfirmed: the broker did not answer; check queue/status/<id>.json before resubmitting"
)


_INTERRUPTED = (
    "interrupted: it may have been posted; check queue/status or fleet-agent list --offline"
)
_CLAIM = re.compile(
    r"([0-9a-f]{32})--([A-Za-z0-9._-]{1,106})\.json"
)  # work/<uuid>--<name>[.state].json
_JOB_ID = re.compile(r"agent-[0-9a-f]{20}")


def _valid_name(name: str) -> bool:
    """A request name the relay serves: .result and .state are its own file kinds, never a request's name."""
    return bool(_REQUEST_NAME.fullmatch(name)) and not name.endswith((".result", ".state"))


_HASH_LIMIT = 10 * MAX_REQUEST_BYTES


def _read_plain(p: Path) -> bytes | None:
    """A plain file's bytes, read once, or None if it is no plain file, unreadable or too big."""
    try:
        return _read_small(p, _HASH_LIMIT) if _plain_file(p) else None
    except OSError:
        return None


def _sha256_file(p: Path) -> str | None:
    """sha256 of a plain file's bytes (a result's in_reply_to), or None if it is no plain file or too big."""
    raw = _read_plain(p)
    return None if raw is None else hashlib.sha256(raw).hexdigest()


def _known_job_id(side: Path) -> str | None:
    """The job id a claim's sidecar recorded, only if it has the shape of one."""
    try:
        doc = json.loads(_read_small(side, 4096).decode("utf-8")) if _plain_file(side) else None
    except (OSError, ValueError):
        return None
    jid = doc.get("job_id") if isinstance(doc, dict) else None
    return jid if isinstance(jid, str) and _JOB_ID.fullmatch(jid) else None


def _remove(p: Path) -> None:
    try:
        p.unlink()
    except OSError:
        pass


class _Unsafe(Exception):
    """A relay folder is a link, a reparse point or not a folder: the relay stops (exit 2)."""


def _is_link(p: Path) -> bool:
    """A symlink, or on Windows any reparse point (a junction is one, made without admin rights)."""
    try:
        if p.is_symlink():
            return True
        attrs = getattr(os.lstat(p), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _plain_file(p: Path) -> bool:
    """A regular file that is not a link: lstat does not follow, unlike is_file()."""
    try:
        return stat.S_ISREG(os.lstat(p).st_mode) and not _is_link(p)
    except OSError:
        return False


class _Relay:
    def __init__(self, a: argparse.Namespace, env: dict[str, str]):
        self.a, self.env = a, env
        self.queue = folder(env, "FLEET_AGENT_QUEUE", "queue")
        self.done = self.queue / "done"
        self.status = self.queue / "status"
        self.work = self.queue / "work"  # claimed requests: relay-owned, one uuid name each
        self.attempts = 0  # posts tried, counted before the post: --max-jobs limits these
        self.jobs: list[
            str
        ] = []  # the ids this relay posted (or may have) in this run: follow-up targets
        self.recovered: list[
            str
        ] = []  # ids from old sidecars, at most --max-jobs: polled, never follow-up targets
        self.finished: set[str] = set()  # ids whose last status is final
        self.sidecar: Path | None = None  # the claim in hand's state file (job id, once known)
        self.attempted: str | None = (
            None  # the job id of this request's post, once the attempt hook ran
        )
        self.poll_errors: set[tuple[str, str]] = set()  # (job id, exception type) already reported

    def check_dirs(self) -> None:
        """Create the relay's folders; _Unsafe if one is a link or reparse point, which would redirect a move."""
        for label, p in (("queue", self.queue), ("done", self.done), ("status", self.status),
                         ("work", self.work)):  # fmt: skip
            try:
                if _is_link(p):
                    raise _Unsafe(f"the {label} folder is a link or reparse point")
                p.mkdir(parents=p is self.queue, exist_ok=True)
            except OSError:
                raise _Unsafe(f"the {label} folder cannot be made") from None
            if _is_link(p) or not p.is_dir():
                raise _Unsafe(f"the {label} folder is a link, a reparse point or not a folder")

    def _attempt(self, job_id: str) -> None:
        """Runs just before the post: records the job id beside the claim (so a restart knows it, N2), then counts
        the attempt. A sidecar that cannot be written stops the request before anything is posted."""
        if self.sidecar is not None:
            _atomic_json(self.sidecar, {"job_id": job_id})
        self.attempts += 1
        self.attempted = job_id

    def _cap(self) -> None:
        if self.attempts >= self.a.max_jobs:
            raise Refused(f"the relay's --max-jobs ({self.a.max_jobs}) is reached; restart it")

    def handle(self, raw: bytes | None) -> str:
        """The job id, or raises a refusal; the broker is called only after every check has passed. `raw` is the
        claim's bytes, read once: the same buffer that was hashed."""
        doc = _parse_request(raw)
        if doc["kind"] == "follow_up":
            if doc["job_id"] not in self.jobs:
                raise Refused("job_id is not a job this relay submitted in this run")
            self._cap()
            return _follow_up_job(self.env, doc["job_id"], doc["message"], self.a.profile,
                                  self._attempt)  # fmt: skip
        profile, model = doc["profile"], doc.get("model", "claude-sonnet")
        requires = doc.get("requires", [])
        after = doc.get("after", [])
        _check_submit(doc["base"], profile, model, requires, doc.get("serial_group"), after)
        unknown = [a for a in after if a not in self.jobs]
        if unknown:
            # The same rule as a follow-up: a session chains onto what this relay submitted in this run. (The other
            # choice, accepting the inbox's hand-backs, would need reading files and proves nothing about the id.)
            raise Refused("after names a job this relay did not submit in this run")
        if profile not in self.a.profile:
            raise Refused(f"profile {profile} is not one of this relay's --profile values")
        text = _check_text(doc["brief"])
        self._cap()
        return _submit_job(self.env, text, doc["base"], profile, model, requires,
                           doc.get("serial_group"), self._attempt, after,
                           doc.get("report_only", False))  # fmt: skip

    def _outcome(self, raw: bytes | None, plain: bool, valid: bool) -> tuple[dict, str]:
        """The result document and the stdout line. Never raises except _Unsafe; reasons are fixed text or a type name."""
        self.attempted = None
        try:
            if not valid:
                raise Refused(
                    "the request name is not 1-100 of A-Z a-z 0-9 . _ - (not .result or .state at the end)"
                )
            if not plain:
                raise Refused("the request is not a plain file")
            job_id = self.handle(raw)
            self.jobs.append(job_id)
            return {"job_id": job_id}, job_id
        except _Unsafe:
            raise
        except Exception as e:  # noqa: BLE001 (one bad request never stops the relay; a type name only)
            if isinstance(e, Unconfirmed):
                job_id = e.job_id
            elif self.attempted is not None and not isinstance(e, Refused):
                job_id = (
                    self.attempted
                )  # the post raised: the broker may have inserted the job (N3)
            else:
                job_id = None
            if job_id is not None:
                self.jobs.append(job_id)  # status-polled like any job
                return {"job_id": job_id, "error": _UNCONFIRMED}, f"unconfirmed: {job_id}"
            if isinstance(e, Refused | ValueError | UploadFailed | transfer.TransferError):
                reason = str(e) or type(e).__name__
            elif isinstance(e, OSError):  # its text holds local paths
                reason = f"file error: {type(e).__name__}"
            else:
                reason = f"internal error: {type(e).__name__}"
        return {"error": reason}, f"refused: {reason}"

    def _taken(self, name: str) -> bool:
        return any(
            os.path.lexists(self.done / f"{name}{suffix}") for suffix in (".json", ".result.json")
        )

    def serve(self, path: Path) -> None:
        """Claim the request by renaming it into work/<uuid>--<name>.json and serve only that file, once: whatever
        fails after the claim, the request is never seen again by the scan. If filing fails the claim stays, and
        the next start recovers it."""
        self.check_dirs()
        name = path.name[: -len(".json")]
        valid = _valid_name(name)
        base = f"{uuid.uuid4().hex}--{name if valid else 'rejected'}"
        claimed = self.work / f"{base}.json"
        self.sidecar = self.work / f"{base}.state.json"
        try:
            os.replace(path, claimed)
        except OSError:
            return  # held by another reader or gone: nothing was posted, the next scan tries again
        plain = _plain_file(claimed)
        raw = _read_plain(claimed)  # read once: the hash and the parse use this same buffer
        in_reply_to = None if raw is None else hashlib.sha256(raw).hexdigest()
        key = name if valid else f"rejected-{uuid.uuid4().hex[:8]}"
        shown = name if valid else "<invalid name>"
        taken = valid and self._taken(name)
        if taken:  # never overwrite an earlier request's result
            key = f"{name}-dup-{uuid.uuid4().hex[:8]}"
        outcome, line = self._outcome(raw, plain, valid and not taken)
        if taken:
            outcome, line = (
                {"error": "a request with this name was served before; use a unique name"},
                "refused: name reused",
            )
        outcome["in_reply_to"] = in_reply_to
        print(f"{shown}.json: {line}", flush=True)
        self.check_dirs()
        try:
            _atomic_json(self.done / f"{key}.result.json", outcome)
            os.replace(claimed, self.done / f"{key}.json")
        except OSError as e:
            print(
                f"fleet-agent: could not file {shown}.json: {type(e).__name__}",
                file=sys.stderr,
                flush=True,
            )
            return
        _remove(self.sidecar)

    def recover(self) -> None:
        """At start: every claim a dead relay (or a failed filing) left in work/ is filed as interrupted and never
        posted again. It may have been posted, so the result says to check; the sidecar's job id, if any, is
        reported and status-polled."""
        self.check_dirs()
        try:
            entries = sorted(self.work.iterdir())
        except OSError:
            return
        by_uid: dict[str, list[tuple[str, Path]]] = {}
        for p in entries:
            m = _CLAIM.fullmatch(p.name)
            if m:
                by_uid.setdefault(m.group(1), []).append((m.group(2), p))
        for files in by_uid.values():
            claims = [f for f in files if not f[0].endswith(".state")]
            if not claims:  # a sidecar alone is no request: it is deleted, never filed
                for _, p in files:
                    _remove(p)
                continue
            stem, claim = min(
                claims, key=lambda f: len(f[0])
            )  # the sidecar is the claim's stem + ".state"
            side = next((p for s, p in files if s == f"{stem}.state"), None)
            self._recover_one(stem, claim, side)

    def _recover_one(self, stem: str, claim: Path, side: Path | None) -> None:
        job_id = _known_job_id(side) if side is not None else None
        outcome: dict = {"error": _INTERRUPTED, "in_reply_to": _sha256_file(claim)}
        if job_id is not None:
            outcome = {"job_id": job_id, **outcome}
            if len(self.recovered) < self.a.max_jobs:  # status only, never a follow-up target
                self.recovered.append(job_id)
        valid = _valid_name(stem)
        if stem == "rejected" or not valid:
            key = f"rejected-{uuid.uuid4().hex[:8]}"
        elif self._taken(stem):
            key = f"{stem}-dup-{uuid.uuid4().hex[:8]}"
        else:
            key = stem
        print(f"{stem}.json: interrupted: {job_id or 'no job id known'}", flush=True)
        self.check_dirs()
        try:
            _atomic_json(self.done / f"{key}.result.json", outcome)
            os.replace(claim, self.done / f"{key}.json")
        except OSError as e:
            print(
                f"fleet-agent: could not file {stem}.json: {type(e).__name__}",
                file=sys.stderr,
                flush=True,
            )
            return
        if side is not None:
            _remove(side)

    def drain(self) -> None:
        self.check_dirs()
        try:
            files = sorted(p for p in self.queue.glob("*.json") if _plain_file(p))
        except OSError:
            return
        for path in files:
            self.serve(path)

    def poll_status(self) -> None:
        for job_id in [*self.jobs, *self.recovered]:
            if job_id in self.finished:
                continue
            try:
                snapshot = _state(self.env, job_id)
                state = snapshot["state"]
                state = state if state in _STATES else "unknown"
            except Exception as e:  # noqa: BLE001 (one failed poll is retried at the next interval)
                seen = (job_id, type(e).__name__)  # the type only, once: a message may hold a body
                if seen not in self.poll_errors:
                    self.poll_errors.add(seen)
                    print(
                        f"fleet-agent: status poll failed: {seen[1]}", file=sys.stderr, flush=True
                    )
                continue
            self.check_dirs()
            try:
                _atomic_json(self.status / f"{job_id}.json", {
                    "state": state,
                    "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                })  # fmt: skip
            except OSError:
                continue
            if state == "done":
                self._announce_decision(job_id, snapshot)
            if state in ("done", "dead", "cancelled"):
                self.finished.add(job_id)

    def _announce_decision(self, job_id: str, snapshot: dict) -> None:
        """ADR 0129: a done job whose hand-back says needs_decision. One line with the job id, never the question:
        the hand-back is derived text and this window must not echo it. Never raises."""
        try:
            doc = read_handback(self.env, job_id, str(snapshot.get("result_sha256") or ""))
            if doc.get("outcome") == "needs_decision":
                print(f"{job_id}: needs a decision", flush=True)
        except Exception:  # noqa: BLE001, S110 - a missing or unmatched hand-back is `wait`'s to report
            pass


def relay(a: argparse.Namespace, env: dict[str, str], sleep, clock) -> int:
    """ADR 0128: serve the queue folder until --hours pass or Ctrl+C. Exit 0 either way."""
    transfer.broker_from_env(env)  # no token, no relay
    for p in a.profile:
        if not _PROFILE.fullmatch(p):
            raise ValueError("--profile is lowercase letters, digits and -")
    if a.max_jobs < 1 or a.hours <= 0 or a.poll <= 0 or a.status_interval <= 0:
        raise ValueError("--max-jobs, --hours, --poll and --status-interval are positive")
    r = _Relay(a, env)
    try:
        r.recover()
    except _Unsafe as e:
        print(f"fleet-agent relay: refusing to run: {e}", file=sys.stderr, flush=True)
        return 2
    deadline = clock() + a.hours * 3600
    next_status = clock() + a.status_interval
    print(f"fleet-agent relay: serving {r.queue} for {a.hours} h, profiles {', '.join(a.profile)}, "
          f"at most {a.max_jobs} attempts", file=sys.stderr, flush=True)  # fmt: skip
    try:
        while clock() < deadline:
            r.drain()
            if clock() >= next_status:
                r.poll_status()
                next_status = clock() + a.status_interval
            sleep(a.poll)
    except _Unsafe as e:
        print(f"fleet-agent relay: stopping: {e}", file=sys.stderr, flush=True)
        return 2
    except KeyboardInterrupt:
        print("fleet-agent relay: stopped", file=sys.stderr, flush=True)
    return 0


_SHA12 = re.compile(r"[0-9a-f]{12}")
_STATES = ("queued", "leased", "done", "dead", "cancelled", "unknown")
_OUTCOMES = ("done", "failed", "needs_decision")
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
    "elapsed",
    "progress",
    "follow-up",
)


def _pick(value: object, pattern: re.Pattern[str]) -> str | None:
    """The value only if it is a short code of the shape `pattern`; a hand-back or brief is derived text, so
    anything else (free text) becomes None and is never printed."""
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _read_small(path: Path, limit: int = MAX_BRIEF_BYTES) -> bytes:
    """The file's bytes; OSError if it cannot be read or is over `limit`. The stat is an early exit
    only; the read itself is capped, so a file that grows in between is never read whole."""
    if path.stat().st_size > limit:
        raise OSError("over the size limit")
    with path.open("rb") as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise OSError("over the size limit")
    return raw


def _clean(value: object, cap: int) -> str | None:
    """One printable line of at most `cap` characters, or None. Control characters (an escape sequence, a newline)
    are dropped, so a progress file or hand-back cannot move the cursor or fake a table row."""
    if not isinstance(value, str):
        return None
    text = "".join(ch for ch in value if ch.isprintable())[:cap]
    return text or None


def _count(value: object) -> int | None:
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10**9
        else None
    )


def read_progress(env: dict[str, str], job_id: str) -> dict | None:
    """The latest `<job id>.progress.json` of a running job (ADR 0129), cut to four checked fields; None when there is
    none or it cannot be read (a copy in flight, a bad file). Never raises."""
    path = folder(env, "FLEET_AGENT_INBOX", "inbox") / f"{job_id}.progress.json"
    try:
        doc = json.loads(_read_small(path))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict):
        return None
    return {"elapsed_seconds": _count(doc.get("elapsed_seconds")), "last_tool": _pick(doc.get("last_tool"), _TOOL),
            "todo": _clean(doc.get("todo"), TODO_CHARS), "commits": _count(doc.get("commits"))}  # fmt: skip


def _progress_text(p: dict, *, long: bool) -> str:
    parts = []
    if p["elapsed_seconds"] is not None:
        parts.append(f"{p['elapsed_seconds'] // 60}m" + (" elapsed" if long else ""))
    if p["last_tool"]:
        parts.append(f"last tool {p['last_tool']}" if long else p["last_tool"])
    if p["commits"] is not None:
        parts.append(f"{p['commits']} commits" if long else f"{p['commits']}c")
    if p["todo"]:
        parts.append(f"todo: {p['todo']}" if long else p["todo"][:60])
    return (", " if long else " ").join(parts) or "-"


def _read_inbox_handback(env: dict[str, str], job_id: str) -> dict | None:
    """The hand-back in the inbox, unchecked against the broker (watch has no token); None until a complete one is
    there, so a copy still in flight is read again next time."""
    try:
        doc = json.loads(_read_small(folder(env, "FLEET_AGENT_INBOX", "inbox") / f"{job_id}.json"))
    except (OSError, ValueError, RecursionError):
        return None
    return doc if isinstance(doc, dict) else None


def _num(x: object) -> float:
    return float(x) if isinstance(x, int | float) and not isinstance(x, bool) else 0.0


def timeline(a: argparse.Namespace, env: dict[str, str]) -> int:
    """ADR 0139: print where a job's time went, from its hand-back in the inbox (no broker, no token). The timeline
    holds seconds, counts and kind names only; each is printed as a number or a short name, nothing else is."""
    doc = _read_inbox_handback(env, a.job_id)
    if doc is None:
        raise Refused(f"job {a.job_id} has no hand-back in the inbox")
    t = doc.get("timeline")
    if not isinstance(t, dict):
        print("no timeline")
        return 0
    model, tools = _num(t.get("model_seconds")), _num(t.get("tool_seconds"))
    whole = (model + tools) or 1.0
    print(f"model {model:.1f} s ({model / whole:.0%}), tools {tools:.1f} s ({tools / whole:.0%})")
    print("(model and tool time can overlap, so together they can exceed the job's elapsed time)")
    by_kind = t.get("by_kind") if isinstance(t.get("by_kind"), dict) else {}
    rows = [(str(k)[:100], v) for k, v in by_kind.items() if isinstance(v, dict)]
    print("by kind:")
    for k, v in sorted(rows, key=lambda r: -_num(r[1].get("seconds"))):
        print(f"  {k:<20} {int(_num(v.get('calls'))):>4} calls  {_num(v.get('seconds')):>9.1f} s")
    print("slowest:")
    for s in t.get("slowest") if isinstance(t.get("slowest"), list) else []:
        if isinstance(s, dict):
            print(f"  {str(s.get('kind'))[:100]:<20} {_num(s.get('seconds')):>9.1f} s")
    o = t.get("overhead") if isinstance(t.get("overhead"), dict) else {}
    print(f"overhead: to first claude {_num(o.get('to_first_claude_seconds')):.1f} s, "
          f"checks {_num(o.get('checks_seconds')):.1f} s")  # fmt: skip
    return 0


def watch(a: argparse.Namespace, env: dict[str, str], sleep, clock) -> int:
    """Print the job's progress every --interval seconds until its hand-back is in the inbox, then its outcome. Reads
    inbox files only: no broker, no token. Exit codes as `wait`: 0 done, 4 failed, 5 needs_decision; 1: an outcome it does not
    know; 3: --timeout (default 24 h; watch cannot see a dead or cancelled job, `wait` can). A needs_decision job
    whose decision was answered is followed to its newest follow-up, and --timeout covers the whole chain."""
    if not _FILE_ID.fullmatch(a.job_id):
        raise ValueError("the job id is a file name: letters, digits, . _ -")
    deadline = clock() + a.timeout * 60 if a.timeout else None
    job_id, seen = a.job_id, {a.job_id}
    while True:
        doc = _read_inbox_handback(env, job_id)
        if doc is not None:
            nxt = _follow_ups(env).get(job_id) if doc.get("outcome") == "needs_decision" else None
            if nxt is not None and nxt not in seen:
                # the decision was answered: the answer runs as a job of its own, so watch that one
                print(f"{job_id}: decision answered; watching its follow-up {nxt}", flush=True)
                job_id = nxt
                seen.add(nxt)
                continue
            return _print_outcome(job_id, doc)
        p = read_progress(env, job_id)
        print(
            f"{job_id}: " + (_progress_text(p, long=True) if p else "no progress report yet"),
            flush=True,
        )
        if deadline is not None and clock() >= deadline:
            print(
                f"fleet-agent: job {job_id} has no hand-back after {a.timeout:g} minutes; "
                "`fleet-agent wait` shows a dead or cancelled job",
                file=sys.stderr,
            )
            return 3
        sleep(a.interval)


def _print_outcome(job_id: str, doc: dict) -> int:
    outcome = doc.get("outcome")
    print(f"{job_id}: outcome: {outcome if outcome in _OUTCOMES else 'unknown'}", flush=True)
    state = doc.get("pr_state")  # ADR 0148: a report-only job's, which should have no PR
    if state == "unknown":
        print("pr: unknown (gh could not say whether one exists)", flush=True)
    elif state == "found":
        pr = doc.get("pr")
        number = pr.get("number") if isinstance(pr, dict) else None
        print(f"pr: found (#{number if type(number) is int else '?'})", flush=True)
    if outcome == "needs_decision":
        d = doc.get("decision") if isinstance(doc.get("decision"), dict) else {}
        print(f"question: {_clean(d.get('question'), 1000) or '-'}")
        options = d.get("options") if isinstance(d.get("options"), list) else []
        for n, option in enumerate(options[:6], 1):
            print(f"  {n}. {_clean(option, 500) or '-'}")
        print(f"recommendation: {_clean(d.get('recommendation'), 1000) or '-'}", flush=True)
        print(f'answer with: fleet-agent follow-up {job_id} "<your decision>"', flush=True)
        return EXIT_DECISION
    if outcome == "failed":
        reason = doc.get("reason")
        print(
            f"reason: {reason if isinstance(reason, str) and _CODE.fullmatch(reason) else 'unknown'}",
            flush=True,
        )
        return EXIT_FAILED
    if outcome == "done":
        return 0
    return 1  # an outcome this version does not know: never a success


def _brief_after(brief: dict) -> list[str]:
    """The predecessor ids a brief names (ADR 0130), only those with the shape of a job id."""
    after = brief.get("after")
    if not isinstance(after, list):
        return []
    return [a for a in after[:MAX_AFTER] if isinstance(a, str) and _JOB_ID.fullmatch(a)]


def _follow_ups(env: dict[str, str]) -> dict[str, str]:
    """Each job id that has been followed up -> its newest follow-up's job id, from the outbox briefs. A follow-up is
    a job of its own (its own id, progress and hand-back), so without this a job that stopped for a decision shows
    that stop forever."""
    outbox = folder(env, "FLEET_AGENT_OUTBOX", "outbox")
    newest: dict[str, tuple[float, str]] = {}
    for p in outbox.glob("*.json") if outbox.is_dir() else []:
        if not re.fullmatch(r"[0-9a-f]{64}", p.stem):
            continue
        of = _pick((_read_brief_doc(p) or {}).get("follow_up_of"), _JOB_ID)
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        key = (
            mtime,
            job_id_for(p.stem),
        )  # the id breaks a tie, so a copied outbox gives the same answer
        if of is not None and (of not in newest or key > newest[of]):
            newest[of] = key
    return {of: jid for of, (_, jid) in newest.items()}


def _read_brief_doc(path: Path) -> dict | None:
    try:
        brief = json.loads(_read_small(path))
    except (OSError, ValueError, RecursionError):
        return None
    return brief if isinstance(brief, dict) else None


def _elapsed_text(seconds: object) -> str | None:
    """`1h02m`, `5m03s` or `42s` for a hand-back's elapsed_seconds; None if it is not a sane number."""
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, int | float)
        or not 0 <= seconds < 10**7
    ):
        return None
    s = int(seconds)
    if s >= 3600:
        return f"{s // 3600}h{s % 3600 // 60:02d}m"
    return f"{s // 60}m{s % 60:02d}s" if s >= 60 else f"{s}s"


def _list_row(
    env: dict[str, str],
    path: Path,
    state: dict | None,
    states: dict | None = None,
    follow_ups: dict[str, str] | None = None,
) -> dict:
    sha = path.stem
    job_id = job_id_for(sha)
    brief = _read_brief_doc(path)
    brief_ok = brief is not None
    brief = brief or {}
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
        "progress": None, "blocked_by": None, "elapsed": None,
        "follow_up_of": _pick(brief.get("follow_up_of"), _JOB_ID),
        "followed_by": (follow_ups or {}).get(job_id),
    }  # fmt: skip
    if row["state"] == "queued" and states is not None:
        # ADR 0130: a queued job waits while a predecessor is not done; name the first one that is not
        for pre in _brief_after(brief):
            if states.get(pre, {}).get("state") != "done":
                row["blocked_by"] = pre
                break
    inbox_file = folder(env, "FLEET_AGENT_INBOX", "inbox") / f"{job_id}.json"
    try:
        raw = _read_small(inbox_file)
    except FileNotFoundError:
        if row["state"] in (
            None,
            "?",
            "leased",
        ):  # still running (or unknown): the latest report, if any
            row["progress"] = read_progress(env, job_id)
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
    row["elapsed"] = _elapsed_text(doc.get("elapsed_seconds"))
    return row


def _cell(row: dict, col: str) -> str:
    if col == "check":
        return {True: "yes", False: "no", None: "-"}[row["check_passed"]]
    if col == "progress":
        return _progress_text(row["progress"], long=False) if row["progress"] else "-"
    if col == "profile" and row["brief"] == "unreadable":
        return "brief unreadable"
    if col == "follow-up":
        if row["followed_by"]:
            return f"-> {row['followed_by']}"
        return f"<- {row['follow_up_of']}" if row["follow_up_of"] else "-"
    if col == "state" and row["blocked_by"]:
        return f"blocked by {row['blocked_by']}"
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
        # ADR 0130: ask for each job's predecessors too, to say which one a queued job is blocked by
        for p in files:
            for pre in _brief_after(_read_brief_doc(p) or {}):
                if pre not in ids:
                    ids.append(pre)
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
    follow_ups = _follow_ups(env)
    rows = [
        _list_row(
            env,
            p,
            None if a.offline else states.get(job_id_for(p.stem), {"state": "?"}),
            None if a.offline else states,
            follow_ups,
        )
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
    s.add_argument(
        "--base",
        help='the commit the worktree starts from (40 hex), or "after" (the default with --after): origin/main once '
        "the --after jobs' PRs are merged",
    )
    s.add_argument(
        "--after",
        action="append",
        default=[],
        metavar="JOB_ID",
        help="start only once this job is done and its PR merged (repeatable, up to 10; ADR 0130)",
    )
    s.add_argument(
        "--model", default="claude-sonnet", help="claude-sonnet (default) or claude-opus"
    )
    s.add_argument(
        "--requires", nargs="*", default=[], help="requirement names, e.g. ghidra game:<16 hex>"
    )
    s.add_argument("--serial-group", help="at most one job of this group runs at a time")
    s.add_argument(
        "--report-only",
        action="store_true",
        help="the job delivers a report and no PR, and nothing is pushed; its follow-ups too (ADR 0148)",
    )
    w = sub.add_parser(
        "wait", help="block until the hand-back is back; prints it (exit 4: outcome failed)"
    )
    w.add_argument("job_id")
    w.add_argument(
        "--interval", type=float, default=30.0, help="seconds between polls (default 30)"
    )
    w.add_argument("--timeout", type=float, help="give up after this many minutes (exit 3)")
    wt = sub.add_parser(
        "watch",
        help="print a job's progress until its hand-back is in the inbox (exit 4 failed, 5 needs a decision)",
    )
    wt.add_argument("job_id")
    wt.add_argument(
        "--interval", type=float, default=30.0, help="seconds between reports (default 30)"
    )
    wt.add_argument(
        "--timeout",
        type=float,
        default=WATCH_TIMEOUT_MINUTES,
        help="give up after this many minutes (exit 3; default 24 h)",
    )
    tl = sub.add_parser(
        "timeline",
        help="where a done job's time went: model, tools by kind, slowest calls (ADR 0139)",
    )
    tl.add_argument("job_id")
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
    rl = sub.add_parser(
        "relay",
        help="serve request files from the queue folder until --hours pass (ADR 0128); Ctrl+C stops it",
    )
    rl.add_argument(
        "--profile", action="append", required=True, help="an allowed profile (repeatable)"
    )
    rl.add_argument(
        "--max-jobs", type=int, default=10, help="submits and follow-ups per start (default 10)"
    )
    rl.add_argument("--hours", type=float, default=12.0, help="exit after this long (default 12)")
    rl.add_argument(
        "--poll", type=float, default=2.0, help="seconds between queue scans (default 2)"
    )
    rl.add_argument(
        "--status-interval",
        type=float,
        default=60.0,
        help="seconds between job state polls (default 60)",
    )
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
        if a.command == "relay":
            return relay(a, env, sleep, clock)
        if a.command == "watch":
            return watch(a, env, sleep, clock)
        if a.command == "timeline":
            return timeline(a, env)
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
