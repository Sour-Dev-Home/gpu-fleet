"""The Colab notebook (Q100/Q104, ADR 0030): committed clean, with no secrets, installing only
hash-verified bytes. Generated lock file must match worker/uv.lock."""

import ast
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


def _calls(code: str, suffix: str):
    return [
        n
        for n in ast.walk(ast.parse(code))
        if isinstance(n, ast.Call) and ast.unparse(n.func).endswith(suffix)
    ]


def test_secrets_are_read_in_the_last_cell_only_and_never_enter_os_environ():
    assert sum("userdata" in c for c in CODE) == 1
    assert "userdata" in CODE[-1] and "fleet-worker" in CODE[-1]  # just before the worker starts
    for c in CODE:
        tree = ast.parse(c)
        for n in ast.walk(tree):
            targets = n.targets if isinstance(n, ast.Assign) else []
            for t in targets:
                assert "os.environ" not in ast.unparse(t), ast.unparse(n)
        assert "putenv" not in c and "environ.update" not in c and "environ.setdefault" not in c
    # the secret values land in worker_env, and nowhere else
    gets = [n for c in CODE for n in _calls(c, "userdata.get")]
    assert len(gets) == 1
    assert "worker_env[name] = userdata.get(name)" in CODE[-1]


def test_every_subprocess_but_the_worker_runs_without_fleet_variables():
    calls = [n for c in CODE for n in _calls(c, "subprocess.run") + _calls(c, "subprocess.Popen")]
    assert len(calls) >= 8, len(calls)
    envs = []
    for n in calls:
        env = [kw.value for kw in n.keywords if kw.arg == "env"]
        assert env, f"a subprocess without an explicit env: {ast.unparse(n)[:60]}"
        text = ast.unparse(env[0])
        envs.append(text)
        if "fleet-worker" in ast.unparse(n) and "Popen" in ast.unparse(n.func):
            assert text == "worker_env"
        else:
            assert text in {"clean_env", "serve_env"}, ast.unparse(n)[:60]
    assert envs.count("worker_env") == 1
    # clean_env, and serve_env built from it, hold no FLEET_* variable
    assert any('startswith("FLEET_")' in c and "clean_env" in c for c in CODE)
    assert any("serve_env = {**clean_env" in c for c in CODE)


def test_pip_installs_wheels_only():
    for c in CODE:
        if "--require-hashes" in c:
            assert c.count('"--only-binary=:all:"') == 1  # the one shared pip command line


def test_venv_is_made_without_pip_because_colab_has_no_ensurepip():
    # First real Colab run, 2026-11-29: Python 3.13 there has no ensurepip, so `venv` failed.
    cell = next(c for c in CODE if "--require-hashes" in c)
    assert '"--without-pip"' in cell and "python3-venv" not in cell
    assert "shutil.rmtree" in cell and cell.index("shutil.rmtree") < cell.index('"venv"')
    assert '"--python"' in cell and '"/content/fleet-venv/bin/python"' in cell
    assert (
        '"/content/fleet-venv/bin/python",\n    "-m",\n    "pip"' not in cell
    )  # the venv has no pip


def test_a_grant_access_timeout_is_reported_specifically():
    # Under "Run all" the pop-up times out; the message must not blame the secret.
    cell = CODE[-1]
    assert "TimeoutException" in cell
    assert "click Grant access in the pop-up, or re-run this cell" in cell
    assert cell.index("TimeoutException") < cell.index("is missing or Notebook access is off")
    assert "{e}" not in cell and "str(e)" not in cell  # still only the exception type


def test_the_runtime_is_released_after_the_worker_exits():
    # The worker exiting does not stop billing; the connected runtime does (about 1.87 units/h idle).
    cfg = next(c for c in CODE if "WHEEL_URL" in c and "=" in c)
    assert re.search(r"^RELEASE_RUNTIME_ON_EXIT\s*=\s*True\b", cfg, re.MULTILINE)
    last = CODE[-1]
    assert "from google.colab import runtime" in last and "runtime.unassign()" in last
    status = last.index('print(f"worker exited with status')
    guard = last.index("if RELEASE_RUNTIME_ON_EXIT:")
    assert status < guard < last.index("runtime.unassign()")  # status printed first, then released
    assert last.rstrip().endswith("runtime.unassign()")  # nothing runs after the release


def test_the_interrupted_worker_keeps_being_drained():
    last = CODE[-1]
    handler = last[last.index("except KeyboardInterrupt") :]
    assert handler.index("terminate()") < handler.index("for line in worker.stdout")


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
        [
            uv,
            "export",
            "--frozen",
            "--no-dev",
            "--extra",
            "pass1",
            "--no-emit-project",
            "--no-header",
        ],
        cwd=ROOT / "worker",
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert LOCK.read_text(encoding="utf-8").replace("\r\n", "\n") == out.replace("\r\n", "\n"), (
        "regenerate: (cd worker && uv export --frozen --no-dev --extra pass1 --no-emit-project --no-header "
        "-o ../notebooks/requirements-colab.txt)"
    )


def test_lock_has_a_hash_for_every_package_and_no_otel_or_dev_tools():
    text = LOCK.read_text(encoding="utf-8")
    pins = re.findall(r"^([A-Za-z0-9_.-]+)==", text, re.MULTILINE)
    assert "httpx" in pins and "av" in pins and pins  # av: the pass1 runner (PyAV)
    assert text.count("--hash=sha256:") >= len(pins)
    assert not {"pytest", "opentelemetry-sdk"} & set(pins)


# --- pass 1 on Colab (Q157) ---


def test_the_runner_is_a_choice_and_smoke_stays_the_default():
    cfg = next(c for c in CODE if "WHEEL_URL" in c and "=" in c)
    assert re.search(r"^RUNNER\s*=\s*\"smoke\"", cfg, re.MULTILINE)
    assert "pass1" in cfg and "render" in cfg  # the comment next to it names the other choices
    last = CODE[-1]
    assert "FLEET_RUNNER=RUNNER" in last and 'FLEET_RUNNER="smoke"' not in last
    assert (
        "RUNNER not in RUNNER_CHOICES" in last
    )  # a typo stops the notebook before anything is pulled
    assert '"pass1,render"' in last and '"render"' in last


def test_render_installs_blenders_libraries_without_secrets_and_caches_in_content():
    last = CODE[-1]
    assert 'if "render" in names:' in last
    assert "RENDER_PACKAGES" in last and "env=clean_env" in last
    assert 'FLEET_CACHE="/content/fleet-cache"' in last
    assert 'if "smoke" in names or "pass1" in names:' in last  # render alone pulls no model


def test_pass1_pulls_the_model_pinned_in_models_lock_and_the_worker_checks_its_digest():
    last = CODE[-1]
    lock = json.loads((ROOT / "worker/src/fleet_worker/models.lock").read_text(encoding="utf-8"))
    (name,) = lock  # the notebook's name is the lock's name, exactly (not a prefix of it)
    assert name == "qwen3-vl:8b-instruct"
    assert f'pull_model = "{name}"' in last


def test_footage_never_touches_drive_and_the_notebook_says_so():
    assert not re.search(
        r"drive\.mount|import drive|/content/drive|gdrive", "\n".join(CODE), re.IGNORECASE
    )
    prose = "\n".join(source(c) for c in NB["cells"] if c["cell_type"] == "markdown")
    assert "Drive" in prose and "/tmp" in prose and "deleted" in prose


def test_the_worker_writes_clips_under_tmp_only():
    assert '"TMPDIR": "/tmp"' in CODE[-1] or 'TMPDIR="/tmp"' in CODE[-1]
