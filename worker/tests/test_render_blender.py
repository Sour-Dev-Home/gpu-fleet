"""The pinned Blender builds (ADR 0094): downloaded once, sha256-checked, extracted safely, cached; a job's model
names the version."""

import hashlib
import io
import re
import tarfile
import zipfile
from pathlib import Path

import httpx
import pytest
from fleet_worker.render import blender
from fleet_worker.render.blender import Build, RenderUnavailable, ensure_blender
from fleet_worker.render.paths import cache_root

V = "9.9.9"
TOP = f"blender-{V}-linux-x64"
URL = f"https://download.blender.org/release/Blender9.9/{TOP}.tar.xz"
ZIP_TOP = f"blender-{V}-windows-x64"
ZIP_URL = f"https://download.blender.org/release/Blender9.9/{ZIP_TOP}.zip"


def tar_xz() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tf:
        data = b"#!/bin/sh\necho fake\n"
        info = tarfile.TarInfo(f"{TOP}/blender")
        info.size, info.mode = len(data), 0o755
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def a_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{ZIP_TOP}/blender.exe", b"MZ fake")
    return buf.getvalue()


class Server:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.body, self.status, self.requests = body, status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        return httpx.Response(self.status, content=self.body)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def pins(body: bytes, sha: str | None = None, url: str = URL) -> dict:
    return {V: {"linux-x64": Build(url, sha or hashlib.sha256(body).hexdigest(), TOP, "blender")}}


def env(tmp_path: Path) -> dict[str, str]:
    return {"FLEET_CACHE": str(tmp_path / "cache")}


def get(tmp_path, server, p, key="linux-x64"):
    return ensure_blender(env(tmp_path), V, server.client(), p, key)


def test_the_build_is_downloaded_checked_and_extracted(tmp_path):
    body = tar_xz()
    server = Server(body)
    exe = get(tmp_path, server, pins(body))
    assert exe == tmp_path / "cache" / "blender" / f"{V}-linux-x64" / TOP / "blender"
    assert exe.read_bytes().startswith(b"#!/bin/sh")
    assert server.requests == [URL]


def test_a_cached_build_is_not_downloaded_again(tmp_path):
    body = tar_xz()
    server = Server(body)
    assert get(tmp_path, server, pins(body)) == get(tmp_path, server, pins(body))
    assert len(server.requests) == 1


def test_a_wrong_hash_refuses_the_build_and_leaves_no_partial_cache(tmp_path):
    body = tar_xz()
    with pytest.raises(RenderUnavailable, match="sha256"):
        get(tmp_path, Server(body), pins(body, sha="0" * 64))
    assert list((tmp_path / "cache" / "blender").iterdir()) == []


def test_a_tampered_cache_marker_means_a_fresh_download(tmp_path):
    body = tar_xz()
    server = Server(body)
    get(tmp_path, server, pins(body))
    (tmp_path / "cache" / "blender" / f"{V}-linux-x64" / ".fleet-complete").write_text("0" * 64)
    get(tmp_path, server, pins(body))
    assert len(server.requests) == 2


def test_an_http_error_is_render_unavailable_and_leaves_nothing(tmp_path):
    with pytest.raises(RenderUnavailable, match="HTTP 404"):
        get(tmp_path, Server(b"", status=404), pins(b"x"))
    assert list((tmp_path / "cache" / "blender").iterdir()) == []


def test_a_url_off_the_official_site_is_refused_without_a_request(tmp_path):
    body = tar_xz()
    server = Server(body)
    with pytest.raises(RenderUnavailable, match="download.blender.org"):
        get(tmp_path, server, pins(body, url="https://evil.example/blender.tar.xz"))
    assert server.requests == []


def test_a_windows_zip_build_works_too(tmp_path):
    body = a_zip()
    p = {
        V: {"windows-x64": Build(ZIP_URL, hashlib.sha256(body).hexdigest(), ZIP_TOP, "blender.exe")}
    }
    exe = get(tmp_path, Server(body), p, key="windows-x64")
    assert exe.read_bytes() == b"MZ fake"


def test_an_unpinned_version_or_platform_is_render_unavailable(tmp_path):
    body = tar_xz()
    with pytest.raises(RenderUnavailable):
        ensure_blender(env(tmp_path), "1.0.0", Server(body).client(), pins(body), "linux-x64")
    with pytest.raises(RenderUnavailable):
        get(tmp_path, Server(body), pins(body), key="windows-x64")


def test_platform_keys():
    assert blender.platform_key("linux", "x86_64") == "linux-x64"
    assert blender.platform_key("win32", "AMD64") == "windows-x64"
    for system, machine in [("darwin", "arm64"), ("linux", "aarch64"), ("win32", "ARM64")]:
        with pytest.raises(RenderUnavailable):
            blender.platform_key(system, machine)


def test_render_unavailable_stops_a_single_runner_worker_like_a_missing_model_server():
    assert issubclass(RenderUnavailable, SystemExit)


def test_the_cache_is_fleet_cache_or_the_platform_cache_folder(tmp_path):
    assert cache_root({"FLEET_CACHE": str(tmp_path)}) == tmp_path
    assert cache_root({"LOCALAPPDATA": "L"}, windows=True) == Path("L") / "fleet"
    assert cache_root({"XDG_CACHE_HOME": "X"}, windows=False) == Path("X") / "fleet"
    assert cache_root({"HOME": "H"}, windows=False) == Path("H") / ".cache" / "fleet"


def test_only_a_pinned_version_is_accepted():
    assert blender.pinned_version("5.2.3") == "5.2.3"
    for unknown in ("5.1.0", "5.2", "5.2.4", ""):
        with pytest.raises(ValueError, match="5.2.3"):  # the message names what is pinned
            blender.pinned_version(unknown)
    assert blender.model_name("5.2.3") == "blender-5.2.3"


@pytest.mark.xfail(
    strict=True,
    reason="sha256 pins not fetched yet; maintainer fills them (Task 1 Step 1)",
)
def test_the_pinned_table_is_complete_and_official():
    assert list(blender.PINS) == ["5.2.3"]  # a second version later is one more row
    assert blender.DEFAULT_VERSION == "5.2.3"
    for version, builds in blender.PINS.items():
        series = ".".join(version.split(".")[:2])
        assert set(builds) == {"linux-x64", "windows-x64"}
        for key, b in builds.items():
            name = f"blender-{version}-{key}"
            ext = ".zip" if key == "windows-x64" else ".tar.xz"
            assert b.url == f"https://download.blender.org/release/Blender{series}/{name}{ext}"
            assert re.fullmatch(r"[0-9a-f]{64}", b.sha256), (
                f"{name}: fill the sha256 from Task 1 Step 1"
            )
            assert (b.top, b.exe) == (name, "blender.exe" if key == "windows-x64" else "blender")
