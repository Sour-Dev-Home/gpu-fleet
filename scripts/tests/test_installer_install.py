"""The installer's pins and install.ps1 (ADR 0044, spec section 1): every download pinned by SHA-256, the broker
URL pinned at build time, versions as the spec and models.lock say."""

import json
import re
import subprocess
import sys
import zipfile

import pytest
from pwsh import ROOT, SHELLS, WIN, ps, ps_command, run_ps, shell_id

PINS = json.loads((WIN / "pins.json").read_text(encoding="utf-8"))
INSTALL = (WIN / "install.ps1").read_text(encoding="ascii")
CMD = (WIN / "install.cmd").read_text(encoding="ascii")
PLACEHOLDERS = {
    "__VERSION__",
    "__BROKER_URL__",
    "__RESULTS_HOST__",
    "__APP_FILE__",
    "__APP_SHA256__",
}


def test_versions_and_hashes_are_the_specs():
    assert PINS["uv"] == {
        "url": "https://github.com/astral-sh/uv/releases/download/0.13.10/uv-x86_64-pc-windows-msvc.zip",
        "sha256": "297b3881fe1adfb922becc2c1613202abb41dc83ea5ff43d472aa087ca1f8683",
    }
    assert PINS["ollama_version"] == "v0.40.19"
    assert PINS["ollama"] == {
        "url": "https://github.com/ollama/ollama/releases/download/v0.40.19/ollama-windows-amd64.zip",
        "sha256": "0114b9f103d783b96f14390cf7f11d0fa360040b3ee9941f370fdee503cca308",
    }
    assert PINS["ollama_rocm"] == {
        "url": "https://github.com/ollama/ollama/releases/download/v0.40.19/ollama-windows-amd64-rocm.zip",
        "sha256": "135c1538d578c7abb5042e7392f1ce98fbed77cdfaf74a8e586d25bd05806349",
    }
    assert PINS["python"] == "3.12"
    (model,) = json.loads(
        (ROOT / "worker/src/fleet_worker/models.lock").read_text(encoding="utf-8")
    )
    assert PINS["model"] == model


def test_the_release_values_are_placeholders_in_the_repo():
    # The broker URL and the bucket never enter this public repository (scripts/build-installer.ps1).
    values = {
        PINS["version"],
        PINS["broker_url"],
        PINS["results_host"],
        PINS["app"]["file"],
        PINS["app"]["sha256"],
    }
    assert values == PLACEHOLDERS


def test_every_download_is_pinned():
    pinned = {PINS[k]["url"] for k in ("uv", "ollama", "ollama_rocm")}
    for name in ("uv", "ollama", "ollama_rocm"):
        assert re.fullmatch(r"[0-9a-f]{64}", PINS[name]["sha256"])
    # A URL literal: a dotted host name (so regex patterns like https://[a-z0-9] and URLs built from
    # variables like http://$ollamaHost are not URLs), then an optional port and path.
    url = re.compile(r"https?://[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?::\d+)?(?:/[^\s'\"`)]*)?")
    # Worker updates (ADR 0095): the launcher downloads an announced, hash-checked bundle from these, and only the
    # module names them.
    trusted = {
        "https://github.com",
        "https://release-assets.githubusercontent.com",
        "https://objects.githubusercontent.com",
        "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/",
    }
    for path in WIN.iterdir():
        if path.suffix in {".ps1", ".psm1", ".cmd"}:
            urls = set(url.findall(path.read_text(encoding="ascii")))
            loopback = {u for u in urls if re.match(r"http://127\.0\.0\.1:(11434|11535)\b", u)}
            allowed = trusted if path.name == "FleetInstaller.psm1" else set()
            assert urls - loopback - pinned - allowed == set(), (
                path.name
            )  # every download comes from pins.json or an announced release
    assert "Save-PinnedFile -Url $pins.uv.url -Sha256 $pins.uv.sha256" in INSTALL
    assert "Save-PinnedFile -Url $pins.ollama.url -Sha256 $pins.ollama.sha256" in INSTALL
    assert "Save-PinnedFile -Url $pins.ollama_rocm.url -Sha256 $pins.ollama_rocm.sha256" in INSTALL
    # The requirements install moved into the bundle's venv step (ADR 0095), which install.ps1 runs too.
    module = WIN.joinpath("FleetInstaller.psm1").read_text(encoding="ascii")
    venv_step = module[
        module.index("$script:NewFleetVenv = {") : module.index("function Install-FleetVersion")
    ]
    requirements = next(l for l in venv_step.splitlines() if "requirements.txt" in l)
    assert "--require-hashes" in requirements and "--only-binary ':all:'" in requirements
    assert "Test-FileHash -Path $bundle -Sha256 $pins.app.sha256" in INSTALL


def test_install_puts_the_bundle_side_by_side_and_migrates_the_old_layout():
    for line in (
        "Write-FleetConfig -Pins $pins -Root $root",
        "Install-FleetVersion -Root $root -Version $pins.version -Zip $bundle -Sha256 $pins.app.sha256",
        "Switch-FleetVersion -Root $root -Version $pins.version",
        "Remove-OldFleetVersions -Root $root -Keep $keep",
    ):
        assert line in INSTALL, line
    assert INSTALL.index("Write-FleetConfig") < INSTALL.index(
        "Install-FleetVersion"
    )  # the venv step reads config
    assert (
        "foreach ($f in 'start.ps1', 'uninstall.ps1', 'FleetInstaller.psm1')" in INSTALL
    )  # no pins.json copied
    assert (
        "Remove-Item -LiteralPath (Join-Path $root 'venv') -Recurse" in INSTALL
    )  # the pre-0095 venv
    # The old layout goes last: an install cut short before then (the Ollama download, say) still has the old
    # start.ps1 behind the shortcut, and that one needs venv and app\pins.json.
    shortcuts = INSTALL.index("New-FleetShortcuts -AppDir")
    assert INSTALL.index("Remove-Item -LiteralPath (Join-Path $root 'venv')") > shortcuts
    assert INSTALL.index("'app') 'pins.json') -Force") > shortcuts


def test_uv_installs_python_only_inside_fleetworker():
    # By default uv adds ~\.local\bin\python3.12.exe and an HKCU PEP 514 entry, which uninstall would leave behind.
    calls = [l.strip() for l in INSTALL.splitlines() if re.match(r"\s*& \$uv python install\b", l)]
    assert calls == ["& $uv python install --no-bin --no-registry $pins.python"]
    assert INSTALL.index("$env:UV_PYTHON_INSTALL_DIR = ") < INSTALL.index(calls[0])


def test_the_invite_is_checked_against_the_pinned_url_before_hardware_and_downloads():
    assert "-BrokerUrl $pins.broker_url" in INSTALL
    assert (
        INSTALL.index("Test-Invite")
        < INSTALL.index("Get-GpuVerdict")
        < INSTALL.index("Save-PinnedFile")
    )
    # the token is stored and the invite deleted only at the very end, so a failed install can be re-run
    assert INSTALL.index("Protect-FleetToken") > INSTALL.rindex("Save-PinnedFile")
    assert INSTALL.index("Protect-FleetToken") < INSTALL.index(
        "Remove-Item -LiteralPath $inviteFile"
    )


def test_install_cmd_uses_windows_powershell_with_a_clean_module_path():
    assert 'set "PSModulePath="' in CMD
    assert r"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" in CMD
    assert "-ExecutionPolicy Bypass" in CMD and '"%~dp0install.ps1" %*' in CMD


@pytest.mark.skipif(not SHELLS, reason="PowerShell (pwsh or powershell) is not installed")
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
def test_release_pins_refuse_placeholders_and_accept_a_built_set(shell, tmp_path):
    built = json.loads(json.dumps(PINS))
    built.update(
        version="0.0.6",
        broker_url="https://fleet-broker-abc123-uc.a.run.app",
        results_host="bucket.s3.amazonaws.com",
    )
    built["app"] = {"file": "fleet-worker-app-0.0.6.zip", "sha256": "a" * 64}
    good = tmp_path / "good.json"
    good.write_text(json.dumps(built), encoding="utf-8")
    # Another release's bundle beside this version's pins: install.ps1 would record the wrong version.
    other = json.loads(json.dumps(built))
    other["app"]["file"] = "fleet-worker-app-0.0.5.zip"
    mismatched = tmp_path / "other.json"
    mismatched.write_text(json.dumps(other), encoding="utf-8")
    # A version Install-FleetVersion would refuse (its VersionPattern: no leading zeros): caught at build time.
    padded = json.loads(json.dumps(built))
    padded.update(version="0.0.06")
    padded["app"]["file"] = "fleet-worker-app-0.0.06.zip"
    zeros = tmp_path / "padded.json"
    zeros.write_text(json.dumps(padded), encoding="utf-8")
    script = (
        "@{ repo = @(Test-ReleasePins -Pins (Read-Pins -Path $env:REPO)); built = @(Test-ReleasePins -Pins (Read-Pins -Path $env:BUILT));"
        " other = @(Test-ReleasePins -Pins (Read-Pins -Path $env:OTHER));"
        " padded = @(Test-ReleasePins -Pins (Read-Pins -Path $env:PADDED)) } | ConvertTo-Json -Compress"
    )
    got = ps(
        shell,
        script,
        REPO=str(WIN / "pins.json"),
        BUILT=str(good),
        OTHER=str(mismatched),
        PADDED=str(zeros),
    )
    assert sorted(got["repo"]) == [
        "app.file",
        "app.sha256",
        "broker_url",
        "results_host",
        "version",
    ]
    assert got["built"] == []
    assert got["other"] == ["app.file"]
    assert got["padded"] == ["version"]


@pytest.mark.skipif(sys.platform != "win32" or not SHELLS, reason="DPAPI is Windows-only")
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
def test_the_token_round_trips_through_dpapi_and_is_not_stored_in_clear(shell, tmp_path):
    token = "A" * 21 + "-" + "b" * 20 + "_"
    path = tmp_path / "token.dpapi"
    got = ps(
        shell,
        "Protect-FleetToken -Token $env:T -Path $env:P; Unprotect-FleetToken -Path $env:P | ConvertTo-Json",
        T=token,
        P=str(path),
    )
    assert got == token and token not in path.read_text(encoding="utf-8")


@pytest.mark.skipif(not SHELLS, reason="PowerShell (pwsh or powershell) is not installed")
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
def test_an_error_stops_the_install_with_a_readable_message(shell, tmp_path):
    # A copy of the installer with a broken pins.json: Read-Pins throws before any folder or download, and the
    # trap turns that into Stop-Install's message and exit 1 instead of a raw error and a closing window.
    for name in ("install.ps1", "FleetInstaller.psm1"):
        (tmp_path / name).write_bytes((WIN / name).read_bytes())
    (tmp_path / "pins.json").write_text("{ not json", encoding="ascii")
    argv, env = ps_command(shell, "")
    argv = argv[:-2] + ["-File", str(tmp_path / "install.ps1")]
    proc = subprocess.run(
        argv, env=env, capture_output=True, encoding="utf-8", stdin=subprocess.DEVNULL, check=False
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "The install stopped:" in proc.stdout, proc.stdout + proc.stderr
    assert "Run install.cmd again" in proc.stdout
    # No raw error either: without a console Read-Host throws, and Stop-Install must swallow that.
    assert proc.stderr.strip() == "", proc.stderr
    assert INSTALL.index("trap {") < INSTALL.index("Import-Module")
    assert INSTALL.index("function Stop-Install") < INSTALL.index("trap {")


def _zip(path, names):
    with zipfile.ZipFile(path, "w") as z:
        for name in names:
            z.writestr(name, name)
    return path


@pytest.mark.skipif(sys.platform != "win32" or not SHELLS, reason="Windows' own tar.exe")
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
def test_expand_replaces_the_folder_keep_adds_to_it_and_dotdot_is_refused(shell, tmp_path):
    dest = tmp_path / "ollama"
    dest.mkdir()
    (dest / "stale.txt").write_text("from an older version", encoding="ascii")
    first = _zip(tmp_path / "a.zip", ["a.txt", "lib/b.txt"])
    rocm = _zip(tmp_path / "r.zip", ["lib/rocm.txt"])
    ps(shell, "Expand-PinnedZip -Zip $env:Z -Destination $env:D", Z=str(first), D=str(dest))
    assert sorted(p.name for p in dest.rglob("*.txt")) == ["a.txt", "b.txt"]
    ps(shell, "Expand-PinnedZip -Zip $env:Z -Destination $env:D -Keep", Z=str(rocm), D=str(dest))
    assert sorted(p.name for p in dest.rglob("*.txt")) == ["a.txt", "b.txt", "rocm.txt"]
    # A PATH where another tar comes first (Git's usr\bin) must not matter: the module calls System32's.
    assert "& (Join-Path $env:SystemRoot 'System32\\tar.exe')" in (
        WIN / "FleetInstaller.psm1"
    ).read_text(encoding="ascii")
    evil = _zip(tmp_path / "e.zip", ["../evil.txt"])
    bad = run_ps(
        shell, "Expand-PinnedZip -Zip $env:Z -Destination $env:D", Z=str(evil), D=str(dest)
    )
    assert bad.returncode != 0 and "Could not unpack" in bad.stderr
    assert not (tmp_path / "evil.txt").exists()


@pytest.mark.skipif(sys.platform != "win32" or not SHELLS, reason="the installer runs on Windows")
@pytest.mark.parametrize("shell", SHELLS, ids=shell_id)
def test_only_one_process_holds_the_fleet_lock(shell):
    argv, env = ps_command(
        shell,
        "$m = Enter-FleetLock; [Console]::Out.WriteLine([bool]$m); [Console]::Out.Flush();"
        " [void][Console]::In.ReadLine(); $m.ReleaseMutex(); $m.Dispose()",
    )
    holder = subprocess.Popen(
        argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8"
    )
    try:
        assert holder.stdout.readline().strip() == "True"
        assert ps(shell, "($null -eq (Enter-FleetLock)) | ConvertTo-Json") is True
    finally:
        # Releasing the mutex needs the holder to exit; a cold PowerShell start on a loaded runner can take
        # well over 30 s, so wait generously, and never leave the holder (and its mutex) running on a timeout.
        try:
            holder.communicate("\n", timeout=120)
        except subprocess.TimeoutExpired:
            holder.kill()
            holder.communicate()
            raise
    assert ps(shell, "$m = Enter-FleetLock; ($null -ne $m) | ConvertTo-Json") is True
