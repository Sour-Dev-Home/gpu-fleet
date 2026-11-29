"""The Colab notebook (Q100/Q104, ADR 0030): committed clean, with no secrets, installing only
hash-verified bytes. Generated lock file must match worker/uv.lock."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NOTEBOOK = ROOT / "notebooks/fleet-worker.ipynb"
LOCK = ROOT / "notebooks/requirements-colab.txt"
NB = json.loads(NOTEBOOK.read_text(encoding="utf-8"))


def source(cell: dict) -> str:
    return "".join(cell["source"])


CODE = [source(c) for c in NB["cells"] if c["cell_type"] == "code"]
ALL = "\n".join(source(c) for c in NB["cells"])


def test_is_nbformat_4_with_markdown_intro_first():
    assert NB["nbformat"] == 4
    assert NB["cells"][0]["cell_type"] == "markdown"
    intro = source(NB["cells"][0]).lower()
    for phrase in ("private", "unit balance", "keep the tab open"):
        assert phrase in intro, phrase


def test_has_no_outputs_and_no_execution_counts():
    for cell in NB["cells"]:
        if cell["cell_type"] == "code":
            assert cell["outputs"] == [], "outputs must be stripped (nbstripout)"
            assert cell["execution_count"] is None


def test_contains_no_token_like_literal_or_url_with_credentials():
    assert not re.search(r"\b[0-9a-fA-F]{40,}\b", ALL), (
        "a long hex literal (a hash must be a placeholder)"
    )
    assert not re.search(r"[A-Za-z0-9_-]{32,}", ALL), "a long token-like literal"
    assert not re.search(r"(?i)bearer\s+\S{8,}|://[^/\s]*:[^/\s]*@", ALL)


def test_config_cell_has_the_four_placeholders_to_fill():
    cfg = next(c for c in CODE if "WHEEL_URL" in c and "=" in c)
    for name in ("WHEEL_URL", "WHEEL_SHA256", "OLLAMA_VERSION", "OLLAMA_SHA256"):
        assert re.search(rf"^{name}\s*=\s*\"<[^\">]+>\"", cfg, re.MULTILINE), name


def test_secrets_come_from_colab_userdata_and_are_never_printed():
    secrets = next(c for c in CODE if "userdata" in c)
    assert "FLEET_WORKER_TOKEN" in secrets and "FLEET_BROKER_URL" in secrets
    assert "SystemExit" in secrets  # fails clearly when the module or a secret is missing
    for c in CODE:
        for line in c.splitlines():
            if "print(" in line:
                assert "environ" not in line and "token" not in line.lower(), line


def test_ollama_archive_is_hashed_before_it_is_extracted_and_binds_to_loopback():
    cell = next(c for c in CODE if "unzstd" in c)
    assert cell.index("hexdigest") < cell.index("unzstd")  # verified, then extracted
    assert "127.0.0.1:11434" in cell and "/api/version" in cell
    assert "FLEET_" not in cell.split("Popen")[1].split(")")[0], "serve must not inherit the token"


def test_wheel_install_requires_hashes_and_resolves_no_dependencies_by_itself():
    cell = next(c for c in CODE if "--require-hashes" in c)
    assert cell.count("--require-hashes") >= 2  # the wheel, and the dependency lock
    assert "--no-deps" in cell
    assert "WHEEL_SHA256" in cell and "requirements-colab.txt" in cell


def test_worker_started_with_the_exit_flags():
    cell = next(c for c in CODE if "fleet-worker" in c and "--idle-exit" in c)
    assert "15m" in cell and "--stop-claiming-after" in cell and "11h" in cell
    assert '"smoke"' in cell or "FLEET_RUNNER" in cell


def test_nbstripout_hook_is_pinned_by_commit_sha():
    config = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert re.search(r"kynan/nbstripout\n\s+rev: [0-9a-f]{40}\b", config)
    assert "id: nbstripout" in config


def test_lock_matches_the_workers_uv_lock():
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv not installed")
    out = subprocess.run(
        [uv, "export", "--frozen", "--no-dev", "--no-emit-project", "--no-header"],
        cwd=ROOT / "worker",
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert LOCK.read_text(encoding="utf-8").replace("\r\n", "\n") == out.replace("\r\n", "\n"), (
        "regenerate: (cd worker && uv export --frozen --no-dev --no-emit-project --no-header "
        "-o ../notebooks/requirements-colab.txt)"
    )


def test_lock_has_a_hash_for_every_package_and_no_otel_or_dev_tools():
    text = LOCK.read_text(encoding="utf-8")
    pins = re.findall(r"^([A-Za-z0-9_.-]+)==", text, re.MULTILINE)
    assert "httpx" in pins and pins
    assert text.count("--hash=sha256:") >= len(pins)
    assert not {"pytest", "opentelemetry-sdk"} & set(pins)
