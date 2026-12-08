"""The launcher's update step (ADR 0095, spec section 4), against a local fake broker and file server, in every
PowerShell found (pwsh 7; on Windows also 5.1)."""

import hashlib
import io
import json
import socket
import time
import zipfile

import pytest
from fake_release_server import FakeServer
from pwsh import SHELLS, run_ps, shell_id

TOKEN = "T" * 21 + "-" + "k" * 20 + "_"  # 43 URL-safe characters, a test value
SCRIPTS = ["FleetInstaller.psm1", "requirements.txt", "run.ps1", "start.ps1", "uninstall.ps1"]
FAKE_VENV = (
    "{ param($app, $venv) $s = Join-Path $venv 'Scripts'; New-Item -ItemType Directory -Force -Path $s | Out-Null; "
    "[IO.File]::WriteAllText((Join-Path $s 'python.exe'), 'fake') }"
)
FAILING_VENV = (
    "{ param($app, $venv) New-Item -ItemType Directory -Force -Path $venv | Out-Null; "
    "throw 'uv pip install failed (exit 1)' }"
)


@pytest.fixture(scope="module", params=SHELLS, ids=shell_id)
def shell(request):
    return request.param


@pytest.fixture
def server():
    with FakeServer() as s:
        yield s


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_bundle(version: str, extra: dict[str, bytes] | None = None, drop: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in [*SCRIPTS, f"fleet_worker-{version}-py3-none-any.whl"]:
            if name != drop:
                z.writestr(name, f"{name} {version}")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def zip_path(version: str) -> str:
    return f"/releases/download/worker-v{version}/fleet-worker-app-{version}.zip"


def announce(server: FakeServer, version: str, data: bytes, digest: str | None = None) -> None:
    body = {
        "version": version,
        "app_url": server.origin + zip_path(version),
        "app_sha256": digest or sha(data),
    }
    server.routes["/worker-release"] = (
        200,
        {"Content-Type": "application/json"},
        json.dumps(body).encode(),
    )
    server.routes[zip_path(version)] = (200, {}, data)


def installed(root, version: str, digest: str = "0" * 64, current: bool = False) -> None:
    (root / f"app-{version}").mkdir(parents=True)
    (root / f"app-{version}" / "run.ps1").write_text("# run", encoding="ascii")
    (root / f"app-{version}" / "bundle.sha256").write_text(digest, encoding="ascii")
    (root / f"venv-{version}" / "Scripts").mkdir(parents=True)
    (root / f"venv-{version}" / "Scripts" / "python.exe").write_text("fake", encoding="ascii")
    if current:
        (root / "current.txt").write_text(version, encoding="ascii")


def update(shell, root, origin, broker=None, venv=FAKE_VENV):
    script = (
        f"Update-FleetVersion -Root $env:R -BrokerUrl $env:B -Token $env:T -TestOrigin $env:O -InstallVenv {venv} "
        "| ConvertTo-Json -Compress"
    )
    proc = run_ps(shell, script, R=str(root), B=broker or origin, T=TOKEN, O=origin)
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert isinstance(result, dict), (
        result
    )  # exactly one object: no stray output from native commands
    return result, proc


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "FleetWorker"
    (r / "downloads").mkdir(parents=True)
    installed(r, "0.0.11", current=True)
    return r


def current(root) -> str:
    return (root / "current.txt").read_text(encoding="ascii")


def test_update_installs_the_announced_version_and_switches(shell, server, root):
    data = make_bundle("0.0.13")
    announce(server, "0.0.13", data)
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.13" and current(root) == "0.0.13"
    assert (root / "app-0.0.13" / "run.ps1").read_text() == "run.ps1 0.0.13"
    assert (root / "app-0.0.13" / "bundle.sha256").read_text().strip() == sha(data)
    assert not list((root / "downloads").iterdir())  # the zip is deleted after the install


def test_the_token_goes_to_the_broker_only(shell, server, root):
    announce(server, "0.0.13", make_bundle("0.0.13"))
    update(shell, root, server.origin)
    headers = dict(server.requests)
    assert headers["/worker-release"]["Authorization"] == f"Bearer {TOKEN}"
    assert "Authorization" not in headers[zip_path("0.0.13")]


def test_up_to_date_touches_nothing(shell, server, root):
    announce(server, "0.0.11", make_bundle("0.0.11"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and zip_path("0.0.11") not in server.paths()
    assert (root / "app-0.0.11" / "run.ps1").read_text() == "# run"


def test_rollback_to_a_kept_version_downloads_nothing(shell, server, tmp_path):
    r = tmp_path / "FW"
    installed(r, "0.0.11", digest="1" * 64)
    installed(r, "0.0.13", current=True)
    body = {
        "version": "0.0.11",
        "app_url": server.origin + zip_path("0.0.11"),
        "app_sha256": "1" * 64,
    }
    server.routes["/worker-release"] = (200, {}, json.dumps(body).encode())
    result, _ = update(shell, r, server.origin)
    assert result["Version"] == "0.0.11" and current(r) == "0.0.11"
    assert zip_path("0.0.11") not in server.paths()


def test_downgrade_to_a_version_not_kept_installs_it(shell, server, root):
    announce(server, "0.0.10", make_bundle("0.0.10"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.10" and current(root) == "0.0.10"


def test_a_hash_mismatch_keeps_the_installed_version(shell, server, root):
    data = make_bundle("0.0.13")
    announce(server, "0.0.13", data, digest=sha(b"other bytes"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and current(root) == "0.0.11"
    assert sha(data) in result["Message"] and sha(b"other bytes") in result["Message"]
    assert not (root / "app-0.0.13").exists() and not (root / "venv-0.0.13").exists()
    assert not list((root / "downloads").iterdir())  # no .part, no zip


def test_offline_keeps_the_installed_version(shell, server, root):
    with socket.socket() as s:  # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        closed = f"http://127.0.0.1:{s.getsockname()[1]}"
    result, _ = update(shell, root, server.origin, broker=closed)
    assert result["Version"] == "0.0.11" and current(root) == "0.0.11"


@pytest.mark.parametrize("status", [204, 500, 503])
def test_a_5xx_or_204_keeps_the_installed_version(shell, server, root, status):
    server.routes["/worker-release"] = (status, {}, b"")
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and current(root) == "0.0.11"


def test_the_broker_call_follows_no_redirect(shell, server, root):
    server.routes["/worker-release"] = (302, {"Location": server.origin + "/elsewhere"}, b"")
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and "/elsewhere" not in server.paths()


def test_a_redirect_to_another_host_is_refused_before_it_is_requested(shell, server, root):
    data = make_bundle("0.0.13")
    announce(server, "0.0.13", data)
    # localhost is this same server under another host name: a request there would be recorded.
    server.routes[zip_path("0.0.13")] = (
        302,
        {"Location": f"http://localhost:{server.port}/stolen.zip"},
        b"",
    )
    server.routes["/stolen.zip"] = (200, {}, data)
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and "/stolen.zip" not in server.paths()


def test_a_redirect_on_an_allowed_origin_is_followed(shell, server, root):
    data = make_bundle("0.0.13")
    announce(server, "0.0.13", data)
    server.routes[zip_path("0.0.13")] = (
        302,
        {"Location": "/assets/x.zip"},
        b"",
    )  # github.com -> release-assets
    server.routes["/assets/x.zip"] = (200, {}, data)
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.13" and "/assets/x.zip" in server.paths()


REDIRECTS = [
    # A path on this host is joined by hand (.NET on Linux reads '/x' as file:///x); the rest resolve as URLs.
    ("/assets/x.zip", "https://github.com/assets/x.zip"),
    ("/assets/x.zip?a=1", "https://github.com/assets/x.zip?a=1"),
    (
        "https://release-assets.githubusercontent.com/x",
        "https://release-assets.githubusercontent.com/x",
    ),
    ("//evil.example/x", "https://evil.example/x"),
    ("x.zip", "https://github.com/o/r/x.zip"),
]


def test_a_redirect_resolves_against_the_current_url(shell):
    proc = run_ps(
        shell,
        "$c = $env:C | ConvertFrom-Json; @($c | ForEach-Object { "
        "Resolve-RedirectUrl -Current 'https://github.com/o/r/a' -Location $_ }) | ConvertTo-Json -Compress",
        C=json.dumps([raw for raw, _ in REDIRECTS]),
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == [want for _, want in REDIRECTS]


def test_a_redirect_loop_stops(shell, server, root):
    announce(server, "0.0.13", make_bundle("0.0.13"))
    server.routes[zip_path("0.0.13")] = (302, {"Location": zip_path("0.0.13")}, b"")
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and "too many redirects" in result["Message"]
    assert server.paths().count(zip_path("0.0.13")) == 6  # the first request and 5 redirects


def test_a_bundle_entry_over_the_size_cap_is_refused(shell, tmp_path):
    (tmp_path / "b.zip").write_bytes(make_bundle("0.0.13"))
    proc = run_ps(
        shell,
        "Expand-AppBundle -Zip $env:Z -Destination $env:D -Version 0.0.13 -MaxBytes 5",
        Z=str(tmp_path / "b.zip"),
        D=str(tmp_path / "app"),
    )
    assert proc.returncode != 0 and "too large" in proc.stderr
    assert not (tmp_path / "app").exists()


def test_a_broker_answer_over_4096_bytes_is_refused(shell, server, root):
    body = json.dumps({"version": "0.0.13", "pad": "x" * 5000}).encode()
    server.routes["/worker-release"] = (200, {}, body)
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and "too long" in result["Message"]


def test_a_huge_broker_answer_fails_at_its_header(shell, server, root):
    # It promises 100 MB and sends nothing: with the 64 KB buffer cap the client refuses at the header; without it
    # the client would wait for the body until its 10 s timeout (and would buffer up to 2 GB of a real one).
    server.routes["/worker-release"] = (200, {"Content-Length": str(100_000_000)}, b"")
    start = time.monotonic()
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and time.monotonic() - start < 8


@pytest.mark.parametrize("test_origin", [False, True])
def test_a_plain_http_broker_is_never_called(shell, server, root, test_origin):
    # Without -TestOrigin no http broker at all; with it, only 127.0.0.1 (localhost is this same server).
    broker = f"http://localhost:{server.port}"
    script = "Update-FleetVersion -Root $env:R -BrokerUrl $env:B -Token $env:T"
    if test_origin:
        script += " -TestOrigin $env:O"
    proc = run_ps(
        shell,
        script + " | ConvertTo-Json -Compress",
        R=str(root),
        B=broker,
        T=TOKEN,
        O=server.origin,
    )
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["Version"] == "0.0.11" and "not https" in result["Message"]
    assert server.paths() == []


def test_an_unreadable_current_txt_is_reported_not_overwritten(shell, server, root):
    announce(server, "0.0.13", make_bundle("0.0.13"))
    proc = run_ps(
        shell,
        "& (Get-Module FleetInstaller) { function script:Get-CurrentFleetVersion { "
        "throw (New-Object System.IO.IOException 'the disk is busy') } }; "
        f"Update-FleetVersion -Root $env:R -BrokerUrl $env:O -Token $env:T -TestOrigin $env:O -InstallVenv {FAKE_VENV} "
        "| ConvertTo-Json -Compress",
        R=str(root),
        T=TOKEN,
        O=server.origin,
    )
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert (
        result["Version"] is None
        and "current.txt" in result["Message"]
        and "disk is busy" in result["Message"]
    )
    assert server.paths() == [] and current(root) == "0.0.11"


def test_the_switch_replaces_current_txt_in_one_step(shell, tmp_path):
    # Move-Item -Force deletes current.txt before the move (Windows PowerShell 5.1): it must not be used.
    installed(tmp_path, "0.0.11")
    installed(tmp_path, "0.0.13")
    proc = run_ps(
        shell,
        "& (Get-Module FleetInstaller) { function script:Move-Item { throw 'Move-Item is not one step' } }; "
        "Switch-FleetVersion -Root $env:R -Version 0.0.11; Switch-FleetVersion -Root $env:R -Version 0.0.13",
        R=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    assert current(tmp_path) == "0.0.13" and not (tmp_path / "current.txt.tmp").exists()


def test_a_stalled_download_fails_by_its_deadline(shell, server, tmp_path):
    # The headers come at once, then 10 of 1000 bytes and nothing more: HttpClient.Timeout no longer applies.
    server.routes["/slow"] = (200, {"Content-Length": "1000"}, b"x" * 10)
    target = tmp_path / "slow.zip"
    start = time.monotonic()
    proc = run_ps(
        shell,
        "Save-AnnouncedFile -Url ($env:O + '/slow') -Sha256 ('a' * 64) -Path $env:P -Origins @($env:O) -TimeoutSec 2",
        O=server.origin,
        P=str(target),
    )
    assert proc.returncode != 0 and "took longer than 2 seconds" in proc.stderr
    assert time.monotonic() - start < 20
    assert not target.exists() and not (tmp_path / "slow.zip.part").exists()


ENTRIES = [
    "../evil.ps1",
    "..\\evil.ps1",
    "/evil.ps1",
    "C:/evil.ps1",
    "sub/run.ps1",
    "run.ps1/../../evil.ps1",
    "notes.txt",
]


@pytest.mark.parametrize("name", ENTRIES)
def test_a_bundle_with_any_other_entry_is_refused(shell, server, root, tmp_path, name):
    announce(server, "0.0.13", make_bundle("0.0.13", extra={name: b"evil"}))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and not (root / "app-0.0.13").exists()
    assert not [p for p in tmp_path.rglob("*evil*")]
    # The allow-list refused it, not only the count check behind it.
    assert "an entry it should not" in result["Message"]


def test_a_bundle_missing_a_file_is_refused(shell, server, root):
    announce(server, "0.0.13", make_bundle("0.0.13", drop="run.ps1"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and not (root / "app-0.0.13").exists()


@pytest.mark.filterwarnings("ignore:Duplicate name")
@pytest.mark.parametrize(
    ("drop", "message"), [("", "holds one twice"), ("run.ps1", "lacks run.ps1")]
)
def test_a_bundle_with_a_repeated_file_is_refused(shell, server, root, drop, message):
    # start.ps1 twice: the count check refuses it; with run.ps1 dropped the count matches and the missing-name check
    # refuses it. Each check is pinned by its own message.
    announce(server, "0.0.13", make_bundle("0.0.13", extra={"start.ps1": b"again"}, drop=drop))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and not (root / "app-0.0.13").exists()
    assert message in result["Message"]


def test_a_failed_venv_is_deleted(shell, server, root):
    announce(server, "0.0.13", make_bundle("0.0.13"))
    result, _ = update(shell, root, server.origin, venv=FAILING_VENV)
    assert result["Version"] == "0.0.11" and "uv pip install failed" in result["Message"]
    assert not (root / "app-0.0.13").exists() and not (root / "venv-0.0.13").exists()


def test_a_half_made_version_is_replaced(shell, server, root):
    (root / "app-0.0.13").mkdir()
    (root / "app-0.0.13" / "junk").write_text("left by a crash")  # no bundle.sha256: not complete
    announce(server, "0.0.13", make_bundle("0.0.13"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.13" and not (root / "app-0.0.13" / "junk").exists()


def test_only_two_versions_are_kept(shell, server, root):
    installed(root, "0.0.9")
    installed(root, "0.0.10")
    for other in ("app", "models", "venv-notes", "app-0.0.11-old", "venv"):
        (root / other).mkdir()
    announce(server, "0.0.13", make_bundle("0.0.13"))
    update(shell, root, server.origin)
    names = {p.name for p in root.iterdir() if p.is_dir()}
    assert {"app-0.0.11", "venv-0.0.11", "app-0.0.13", "venv-0.0.13"} <= names
    assert not names & {"app-0.0.9", "venv-0.0.9", "app-0.0.10", "venv-0.0.10"}
    assert {"app", "models", "venv-notes", "app-0.0.11-old", "venv"} <= names


@pytest.mark.parametrize("version", ["../../evil", "0.0.13/../x", "v0.0.13", "0.0.13\n"])
def test_a_malformed_announcement_creates_nothing(shell, server, root, tmp_path, version):
    # The URL matches the version, so only the version check stands between it and a folder or file name.
    body = {
        "version": version,
        "app_url": server.origin + zip_path(version),
        "app_sha256": "a" * 64,
    }
    server.routes["/worker-release"] = (200, {}, json.dumps(body).encode())
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and "malformed release" in result["Message"]
    assert sorted(p.name for p in root.iterdir()) == [
        "app-0.0.11",
        "current.txt",
        "downloads",
        "venv-0.0.11",
    ]
    assert not [p for p in tmp_path.rglob("*evil*")]


PREFIX = "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/"


def bundle_url(version: str) -> str:
    return f"{PREFIX}worker-v{version}/fleet-worker-app-{version}.zip"


GOOD = {"version": "0.0.13", "app_url": bundle_url("0.0.13"), "app_sha256": "a" * 64}
ANNOUNCEMENTS = [
    (GOOD, True),
    ({**GOOD, "version": "0.0.13\n", "app_url": bundle_url("0.0.13\n")}, False),
    ({**GOOD, "version": "00.0.13", "app_url": bundle_url("00.0.13")}, False),
    ({**GOOD, "version": 13}, False),
    ({**GOOD, "app_url": bundle_url("0.0.12")}, False),
    ({**GOOD, "app_url": bundle_url("0.0.13").replace("Sour-Dev-Home", "evil")}, False),
    ({**GOOD, "app_url": bundle_url("0.0.13").replace("https:", "http:")}, False),
    ({**GOOD, "app_sha256": "A" * 64}, False),
    ({**GOOD, "app_sha256": "a" * 63}, False),
    ({**GOOD, "app_sha256": "a" * 64 + "\n"}, False),
    # Exactly the three keys, as the broker and the notebook require: no extra one, and names are case-sensitive.
    ({**GOOD, "extra": "x"}, False),
    ({"Version": "0.0.13", "app_url": bundle_url("0.0.13"), "app_sha256": "a" * 64}, False),
]


def test_each_field_of_an_announcement_is_checked(shell):
    # Every check in Test-AnnouncedRelease on its own: each bad case breaks exactly one field.
    proc = run_ps(
        shell,
        "$u = $env:U | ConvertFrom-Json; @($u | ForEach-Object { (Test-AnnouncedRelease -Release $_).Ok }) | "
        "ConvertTo-Json -Compress",
        U=json.dumps([a for a, _ in ANNOUNCEMENTS]),
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == [ok for _, ok in ANNOUNCEMENTS]


def test_the_token_is_never_in_the_output(shell, server, root):
    # A hostile or broken broker echoes the token in its body, a header and the announced version.
    server.routes["/worker-release"] = (500, {"X-Echo": TOKEN}, TOKEN.encode())
    _, first = update(shell, root, server.origin)
    body = {"version": TOKEN, "app_url": TOKEN, "app_sha256": TOKEN}
    server.routes["/worker-release"] = (200, {}, json.dumps(body).encode())
    _, second = update(shell, root, server.origin)
    for proc in (first, second):
        assert TOKEN not in proc.stdout and TOKEN not in proc.stderr


def test_a_download_over_the_size_cap_is_deleted(shell, server, tmp_path):
    server.routes["/big"] = (200, {}, b"x" * 100)
    target = tmp_path / "big.zip"
    proc = run_ps(
        shell,
        "Save-AnnouncedFile -Url ($env:O + '/big') -Sha256 ('a' * 64) -Path $env:P -Origins @($env:O) -MaxBytes 10",
        O=server.origin,
        P=str(target),
    )
    assert proc.returncode != 0 and "larger than" in proc.stderr
    assert not target.exists() and not (tmp_path / "big.zip.part").exists()


ORIGINS = {
    "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/x": True,
    "https://release-assets.githubusercontent.com/github-production-release-asset/1/2": True,
    "https://objects.githubusercontent.com/x": True,
    "https://GITHUB.com/x": True,
    "http://github.com/x": False,
    "https://github.com.evil.example/x": False,
    "https://evilgithub.com/x": False,
    "https://github.com:8443/x": False,
    "https://user@github.com/x": False,
    "https://github.com@evil.example/x": False,
    "": False,
    "not a url": False,
}


def test_release_origins(shell):
    script = (
        "$o = @('https://github.com', 'https://release-assets.githubusercontent.com', "
        "'https://objects.githubusercontent.com'); "
        "$u = $env:U | ConvertFrom-Json; @($u | ForEach-Object { Test-ReleaseOrigin -Url $_ -Origins $o }) | "
        "ConvertTo-Json -Compress"
    )
    proc = run_ps(shell, script, U=json.dumps(list(ORIGINS)))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == list(ORIGINS.values())


def test_the_default_origins_are_githubs_release_hosts(shell):
    # The launcher calls Update-FleetVersion without -TestOrigin: these are what it trusts.
    proc = run_ps(
        shell,
        "& (Get-Module FleetInstaller) { $script:ReleaseOrigins + $script:ReleasePrefix } | "
        "ConvertTo-Json -Compress",
    )
    assert json.loads(proc.stdout) == [
        "https://github.com",
        "https://release-assets.githubusercontent.com",
        "https://objects.githubusercontent.com",
        "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/",
    ]


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "http://localhost:80", "http://127.0.0.1"]
)
def test_test_origin_is_loopback_only(shell, tmp_path, origin):
    proc = run_ps(
        shell,
        "Update-FleetVersion -Root $env:R -BrokerUrl $env:O -Token x -TestOrigin $env:O",
        R=str(tmp_path),
        O=origin,
    )
    assert proc.returncode != 0 and "TestOrigin" in proc.stderr


def test_config_holds_the_four_values_and_never_the_token(shell, tmp_path):
    pins = {
        "version": "0.0.13",
        "broker_url": "https://fleet-broker-abc.a.run.app",
        "results_host": "b.s3.amazonaws.com",
        "model": "qwen3-vl:8b-instruct",
        "python": "3.12",
        "token": TOKEN,
        "app": {"file": "x", "sha256": "y"},
    }
    proc = run_ps(
        shell,
        "Write-FleetConfig -Pins ($env:P | ConvertFrom-Json) -Root $env:R; "
        "Read-FleetConfig -Root $env:R | ConvertTo-Json -Compress",
        P=json.dumps(pins),
        R=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8")) == {
        k: pins[k] for k in ("broker_url", "results_host", "model", "python")
    }
