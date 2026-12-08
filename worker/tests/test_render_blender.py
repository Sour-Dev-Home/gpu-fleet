"""The pinned Blender builds (ADR 0094): downloaded once, sha256-checked, extracted safely, cached; a job's model
names the version."""

import hashlib
import io
import re
import tarfile
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from fleet_worker.render import blender
from fleet_worker.render.blender import Build, RenderUnavailable, ensure_blender
from fleet_worker.render.paths import cache_root

V = "9.9.9"
TOP = f"blender-{V}-linux-x64"
URL = f"https://mirrors.ocf.berkeley.edu/blender/release/Blender9.9/{TOP}.tar.xz"
URL2 = f"https://ftp.nluug.nl/pub/graphics/blender/release/Blender9.9/{TOP}.tar.xz"
URL3 = f"https://download.blender.org/release/Blender9.9/{TOP}.tar.xz"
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
    """Answers every URL with `body`/`status`, except URLs in `routes` (url -> (status, body, headers))."""

    def __init__(self, body: bytes, status: int = 200, routes: dict | None = None) -> None:
        self.body, self.status, self.routes, self.requests = body, status, routes or {}, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        status, body, headers = self.routes.get(str(request.url), (self.status, self.body, {}))
        return httpx.Response(status, content=body, headers=headers)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def pins(body: bytes, sha: str | None = None, url: str | tuple[str, ...] = URL) -> dict:
    urls = (url,) if isinstance(url, str) else url
    return {V: {"linux-x64": Build(urls, sha or hashlib.sha256(body).hexdigest(), TOP, "blender")}}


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


def test_a_briefly_locked_folder_is_renamed_on_a_retry(tmp_path, monkeypatch):
    # Windows: a scanner holding a file inside the fresh folder makes the rename fail with WinError 5 for a moment.
    real, calls = blender.os.replace, []

    def flaky(src, dst):
        calls.append(src)
        if len(calls) < 3:
            raise PermissionError(5, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(blender.os, "replace", flaky)
    monkeypatch.setattr(blender, "_RENAME_PAUSE", 0.0)
    body = tar_xz()
    exe = get(tmp_path, Server(body), pins(body))
    assert len(calls) == 3 and exe.is_file()


def test_a_folder_that_stays_locked_still_fails(tmp_path, monkeypatch):
    calls = []

    def locked(src, dst):
        calls.append(src)
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(blender.os, "replace", locked)
    monkeypatch.setattr(blender, "_RENAME_PAUSE", 0.0)
    body = tar_xz()
    with pytest.raises(PermissionError):
        get(tmp_path, Server(body), pins(body))
    assert len(calls) == 5  # five tries, then the error: bounded, never a hang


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


def test_a_url_off_the_allowed_hosts_is_refused_without_a_request(tmp_path):
    body = tar_xz()
    server = Server(body)
    with pytest.raises(RenderUnavailable, match="allowed"):
        get(tmp_path, server, pins(body, url=(URL, "https://evil.example/blender.tar.xz")))
    assert server.requests == []


def test_a_403_falls_through_to_the_next_mirror(tmp_path, caplog):
    body = tar_xz()
    server = Server(body, routes={URL: (403, b"Just a moment...", {})})
    exe = get(tmp_path, server, pins(body, url=(URL, URL2, URL3)))
    assert exe.read_bytes().startswith(b"#!/bin/sh")
    assert server.requests == [URL, URL2]
    # the structured record, not a substring of the log text: the first mirror's host and its 403 are logged
    failures = [r.args for r in caplog.records if r.levelname == "WARNING"]
    assert [(host, "403" in why) for _, host, why in failures] == [(urlsplit(URL).hostname, True)]


def test_a_transport_error_falls_through_to_the_next_mirror(tmp_path):
    body = tar_xz()

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == URL:
            raise httpx.ConnectError("down")
        return httpx.Response(200, content=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    exe = ensure_blender(env(tmp_path), V, client, pins(body, url=(URL, URL2)), "linux-x64")
    assert exe.is_file()


def test_a_wrong_hash_from_one_mirror_falls_through_to_the_next(tmp_path):
    body = tar_xz()
    server = Server(body, routes={URL: (200, b"not the archive", {})})
    exe = get(tmp_path, server, pins(body, url=(URL, URL2)))
    assert exe.is_file()
    assert server.requests == [URL, URL2]
    assert [p.name for p in (tmp_path / "cache" / "blender").iterdir()] == [f"{V}-linux-x64"]


def test_when_every_mirror_fails_it_is_render_unavailable_with_no_partial_cache(tmp_path):
    body = tar_xz()
    server = Server(b"", status=403, routes={URL2: (200, b"wrong bytes", {})})
    with pytest.raises(RenderUnavailable, match="every mirror"):
        get(tmp_path, server, pins(body, url=(URL, URL2, URL3)))
    assert server.requests == [URL, URL2, URL3]
    assert list((tmp_path / "cache" / "blender").iterdir()) == []


def test_a_redirect_to_an_unlisted_host_is_refused_and_never_followed(tmp_path):
    body = tar_xz()
    evil = "https://evil.example/blender.tar.xz"
    server = Server(body, routes={URL: (302, b"", {"location": evil})})
    exe = get(tmp_path, server, pins(body, url=(URL, URL2)))
    assert evil not in server.requests  # refused before the request, not just after the response
    assert server.requests == [URL, URL2]
    assert exe.is_file()


def test_a_redirect_to_another_allowed_host_is_followed(tmp_path):
    body = tar_xz()
    server = Server(body, routes={URL: (302, b"", {"location": URL3})})
    get(tmp_path, server, pins(body, url=(URL,)))
    assert server.requests == [URL, URL3]


def test_a_redirect_to_plain_http_is_refused(tmp_path):
    body = tar_xz()
    plain = URL3.replace("https://", "http://")
    server = Server(body, routes={URL: (302, b"", {"location": plain})})
    with pytest.raises(RenderUnavailable):
        get(tmp_path, server, pins(body, url=(URL,)))
    assert plain not in server.requests


def test_a_pin_that_is_not_64_lowercase_hex_fails_before_any_request(tmp_path):
    body = tar_xz()
    for bad in ("sha256 of blender-5.2.3-linux-x64.tar.xz", "A" * 64, "0" * 63, ""):
        server = Server(body)
        p = {V: {"linux-x64": Build((URL,), bad, TOP, "blender")}}
        with pytest.raises(RenderUnavailable, match="pin"):
            get(tmp_path, server, p)
        assert server.requests == []


def test_a_windows_zip_build_works_too(tmp_path):
    body = a_zip()
    sha = hashlib.sha256(body).hexdigest()
    p = {V: {"windows-x64": Build((ZIP_URL,), sha, ZIP_TOP, "blender.exe")}}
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


OFFICIAL_SHA256 = {
    "linux-x64": "78486c018b4443efe5e75ab54c290ed8c15abafd249b862c2c9ce2530a918eec",
    "windows-x64": "723f08a4401502561eb763cdeacf8745b31e5f3f154d287d3830d97cf75dc2fb",
}


def test_the_pinned_table_is_complete_and_official():
    assert list(blender.PINS) == ["5.2.3"]  # a second version later is one more row
    assert blender.DEFAULT_VERSION == "5.2.3"
    for version, builds in blender.PINS.items():
        series = ".".join(version.split(".")[:2])
        assert set(builds) == {"linux-x64", "windows-x64"}
        for key, b in builds.items():
            name = f"blender-{version}-{key}"
            ext = ".zip" if key == "windows-x64" else ".tar.xz"
            assert len(b.urls) == 3 and len(set(b.urls)) == 3
            for url in b.urls:
                assert url.startswith("https://")
                assert urlsplit(url).hostname in blender.ALLOWED_HOSTS
                assert url.endswith(f"/Blender{series}/{name}{ext}")
            assert [urlsplit(u).hostname for u in b.urls] == [
                "mirrors.ocf.berkeley.edu",
                "ftp.nluug.nl",
                "download.blender.org",
            ]
            assert re.fullmatch(r"[0-9a-f]{64}", b.sha256), name
            assert (
                b.sha256 == OFFICIAL_SHA256[key]
            )  # blender-5.2.3.sha256, same on two official mirrors
            assert (b.top, b.exe) == (name, "blender.exe" if key == "windows-x64" else "blender")
