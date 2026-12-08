"""scripts/build-installer.ps1 (ADR 0044, ADR 0095): the zip for one worker-v* release, with the verified app
bundle's hash and the broker URL written into pins.json. gh and git are stand-ins here."""

import hashlib
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "build-installer.ps1"
PWSH = shutil.which("pwsh")  # a maintainer tool: pwsh 7 only
BROKER = "https://fleet-broker-abc123-uc.a.run.app"
RESULTS = "bucket.s3.amazonaws.com"
APP = "fleet-worker-app-0.0.6.zip"

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh is not installed")

STAND_INS = r"""
function Add-CallLog {
  param([string]$Tool, [object[]]$Arguments)
  $line = ConvertTo-Json -Compress -InputObject (@($Tool) + @($Arguments | ForEach-Object { [string]$_ }))
  Add-Content -LiteralPath $env:FAKE_LOG -Value $line -Encoding utf8
}
function gh {
  Add-CallLog 'gh' $args
  $global:LASTEXITCODE = 0
  if ($args[0] -eq 'repo') { 'owner/repo'; return }
  if ($args[0] -eq 'release') {
    $i = [array]::IndexOf($args, '-D'); $d = $args[$i + 1]
    New-Item -ItemType Directory -Force -Path $d | Out-Null
    Copy-Item -LiteralPath $env:FAKE_APP -Destination $d
    Copy-Item -LiteralPath ($env:FAKE_APP + '.sha256') -Destination $d
    Set-Content -LiteralPath $env:FAKE_CALLED -Value 'yes'
    return
  }
  if ($args[0] -eq 'attestation') { $global:LASTEXITCODE = [int]$env:FAKE_ATTEST_EXIT; return }
}
function git {
  Add-CallLog 'git' $args
  $global:LASTEXITCODE = 0
  if ($args -contains 'rev-parse') {
    if ($env:FAKE_COMMIT) { $env:FAKE_COMMIT } else { $global:LASTEXITCODE = 128 }
    return
  }
  $i = [array]::IndexOf($args, '-o'); Copy-Item -LiteralPath $env:FAKE_SRC_ZIP -Destination $args[$i + 1]
}
"""
COMMIT = "9" * 40


def build(
    tmp_path,
    *,
    broker=BROKER,
    results=RESULTS,
    version="0.0.6",
    attest_exit=0,
    sha_file=None,
    tag_files=None,
    commit=COMMIT,
):
    """Runs the script with gh and git stand-ins. `tag_files` replaces files of the tag's installer/windows."""
    tag_files = tag_files or {}
    app = tmp_path / "rel" / APP
    app.parent.mkdir()
    app.write_bytes(b"not really a bundle")
    digest = hashlib.sha256(app.read_bytes()).hexdigest()
    (tmp_path / "rel" / (APP + ".sha256")).write_text(
        f"{sha_file or digest}  {APP}\n", encoding="ascii"
    )
    src = tmp_path / "src.zip"
    with zipfile.ZipFile(src, "w") as z:
        for f in (ROOT / "installer" / "windows").iterdir():
            if f.name in tag_files:
                z.writestr(f"installer/windows/{f.name}", tag_files[f.name])
            else:
                z.write(f, f"installer/windows/{f.name}")
    stand_ins = tmp_path / "stand-ins.ps1"
    stand_ins.write_text(STAND_INS, encoding="utf-8")
    out = tmp_path / "out"
    env = {
        **os.environ,
        "FAKE_APP": str(app),
        "FAKE_SRC_ZIP": str(src),
        "FAKE_ATTEST_EXIT": str(attest_exit),
        "FAKE_CALLED": str(tmp_path / "called"),
        "FAKE_LOG": str(tmp_path / "calls.jsonl"),
        "FAKE_COMMIT": commit,  # what the local tag points at; "" when there is no such tag
    }
    args = f"-Version {version} -BrokerUrl {broker} -ResultsHost {results} -OutDir '{out}'"
    proc = subprocess.run(
        [
            PWSH,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"$PSStyle.OutputRendering = 'PlainText'; . '{stand_ins}'; & '{SCRIPT}' {args}",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    return proc, out / "fleet-installer-0.0.6.zip", digest


def test_builds_a_zip_with_the_release_values_filled_in(tmp_path):
    proc, zip_path, digest = build(tmp_path)
    assert proc.returncode == 0, proc.stderr
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        pins = json.loads(z.read("pins.json"))
    assert {
        "install.cmd",
        "install.ps1",
        "start.ps1",
        "run.ps1",
        "uninstall.ps1",
        "FleetInstaller.psm1",
        "pins.json",
        APP,
    } <= names
    assert "requirements.txt" not in names  # it rides in the bundle now
    assert pins["version"] == "0.0.6" and pins["broker_url"] == BROKER
    assert pins["results_host"] == RESULTS
    assert pins["app"] == {"file": APP, "sha256": digest}
    last = proc.stdout.strip().splitlines()[-1]
    assert last == f"{hashlib.sha256(zip_path.read_bytes()).hexdigest()}  {zip_path.name}"

    # The release, the attestation and the installer files all come from the same tag in the same repository.
    calls = logged_calls(tmp_path)
    download = next(c for c in calls if c[:3] == ["gh", "release", "download"])
    assert download[3] == "worker-v0.0.6" and after(download, "-R") == "owner/repo"
    verify = next(c for c in calls if c[:3] == ["gh", "attestation", "verify"])
    assert (
        Path(verify[3]) == Path(after(download, "-D")) / APP and after(verify, "-R") == "owner/repo"
    )
    patterns = [download[i + 1] for i, a in enumerate(download) if a == "-p"]
    assert patterns == ["fleet-worker-app-*.zip", "fleet-worker-app-*.zip.sha256"]
    # The attestation must name this tag and the commit the local tag points at, and the files come from that
    # commit: a local tag moved elsewhere fails the verify instead of shipping other installer files.
    rev_parse = next(c for c in calls if c[0] == "git" and "rev-parse" in c)
    assert Path(after(rev_parse, "-C")) == ROOT and rev_parse[-1] == "worker-v0.0.6^{commit}"
    assert after(verify, "--source-ref") == "refs/tags/worker-v0.0.6"
    assert after(verify, "--source-digest") == COMMIT
    # ...and the release workflow as its signer: another workflow in the same tagged commit cannot vouch for it.
    assert after(verify, "--signer-workflow") == "owner/repo/.github/workflows/release-worker.yml"
    assert calls.index(rev_parse) < calls.index(verify)
    archive = next(c for c in calls if c[0] == "git" and "archive" in c)
    assert Path(after(archive, "-C")) == ROOT
    assert archive[-2:] == [COMMIT, "installer/windows"]


def logged_calls(tmp_path):
    log = tmp_path / "calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8-sig").splitlines()]


def test_a_tag_missing_here_ships_nothing_and_verifies_nothing(tmp_path):
    proc, zip_path, _ = build(tmp_path, commit="")
    assert proc.returncode != 0 and not zip_path.exists()
    assert "worker-v0.0.6 is not a tag here" in proc.stderr
    assert not [
        c for c in logged_calls(tmp_path) if c[:2] == ["gh", "attestation"] or "archive" in c
    ]


def after(call, flag):
    """The value that follows `flag` in a logged command line."""
    return call[call.index(flag) + 1]


def test_a_failed_attestation_ships_nothing(tmp_path):
    proc, zip_path, _ = build(tmp_path, attest_exit=1)
    assert proc.returncode != 0 and not zip_path.exists()


def test_a_bundle_that_differs_from_its_sha256_file_ships_nothing(tmp_path):
    proc, zip_path, _ = build(tmp_path, sha_file="0" * 64)
    assert proc.returncode != 0 and not zip_path.exists()


@pytest.mark.parametrize(
    "arg",
    [
        {"broker": BROKER + "/"},
        {"broker": BROKER.upper()},
        {"results": "Bucket.s3.amazonaws.com"},
        {"results": "https://bucket.s3.amazonaws.com"},
        {"version": "0.0.6-rc1"},
    ],
    ids=["broker-slash", "broker-case", "results-case", "results-url", "version"],
)
def test_a_bad_argument_is_refused_before_downloading(tmp_path, arg):
    proc, zip_path, _ = build(tmp_path, **arg)
    assert proc.returncode != 0 and not zip_path.exists()
    assert not (tmp_path / "called").exists()


def test_an_existing_zip_is_kept_and_nothing_is_downloaded(tmp_path):
    zip_path = tmp_path / "out" / "fleet-installer-0.0.6.zip"
    zip_path.parent.mkdir()
    zip_path.write_bytes(b"an earlier build")
    proc, _, _ = build(tmp_path)
    assert proc.returncode != 0 and zip_path.read_bytes() == b"an earlier build"
    assert not (tmp_path / "called").exists()


def test_a_tag_whose_pins_are_not_all_pinned_ships_nothing(tmp_path):
    # The tag's pins.json, not the working tree's, goes into the zip; an unpinned download there must stop the build.
    pins = json.loads((ROOT / "installer" / "windows" / "pins.json").read_text(encoding="utf-8"))
    pins["uv"]["sha256"] = "__UV_SHA256__"
    proc, zip_path, _ = build(tmp_path, tag_files={"pins.json": json.dumps(pins)})
    assert proc.returncode != 0 and not zip_path.exists()
    assert "pins.json is not ready: uv" in proc.stderr


def test_the_pins_are_checked_by_the_tags_own_module(tmp_path):
    # install.ps1 checks the pins with the module shipped next to it, so the build must use that copy too.
    module = (ROOT / "installer" / "windows" / "FleetInstaller.psm1").read_text(encoding="utf-8")
    marker = "Export-ModuleMember -Function *-*"
    assert module.count(marker) == 1
    stricter = "function Test-ReleasePins { param($Pins) return @('from-the-tag') }\n"
    proc, zip_path, _ = build(
        tmp_path, tag_files={"FleetInstaller.psm1": module.replace(marker, stricter + marker)}
    )
    assert proc.returncode != 0 and not zip_path.exists()
    assert "pins.json is not ready: from-the-tag" in proc.stderr
