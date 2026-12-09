"""The Colab notebook (Q100/Q104, ADR 0030): committed clean, with no secrets, installing only
hash-verified bytes. Generated lock file must match worker/uv.lock."""

import ast
import hashlib
import io
import json
import re
import shutil
import subprocess
import urllib.error
import urllib.request
import zipfile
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


OLLAMA_DIGEST = "8eb99f9dd91c82f4c51a2c891415bfbdf07bd43f627d82514c47dfd613d2070f"  # v0.40.19 linux-amd64 tar.zst
CURRENT_LINK = "https://colab.research.google.com/github/Sour-Dev-Home/gpu-fleet/blob/main/notebooks/fleet-worker.ipynb"
PINNED_OLLAMA_LINE = f'OLLAMA_SHA256 = "{OLLAMA_DIGEST}"'


def test_contains_no_token_like_literal_or_url_with_credentials():
    # The one long hex literal allowed: Ollama's public archive digest, pinned so only RESULTS_HOST is left to fill.
    text = ALL.replace(PINNED_OLLAMA_LINE, "")
    assert not re.search(r"\b[0-9a-fA-F]{40,}\b", text), (
        "a long hex literal (a hash must be a placeholder)"
    )
    assert not re.search(r"[A-Za-z0-9_-]{32,}", text.replace(CURRENT_LINK, "")), (
        "a long token-like literal"
    )
    assert not re.search(r"(?i)bearer\s+\S{8,}|://[^/\s]*:[^/\s]*@", ALL)


def config_cell() -> str:
    return next(c for c in CODE if "WHEEL_URL" in c and "=" in c)


def test_every_apt_install_follows_an_apt_update_in_its_cell():
    # 2026-12-08: a fresh Colab runtime had no package lists, so the Ollama cell's `apt-get install zstd` exited 100
    installs = [c for c in CODE if '"apt-get", "install"' in c]
    assert installs
    for c in installs:
        update = c.find('"apt-get", "update"')
        assert -1 < update < c.find('"apt-get", "install"'), c[:80]


def test_only_the_results_host_is_left_to_fill():
    cfg = config_cell()
    assert re.findall(r'^([A-Z_0-9]+)\s*=\s*"<', cfg, re.MULTILINE) == ["RESULTS_HOST"]
    assert re.search(r'^WHEEL\s*=\s*"announced"', cfg, re.MULTILINE)
    for name in ("WHEEL_URL", "WHEEL_SHA256", "REQUIREMENTS_URL", "REQUIREMENTS_SHA256"):
        assert re.search(rf'^{name}\s*=\s*""', cfg, re.MULTILINE), name
    pins = json.loads((ROOT / "installer/windows/pins.json").read_text(encoding="utf-8"))
    assert f'OLLAMA_VERSION = "{pins["ollama_version"]}"' in cfg  # the same Ollama as the installer
    assert PINNED_OLLAMA_LINE in cfg


def test_the_first_cell_links_the_current_version():
    assert CURRENT_LINK in source(NB["cells"][0])


def test_the_runner_is_a_choice_and_auto_is_the_default():
    assert re.search(r'^RUNNER\s*=\s*"auto"', config_cell(), re.MULTILINE)
    last = CODE[-1]
    assert "FLEET_RUNNER=RUNNER" in last and "RUNNER not in RUNNER_CHOICES" in last
    assert re.search(r'RUNNER_CHOICES = \("auto",', last)
    # auto includes pass1 and render: the pinned model is pulled and Blender's libraries installed.
    assert 'names = ["pass1", "render"] if RUNNER == "auto" else RUNNER.split(",")' in last


def test_the_gates_are_the_exact_conditions():
    # Order alone passed with `if False:`; the exact lines are the contract.
    last_lines = CODE[-1].splitlines()
    assert 'if WHEEL == "announced" and not all(PASTED):' in last_lines
    install_lines = next(c for c in CODE if "def install_worker" in c).splitlines()
    assert "if any(PASTED) and not all(PASTED):" in install_lines
    assert "if all(PASTED):" in install_lines
    assert 'elif WHEEL == "announced":' in install_lines


def test_the_announced_install_runs_in_the_last_cell_after_the_secrets():
    last = CODE[-1]
    assert (
        last.index("userdata.get")
        < last.index("announced_release(")
        < last.index("install_worker(")
    )
    assert last.index("install_worker(") < last.index("subprocess.Popen")
    assert 'worker_env["FLEET_WORKER_TOKEN"]' in last


def helpers() -> dict:
    """The install cell's functions and constants, run outside Colab."""
    cell = next(c for c in CODE if "def announced_release" in c)
    tree = ast.parse(cell)
    keep = [
        n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.ClassDef))
        or (
            isinstance(n, ast.Assign)
            and ast.unparse(n.targets[0])
            in {"RELEASE_PREFIX", "VERSION_RE", "ALLOWED_ORIGINS", "RELEASE_KEYS"}
        )
    ]
    ns = {}
    exec(  # noqa: S102
        "import hashlib, io, json, pathlib, re, urllib.error, urllib.parse, urllib.request, zipfile",
        ns,
    )
    exec(compile(ast.Module(body=keep, type_ignores=[]), "install-cell", "exec"), ns)  # noqa: S102
    return ns


class Answer:
    def __init__(self, status, body=b""):
        self.status, self.body, self.reads = status, body, []

    def read(self, n=-1):
        self.reads.append(n)
        return self.body if n is None or n < 0 else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *e):
        pass


class Opener:
    def __init__(self, answer):
        self.answer, self.requests = answer, []

    def open(self, req, timeout):
        self.requests.append(req)
        return self.answer


TOKEN = "t" * 43
V = "0.0.13"
URL = f"https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/worker-v{V}/fleet-worker-app-{V}.zip"


def test_announced_release_sends_the_token_and_checks_the_answer():
    h = helpers()
    good = {"version": V, "app_url": URL, "app_sha256": "a" * 64}
    opener = Opener(Answer(200, json.dumps(good).encode()))
    assert h["announced_release"]("https://broker.example", TOKEN, opener) == good
    assert opener.requests[0].get_header("Authorization") == f"Bearer {TOKEN}"
    assert opener.requests[0].full_url == "https://broker.example/worker-release"
    for bad in (
        {**good, "version": "../x"},
        {**good, "app_url": URL.replace("Sour-Dev-Home", "x")},
        {**good, "app_sha256": "A" * 64},
        {**good, "extra": "x"},
        {"version": V, "app_url": URL},
    ):
        with pytest.raises(SystemExit, match="malformed"):
            h["announced_release"](
                "https://broker.example", TOKEN, Opener(Answer(200, json.dumps(bad).encode()))
            )
    with pytest.raises(SystemExit, match="WHEEL_URL"):
        h["announced_release"]("https://broker.example", TOKEN, Opener(Answer(204)))


def test_the_broker_call_refuses_redirects():
    h = helpers()
    req = urllib.request.Request(
        "https://broker.example/worker-release", headers={"Authorization": "Bearer x"}
    )
    with pytest.raises(urllib.error.HTTPError):
        h["NoRedirect"]().redirect_request(
            req, None, 302, "Found", {}, "https://elsewhere.example/"
        )


def test_the_broker_call_builds_its_opener_with_noredirect(monkeypatch):
    h = helpers()
    built = []
    opener = Opener(Answer(204))

    def fake_build_opener(*handlers):
        built.append(handlers)
        return opener

    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)
    with pytest.raises(SystemExit, match="WHEEL_URL"):
        h["announced_release"]("https://broker.example", TOKEN)
    assert built == [(h["NoRedirect"],)]


def test_a_non_https_broker_url_is_refused_before_the_token_is_used():
    h = helpers()
    for url in ("http://broker.example", "ftp://broker.example", "broker.example", ""):
        opener = Opener(Answer(204))
        with pytest.raises(SystemExit, match="https") as e:
            h["announced_release"](url, TOKEN, opener)
        assert opener.requests == [], url
        assert url not in str(e.value) or url == ""


class Failing:
    def __init__(self, exc):
        self.exc = exc

    def open(self, req, timeout):
        raise self.exc


@pytest.mark.parametrize(
    "opener",
    [
        Failing(TimeoutError("timed out")),
        Failing(urllib.error.URLError("nope")),
        Failing(ValueError("unknown url type: 'secret-broker.example'")),
        Opener(Answer(200, b"not json")),
        Opener(Answer(200, b"\xff\xfe")),
    ],
)
def test_transport_and_parse_failures_are_a_clear_exit_with_the_type_name_only(opener):
    h = helpers()
    with pytest.raises(SystemExit, match=r"Could not ask the broker") as e:
        h["announced_release"]("https://secret-broker.example", TOKEN, opener)
    assert "secret-broker" not in str(e.value) and "timed out" not in str(e.value)
    assert re.search(r"\((\w+Error|\w+Exception)\)", str(e.value))


def bundle_bytes(extra=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("requirements.txt", "httpx==1 --hash=sha256:00\n")
        z.writestr(f"fleet_worker-{V}-py3-none-any.whl", "wheel")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def test_fetch_bundle_checks_the_hash_before_opening_the_zip(tmp_path):
    h = helpers()
    data = bundle_bytes()
    release = {"version": V, "app_url": URL, "app_sha256": hashlib.sha256(b"other").hexdigest()}
    with pytest.raises(SystemExit, match="SHA-256"):
        h["fetch_bundle"](release, tmp_path / "b", urlopen=lambda url, timeout: Answer(200, data))
    assert not (tmp_path / "b").exists()


def test_fetch_bundle_reads_at_most_the_cap_plus_one_and_refuses_an_oversized_bundle(tmp_path):
    h = helpers()
    cap = 64 * 1024 * 1024
    data = b"x" * (cap + 1)
    release = {"version": V, "app_url": URL, "app_sha256": hashlib.sha256(data).hexdigest()}
    answer = Answer(200, data)
    with pytest.raises(SystemExit):
        h["fetch_bundle"](release, tmp_path / "b", urlopen=lambda url, timeout: answer)
    assert answer.reads == [cap + 1]  # a bare .read() would pull the whole body into memory
    assert not (tmp_path / "b").exists()


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError("timed out"),
        urllib.error.URLError("nope"),
        urllib.error.HTTPError(URL, 404, "Not Found", {}, None),
        ConnectionResetError("reset"),
    ],
)
def test_a_bundle_download_failure_is_a_clear_exit_with_the_type_name_only(tmp_path, exc):
    h = helpers()
    release = {"version": V, "app_url": URL, "app_sha256": "0" * 64}

    def failing(url, timeout):
        raise exc

    with pytest.raises(SystemExit, match=r"Could not download the app bundle \((\w+Error)\)") as e:
        h["fetch_bundle"](release, tmp_path / "b", urlopen=failing)
    assert "nope" not in str(e.value) and "timed out" not in str(e.value)
    assert e.value.__suppress_context__  # no traceback chained under the message
    assert not (tmp_path / "b").exists()


def test_fetch_bundle_with_a_missing_entry_is_a_clear_exit(tmp_path):
    h = helpers()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("requirements.txt", "x")
    data = buf.getvalue()
    release = {"version": V, "app_url": URL, "app_sha256": hashlib.sha256(data).hexdigest()}
    with pytest.raises(SystemExit, match=r"lacks fleet_worker-0\.0\.13-py3-none-any\.whl"):
        h["fetch_bundle"](release, tmp_path / "b", urlopen=lambda url, timeout: Answer(200, data))
    assert not (tmp_path / "b").exists()


@pytest.mark.parametrize(
    "target,allowed",
    [
        ("https://github.com/x", True),
        ("https://release-assets.githubusercontent.com/x", True),
        ("https://objects.githubusercontent.com/x", True),
        ("http://github.com/x", False),
        ("http://objects.githubusercontent.com/x", False),
        ("https://evil.example/x", False),
        ("https://github.com.evil.example/x", False),
        ("https://github.com@evil.example/x", False),
    ],
)
def test_every_bundle_redirect_hop_must_be_https_on_an_allowed_origin(target, allowed):
    h = helpers()
    req = urllib.request.Request(URL)
    handler = h["AllowedRedirect"]()
    if allowed:
        assert handler.redirect_request(req, None, 302, "Found", {}, target).full_url == target
    else:
        with pytest.raises(urllib.error.HTTPError):
            handler.redirect_request(req, None, 302, "Found", {}, target)


def test_the_default_bundle_download_uses_the_origin_checking_redirect_handler(monkeypatch):
    h = helpers()
    data = bundle_bytes()
    release = {"version": V, "app_url": URL, "app_sha256": hashlib.sha256(data).hexdigest()}
    built = []

    def fake_build_opener(*handlers):
        built.append(handlers)
        return type("O", (), {"open": staticmethod(lambda url, timeout: Answer(200, data))})()

    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        h["fetch_bundle"](release, d)
    assert built == [(h["AllowedRedirect"],)]


def test_fetch_bundle_extracts_only_the_two_files(tmp_path):
    h = helpers()
    data = bundle_bytes({"../evil.txt": "x", "run.ps1": "x"})
    release = {"version": V, "app_url": URL, "app_sha256": hashlib.sha256(data).hexdigest()}
    req, wheel = h["fetch_bundle"](
        release, tmp_path / "b", urlopen=lambda url, timeout: Answer(200, data)
    )
    assert sorted(p.name for p in (tmp_path / "b").iterdir()) == sorted([req.name, wheel.name])
    assert wheel.name == f"fleet_worker-{V}-py3-none-any.whl" and not list(tmp_path.rglob("evil*"))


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
    cell = next(c for c in CODE if "def install_worker" in c)
    fn = next(
        n
        for n in ast.parse(cell).body
        if isinstance(n, ast.FunctionDef) and n.name == "install_worker"
    )
    # real pip arguments, not comments: the shared command line carries the flag once, and both installs use it
    flags = [
        n for n in ast.walk(fn) if isinstance(n, ast.Constant) and n.value == "--require-hashes"
    ]
    assert len(flags) == 1
    runs = [
        n
        for n in ast.walk(fn)
        if isinstance(n, ast.Call) and ast.unparse(n.func) == "subprocess.run"
    ]
    pip_runs = [r for r in runs if ast.unparse(r.args[0]).startswith("[*pip,")]
    assert len(pip_runs) == 2
    assert any("'--no-deps'" in ast.unparse(r.args[0]) for r in pip_runs)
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


def test_runner_choices_name_every_kind_and_the_comment_lists_them():
    cfg = config_cell()
    assert "pass1" in cfg and "render" in cfg  # the comment next to it names the other choices
    last = CODE[-1]
    assert 'FLEET_RUNNER="smoke"' not in last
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
