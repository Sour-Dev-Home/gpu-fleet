"""The brief and the hand-back over the tailnet (ADR 0117): scp from the submitter's outbox, scp to its inbox. The
broker holds only their hashes; the store checks the brief's against the job's input_sha256 before anyone reads it."""

import hashlib
import re
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Protocol

from ..loop import JobFailed, TransientError
from ..proc import run_tree
from ..protocol import Lease

# A job id or file name used on both machines: no separator, no drive, no option-like start.
SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,199}")
_HOST = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}"
)  # an SSH config alias or a tailnet name; never "-o..."
DEFAULT_OUTBOX = (
    "AppData/Local/fleet/agent/outbox"  # relative to the submitter's home (Windows OpenSSH)
)
DEFAULT_INBOX = "AppData/Local/fleet/agent/inbox"
SCP_TIMEOUT = 600


class TailnetError(Exception):
    """A copy failed. The message is the exit code only: scp's own text can name hosts and paths."""


class Tailnet(Protocol):
    def fetch(self, name: str, dest: Path) -> None: ...

    def send(self, src: Path, name: str) -> None: ...


class ScpTailnet:
    def __init__(
        self, host: str, outbox: str, inbox: str, run: Callable = run_tree, scp: str = "scp"
    ) -> None:
        self.host, self.outbox, self.inbox = host, outbox.rstrip("/"), inbox.rstrip("/")
        self.run, self.scp = run, scp

    def _copy(self, src: str, dst: str) -> None:
        # -B: never prompt (keys only); -q: no progress meter in the worker log
        argv = [self.scp, "-q", "-B", "-o", "ConnectTimeout=15", src, dst]
        try:
            proc = self.run(argv, capture_output=True, text=True, timeout=SCP_TIMEOUT, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise TailnetError(f"scp did not run: {type(e).__name__}") from None
        if proc.returncode != 0:
            raise TailnetError(f"scp exit {proc.returncode}")

    def fetch(self, name: str, dest: Path) -> None:
        self._copy(f"{self.host}:{self.outbox}/{name}", str(dest))

    def send(self, src: Path, name: str) -> None:
        self._copy(str(src), f"{self.host}:{self.inbox}/{name}")


class FolderTailnet:
    """Both folders on this machine: the tests' stand-in, and a submitter that is also the worker."""

    def __init__(self, outbox: Path, inbox: Path) -> None:
        self.outbox, self.inbox = Path(outbox), Path(inbox)

    def fetch(self, name: str, dest: Path) -> None:
        try:
            dest.write_bytes((self.outbox / name).read_bytes())
        except OSError as e:
            raise TailnetError(type(e).__name__) from None

    def send(self, src: Path, name: str) -> None:
        self.inbox.mkdir(parents=True, exist_ok=True)
        (self.inbox / name).write_bytes(src.read_bytes())


def scp_tailnet_from_env(env: Mapping[str, str]) -> ScpTailnet:
    host = env.get("FLEET_AGENT_SUBMITTER", "").strip()
    if not _HOST.fullmatch(host):
        raise SystemExit(
            "fleet-worker: FLEET_AGENT_SUBMITTER must be an SSH host alias (letters, digits, . _ -)"
        )
    outbox = env.get("FLEET_AGENT_REMOTE_OUTBOX", "").strip() or DEFAULT_OUTBOX
    inbox = env.get("FLEET_AGENT_REMOTE_INBOX", "").strip() or DEFAULT_INBOX
    for name, value in (("FLEET_AGENT_REMOTE_OUTBOX", outbox), ("FLEET_AGENT_REMOTE_INBOX", inbox)):
        if value.startswith("-") or any(c in value for c in "\n\r:"):
            raise SystemExit(f"fleet-worker: {name} must be a plain folder path on the submitter")
    return ScpTailnet(host, outbox, inbox)


class TailnetStore:
    """The ResultStore for one tailnet lease: the input is `<input_sha256>.json` in the submitter's outbox, the result
    goes to `<job_id>.json` in its inbox, and `declared` tells the loop what to report at /complete."""

    def __init__(self, lease: Lease, tailnet: Tailnet) -> None:
        self.lease, self.tailnet = lease, tailnet
        self.declared: tuple[str, int] | None = None

    def fetch_input_to(self, dest: Path) -> None:
        job = self.lease.job
        if not SAFE_NAME.fullmatch(job.job_id):
            raise JobFailed("bad_input", "job id is not a safe file name", retryable=False)
        if not re.fullmatch(r"[0-9a-f]{64}", job.input_sha256):
            raise JobFailed("bad_input", "input hash is not a sha256", retryable=False)
        try:
            self.tailnet.fetch(f"{job.input_sha256}.json", dest)
        except TailnetError as e:
            dest.unlink(missing_ok=True)  # a half-copied brief is never left to be read
            raise JobFailed(
                "bad_input", f"brief not reachable over the tailnet ({e})", retryable=True
            ) from None
        if hashlib.sha256(dest.read_bytes()).hexdigest() != job.input_sha256:
            dest.unlink(missing_ok=True)
            raise JobFailed("bad_input", "brief does not match its hash", retryable=False)

    def exists(self, key: str) -> bool:
        return False  # the hand-back is on the submitter; a rerun makes a new one

    def put(self, key: str, data: bytes) -> None:
        job_id = self.lease.job.job_id
        if not SAFE_NAME.fullmatch(
            job_id
        ):  # checked at fetch already; a backstop for a path built from it
            raise ValueError("job id is not a safe file name")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "handback.json"
            src.write_bytes(data)
            try:
                self.tailnet.send(src, f"{job_id}.json")
            except TailnetError as e:
                raise TransientError(f"hand-back copy failed ({e})") from None
        self.declared = (hashlib.sha256(data).hexdigest(), len(data))

    def send_progress(self, data: bytes) -> None:
        """ADR 0129: `<job_id>.progress.json` into the same inbox. Not the result: nothing is declared, and a
        failure raises TailnetError for the reporter to log and skip."""
        job_id = self.lease.job.job_id
        if not SAFE_NAME.fullmatch(job_id):
            raise ValueError("job id is not a safe file name")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "progress.json"
            src.write_bytes(data)
            self.tailnet.send(src, f"{job_id}.progress.json")
