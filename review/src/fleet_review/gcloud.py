"""The admin token, read live from Google Secret Manager with the maintainer's own gcloud login (ADR 0069, spec
section 6), once per run. The value is returned and nothing else: never logged, never written. Failures are fixed
sentences for the panel; gcloud's own output (it can name the account) is never repeated."""

import shutil
import subprocess
from collections.abc import Callable

SECRET = "fleet-admin-token"
TIMEOUT = 60  # seconds
INSTALL = "Install the Google Cloud CLI"
LOGIN = "Run `gcloud auth login`, then press Run again"
ACCESS = "Your account needs Secret Manager Secret Accessor on fleet-admin-token"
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


def read_admin_token(
    project: str | None,
    *,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> str:
    """`gcloud secrets versions access latest --secret=fleet-admin-token [--project=P]`: the token, stripped."""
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
