"""ADR 0095: the broker, the launcher, the notebook and Terraform agree on where a release may come from, and the
real repository builds a bundle with exactly the listed files."""

import importlib.util
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/"
VERSION = r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})"


def text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_every_place_names_the_same_prefix_and_version_rule():
    assert f'RELEASE_PREFIX = "{PREFIX}"' in text("broker/src/fleet_broker/release.py")
    assert f"$script:ReleasePrefix = '{PREFIX}'" in text("installer/windows/FleetInstaller.psm1")
    assert f'RELEASE_PREFIX = \\"{PREFIX}\\"' in text("notebooks/fleet-worker.ipynb")
    assert f"{PREFIX}worker-v${{var.worker_release.version}}" in text(
        "infra/gcp/fleet/variables.tf"
    )
    assert VERSION in text("broker/src/fleet_broker/release.py")
    assert f"'^{VERSION}\\z'" in text("installer/windows/FleetInstaller.psm1")
    assert VERSION.replace("\\", "\\\\") in text("notebooks/fleet-worker.ipynb")
    assert f'"^{VERSION.replace(chr(92), chr(92) * 2)}$"' in text("infra/gcp/fleet/variables.tf")
    assert VERSION in text("scripts/build_app_bundle.py")


def test_the_real_repository_builds_the_listed_bundle(tmp_path):
    spec = importlib.util.spec_from_file_location("b", ROOT / "scripts" / "build_app_bundle.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    wheel = tmp_path / "fleet_worker-0.0.13-py3-none-any.whl"
    wheel.write_bytes(b"w")
    out = b.build(ROOT, "0.0.13", wheel, tmp_path / "out")
    scripts = ["FleetInstaller.psm1", "requirements.txt", "run.ps1", "start.ps1", "uninstall.ps1"]
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    # Plain sorted order (T3 ruling): nothing consumes it, the launcher checks the exact set of names.
    assert names == sorted([*scripts, wheel.name])
    bundle_entries = re.search(
        r"\$script:BundleScripts = @\(([^)]*)\)", text("installer/windows/FleetInstaller.psm1")
    )
    assert bundle_entries.group(1).replace("'", "").split(", ") == scripts
