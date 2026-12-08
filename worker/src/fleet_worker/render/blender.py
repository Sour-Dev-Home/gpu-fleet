"""The pinned Blender builds (ADR 0094): downloaded once per machine, sha256-checked, extracted safely, cached.

PINS is the pin table: per full version, per platform, the official portable archive's URL and its sha256, copied
from the `.sha256` file download.blender.org publishes beside the archives. A job's model is `blender-<version>`,
so a new pin is a new model and a new result key: results from another Blender are never served from the cache.
One row today (5.2.3, the version the first user's pipeline needs); a second version is one more row."""

import hashlib
import logging
import os
import platform
import re
import secrets
import shutil
import sys
import tarfile
import time
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .extract import UnsafeArchive, extract_tar, extract_zip
from .paths import cache_root

# download.blender.org answers automated clients with a Cloudflare challenge (HTTP 403), so two official mirrors come
# first and the main site last. The sha256 pin is the only trust anchor: a mirror is just a place to fetch bytes.
MIRRORS = (
    "https://mirrors.ocf.berkeley.edu/blender/release/",
    "https://ftp.nluug.nl/pub/graphics/blender/release/",
    "https://download.blender.org/release/",
)
ALLOWED_HOSTS = frozenset(urlsplit(m).hostname for m in MIRRORS)
MAX_REDIRECTS = 5
MARKER = ".fleet-complete"  # written last, holding the archive's sha256: a folder without it is never used
DEFAULT_VERSION = "5.2.3"
_SHA256 = re.compile(r"[0-9a-f]{64}")

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Build:
    urls: tuple[str, ...]  # tried in order; every one must be https on an ALLOWED_HOSTS host
    sha256: str
    top: str  # the archive's top folder
    exe: str  # the binary inside it


def _builds(version: str, linux_sha256: str, windows_sha256: str) -> dict[str, Build]:
    series = ".".join(version.split(".")[:2])

    def urls(file: str) -> tuple[str, ...]:
        return tuple(f"{m}Blender{series}/{file}" for m in MIRRORS)

    return {
        "linux-x64": Build(
            urls(f"blender-{version}-linux-x64.tar.xz"),
            linux_sha256,
            f"blender-{version}-linux-x64",
            "blender",
        ),
        "windows-x64": Build(
            urls(f"blender-{version}-windows-x64.zip"),
            windows_sha256,
            f"blender-{version}-windows-x64",
            "blender.exe",
        ),
    }


# The hashes from the official blender-5.2.3.sha256 (identical on two official mirrors).
PINS: dict[str, dict[str, Build]] = {
    "5.2.3": _builds(
        "5.2.3",
        linux_sha256="78486c018b4443efe5e75ab54c290ed8c15abafd249b862c2c9ce2530a918eec",
        windows_sha256="723f08a4401502561eb763cdeacf8745b31e5f3f154d287d3830d97cf75dc2fb",
    ),
}


class RenderUnavailable(SystemExit):
    """This machine cannot render with this build: no build for its platform or version, or the download failed or
    did not match its pin. A SystemExit, like smoke.ModelServerUnavailable: a worker running only `render` stops
    with the message; a runner list drops `render` with one log line (cli.build_runner)."""


def model_name(version: str) -> str:
    return f"blender-{version}"


def pinned_version(version: str) -> str:
    """`version` if it is pinned. ValueError names the pinned versions (fleet-render submit --blender)."""
    if version not in PINS:
        raise ValueError(f"no pinned Blender {version!r}; pinned: {', '.join(sorted(PINS))}")
    return version


def platform_key(system: str = sys.platform, machine: str | None = None) -> str:
    machine = (machine or platform.machine()).lower()
    if machine in ("x86_64", "amd64"):
        if system.startswith("linux"):
            return "linux-x64"
        if system == "win32":
            return "windows-x64"
    raise RenderUnavailable(
        f"fleet-worker: no pinned Blender build for {system}/{machine}; render is off"
    )


class _Failed(Exception):
    """One mirror did not give a usable archive; the message is the reason (safe to log: no URL query, no secrets)."""


def _allowed(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname in ALLOWED_HOSTS


def _download(http: httpx.Client, url: str, dest: Path) -> str:
    """Stream `url` into `dest` and return its sha256. Redirects are followed by hand so that every hop is checked
    against the allow-list BEFORE it is requested. Raises _Failed."""
    digest = hashlib.sha256()
    try:
        request = http.build_request("GET", url)
        for _ in range(MAX_REDIRECTS + 1):
            r = http.send(request, stream=True)
            try:
                if r.has_redirect_location:
                    nxt = r.next_request
                    if nxt is None or not _allowed(str(nxt.url)):
                        raise _Failed(
                            f"redirect to a host not allowed ({urlsplit(str(nxt.url)).hostname if nxt else '?'})"
                        )
                    request = nxt
                    continue
                if r.status_code != 200:
                    raise _Failed(f"HTTP {r.status_code}")
                with dest.open("wb") as out:
                    for chunk in r.iter_bytes(1 << 20):
                        digest.update(chunk)
                        out.write(chunk)
                return digest.hexdigest()
            finally:
                r.close()
    except httpx.HTTPError as e:
        raise _Failed(type(e).__name__) from None
    raise _Failed("too many redirects")


def _complete(folder: Path, sha256: str, exe: Path) -> bool:
    marker = folder / MARKER
    return (
        marker.is_file() and marker.read_text(encoding="ascii").strip() == sha256 and exe.is_file()
    )


_RENAME_PAUSE = 0.2  # seconds between tries; five tries wait at most 0.8 s


def _rename(work: Path, final: Path) -> None:
    # On Windows a virus scanner or the indexer can hold a file inside the fresh folder for a moment, and the folder's
    # rename then fails with WinError 5. A few short tries outlast it; a lock that stays still fails.
    for attempt in range(5):
        try:
            os.replace(work, final)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(_RENAME_PAUSE)


def ensure_blender(
    env: Mapping[str, str] = os.environ,
    version: str | None = None,
    http: httpx.Client | None = None,
    pins: Mapping[str, Mapping[str, Build]] | None = None,
    key: str | None = None,
) -> Path:
    """The Blender binary of `version` (default: DEFAULT_VERSION) for this platform, downloading and extracting it
    into <cache>/blender/<version>-<platform>/ the first time. Raises RenderUnavailable; leaves no partial folder."""
    pins = PINS if pins is None else pins
    version = DEFAULT_VERSION if version is None else version
    key = platform_key() if key is None else key
    build = pins.get(version, {}).get(key)
    if build is None:
        raise RenderUnavailable(
            f"fleet-worker: no pinned Blender {version} for {key}; render is off"
        )
    if not _SHA256.fullmatch(build.sha256):
        raise RenderUnavailable(
            f"fleet-worker: the Blender {version} {key} pin is not a sha256; render is off"
        )
    if not build.urls or not all(_allowed(u) for u in build.urls):
        raise RenderUnavailable(
            "fleet-worker: a Blender URL is not https on an allowed host; render is off"
        )
    root = cache_root(env) / "blender"
    final = root / f"{version}-{key}"
    exe = final / build.top / build.exe
    if _complete(final, build.sha256, exe):
        return exe
    root.mkdir(parents=True, exist_ok=True)
    tag = secrets.token_hex(4)
    part, work = root / f".download-{tag}.part", root / f".extract-{tag}"
    own = http is None
    http = http or httpx.Client(timeout=httpx.Timeout(30.0, read=300.0))
    try:
        last = "no URL"
        for url in build.urls:
            host = urlsplit(url).hostname
            try:
                if _download(http, url, part) == build.sha256:
                    break
                last = "the download does not match its pinned sha256"
            except _Failed as e:
                last = str(e)
            part.unlink(missing_ok=True)
            log.warning("Blender %s: %s failed (%s)", version, host, last)
        else:
            raise RenderUnavailable(
                f"fleet-worker: every mirror failed for Blender {version} (last: {last}); render is off"
            )
        try:
            if build.urls[0].endswith(".zip"):
                extract_zip(part, work)
            else:
                extract_tar(part, work, links=True)
        except (UnsafeArchive, tarfile.TarError, zipfile.BadZipFile) as e:
            raise RenderUnavailable(
                f"fleet-worker: the Blender archive was refused ({type(e).__name__})"
            ) from None
        if not (work / build.top / build.exe).is_file():
            raise RenderUnavailable(
                f"fleet-worker: the Blender archive has no {build.top}/{build.exe}"
            )
        (work / MARKER).write_text(build.sha256, encoding="ascii")
        if final.exists() and not _complete(final, build.sha256, exe):
            shutil.rmtree(final)  # a marker that does not match: never trusted
        try:
            _rename(work, final)
        except OSError:
            if not _complete(
                final, build.sha256, exe
            ):  # another worker here finished first: use its copy
                raise
    finally:
        part.unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)
        if own:
            http.close()
    return exe
