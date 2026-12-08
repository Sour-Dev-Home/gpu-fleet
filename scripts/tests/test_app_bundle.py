"""scripts/build_app_bundle.py (ADR 0095): the app bundle installed workers update to. Deterministic, exactly the
listed files, nothing per-machine."""

import hashlib
import importlib.util
import os
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "build_app_bundle", ROOT / "scripts" / "build_app_bundle.py"
)
bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle)

V = "0.0.13"
WHEEL = f"fleet_worker-{V}-py3-none-any.whl"
EXPECTED = [  # sorted, ASCII order: upper case, then fleet_worker-..., requirements, run, start, uninstall
    "FleetInstaller.psm1",
    WHEEL,
    "requirements.txt",
    "run.ps1",
    "start.ps1",
    "uninstall.ps1",
]
SECRET_URL = b"https://fleet-broker-secret.example"


def tree(tmp_path: Path) -> tuple[Path, Path]:
    win = tmp_path / "repo" / "installer" / "windows"
    win.mkdir(parents=True)
    for name in (
        "FleetInstaller.psm1",
        "run.ps1",
        "start.ps1",
        "uninstall.ps1",
        "install.ps1",
        "install.cmd",
    ):
        (win / name).write_text(f"# {name}\n", encoding="ascii")
    # Per-machine files that must never ship, even if they sit in the folder.
    (win / "pins.json").write_bytes(b'{"broker_url": "' + SECRET_URL + b'"}')
    (win / "config.json").write_bytes(b'{"broker_url": "' + SECRET_URL + b'"}')
    (win / "token.dpapi").write_text("secret", encoding="ascii")
    (win / "me.fleetinvite").write_text("secret", encoding="ascii")
    (tmp_path / "repo" / "notebooks").mkdir()
    (tmp_path / "repo" / "notebooks" / "requirements-colab.txt").write_bytes(
        b"httpx==1 --hash=sha256:00\n"  # bytes: write_text would turn \n into \r\n on Windows
    )
    wheel = tmp_path / WHEEL
    wheel.write_bytes(b"wheel bytes")
    return tmp_path / "repo", wheel


def test_holds_exactly_the_listed_files_flat(tmp_path):
    root, wheel = tree(tmp_path)
    out = bundle.build(root, V, wheel, tmp_path / "a")
    with zipfile.ZipFile(out) as z:
        assert z.namelist() == EXPECTED
        assert z.read("requirements.txt") == b"httpx==1 --hash=sha256:00\n"
        data = b"".join(z.read(n) for n in z.namelist())
    assert SECRET_URL not in data and b"secret" not in data


def test_is_deterministic(tmp_path):
    root, wheel = tree(tmp_path)
    first = bundle.build(root, V, wheel, tmp_path / "a").read_bytes()
    for p in (root / "installer" / "windows").iterdir():
        os.utime(p, (1_900_000_000, 1_900_000_000))  # other file times: same bytes
    second = bundle.build(root, V, wheel, tmp_path / "b").read_bytes()
    assert first == second
    with zipfile.ZipFile(tmp_path / "a" / f"fleet-worker-app-{V}.zip") as z:
        for info in z.infolist():
            assert (
                info.date_time == (1980, 1, 1, 0, 0, 0) and info.compress_type == zipfile.ZIP_STORED
            )
            assert info.external_attr >> 16 == 0o100644 and info.create_system == 3


def test_writes_the_sha256_file(tmp_path):
    root, wheel = tree(tmp_path)
    out = bundle.build(root, V, wheel, tmp_path / "a")
    line = (tmp_path / "a" / f"{out.name}.sha256").read_text(encoding="ascii")
    assert line == f"{hashlib.sha256(out.read_bytes()).hexdigest()}  {out.name}\n"


@pytest.mark.parametrize("version", ["v0.0.13", "0.0.13-rc1", "0.0", "00.0.1"])
def test_refuses_a_bad_version(tmp_path, version):
    root, wheel = tree(tmp_path)
    with pytest.raises(SystemExit, match="version"):
        bundle.build(root, version, wheel, tmp_path / "a")


def test_refuses_another_versions_wheel_and_an_existing_zip(tmp_path):
    root, wheel = tree(tmp_path)
    other = wheel.with_name("fleet_worker-0.0.11-py3-none-any.whl")
    other.write_bytes(b"x")
    with pytest.raises(SystemExit, match="wheel"):
        bundle.build(root, V, other, tmp_path / "a")
    bundle.build(root, V, wheel, tmp_path / "b")
    with pytest.raises(SystemExit, match="exists"):
        bundle.build(root, V, wheel, tmp_path / "b")
