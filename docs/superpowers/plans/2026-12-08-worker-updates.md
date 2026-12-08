# Worker updates from a broker-announced release: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (chosen; concurrent
> builders where tasks are independent, see "Parallel groups") or superpowers:executing-plans to implement this plan
> task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Base for `start.ps1`:** PR #183 (`fix/installer-runner-choice`, the `start.ps1 -Runner` ValidateSet and worker
> 0.0.11) was **OPEN, not merged** when this plan was written (2026-12-08). Task 6 plans against that branch's
> `installer/windows/start.ps1` (cited below as `start.ps1@183`) and merges it first. Task 8 bumps to 0.0.13 on top of
> #183's 0.0.11. If #183 has merged by then, merge `origin/main` instead (Task 6 Step 0, Task 8 Step 0).
> **Versions (coordinator, 2026-12-08):** #183 merged (f1b18ce, merged into this branch). PR #184 (Blender scene
> errors) takes 0.0.12, so every version in this plan moved up by one: the launcher release is 0.0.13, the rollback
> drill goes 0.0.14 back to 0.0.13.

**Goal:** Installed workers and the Colab notebook run the worker release the broker announces, verified by an
announced SHA-256 and fetched only from this repository's GitHub releases, and every worker offers every job kind it
can set up (`FLEET_RUNNER=auto`).

**Architecture:** One Terraform variable becomes the broker's `FLEET_WORKER_RELEASE`, served by `GET /worker-release`
to worker tokens. The release workflow adds a deterministic, attested `fleet-worker-app-X.Y.Z.zip`. On the machine a
small, stable `start.ps1` asks the broker, downloads and checks the bundle with functions in `FleetInstaller.psm1`,
installs it side by side (`app-<v>`, `venv-<v>`, `current.txt`), and runs that version's `run.ps1` (today's start
logic). Any failure runs the installed version.

**Tech Stack:** Python 3.11 (worker, broker: FastAPI; pytest), PowerShell 5.1 and 7 (installer; .NET `HttpClient`,
`System.IO.Compression`), GitHub Actions, Terraform (Google provider), Jupyter (Colab).

**Spec:** `docs/superpowers/specs/2026-12-08-worker-updates-design.md` (authority, approved).
**ADR:** `docs/adr/0095-worker-updates-from-a-broker-announced-release.md` (Proposed; stays Proposed until the
maintainer approves it).

## Global Constraints

- Every behaviour change has a test that fails without it. After each task, run one `scripts/mutate.py` check on its
  core line (each task names it) and record the verdict (CAUGHT) in the task's hand-back.
- Narrow tests while building. `scripts/check.sh` runs once, in Task 8, never in two worktrees at once.
- Commits: conventional subjects, ending with exactly this trailer and no other:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
- No absolute user paths, names or emails in the repo; no broker URL, results host or token in any committed file.
- `installer/windows/*` stays ASCII and Windows PowerShell 5.1 compatible: no `??`, `?.`, ternary, `&&`, `||`,
  `ConvertFrom-Json -AsHashtable`, `Get-FileHash`; match with `-cmatch`/`-ceq` and end patterns with `\z`
  (rules: `installer/windows/FleetInstaller.psm1:5-12`, checked by `scripts/tests/test_installer_checks.py:312-347`;
  the tests read these files with `encoding="ascii"`, `scripts/tests/test_installer_run.py:12`).
- New PowerShell code joins paths one segment at a time (`Join-Path (Join-Path $venv 'Scripts') 'python.exe'`), so the
  pwsh tests on Linux CI see real folders, not a file named `Scripts\python.exe`.
- Native commands inside module functions pipe stdout to `Out-Host` (a function's stray output becomes its return
  value). No `2>&1` on native commands (5.1 turns stderr into terminating errors under `Stop`).
- Exact values, shared by every task (Task 8 adds a parity test across all four places):
  - release prefix: `https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/`
  - bundle URL: `<prefix>worker-v<version>/fleet-worker-app-<version>.zip`
  - version: `(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})`, whole string
  - sha256: 64 lower-case hex
  - allowed download origins: `https://github.com`, `https://release-assets.githubusercontent.com`,
    `https://objects.githubusercontent.com`
  - bundle entries (flat, nothing else): `FleetInstaller.psm1`, `requirements.txt`, `run.ps1`, `start.ps1`,
    `uninstall.ps1`, `fleet_worker-<version>-py3-none-any.whl`
  - broker answer and env value: JSON object with exactly `version`, `app_url`, `app_sha256`; 204 when none.
- Never `terraform apply`. Task 7 runs `infra-reviewer` in the foreground; the maintainer runs `plan` and `apply`.

## Rulings made while planning (spec conflicts and gaps)

1. **Download hosts.** The spec allows `github.com` and `objects.githubusercontent.com`. On 2026-12-08 a release asset of
   this repo (`worker-v0.0.10/...whl.sha256`) redirected to `https://release-assets.githubusercontent.com/...`
   (`curl -sI`, `Location:` header). Ruling: allow all three origins; without the new one no update would ever
   download.
2. **Which version is installed.** The spec names both `app\version.txt` and `current.txt`. Ruling: `current.txt` in
   `FleetWorker\` is the only record, read through `Get-CurrentFleetVersion`, which also requires the version to be
   complete (`app-<v>\bundle.sha256` written last, `venv-<v>\Scripts\python.exe` present).
3. **Bundle layout.** The spec lists `installer/windows/{...}`. Ruling: flat entries (list above), so the path guard
   is an exact allow-list of names.
4. **The bundle's `start.ps1`.** Kept in the bundle as the spec lists it, but the launcher never replaces itself from
   a bundle (spec section 4: "changing `start.ps1` itself still needs an installer build").
5. **`pins.json` to `config.json`.** `config.json` holds `broker_url`, `results_host`, `model`, `python`: the
   per-machine values plus the installer-level model and Python pins that `run.ps1` and the venv step need. The
   token stays in `token.dpapi`. Model and Ollama pins still change only with an installer build (spec section 6).
6. **The installer zip carries the app bundle** instead of the wheel plus `requirements.txt`, so install and update
   share one code path (`Install-FleetVersion`). `pins.json` gets `app: {file, sha256}` in place of `wheel`.
7. **Notebook secrets.** `scripts/tests/test_notebook.py:74-87` pins that secrets are read only in the last cell. The
   announced install needs the token, so it runs in the last cell, before the worker starts. The token goes only into
   the `/worker-release` request header, which refuses redirects (urllib forwards `Authorization` on redirects).
8. **Notebook values to fill (coordinator addition).** With `WHEEL = "announced"`, only `RESULTS_HOST` and the Colab
   secrets remain. That needs committed Ollama pins: `OLLAMA_VERSION = "v0.40.19"` (the installer's
   `ollama_version`) and `OLLAMA_SHA256` = the `ollama-linux-amd64.tar.zst` digest
   `8eb99f9dd91c82f4c51a2c891415bfbdf07bd43f627d82514c47dfd613d2070f` (from `gh release view v0.40.19 -R
   ollama/ollama --json assets`, 2026-12-08). `test_notebook.py:42-47` forbids long hex literals; it gets one exact
   exception for that assignment line. **The maintainer should know** that the notebook now pins Ollama in the repo.
9. **3-crash fallback** (spec: "Optional"): not built (YAGNI). A rollback announcement covers it.
10. **Attestation.** A second `attest-build-provenance` step with the same pinned SHA, subject the zip. That is
    certain to work; a multi-path `subject-path` in one step was not confirmed in the docs.
11. **`auto` and Ollama on installed workers.** The worker drops `pass1` when the model server is missing or
    unreachable (spec section 1). `run.ps1` still stops when the private Ollama fails to start or the model does not
    fit (today's behaviour, `start.ps1@183:57-75`). **Maintainer decision (2026-12-08): yes.** With `-Runner auto`,
    Task 6's `run.ps1` logs one line naming why Ollama is unavailable and starts the worker anyway (the worker then
    drops `pass1` itself); an explicit `-Runner pass1` or `pass1,render` still stops as today. Task 6 adds a test.
12. **Validation strictness.** Broker, Terraform, launcher and notebook all require the exact bundle URL for the
    version, not just the prefix.
13. **The real rollback drill.** The spec rolls back to 0.0.11, which has no app bundle (bundles start with 0.0.13).
    Announcing it would only fall back to the installed version. Ruling: drill with 0.0.14 then 0.0.13 (Task 8
    runbook text, "For the maintainer").

## Review Focus

Security-sensitive behaviour. Each line names its test; the owning task writes it.

1. **Host allow-list after redirects.** Every hop is checked before it is requested; a redirect to another host, to
   `http`, with user info or another port is refused and never requested. Tests: Task 4
   `test_a_redirect_to_another_host_is_refused_before_it_is_requested`, `test_release_origins`; notebook: the
   broker call refuses redirects, Task 5 `test_the_broker_call_refuses_redirects`.
2. **sha256 checked before unpacking.** Nothing is unpacked, and no `app-<v>` exists, unless the downloaded bytes
   have the announced hash. Tests: Task 4 `test_a_hash_mismatch_keeps_the_installed_version`; Task 5
   `test_fetch_bundle_checks_the_hash_before_opening_the_zip`.
3. **Zip path guards.** Only the exact bundle names unpack; `..`, absolute, drive and nested names refuse the whole
   bundle before one byte is written. Tests: Task 4 `test_a_bundle_with_any_other_entry_is_refused` (parametrized),
   Task 5 `test_fetch_bundle_extracts_only_the_two_files`.
4. **Partial download or venv cleaned up.** `.part`, the zip, `app-<v>` and `venv-<v>` are deleted after a failure; a
   half-made version from a crash is replaced. Tests: Task 4 `test_a_failed_venv_is_deleted`,
   `test_a_half_made_version_is_replaced`, `test_a_download_over_the_size_cap_is_deleted`.
5. **Fall back to the installed version.** Offline, 5xx, 204, malformed answers and every install failure keep
   `current.txt`. Tests: Task 4 `test_offline_keeps_the_installed_version`, `test_a_5xx_or_204_keeps...`,
   `test_a_malformed_announcement_creates_nothing`.
6. **The token never on a command line or in a log.** The token goes only in the broker request's header, in process;
   never to the download host, never into a message. Tests: Task 4 `test_the_token_goes_to_the_broker_only`,
   `test_the_token_is_never_in_the_output`; Task 6 `test_start_keeps_the_token_off_command_lines_and_logs`.
7. **Downgrade allowed.** An older announced version is installed or switched to (a kept one without downloading).
   Tests: Task 4 `test_rollback_to_a_kept_version_downloads_nothing`, `test_downgrade_to_a_version_not_kept_installs_it`.

Other failure modes a person would hit:
- **The running version is never deleted.** `Install-FleetVersion` deletes `app-<v>`/`venv-<v>` before installing; it
  must never run for `current`. `Update-FleetVersion` returns early when the announced version equals `current`
  (Task 4 `test_up_to_date_touches_nothing`), and only-two-kept keeps `current` (Task 4 `test_only_two_versions_are_kept`).
- **A malformed `FLEET_WORKER_RELEASE` stops the broker before it opens a pool** (Task 2
  `test_a_malformed_release_stops_the_broker_at_startup`).
- **`auto` never offers a test runner** (Task 1 `test_auto_offers_every_runner_but_the_test_ones`).

---

### Task 1: `FLEET_RUNNER=auto` in the worker

**Files:**
- Modify: `worker/src/fleet_worker/cli.py:6-11` (docstring), `:97-114` (`_smoke`, `_pass1`), `:137-144` (`RUNNERS`,
  `NEEDS_MODEL_SERVER`), `:195-216` (`runner_names`, `Config`), `:338-352` (`build_runner`)
- Create: `worker/tests/test_cli_auto.py`

**Interfaces:**
- Consumes: `RUNNERS` (`cli.py:138`), `ModelServerUnavailable(SystemExit)` (`smoke.py:24`),
  `RenderUnavailable(SystemExit)` (`render/blender.py:84`), `declares` (`worker/tests/fakes.py:9`).
- Produces: `cli.AUTO = "auto"`, `cli.TEST_RUNNERS = {"echo", "smoke"}`, `Config.auto: bool`. `FLEET_RUNNER=auto`
  is what Tasks 5 and 6 pass to the worker.

Today: an explicit list drops a runner whose setup raises `SystemExit` (`cli.py:344-351`), but a missing
`FLEET_MODEL_URL` stops the worker in `Config` (`cli.py:212-216`) before any runner is tried.

- [ ] **Step 1: Write the failing tests** in `worker/tests/test_cli_auto.py`:

```python
"""FLEET_RUNNER=auto (ADR 0095): every runner but the test ones, each dropped if it can't set up."""

import logging

import pytest
from fakes import declares
from fleet_worker import cli
from fleet_worker.cli import Config, build_runner, runner_names
from fleet_worker.render.blender import RenderUnavailable
from fleet_worker.smoke import ModelServerUnavailable

TOKEN = "test-worker-token-0123456789abcdefghij"  # a test value, not a secret
ENV = {"FLEET_BROKER_URL": "http://127.0.0.1:8000", "FLEET_WORKER_TOKEN": TOKEN}
AUTO = ENV | {"FLEET_RUNNER": "auto"}


def stub(version):
    return declares(lambda job, keepalive: b"", version, models=("m",))


def down(config):
    raise ModelServerUnavailable(
        "fleet-worker: model server at http://127.0.0.1:9 unreachable (ConnectError)"
    )


def no_blender(config):
    raise RenderUnavailable("fleet-worker: no pinned Blender build for darwin/arm64; render is off")


def test_auto_offers_every_runner_but_the_test_ones():
    assert runner_names("auto") == ["pass1", "render"]
    assert runner_names(" auto ") == ["pass1", "render"]
    assert Config(AUTO).runner_names == ["pass1", "render"]


def test_auto_follows_runners_added_later(monkeypatch):
    monkeypatch.setitem(cli.RUNNERS, "newkind", stub("new-v1"))
    assert runner_names("auto") == ["pass1", "render", "newkind"]


@pytest.mark.parametrize("raw", ["auto,render", "render,auto"])
def test_auto_stands_alone(raw):
    with pytest.raises(SystemExit, match="auto"):
        Config(ENV | {"FLEET_RUNNER": raw})


def test_auto_without_a_model_url_drops_pass1_and_keeps_render(monkeypatch, caplog):
    render = stub("blender-v1")
    monkeypatch.setitem(cli.RUNNERS, "render", lambda config: render)
    config = Config(AUTO)  # no FLEET_MODEL_URL: not an error under auto
    with caplog.at_level(logging.WARNING, logger="fleet_worker"):
        assert build_runner(config) is render
    lines = [r.getMessage() for r in caplog.records if "is off:" in r.getMessage()]
    assert lines == ["runner pass1 is off: fleet-worker: missing FLEET_MODEL_URL"]


def test_auto_with_an_unreachable_model_server_drops_pass1(monkeypatch):
    render = stub("blender-v1")
    monkeypatch.setitem(cli.RUNNERS, "pass1", down)
    monkeypatch.setitem(cli.RUNNERS, "render", lambda config: render)
    assert build_runner(Config(AUTO | {"FLEET_MODEL_URL": "http://127.0.0.1:9"})) is render


def test_auto_with_nothing_left_exits_with_each_reason(monkeypatch):
    monkeypatch.setitem(cli.RUNNERS, "pass1", down)
    monkeypatch.setitem(cli.RUNNERS, "render", no_blender)
    with pytest.raises(SystemExit) as e:
        build_runner(Config(AUTO | {"FLEET_MODEL_URL": "http://127.0.0.1:9"}))
    message = str(e.value)
    assert message.startswith("fleet-worker: no runner in FLEET_RUNNER could start: ")
    assert "pass1: fleet-worker: model server at http://127.0.0.1:9 unreachable" in message
    assert "render: fleet-worker: no pinned Blender build for darwin/arm64" in message


def test_an_explicit_list_still_needs_the_model_url_and_echo_stays_the_default():
    with pytest.raises(SystemExit, match="FLEET_MODEL_URL"):
        Config(ENV | {"FLEET_RUNNER": "pass1,render"})
    assert Config(ENV).runner_names == ["echo"]
```

- [ ] **Step 2: Run, expect FAIL** (`unknown FLEET_RUNNER 'auto'`):
  `cd worker && uv run -q --locked pytest tests/test_cli_auto.py -q -p no:cacheprovider`

- [ ] **Step 3: Implement** in `cli.py`.

After `NEEDS_MODEL_SERVER` (`cli.py:144`):

```python
# Never offered by FLEET_RUNNER=auto (ADR 0095): checks and stand-ins, not job kinds a volunteer serves.
TEST_RUNNERS = {"echo", "smoke"}
AUTO = "auto"
```

Add a helper above `_smoke` and call it first in `_smoke` and `_pass1` (before the `pass1` import, so a missing URL
reads the same with or without the extra):

```python
def _need_model_url(config: "Config") -> None:
    # Under auto, Config lets a missing FLEET_MODEL_URL through: the runner that needs it is the one dropped.
    if not config.model_url.strip():
        raise SystemExit("fleet-worker: missing FLEET_MODEL_URL")
```

`runner_names` (`cli.py:195`):

```python
def runner_names(raw: str) -> list[str]:
    """FLEET_RUNNER: one name, a comma list (ADR 0094), or `auto`: every runner but the test ones (ADR 0095).
    Empty names, repeats, unknown names and `auto` inside a list stop the worker."""
    if raw.strip() == AUTO:
        return [n for n in RUNNERS if n not in TEST_RUNNERS]
    names = [n.strip() for n in raw.split(",")]
    if any(not n for n in names):
        raise SystemExit(f"fleet-worker: FLEET_RUNNER has an empty name: {raw!r}")
    if AUTO in names:
        raise SystemExit(f"fleet-worker: FLEET_RUNNER=auto stands alone, not in a list: {raw!r}")
    ...  # the existing repeat and unknown checks
```

`Config.__init__` (`cli.py:209-216`):

```python
        raw = env.get("FLEET_RUNNER", "echo")
        names = runner_names(raw)
        self.auto = raw.strip() == AUTO
        required = ["FLEET_BROKER_URL", "FLEET_WORKER_TOKEN"]
        # An explicit model runner needs the URL now; under auto the runner is dropped instead (build_runner).
        if not self.auto and any(n in NEEDS_MODEL_SERVER for n in names):
            required.append("FLEET_MODEL_URL")
```

`build_runner` (`cli.py:338-352`):

```python
if len(config.runner_names) == 1 and not config.auto:
    return RUNNERS[config.runner_names[0]](config)
built, reasons = [], []
for name in config.runner_names:
    try:
        built.append(RUNNERS[name](config))
    except SystemExit as e:
        log.warning("runner %s is off: %s", name, e)
        reasons.append(f"{name}: {e}")
if not built:
    raise SystemExit("fleet-worker: no runner in FLEET_RUNNER could start: " + "; ".join(reasons))
return built[0] if len(built) == 1 else MultiRunner(built)
```

Update the module docstring's `FLEET_RUNNER` paragraph (`cli.py:6-11`): add "or `auto`: every runner but echo and
smoke (today pass1 and render); a runner that cannot set up, including pass1 without a reachable model server, is left
out with one log line".

- [ ] **Step 4: Run, expect PASS**, then the neighbours:
  `cd worker && uv run -q --locked pytest tests/test_cli_auto.py tests/test_multi_runner.py tests/test_cli.py -q -p no:cacheprovider`
- [ ] **Step 5: Mutation check:**
  `uv run --no-project scripts/mutate.py worker/src/fleet_worker/cli.py 'TEST_RUNNERS = {"echo", "smoke"}' 'TEST_RUNNERS = {"echo"}' --pkg worker -- tests/test_cli_auto.py`
  Expect CAUGHT.
- [ ] **Step 6: Commit** `feat(worker): FLEET_RUNNER=auto offers every job kind the worker can set up (ADR 0095)`.

---

### Task 2: The broker announces the release (`GET /worker-release`)

**Files:**
- Create: `broker/src/fleet_broker/release.py`, `broker/tests/test_worker_release.py`
- Modify: `broker/src/fleet_broker/app.py:271-292` (`create_app` parameter), after `:465-470` (the route, next to
  `/health`), `:895-896` and `:928-950` (`_from_env`)

**Interfaces:**
- Consumes: `worker` dependency list (`app.py:429`: `_worker_checker` with the `polls` per-token buckets,
  `app.py:206-233`); `_from_env` startup validation pattern (`s3.max_result_bytes_from_env`, `s3.py:189-199`,
  called at `app.py:896` before `make_pool` at `:905`).
- Produces: `release.RELEASE_PREFIX`, `release.VERSION` (compiled), `release.WorkerRelease(version, app_url,
  app_sha256)`, `release.app_url_for(version) -> str`, `release.parse_worker_release(raw: str) -> WorkerRelease | None`,
  `release.worker_release_from_env(env) -> WorkerRelease | None`; `create_app(..., worker_release: WorkerRelease |
  None = None)`; env `FLEET_WORKER_RELEASE` = JSON `{"version", "app_url", "app_sha256"}` or empty. Task 7 writes that
  env from Terraform with `jsonencode` (keys in any order).

- [ ] **Step 1: Write the failing tests** `broker/tests/test_worker_release.py`:

```python
"""GET /worker-release (ADR 0095): the release installed workers update to, for worker tokens only."""

import json

import pytest
from fastapi.testclient import TestClient
from fleet_broker.app import _from_env, create_app
from fleet_broker.release import WorkerRelease, app_url_for, parse_worker_release
from tokens import ADMIN, WORKER

ALL = {"footage", "derived", "open"}
SHA = "a" * 64
URL = "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/worker-v0.0.13/fleet-worker-app-0.0.13.zip"
GOOD = WorkerRelease("0.0.13", URL, SHA)


def client(db_url, token, **kw) -> TestClient:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return TestClient(create_app(db_url, WORKER, ADMIN, ALL, **kw), headers=headers)


def test_the_url_is_this_repositorys_release_asset():
    assert app_url_for("0.0.13") == URL


def test_needs_a_worker_token(db_url):
    for token in (None, "wrong", ADMIN):
        r = client(db_url, token, worker_release=GOOD).get("/worker-release")
        assert r.status_code == 401, token


def test_answers_the_announcement(db_url):
    r = client(db_url, WORKER, worker_release=GOOD).get("/worker-release")
    assert r.status_code == 200
    assert r.json() == {"version": "0.0.13", "app_url": URL, "app_sha256": SHA}


def test_answers_204_when_nothing_is_announced(db_url):
    r = client(db_url, WORKER).get("/worker-release")
    assert r.status_code == 204 and r.content == b""


def test_is_under_the_worker_rate_limit(db_url):
    c = client(db_url, WORKER, worker_release=GOOD, worker_rate=0.001, worker_burst=1)
    assert c.get("/worker-release").status_code == 200
    r = c.get("/worker-release")
    assert r.status_code == 429 and "Retry-After" in r.headers


def good(**change) -> str:
    return json.dumps({"version": "0.0.13", "app_url": URL, "app_sha256": SHA} | change)


def test_parses_a_good_value_and_empty_is_none():
    assert parse_worker_release(good()) == GOOD
    assert parse_worker_release("") is None and parse_worker_release("  \n") is None


BAD = {
    "not json": "{",
    "a list": "[]",
    "a missing key": json.dumps({"version": "0.0.13", "app_url": URL}),
    "an extra key": good(note="x"),
    "a number version": good(version=12),
    "a prerelease": good(version="0.0.13-rc1"),
    "a v prefix": good(version="v0.0.13"),
    "a leading zero": good(version="00.0.13"),
    "a path in the version": good(version="0.0.13/../x"),
    "another repository": good(app_url=URL.replace("Sour-Dev-Home/gpu-fleet", "someone/gpu-fleet")),
    "http": good(app_url=URL.replace("https://", "http://")),
    "another version's bundle": good(app_url=app_url_for("0.0.11")),
    "a query": good(app_url=URL + "?x=1"),
    "upper-case hex": good(app_sha256="A" * 64),
    "a short hash": good(app_sha256="a" * 63),
}


@pytest.mark.parametrize("raw", BAD.values(), ids=BAD.keys())
def test_refuses_a_malformed_value(raw):
    with pytest.raises(ValueError, match="FLEET_WORKER_RELEASE"):
        parse_worker_release(raw)


def test_a_malformed_release_stops_the_broker_at_startup(monkeypatch, db_url):
    monkeypatch.setenv("FLEET_WORKER_TOKEN", WORKER)
    monkeypatch.setenv("FLEET_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("FLEET_DATABASE_URL", db_url)
    monkeypatch.setenv("FLEET_WORKER_CLEARANCE", "open")
    monkeypatch.setenv("FLEET_WORKER_RELEASE", json.dumps({"version": "0.0.13"}))
    with pytest.raises(ValueError, match="FLEET_WORKER_RELEASE"):
        _from_env()
```

- [ ] **Step 2: Run, expect FAIL** (`ModuleNotFoundError: fleet_broker.release`). The broker tests need PostgreSQL:
  start a throwaway one the way `scripts/check.sh:110-130` does (image `PG_IMAGE` from `scripts/check.sh:102`, a random
  password in the environment only, loopback port), export `FLEET_TEST_DATABASE_URL`, then
  `cd broker && uv run -q --locked pytest tests/test_worker_release.py -q -p no:cacheprovider`. Remove the container
  afterwards (`docker rm -f -v`).

- [ ] **Step 3: Implement** `broker/src/fleet_broker/release.py`:

```python
"""The worker release the broker announces (ADR 0095). Installed workers and the notebook update to it on start,
and only to this repository's release asset with this SHA-256: a compromised broker config alone can point workers at
an older real release, never at other bytes. Set from Terraform's worker_release as FLEET_WORKER_RELEASE (JSON)."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

RELEASE_PREFIX = "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/"
VERSION = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
SHA256 = re.compile(r"[0-9a-f]{64}")
KEYS = {"version", "app_url", "app_sha256"}


@dataclass(frozen=True)
class WorkerRelease:
    version: str
    app_url: str
    app_sha256: str


def app_url_for(version: str) -> str:
    return f"{RELEASE_PREFIX}worker-v{version}/fleet-worker-app-{version}.zip"


def parse_worker_release(raw: str) -> WorkerRelease | None:
    """None when empty (nothing announced); a ValueError naming FLEET_WORKER_RELEASE for anything malformed."""
    raw = raw.strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValueError(
            "FLEET_WORKER_RELEASE must be JSON: version, app_url, app_sha256"
        ) from None
    if (
        not isinstance(data, dict)
        or set(data) != KEYS
        or not all(isinstance(v, str) for v in data.values())
    ):
        raise ValueError(
            "FLEET_WORKER_RELEASE must hold exactly version, app_url and app_sha256, as strings"
        )
    version = data["version"]
    if not VERSION.fullmatch(version):
        raise ValueError(f"FLEET_WORKER_RELEASE version must look like 0.0.13, got {version!r}")
    if data["app_url"] != app_url_for(version):
        raise ValueError(f"FLEET_WORKER_RELEASE app_url must be {app_url_for(version)}")
    if not SHA256.fullmatch(data["app_sha256"]):
        raise ValueError("FLEET_WORKER_RELEASE app_sha256 must be 64 lower-case hex characters")
    return WorkerRelease(version, data["app_url"], data["app_sha256"])


def worker_release_from_env(env: Mapping[str, str]) -> WorkerRelease | None:
    return parse_worker_release(env.get("FLEET_WORKER_RELEASE", ""))
```

In `app.py`: import `from .release import WorkerRelease, worker_release_from_env`; add the keyword
`worker_release: WorkerRelease | None = None` to `create_app` (after `registry`, `app.py:291`) and one docstring line
("`worker_release`: what GET /worker-release announces (ADR 0095); None answers 204."). The route, after `/health`:

```python
    @app.get("/worker-release", dependencies=worker, response_model=None)
    def get_worker_release() -> Response | dict:
        """The release installed workers update to on start (ADR 0095). The worker routes' token check and rate
        limit; 204 when nothing is announced, and workers keep what they have."""
        if worker_release is None:
            return Response(status_code=204)
        return {
            "version": worker_release.version,
            "app_url": worker_release.app_url,
            "app_sha256": worker_release.app_sha256,
        }
```

In `_from_env`, after `max_result_bytes = ...` (`app.py:896`), before `make_pool`:

```python
    # The announced worker release (ADR 0095): a malformed one stops the broker here, before any pool.
    worker_release = worker_release_from_env(os.environ)
```

and pass `worker_release=worker_release` in the `create_app(...)` call (`app.py:928-950`).

- [ ] **Step 4: Run, expect PASS**, plus `tests/test_app.py tests/test_clearance.py`.
- [ ] **Step 5: Mutation check:** `uv run --no-project scripts/mutate.py broker/src/fleet_broker/release.py 'if data["app_url"] != app_url_for(version):' 'if not data["app_url"].startswith(RELEASE_PREFIX):' --pkg broker -- tests/test_worker_release.py` (needs `FLEET_TEST_DATABASE_URL`). Expect CAUGHT.
- [ ] **Step 6: Commit** `feat(broker): GET /worker-release announces the worker release from FLEET_WORKER_RELEASE (ADR 0095)`.

---

### Task 3: The deterministic app bundle builder

**Files:**
- Create: `scripts/build_app_bundle.py`, `scripts/tests/test_app_bundle.py`

**Interfaces:**
- Produces: `python scripts/build_app_bundle.py --version X.Y.Z --wheel <path> --out <dir>` writes
  `<dir>/fleet-worker-app-X.Y.Z.zip` and `<dir>/fleet-worker-app-X.Y.Z.zip.sha256` (`<hex>  <name>\n`, the
  `sha256sum` format the wheel's `.sha256` uses, `release-worker.yml:56-61`). Functions `build(root, version, wheel,
  out_dir) -> Path`, constants `SCRIPTS`, `ENTRY_TIME`. Task 7 calls it from the workflow; Task 8 runs it on the real
  repo.
- Sources: `installer/windows/{FleetInstaller.psm1, run.ps1, start.ps1, uninstall.ps1}` (run.ps1 arrives in Task 6;
  this task's tests use a fake tree) and `notebooks/requirements-colab.txt` shipped as `requirements.txt` (the same
  file `scripts/build-installer.ps1:59-65` ships today).

- [ ] **Step 1: Write the failing tests** `scripts/tests/test_app_bundle.py`:

```python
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
EXPECTED = [
    "FleetInstaller.psm1",
    "requirements.txt",
    "run.ps1",
    "start.ps1",
    "uninstall.ps1",
    WHEEL,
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
    (tmp_path / "repo" / "notebooks" / "requirements-colab.txt").write_text(
        "httpx==1 --hash=sha256:00\n"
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
```

- [ ] **Step 2: Run, expect FAIL** (file missing):
  `uv run -q --no-project --python 3.11 --with pytest==9.2.0 pytest scripts/tests/test_app_bundle.py -q -p no:cacheprovider`
- [ ] **Step 3: Implement** `scripts/build_app_bundle.py` (stdlib only: the release workflow's build job runs it on
  setup-python 3.11 without installing anything):

```python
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
```

  `sorted(files)` must equal `EXPECTED`'s order (`FleetInstaller.psm1` sorts before lower case: ASCII order).
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Mutation check:** `uv run --no-project scripts/mutate.py scripts/build_app_bundle.py 'info = zipfile.ZipInfo(name, date_time=ENTRY_TIME)' 'info = zipfile.ZipInfo(name)' -- scripts/tests/test_app_bundle.py` (if `mutate.py` needs `--pkg` for scripts, use the scripts-tests invocation `scripts/check.sh:162` shows). Expect CAUGHT.
- [ ] **Step 6: Commit** `feat(release): deterministic worker app bundle builder (ADR 0095)`.

---

### Task 4: The update functions in `FleetInstaller.psm1`

**Files:**
- Modify: `installer/windows/FleetInstaller.psm1` (constants after `:14-22`; refactor `Test-FileHash` `:125-134` onto
  a new `Get-FileSha256`; new functions before `Export-ModuleMember` `:495`; update the header comment `:1-3` to name
  the launcher)
- Create: `scripts/tests/fake_release_server.py`, `scripts/tests/test_installer_update.py`
- Modify: `scripts/tests/test_installer_install.py:56-73` (`test_every_download_is_pinned`: allow the trusted origins
  and the release prefix)

**Interfaces:**
- Consumes: `Test-BrokerUrl` (`:34-37`), `$script:HostPattern` (`:16`), `Test-FileHash` (`:125`); the broker contract
  from Task 2; bundle entries from Task 3.
- Produces (all exported by `*-*`):
  - `Get-FileSha256 -Path` -> lower-case hex string.
  - `Test-ReleaseOrigin -Url -Origins` -> bool.
  - `Test-AnnouncedRelease -Release <obj> [-Prefix]` -> `{Ok, Message, Version, Url, Sha256}`.
  - `Get-WorkerRelease -BrokerUrl -Token [-TimeoutSec 10]` -> `$null` (204) or the parsed object; throws a fixed
    message otherwise.
  - `Save-AnnouncedFile -Url -Sha256 -Path [-Origins] [-MaxBytes] [-TimeoutSec]`.
  - `Expand-AppBundle -Zip -Destination -Version [-MaxBytes]`.
  - `Test-FleetVersionComplete -Root -Version [-Sha256]` -> bool; `Get-CurrentFleetVersion -Root` -> string or `$null`.
  - `Install-FleetVersion -Root -Version -Zip -Sha256 [-InstallVenv <scriptblock(AppDir, VenvDir)>]`.
  - `Switch-FleetVersion -Root -Version`; `Remove-OldFleetVersions -Root -Keep <string[]>`.
  - `Update-FleetVersion -Root -BrokerUrl -Token [-InstallVenv] [-TestOrigin]` -> exactly one
    `{Version, Message}`; never throws except for a bad `-TestOrigin`.
  - `Write-FleetConfig -Pins -Root`; `Read-FleetConfig -Root` -> object with `broker_url`, `results_host`, `model`,
    `python`.
  Task 6's `start.ps1`, `run.ps1` and `install.ps1` call these.

Why .NET `HttpClient` and not `curl.exe` (`:136-143`): each redirect hop must be checked before it is requested
(`AllowAutoRedirect = false`), the token must stay in process (curl would need it on its command line), and the
tests run on Linux pwsh, which has no `curl.exe`. Both 5.1 (`Add-Type -AssemblyName System.Net.Http`) and 7 have it.

- [ ] **Step 1: Write the fake server** `scripts/tests/fake_release_server.py`:

```python
"""A local broker and GitHub stand-in for the launcher's tests (ADR 0095): one HTTP server on 127.0.0.1, routes set
per test (path -> status, headers, body), every request recorded with its headers."""

import http.server
import threading


class FakeServer:
    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, dict[str, str], bytes]] = {}
        self.requests: list[tuple[str, dict[str, str]]] = []
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server.requests.append((self.path, dict(self.headers)))
                status, headers, body = server.routes.get(self.path, (404, {}, b""))
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def paths(self) -> list[str]:
        return [p for p, _ in self.requests]

    def __enter__(self) -> "FakeServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
```

- [ ] **Step 2: Write the failing tests** `scripts/tests/test_installer_update.py`:

```python
"""The launcher's update step (ADR 0095, spec section 4), against a local fake broker and file server, in every
PowerShell found (pwsh 7; on Windows also 5.1)."""

import hashlib
import io
import json
import socket
import zipfile

import pytest
from fake_release_server import FakeServer
from pwsh import SHELLS, run_ps, shell_id

TOKEN = "T" * 21 + "-" + "k" * 20 + "_"  # 43 URL-safe characters, a test value
SCRIPTS = ["FleetInstaller.psm1", "requirements.txt", "run.ps1", "start.ps1", "uninstall.ps1"]
FAKE_VENV = (
    "{ param($app, $venv) $s = Join-Path $venv 'Scripts'; New-Item -ItemType Directory -Force -Path $s | Out-Null; "
    "[IO.File]::WriteAllText((Join-Path $s 'python.exe'), 'fake') }"
)
FAILING_VENV = (
    "{ param($app, $venv) New-Item -ItemType Directory -Force -Path $venv | Out-Null; "
    "throw 'uv pip install failed (exit 1)' }"
)


@pytest.fixture(scope="module", params=SHELLS, ids=shell_id)
def shell(request):
    return request.param


@pytest.fixture
def server():
    with FakeServer() as s:
        yield s


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_bundle(version: str, extra: dict[str, bytes] | None = None, drop: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name in [*SCRIPTS, f"fleet_worker-{version}-py3-none-any.whl"]:
            if name != drop:
                z.writestr(name, f"{name} {version}")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def zip_path(version: str) -> str:
    return f"/releases/download/worker-v{version}/fleet-worker-app-{version}.zip"


def announce(server: FakeServer, version: str, data: bytes, digest: str | None = None) -> None:
    body = {
        "version": version,
        "app_url": server.origin + zip_path(version),
        "app_sha256": digest or sha(data),
    }
    server.routes["/worker-release"] = (
        200,
        {"Content-Type": "application/json"},
        json.dumps(body).encode(),
    )
    server.routes[zip_path(version)] = (200, {}, data)


def installed(root, version: str, digest: str = "0" * 64, current: bool = False) -> None:
    (root / f"app-{version}").mkdir(parents=True)
    (root / f"app-{version}" / "run.ps1").write_text("# run", encoding="ascii")
    (root / f"app-{version}" / "bundle.sha256").write_text(digest, encoding="ascii")
    (root / f"venv-{version}" / "Scripts").mkdir(parents=True)
    (root / f"venv-{version}" / "Scripts" / "python.exe").write_text("fake", encoding="ascii")
    if current:
        (root / "current.txt").write_text(version, encoding="ascii")


def update(shell, root, origin, broker=None, venv=FAKE_VENV):
    script = (
        f"Update-FleetVersion -Root $env:R -BrokerUrl $env:B -Token $env:T -TestOrigin $env:O -InstallVenv {venv} "
        "| ConvertTo-Json -Compress"
    )
    proc = run_ps(shell, script, R=str(root), B=broker or origin, T=TOKEN, O=origin)
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert isinstance(result, dict), (
        result
    )  # exactly one object: no stray output from native commands
    return result, proc


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "FleetWorker"
    (r / "downloads").mkdir(parents=True)
    installed(r, "0.0.11", current=True)
    return r


def current(root) -> str:
    return (root / "current.txt").read_text(encoding="ascii")


def test_update_installs_the_announced_version_and_switches(shell, server, root):
    data = make_bundle("0.0.13")
    announce(server, "0.0.13", data)
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.13" and current(root) == "0.0.13"
    assert (root / "app-0.0.13" / "run.ps1").read_text() == "run.ps1 0.0.13"
    assert (root / "app-0.0.13" / "bundle.sha256").read_text().strip() == sha(data)
    assert not list((root / "downloads").iterdir())  # the zip is deleted after the install


def test_the_token_goes_to_the_broker_only(shell, server, root):
    announce(server, "0.0.13", make_bundle("0.0.13"))
    update(shell, root, server.origin)
    headers = dict(server.requests)
    assert headers["/worker-release"]["Authorization"] == f"Bearer {TOKEN}"
    assert "Authorization" not in headers[zip_path("0.0.13")]


def test_up_to_date_touches_nothing(shell, server, root):
    announce(server, "0.0.11", make_bundle("0.0.11"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and zip_path("0.0.11") not in server.paths()
    assert (root / "app-0.0.11" / "run.ps1").read_text() == "# run"


def test_rollback_to_a_kept_version_downloads_nothing(shell, server, tmp_path):
    r = tmp_path / "FW"
    installed(r, "0.0.11", digest="1" * 64)
    installed(r, "0.0.13", current=True)
    body = {
        "version": "0.0.11",
        "app_url": server.origin + zip_path("0.0.11"),
        "app_sha256": "1" * 64,
    }
    server.routes["/worker-release"] = (200, {}, json.dumps(body).encode())
    result, _ = update(shell, r, server.origin)
    assert result["Version"] == "0.0.11" and current(r) == "0.0.11"
    assert zip_path("0.0.11") not in server.paths()


def test_downgrade_to_a_version_not_kept_installs_it(shell, server, root):
    announce(server, "0.0.10", make_bundle("0.0.10"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.10" and current(root) == "0.0.10"


def test_a_hash_mismatch_keeps_the_installed_version(shell, server, root):
    data = make_bundle("0.0.13")
    announce(server, "0.0.13", data, digest=sha(b"other bytes"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and current(root) == "0.0.11"
    assert sha(data) in result["Message"] and sha(b"other bytes") in result["Message"]
    assert not (root / "app-0.0.13").exists() and not (root / "venv-0.0.13").exists()
    assert not list((root / "downloads").iterdir())  # no .part, no zip


def test_offline_keeps_the_installed_version(shell, server, root):
    with socket.socket() as s:  # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        closed = f"http://127.0.0.1:{s.getsockname()[1]}"
    result, _ = update(shell, root, server.origin, broker=closed)
    assert result["Version"] == "0.0.11" and current(root) == "0.0.11"


@pytest.mark.parametrize("status", [204, 500, 503])
def test_a_5xx_or_204_keeps_the_installed_version(shell, server, root, status):
    server.routes["/worker-release"] = (status, {}, b"")
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and current(root) == "0.0.11"


def test_the_broker_call_follows_no_redirect(shell, server, root):
    server.routes["/worker-release"] = (302, {"Location": server.origin + "/elsewhere"}, b"")
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and "/elsewhere" not in server.paths()


def test_a_redirect_to_another_host_is_refused_before_it_is_requested(shell, server, root):
    data = make_bundle("0.0.13")
    announce(server, "0.0.13", data)
    # localhost is this same server under another host name: a request there would be recorded.
    server.routes[zip_path("0.0.13")] = (
        302,
        {"Location": f"http://localhost:{server.port}/stolen.zip"},
        b"",
    )
    server.routes["/stolen.zip"] = (200, {}, data)
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and "/stolen.zip" not in server.paths()


def test_a_redirect_on_an_allowed_origin_is_followed(shell, server, root):
    data = make_bundle("0.0.13")
    announce(server, "0.0.13", data)
    server.routes[zip_path("0.0.13")] = (
        302,
        {"Location": "/assets/x.zip"},
        b"",
    )  # github.com -> release-assets
    server.routes["/assets/x.zip"] = (200, {}, data)
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.13"


ENTRIES = [
    "../evil.ps1",
    "..\\evil.ps1",
    "/evil.ps1",
    "C:/evil.ps1",
    "sub/run.ps1",
    "run.ps1/../../evil.ps1",
    "notes.txt",
]


@pytest.mark.parametrize("name", ENTRIES)
def test_a_bundle_with_any_other_entry_is_refused(shell, server, root, tmp_path, name):
    announce(server, "0.0.13", make_bundle("0.0.13", extra={name: b"evil"}))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and not (root / "app-0.0.13").exists()
    assert not [p for p in tmp_path.rglob("*evil*")]


def test_a_bundle_missing_a_file_is_refused(shell, server, root):
    announce(server, "0.0.13", make_bundle("0.0.13", drop="run.ps1"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11" and not (root / "app-0.0.13").exists()


def test_a_failed_venv_is_deleted(shell, server, root):
    announce(server, "0.0.13", make_bundle("0.0.13"))
    result, _ = update(shell, root, server.origin, venv=FAILING_VENV)
    assert result["Version"] == "0.0.11" and "uv pip install failed" in result["Message"]
    assert not (root / "app-0.0.13").exists() and not (root / "venv-0.0.13").exists()


def test_a_half_made_version_is_replaced(shell, server, root):
    (root / "app-0.0.13").mkdir()
    (root / "app-0.0.13" / "junk").write_text("left by a crash")  # no bundle.sha256: not complete
    announce(server, "0.0.13", make_bundle("0.0.13"))
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.13" and not (root / "app-0.0.13" / "junk").exists()


def test_only_two_versions_are_kept(shell, server, root):
    installed(root, "0.0.9")
    installed(root, "0.0.10")
    for other in ("app", "models", "venv-notes", "app-0.0.11-old", "venv"):
        (root / other).mkdir()
    announce(server, "0.0.13", make_bundle("0.0.13"))
    update(shell, root, server.origin)
    names = {p.name for p in root.iterdir() if p.is_dir()}
    assert {"app-0.0.11", "venv-0.0.11", "app-0.0.13", "venv-0.0.13"} <= names
    assert not names & {"app-0.0.9", "venv-0.0.9", "app-0.0.10", "venv-0.0.10"}
    assert {"app", "models", "venv-notes", "app-0.0.11-old", "venv"} <= names


@pytest.mark.parametrize("version", ["../../evil", "0.0.13/../x", "v0.0.13", "0.0.13\n"])
def test_a_malformed_announcement_creates_nothing(shell, server, root, tmp_path, version):
    body = {
        "version": version,
        "app_url": server.origin + zip_path("0.0.13"),
        "app_sha256": "a" * 64,
    }
    server.routes["/worker-release"] = (200, {}, json.dumps(body).encode())
    result, _ = update(shell, root, server.origin)
    assert result["Version"] == "0.0.11"
    assert sorted(p.name for p in root.iterdir()) == [
        "app-0.0.11",
        "current.txt",
        "downloads",
        "venv-0.0.11",
    ]
    assert not [p for p in tmp_path.rglob("*evil*")]


def test_the_token_is_never_in_the_output(shell, server, root):
    # A hostile or broken broker echoes the token in its body, a header and the announced version.
    server.routes["/worker-release"] = (500, {"X-Echo": TOKEN}, TOKEN.encode())
    _, first = update(shell, root, server.origin)
    body = {"version": TOKEN, "app_url": TOKEN, "app_sha256": TOKEN}
    server.routes["/worker-release"] = (200, {}, json.dumps(body).encode())
    _, second = update(shell, root, server.origin)
    for proc in (first, second):
        assert TOKEN not in proc.stdout and TOKEN not in proc.stderr


def test_a_download_over_the_size_cap_is_deleted(shell, server, tmp_path):
    server.routes["/big"] = (200, {}, b"x" * 100)
    target = tmp_path / "big.zip"
    proc = run_ps(
        shell,
        "Save-AnnouncedFile -Url ($env:O + '/big') -Sha256 ('a' * 64) -Path $env:P -Origins @($env:O) -MaxBytes 10",
        O=server.origin,
        P=str(target),
    )
    assert proc.returncode != 0 and "larger than" in proc.stderr
    assert not target.exists() and not (tmp_path / "big.zip.part").exists()


ORIGINS = {
    "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/x": True,
    "https://release-assets.githubusercontent.com/github-production-release-asset/1/2": True,
    "https://objects.githubusercontent.com/x": True,
    "https://GITHUB.com/x": True,
    "http://github.com/x": False,
    "https://github.com.evil.example/x": False,
    "https://evilgithub.com/x": False,
    "https://github.com:8443/x": False,
    "https://user@github.com/x": False,
    "https://github.com@evil.example/x": False,
    "": False,
    "not a url": False,
}


def test_release_origins(shell):
    script = (
        "$o = @('https://github.com', 'https://release-assets.githubusercontent.com', "
        "'https://objects.githubusercontent.com'); "
        "$u = $env:U | ConvertFrom-Json; @($u | ForEach-Object { Test-ReleaseOrigin -Url $_ -Origins $o }) | "
        "ConvertTo-Json -Compress"
    )
    proc = run_ps(shell, script, U=json.dumps(list(ORIGINS)))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == list(ORIGINS.values())


def test_the_default_origins_are_githubs_release_hosts(shell):
    # The launcher calls Update-FleetVersion without -TestOrigin: these are what it trusts.
    proc = run_ps(
        shell,
        "& (Get-Module FleetInstaller) { $script:ReleaseOrigins + $script:ReleasePrefix } | "
        "ConvertTo-Json -Compress",
    )
    assert json.loads(proc.stdout) == [
        "https://github.com",
        "https://release-assets.githubusercontent.com",
        "https://objects.githubusercontent.com",
        "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/",
    ]


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "http://localhost:80", "http://127.0.0.1"]
)
def test_test_origin_is_loopback_only(shell, tmp_path, origin):
    proc = run_ps(
        shell,
        "Update-FleetVersion -Root $env:R -BrokerUrl $env:O -Token x -TestOrigin $env:O",
        R=str(tmp_path),
        O=origin,
    )
    assert proc.returncode != 0 and "TestOrigin" in proc.stderr


def test_config_holds_the_four_values_and_never_the_token(shell, tmp_path):
    pins = {
        "version": "0.0.13",
        "broker_url": "https://fleet-broker-abc.a.run.app",
        "results_host": "b.s3.amazonaws.com",
        "model": "qwen3-vl:8b-instruct",
        "python": "3.12",
        "token": TOKEN,
        "app": {"file": "x", "sha256": "y"},
    }
    proc = run_ps(
        shell,
        "Write-FleetConfig -Pins ($env:P | ConvertFrom-Json) -Root $env:R; "
        "Read-FleetConfig -Root $env:R | ConvertTo-Json -Compress",
        P=json.dumps(pins),
        R=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8")) == {
        k: pins[k] for k in ("broker_url", "results_host", "model", "python")
    }
```

  Note for `test_the_default_origins_are_githubs_release_hosts`: `& (Get-Module FleetInstaller) { ... }` runs the block
  in the module's scope, so it reads `$script:` variables without exporting them.

- [ ] **Step 3: Run, expect FAIL** (`Update-FleetVersion` not recognized):
  `uv run -q --no-project --python 3.11 --with pytest==9.2.0 pytest scripts/tests/test_installer_update.py -q -p no:cacheprovider`
  (needs `pwsh` on PATH; on Windows the 5.1 case runs too).

- [ ] **Step 4: Implement** in `FleetInstaller.psm1`. Constants, after `:22`:

```powershell
# Worker updates (ADR 0095): where an announced app bundle may come from. github.com redirects release downloads to
# release-assets.githubusercontent.com (seen 2026-12-08); objects.githubusercontent.com is the older host.
$script:ReleaseOrigins = @('https://github.com', 'https://release-assets.githubusercontent.com', 'https://objects.githubusercontent.com')
$script:ReleasePrefix = 'https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/'
$script:VersionPattern = '^(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\z'
$script:MaxBundleBytes = 64MB
$script:BundleScripts = @('FleetInstaller.psm1', 'requirements.txt', 'run.ps1', 'start.ps1', 'uninstall.ps1')
```

Refactor `Test-FileHash` onto:

```powershell
function Get-FileSha256 {
    param([Parameter(Mandatory)][string]$Path)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($Path)
    try { $bytes = $sha.ComputeHash($stream) } finally { $stream.Dispose(); $sha.Dispose() }
    return (-join ($bytes | ForEach-Object { $_.ToString('x2') }))
}
```

(`Test-FileHash` keeps its signature and checks: `return ((Get-FileSha256 -Path $Path) -ceq $Sha256)` after its two
guards.)

New functions, before `Export-ModuleMember`:

```powershell
function Get-FleetHttpClient {
    # No automatic redirects: Save-AnnouncedFile checks every hop, and the broker's token is never sent on.
    param([int]$TimeoutSec = 10)
    Add-Type -AssemblyName System.Net.Http
    $handler = New-Object System.Net.Http.HttpClientHandler
    $handler.AllowAutoRedirect = $false
    $handler.UseCookies = $false
    $client = New-Object System.Net.Http.HttpClient($handler)
    $client.Timeout = [TimeSpan]::FromSeconds($TimeoutSec)
    return $client
}

function Test-ReleaseOrigin {
    # True when $Url is on one of $Origins: scheme, host and port exactly, with no user name or password in it.
    param([AllowEmptyString()][string]$Url, [Parameter(Mandatory)][string[]]$Origins)
    $uri = $null
    if (-not [Uri]::TryCreate($Url, [UriKind]::Absolute, [ref]$uri)) { return $false }
    if ($uri.UserInfo) { return $false }
    $origin = ($uri.Scheme + '://' + $uri.Authority).ToLowerInvariant()
    return ($Origins -ccontains $origin)
}

function Test-AnnouncedRelease {
    <# The broker's answer, checked before anything is downloaded or named after it: a version that is safe in a
       folder name, exactly that version's bundle URL on this repository's releases, and a SHA-256. The message is
       fixed text: nothing from the answer is echoed. #>
    param([AllowNull()][object]$Release, [string]$Prefix = $script:ReleasePrefix)
    $bad = [pscustomobject]@{ Ok = $false; Message = 'the broker announced a malformed release'; Version = $null; Url = $null; Sha256 = $null }
    if ($null -eq $Release) { return $bad }
    $v = $Release.version
    $u = $Release.app_url
    $s = $Release.app_sha256
    if (-not ($v -is [string]) -or $v -cnotmatch $script:VersionPattern) { return $bad }
    if (-not ($u -is [string]) -or $u -cne ($Prefix + "worker-v$v/fleet-worker-app-$v.zip")) { return $bad }
    if (-not ($s -is [string]) -or $s -cnotmatch '^[0-9a-f]{64}\z') { return $bad }
    return [pscustomobject]@{ Ok = $true; Message = "release $v"; Version = $v; Url = $u; Sha256 = $s }
}

function Get-WorkerRelease {
    <# GET <broker>/worker-release with the worker token (ADR 0095): $null for 204 (nothing announced), the parsed
       answer for 200, a throw with a fixed message for anything else. The token is in this one request's header,
       in this process: never a command line, a log line or a redirect (a 3xx is an error). #>
    param([Parameter(Mandatory)][string]$BrokerUrl, [Parameter(Mandatory)][string]$Token, [int]$TimeoutSec = 10)
    $client = Get-FleetHttpClient -TimeoutSec $TimeoutSec
    try {
        $request = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Get, ($BrokerUrl + '/worker-release'))
        $request.Headers.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue('Bearer', $Token)
        try { $response = $client.SendAsync($request).GetAwaiter().GetResult() }
        catch { throw 'the broker could not be reached' }
        $code = [int]$response.StatusCode
        if ($code -eq 204) { return $null }
        if ($code -ne 200) { throw "the broker answered $code" }
        $text = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
        if ($text.Length -gt 4096) { throw 'the broker answer is too long' }
        try { return ($text | ConvertFrom-Json) } catch { throw 'the broker answer is not JSON' }
    } finally { $client.Dispose() }
}

function Save-AnnouncedFile {
    <# Downloads $Url to $Path through at most 5 redirects, each hop checked against $Origins before it is
       requested, at most $MaxBytes, and keeps the file only if its SHA-256 is $Sha256. The bytes go to $Path.part;
       on any failure the .part is deleted and nothing is at $Path. #>
    param(
        [Parameter(Mandatory)][string]$Url,
        [Parameter(Mandatory)][string]$Sha256,
        [Parameter(Mandatory)][string]$Path,
        [string[]]$Origins = $script:ReleaseOrigins,
        [long]$MaxBytes = $script:MaxBundleBytes,
        [int]$TimeoutSec = 300
    )
    if ($Sha256 -cnotmatch '^[0-9a-f]{64}\z') { throw "Not a lower-case SHA-256: $Sha256" }
    $part = "$Path.part"
    Remove-Item -LiteralPath $part, $Path -Force -ErrorAction SilentlyContinue
    $client = Get-FleetHttpClient -TimeoutSec $TimeoutSec
    try {
        $next = $Url
        $hops = 0
        while ($true) {
            if (-not (Test-ReleaseOrigin -Url $next -Origins $Origins)) { throw 'refused a download from a host that is not a GitHub release host' }
            if ($hops -gt 5) { throw 'too many redirects' }
            $response = $client.GetAsync($next, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
            $code = [int]$response.StatusCode
            if ($code -ge 300 -and $code -lt 400) {
                $location = $response.Headers.Location
                $response.Dispose()
                if ($null -eq $location) { throw "a redirect ($code) without a Location" }
                $next = [System.Uri]::new([System.Uri]$next, $location).AbsoluteUri
                $hops += 1
                continue
            }
            if ($code -ne 200) { $response.Dispose(); throw "the download answered $code" }
            $in = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
            $out = [System.IO.File]::Create($part)
            try {
                $buffer = New-Object byte[] 81920
                $total = 0L
                while (($n = $in.Read($buffer, 0, $buffer.Length)) -gt 0) {
                    $total += $n
                    if ($total -gt $MaxBytes) { throw "the download is larger than $MaxBytes bytes" }
                    $out.Write($buffer, 0, $n)
                }
            } finally { $out.Dispose(); $in.Dispose(); $response.Dispose() }
            break
        }
        $got = Get-FileSha256 -Path $part
        if ($got -cne $Sha256) { throw "the download's SHA-256 is $got, the broker announced $Sha256; it was deleted" }
        Move-Item -LiteralPath $part -Destination $Path -Force
    } catch {
        Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
        throw
    } finally { $client.Dispose() }
}

function Expand-AppBundle {
    <# Unpacks a hash-checked app bundle into $Destination: exactly the bundle's files (the scripts, requirements.txt
       and this version's wheel), flat, each at most $MaxBytes. Any other entry (a folder, a .. or a drive in a name,
       an unknown file, a repeat) refuses the whole bundle before one byte is written. #>
    param([Parameter(Mandatory)][string]$Zip, [Parameter(Mandatory)][string]$Destination,
          [Parameter(Mandatory)][string]$Version, [long]$MaxBytes = $script:MaxBundleBytes)
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $expected = @($script:BundleScripts) + @("fleet_worker-$Version-py3-none-any.whl")
    $archive = [System.IO.Compression.ZipFile]::OpenRead($Zip)
    try {
        $names = @($archive.Entries | ForEach-Object { $_.FullName })
        foreach ($e in $archive.Entries) {
            if ($expected -cnotcontains $e.FullName) { throw 'the bundle holds an entry it should not' }
            if ($e.Length -gt $MaxBytes) { throw 'a bundle entry is too large' }
        }
        if ($names.Count -ne $expected.Count) { throw 'the bundle lacks a file or holds one twice' }
        foreach ($n in $expected) { if ($names -cnotcontains $n) { throw "the bundle lacks $n" } }
        New-Item -ItemType Directory -Force -Path $Destination | Out-Null
        foreach ($e in $archive.Entries) {
            [System.IO.Compression.ZipFileExtensions]::ExtractToFile($e, (Join-Path $Destination $e.FullName), $false)
        }
    } finally { $archive.Dispose() }
}

function Test-FleetVersionComplete {
    # app-<v>\bundle.sha256 (written last) and venv-<v>'s python, and the bundle hash if one is given.
    param([Parameter(Mandatory)][string]$Root, [AllowEmptyString()][string]$Version, [string]$Sha256 = '')
    if ($Version -cnotmatch $script:VersionPattern) { return $false }
    $mark = Join-Path (Join-Path $Root "app-$Version") 'bundle.sha256'
    $python = Join-Path (Join-Path (Join-Path $Root "venv-$Version") 'Scripts') 'python.exe'
    if (-not (Test-Path -LiteralPath $mark -PathType Leaf)) { return $false }
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { return $false }
    if ($Sha256 -and ([System.IO.File]::ReadAllText($mark).Trim() -cne $Sha256)) { return $false }
    return $true
}

function Get-CurrentFleetVersion {
    # current.txt's version when that version is complete; $null otherwise (install.cmd puts one back).
    param([Parameter(Mandatory)][string]$Root)
    $file = Join-Path $Root 'current.txt'
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { return $null }
    $v = [System.IO.File]::ReadAllText($file).Trim()
    if (-not (Test-FleetVersionComplete -Root $Root -Version $v)) { return $null }
    return $v
}

$script:NewFleetVenv = {
    # The default venv step: install.ps1's (uv, the installer's Python, hash-checked requirements, the bundle's
    # wheel), into a new folder, so the running version's venv is never touched.
    param([string]$AppDir, [string]$VenvDir)
    $root = Split-Path -Parent $AppDir
    $config = Read-FleetConfig -Root $root
    $uv = (Get-ChildItem -LiteralPath (Join-Path $root 'uv') -Recurse -Filter 'uv.exe' | Select-Object -First 1).FullName
    if (-not $uv) { throw 'uv is missing; run install.cmd again' }
    $env:UV_NO_CONFIG = '1'
    $env:UV_PYTHON_DOWNLOADS = 'never'  # the installer's Python, never a new download
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $root 'python'
    $env:UV_CACHE_DIR = Join-Path (Join-Path $root 'downloads') 'uv-cache'
    & $uv venv --python $config.python $VenvDir | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "making the venv failed (exit $LASTEXITCODE)" }
    $python = Join-Path (Join-Path $VenvDir 'Scripts') 'python.exe'
    & $uv pip install --python $python --require-hashes --only-binary ':all:' -r (Join-Path $AppDir 'requirements.txt') | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "installing the requirements failed (exit $LASTEXITCODE)" }
    $wheel = @(Get-ChildItem -LiteralPath $AppDir -Filter 'fleet_worker-*-py3-none-any.whl')[0].FullName
    & $uv pip install --python $python --no-deps --only-binary ':all:' $wheel | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "installing the worker failed (exit $LASTEXITCODE)" }
}

function Install-FleetVersion {
    <# Makes app-<Version> and venv-<Version> under $Root from a bundle zip whose SHA-256 was already checked, and
       marks them complete last (app-<Version>\bundle.sha256). Any failure deletes both. Callers never pass the
       running version: its folders are deleted first. #>
    param([Parameter(Mandatory)][string]$Root, [Parameter(Mandatory)][string]$Version,
          [Parameter(Mandatory)][string]$Zip, [Parameter(Mandatory)][string]$Sha256,
          [scriptblock]$InstallVenv = $script:NewFleetVenv)
    if ($Version -cnotmatch $script:VersionPattern) { throw "Not a version: $Version" }
    $app = Join-Path $Root "app-$Version"
    $venv = Join-Path $Root "venv-$Version"
    Remove-Item -LiteralPath $app, $venv -Recurse -Force -ErrorAction SilentlyContinue
    try {
        Expand-AppBundle -Zip $Zip -Destination $app -Version $Version
        & $InstallVenv $app $venv | Out-Host
        if (-not (Test-Path -LiteralPath (Join-Path (Join-Path $venv 'Scripts') 'python.exe') -PathType Leaf)) { throw 'the new venv has no python' }
        [System.IO.File]::WriteAllText((Join-Path $app 'bundle.sha256'), $Sha256)
    } catch {
        Remove-Item -LiteralPath $app, $venv -Recurse -Force -ErrorAction SilentlyContinue
        throw
    }
}

function Switch-FleetVersion {
    param([Parameter(Mandatory)][string]$Root, [Parameter(Mandatory)][string]$Version)
    if (-not (Test-FleetVersionComplete -Root $Root -Version $Version)) { throw "app-$Version is not complete" }
    $tmp = Join-Path $Root 'current.txt.tmp'
    [System.IO.File]::WriteAllText($tmp, $Version)
    Move-Item -LiteralPath $tmp -Destination (Join-Path $Root 'current.txt') -Force
}

function Remove-OldFleetVersions {
    <# Deletes app-<v> and venv-<v> for every version not in $Keep. Only names that are exactly app- or venv- plus a
       version: the launcher's app folder, the model, Ollama and the logs are never touched. #>
    param([Parameter(Mandatory)][string]$Root, [Parameter(Mandatory)][string[]]$Keep)
    foreach ($d in @(Get-ChildItem -LiteralPath $Root -Directory)) {
        if ($d.Name -cnotmatch '^(app|venv)-(.+)\z') { continue }
        $v = $Matches[2]  # read before the next -cmatch overwrites $Matches
        if ($v -cmatch $script:VersionPattern -and $Keep -cnotcontains $v) {
            Remove-Item -LiteralPath $d.FullName -Recurse -Force
        }
    }
}

function Update-FleetVersion {
    <# The launcher's update step (ADR 0095, spec section 4). Asks the broker which release to run and installs it
       when it differs from current.txt; downgrades too (the rollback). Any failure keeps current.txt. Never throws
       (except for a bad -TestOrigin): returns one {Version; Message}, Version $null when none is installed.
       -TestOrigin, tests only, an http://127.0.0.1:<port> origin: replaces GitHub's hosts and the release prefix. #>
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$BrokerUrl,
        [Parameter(Mandatory)][string]$Token,
        [scriptblock]$InstallVenv = $script:NewFleetVenv,
        [string]$TestOrigin = ''
    )
    $origins = $script:ReleaseOrigins
    $prefix = $script:ReleasePrefix
    if ($TestOrigin) {
        if ($TestOrigin -cnotmatch '^http://127\.0\.0\.1:[0-9]{1,5}\z') { throw '-TestOrigin must be http://127.0.0.1:<port>' }
        $origins = @($TestOrigin)
        $prefix = $TestOrigin + '/releases/download/'
    }
    $current = Get-CurrentFleetVersion -Root $Root
    $shown = $current
    if (-not $shown) { $shown = 'nothing' }
    try { $answer = Get-WorkerRelease -BrokerUrl $BrokerUrl -Token $Token }
    catch { return [pscustomobject]@{ Version = $current; Message = "Could not check for updates ($($_.Exception.Message)); starting $shown." } }
    if ($null -eq $answer) { return [pscustomobject]@{ Version = $current; Message = "No update announced; starting $shown." } }
    $release = Test-AnnouncedRelease -Release $answer -Prefix $prefix
    if (-not $release.Ok) { return [pscustomobject]@{ Version = $current; Message = "Update skipped ($($release.Message)); starting $shown." } }
    $v = $release.Version
    if ($v -ceq $current) { return [pscustomobject]@{ Version = $current; Message = "Up to date ($v)." } }
    try {
        if (-not (Test-FleetVersionComplete -Root $Root -Version $v -Sha256 $release.Sha256)) {
            $drive = New-Object System.IO.DriveInfo ([System.IO.Path]::GetPathRoot($Root))
            if ($drive.AvailableFreeSpace -lt 2GB) { throw 'less than 2 GB free' }
            $downloads = Join-Path $Root 'downloads'
            New-Item -ItemType Directory -Force -Path $downloads | Out-Null
            $zip = Join-Path $downloads "fleet-worker-app-$v.zip"
            Save-AnnouncedFile -Url $release.Url -Sha256 $release.Sha256 -Path $zip -Origins $origins
            try { Install-FleetVersion -Root $Root -Version $v -Zip $zip -Sha256 $release.Sha256 -InstallVenv $InstallVenv }
            finally { Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue }
        }
        Switch-FleetVersion -Root $Root -Version $v
    } catch {
        return [pscustomobject]@{ Version = $current; Message = "Update to $v failed ($($_.Exception.Message)); starting $shown." }
    }
    $keep = @($v)
    if ($current) { $keep += $current }
    try { Remove-OldFleetVersions -Root $Root -Keep $keep } catch { }  # tidying only: never stops a start
    return [pscustomobject]@{ Version = $v; Message = "Updated from $shown to $v." }
}

function Write-FleetConfig {
    <# config.json (ADR 0095): this machine's broker and results host, and the installer's model and Python pins.
       Never the token (token.dpapi) and nothing else. #>
    param([Parameter(Mandatory)][object]$Pins, [Parameter(Mandatory)][string]$Root)
    $config = [ordered]@{
        broker_url = [string]$Pins.broker_url; results_host = [string]$Pins.results_host
        model = [string]$Pins.model; python = [string]$Pins.python
    }
    [System.IO.File]::WriteAllText((Join-Path $Root 'config.json'), ($config | ConvertTo-Json), (New-Object System.Text.UTF8Encoding $false))
}

function Read-FleetConfig {
    param([Parameter(Mandatory)][string]$Root)
    $config = [System.IO.File]::ReadAllText((Join-Path $Root 'config.json')) | ConvertFrom-Json
    if (-not (Test-BrokerUrl $config.broker_url)) { throw 'config.json has no valid broker_url; run install.cmd again' }
    if ([string]$config.results_host -cnotmatch $script:HostPattern) { throw 'config.json has no valid results_host; run install.cmd again' }
    return $config
}
```

  If 5.1 rejects `[System.Uri]::new` or the `while (($n = ...) -gt 0)` form, use `New-Object System.Uri(...)` and a
  `do { } while` loop; the 5.1 case of the tests is the judge.

  In `scripts/tests/test_installer_install.py:56-73` allow, besides `pinned` and `loopback`, exactly the set
  `TRUSTED = {"https://github.com", "https://release-assets.githubusercontent.com",
  "https://objects.githubusercontent.com", "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/"}`, and only
  in `FleetInstaller.psm1` (`urls - loopback - pinned - (TRUSTED if path.name == "FleetInstaller.psm1" else set())`).

- [ ] **Step 5: Run, expect PASS** in every shell found:
  `uv run -q --no-project --python 3.11 --with pytest==9.2.0 pytest scripts/tests/test_installer_update.py scripts/tests/test_installer_checks.py scripts/tests/test_installer_install.py -q -p no:cacheprovider`
- [ ] **Step 6: Mutation checks** (`scripts/mutate.py` on `installer/windows/FleetInstaller.psm1`, tests
  `scripts/tests/test_installer_update.py`), all CAUGHT:
  - `if (-not (Test-ReleaseOrigin -Url $next -Origins $Origins))` -> `if ($false)`
  - `if ($expected -cnotcontains $e.FullName)` -> `if ($false)`
  - `if ($v -ceq $current) {` -> `if ($false) {`
- [ ] **Step 7: Commit** `feat(installer): update functions for a broker-announced worker release (ADR 0095)`.

---

### Task 5: The notebook installs the announced release and offers `auto`

**Files:**
- Modify: `notebooks/fleet-worker.ipynb` (cell 0 markdown; cell 1 config; cell 3 install; last cell, secrets and
  start), `scripts/tests/test_notebook.py` (`:42-53`, `:160-165`, `:216-225`, new tests), `docs/runbook.md:371-385`
  ("A Colab run, start to finish")

**Interfaces:**
- Consumes: the broker contract (Task 2), the bundle entries (Task 3), `FLEET_RUNNER=auto` (Task 1).
- Produces: notebook functions `announced_release(broker_url, token, opener=None) -> dict`,
  `fetch_bundle(release, dest, urlopen=urllib.request.urlopen) -> (Path, Path)`, `install_worker(requirements: Path,
  wheel_line: str) -> None`, class `NoRedirect`, constants `RELEASE_PREFIX`, `VERSION_RE`, all defined in the install
  cell (cell 3). Notebook cells stay output-free (`test_notebook.py:35-40`; nbstripout).

Edit the notebook as JSON with the NotebookEdit tool (or Edit on the `.ipynb`), never through a shell script.

- [ ] **Step 1: Write the failing tests** in `scripts/tests/test_notebook.py`. Replace `test_config_cell_has_the_four_
  placeholders_to_fill` (`:50-53`) and `test_the_runner_is_a_choice_and_smoke_stays_the_default` (`:216-225`); narrow
  the hex rule (`:42-47`); add the rest:

```python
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
            and ast.unparse(n.targets[0]) in {"RELEASE_PREFIX", "VERSION_RE"}
        )
    ]
    ns = {}
    exec("import hashlib, io, json, pathlib, re, urllib.error, urllib.request, zipfile", ns)
    exec(compile(ast.Module(body=keep, type_ignores=[]), "install-cell", "exec"), ns)
    return ns


class Answer:
    def __init__(self, status, body=b""):
        self.status, self.body = status, body

    def read(self, n=-1):
        return self.body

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


def test_fetch_bundle_extracts_only_the_two_files(tmp_path):
    h = helpers()
    data = bundle_bytes({"../evil.txt": "x", "run.ps1": "x"})
    release = {"version": V, "app_url": URL, "app_sha256": hashlib.sha256(data).hexdigest()}
    req, wheel = h["fetch_bundle"](
        release, tmp_path / "b", urlopen=lambda url, timeout: Answer(200, data)
    )
    assert sorted(p.name for p in (tmp_path / "b").iterdir()) == sorted([req.name, wheel.name])
    assert wheel.name == f"fleet_worker-{V}-py3-none-any.whl" and not list(tmp_path.rglob("evil*"))
```

  (Add `hashlib`, `io`, `urllib.error`, `urllib.request`, `zipfile` to the test's imports.) Update
  `test_wheel_install_requires_hashes_and_resolves_no_dependencies_by_itself` (`:160-164`) to look in the cell defining
  `def install_worker` and keep its assertions (`--require-hashes` twice, `--no-deps`, `WHEEL_SHA256`,
  `requirements-colab.txt`). Keep `test_secrets_are_read_in_the_last_cell_only_and_never_enter_os_environ` unchanged.

- [ ] **Step 2: Run, expect FAIL:**
  `uv run -q --no-project --python 3.11 --with pytest==9.2.0 pytest scripts/tests/test_notebook.py -q -p no:cacheprovider`

- [ ] **Step 3: Implement.**

  Cell 0 (markdown), first line after the title: `**Open the current version:** [fleet-worker.ipynb on Colab](https://colab.research.google.com/github/Sour-Dev-Home/gpu-fleet/blob/main/notebooks/fleet-worker.ipynb). A copy you saved earlier keeps its old code; start from this link each time, or compare yours with it.`
  Rewrite "Before the first run" step 3 to "Nothing to download by hand: the last cell installs the release the broker
  announces (ADR 0095), checked against the SHA-256 the broker gives. To pin a wheel instead, paste the four `WHEEL_*`
  and `REQUIREMENTS_*` values (step: `gh attestation verify`, then `sha256sum`, as before)." Step 4: "Set
  `RESULTS_HOST` in the config cell. `RUNNER` is `auto` (every job kind the worker can set up; the broker still
  decides what this token may receive)". Update the "secrets reach only the worker" bullet: "...the token and broker
  URL go into the worker's process and the one request that asks the broker for the release (a redirect is refused,
  so the token goes nowhere else), in the last cell, and never into `os.environ`."

  Cell 1 (config): replace the wheel, requirements and Ollama blocks and `RUNNER`:

```python
# The worker: "announced" installs the release the broker announces (ADR 0095): this repository's app bundle,
# only if its SHA-256 matches the broker's. To pin a wheel instead, paste all four values below (from a wheel
# that passed `gh attestation verify`, hashed with sha256sum); they win over the announcement.
WHEEL = "announced"
WHEEL_URL = ""
WHEEL_SHA256 = ""
REQUIREMENTS_URL = ""
REQUIREMENTS_SHA256 = ""

# Ollama: the installer's version (installer/windows/pins.json) and the SHA-256 GitHub lists for that release's
# ollama-linux-amd64.tar.zst. Change both together.
OLLAMA_VERSION = "v0.40.19"
OLLAMA_SHA256 = "8eb99f9dd91c82f4c51a2c891415bfbdf07bd43f627d82514c47dfd613d2070f"

# What this worker does: "auto" (every job kind it can set up: pass1 and render), or one of "smoke" (a tiny check
# of the model server), "pass1", "render", "smoke,render", "pass1,render".
RUNNER = "auto"
```

  The `unfilled` check below it stays (only `RESULTS_HOST` is a `<placeholder>` now).

  Cell 3 (install): keep the existing comment block; replace the body with:

```python
RELEASE_PREFIX = "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/"
VERSION_RE = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The broker's answer must come from the broker: urllib would send the token on to a redirect's target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, "the broker redirected; refused", headers, fp
        )


def announced_release(broker_url, token, opener=None):
    """GET /worker-release with the worker token. The answer, checked: this repository's bundle for that version."""
    opener = opener or urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(
        broker_url.rstrip("/") + "/worker-release", headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with opener.open(req, timeout=10) as r:
            if r.status == 204:
                raise SystemExit(
                    "The broker announces no worker release: paste WHEEL_URL, WHEEL_SHA256, REQUIREMENTS_URL "
                    "and REQUIREMENTS_SHA256 in the config cell."
                )
            data = json.loads(r.read(4096))
    except urllib.error.URLError as e:
        raise SystemExit(
            f"Could not ask the broker for the worker release ({type(e).__name__})."
        ) from None
    v = data.get("version") if isinstance(data, dict) else None
    ok = (
        isinstance(v, str)
        and VERSION_RE.fullmatch(v)
        and data.get("app_url") == f"{RELEASE_PREFIX}worker-v{v}/fleet-worker-app-{v}.zip"
        and isinstance(data.get("app_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", data["app_sha256"])
    )
    if not ok:
        raise SystemExit("The broker's worker release is malformed; nothing was installed.")
    return data


def fetch_bundle(release, dest, urlopen=urllib.request.urlopen):
    """Downloads the announced bundle, checks its SHA-256 before opening it, and writes only the requirements
    and this version's wheel. Returns (requirements path, wheel path)."""
    limit = 64 * 1024 * 1024
    data = urlopen(release["app_url"], timeout=300).read(limit + 1)
    got = hashlib.sha256(data).hexdigest()
    if len(data) > limit or got != release["app_sha256"]:
        raise SystemExit(
            f"The app bundle's SHA-256 is {got}, the broker announced {release['app_sha256']}; nothing was installed."
        )
    wheel = f"fleet_worker-{release['version']}-py3-none-any.whl"
    dest = pathlib.Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:  # exact names: nothing else in the zip is read
        (dest / "requirements-colab.txt").write_bytes(z.read("requirements.txt"))
        (dest / wheel).write_bytes(z.read(wheel))
    return dest / "requirements-colab.txt", dest / wheel


def install_worker(requirements, wheel_line):
    """A clean venv, the hash-pinned requirements, then the wheel with --no-deps from a one-line requirements file
    that carries its hash, so pip itself refuses other bytes."""
    shutil.rmtree("/content/fleet-venv", ignore_errors=True)
    subprocess.run(
        ["python3", "-m", "venv", "--without-pip", "/content/fleet-venv"], check=True, env=clean_env
    )
    pip = [
        "python3",
        "-m",
        "pip",
        "--python",
        "/content/fleet-venv/bin/python",
        "install",
        "-q",
        "--require-hashes",
        "--only-binary=:all:",
    ]
    subprocess.run([*pip, "-r", str(requirements)], check=True, env=clean_env)
    wheel_req = pathlib.Path("/content/wheel-requirements.txt")
    wheel_req.write_text(wheel_line + "\n")
    subprocess.run([*pip, "--no-deps", "-r", str(wheel_req)], check=True, env=clean_env)


PASTED = [WHEEL_URL, WHEEL_SHA256, REQUIREMENTS_URL, REQUIREMENTS_SHA256]
if any(PASTED) and not all(PASTED):
    raise SystemExit(
        "Paste all four of WHEEL_URL, WHEEL_SHA256, REQUIREMENTS_URL and REQUIREMENTS_SHA256, or none."
    )
if all(PASTED):
    lock = pathlib.Path("/content/requirements-colab.txt")
    urllib.request.urlretrieve(REQUIREMENTS_URL, lock)
    if hashlib.sha256(lock.read_bytes()).hexdigest() != REQUIREMENTS_SHA256.lower():
        raise SystemExit("requirements-colab.txt hash mismatch; nothing was installed.")
    install_worker(lock, f"fleet-worker @ {WHEEL_URL} --hash=sha256:{WHEEL_SHA256.lower()}")
    print("worker installed (pasted wheel)")
elif WHEEL == "announced":
    print("the last cell installs the release the broker announces")
else:
    raise SystemExit('WHEEL must be "announced", or paste the four wheel values.')
```

  Make sure the cell (or an earlier one) imports `io`, `json`, `re`, `urllib.error`, `zipfile` besides what it has.

  Last cell: after the secrets loop and before `RUNNER_CHOICES`:

```python
if WHEEL == "announced" and not all(PASTED):
    release = announced_release(worker_env["FLEET_BROKER_URL"], worker_env["FLEET_WORKER_TOKEN"])
    requirements, wheel = fetch_bundle(release, "/content/fleet-bundle")
    wheel_hash = hashlib.sha256(wheel.read_bytes()).hexdigest()
    install_worker(requirements, f"fleet-worker @ {wheel.as_uri()} --hash=sha256:{wheel_hash}")
    print(f"worker {release['version']} installed (announced)")
```

  Then `RUNNER_CHOICES = ("auto", "smoke", "pass1", "render", "smoke,render", "pass1,render")` and
  `names = ["pass1", "render"] if RUNNER == "auto" else RUNNER.split(",")`; the rest (pull model, render packages,
  `FLEET_RUNNER=RUNNER`) follows unchanged.

  Runbook `docs/runbook.md:375-383`: step 1 becomes "Open the current notebook:
  `https://colab.research.google.com/github/Sour-Dev-Home/gpu-fleet/blob/main/notebooks/fleet-worker.ipynb` (a copy
  saved earlier keeps its old code: the maintainer's had drifted to worker 0.0.5). Save it to your Drive as a private
  copy only to keep `RESULTS_HOST`." Drop the `WHEEL_SHA256` instruction (move it under "To pin a wheel instead").
  Step 5: "Set `RESULTS_HOST`, run the cells in order; the last cell prints `worker <version> installed (announced)`."

- [ ] **Step 4: Run, expect PASS.** Also `pre-commit run nbstripout --files notebooks/fleet-worker.ipynb` (or the
  hook `test_notebook.py:173-177` names) so no outputs or execution counts slip in.
- [ ] **Step 5: Mutation check:** `scripts/mutate.py notebooks/fleet-worker.ipynb` cannot run on JSON safely; instead
  mutate by hand once (change `got != release[\"app_sha256\"]` to `False and got != ...` in the JSON, run
  `test_fetch_bundle_checks_the_hash_before_opening_the_zip`, see it FAIL, `git checkout -- notebooks/fleet-worker.ipynb`).
  Record the result.
- [ ] **Step 6: Commit** `feat(notebook): install the announced worker release, RUNNER=auto, link to the current notebook (ADR 0095)`.

---

### Task 6: The stable launcher: `start.ps1` small, `run.ps1` the session, the installer side by side

**Files:**
- Create: `installer/windows/run.ps1` (from `start.ps1@183`)
- Modify: `installer/windows/start.ps1` (rewritten), `installer/windows/install.ps1:93-103,129-134` (venv and app
  steps), `installer/windows/pins.json:5` (`wheel` -> `app`), `installer/windows/FleetInstaller.psm1:169-187`
  (`Test-ReleasePins`), `scripts/build-installer.ps1:1-15,34,44-47,52-79`
- Modify tests: `scripts/tests/test_installer_run.py` (START text tests `:124-130,282-408` retargeted),
  `scripts/tests/test_installer_install.py` (`PLACEHOLDERS` `:17-23`, `:66-73`), `scripts/tests/test_build_installer.py`
  (stand-ins `:23-52`, `build` `:56-110`, `:113-129`)

**Interfaces:**
- Consumes (Task 4): `Read-FleetConfig`, `Write-FleetConfig`, `Update-FleetVersion`, `Install-FleetVersion`,
  `Switch-FleetVersion`, `Get-CurrentFleetVersion`, `Test-FleetVersionComplete`, `Remove-OldFleetVersions`,
  `Unprotect-FleetToken`, `Enter-FleetLock`. Bundle name and `.sha256` from Task 3.
- Produces: the launcher-to-bundle contract every future `run.ps1` must accept:
  `& <root>\app-<v>\run.ps1 -Root <root> -Version <v> -Runner <choice> -TestMode:<bool>`, run in the launcher's
  process, with the launcher holding the lock. `run.ps1` takes no lock and reads `config.json` itself.
- Layout under `%LOCALAPPDATA%\FleetWorker`: `app\` (launcher: `start.ps1`, `FleetInstaller.psm1`, `uninstall.ps1`),
  `app-<v>\`, `venv-<v>\`, `current.txt`, `config.json`, `token.dpapi`, `.fleetworker`, `uv\`, `python\`, `ollama\`,
  `models\`, `logs\` (now also `update.log`), `downloads\`, `results\`.

Why the launcher holds the lock and `run.ps1` does not: `Enter-FleetLock` (`FleetInstaller.psm1:301-308`) creates the
mutex with `initiallyOwned`; a second call in the same process gets `created = false` and returns `$null`, so a
`run.ps1` that also took the lock would always refuse.

- [ ] **Step 0: Bring in #183.** `git fetch origin && gh pr view 183 --json state`. MERGED: `git merge origin/main`.
  Otherwise: `git merge origin/fix/installer-runner-choice`. Either way `installer/windows/start.ps1` now has
  `-Runner` (`start.ps1@183:6`) and `test_installer_run.py` has
  `test_start_takes_a_runner_choice_from_a_fixed_list_and_defaults_to_pass1`.

- [ ] **Step 1: Write the failing tests.** In `test_installer_run.py`, add `RUN = (WIN / "run.ps1").read_text(encoding="ascii")`
  and retarget every test about the session (Ollama, the worker process, Ctrl+C, the drain, the token in the worker's
  environment: `:124-130, :282-391`) from `START` to `RUN`. Tests that check `$lock.ReleaseMutex()` inside the session's
  `finally` (`:309-355`) keep their Ollama and drain assertions on `RUN`, and their lock assertions move to the new
  START tests below. Replace #183's runner test and add:

```python
def test_start_takes_auto_by_default_from_a_fixed_list():
    param = next(l for l in START.splitlines() if l.startswith("param("))
    assert (
        "[ValidateSet('auto', 'pass1', 'render', 'pass1,render')][string]$Runner = 'auto'" in param
    )


def test_start_updates_under_the_lock_then_runs_the_current_version():
    order = [
        "$lock = Enter-FleetLock",
        "Update-FleetVersion -Root $root -BrokerUrl $config.broker_url -Token $token",
        "& $run -Root $root -Version $version -Runner $Runner -TestMode:$TestMode",
        "$lock.ReleaseMutex()",
    ]
    positions = [START.index(s) for s in order]
    assert positions == sorted(positions), positions
    assert START.index("} finally {") < START.index("$lock.ReleaseMutex()")
    # The launcher trusts GitHub's hosts only: the test seams are never used here.
    assert "-TestOrigin" not in START and "-InstallVenv" not in START


def test_start_calls_no_module_function_after_run():
    # run.ps1 re-imports its own version's FleetInstaller.psm1 with -Force, replacing the launcher's functions.
    after = START[START.index("& $run ") :]
    assert not re.search(r"\b[A-Z][a-z]+-Fleet\w*|\bUpdate-|\bRead-|\bGet-", after), after


def test_start_keeps_the_token_off_command_lines_and_logs():
    lines = [l for l in START.splitlines() if "$token" in l]
    assert lines and all(
        ("Unprotect-FleetToken" in l or "Update-FleetVersion" in l) for l in lines
    ), lines
    log = next(l for l in START.splitlines() if "update.log" in l)
    assert "$update.Message" in log and "$token" not in log


def test_run_takes_the_launchers_contract_and_no_lock():
    param = RUN[RUN.index("param(") : RUN.index(")\n", RUN.index("param("))]
    for p in (
        "[Parameter(Mandatory)][string]$Root",
        "[Parameter(Mandatory)][string]$Version",
        "[switch]$TestMode",
        "[string]$Runner = 'auto'",
    ):
        assert p in param, p
    assert "Enter-FleetLock" not in RUN and "ReleaseMutex" not in RUN
    assert "$config = Read-FleetConfig -Root $root" in RUN
    assert "Join-Path $root ('venv-' + $Version)" in RUN
    assert "EnvironmentVariables['FLEET_BROKER_URL'] = $config.broker_url" in RUN
    assert "EnvironmentVariables['FLEET_RUNNER'] = $runner" in RUN
```

  (`import re` at the top of the test file if it is not there.) Update `test_start_and_uninstall_take_the_installers_lock`
  (`:401-403`): still `START` and `UNINSTALL`. In `test_installer_install.py`: `PLACEHOLDERS` gets `__APP_FILE__`,
  `__APP_SHA256__` in place of `__WHEEL_FILE__`, `__WHEEL_SHA256__`; the `values` set reads `PINS["app"]`; replace
  `"Test-FileHash -Path $wheel -Sha256 $pins.wheel.sha256" in INSTALL` with
  `"Test-FileHash -Path $bundle -Sha256 $pins.app.sha256" in INSTALL` and add:

```python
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
```

  In `test_build_installer.py`: the `gh release download` stand-in copies `FAKE_APP` and `FAKE_APP.sha256`; `build()`
  makes `fleet-worker-app-<version>.zip` (any bytes) instead of the wheel; `test_builds_a_zip_with_the_release_values_filled_in`
  expects `{"install.cmd", "install.ps1", "start.ps1", "run.ps1", "uninstall.ps1", "FleetInstaller.psm1", "pins.json",
  "fleet-worker-app-0.0.6.zip"} <= names`, `"requirements.txt" not in names`, `pins["app"] == {"file":
  "fleet-worker-app-0.0.6.zip", "sha256": digest}`, and that `gh attestation verify` was called on the app zip.

- [ ] **Step 2: Run, expect FAIL:**
  `uv run -q --no-project --python 3.11 --with pytest==9.2.0 pytest scripts/tests/test_installer_run.py scripts/tests/test_installer_install.py scripts/tests/test_build_installer.py -q -p no:cacheprovider`

- [ ] **Step 3: Make `run.ps1`.** Copy `start.ps1@183` to `run.ps1`, then:
  - Header: `"Fleet - contribute GPU", one version's session (ADR 0044, ADR 0095). Run by the launcher (start.ps1)
    with its lock held: starts the private Ollama on 127.0.0.1:11535, pulls the model on the first run, runs this
    version's worker in this window with one line per job, and stops Ollama when the worker exits. Ctrl+C once:
    finish the shot in hand, then exit. Twice, or closing the window: exit now.`
  - Param (`start.ps1@183:6`):
    `param([Parameter(Mandatory)][string]$Root, [Parameter(Mandatory)][string]$Version, [switch]$TestMode, [ValidateSet('auto', 'pass1', 'render', 'pass1,render')][string]$Runner = 'auto')`
  - `:12-13`: `$root = $Root` and `$config = Read-FleetConfig -Root $root` replace `Read-Pins` and the
    `LOCALAPPDATA` line; `$model = $config.model` (`:17`).
  - Delete the lock block (`:22-28`) and, in `finally`, `$lock.ReleaseMutex()` / `$lock.Dispose()` (`:143-144`).
  - `:81`: `$psi.FileName = Join-Path (Join-Path (Join-Path $root ('venv-' + $Version)) 'Scripts') 'python.exe'`
  - `:96-97`: `$config.broker_url`, `$config.results_host`.
  - Leave Ollama, the drain, the token (`:104-106`) and the end prompt as they are.

- [ ] **Step 4: Rewrite `start.ps1`:**

```powershell
<#
"Fleet - contribute GPU" (ADR 0044, ADR 0095): the launcher the Start-menu shortcut runs. It changes only with an
installer build, so it stays small: take the installer's lock, ask the broker which worker release to run, install
it when it differs (FleetInstaller.psm1 Update-FleetVersion: GitHub's release hosts only, the announced SHA-256, a
new app-<v> and venv-<v>, the last two kept), then run that version's run.ps1. Any update failure runs the
installed version.
#>
param([switch]$TestMode, [ValidateSet('auto', 'pass1', 'render', 'pass1,render')][string]$Runner = 'auto')
# -TestMode: the Windows Sandbox test (docs/runbook.md). -Runner: which job kinds this worker offers; auto is every kind
# its release can set up (ADR 0095), and the broker still decides what this token may receive.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Import-Module (Join-Path $PSScriptRoot 'FleetInstaller.psm1') -Force
$root = Join-Path $env:LOCALAPPDATA 'FleetWorker'

function Stop-Launcher([string]$Message) {
    [Console]::WriteLine($Message)
    [Console]::WriteLine('Press Enter to close.')
    [void][Console]::ReadLine()
}

function Invoke-Update {
    # The version to run, or $null after telling the user why there is none. The token lives in this function only.
    try {
        $config = Read-FleetConfig -Root $root
        $token = Unprotect-FleetToken -Path (Join-Path $root 'token.dpapi')
    } catch {
        Stop-Launcher 'Fleet cannot read its settings or its token. Run install.cmd again; if it repeats, ask the maintainer for a new invite.'
        return $null
    }
    $update = Update-FleetVersion -Root $root -BrokerUrl $config.broker_url -Token $token
    # One line per start; a full disk must not stop the start.
    try { Add-Content -LiteralPath (Join-Path (Join-Path $root 'logs') 'update.log') -Value ((Get-Date -Format 's') + ' ' + $update.Message) -Encoding Ascii } catch { }
    [Console]::WriteLine($update.Message)
    if (-not $update.Version) {
        Stop-Launcher 'No worker version is installed. Run install.cmd again.'
        return $null
    }
    return $update.Version
}

$lock = Enter-FleetLock
if ($null -eq $lock) {
    Stop-Launcher 'Fleet is already running in another window, or its installer or uninstaller is.'
    exit 1
}
$version = $null
try {
    try { $version = Invoke-Update } catch { Stop-Launcher "Something went wrong: $($_.Exception.Message)" }
    if ($version) {
        $run = Join-Path (Join-Path $root ('app-' + $version)) 'run.ps1'
        # That version's session (Ollama, the worker, Ctrl+C), in this window and under this lock.
        & $run -Root $root -Version $version -Runner $Runner -TestMode:$TestMode
    }
} finally {
    $lock.ReleaseMutex()
    $lock.Dispose()
}
if (-not $version) { exit 1 }
```

  Check `test_start_calls_no_module_function_after_run` against this text: after `& $run` only `ReleaseMutex`,
  `Dispose` and `exit` follow.

- [ ] **Step 5: `install.ps1`, `pins.json`, `Test-ReleasePins`, `build-installer.ps1`.**
  - `pins.json:5`: `"app": { "file": "__APP_FILE__", "sha256": "__APP_SHA256__" },`
  - `Test-ReleasePins` (`FleetInstaller.psm1:177-178`): `app.file` must match
    `'^fleet-worker-app-\d+\.\d+\.\d+\.zip\z'` and equal `"fleet-worker-app-$($Pins.version).zip"`; `app.sha256`
    64 hex. Report `app.file` / `app.sha256`. Update its tests in `test_installer_checks.py` if they name `wheel.*`.
  - `install.ps1:93-103` becomes:

```powershell
Write-FleetConfig -Pins $pins -Root $root  # before the venv step, which reads the Python pin from it
$bundle = Join-Path $PSScriptRoot $pins.app.file
if (-not (Test-FileHash -Path $bundle -Sha256 $pins.app.sha256)) { Stop-Install 'The worker bundle in this zip does not match its pinned SHA-256. Ask the maintainer for a fresh copy.' }
Write-Host 'Installing the worker and its dependencies (about 150 MB)...'
$previous = Get-CurrentFleetVersion -Root $root
if (-not (Test-FleetVersionComplete -Root $root -Version $pins.version -Sha256 $pins.app.sha256)) {
    if ($previous -ceq $pins.version) { $previous = $null }  # reinstalling the same version: nothing else to keep
    Install-FleetVersion -Root $root -Version $pins.version -Zip $bundle -Sha256 $pins.app.sha256
}
Switch-FleetVersion -Root $root -Version $pins.version
$keep = @($pins.version)
if ($previous) { $keep += $previous }
Remove-OldFleetVersions -Root $root -Keep $keep
# The layout before ADR 0095: one venv, and pins.json beside the scripts.
Remove-Item -LiteralPath (Join-Path $root 'venv') -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath (Join-Path (Join-Path $root 'app') 'pins.json') -Force -ErrorAction SilentlyContinue
```

    `install.ps1:130`: `foreach ($f in 'start.ps1', 'uninstall.ps1', 'FleetInstaller.psm1') {`.
  - `build-installer.ps1`: download `-p 'fleet-worker-app-*.zip' -p 'fleet-worker-app-*.zip.sha256'` (`:44`);
    `$appName = "fleet-worker-app-$Version.zip"`; `gh attestation verify` the app zip with the same
    `--source-ref`/`--source-digest` (`:52-53`); compare with its `.sha256` (`:54-56`); `git archive` only
    `installer/windows` (`:59`, requirements now ride in the bundle); stage the app zip instead of the wheel and
    `requirements.txt` (`:65-66`); `$values` gets `'__APP_FILE__' = $appName; '__APP_SHA256__' = $sha` (`:70-73`).
    Update the header steps 1-3 (`:6-13`) to say so, and that the tag must be 0.0.13 or later (its `install.ps1` must
    know the bundle).

- [ ] **Step 6: Run, expect PASS** (the three files of Step 2 plus `test_installer_checks.py`,
  `test_installer_update.py`).
- [ ] **Step 7: Mutation check:** on `installer/windows/start.ps1`, `& $run -Root $root -Version $version -Runner $Runner -TestMode:$TestMode`
  -> `& $run -Root $root -Version $version -TestMode:$TestMode`, tests `scripts/tests/test_installer_run.py`. Expect
  CAUGHT.
- [ ] **Step 8: Commit** `feat(installer): a stable launcher that runs the announced version side by side (ADR 0095)`.

---

### Task 7: Infra: the Terraform variable, the release bundle in CI, Windows launcher tests

**Files:**
- Modify: `infra/gcp/fleet/variables.tf` (after `max_result_bytes`, `:246-258`), `infra/gcp/fleet/cloudrun.tf` (after
  `:129-133`), `.github/workflows/release-worker.yml` (`:56-66` build, `:81-91` release), `.github/workflows/ci.yml`
  (`windows-console`, `:103-128`), `infra/gcp/fleet/README.md` (the release step)
- Modify tests: `scripts/tests/test_gcp_stack.py` (after `:358-367`), `scripts/tests/test_release_worker.py`
  (`:60-67`, `:111-121`, `:123-136`)

**Interfaces:**
- Consumes: `FLEET_WORKER_RELEASE` JSON (Task 2, `broker/src/fleet_broker/release.py`), `scripts/build_app_bundle.py`
  (Task 3), `scripts/tests/test_installer_update.py` (Task 4).
- Produces: `var.worker_release` (`object({version, app_url, app_sha256})`, default `null`); release assets
  `fleet-worker-app-X.Y.Z.zip` and `.zip.sha256`, attested.

- [ ] **Step 1: Write the failing tests.** `test_gcp_stack.py`:

```python
def test_the_worker_release_comes_from_a_validated_variable():
    # ADR 0095: the one reviewed place that decides what installed workers run.
    run = block("cloudrun.tf", 'resource "google_cloud_run_v2_service" "broker"')
    assert re.search(
        r'name\s*=\s*"FLEET_WORKER_RELEASE"\s*\n\s*value\s*=\s*var\.worker_release == null \? "" : '
        r"jsonencode\(var\.worker_release\)",
        run,
    )
    var = block("variables.tf", 'variable "worker_release"')
    assert re.search(r"default\s*=\s*null\b", var)
    for key in ("version", "app_url", "app_sha256"):
        assert re.search(rf"{key}\s*=\s*string", var), key
    # The same rules as the broker's release.py (read as text: these tests import no package).
    broker = (ROOT / "broker/src/fleet_broker/release.py").read_text(encoding="utf-8")
    prefix = re.search(r'RELEASE_PREFIX = "([^"]+)"', broker).group(1)
    version = re.search(r'VERSION = re\.compile\(r"([^"]+)"\)', broker).group(1)
    assert (
        f'"{prefix}worker-v${{var.worker_release.version}}/fleet-worker-app-'
        f'${{var.worker_release.version}}.zip"'
    ) in var
    tf_version = re.search(r'regex\("\^(.+?)\$", var\.worker_release\.version\)', var).group(1)
    assert tf_version.replace("\\\\", "\\") == version
    assert 'regex("^[0-9a-f]{64}$", var.worker_release.app_sha256)' in var
```

  `test_release_worker.py`: in `test_the_release_job_runs_no_repository_or_third_party_code` the `uses` list becomes
  `["actions/download-artifact", "actions/attest-build-provenance", "actions/attest-build-provenance"]`; in
  `test_build_order_checks_then_tests_then_build_then_hash_then_upload` insert `"build_app_bundle.py"` after
  `"sha256sum"`; add:

```python
def test_the_app_bundle_is_built_from_the_tag_and_attested_and_released():
    step = BUILD[
        BUILD.index("build_app_bundle.py") - 400 : BUILD.index("build_app_bundle.py") + 200
    ]
    assert "TAG: ${{ github.ref_name }}" in step and '"${TAG#worker-v}"' in step
    subjects = re.findall(
        r"attest-build-provenance@\S+[^\n]*\n\s+with:\n\s+subject-path: (\S+)", RELEASE
    )
    assert subjects == ["dist/*.whl", "dist/fleet-worker-app-*.zip"]
    create = RELEASE[RELEASE.index("gh release create") :]
    assert (
        "dist/fleet-worker-app-*.zip" in create and "dist/fleet-worker-app-*.zip.sha256" in create
    )


def test_the_windows_job_runs_the_launcher_tests_and_fails_if_skipped():
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    job = ci[ci.index("  windows-console:") : ci.index("\n  review-js:")]
    assert "scripts/tests/test_installer_update.py" in job
    assert job.count("skipped") >= 2  # both steps throw when their tests were skipped
```

  Replace `test_attestation_subject_is_the_wheel` (`:134-136`) by the subjects assertion above.

- [ ] **Step 2: Run, expect FAIL:** `uv run -q --no-project --python 3.11 --with pytest==9.2.0 pytest scripts/tests/test_gcp_stack.py scripts/tests/test_release_worker.py -q -p no:cacheprovider`

- [ ] **Step 3: Implement.** `variables.tf`:

```hcl
variable "worker_release" {
  description = <<-EOT
    The worker release installed workers and the notebook run (ADR 0095), served by GET /worker-release as
    FLEET_WORKER_RELEASE. Copy the version and fleet-worker-app-<version>.zip's SHA-256 from the worker-v<version>
    release page. null: nothing announced, every worker keeps what it has. A rollback is an older release here.
  EOT
  type = object({
    version    = string
    app_url    = string
    app_sha256 = string
  })
  default = null

  validation {
    # can() and try() keep the null case from erroring: Terraform evaluates both sides of ||.
    condition = var.worker_release == null || (
      can(regex("^(0|[1-9][0-9]{0,3})\\.(0|[1-9][0-9]{0,3})\\.(0|[1-9][0-9]{0,3})$", var.worker_release.version)) &&
      try(var.worker_release.app_url == "https://github.com/Sour-Dev-Home/gpu-fleet/releases/download/worker-v${var.worker_release.version}/fleet-worker-app-${var.worker_release.version}.zip", false) &&
      can(regex("^[0-9a-f]{64}$", var.worker_release.app_sha256))
    )
    error_message = "worker_release needs a version like 0.0.13, app_url = this repository's release asset fleet-worker-app-<version>.zip for that version, and app_sha256 = 64 lower-case hex characters."
  }
}
```

  `cloudrun.tf`, after the `FLEET_MAX_RESULT_BYTES` env block:

```hcl
      # The worker release installed workers update to on start (ADR 0095); "" when none is announced.
      env {
        name  = "FLEET_WORKER_RELEASE"
        value = var.worker_release == null ? "" : jsonencode(var.worker_release)
      }
```

  `release-worker.yml` build job, after "SHA-256 of the wheel" (`:56-61`), before upload:

```yaml
      - name: Build the app bundle
        # What installed workers update to (ADR 0095): the launcher's scripts, the hash-pinned requirements and the
        # wheel, from this tagged commit. Deterministic: the same tag gives the same SHA-256.
        env:
          TAG: ${{ github.ref_name }} # data in an env var, never pasted into the script
        run: >-
          python scripts/build_app_bundle.py --version "${TAG#worker-v}"
          --wheel "worker/dist/fleet_worker-${TAG#worker-v}-py3-none-any.whl" --out worker/dist
```

  Release job: a second attestation step after the first (same pinned SHA and version comment):

```yaml
      - name: Build provenance attestation (app bundle)
        uses: actions/attest-build-provenance@4d101475d8b20a2381f78447822ac1eab6504dd8 # v4.2.2
        with:
          subject-path: dist/fleet-worker-app-*.zip
```

  and `gh release create "$TAG" dist/*.whl dist/*.whl.sha256 dist/fleet-worker-app-*.zip dist/fleet-worker-app-*.zip.sha256 ...`
  with notes "Worker wheel and app bundle (ADR 0095). Verify with gh attestation verify, then check the .sha256 files.
  Announce the bundle by copying its version and SHA-256 into Terraform's worker_release."

  `ci.yml` `windows-console`, a second step after the Ctrl+C step:

```yaml
      - name: Launcher update tests (Windows PowerShell 5.1 and pwsh 7)
        # ADR 0095: the launcher's downloads, hash checks and zip guards on the PowerShell volunteers have.
        shell: pwsh
        env:
          UV_PYTHON_DOWNLOADS: never
        run: |
          $out = uv run -q --no-project --python 3.12 --with pytest==9.2.0 pytest scripts/tests/test_installer_update.py -q -p no:cacheprovider -rs 2>&1
          $code = $LASTEXITCODE
          $out
          if ($code) { exit $code }
          if ("$($out | Select-Object -Last 1)" -match '\d+ skipped') {
            throw 'The launcher tests were skipped: on this runner they must run.'
          }
```

  `infra/gcp/fleet/README.md`: one paragraph "Announcing a worker release (ADR 0095)": set `worker_release` in the
  git-ignored tfvars, `terraform plan`, `infra-reviewer`, the maintainer applies. Never `apply` here.

- [ ] **Step 4: Run, expect PASS.** Then `terraform -chdir=infra/gcp/fleet init -backend=false` and
  `terraform -chdir=infra/gcp/fleet validate` (no state, no credentials needed), and `terraform fmt -check -recursive infra/`.
  Do not run `plan` or `apply`.
- [ ] **Step 5: Run `infra-reviewer` in the foreground** on the diff (`git diff docs/worker-updates...HEAD -- infra .github`),
  with the brief: "Review the worker_release variable and env (validation, null handling, no secret), the release
  workflow's new build step and second attestation (permissions unchanged, pinned SHAs, the tag only through env), and
  the windows-console step. Read-only." Fix every finding; re-run the tests.
- [ ] **Step 6: Mutation check:** on `infra/gcp/fleet/cloudrun.tf`, `jsonencode(var.worker_release)` ->
  `tostring(var.worker_release.version)`, test `scripts/tests/test_gcp_stack.py`. Expect CAUGHT.
- [ ] **Step 7: Commit** `ci(release): attested worker app bundle; infra: worker_release announces it (ADR 0095)`.

---

### Task 8: Version 0.0.13, docs, cross-file parity, the full check

**Files:**
- Modify: `worker/pyproject.toml:3`, `worker/uv.lock`, `broker/uv.lock`; `docs/runbook.md` ("Rendering on the fleet"
  laptop line, `:1032-1040` after #183; a new section "Releasing a worker update (ADR 0095)"; "Adding a contributor"
  `:94-132` for the bundle-carrying installer); `GLOSSARY.md`; `docs/learning-log.md`
- Create: `scripts/tests/test_release_parity.py`

- [ ] **Step 0:** `gh pr view 183 --json state`. MERGED: `git merge origin/main` (resolve `start.ps1` in favour of this
  branch's launcher; `run.ps1` already carries #183's `-Runner`). Not merged: the branch already holds #183's commits
  (Task 6 Step 0); tell the maintainer that #183 must merge first or be closed as superseded.
- [ ] **Step 1: Parity and real-repo tests** `scripts/tests/test_release_parity.py`:

```python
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
    assert VERSION in text("scripts/build_app_bundle.py")


def test_the_real_repository_builds_the_listed_bundle(tmp_path):
    spec = importlib.util.spec_from_file_location("b", ROOT / "scripts" / "build_app_bundle.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    wheel = tmp_path / "fleet_worker-0.0.13-py3-none-any.whl"
    wheel.write_bytes(b"w")
    out = b.build(ROOT, "0.0.13", wheel, tmp_path / "out")
    with zipfile.ZipFile(out) as z:
        assert z.namelist() == [
            "FleetInstaller.psm1",
            "requirements.txt",
            "run.ps1",
            "start.ps1",
            "uninstall.ps1",
            wheel.name,
        ]
    bundle_entries = re.search(
        r"\$script:BundleScripts = @\(([^)]*)\)", text("installer/windows/FleetInstaller.psm1")
    )
    assert bundle_entries.group(1).replace("'", "").split(", ") == z.namelist()[:5]
```

  Run it (`... pytest scripts/tests/test_release_parity.py`); it must pass on the merged branch; if a place disagrees,
  fix that place, not the test.
- [ ] **Step 2: Version.** `worker/pyproject.toml` `version = "0.0.13"`; `cd worker && uv lock`; `cd broker && uv lock`
  (#183 changed `broker/uv.lock` for 0.0.11 the same way). Check `git diff --stat` shows only the version lines in the
  locks.
- [ ] **Step 3: Docs.**
  - Runbook, new section "Releasing a worker update (ADR 0095)": 1. merge to main, bump `worker/pyproject.toml`, tag
    `worker-vX.Y.Z` (the release workflow builds the wheel, the app bundle, their `.sha256` and attestations);
    2. `gh attestation verify fleet-worker-app-X.Y.Z.zip -R Sour-Dev-Home/gpu-fleet` and copy the version and the
    zip's SHA-256 into `worker_release` (git-ignored tfvars); 3. `terraform plan`, `infra-reviewer`, the maintainer
    applies; 4. start the laptop worker and read `logs\update.log` (`Updated from 0.0.11 to 0.0.13.`). Rollback: the
    same with the older version. Nothing announced: `worker_release = null`.
    **Last drilled:** never; the maintainer's first real update (announce 0.0.13, the laptop updates and leases a
    render job; later announce 0.0.14 then 0.0.13, it rolls back: 0.0.11 has no app bundle) fills this in.
  - Runbook "Rendering on the fleet": the laptop line becomes "update once with the 0.0.13 installer (the last manual
    one), then the shortcut offers every kind (`auto`); `start.ps1 -Runner pass1` restricts it".
  - Runbook "Adding a contributor": the installer zip carries `fleet-worker-app-<v>.zip`, needs a tag of 0.0.13 or
    later.
  - `GLOSSARY.md`: "Announced release" (the version and app-bundle SHA-256 the broker serves at `/worker-release`,
    from Terraform's `worker_release`, ADR 0095) and "App bundle" (`fleet-worker-app-<v>.zip`: launcher scripts,
    hash-pinned requirements, the wheel; nothing per-machine).
  - `docs/learning-log.md`: what was built, the redirect host found while planning (`release-assets.githubusercontent.com`),
    the numbers (bundle size from `ls -l` of a local `build_app_bundle.py` run, test counts, time).
- [ ] **Step 4: Full check, once:** `scripts/check.sh` (needs docker for the broker's PostgreSQL). Read its summary
  lines; `set -o pipefail` if piping. Every stage must say passed.
- [ ] **Step 5: Commit** `chore(worker): 0.0.13, the first release installed workers update to (ADR 0095)` and push
  `docs/worker-updates`. Ship with `scripts/ship-pr.sh --hold` (ADR 0095 is Proposed: the maintainer approves the ADR,
  runs the plan, and does the one real update).

---

## Parallel groups

Each builder works in its own worktree on its own branch off the current tip of `docs/worker-updates`
(`git worktree add .claude/worktrees/wu-tN -b wu/tN-<slug> docs/worker-updates`). A reviewer checks each task's diff
against this plan; approved branches merge into `docs/worker-updates` with `git merge --no-ff`. A wave starts after
the previous wave's branches have all merged. Builders run narrow tests only; `scripts/check.sh` runs once, in Task 8.
Broker tests need a throwaway PostgreSQL per worktree on its own random loopback port.

| Wave | Tasks (concurrent) | Files each owns | Why they don't collide |
|---|---|---|---|
| 1 | **T1** worker `auto` | `worker/src/fleet_worker/cli.py`, `worker/tests/test_cli_auto.py` | Disjoint trees. Shared contracts (the JSON shape, the prefix, the version rule, bundle names, `FLEET_RUNNER=auto`) are fixed in Global Constraints, not read from each other's code. |
| 1 | **T2** broker endpoint | `broker/src/fleet_broker/{release,app}.py`, `broker/tests/test_worker_release.py` | |
| 1 | **T3** bundle builder | `scripts/build_app_bundle.py`, `scripts/tests/test_app_bundle.py` | Uses a fake tree, so it does not need T6's `run.ps1`. |
| 1 | **T4** update functions | `installer/windows/FleetInstaller.psm1`, `scripts/tests/{fake_release_server,test_installer_update}.py`, `scripts/tests/test_installer_install.py` (URL allow-list only) | Only task in wave 1 touching `installer/`. |
| 1 | **T5** notebook | `notebooks/fleet-worker.ipynb`, `scripts/tests/test_notebook.py`, `docs/runbook.md` (Colab section only) | Its helpers are self-contained; no import from T2/T4. |
| 2 | **T6** launcher split | `installer/windows/{start,run,install}.ps1`, `pins.json`, `FleetInstaller.psm1` (`Test-ReleasePins` only), `scripts/build-installer.ps1`, `scripts/tests/test_installer_{run,install,checks}.py`, `scripts/tests/test_build_installer.py` | Needs T4's functions; merges #183 first. |
| 2 | **T7** infra | `infra/gcp/fleet/*`, `.github/workflows/{release-worker,ci}.yml`, `scripts/tests/{test_gcp_stack,test_release_worker}.py` | Needs T2 (`release.py` read by its test), T3 (the script the workflow calls), T4 (the test file CI runs). Touches nothing T6 does. Runs `infra-reviewer` in the foreground. |
| 3 | **T8** version, docs, parity, full check | `worker/pyproject.toml`, `*/uv.lock`, `docs/runbook.md`, `GLOSSARY.md`, `docs/learning-log.md`, `scripts/tests/test_release_parity.py` | Last: reads every other task's output; the only place `scripts/check.sh` runs. |

## For the maintainer

- PR #183 is open: Task 6 builds on its branch. Merge #183 first, or this branch supersedes it.
- Ruling 8: the notebook now pins Ollama v0.40.19's Linux digest in the repo, so only `RESULTS_HOST` and the Colab
  secrets are left to set.
- Ruling 11: decided 2026-12-08: with `auto`, a failed private Ollama starts the worker render-only (Task 6).
- Ruling 8: approved 2026-12-08 (the notebook pins Ollama's digest).
- After merge: tag 0.0.13, build the last manual installer for the laptop, then announce 0.0.13 by plan and apply.
  Ruling 13: the spec's drill rolls back to 0.0.11, but 0.0.11 has no app bundle (bundles start with 0.0.13), so
  that announcement would only fall back. The real rollback drill needs two bundle releases: announce 0.0.14, then
  0.0.13. That first run fills "Last drilled".
- Checkpoint questions and the learning-log numbers come after that run (Learning mode steps 5-6).
