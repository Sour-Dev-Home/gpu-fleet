"""Builds fleet-worker-app-<version>.zip, the app bundle installed workers update to (ADR 0095), and its .sha256.

  python scripts/build_app_bundle.py --version 0.0.13 --wheel worker/dist/fleet_worker-0.0.13-py3-none-any.whl \
      --out worker/dist

Holds exactly the launcher's scripts, the hash-pinned requirements and the wheel, flat. Nothing per-machine (broker
URL, results host, token): those stay in the machine's FleetWorker folder. Deterministic: sorted entries, stored (no
compression, so no zlib version can change the bytes), fixed times and modes, so a rebuild of a tag gives the same
SHA-256 as the release's."""

import argparse
import hashlib
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ("FleetInstaller.psm1", "run.ps1", "start.ps1", "uninstall.ps1")  # from installer/windows
REQUIREMENTS = Path("notebooks") / "requirements-colab.txt"  # shipped as requirements.txt
VERSION = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
ENTRY_TIME = (1980, 1, 1, 0, 0, 0)  # the earliest a zip can hold


def build(root: Path, version: str, wheel: Path, out_dir: Path) -> Path:
    if not VERSION.fullmatch(version):
        raise SystemExit(f"build_app_bundle: the version must look like 0.0.13, got {version!r}")
    expected = f"fleet_worker-{version}-py3-none-any.whl"
    if wheel.name != expected:
        raise SystemExit(f"build_app_bundle: the wheel must be {expected}, got {wheel.name}")
    files = {name: (root / "installer" / "windows" / name).read_bytes() for name in SCRIPTS}
    files["requirements.txt"] = (root / REQUIREMENTS).read_bytes()
    files[expected] = wheel.read_bytes()
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"fleet-worker-app-{version}.zip"
    if out.exists():
        raise SystemExit(f"build_app_bundle: {out} exists; delete it first")
    with zipfile.ZipFile(out, "w") as z:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=ENTRY_TIME)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3  # Unix, on every OS: the mode below means the same everywhere
            info.external_attr = 0o100644 << 16
            z.writestr(info, files[name])
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (out_dir / f"{out.name}.sha256").write_text(f"{digest}  {out.name}\n", encoding="ascii")
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--version", required=True)
    p.add_argument("--wheel", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    out = build(ROOT, a.version, a.wheel, a.out)
    print((out.parent / f"{out.name}.sha256").read_text(encoding="ascii"), end="")


if __name__ == "__main__":
    main()
