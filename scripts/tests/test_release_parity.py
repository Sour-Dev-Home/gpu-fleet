"""ADR 0095: the broker, the launcher, the notebook and Terraform agree on where a release may come from, and the
real repository builds a bundle with exactly the listed files."""

import ast
import importlib.util
import json
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/"
VERSION = r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})"
ORIGINS = [
    "https://github.com",
    "https://release-assets.githubusercontent.com",
    "https://objects.githubusercontent.com",
]
SUFFIX = "worker-v{v}/fleet-worker-app-{v}.zip"
KEYS = {"version", "app_url", "app_sha256"}
SHA256 = "[0-9a-f]{64}"


def text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def notebook_code() -> str:
    cells = json.loads(text("notebooks/fleet-worker.ipynb"))["cells"]
    return "\n".join("".join(c["source"]) for c in cells if c["cell_type"] == "code")


def notebook_constant(name: str):
    tree = ast.parse(notebook_code())
    values = [
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and [t.id for t in node.targets if isinstance(t, ast.Name)] == [name]
    ]
    assert len(values) == 1, name
    return values[0]


def broker():
    spec = importlib.util.spec_from_file_location(
        "release", ROOT / "broker/src/fleet_broker/release.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def psm1_list(name: str) -> list[str]:
    found = re.findall(
        rf"\$script:{name} = @\(([^)]*)\)", text("installer/windows/FleetInstaller.psm1")
    )
    assert len(found) == 1, name
    return re.findall(r"'([^']*)'", found[0])


def test_the_launcher_and_the_notebook_download_from_the_same_origins():
    assert psm1_list("ReleaseOrigins") == ORIGINS
    assert list(notebook_constant("ALLOWED_ORIGINS")) == ORIGINS


def test_every_place_names_the_same_bundle_url():
    # The broker refuses any other app_url, Terraform's validation too, and the launcher and the notebook only
    # install exactly this URL: a typo in one of them means machines never update, silently.
    assert broker().app_url_for("1.2.3") == PREFIX + SUFFIX.format(v="1.2.3")
    assert f'($Prefix + "{SUFFIX.replace("{v}", "$v")}")' in text(
        "installer/windows/FleetInstaller.psm1"
    )
    assert f'data.get("app_url") == f"{{RELEASE_PREFIX}}{SUFFIX}"' in notebook_code()
    tf = SUFFIX.replace("{v}", "${var.worker_release.version}")
    assert f'var.worker_release.app_url == "{PREFIX}{tf}"' in text("infra/gcp/fleet/variables.tf")
    assert 'out = out_dir / f"fleet-worker-app-{version}.zip"' in text(
        "scripts/build_app_bundle.py"
    )


def test_every_place_takes_exactly_the_same_keys_and_sha256_rule():
    b = broker()
    assert b.KEYS == KEYS and "set(data) != KEYS" in text("broker/src/fleet_broker/release.py")
    assert b.SHA256.pattern == SHA256 and 'SHA256.fullmatch(data["app_sha256"])' in text(
        "broker/src/fleet_broker/release.py"
    )
    psm1 = text("installer/windows/FleetInstaller.psm1")
    assert psm1_list("ReleaseKeys") == sorted(KEYS)
    assert "if (($names -join ',') -cne ($script:ReleaseKeys -join ',')) { return $bad }" in psm1
    assert f"$s -cnotmatch '^{SHA256}\\z'" in psm1
    assert notebook_constant("RELEASE_KEYS") == KEYS
    code = notebook_code()
    assert "set(data) == RELEASE_KEYS" in code
    assert f're.fullmatch(r"{SHA256}", data["app_sha256"])' in code
    tf = text("infra/gcp/fleet/variables.tf")
    assert f'can(regex("^{SHA256}$", var.worker_release.app_sha256))' in tf
    block = re.search(
        r"type = object\(\{([^}]*)\}\)\n  default = null\n\n  validation \{\n    # can\(\)", tf
    )
    assert set(re.findall(r"^\s*(\w+)\s*=", block.group(1), re.MULTILINE)) == KEYS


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
