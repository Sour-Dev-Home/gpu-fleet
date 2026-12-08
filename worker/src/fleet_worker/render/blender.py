"""The pinned Blender builds (ADR 0094): downloaded once per machine, sha256-checked, extracted safely, cached.

PINS is the pin table: per full version, per platform, the official portable archive's URL and its sha256, copied
from the `.sha256` file download.blender.org publishes beside the archives. A job's model is `blender-<version>`,
so a new pin is a new model and a new result key: results from another Blender are never served from the cache.
One row today (5.2.3, the version the first user's pipeline needs); a second version is one more row."""

import hashlib
import os
import platform
import secrets
import shutil
import sys
import tarfile
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import httpx

from .extract import UnsafeArchive, extract_tar, extract_zip
from .paths import cache_root

OFFICIAL = "https://download.blender.org/release/"
MARKER = ".fleet-complete"  # written last, holding the archive's sha256: a folder without it is never used
DEFAULT_VERSION = "5.2.3"


@dataclass(frozen=True)
class Build:
    url: str
    sha256: str
    top: str  # the archive's top folder
    exe: str  # the binary inside it


def _builds(version: str, linux_sha256: str, windows_sha256: str) -> dict[str, Build]:
    series = ".".join(version.split(".")[:2])
    base = f"{OFFICIAL}Blender{series}/blender-{version}"
    return {
        "linux-x64": Build(
            f"{base}-linux-x64.tar.xz", linux_sha256, f"blender-{version}-linux-x64", "blender"
        ),
        "windows-x64": Build(
            f"{base}-windows-x64.zip",
            windows_sha256,
            f"blender-{version}-windows-x64",
            "blender.exe",
        ),
    }


# Task 1 Step 1: the hashes from blender-5.2.3.sha256, checked against the downloaded archives.
# NOT FILLED YET: download.blender.org refused the plain fetch (HTTP 403); the maintainer fills these.
PINS: dict[str, dict[str, Build]] = {
    "5.2.3": _builds(
        "5.2.3",
        linux_sha256="sha256 of blender-5.2.3-linux-x64.tar.xz from Step 1",
        windows_sha256="sha256 of blender-5.2.3-windows-x64.zip from Step 1",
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


def _download(http: httpx.Client, url: str, dest: Path) -> str:
    if not url.startswith(OFFICIAL):
        raise RenderUnavailable(
            "fleet-worker: a Blender URL not on download.blender.org; render is off"
        )
    digest = hashlib.sha256()
    try:
        with http.stream("GET", url, follow_redirects=True) as r:
            if r.status_code != 200 or r.url.scheme != "https":
                raise RenderUnavailable(
                    f"fleet-worker: Blender download failed (HTTP {r.status_code})"
                )
            with dest.open("wb") as out:
                for chunk in r.iter_bytes(1 << 20):
                    digest.update(chunk)
                    out.write(chunk)
    except httpx.HTTPError as e:
        raise RenderUnavailable(
            f"fleet-worker: Blender download failed ({type(e).__name__})"
        ) from None
    return digest.hexdigest()


def _complete(folder: Path, sha256: str, exe: Path) -> bool:
    marker = folder / MARKER
    return (
        marker.is_file() and marker.read_text(encoding="ascii").strip() == sha256 and exe.is_file()
    )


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
        if _download(http, build.url, part) != build.sha256:
            raise RenderUnavailable(
                f"fleet-worker: the Blender {version} download does not match its pinned sha256; render is off"
            )
        try:
            if build.url.endswith(".zip"):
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
            os.replace(work, final)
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
