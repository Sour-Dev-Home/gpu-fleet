"""scripts/build-installer.ps1 (ADR 0044): the zip for one worker-v* release, with the verified wheel's hash and
the broker URL written into pins.json. gh and git are stand-ins here."""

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
WHEEL = "fleet_worker-0.0.6-py3-none-any.whl"

pytestmark = pytest.mark.skipif(PWSH is None, reason="pwsh is not installed")

STAND_INS = r"""
function gh {
  $global:LASTEXITCODE = 0
  if ($args[0] -eq 'repo') { 'owner/repo'; return }
  if ($args[0] -eq 'release') {
    $i = [array]::IndexOf($args, '-D'); $d = $args[$i + 1]
    New-Item -ItemType Directory -Force -Path $d | Out-Null
    Copy-Item -LiteralPath $env:FAKE_WHEEL -Destination $d
    Copy-Item -LiteralPath ($env:FAKE_WHEEL + '.sha256') -Destination $d
    Set-Content -LiteralPath $env:FAKE_CALLED -Value 'yes'
    return
  }
  if ($args[0] -eq 'attestation') { $global:LASTEXITCODE = [int]$env:FAKE_ATTEST_EXIT; return }
}
function git {
  $global:LASTEXITCODE = 0
  $i = [array]::IndexOf($args, '-o'); Copy-Item -LiteralPath $env:FAKE_SRC_ZIP -Destination $args[$i + 1]
}
"""


def build(
    tmp_path,
    *,
    broker=BROKER,
    results=RESULTS,
    version="0.0.6",
    attest_exit=0,
    sha_file=None,
    pins=None,
):
    wheel = tmp_path / "rel" / WHEEL
    wheel.parent.mkdir()
    wheel.write_bytes(b"not really a wheel")
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    (tmp_path / "rel" / (WHEEL + ".sha256")).write_text(
        f"{sha_file or digest}  {WHEEL}\n", encoding="ascii"
    )
    src = tmp_path / "src.zip"
    with zipfile.ZipFile(src, "w") as z:
        for f in (ROOT / "installer" / "windows").iterdir():
            if f.name == "pins.json" and pins is not None:
                z.writestr("installer/windows/pins.json", pins)
            else:
                z.write(f, f"installer/windows/{f.name}")
        z.write(ROOT / "notebooks" / "requirements-colab.txt", "notebooks/requirements-colab.txt")
    stand_ins = tmp_path / "stand-ins.ps1"
    stand_ins.write_text(STAND_INS, encoding="utf-8")
    out = tmp_path / "out"
    env = {
        **os.environ,
        "FAKE_WHEEL": str(wheel),
        "FAKE_SRC_ZIP": str(src),
        "FAKE_ATTEST_EXIT": str(attest_exit),
        "FAKE_CALLED": str(tmp_path / "called"),
    }
    args = f"-Version {version} -BrokerUrl {broker} -ResultsHost {results} -OutDir '{out}'"
    proc = subprocess.run(
        [
            PWSH,
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f". '{stand_ins}'; & '{SCRIPT}' {args}",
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
        requirements = z.read("requirements.txt")
    assert {
        "install.cmd",
        "install.ps1",
        "start.ps1",
        "uninstall.ps1",
        "FleetInstaller.psm1",
        "pins.json",
        "requirements.txt",
        WHEEL,
    } <= names
    assert requirements == (ROOT / "notebooks" / "requirements-colab.txt").read_bytes()
    assert pins["version"] == "0.0.6" and pins["broker_url"] == BROKER
    assert pins["results_host"] == RESULTS
    assert pins["wheel"] == {"file": WHEEL, "sha256": digest}
    last = proc.stdout.strip().splitlines()[-1]
    assert last == f"{hashlib.sha256(zip_path.read_bytes()).hexdigest()}  {zip_path.name}"


def test_a_failed_attestation_ships_nothing(tmp_path):
    proc, zip_path, _ = build(tmp_path, attest_exit=1)
    assert proc.returncode != 0 and not zip_path.exists()


def test_a_wheel_that_differs_from_its_sha256_file_ships_nothing(tmp_path):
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
    proc, zip_path, _ = build(tmp_path, pins=json.dumps(pins))
    assert proc.returncode != 0 and not zip_path.exists()
    assert "uv" in proc.stderr
