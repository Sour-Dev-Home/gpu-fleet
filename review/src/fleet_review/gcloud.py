"""The admin token, read live from Google Secret Manager with the maintainer's own gcloud login (ADR 0069, spec
section 6), once per run. The value is returned and nothing else: never logged, never written. Failures are fixed
sentences for the panel; gcloud's own output (it can name the account) is never repeated."""

import os
import re
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable

SECRET = "fleet-admin-token"
TIMEOUT = 60  # seconds
INSTALL = "Install the Google Cloud CLI"
LOGIN = "Run `gcloud auth login`, then press Run again"
ACCESS = "Your account needs Secret Manager Secret Accessor on fleet-admin-token"
PROJECT = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")  # a Google Cloud project id
_LOGIN_MARKS = (
    "gcloud auth login",
    "Reauthentication",
    "invalid_grant",
    "refreshing your current auth tokens",
    "do not currently have an active account",
)
_DENIED_MARKS = ("PERMISSION_DENIED", "Permission denied", "does not have permission")


class TokenError(Exception):
    """A sentence for the panel. Never holds the token or gcloud's output."""


def kill_tree(proc: subprocess.Popen) -> None:
    """Kill proc and everything it started, by PID (never by process name). On Windows gcloud is gcloud.cmd:
    cmd.exe starts the SDK's python, and killing only cmd.exe leaves that python holding the pipes."""
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=15,
                check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    proc.kill()  # the direct child, if the tree kill could not run


def run_tree(argv: list[str], *, timeout: float, **_ignored) -> subprocess.CompletedProcess:
    """subprocess.run for a capture with a timeout that really bounds the wait: on timeout the whole process tree
    is killed and reaped, so no grandchild is left holding the pipes (or running)."""
    flags: dict = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        if sys.platform == "win32"
        else {"start_new_session": True}  # its own process group, for killpg
    )
    with subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        **flags,
    ) as proc:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                # Known edge: if the tree kill failed and a grandchild still holds a pipe, Popen.__exit__
                # below closes stdout and can then block without a bound; acceptable while taskkill /T works.
                pass
            raise
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def read_admin_token(
    project: str | None,
    *,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., subprocess.CompletedProcess] = run_tree,
) -> str:
    """`gcloud secrets versions access latest --secret=fleet-admin-token [--project=P]`: the token, stripped."""
    if project is not None and not PROJECT.fullmatch(project):
        raise TokenError(
            "gcp_project must be a Google Cloud project id"
        )  # a .cmd re-parses its arguments
    exe = which("gcloud")
    if exe is None:
        raise TokenError(INSTALL)
    argv = [exe, "secrets", "versions", "access", "latest", f"--secret={SECRET}"]
    if project:
        argv.append(f"--project={project}")
    try:
        done = run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise TokenError(INSTALL) from None
    except OSError:  # permission, a bad executable format: the text of these can carry a path
        raise TokenError("Could not start gcloud: reinstall the Google Cloud CLI") from None
    except subprocess.TimeoutExpired:
        raise TokenError(
            f"gcloud did not answer within {TIMEOUT} s: check the network, then press Run again"
        ) from None
    if done.returncode != 0:
        err = done.stderr or ""
        if any(m in err for m in _LOGIN_MARKS):
            raise TokenError(LOGIN)
        if any(m in err for m in _DENIED_MARKS):
            raise TokenError(ACCESS)
        raise TokenError(f"gcloud could not read {SECRET} (exit {done.returncode})")
    token = (done.stdout or "").strip()  # stdout only: a warning on stderr does not matter
    if not token or not (token.isascii() and token.isprintable() and " " not in token):
        raise TokenError(f"{SECRET} is empty or has spaces or control characters")
    return token
