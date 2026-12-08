# Blender Render Jobs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Render a `.blend` animation across the maintainer's machines with one command: a new job kind `blender-v1`, a worker that downloads a pinned Blender itself, workers that offer several job kinds, and a `fleet-render` tool that submits and fetches.

**Architecture:** The job kind is the prompt version (`blender-v1`); the job's model is the Blender version (`blender-5.2.3`). The packed scene is a deterministic tar uploaded as an `open` input, each frame range is the job's context, and the result is a zip of frames with a hash manifest, so the existing content-addressed result key makes a re-submit reuse finished chunks. No broker code changes: the worker gains a context fetch for runners that download their own input, an input cache, a `render` runner and a `MultiRunner`; the broker package gains the `fleet-render` admin CLI built on `fleet-enqueue`'s transfer clients.

**Tech Stack:** Python 3.11+ (tarfile `data` filter: 3.11.4+), httpx, stdlib `tarfile`/`zipfile`/`subprocess`, pytest, ffmpeg (optional, `--mp4`), Ansible, Terraform (Cloud Run env only), Colab notebook. Blender: the official portable 5.2.3 builds.

**Spec:** `docs/superpowers/specs/2026-12-07-blender-render-jobs-design.md`; decision record `docs/adr/0094-blender-render-jobs-and-multi-kind-workers.md` (Proposed). Read both before Task 1.

## Spec amendments (rulings made while planning)

The code says otherwise in a few places, and the coordinator added scope on 2026-12-07. Each line is the ruling this
plan follows; Task 8 writes them into ADR 0094 (still Proposed) so the maintainer approves them with it.

1. **`fleet-render` lives in the broker package, not the worker's `[render]` extra.** The admin clients it must reuse (`fleet_broker.transfer.upload_via_broker`, `job_states`, `download`; `fleet_broker.enqueue.post_job_with_retries`) are in `broker/src/fleet_broker/transfer.py:133-232` and `enqueue.py:386-401`, and the broker package pulls boto3/FastAPI/psycopg. Ruling: console script `fleet-render` in `broker/pyproject.toml`, run as `uv run --project broker fleet-render ...` like `fleet-enqueue`; it imports `fleet_worker.render` (the broker's dev group already installs the worker editable, `broker/pyproject.toml` `[dependency-groups]`). The worker's `[render]` extra stays, empty: rendering needs no third-party package.
2. **A runner that downloads its own input gets no context today.** `loop.py:299-305` passes only `fetch_input`; the context is fetched only on the other path (`url_store.py:174-192`). Ruling: `UrlStore.fetch_context() -> bytes` and a `wants_context` runner flag (Task 2). Pass 1 is called exactly as before.
3. **`/fail` gets the exit code, not 20 log lines.** `JobFailed.detail` is codes and counts only, 200 printable characters (`loop.py:113-126`). Ruling: Blender's output streams to the worker log at debug level; on a failure the last 20 lines go to the worker log as warnings; `/fail` gets `blender exit N`.
4. **Re-submit reuse needs content-derived job ids.** `UrlStore.exists` is always `False` (`url_store.py:194-197`), so a new job with a finished result key renders again before the broker adopts the stored copy. Ruling: job id = `render-<start:05d>-<first 16 hex of the result key>`, independent of the batch name; `POST /jobs` is insert-or-ignore (`store.py:390-398`), so the same file and range queue nothing new. Trade-off: a job keeps the batch label of its first submit.
5. **Input cache (coordinator, 2026-12-07).** Neither `fetch_input_to` nor the loop caches (`url_store.py:151-172`). Ruling: the render runner reads its archive through an input cache under `FLEET_CACHE/inputs`, keyed by `input_sha256`, hash-checked on every reuse, LRU-capped at `FLEET_INPUT_CACHE_GB` (default 5). Footage is never cached: pass 1 keeps deleting its clip at once (Q157).
6. **A pin table keyed by version, one entry: 5.2.3 (coordinator, 2026-12-07, final).** The first real user (a video-kit pipeline that renders overlays) is on 5.2.3, so 5.2.3 is the only pin: the official portable builds, sha256 fetched by the implementer. The table is keyed by full version and the job's `model` (`blender-5.2.3`) selects the build, so a second version later is one row. The worker declares every pinned version for its platform, provisions the default (5.2.3) at startup to fail fast and any other pinned version on its first job. `fleet-render submit --blender VERSION` defaults to 5.2.3 and refuses a version that is not pinned before anything runs.
7. **Optional scene (coordinator, 2026-12-07).** The context gains an optional `"scene": str`, validated as a plain name (1-63 characters, no `/`, `\`, control characters, no leading `-`), passed as `-S <scene>`. Ruling on placement: `-S` goes right after the `.blend` path, before `-o`, `-s`, `-e` and `-a`, because Blender applies those to the active scene in argument order. `submit --scene NAME` refuses a name the file does not have.
8. **`fleet-render fetch` exits 3 while frames are missing (coordinator, 2026-12-07)**, 0 when every frame is present (and the mp4 is written, with `--mp4`), 1 on an error, 2 on a usage error: a script can poll it.
9. **The homelab is out of this plan (maintainer, 2026-12-07: "B, leave out").** Task 8 makes NO Ansible change: skip every `ansible/` file, the Ansible part of `scripts/tests/test_ansible.py`, the Debian library step and the homelab lines of the runbook and the end-to-end run. The runbook says homelab rendering is a later follow-up (VM resize, a memory cap, worker-v0.0.10 pin). The first machines are the laptop and Colab; the PC joins when the maintainer turns it on. Items 9a and 10 below are kept only as background for that follow-up.
9a. **Homelab VMs are 1 core, 1 GB RAM, 8 GB disk** (`infra/homelab/main.tf:33-47`) and the unit caps the worker at `MemoryMax=512M` (`ansible/roles/fleet_worker/templates/fleet-worker.service.j2`). Blender runs inside that cgroup. Ruling: the role takes `fleet_worker_memory_max` and `fleet_worker_input_cache_gb`; enabling render on the homelab (and any VM resize) is a maintainer decision in Task 8, not a default.
10. **The homelab pins worker wheel 0.0.2** (`ansible/roles/fleet_worker/defaults/main.yml:5`). Rendering there needs a release `worker-v0.0.10` (the maintainer tags it; tags are restricted) and a follow-up pin bump. Task 8 lists it as a gated step.

## Global Constraints

- Blender builds: official archives from `https://download.blender.org/release/` only, each matching its pinned sha256; platforms `linux-x64` (`.tar.xz`) and `windows-x64` (`.zip`); anything else is `RenderUnavailable`.
- Pinned versions: exactly `5.2.3` (the default), in a table keyed by full version. The job's model is `blender-<version>`; a new pin is a new row, a new model and so a new result key.
- Job kind (prompt version): `blender-v1`. Data class: `open`.
- Context schema `render-chunk-v1`: `{"schema", "start", "end", "blend"}` plus optional `"scene"`; `0 <= start <= end <= 99999`; at most 500 frames; `blend` a relative POSIX path ending `.blend`; canonical JSON (sorted keys, no spaces) so one range has one hash.
- Result: zip with `frames/frame_NNNNN.<ext>` and `manifest.json` (schema `render-result-v1`), at most 512 MiB (`536870912` bytes, `FLEET_MAX_RESULT_BYTES`). Input archive at most 200 MiB (`MAX_FOOTAGE_BYTES`).
- Blender always runs `-b -noaudio --factory-startup -Y`; the device selection is a worker-written `--python-expr`; order OPTIX, CUDA, HIP, then CPU; a failed GPU run is re-run on the CPU.
- Blender never sees a `FLEET_*` environment variable (the worker token lives there), except `FLEET_RENDER_FORCE_CPU`.
- Archive extraction refuses absolute paths, drive letters, backslashes, `..`, and any entry that is not a file or folder (Blender builds may hold links that stay inside) before anything is written.
- No broker code change; no new credentials (workers use their tokens, `fleet-render` the admin token through `scripts/with-secrets.ps1`).
- Python floor 3.11 (`worker/pyproject.toml`); safe tar extraction needs 3.11.4+ (`tarfile.data_filter`).
- Out of scope: volunteers, tiles for stills, EEVEE, priorities, spot-check re-renders, a Blender container image, GKE/Cloud Run rendering.
- Repo rules: every behaviour change has a test that fails without it; narrow tests while iterating, `scripts/check.sh` once at the end, never two `check.sh` runs at once; conventional commit subjects ending with the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; no absolute user paths or personal data in the repo; `infra-reviewer` agent in the foreground before any Ansible or Terraform change; `terraform plan` shown to the maintainer, never applied by this plan.

## Review Focus

Inputs and failures the spec implies that no task's happy path exercises. Each has a test in the task named.

1. **Several chunks of one scene on one machine** must download the archive once, and a corrupted cached copy must be downloaded again, not rendered (Task 3 tests; Task 4 `test_two_chunks_of_one_scene_download_the_archive_once`).
2. **The worker token must never reach Blender's environment**, even though Blender is told not to run the file's scripts (Task 4 `test_the_worker_token_never_reaches_blender`).
3. **A `.blend` whose output format is a movie** writes one `frame_00001-00010.mp4`, not frames: it must fail once as `bad_input` with a hint, not burn three attempts as missing frames (Task 4 `test_a_blend_that_writes_a_movie_is_bad_input_and_not_retried`).
4. **A chunk of large frames (4K EXR) over 512 MiB** must fail with a "smaller --chunk" hint and no retry, rather than a 413 from the broker on every attempt (Task 4 `test_a_result_over_the_cap_is_refused_with_a_hint`).
5. **A hung Blender (a GPU driver stall)** must end as `timeout` instead of holding a heartbeated lease for ever (Task 4 `test_a_hung_blender_times_out`).
6. **Fetching many large chunks** must not use a signed URL older than its 600 s life: fetch signs each chunk's URL just before its download (Task 7 `test_each_download_gets_a_freshly_signed_url`).
7. **The pack copy** written beside the `.blend` must never stay in the maintainer's folder, on success or failure (Task 6 `test_the_pack_copy_never_stays_beside_the_blend`).

---

## File structure

| File | Responsibility |
|---|---|
| `worker/src/fleet_worker/render/__init__.py` | package marker |
| `worker/src/fleet_worker/render/paths.py` | `cache_root(env)`: `FLEET_CACHE` or the platform cache folder |
| `worker/src/fleet_worker/render/extract.py` | `extract_tar`, `extract_zip`, `UnsafeArchive`: guarded extraction |
| `worker/src/fleet_worker/render/blender.py` | the pin table, `ensure_blender`, `RenderUnavailable`, `model_name`, `pinned_version` |
| `worker/src/fleet_worker/render/input_cache.py` | `InputCache`: inputs by sha256, verified on reuse, LRU cap |
| `worker/src/fleet_worker/render/chunk.py` | render chunk context: parse, encode, split; shared constants (stdlib only) |
| `worker/src/fleet_worker/render/runner.py` | `make_render`: the `blender-v1` runner, `write_result_zip` |
| `worker/src/fleet_worker/render/pack_blend.py` | runs inside Blender for `fleet-render submit` (pack, survey, save copy) |
| `worker/src/fleet_worker/multi.py` | `MultiRunner`: union of kinds, routes a job to its runner |
| `worker/src/fleet_worker/url_store.py` | + `fetch_context()` |
| `worker/src/fleet_worker/loop.py` | + `fetch_context` for `wants_context` runners; + routing through `MultiRunner.route` |
| `worker/src/fleet_worker/cli.py` | comma `FLEET_RUNNER`, `build_runner`, the `render` entry |
| `broker/src/fleet_broker/render.py` | `fleet-render submit` and `fetch` |
| tests | `worker/tests/test_render_*.py`, `test_fetch_context.py`, `test_multi_runner.py`, `fake_blender.py`; `broker/tests/test_render_submit.py`, `test_render_fetch.py`, `fake_blender_pack.py`; `scripts/tests/test_ansible.py`, `test_notebook.py`, `test_gcp_stack.py` |
| machines and docs | `ansible/roles/fleet_worker/*`, `notebooks/fleet-worker.ipynb`, `infra/gcp/fleet/{variables,cloudrun}.tf`, `docs/runbook.md`, `docs/adr/0094-*.md`, `GLOSSARY.md`, `docs/learning-log.md` |

Why nine tasks and not the seven sketched: the context fetch (ruling 2) and the input cache (ruling 5) are worker-loop and storage changes a reviewer can reject on their own, so each is its own task ahead of the runner.

Test commands: worker tests run from `worker/` (`uv run --python 3.11 pytest tests/<file> -q`), broker tests from `broker/` (same form; the render tests need no database), repo tests from the root (`uv run --no-project --python 3.11 --with pytest==9.2.0 pytest scripts/tests/<file> -q`). In Bash use `set -o pipefail` before piping any test command.

---

### Task 1: Blender provisioning and safe extraction

**Files:**
- Create: `worker/src/fleet_worker/render/__init__.py`, `render/paths.py`, `render/extract.py`, `render/blender.py`
- Modify: `worker/pyproject.toml` (the `[render]` extra), `worker/uv.lock`, `broker/uv.lock`
- Test: `worker/tests/test_render_extract.py`, `worker/tests/test_render_blender.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces:
  - `paths.cache_root(env: Mapping[str, str] = os.environ, windows: bool | None = None) -> Path`
  - `extract.UnsafeArchive(Exception)`; `extract.extract_tar(archive: Path, dest: Path, *, links: bool) -> None`; `extract.extract_zip(archive: Path, dest: Path) -> None`; `extract.check_name(name: str) -> PurePosixPath`
  - `blender.Build(url, sha256, top, exe)`; `blender.PINS: dict[str, dict[str, Build]]` (full version -> platform -> build; one row today, `"5.2.3"`); `blender.DEFAULT_VERSION = "5.2.3"`
  - `blender.RenderUnavailable(SystemExit)`; `blender.model_name(version: str) -> str`; `blender.pinned_version(version: str) -> str` (returns it if pinned, else raises `ValueError` naming the pins); `blender.platform_key(system: str = sys.platform, machine: str | None = None) -> str`
  - `blender.ensure_blender(env=os.environ, version: str | None = None, http: httpx.Client | None = None, pins=None, key: str | None = None) -> Path`

- [ ] **Step 1: Fetch the real pins (implementer, from the official site; never invent a hash)**

Downloaded archives are untrusted: put them in a new empty folder outside the repository and never run anything from inside it.

```bash
set -euo pipefail
PINS_DIR="$(mktemp -d)"; cd "$PINS_DIR"
curl -sSf "https://download.blender.org/release/Blender5.2/" \
  | grep -oE "blender-5\.2\.3(-linux-x64\.tar\.xz|-windows-x64\.zip|\.sha256)" | sort -u
```

Expected: exactly `blender-5.2.3-linux-x64.tar.xz`, `blender-5.2.3-windows-x64.zip` and `blender-5.2.3.sha256` (the official portable builds; the Windows `.zip` is the portable one, not the `.msi`). If any is missing, stop and tell the coordinator: the pin is 5.2.3 by decision, not "the newest". Then:

```bash
V=5.2.3
S=${V%.*}
curl -sSfO "https://download.blender.org/release/Blender$S/blender-$V.sha256"
curl -sSfO "https://download.blender.org/release/Blender$S/blender-$V-linux-x64.tar.xz"
curl -sSfO "https://download.blender.org/release/Blender$S/blender-$V-windows-x64.zip"
grep -E "linux-x64\.tar\.xz|windows-x64\.zip" "blender-$V.sha256"
sha256sum "blender-$V-linux-x64.tar.xz" "blender-$V-windows-x64.zip"
tar -tJf "blender-$V-linux-x64.tar.xz" | head -1
unzip -Z1 "blender-$V-windows-x64.zip" | head -1
```

Expected: the two `sha256sum` lines equal the two lines of the published `.sha256` file; the top folders are `blender-$V-linux-x64/` and `blender-$V-windows-x64/`. If the published file and your hash differ, stop and tell the maintainer. Keep the Linux archive in `$PINS_DIR` for Task 8 Step 1 (the library probe); delete the rest after Task 1.

- [ ] **Step 2: Write the failing extraction tests**

`worker/tests/test_render_extract.py`:

```python
"""Archive extraction for Blender builds and job archives (ADR 0094): every entry is checked before anything is
written, and nothing lands outside the target folder."""

import io
import stat
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from fleet_worker.render.extract import UnsafeArchive, extract_tar, extract_zip


def make_tar(path: Path, entries) -> Path:
    with tarfile.open(path, "w") as tf:
        for e in entries:
            if isinstance(e, tarfile.TarInfo):
                tf.addfile(e)
            else:
                name, data = e
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
    return path


def link(name: str, target: str, kind=tarfile.SYMTYPE) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, target
    return info


def make_zip(path: Path, entries, link_name: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
        if link_name is not None:
            info = zipfile.ZipInfo(link_name)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "target")
    return path


def test_plain_files_and_folders_are_extracted(tmp_path):
    arc = make_tar(tmp_path / "a.tar", [("scene.blend", b"B"), ("tex/wood.png", b"P")])
    extract_tar(arc, tmp_path / "out", links=False)
    assert (tmp_path / "out/scene.blend").read_bytes() == b"B"
    assert (tmp_path / "out/tex/wood.png").read_bytes() == b"P"


@pytest.mark.parametrize("name", ["../evil", "/etc/evil", "a/../../evil", "C:/evil", "a\\..\\evil"])
def test_a_path_outside_the_folder_is_refused_before_anything_is_written(tmp_path, name):
    arc = make_tar(tmp_path / "a.tar", [("first.txt", b"1"), (name, b"x")])
    with pytest.raises(UnsafeArchive):
        extract_tar(arc, tmp_path / "out", links=False)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE])
def test_links_are_refused_in_a_job_archive(tmp_path, kind):
    arc = make_tar(tmp_path / "a.tar", [("scene.blend", b"B"), link("tex", "scene.blend", kind)])
    with pytest.raises(UnsafeArchive):
        extract_tar(arc, tmp_path / "out", links=False)
    assert not (tmp_path / "out").exists()


def test_a_device_entry_is_refused(tmp_path):
    dev = tarfile.TarInfo("dev/null")
    dev.type = tarfile.CHRTYPE
    with pytest.raises(UnsafeArchive):
        extract_tar(make_tar(tmp_path / "a.tar", [dev]), tmp_path / "out", links=True)


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlinks need a privilege on Windows; CI runs this"
)
def test_a_build_may_hold_links_that_stay_inside(tmp_path):
    arc = make_tar(
        tmp_path / "b.tar", [("b/lib/libx.so.1", b"L"), link("b/lib/libx.so", "libx.so.1")]
    )
    extract_tar(arc, tmp_path / "out", links=True)
    assert (tmp_path / "out/b/lib/libx.so").read_bytes() == b"L"


@pytest.mark.parametrize("target", ["/etc/passwd", "../../outside", "C:/x"])
def test_a_build_link_that_points_outside_is_refused(tmp_path, target):
    arc = make_tar(tmp_path / "b.tar", [("b/x", b"1"), link("b/evil", target)])
    with pytest.raises(UnsafeArchive):
        extract_tar(arc, tmp_path / "out", links=True)
    assert not (tmp_path / "out").exists()


def test_a_zip_extracts_its_files(tmp_path):
    arc = make_zip(tmp_path / "a.zip", [("top/blender.exe", b"MZ"), ("top/lib/x.dll", b"D")])
    extract_zip(arc, tmp_path / "out")
    assert (tmp_path / "out/top/blender.exe").read_bytes() == b"MZ"


@pytest.mark.parametrize("name", ["../evil", "/evil", "C:/evil", "a\\..\\evil"])
def test_a_zip_path_outside_the_folder_is_refused(tmp_path, name):
    arc = make_zip(tmp_path / "a.zip", [("ok.txt", b"1"), (name, b"x")])
    with pytest.raises(UnsafeArchive):
        extract_zip(arc, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_a_zip_symlink_entry_is_refused(tmp_path):
    arc = make_zip(tmp_path / "a.zip", [("ok.txt", b"1")], link_name="evil")
    with pytest.raises(UnsafeArchive):
        extract_zip(arc, tmp_path / "out")
```

- [ ] **Step 3: Write the failing provisioning tests**

`worker/tests/test_render_blender.py`:

```python
"""The pinned Blender builds (ADR 0094): downloaded once, sha256-checked, extracted safely, cached; a job's model
names the version."""

import hashlib
import io
import re
import tarfile
import zipfile
from pathlib import Path

import httpx
import pytest
from fleet_worker.render import blender
from fleet_worker.render.blender import Build, RenderUnavailable, ensure_blender
from fleet_worker.render.paths import cache_root

V = "9.9.9"
TOP = f"blender-{V}-linux-x64"
URL = f"https://download.blender.org/release/Blender9.9/{TOP}.tar.xz"
ZIP_TOP = f"blender-{V}-windows-x64"
ZIP_URL = f"https://download.blender.org/release/Blender9.9/{ZIP_TOP}.zip"


def tar_xz() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tf:
        data = b"#!/bin/sh\necho fake\n"
        info = tarfile.TarInfo(f"{TOP}/blender")
        info.size, info.mode = len(data), 0o755
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def a_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{ZIP_TOP}/blender.exe", b"MZ fake")
    return buf.getvalue()


class Server:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.body, self.status, self.requests = body, status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        return httpx.Response(self.status, content=self.body)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def pins(body: bytes, sha: str | None = None, url: str = URL) -> dict:
    return {V: {"linux-x64": Build(url, sha or hashlib.sha256(body).hexdigest(), TOP, "blender")}}


def env(tmp_path: Path) -> dict[str, str]:
    return {"FLEET_CACHE": str(tmp_path / "cache")}


def get(tmp_path, server, p, key="linux-x64"):
    return ensure_blender(env(tmp_path), V, server.client(), p, key)


def test_the_build_is_downloaded_checked_and_extracted(tmp_path):
    body = tar_xz()
    server = Server(body)
    exe = get(tmp_path, server, pins(body))
    assert exe == tmp_path / "cache" / "blender" / f"{V}-linux-x64" / TOP / "blender"
    assert exe.read_bytes().startswith(b"#!/bin/sh")
    assert server.requests == [URL]


def test_a_cached_build_is_not_downloaded_again(tmp_path):
    body = tar_xz()
    server = Server(body)
    assert get(tmp_path, server, pins(body)) == get(tmp_path, server, pins(body))
    assert len(server.requests) == 1


def test_a_wrong_hash_refuses_the_build_and_leaves_no_partial_cache(tmp_path):
    body = tar_xz()
    with pytest.raises(RenderUnavailable, match="sha256"):
        get(tmp_path, Server(body), pins(body, sha="0" * 64))
    assert list((tmp_path / "cache" / "blender").iterdir()) == []


def test_a_tampered_cache_marker_means_a_fresh_download(tmp_path):
    body = tar_xz()
    server = Server(body)
    get(tmp_path, server, pins(body))
    (tmp_path / "cache" / "blender" / f"{V}-linux-x64" / ".fleet-complete").write_text("0" * 64)
    get(tmp_path, server, pins(body))
    assert len(server.requests) == 2


def test_an_http_error_is_render_unavailable_and_leaves_nothing(tmp_path):
    with pytest.raises(RenderUnavailable, match="HTTP 404"):
        get(tmp_path, Server(b"", status=404), pins(b"x"))
    assert list((tmp_path / "cache" / "blender").iterdir()) == []


def test_a_url_off_the_official_site_is_refused_without_a_request(tmp_path):
    body = tar_xz()
    server = Server(body)
    with pytest.raises(RenderUnavailable, match="download.blender.org"):
        get(tmp_path, server, pins(body, url="https://evil.example/blender.tar.xz"))
    assert server.requests == []


def test_a_windows_zip_build_works_too(tmp_path):
    body = a_zip()
    p = {
        V: {"windows-x64": Build(ZIP_URL, hashlib.sha256(body).hexdigest(), ZIP_TOP, "blender.exe")}
    }
    exe = get(tmp_path, Server(body), p, key="windows-x64")
    assert exe.read_bytes() == b"MZ fake"


def test_an_unpinned_version_or_platform_is_render_unavailable(tmp_path):
    body = tar_xz()
    with pytest.raises(RenderUnavailable):
        ensure_blender(env(tmp_path), "1.0.0", Server(body).client(), pins(body), "linux-x64")
    with pytest.raises(RenderUnavailable):
        get(tmp_path, Server(body), pins(body), key="windows-x64")


def test_platform_keys():
    assert blender.platform_key("linux", "x86_64") == "linux-x64"
    assert blender.platform_key("win32", "AMD64") == "windows-x64"
    for system, machine in [("darwin", "arm64"), ("linux", "aarch64"), ("win32", "ARM64")]:
        with pytest.raises(RenderUnavailable):
            blender.platform_key(system, machine)


def test_render_unavailable_stops_a_single_runner_worker_like_a_missing_model_server():
    assert issubclass(RenderUnavailable, SystemExit)


def test_the_cache_is_fleet_cache_or_the_platform_cache_folder(tmp_path):
    assert cache_root({"FLEET_CACHE": str(tmp_path)}) == tmp_path
    assert cache_root({"LOCALAPPDATA": "L"}, windows=True) == Path("L") / "fleet"
    assert cache_root({"XDG_CACHE_HOME": "X"}, windows=False) == Path("X") / "fleet"
    assert cache_root({"HOME": "H"}, windows=False) == Path("H") / ".cache" / "fleet"


def test_only_a_pinned_version_is_accepted():
    assert blender.pinned_version("5.2.3") == "5.2.3"
    for unknown in ("5.1.0", "5.2", "5.2.4", ""):
        with pytest.raises(ValueError, match="5.2.3"):  # the message names what is pinned
            blender.pinned_version(unknown)
    assert blender.model_name("5.2.3") == "blender-5.2.3"


def test_the_pinned_table_is_complete_and_official():
    assert list(blender.PINS) == ["5.2.3"]  # a second version later is one more row
    assert blender.DEFAULT_VERSION == "5.2.3"
    for version, builds in blender.PINS.items():
        series = ".".join(version.split(".")[:2])
        assert set(builds) == {"linux-x64", "windows-x64"}
        for key, b in builds.items():
            name = f"blender-{version}-{key}"
            ext = ".zip" if key == "windows-x64" else ".tar.xz"
            assert b.url == f"https://download.blender.org/release/Blender{series}/{name}{ext}"
            assert re.fullmatch(r"[0-9a-f]{64}", b.sha256), (
                f"{name}: fill the sha256 from Task 1 Step 1"
            )
            assert (b.top, b.exe) == (name, "blender.exe" if key == "windows-x64" else "blender")
```

- [ ] **Step 4: Run them to verify they fail**

Run: `cd worker && uv run --python 3.11 pytest tests/test_render_extract.py tests/test_render_blender.py -q`
Expected: collection errors, `ModuleNotFoundError: No module named 'fleet_worker.render'`.

- [ ] **Step 5: Write the implementation**

`worker/src/fleet_worker/render/__init__.py`:

```python
"""Blender render jobs (ADR 0094): the pinned Blender, safe extraction, the input cache, the render runner."""
```

`worker/src/fleet_worker/render/paths.py`:

```python
"""Where render pieces are cached: FLEET_CACHE, else the platform's cache folder (ADR 0094)."""

import os
import sys
from collections.abc import Mapping
from pathlib import Path


def cache_root(env: Mapping[str, str] = os.environ, windows: bool | None = None) -> Path:
    """FLEET_CACHE if set; else %LOCALAPPDATA%\\fleet on Windows, $XDG_CACHE_HOME/fleet (default ~/.cache/fleet)
    elsewhere."""
    given = env.get("FLEET_CACHE", "").strip()
    if given:
        return Path(given)
    windows = sys.platform == "win32" if windows is None else windows
    home = Path(env.get("USERPROFILE" if windows else "HOME") or Path.home())
    if windows:
        return Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local") / "fleet"
    return Path(env.get("XDG_CACHE_HOME") or home / ".cache") / "fleet"
```

`worker/src/fleet_worker/render/extract.py`:

```python
"""Safe extraction (ADR 0094): a Blender build and a job's scene archive land only inside their folder.

Every entry is checked before anything is written: no absolute path, drive letter, backslash or `..`, and only
plain files and folders, plus, for a Blender build only, symbolic links that stay inside. Python's "data" filter
(3.11.4+) then extracts and checks each link again against what is already on disk, which also catches a chain of
links that a check on names alone would miss."""

import re
import stat
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

_DRIVE = re.compile(r"^[A-Za-z]:")


class UnsafeArchive(Exception):
    """An entry could write outside its folder, or is not a plain file or folder. Safe to print: no entry name."""


def check_name(name: str) -> PurePosixPath:
    if not name or name.startswith("/") or "\\" in name or _DRIVE.match(name) or "\x00" in name:
        raise UnsafeArchive("an entry with an absolute or non-portable path")
    path = PurePosixPath(name)
    if ".." in path.parts:
        raise UnsafeArchive("an entry with .. in its path")
    return path


def _link_stays_inside(member: PurePosixPath, target: str) -> bool:
    if not target or target.startswith("/") or "\\" in target or _DRIVE.match(target):
        return False
    parts = list(member.parent.parts)
    for part in PurePosixPath(target).parts:
        if part == "..":
            if not parts:
                return False
            parts.pop()
        elif part != ".":
            parts.append(part)
    return True


def extract_tar(archive: Path, dest: Path, *, links: bool) -> None:
    """Extract a tar (any compression) into dest. `links`: allow symbolic links that stay inside (Blender builds);
    a job archive allows none. Raises UnsafeArchive before writing anything for a refused entry."""
    if not hasattr(tarfile, "data_filter"):
        raise UnsafeArchive("this Python has no safe tar filter: use Python 3.11.4 or later")
    with tarfile.open(archive, "r:*") as tf:
        members = tf.getmembers()
        for m in members:
            path = check_name(m.name)
            if m.isfile() or m.isdir():
                continue
            if links and m.issym() and _link_stays_inside(path, m.linkname):
                continue
            raise UnsafeArchive(
                "an entry that is not a plain file or folder, or a link that leaves the folder"
            )
        dest.mkdir(parents=True, exist_ok=True)
        try:
            tf.extractall(dest, members=members, filter="data")
        except tarfile.FilterError:
            raise UnsafeArchive("a link that leaves the folder") from None


def extract_zip(archive: Path, dest: Path) -> None:
    """Extract a zip into dest; refuses unsafe names and link entries before writing anything."""
    with zipfile.ZipFile(archive) as zf:
        infos = zf.infolist()
        for info in infos:
            check_name(info.filename)
            if stat.S_ISLNK(info.external_attr >> 16):
                raise UnsafeArchive("a link in a zip archive")
        dest.mkdir(parents=True, exist_ok=True)
        for info in infos:
            zf.extract(info, dest)
```

`worker/src/fleet_worker/render/blender.py` (put the two Step 1 hashes in the `_builds(...)` call; the last test fails until both are real):

```python
"""The pinned Blender builds (ADR 0094): downloaded once per machine, sha256-checked, extracted safely, cached.

PINS is the pin table: per full version, per platform, the official portable archive's URL and its sha256, copied
from the `.sha256` file download.blender.org publishes beside the archives. A job's model is `blender-<version>`,
so a new pin is a new model and a new result key: results from another Blender are never served from the cache.
One row today (5.2.3, the version the first user's pipeline needs); a second version is one more row."""

import hashlib
import os
import platform
import secrets
import shutil
import sys
import tarfile
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import httpx

from .extract import UnsafeArchive, extract_tar, extract_zip
from .paths import cache_root

OFFICIAL = "https://download.blender.org/release/"
MARKER = ".fleet-complete"  # written last, holding the archive's sha256: a folder without it is never used
DEFAULT_VERSION = "5.2.3"


@dataclass(frozen=True)
class Build:
    url: str
    sha256: str
    top: str  # the archive's top folder
    exe: str  # the binary inside it


def _builds(version: str, linux_sha256: str, windows_sha256: str) -> dict[str, Build]:
    series = ".".join(version.split(".")[:2])
    base = f"{OFFICIAL}Blender{series}/blender-{version}"
    return {
        "linux-x64": Build(
            f"{base}-linux-x64.tar.xz", linux_sha256, f"blender-{version}-linux-x64", "blender"
        ),
        "windows-x64": Build(
            f"{base}-windows-x64.zip",
            windows_sha256,
            f"blender-{version}-windows-x64",
            "blender.exe",
        ),
    }


# Task 1 Step 1: the hashes from blender-5.2.3.sha256, checked against the downloaded archives.
PINS: dict[str, dict[str, Build]] = {
    "5.2.3": _builds(
        "5.2.3",
        linux_sha256="sha256 of blender-5.2.3-linux-x64.tar.xz from Step 1",
        windows_sha256="sha256 of blender-5.2.3-windows-x64.zip from Step 1",
    ),
}


class RenderUnavailable(SystemExit):
    """This machine cannot render with this build: no build for its platform or version, or the download failed or
    did not match its pin. A SystemExit, like smoke.ModelServerUnavailable: a worker running only `render` stops
    with the message; a runner list drops `render` with one log line (cli.build_runner)."""


def model_name(version: str) -> str:
    return f"blender-{version}"


def pinned_version(version: str) -> str:
    """`version` if it is pinned. ValueError names the pinned versions (fleet-render submit --blender)."""
    if version not in PINS:
        raise ValueError(f"no pinned Blender {version!r}; pinned: {', '.join(sorted(PINS))}")
    return version


def platform_key(system: str = sys.platform, machine: str | None = None) -> str:
    machine = (machine or platform.machine()).lower()
    if machine in ("x86_64", "amd64"):
        if system.startswith("linux"):
            return "linux-x64"
        if system == "win32":
            return "windows-x64"
    raise RenderUnavailable(
        f"fleet-worker: no pinned Blender build for {system}/{machine}; render is off"
    )


def _download(http: httpx.Client, url: str, dest: Path) -> str:
    if not url.startswith(OFFICIAL):
        raise RenderUnavailable(
            "fleet-worker: a Blender URL not on download.blender.org; render is off"
        )
    digest = hashlib.sha256()
    try:
        with http.stream("GET", url, follow_redirects=True) as r:
            if r.status_code != 200 or r.url.scheme != "https":
                raise RenderUnavailable(
                    f"fleet-worker: Blender download failed (HTTP {r.status_code})"
                )
            with dest.open("wb") as out:
                for chunk in r.iter_bytes(1 << 20):
                    digest.update(chunk)
                    out.write(chunk)
    except httpx.HTTPError as e:
        raise RenderUnavailable(
            f"fleet-worker: Blender download failed ({type(e).__name__})"
        ) from None
    return digest.hexdigest()


def _complete(folder: Path, sha256: str, exe: Path) -> bool:
    marker = folder / MARKER
    return (
        marker.is_file() and marker.read_text(encoding="ascii").strip() == sha256 and exe.is_file()
    )


def ensure_blender(
    env: Mapping[str, str] = os.environ,
    version: str | None = None,
    http: httpx.Client | None = None,
    pins: Mapping[str, Mapping[str, Build]] | None = None,
    key: str | None = None,
) -> Path:
    """The Blender binary of `version` (default: DEFAULT_VERSION) for this platform, downloading and extracting it
    into <cache>/blender/<version>-<platform>/ the first time. Raises RenderUnavailable; leaves no partial folder."""
    pins = PINS if pins is None else pins
    version = DEFAULT_VERSION if version is None else version
    key = platform_key() if key is None else key
    build = pins.get(version, {}).get(key)
    if build is None:
        raise RenderUnavailable(
            f"fleet-worker: no pinned Blender {version} for {key}; render is off"
        )
    root = cache_root(env) / "blender"
    final = root / f"{version}-{key}"
    exe = final / build.top / build.exe
    if _complete(final, build.sha256, exe):
        return exe
    root.mkdir(parents=True, exist_ok=True)
    tag = secrets.token_hex(4)
    part, work = root / f".download-{tag}.part", root / f".extract-{tag}"
    own = http is None
    http = http or httpx.Client(timeout=httpx.Timeout(30.0, read=300.0))
    try:
        if _download(http, build.url, part) != build.sha256:
            raise RenderUnavailable(
                f"fleet-worker: the Blender {version} download does not match its pinned sha256; render is off"
            )
        try:
            if build.url.endswith(".zip"):
                extract_zip(part, work)
            else:
                extract_tar(part, work, links=True)
        except (UnsafeArchive, tarfile.TarError, zipfile.BadZipFile) as e:
            raise RenderUnavailable(
                f"fleet-worker: the Blender archive was refused ({type(e).__name__})"
            ) from None
        if not (work / build.top / build.exe).is_file():
            raise RenderUnavailable(
                f"fleet-worker: the Blender archive has no {build.top}/{build.exe}"
            )
        (work / MARKER).write_text(build.sha256, encoding="ascii")
        if final.exists() and not _complete(final, build.sha256, exe):
            shutil.rmtree(final)  # a marker that does not match: never trusted
        try:
            os.replace(work, final)
        except OSError:
            if not _complete(
                final, build.sha256, exe
            ):  # another worker here finished first: use its copy
                raise
    finally:
        part.unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)
        if own:
            http.close()
    return exe
```

In `worker/pyproject.toml`, under `[project.optional-dependencies]` after `pass1 = [...]`:

```toml
# Render jobs (ADR 0094): no third-party package. The worker downloads a pinned Blender itself
# (fleet_worker.render.blender); the extra names the feature, so `pip install fleet-worker[render]` reads the same
# on every machine.
render = []
```

Then refresh the two locks that list the worker: `cd worker && uv lock` and `cd broker && uv lock`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `cd worker && uv run --python 3.11 pytest tests/test_render_extract.py tests/test_render_blender.py -q`
Expected: all pass (the Linux-link test skips on Windows).

- [ ] **Step 7: Mutation checks (the guards are what matter here)**

```bash
uv run --no-project scripts/mutate.py worker/src/fleet_worker/render/extract.py 'if ".." in path.parts:' 'if False:' --pkg worker -- tests/test_render_extract.py -q
uv run --no-project scripts/mutate.py worker/src/fleet_worker/render/blender.py 'if _download(http, build.url, part) != build.sha256:' 'if False:' --pkg worker -- tests/test_render_blender.py -q
```
Expected: `CAUGHT` for both.

- [ ] **Step 8: Commit**

```bash
git add worker/src/fleet_worker/render worker/tests/test_render_extract.py worker/tests/test_render_blender.py worker/pyproject.toml worker/uv.lock broker/uv.lock
git commit -m "feat(render): pinned Blender 5.2.3 builds with safe extraction (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Context for runners that fetch their own input

**Files:**
- Modify: `worker/src/fleet_worker/url_store.py:118-149` (`_download_and_hash` keeps bytes on request), add `fetch_context` after `fetch_input_to` (`:151-172`)
- Modify: `worker/src/fleet_worker/loop.py:299-305` (the `wants_input` branch)
- Test: `worker/tests/test_fetch_context.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `UrlStore.fetch_context() -> bytes` (verified against `job.context_sha256`; raises `InputMissing`, `InputMismatch`, or `JobFailed("bad_input", ..., retryable=False)` for a 404 or an oversize context); `url_store.MAX_CONTEXT_BYTES = 64 * 1024`; a runner with `wants_input = True` and `wants_context = True` is called as `runner(job, keepalive, fetch_input=..., fetch_context=...)`.

- [ ] **Step 1: Write the failing tests**

`worker/tests/test_fetch_context.py`:

```python
"""A runner that downloads its own input can read the job's context too (render chunks, ADR 0094). Pass 1, which
has no context, is called exactly as before."""

import httpx
import pytest
from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker import url_store
from fleet_worker.loop import InputMismatch, InputMissing, JobFailed, Worker
from fleet_worker.url_store import UrlStore
from test_url_store import CONTEXT, CTX_URL, HOST, JOB_CTX, FakeS3, FakeUploadBroker, lease, store


class UrlAndMemory:
    """The real UrlStore's fetch methods, with the in-memory result store behind it."""

    def __init__(self, url, mem):
        self.fetch_input_to, self.fetch_inputs = url.fetch_input_to, url.fetch_inputs
        self.fetch_context = url.fetch_context
        self.exists, self.put = mem.exists, mem.put


def ctx_store(s3):
    return store(s3, lse=lease(JOB_CTX, context_url=CTX_URL))


def test_fetch_context_returns_the_verified_bytes():
    s3 = FakeS3()
    assert ctx_store(s3).fetch_context() == CONTEXT
    assert [str(r.url) for r in s3.requests] == [CTX_URL]


def test_fetch_context_refuses_bytes_with_the_wrong_hash():
    with pytest.raises(InputMismatch):
        ctx_store(FakeS3(objects={CTX_URL: b"another story"})).fetch_context()


def test_a_job_without_a_context_has_none_to_fetch():
    with pytest.raises(InputMissing):
        store(FakeS3()).fetch_context()


def test_a_context_over_its_cap_is_bad_input(monkeypatch):
    monkeypatch.setattr(url_store, "MAX_CONTEXT_BYTES", 4)
    with pytest.raises(JobFailed) as e:
        ctx_store(FakeS3()).fetch_context()
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


class Cut(httpx.SyncByteStream):
    def __iter__(self):
        yield CONTEXT[:5]
        raise httpx.ReadError("cut")


def test_a_retried_context_download_starts_its_bytes_again():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(200, stream=Cut())
        return httpx.Response(200, content=CONTEXT)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    s = UrlStore(
        FakeUploadBroker(), lease(JOB_CTX, context_url=CTX_URL), http, HOST,
        sleep=lambda s: None, rng=lambda: 0.0,
    )  # fmt: skip
    assert s.fetch_context() == CONTEXT


def test_a_runner_that_wants_context_gets_fetch_context():
    s3, seen = FakeS3(), []

    def runner(job, keepalive, fetch_input=None, fetch_context=None):
        seen.append(fetch_context())
        return b"r"

    runner.wants_input = runner.wants_context = True
    declares(runner, "v1")
    clock, mem = FakeClock(), FakeStore()
    lse = lease(JOB_CTX, context_url=CTX_URL)
    worker = Worker(
        FakeBroker([lse], mem, clock), mem, runner, clock,
        url_store=lambda l: UrlAndMemory(store(s3, lse=l), mem),
    )  # fmt: skip
    assert worker.run_once() == "ran"
    assert seen == [CONTEXT]


def test_a_runner_that_wants_input_only_is_called_without_fetch_context():
    def runner(
        job, keepalive, fetch_input=None
    ):  # pass 1's signature: an extra keyword would be a TypeError
        return b"r"

    runner.wants_input = True
    declares(runner, "v1")
    clock, mem = FakeClock(), FakeStore()
    lse = lease(JOB_CTX, context_url=CTX_URL)
    worker = Worker(
        FakeBroker([lse], mem, clock), mem, runner, clock,
        url_store=lambda l: UrlAndMemory(store(FakeS3(), lse=l), mem),
    )  # fmt: skip
    assert worker.run_once() == "ran"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd worker && uv run --python 3.11 pytest tests/test_fetch_context.py -q`
Expected: FAIL with `AttributeError: 'UrlStore' object has no attribute 'fetch_context'`.

- [ ] **Step 3: Implement**

In `url_store.py`, after `MAX_INPUT_BYTES` (`:51`):

```python
# A render chunk's context is a few hundred bytes of JSON; anything near this is not one (ADR 0094).
MAX_CONTEXT_BYTES = 64 * 1024
```

Change `_download_and_hash` (`:118-149`) to take a `keep` list: signature

```python
    def _download_and_hash(
        self,
        url: str,
        what: str,
        dest: Path | None = None,
        max_bytes: int | None = None,
        keep: list[bytes] | None = None,
    ) -> str:
        """Stream the object and return its SHA-256; with `dest`, also write it there (restarted
        from empty on every attempt); with `keep`, also collect its bytes there (emptied first, for the
        same reason). With `max_bytes`, stop at the first byte over it."""
        check_url(url, self.results_host)
        if keep is not None:
            keep.clear()
```

and inside the chunk loop, after `digest.update(chunk)`:

```python
                    if keep is not None:
                        keep.append(chunk)
```

Add after `fetch_input_to`:

```python
    def fetch_context(self) -> bytes:
        """Download the job's context, check its hash and return it, for a runner that fetches its own input
        and also needs the context (a render chunk, ADR 0094). Raises InputMissing / InputMismatch, or JobFailed
        bad_input for a context that is gone or over MAX_CONTEXT_BYTES."""
        job, url = self.lease.job, self.lease.context_url
        if job.context_sha256 is None or url is None:
            raise InputMissing(f"{job.job_id}: the job has no context to fetch")
        held: list[bytes] = []
        try:
            got = retry_transient(
                lambda: self._download_and_hash(url, "context", None, MAX_CONTEXT_BYTES, held),
                self._sleep,
                self._rng,
            )
        except InputGone:
            raise JobFailed("bad_input", "context gone (HTTP 404)", retryable=False) from None
        except InputTooLarge:
            raise JobFailed("bad_input", "context over the size cap", retryable=False) from None
        if got != job.context_sha256:
            raise InputMismatch(
                f"{job.job_id}: the downloaded context does not hash to the job's context_sha256"
            )
        return b"".join(held)
```

In `loop.py`, replace lines `299-305` (the `wants_input` branch) with:

```python
            if getattr(self.runner, "wants_input", False):
                # The runner needs the input as a file (pass 1 decodes an mp4) and owns its
                # lifetime: it asks for the download, which still checks the hash. None when the
                # store has no input to give (the local DirStore): the runner then refuses.
                extra = {"fetch_input": getattr(store, "fetch_input_to", None)}
                if getattr(self.runner, "wants_context", False):
                    # Such a runner reads the job's context through the store too (a render chunk,
                    # ADR 0094). Pass 1 has none and is called exactly as before.
                    extra["fetch_context"] = getattr(store, "fetch_context", None)
                result = self.runner(job, self.keepalive, **extra)
```

- [ ] **Step 4: Run the narrow tests, then the worker's loop and store tests**

Run: `cd worker && uv run --python 3.11 pytest tests/test_fetch_context.py tests/test_url_store.py tests/test_input_to_runner.py tests/test_loop.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add worker/src/fleet_worker/url_store.py worker/src/fleet_worker/loop.py worker/tests/test_fetch_context.py
git commit -m "feat(worker): context fetch for runners that download their own input (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Input cache

**Files:**
- Create: `worker/src/fleet_worker/render/input_cache.py`
- Test: `worker/tests/test_render_input_cache.py`

**Interfaces:**
- Consumes: `loop.InputMismatch` (`loop.py:90`).
- Produces: `InputCache(root: Path, max_bytes: int = DEFAULT_MAX_BYTES)` with `get(sha256: str, fetch: Callable[[Path], None]) -> Path`; `DEFAULT_MAX_BYTES = 5 * 1024**3`; `max_bytes_from_env(env: Mapping[str, str]) -> int` (reads `FLEET_INPUT_CACHE_GB`, raises `SystemExit` on a bad value).

- [ ] **Step 1: Write the failing tests**

`worker/tests/test_render_input_cache.py`:

```python
"""Job inputs cached by sha256 (ADR 0094 amendment): a machine taking several chunks of one scene downloads its
archive once. Every reuse is hash-checked; the least recently used go first past the cap."""

import hashlib
import os

import pytest
from fleet_worker.loop import InputMismatch
from fleet_worker.render.input_cache import DEFAULT_MAX_BYTES, InputCache, max_bytes_from_env

DATA = b"a packed scene"
SHA = hashlib.sha256(DATA).hexdigest()


class Source:
    def __init__(self, data: bytes = DATA) -> None:
        self.data, self.calls = data, 0

    def __call__(self, dest) -> None:
        self.calls += 1
        dest.write_bytes(self.data)


def test_a_second_job_with_the_same_input_does_not_download_again(tmp_path):
    cache, src = InputCache(tmp_path), Source()
    first, second = cache.get(SHA, src), cache.get(SHA, src)
    assert first == second and first.read_bytes() == DATA
    assert src.calls == 1


def test_a_corrupted_entry_is_downloaded_again(tmp_path):
    cache, src = InputCache(tmp_path), Source()
    cache.get(SHA, src).write_bytes(b"bit rot")
    assert cache.get(SHA, src).read_bytes() == DATA
    assert src.calls == 2


def test_bytes_that_do_not_match_are_never_cached(tmp_path):
    with pytest.raises(InputMismatch):
        InputCache(tmp_path).get(SHA, Source(b"something else"))
    assert list(tmp_path.iterdir()) == []


def test_a_failed_download_leaves_no_partial_file(tmp_path):
    def broken(dest):
        dest.write_bytes(b"half")
        raise OSError("cut")

    with pytest.raises(OSError):
        InputCache(tmp_path).get(SHA, broken)
    assert list(tmp_path.iterdir()) == []


def test_the_least_recently_used_inputs_go_first_past_the_cap(tmp_path):
    blobs = [bytes([i]) * 10 for i in range(3)]
    shas = [hashlib.sha256(b).hexdigest() for b in blobs]
    cache = InputCache(tmp_path, max_bytes=25)
    cache.get(shas[0], Source(blobs[0]))
    os.utime(tmp_path / shas[0], (1, 1))
    cache.get(shas[1], Source(blobs[1]))
    os.utime(tmp_path / shas[1], (2, 2))
    cache.get(shas[0], Source(blobs[0]))  # a hit: now the most recently used
    cache.get(shas[2], Source(blobs[2]))  # 30 bytes > 25: the oldest, shas[1], goes
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([shas[0], shas[2]])


def test_the_input_just_fetched_stays_even_over_the_cap(tmp_path):
    assert InputCache(tmp_path, max_bytes=1).get(SHA, Source()).is_file()


@pytest.mark.parametrize("name", ["../x", "A" * 64, "a" * 63])
def test_only_a_sha256_names_an_entry(tmp_path, name):
    with pytest.raises(ValueError):
        InputCache(tmp_path).get(name, Source())


def test_the_cap_comes_from_fleet_input_cache_gb():
    assert max_bytes_from_env({}) == DEFAULT_MAX_BYTES == 5 * 1024**3
    assert max_bytes_from_env({"FLEET_INPUT_CACHE_GB": "2"}) == 2 * 1024**3
    for bad in ("0", "-1", "1.5", "x"):
        with pytest.raises(SystemExit, match="FLEET_INPUT_CACHE_GB"):
            max_bytes_from_env({"FLEET_INPUT_CACHE_GB": bad})
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd worker && uv run --python 3.11 pytest tests/test_render_input_cache.py -q`
Expected: `ModuleNotFoundError: No module named 'fleet_worker.render.input_cache'`.

- [ ] **Step 3: Implement**

`worker/src/fleet_worker/render/input_cache.py`:

```python
"""Job inputs cached by sha256 (ADR 0094 amendment, 2026-12-07): a machine that takes several chunks of one scene
downloads its archive once.

Only `open` render archives come through here. Footage is never cached: pass 1 deletes its clip at once (Q157).
An entry is re-hashed on every reuse (a 200 MiB archive hashes in well under a second) and downloaded again if it
does not match. Past the cap, the least recently used entries go first (a hit refreshes its time); the entry just
fetched always stays, so one archive bigger than the cap still renders."""

import hashlib
import logging
import os
import re
import secrets
from collections.abc import Callable, Mapping
from pathlib import Path

from ..loop import InputMismatch

log = logging.getLogger(__name__)
DEFAULT_MAX_BYTES = 5 * 1024**3
_HEX = re.compile(r"[0-9a-f]{64}")


def max_bytes_from_env(env: Mapping[str, str]) -> int:
    raw = env.get("FLEET_INPUT_CACHE_GB", "").strip()
    if not raw:
        return DEFAULT_MAX_BYTES
    if not (raw.isascii() and raw.isdigit()) or int(raw) < 1:
        raise SystemExit(
            f"fleet-worker: FLEET_INPUT_CACHE_GB must be a whole number of 1 or more, not {raw!r}"
        )
    return int(raw) * 1024**3


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class InputCache:
    def __init__(self, root: Path, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.root, self.max_bytes = Path(root), max_bytes

    def get(self, sha256: str, fetch: Callable[[Path], None]) -> Path:
        """The cached file holding the input `sha256`; `fetch(dest)` downloads it when it is absent or corrupt."""
        if not _HEX.fullmatch(sha256):
            raise ValueError("an input cache entry is named by a lowercase sha256")
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / sha256
        if path.is_file():
            if _sha256_file(path) == sha256:
                os.utime(path)  # most recently used
                return path
            log.warning("a cached input failed its hash check; downloading it again")
            path.unlink(missing_ok=True)
        part = self.root / f".{sha256}.{secrets.token_hex(4)}.part"
        try:
            fetch(part)
            if _sha256_file(part) != sha256:
                raise InputMismatch("the fetched input does not hash to its sha256")
            os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)
        self._evict(keep=path)
        return path

    def _evict(self, keep: Path) -> None:
        entries = []
        for p in self.root.iterdir():
            if _HEX.fullmatch(p.name) and p.is_file():
                try:
                    st = p.stat()
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, p))
        total = sum(size for _, size, _ in entries)
        for _, size, p in sorted(entries):
            if total <= self.max_bytes:
                break
            if p == keep:
                continue
            try:
                p.unlink()
                total -= size
            except (
                OSError
            ):  # in use by another worker on this machine (Windows): try again next time
                pass
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd worker && uv run --python 3.11 pytest tests/test_render_input_cache.py -q`
Expected: all pass.

- [ ] **Step 5: Mutation check**

```bash
uv run --no-project scripts/mutate.py worker/src/fleet_worker/render/input_cache.py 'if _sha256_file(path) == sha256:' 'if True:' --pkg worker -- tests/test_render_input_cache.py -q
```
Expected: `CAUGHT`.

- [ ] **Step 6: Commit**

```bash
git add worker/src/fleet_worker/render/input_cache.py worker/tests/test_render_input_cache.py
git commit -m "feat(render): input cache by sha256, verified on reuse, LRU-capped (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: The render runner

**Files:**
- Create: `worker/src/fleet_worker/render/chunk.py`, `worker/src/fleet_worker/render/runner.py`
- Create: `worker/tests/fake_blender.py` (a stand-in executable, run as `python fake_blender.py ...`)
- Test: `worker/tests/test_render_chunk.py`, `worker/tests/test_render_runner.py`

**Interfaces:**
- Consumes: `extract.extract_tar`, `extract.UnsafeArchive`, `blender.model_name`, `blender.RenderUnavailable` (Task 1); `InputCache` (Task 3); the `wants_context` call shape (Task 2); `loop.JobFailed` (`loop.py:113-126`), `protocol.Job` (`protocol.py:36-48`).
- Produces:
  - `chunk.PROMPT_VERSION = "blender-v1"`, `CONTEXT_SCHEMA = "render-chunk-v1"`, `RESULT_SCHEMA = "render-result-v1"`, `MAX_FRAMES = 500`, `MAX_FRAME = 99_999`, `MAX_RESULT_BYTES = 512 * 1024**2`
  - `chunk.Chunk(start: int, end: int, blend: str, scene: str | None = None)`; `chunk.BadChunk(ValueError)`; `parse_chunk(raw: bytes) -> Chunk`; `encode_chunk(c: Chunk) -> bytes`; `split_frames(first: int, last: int, size: int) -> list[tuple[int, int]]`; `check_blend_path(s) -> str`; `check_scene_name(s) -> str`
  - `runner.make_render(provision: Callable[[str], Sequence[str]], versions: Sequence[str], cache: InputCache, *, clock=time.monotonic, limit_seconds: float = JOB_TIME_LIMIT_SECONDS, force_cpu: bool = False) -> Runner` (attributes `prompt_versions`, `models`, `wants_input`, `wants_context`); `provision(version)` returns the command that starts that Blender.
  - `runner.write_result_zip(frames: list[tuple[int, Path]], manifest: dict, dest: Path) -> None`; `runner.blender_args(blend: Path, out: Path, chunk: Chunk) -> list[str]`; `runner.DEVICE_EXPR: str`

- [ ] **Step 1: Write the failing chunk tests**

`worker/tests/test_render_chunk.py`:

```python
"""The render chunk context (render-chunk-v1, ADR 0094): what one blender-v1 job renders."""

import json

import pytest
from fleet_worker.render.chunk import (
    MAX_FRAMES, BadChunk, Chunk, check_scene_name, encode_chunk, parse_chunk, split_frames,
)  # fmt: skip


def raw(**over) -> bytes:
    doc = {"schema": "render-chunk-v1", "start": 1, "end": 10, "blend": "scene.blend"} | over
    return json.dumps({k: v for k, v in doc.items() if v is not ...}).encode()


def test_a_valid_context_parses():
    assert parse_chunk(raw()) == Chunk(1, 10, "scene.blend")
    assert parse_chunk(raw(scene="Overlay")) == Chunk(1, 10, "scene.blend", "Overlay")


def test_encoding_is_canonical_so_one_range_has_one_hash():
    assert encode_chunk(Chunk(1, 10, "scene.blend")) == (
        b'{"blend":"scene.blend","end":10,"schema":"render-chunk-v1","start":1}'
    )
    assert encode_chunk(Chunk(1, 10, "scene.blend", "Overlay")) == (
        b'{"blend":"scene.blend","end":10,"scene":"Overlay","schema":"render-chunk-v1","start":1}'
    )
    for c in (Chunk(5, 9, "a/b.blend"), Chunk(0, 0, "x.blend", "S 1")):
        assert parse_chunk(encode_chunk(c)) == c


@pytest.mark.parametrize(
    "over",
    [
        {"start": -1}, {"start": 11}, {"end": 1 + MAX_FRAMES}, {"start": True}, {"end": "10"},
        {"start": 99_999, "end": 100_000}, {"schema": "render-chunk-v2"}, {"extra": 1}, {"blend": ...},
    ],
)  # fmt: skip
def test_bad_ranges_and_fields_are_refused(over):
    with pytest.raises(BadChunk):
        parse_chunk(raw(**over))


@pytest.mark.parametrize(
    "blend",
    [
        "../x.blend",
        "/abs.blend",
        "C:/x.blend",
        "a\\b.blend",
        "scene.txt",
        "",
        "a//b.blend",
        "./x.blend",
    ],
)
def test_a_blend_path_outside_the_archive_is_refused(blend):
    with pytest.raises(BadChunk):
        parse_chunk(raw(blend=blend))


@pytest.mark.parametrize("scene", ["", "-P evil.py", "a/b", "a\\b", "x" * 64, "tab\there", 3])
def test_a_scene_that_is_not_a_plain_name_is_refused(scene):
    with pytest.raises(BadChunk):
        parse_chunk(raw(scene=scene))
    with pytest.raises(BadChunk):
        check_scene_name(scene)


def test_not_json_is_refused():
    with pytest.raises(BadChunk):
        parse_chunk(b"\xff")


def test_frames_split_into_chunks():
    assert split_frames(1, 25, 10) == [(1, 10), (11, 20), (21, 25)]
    assert split_frames(5, 5, 10) == [(5, 5)]


@pytest.mark.parametrize("args", [(10, 1, 5), (1, 10, 0), (1, 10, MAX_FRAMES + 1), (-1, 5, 2)])
def test_bad_splits_are_refused(args):
    with pytest.raises(ValueError):
        split_frames(*args)
```

- [ ] **Step 2: Write the fake Blender and the failing runner tests**

`worker/tests/fake_blender.py`:

```python
"""Stands in for the blender executable in the render runner's tests: reads the arguments the runner passes and
acts out FAKE_BLENDER_MODE (ok, fail, gpu-fails, hang, movie, skip:N, empty:N). With FAKE_BLENDER_RECORD set, each
call appends {"args", "env"} (env: variable names only) to that file."""

import json
import os
import sys
import time
from pathlib import Path

args = sys.argv[1:]
mode = os.environ.get("FAKE_BLENDER_MODE", "ok")
record = os.environ.get("FAKE_BLENDER_RECORD")
if record:
    with open(record, "a", encoding="utf-8") as f:
        f.write(json.dumps({"args": args, "env": sorted(os.environ)}) + "\n")

device = (
    "CPU"
    if os.environ.get("FLEET_RENDER_FORCE_CPU") == "1"
    else os.environ.get("FAKE_BLENDER_DEVICE", "CPU")
)
print("Blender (fake)")
print(f"FLEET_DEVICE={device}", flush=True)
if mode == "fail" or (mode == "gpu-fails" and device != "CPU"):
    print("Error: fake failure", flush=True)
    sys.exit(1)
if mode == "hang":
    time.sleep(60)

pattern = Path(args[args.index("-o") + 1])
start, end = int(args[args.index("-s") + 1]), int(args[args.index("-e") + 1])
pattern.parent.mkdir(parents=True, exist_ok=True)
prefix = pattern.name.replace("#####", "")
if mode == "movie":
    (pattern.parent / f"{prefix}{start:05d}-{end:05d}.mp4").write_bytes(b"movie")
    sys.exit(0)
for n in range(start, end + 1):
    if mode == f"skip:{n}":
        continue
    body = b"" if mode == f"empty:{n}" else f"frame {n}".encode()
    (pattern.parent / f"{prefix}{n:05d}.png").write_bytes(body)
sys.exit(0)
```

`worker/tests/test_render_runner.py`:

```python
"""The render runner (blender-v1, ADR 0094), against a fake blender executable."""

import hashlib
import io
import json
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.protocol import Job
from fleet_worker.render import runner as render_runner
from fleet_worker.render.blender import RenderUnavailable
from fleet_worker.render.chunk import Chunk, encode_chunk
from fleet_worker.render.input_cache import InputCache
from fleet_worker.render.runner import make_render

FAKE = Path(__file__).with_name("fake_blender.py")
VERSIONS = ["9.8.1", "9.9.9"]
MODEL = "blender-9.9.9"


def scene_tar(entries=None) -> bytes:
    entries = [("scene.blend", b"BLENDER-fake")] if entries is None else entries
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Setup:
    def __init__(self, tmp_path, archive=None, chunk=Chunk(1, 3, "scene.blend"), model=MODEL, **kw):
        self.archive = scene_tar() if archive is None else archive
        self.ctx = encode_chunk(chunk)
        self.job = Job("j1", sha(self.archive), model, "blender-v1", sha(self.ctx))
        self.fetches, self.provisioned = 0, []
        self.runner = make_render(self.provision, VERSIONS, InputCache(tmp_path / "cache"), **kw)

    def provision(self, version):
        self.provisioned.append(version)
        return [sys.executable, str(FAKE)]

    def fetch_input(self, dest: Path) -> None:
        self.fetches += 1
        dest.write_bytes(self.archive)

    def __call__(self, job=None) -> bytes:
        return self.runner(
            job or self.job,
            lambda: None,
            fetch_input=self.fetch_input,
            fetch_context=lambda: self.ctx,
        )


def unzip(raw: bytes):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        frames = {n: z.read(n) for n in z.namelist() if n.startswith("frames/")}
        return json.loads(z.read("manifest.json")), frames


@pytest.fixture(autouse=True)
def fake_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "ok")
    monkeypatch.setenv("FAKE_BLENDER_RECORD", str(tmp_path / "calls.jsonl"))


def calls(tmp_path) -> list[dict]:
    path = tmp_path / "calls.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def failure(tmp_path, **kw) -> JobFailed:
    with pytest.raises(JobFailed) as e:
        Setup(tmp_path, **kw)()
    return e.value


def test_the_runner_declares_its_kind_every_pinned_version_and_its_wants(tmp_path):
    runner = Setup(tmp_path).runner
    assert runner.prompt_versions == {"blender-v1"}
    assert runner.models == {"blender-9.8.1", "blender-9.9.9"}
    assert runner.wants_input is True and runner.wants_context is True


def test_a_chunk_renders_every_frame_into_a_zip_with_a_manifest(tmp_path):
    manifest, frames = unzip(Setup(tmp_path)())
    assert sorted(frames) == [f"frames/frame_0000{n}.png" for n in (1, 2, 3)]
    assert [f["frame"] for f in manifest["frames"]] == [1, 2, 3]
    for f in manifest["frames"]:
        assert f["sha256"] == sha(frames[f"frames/{f['file']}"])
    assert (manifest["schema"], manifest["blender"], manifest["device"]) == (
        "render-result-v1",
        "9.9.9",
        "CPU",
    )
    assert (manifest["start"], manifest["end"]) == (1, 3)


def test_the_jobs_model_selects_the_blender_version(tmp_path):
    s = Setup(tmp_path, model="blender-9.8.1")
    assert unzip(s())[0]["blender"] == "9.8.1"
    assert s.provisioned == ["9.8.1"]


def test_a_model_this_worker_has_no_pin_for_is_left_for_another_worker(tmp_path):
    f = failure(tmp_path, model="blender-0.0.1")
    assert (f.reason, f.retryable) == ("model_error", True)


def test_a_version_that_cannot_be_provisioned_fails_the_job_not_the_worker(tmp_path):
    s = Setup(tmp_path)

    def broken(version):
        raise RenderUnavailable("fleet-worker: Blender download failed (HTTP 503)")

    s.runner = make_render(broken, VERSIONS, InputCache(tmp_path / "cache"))
    with pytest.raises(JobFailed) as e:
        s()
    assert (e.value.reason, e.value.retryable) == ("model_error", True)


def test_blender_runs_headless_with_scripts_off_and_renders_last(tmp_path):
    Setup(tmp_path)()
    (only,) = calls(tmp_path)
    args = only["args"]
    assert args[:4] == ["-b", "-noaudio", "--factory-startup", "-Y"]
    assert args[4].endswith("scene.blend")
    assert args[5] == "--python-expr" and "FLEET_DEVICE=" in args[6]
    assert (args[args.index("-s") + 1], args[args.index("-e") + 1]) == ("1", "3")
    assert "-S" not in args
    assert args[-1] == "-a"


def test_a_named_scene_is_selected_before_the_output_and_range(tmp_path):
    Setup(tmp_path, chunk=Chunk(1, 3, "scene.blend", "Overlay"))()
    args = calls(tmp_path)[0]["args"]
    assert args[args.index("-S") + 1] == "Overlay"
    assert (
        args.index("-S") < args.index("-o") < args.index("-s") < args.index("-e") < args.index("-a")
    )


def test_the_worker_token_never_reaches_blender(tmp_path, monkeypatch):
    monkeypatch.setenv("FLEET_WORKER_TOKEN", "test-token-not-a-secret")
    Setup(tmp_path)()
    assert not [k for k in calls(tmp_path)[0]["env"] if k.startswith("FLEET_")]


def test_a_failed_gpu_render_is_run_again_on_the_cpu(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "gpu-fails")
    monkeypatch.setenv("FAKE_BLENDER_DEVICE", "HIP")
    manifest, _ = unzip(Setup(tmp_path)())
    assert manifest["device"] == "CPU"
    first, second = calls(tmp_path)
    assert (
        "FLEET_RENDER_FORCE_CPU" not in first["env"] and "FLEET_RENDER_FORCE_CPU" in second["env"]
    )


def test_force_cpu_renders_on_the_cpu_from_the_start(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_DEVICE", "HIP")
    assert unzip(Setup(tmp_path, force_cpu=True)())[0]["device"] == "CPU"
    assert len(calls(tmp_path)) == 1


def test_a_nonzero_exit_on_the_cpu_reports_the_exit_code_and_logs_the_tail(
    tmp_path, monkeypatch, caplog
):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "fail")
    f = failure(tmp_path)
    assert (f.reason, f.detail, f.retryable) == ("model_error", "blender exit 1", True)
    assert "blender: Error: fake failure" in caplog.text
    assert len(calls(tmp_path)) == 1  # the CPU already failed: no second run


@pytest.mark.parametrize(
    "mode, detail", [("skip:2", "frame 2: 0 files"), ("empty:3", "frame 3 is empty")]
)
def test_a_missing_or_empty_frame_fails_the_job(tmp_path, monkeypatch, mode, detail):
    monkeypatch.setenv("FAKE_BLENDER_MODE", mode)
    f = failure(tmp_path)
    assert (f.reason, f.detail, f.retryable) == ("bad_output", detail, True)


def test_a_blend_that_writes_a_movie_is_bad_input_and_not_retried(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "movie")
    f = failure(tmp_path)
    assert (f.reason, f.retryable) == ("bad_input", False)
    assert "image format" in f.detail


def test_an_archive_that_escapes_its_folder_is_refused_before_blender_runs(tmp_path):
    f = failure(tmp_path, archive=scene_tar([("scene.blend", b"B"), ("../escaped.txt", b"x")]))
    assert (f.reason, f.retryable) == ("bad_input", False)
    assert calls(tmp_path) == []


def test_a_blend_missing_from_the_archive_is_bad_input(tmp_path):
    f = failure(tmp_path, chunk=Chunk(1, 3, "other.blend"))
    assert (f.reason, f.retryable) == ("bad_input", False)


def test_without_s3_mode_the_runner_refuses(tmp_path):
    s = Setup(tmp_path)
    with pytest.raises(JobFailed) as e:
        s.runner(s.job, lambda: None)
    assert e.value.reason == "bad_input"


def test_a_bad_context_is_bad_input(tmp_path):
    s = Setup(tmp_path)
    with pytest.raises(JobFailed) as e:
        s.runner(s.job, lambda: None, fetch_input=s.fetch_input, fetch_context=lambda: b"{}")
    assert (e.value.reason, e.value.retryable) == ("bad_input", False)


def test_a_hung_blender_times_out(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_BLENDER_MODE", "hang")
    f = failure(tmp_path, limit_seconds=1.0)
    assert (f.reason, f.retryable) == ("timeout", True)


def test_a_result_over_the_cap_is_refused_with_a_hint(tmp_path, monkeypatch):
    monkeypatch.setattr(render_runner, "MAX_RESULT_BYTES", 10)
    f = failure(tmp_path)
    assert (f.reason, f.retryable) == ("bad_output", False)
    assert "smaller --chunk" in f.detail


def test_two_chunks_of_one_scene_download_the_archive_once(tmp_path):
    s = Setup(tmp_path)
    s()
    s(Job("j2", s.job.input_sha256, MODEL, "blender-v1", s.job.context_sha256))
    assert s.fetches == 1
```

- [ ] **Step 3: Run them to verify they fail**

Run: `cd worker && uv run --python 3.11 pytest tests/test_render_chunk.py tests/test_render_runner.py -q`
Expected: `ModuleNotFoundError: No module named 'fleet_worker.render.chunk'`.

- [ ] **Step 4: Implement `chunk.py`**

`worker/src/fleet_worker/render/chunk.py`:

```python
"""A render chunk (ADR 0094): the frame range one `blender-v1` job renders, carried as the job's context, plus the
constants the runner and fleet-render share. Standard library only."""

import json
from dataclasses import dataclass

PROMPT_VERSION = "blender-v1"
CONTEXT_SCHEMA = "render-chunk-v1"
RESULT_SCHEMA = "render-result-v1"
MAX_FRAMES = 500
MAX_FRAME = 99_999  # frame_##### names: five digits
MAX_RESULT_BYTES = 512 * 1024**2  # the deployed broker's FLEET_MAX_RESULT_BYTES (536870912)
_KEYS = {"schema", "start", "end", "blend"}


class BadChunk(ValueError):
    """Not a valid render chunk. The message is codes only: safe to send to /fail."""


@dataclass(frozen=True)
class Chunk:
    start: int
    end: int
    blend: str
    scene: str | None = None  # None: the file's active scene


def check_blend_path(blend: object) -> str:
    if not isinstance(blend, str) or not blend.endswith(".blend") or len(blend) > 255:
        raise BadChunk("blend is not a .blend path")
    if blend.startswith("/") or "\\" in blend or ":" in blend or any(ord(c) < 32 for c in blend):
        raise BadChunk("blend is not a relative POSIX path")
    if any(part in ("", ".", "..") for part in blend.split("/")):
        raise BadChunk("blend has an empty, . or .. part")
    return blend


def check_scene_name(scene: object) -> str:
    """A plain Blender scene name: 1-63 characters, no separator or control character, not starting with "-" (it
    is passed as the argument after -S and must never read as a flag)."""
    if not isinstance(scene, str) or not 1 <= len(scene) <= 63:
        raise BadChunk("scene is not a name of 1 to 63 characters")
    if (
        scene.startswith("-")
        or "/" in scene
        or "\\" in scene
        or any(ord(c) < 32 or ord(c) == 127 for c in scene)
    ):
        raise BadChunk("scene is not a plain name")
    return scene


def _frame(value: object, name: str) -> int:
    if type(value) is not int:
        raise BadChunk(f"{name} is not an integer")
    if not 0 <= value <= MAX_FRAME:
        raise BadChunk(f"{name} is outside 0..{MAX_FRAME}")
    return value


def parse_chunk(raw: bytes) -> Chunk:
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise BadChunk("not JSON") from None
    if not isinstance(doc, dict) or not (_KEYS <= set(doc) <= _KEYS | {"scene"}):
        raise BadChunk("not a render chunk")
    if doc["schema"] != CONTEXT_SCHEMA:
        raise BadChunk("unknown schema")
    start, end = _frame(doc["start"], "start"), _frame(doc["end"], "end")
    if start > end:
        raise BadChunk("start is after end")
    if end - start + 1 > MAX_FRAMES:
        raise BadChunk(f"more than {MAX_FRAMES} frames")
    scene = check_scene_name(doc["scene"]) if "scene" in doc else None
    return Chunk(start, end, check_blend_path(doc["blend"]), scene)


def encode_chunk(chunk: Chunk) -> bytes:
    """Canonical JSON: sorted keys, no spaces, `scene` only when set. One chunk, one hash, one result key."""
    doc = {"schema": CONTEXT_SCHEMA, "start": chunk.start, "end": chunk.end, "blend": chunk.blend}
    if chunk.scene is not None:
        doc["scene"] = chunk.scene
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")


def split_frames(first: int, last: int, size: int) -> list[tuple[int, int]]:
    if not 0 <= first <= last <= MAX_FRAME:
        raise ValueError(f"frames must be 0 <= first <= last <= {MAX_FRAME}")
    if not 1 <= size <= MAX_FRAMES:
        raise ValueError(f"a chunk is 1 to {MAX_FRAMES} frames")
    return [(s, min(s + size - 1, last)) for s in range(first, last + 1, size)]
```

- [ ] **Step 5: Implement `runner.py`**

`worker/src/fleet_worker/render/runner.py`:

```python
"""The `render` runner (blender-v1, ADR 0094): one chunk of a Blender animation in, a zip of its frames out.

  1. The context (render-chunk-v1) names the frame range, the .blend inside the archive and, optionally, a scene.
     The job's model (blender-<version>) names the Blender build; `provision` returns its command.
  2. The archive comes through the input cache (downloaded once per machine, hash-checked) and is extracted into a
     fresh temp dir, refusing any path outside it.
  3. Blender runs headless with -Y, so the file's own scripts never run; the device choice is a --python-expr
     written here: OPTIX, CUDA, HIP, then CPU. A GPU run that fails runs again on the CPU. Blender never sees a
     FLEET_* variable (the worker token lives there).
  4. Every frame must exist and be non-empty; the zip holds frames/frame_NNNNN.<ext> and manifest.json.
Blender's output goes to the worker log at debug level (Cycles prints a line per sample update); on a failure its
last LOG_TAIL lines are logged as warnings. /fail gets codes and counts only (JobFailed), never Blender's text."""

import collections
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from ..loop import JobFailed, Runner
from ..protocol import Job
from .blender import RenderUnavailable, model_name
from .chunk import MAX_RESULT_BYTES, PROMPT_VERSION, RESULT_SCHEMA, BadChunk, Chunk, parse_chunk
from .extract import UnsafeArchive, extract_tar
from .input_cache import InputCache

log = logging.getLogger(__name__)

TEMP_PREFIX = "fleet-render-"
JOB_TIME_LIMIT_SECONDS = (
    6 * 3600.0
)  # a stalled GPU driver must not hold a heartbeated lease for ever
LOG_TAIL = 20
FORCE_CPU = "FLEET_RENDER_FORCE_CPU"
_DEVICE = "FLEET_DEVICE="
_MOVIE = re.compile(r"frame_\d+-\d+\.[A-Za-z0-9]+")
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)

# Runs inside Blender after the file is loaded (it is not part of the file, so -Y does not block it). The Cycles
# preferences calls are verified on the CPU path by the opt-in smoke test; the GPU path by the maintainer's run.
DEVICE_EXPR = """
import os
import bpy
def _fleet_pick():
    if os.environ.get("FLEET_RENDER_FORCE_CPU") == "1":
        return "CPU"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA", "HIP"):
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        if [d for d in prefs.get_devices_for_type(kind) if d.type == kind]:
            for d in prefs.devices:
                d.use = d.type == kind
            return kind
    return "CPU"
_fleet_kind = _fleet_pick()
for _fleet_scene in bpy.data.scenes:
    _fleet_scene.cycles.device = "CPU" if _fleet_kind == "CPU" else "GPU"
print("FLEET_DEVICE=" + _fleet_kind, flush=True)
"""


def blender_args(blend: Path, out: Path, chunk: Chunk) -> list[str]:
    """Order matters: Blender runs its arguments in order, and -o, -s, -e act on the active scene, so -S comes
    first and -a last."""
    scene = ["-S", chunk.scene] if chunk.scene is not None else []
    return [
        "-b", "-noaudio", "--factory-startup", "-Y", str(blend), *scene,
        "--python-expr", DEVICE_EXPR,
        "-o", str(out / "frame_#####"), "-s", str(chunk.start), "-e", str(chunk.end), "-a",
    ]  # fmt: skip


def _blender_env(force_cpu: bool) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FLEET_")}
    if force_cpu:
        env[FORCE_CPU] = "1"
    return env


def _run(
    cmd: list[str], env: dict[str, str], seconds: float
) -> tuple[int | None, str | None, list[str]]:
    """(exit code or None on timeout, the device it reported, its last LOG_TAIL lines)."""
    tail: collections.deque[str] = collections.deque(maxlen=LOG_TAIL)
    device = None
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env,
    )  # fmt: skip
    timed_out = threading.Event()

    def kill() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(seconds, kill)
    timer.daemon = True
    timer.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            tail.append(line)
            if line.startswith(_DEVICE):
                device = line[len(_DEVICE) :]
            log.debug("blender: %s", line)
        rc = proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    return (None if timed_out.is_set() else rc), device, list(tail)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _collect(out: Path, chunk: Chunk) -> list[tuple[int, Path]]:
    names = sorted(p.name for p in out.iterdir()) if out.is_dir() else []
    if any(_MOVIE.fullmatch(n) for n in names):
        raise JobFailed(
            "bad_input",
            "the .blend writes a movie file: set an image format in its output",
            retryable=False,
        )
    frames = []
    for n in range(chunk.start, chunk.end + 1):
        hits = [name for name in names if name.startswith(f"frame_{n:05d}.")]
        if len(hits) != 1:
            raise JobFailed("bad_output", f"frame {n}: {len(hits)} files", retryable=True)
        path = out / hits[0]
        if path.stat().st_size == 0:
            raise JobFailed("bad_output", f"frame {n} is empty", retryable=True)
        frames.append((n, path))
    return frames


def write_result_zip(frames: list[tuple[int, Path]], manifest: dict, dest: Path) -> None:
    """frames/<name> for each frame (stored: PNG and EXR are compressed already) and manifest.json."""
    import zipfile

    with zipfile.ZipFile(dest, "w", zipfile.ZIP_STORED) as z:
        for _, path in frames:
            info = zipfile.ZipInfo(f"frames/{path.name}", date_time=_ZIP_TIME)
            info.external_attr = 0o644 << 16
            with path.open("rb") as src, z.open(info, "w") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
        info = zipfile.ZipInfo("manifest.json", date_time=_ZIP_TIME)
        info.external_attr = 0o644 << 16
        z.writestr(info, json.dumps(manifest, sort_keys=True, indent=1) + "\n")


def make_render(
    provision: Callable[[str], Sequence[str]],
    versions: Sequence[str],
    cache: InputCache,
    *,
    clock: Callable[[], float] = time.monotonic,
    limit_seconds: float = JOB_TIME_LIMIT_SECONDS,
    force_cpu: bool = False,
) -> Runner:
    """versions: the pinned Blender versions this worker offers; provision(version) returns that Blender's command
    (cli: the cached binary, downloaded on first use; tests: a fake)."""
    by_model = {model_name(v): v for v in versions}

    def render(
        job: Job,
        keepalive: Callable[[], None],
        /,
        fetch_input: Callable[[Path], None] | None = None,
        fetch_context: Callable[[], bytes] | None = None,
    ) -> bytes:
        if fetch_input is None or fetch_context is None:
            raise JobFailed(
                "bad_input", "no input or context available (S3 mode needed)", retryable=False
            )
        if job.context_sha256 is None:
            raise JobFailed("bad_input", "a render job needs a chunk context", retryable=False)
        version = by_model.get(job.model)
        if version is None:
            raise JobFailed("model_error", "blender version not pinned here", retryable=True)
        try:
            chunk = parse_chunk(fetch_context())
        except BadChunk as e:
            raise JobFailed("bad_input", f"context: {e}", retryable=False) from None
        try:
            cmd = list(provision(version))
        except RenderUnavailable:
            raise JobFailed(
                "model_error", f"blender {version} unavailable here", retryable=True
            ) from None
        archive = cache.get(job.input_sha256, fetch_input)
        started = clock()
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX, ignore_cleanup_errors=True) as tmp:
            scene, out = Path(tmp) / "scene", Path(tmp) / "out"
            try:
                extract_tar(archive, scene, links=False)
            except (UnsafeArchive, tarfile.TarError) as e:
                raise JobFailed(
                    "bad_input", f"archive refused ({type(e).__name__})", retryable=False
                ) from None
            blend = scene / chunk.blend
            if not blend.is_file():
                raise JobFailed("bad_input", "the .blend is not in the archive", retryable=False)
            args = blender_args(blend, out, chunk)
            rc, device, tail = _run([*cmd, *args], _blender_env(force_cpu), limit_seconds)
            if rc not in (0, None) and device not in (None, "CPU"):
                log.warning("blender failed on %s; rendering again on the CPU", device)
                shutil.rmtree(out, ignore_errors=True)
                left = max(1.0, limit_seconds - (clock() - started))
                rc, device, tail = _run([*cmd, *args], _blender_env(True), left)
            if rc is None:
                raise JobFailed("timeout", "time limit", retryable=True)
            if rc != 0:
                for line in tail:
                    log.warning("blender: %s", line)
                raise JobFailed("model_error", f"blender exit {rc}", retryable=True)
            frames = _collect(out, chunk)
            seconds = clock() - started
            manifest = {
                "schema": RESULT_SCHEMA,
                "blender": version,
                "device": device or "unknown",
                "start": chunk.start,
                "end": chunk.end,
                "scene": chunk.scene,
                "seconds_per_frame": round(seconds / len(frames), 3),
                "frames": [{"frame": n, "file": p.name, "sha256": _sha256(p)} for n, p in frames],
            }
            result = Path(tmp) / "result.zip"
            write_result_zip(frames, manifest, result)
            size = result.stat().st_size
            if size > MAX_RESULT_BYTES:
                raise JobFailed(
                    "bad_output",
                    f"result {size // 1024**2} MiB is over {MAX_RESULT_BYTES // 1024**2} MiB: "
                    "submit with a smaller --chunk",
                    retryable=False,
                )
            return result.read_bytes()

    render.prompt_versions = frozenset({PROMPT_VERSION})
    render.models = frozenset(by_model)
    render.wants_input = True
    render.wants_context = True
    return render
```

Move the `import zipfile` in `write_result_zip` to the module's imports when you write the file (it is shown inline only to keep the function readable here); keep the imports sorted as ruff wants.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `cd worker && uv run --python 3.11 pytest tests/test_render_chunk.py tests/test_render_runner.py -q`
Expected: all pass (the hang test takes about 1 s).

- [ ] **Step 7: Mutation checks**

```bash
uv run --no-project scripts/mutate.py worker/src/fleet_worker/render/runner.py 'if not k.startswith("FLEET_")' 'if True' --pkg worker -- tests/test_render_runner.py -q
uv run --no-project scripts/mutate.py worker/src/fleet_worker/render/runner.py 'if any(_MOVIE.fullmatch(n) for n in names):' 'if False:' --pkg worker -- tests/test_render_runner.py -q
uv run --no-project scripts/mutate.py worker/src/fleet_worker/render/chunk.py 'if scene.startswith("-")' 'if False' --pkg worker -- tests/test_render_chunk.py -q
```
Expected: `CAUGHT` for each.

- [ ] **Step 8: Commit**

```bash
git add worker/src/fleet_worker/render/chunk.py worker/src/fleet_worker/render/runner.py worker/tests/fake_blender.py worker/tests/test_render_chunk.py worker/tests/test_render_runner.py
git commit -m "feat(render): blender-v1 runner with chunk context, device fallback and frame zip (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Multi-kind worker

**Files:**
- Create: `worker/src/fleet_worker/multi.py`
- Modify: `worker/src/fleet_worker/loop.py` (`_target`, used in `_run_with_heartbeat` at `:298-310`)
- Modify: `worker/src/fleet_worker/cli.py:1-39` (docstring), `:109-115` (`RUNNERS`, `_render`), `:155-178` (`Config`), `:270-277` (`build`)
- Test: `worker/tests/test_multi_runner.py`

**Interfaces:**
- Consumes: `make_render` (Task 4), `ensure_blender`, `platform_key`, `PINS`, `DEFAULT_VERSION` (Task 1), `InputCache`, `max_bytes_from_env` (Task 3), `cache_root` (Task 1).
- Produces: `MultiRunner(runners: Sequence[Runner])` with `prompt_versions`, `models`, `route(job) -> Runner`, `__call__`; `cli.runner_names(raw: str) -> list[str]`; `cli.build_runner(config) -> Runner`; `Config.runner_names: list[str]`, `Config.cache_env: dict[str, str]`; `"render"` in `cli.RUNNERS`.

- [ ] **Step 1: Write the failing tests**

`worker/tests/test_multi_runner.py`:

```python
"""One worker, several job kinds (ADR 0094): FLEET_RUNNER takes a comma list, the worker declares the union, and
each leased job goes to the runner of its prompt version. A runner that cannot set up is dropped with one line."""

import logging

import pytest
from fakes import FakeBroker, FakeClock, FakeStore, declares
from fleet_worker import cli
from fleet_worker.cli import Config, build, build_runner, echo
from fleet_worker.loop import Worker
from fleet_worker.multi import MultiRunner
from fleet_worker.protocol import Job, Lease
from fleet_worker.render.blender import RenderUnavailable

TOKEN = "test-worker-token-0123456789abcdefghij"  # a test value, not a secret
ENV = {"FLEET_BROKER_URL": "http://127.0.0.1:8000", "FLEET_WORKER_TOKEN": TOKEN}


def plain(version, model):
    def runner(job, keepalive):
        runner.calls.append(job.job_id)
        return b"plain"

    runner.calls = []
    return declares(runner, version, models=(model,))


def file_wanting(version, model):
    def runner(job, keepalive, fetch_input=None):
        runner.calls.append((job.job_id, fetch_input))
        return b"file"

    runner.calls, runner.wants_input = [], True
    return declares(runner, version, models=(model,))


class CheckingStore(FakeStore):
    """A store with both input paths, to see which one the loop takes for each job."""

    def __init__(self):
        super().__init__()
        self.checked = 0

    def fetch_inputs(self):
        self.checked += 1

    def fetch_input_to(self, dest):
        pass


def test_the_union_of_kinds_and_models_is_declared():
    m = MultiRunner([plain("echo-v1", "echo"), file_wanting("blender-v1", "blender-9")])
    assert m.prompt_versions == {"echo-v1", "blender-v1"}
    assert m.models == {"echo", "blender-9"}


def test_two_runners_for_one_kind_are_refused():
    with pytest.raises(ValueError, match="echo-v1"):
        MultiRunner([plain("echo-v1", "a"), plain("echo-v1", "b")])


def test_each_leased_job_goes_to_its_runner_with_that_runners_input_path():
    a, b = plain("echo-v1", "echo"), file_wanting("blender-v1", "blender-9")
    clock, store = FakeClock(), CheckingStore()
    jobs = [Job("e1", "a" * 64, "echo", "echo-v1"), Job("r1", "b" * 64, "blender-9", "blender-v1")]
    broker = FakeBroker([Lease(j, "t", 60, clock()) for j in jobs], store, clock)
    worker = Worker(broker, store, MultiRunner([a, b]), clock)
    assert (worker.run_once(), worker.run_once()) == ("ran", "ran")
    assert a.calls == ["e1"]
    assert [(j, f is not None) for j, f in b.calls] == [("r1", True)]
    assert store.checked == 1  # only the echo job went through fetch_inputs


def test_a_comma_list_names_several_runners():
    assert Config(ENV | {"FLEET_RUNNER": "echo, render"}).runner_names == ["echo", "render"]
    assert Config(ENV).runner_names == ["echo"]


@pytest.mark.parametrize("raw", ["echo,", ",echo", "echo,,render", "echo,echo", "echo,nope"])
def test_a_malformed_list_is_refused(raw):
    with pytest.raises(SystemExit, match="FLEET_RUNNER"):
        Config(ENV | {"FLEET_RUNNER": raw})


def test_a_list_with_a_model_runner_needs_the_model_url():
    with pytest.raises(SystemExit, match="FLEET_MODEL_URL"):
        Config(ENV | {"FLEET_RUNNER": "echo,smoke"})


def broken(config):
    raise RenderUnavailable("fleet-worker: no pinned Blender build for darwin/arm64; render is off")


def test_a_runner_whose_setup_fails_is_dropped_with_one_log_line(monkeypatch, caplog):
    monkeypatch.setitem(cli.RUNNERS, "render", broken)
    with caplog.at_level(logging.WARNING, logger="fleet_worker"):
        runner = build_runner(Config(ENV | {"FLEET_RUNNER": "echo,render"}))
    assert runner is echo
    lines = [r.getMessage() for r in caplog.records if "is off:" in r.getMessage()]
    assert lines == [
        "runner render is off: fleet-worker: no pinned Blender build for darwin/arm64; render is off"
    ]


def test_when_every_runner_fails_the_worker_exits(monkeypatch):
    monkeypatch.setitem(cli.RUNNERS, "render", broken)
    monkeypatch.setitem(cli.RUNNERS, "echo", broken)
    with pytest.raises(SystemExit, match="no runner"):
        build_runner(Config(ENV | {"FLEET_RUNNER": "echo,render"}))


def test_a_single_runner_still_stops_with_its_own_message(monkeypatch):
    monkeypatch.setitem(cli.RUNNERS, "render", broken)
    with pytest.raises(RenderUnavailable, match="darwin"):
        build_runner(Config(ENV | {"FLEET_RUNNER": "render"}))


def test_the_worker_declares_the_union_to_the_broker(monkeypatch, tmp_path):
    monkeypatch.setitem(
        cli.RUNNERS, "render", lambda config: file_wanting("blender-v1", "blender-9")
    )
    env = ENV | {"FLEET_RUNNER": "echo,render", "FLEET_RESULTS_DIR": str(tmp_path)}
    worker, clients = build(Config(env))
    clients.close()
    assert worker.broker.capabilities == ["blender-v1", "echo-v1"]
    assert worker.broker.models == ["blender-9", "echo"]


def test_render_is_a_runner_built_from_the_pins(monkeypatch, tmp_path):
    from fleet_worker.render import blender

    seen = []
    monkeypatch.setattr(blender, "platform_key", lambda: "linux-x64")
    monkeypatch.setattr(
        blender, "ensure_blender", lambda env, version: seen.append((env, version)) or tmp_path
    )
    assert "render" in cli.RUNNERS and "render" not in cli.NEEDS_MODEL_SERVER
    runner = cli.RUNNERS["render"](
        Config(ENV | {"FLEET_RUNNER": "render", "FLEET_CACHE": str(tmp_path)})
    )
    assert runner.models == {blender.model_name(v) for v in blender.PINS}
    assert seen == [
        ({"FLEET_CACHE": str(tmp_path)}, "5.2.3")
    ]  # the default, provisioned at startup
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd worker && uv run --python 3.11 pytest tests/test_multi_runner.py -q`
Expected: `ModuleNotFoundError: No module named 'fleet_worker.multi'`.

- [ ] **Step 3: Implement `multi.py`**

`worker/src/fleet_worker/multi.py`:

```python
"""One worker, several job kinds (ADR 0094). The worker declares the union of its runners' prompt versions and
models, and each leased job goes to the runner that implements its prompt version (Worker._target reads route()).
Two runners may not claim one prompt version: the prompt version is part of the result key, so only one runner
may write results under it."""

from collections.abc import Callable, Sequence

from .loop import Runner
from .protocol import Job


class MultiRunner:
    def __init__(self, runners: Sequence[Runner]) -> None:
        if not runners:
            raise ValueError("a MultiRunner needs at least one runner")
        by_version: dict[str, Runner] = {}
        for r in runners:
            for v in r.prompt_versions:
                if v in by_version:
                    raise ValueError(f"two runners implement prompt version {v!r}")
                by_version[v] = r
        self._by_version = by_version
        self.runners = tuple(runners)
        self.prompt_versions = frozenset(by_version)
        self.models = frozenset().union(*(r.models for r in runners))
        self.__name__ = "+".join(getattr(r, "__name__", "runner") for r in runners)

    def route(self, job: Job) -> Runner:
        """The runner for this job. Worker.process() has already refused a prompt version outside the union."""
        return self._by_version[job.prompt_version]

    def __call__(self, job: Job, keepalive: Callable[[], None], /, **kwargs) -> bytes:
        return self.route(job)(job, keepalive, **kwargs)
```

- [ ] **Step 4: Route in the loop**

In `loop.py`, add to `Worker` (after `_store_for`, `:264-271`):

```python
    def _target(self, job: Job) -> Runner:
        """The runner that does this job: a MultiRunner picks one by prompt version (ADR 0094), and that runner's
        own flags (wants_input, wants_context) decide how its input arrives."""
        route = getattr(self.runner, "route", None)
        return route(job) if route is not None else self.runner
```

In `_run_with_heartbeat`, set `target = self._target(job)` just before `thread.start()`, and in the `try` block (as rewritten in Task 2) use `target` wherever it says `self.runner`: `getattr(target, "wants_input", False)`, `getattr(target, "wants_context", False)`, `target(job, self.keepalive, **extra)` and `target(job, self.keepalive)`.

- [ ] **Step 5: Comma `FLEET_RUNNER`, `build_runner` and the `render` entry in `cli.py`**

Docstring (`cli.py:6-13`): replace the `FLEET_RUNNER` paragraph with

```text
  FLEET_RUNNER        which runners to use, one name or a comma list (echo,render): echo (default, no GPU),
                      smoke (asks the model server), pass1 (describes one mp4 shot; needs the [pass1] extra and S3
                      mode, and refuses a model whose digest differs from models.lock) or render (renders a chunk of
                      a Blender animation; downloads the pinned Blender into FLEET_CACHE, ADR 0094). A listed
                      runner that cannot start is left out with one log line; none left stops the worker.
  FLEET_CACHE         where render keeps Blender builds and job inputs (default: the platform's cache folder)
  FLEET_INPUT_CACHE_GB
                      the cap on cached render inputs, in GB (default 5)
```

and in the prompt-version line add `render: blender-v1`.

After `_pass1` (`:95-106`):

```python
def _render(config: "Config") -> Runner:
    from .render import blender  # module attributes, so tests can replace ensure_blender
    from .render.input_cache import InputCache, max_bytes_from_env
    from .render.paths import cache_root
    from .render.runner import make_render

    blender.platform_key()  # RenderUnavailable on a platform with no pinned build
    # The default (5.2.3) is provisioned now, so a bad download stops render before any lease; any other pinned
    # version downloads on its first job.
    blender.ensure_blender(config.cache_env, version=blender.DEFAULT_VERSION)
    cache = InputCache(
        cache_root(config.cache_env) / "inputs", max_bytes_from_env(config.cache_env)
    )
    return make_render(
        lambda version: [str(blender.ensure_blender(config.cache_env, version=version))],
        sorted(blender.PINS),
        cache,
    )
```

`RUNNERS` (`:110-114`) gains `"render": _render,`.

Before `class Config`:

```python
# What render reads from the environment to find its cache; the rest of the environment (the token) stays out.
CACHE_ENV = (
    "FLEET_CACHE",
    "FLEET_INPUT_CACHE_GB",
    "LOCALAPPDATA",
    "XDG_CACHE_HOME",
    "HOME",
    "USERPROFILE",
)


def runner_names(raw: str) -> list[str]:
    """FLEET_RUNNER: one name, or a comma list (ADR 0094). Empty names, repeats and unknown names stop the worker."""
    names = [n.strip() for n in raw.split(",")]
    if any(not n for n in names):
        raise SystemExit(f"fleet-worker: FLEET_RUNNER has an empty name: {raw!r}")
    if len(set(names)) != len(names):
        raise SystemExit(f"fleet-worker: FLEET_RUNNER names a runner twice: {raw!r}")
    for n in names:
        if n not in RUNNERS:
            raise SystemExit(f"fleet-worker: unknown FLEET_RUNNER {n!r}; have {sorted(RUNNERS)}")
    return names
```

In `Config.__init__`, replace `:157-171` with:

```python
        names = runner_names(env.get("FLEET_RUNNER", "echo"))
        required = ["FLEET_BROKER_URL", "FLEET_WORKER_TOKEN"]
        if any(n in NEEDS_MODEL_SERVER for n in names):
            required.append("FLEET_MODEL_URL")
        missing = [n for n in required if not env.get(n, "").strip()]
        if missing:
            raise SystemExit(f"fleet-worker: missing {', '.join(missing)}")
        self.broker_url = env["FLEET_BROKER_URL"]
        self.token = env["FLEET_WORKER_TOKEN"].strip()  # "token\n" from a secret store
        self.results_dir = env.get("FLEET_RESULTS_DIR", "results")
        self.runner_names = names
        self.runner_name = ",".join(names)
        self.cache_env = {k: env[k] for k in CACHE_ENV if k in env}
```

(the `model_url` line and everything after it stay as they are).

After `class _Clients`:

```python
def build_runner(config: Config) -> Runner:
    """The runner for FLEET_RUNNER. One name: built as before, and its setup error stops the worker. A list: a
    runner whose setup fails (Ollama unreachable, RenderUnavailable) is left out with one log line; none left stops
    the worker; two or more are joined in a MultiRunner."""
    if len(config.runner_names) == 1:
        return RUNNERS[config.runner_names[0]](config)
    built = []
    for name in config.runner_names:
        try:
            built.append(RUNNERS[name](config))
        except SystemExit as e:
            log.warning("runner %s is off: %s", name, e)
    if not built:
        raise SystemExit("fleet-worker: no runner in FLEET_RUNNER could start; see the lines above")
    return built[0] if len(built) == 1 else MultiRunner(built)
```

with `from .multi import MultiRunner` among the imports, and in `build` (`:276`) `runner = build_runner(config)`.

- [ ] **Step 6: Run the narrow tests, then all worker tests**

Run: `cd worker && uv run --python 3.11 pytest tests/test_multi_runner.py tests/test_cli.py tests/test_cli_pass1.py tests/test_prompt_versions.py -q`, then `cd worker && uv run --python 3.11 pytest -q`
Expected: all pass.

- [ ] **Step 7: Mutation check**

```bash
uv run --no-project scripts/mutate.py worker/src/fleet_worker/loop.py 'return route(job) if route is not None else self.runner' 'return self.runner' --pkg worker -- tests/test_multi_runner.py -q
```
Expected: `CAUGHT`.

- [ ] **Step 8: Commit**

```bash
git add worker/src/fleet_worker/multi.py worker/src/fleet_worker/loop.py worker/src/fleet_worker/cli.py worker/tests/test_multi_runner.py
git commit -m "feat(worker): comma FLEET_RUNNER and a MultiRunner that routes by prompt version (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: `fleet-render submit`

**Files:**
- Create: `worker/src/fleet_worker/render/pack_blend.py` (runs inside Blender)
- Create: `broker/src/fleet_broker/render.py`
- Modify: `broker/pyproject.toml` (`[project.scripts]`: `fleet-render = "fleet_broker.render:main"`)
- Modify: `broker/tests/fake_broker.py:137-151` (`/jobs`: keep each body, include the context in the result key)
- Create: `broker/tests/fake_blender_pack.py`
- Test: `broker/tests/test_render_submit.py`

**Interfaces:**
- Consumes: `transfer.upload_via_broker(base_url, token, data_class, files, allow_http) -> (uploaded, already)` (`transfer.py:133`), `transfer.broker_from_env(env) -> (base_url, token, allow_http)` (`transfer.py:235`), `enqueue.post_job_with_retries(base_url, token, job, allow_http) -> int` (`enqueue.py:386`), `enqueue.InputFile(path, sha256, position)` (`enqueue.py:188`), `enqueue.BATCH` (`enqueue.py:87`), `limits.MAX_FOOTAGE_BYTES`; worker: `chunk.*` (Task 4), `blender.ensure_blender`, `pinned_version`, `DEFAULT_VERSION`, `model_name`, `RenderUnavailable` (Task 1), `protocol.result_key` (`protocol.py:14`).
- Produces: `render.main(argv=None, env=None) -> int`; `render.submit(a, env) -> int`; `render.build_tar(members: list[tuple[str, Path]], dest: Path) -> str`; `render.job_id(input_sha, model, ctx_sha, start) -> str`; `render.RECORD = "jobs.json"`; `render.Refused`; `render._blender_cmd(env, version) -> list[str]` (tests replace it). Record: `{"batch", "blend", "blender", "input_sha256", "model", "prompt_version", "fps", "scene", "chunks": [{"job_id", "start", "end", "context_sha256"}]}`.

- [ ] **Step 1: Extend the fake broker**

In `broker/tests/fake_broker.py`, in `__init__` add `self.posted: dict[str, dict] = {}  # job_id -> the first POST /jobs body`, and replace the `/jobs` branch's key line with:

```python
            self.posted.setdefault(body["job_id"], body)
            key = addressing.result_key(
                body["input_sha256"], body["model"], body["prompt_version"], body.get("context_sha256")
            )
```

Run `cd broker && uv run --python 3.11 pytest tests/test_enqueue_via_broker.py tests/test_results_via_broker.py -q` (needs `FLEET_TEST_DATABASE_URL` only if those import the db fixture; they do not). Expected: still pass (no existing job has a context).

- [ ] **Step 2: Write the fake pack Blender and the failing tests**

`broker/tests/fake_blender_pack.py`:

```python
"""Stands in for Blender running fleet-render's pack script: copies the .blend to the copy path and writes the
report in FAKE_PACK_REPORT (JSON); exits 1 with FAKE_PACK_FAIL=1."""

import os
import shutil
import sys

args = sys.argv[1:]
if os.environ.get("FAKE_PACK_FAIL") == "1":
    print("Error: fake pack failure")
    sys.exit(1)
blend = args[args.index("-Y") + 1]
assert args[args.index("--python") + 1].endswith("pack_blend.py")
copy, report = args[args.index("--") + 1 :][:2]
shutil.copyfile(blend, copy)
default = '{"missing": [], "external": [], "unsupported": [], "fps": 24, "scenes": ["Scene"]}'
with open(report, "w", encoding="utf-8") as f:
    f.write(os.environ.get("FAKE_PACK_REPORT", default))
```

`broker/tests/test_render_submit.py`:

```python
"""fleet-render submit (ADR 0094): pack with the local Blender, refuse before uploading when a file is missing,
upload a deterministic tar and one context per chunk as `open` inputs, queue one blender-v1 job per chunk."""

import hashlib
import io
import json
import os
import sys
import tarfile
from pathlib import Path

import pytest
from fake_broker import BROKER, FakeBroker
from fleet_broker import enqueue, render, s3
from fleet_worker.render.blender import DEFAULT_VERSION, model_name
from fleet_worker.render.chunk import Chunk, encode_chunk
from tokens import ADMIN

ENV = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": BROKER}
FAKE = Path(__file__).with_name("fake_blender_pack.py")
DEFAULT_REPORT = {
    "missing": [],
    "external": [],
    "unsupported": [],
    "fps": 24,
    "scenes": ["Scene", "Overlay"],
}


@pytest.fixture
def broker(monkeypatch) -> FakeBroker:
    b = FakeBroker()
    b.versions: list[str] = []
    monkeypatch.setattr(enqueue, "_open", b.open)
    monkeypatch.setattr(enqueue, "_sleep", b.sleeps.append)
    monkeypatch.setattr(
        render,
        "_blender_cmd",
        lambda env, version: b.versions.append(version) or [sys.executable, str(FAKE)],
    )
    return b


@pytest.fixture
def scene(tmp_path) -> Path:
    d = tmp_path / "proj"
    (d / "tex").mkdir(parents=True)
    (d / "shot.blend").write_bytes(b"BLENDER-v1 fake scene")
    (d / "tex" / "clip.mp4").write_bytes(b"movie clip bytes")
    return d / "shot.blend"


def report(monkeypatch, **doc) -> None:
    monkeypatch.setenv("FAKE_PACK_REPORT", json.dumps(DEFAULT_REPORT | doc))


def run(scene: Path, out: Path, *extra) -> int:
    argv = ["submit", str(scene), "--frames", "1-25", "--chunk", "10", "--out", str(out), *extra]
    return render.main(argv, env=ENV)


def test_missing_files_are_listed_and_nothing_is_uploaded(
    monkeypatch, broker, scene, tmp_path, capsys
):
    report(monkeypatch, missing=["/textures/wood.png"])
    assert run(scene, tmp_path / "out") == 1
    err = capsys.readouterr().err
    assert "missing: /textures/wood.png" in err and "nothing was uploaded" in err
    assert broker.log == []


def test_a_sequence_is_refused_before_upload(monkeypatch, broker, scene, tmp_path, capsys):
    report(monkeypatch, unsupported=["/renders/smoke_0001.vdb"])
    assert run(scene, tmp_path / "out") == 1
    assert "not supported" in capsys.readouterr().err and broker.log == []


def test_an_external_file_outside_the_folder_is_refused(
    monkeypatch, broker, scene, tmp_path, capsys
):
    other = tmp_path / "elsewhere.vdb"
    other.write_bytes(b"v")
    report(monkeypatch, external=[str(other)])
    assert run(scene, tmp_path / "out") == 1
    assert "outside the .blend's folder" in capsys.readouterr().err and broker.log == []


def test_a_failed_pack_is_reported_with_blenders_last_lines(
    monkeypatch, broker, scene, tmp_path, capsys
):
    monkeypatch.setenv("FAKE_PACK_FAIL", "1")
    assert run(scene, tmp_path / "out") == 1
    assert "fake pack failure" in capsys.readouterr().err and broker.log == []


def test_the_pack_copy_never_stays_beside_the_blend(monkeypatch, broker, scene, tmp_path):
    report(monkeypatch, missing=["/x.png"])
    run(scene, tmp_path / "out1")
    report(monkeypatch)
    assert run(scene, tmp_path / "out2") == 0
    assert sorted(p.name for p in scene.parent.iterdir()) == ["shot.blend", "tex"]


def test_a_submit_uploads_one_archive_and_a_context_per_chunk_and_queues_a_job_each(
    monkeypatch, broker, scene, tmp_path, capsys
):
    report(monkeypatch, external=[str(scene.parent / "tex" / "clip.mp4")])
    assert run(scene, tmp_path / "out") == 0
    record = json.loads((tmp_path / "out" / "jobs.json").read_text(encoding="utf-8"))
    assert [(c["start"], c["end"]) for c in record["chunks"]] == [(1, 10), (11, 20), (21, 25)]
    sha = record["input_sha256"]
    tar_bytes = broker.objects[s3.input_key("open", sha)]
    assert hashlib.sha256(tar_bytes).hexdigest() == sha
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tf:
        assert tf.getnames() == ["shot.blend", "tex/clip.mp4"]
        assert {m.mtime for m in tf.getmembers()} == {0}
    version = DEFAULT_VERSION
    assert version == "5.2.3"
    assert (record["blender"], record["model"], record["fps"]) == (version, model_name(version), 24)
    for i, c in enumerate(record["chunks"]):
        raw = encode_chunk(Chunk(c["start"], c["end"], "shot.blend"))
        ctx = hashlib.sha256(raw).hexdigest()
        assert broker.objects[s3.input_key("open", ctx)] == raw
        assert broker.posted[c["job_id"]] == {
            "job_id": c["job_id"], "input_sha256": sha, "model": model_name(version),
            "prompt_version": "blender-v1", "context_sha256": ctx, "data_class": "open",
            "batch": record["batch"], "shot": i,
        }  # fmt: skip
    assert record["batch"] == f"render-{sha[:12]}"
    assert capsys.readouterr().out.strip().splitlines()[-1] == record["batch"]
    assert broker.versions == [version]


def test_dash_dash_blender_selects_a_pinned_version_and_its_model(
    monkeypatch, broker, scene, tmp_path
):
    from fleet_worker.render import blender

    # A second pin is one more row: the model and the packing Blender follow it.
    monkeypatch.setitem(blender.PINS, "9.9.9", blender.PINS[DEFAULT_VERSION])
    report(monkeypatch)
    assert run(scene, tmp_path / "out", "--blender", "9.9.9") == 0
    record = json.loads((tmp_path / "out" / "jobs.json").read_text(encoding="utf-8"))
    assert (record["blender"], record["model"]) == ("9.9.9", "blender-9.9.9")
    assert broker.versions == ["9.9.9"]  # the pack runs in the same Blender the workers will use


@pytest.mark.parametrize("version", ["5.1.0", "5.2", "5.2.4"])
def test_an_unpinned_blender_version_is_refused_before_anything_runs(
    broker, scene, tmp_path, capsys, version
):
    assert run(scene, tmp_path / "out", "--blender", version) == 2
    err = capsys.readouterr().err
    assert f"no pinned Blender '{version}'" in err and "5.2.3" in err
    assert broker.versions == [] and broker.log == []


def test_a_named_scene_goes_into_every_context(monkeypatch, broker, scene, tmp_path):
    report(monkeypatch)
    assert run(scene, tmp_path / "out", "--scene", "Overlay") == 0
    record = json.loads((tmp_path / "out" / "jobs.json").read_text(encoding="utf-8"))
    first = record["chunks"][0]
    raw = encode_chunk(Chunk(first["start"], first["end"], "shot.blend", "Overlay"))
    assert first["context_sha256"] == hashlib.sha256(raw).hexdigest()
    assert record["scene"] == "Overlay"


def test_a_scene_the_file_does_not_have_is_refused(monkeypatch, broker, scene, tmp_path, capsys):
    report(monkeypatch)
    assert run(scene, tmp_path / "out", "--scene", "Nope") == 1
    assert "has no scene 'Nope'" in capsys.readouterr().err and broker.log == []


def test_a_scene_that_is_not_a_plain_name_is_a_usage_error(broker, scene, tmp_path):
    assert run(scene, tmp_path / "out", "--scene", "-P evil.py") == 2
    assert broker.versions == []


def test_the_same_file_and_range_give_the_same_jobs_under_any_batch_name(
    monkeypatch, broker, scene, tmp_path
):
    report(monkeypatch)
    run(scene, tmp_path / "a", "--batch", "first")
    run(scene, tmp_path / "b", "--batch", "second")
    ids = [
        [c["job_id"] for c in json.loads((tmp_path / d / "jobs.json").read_text())["chunks"]]
        for d in "ab"
    ]
    assert ids[0] == ids[1]
    assert all(i.startswith("render-") for i in ids[0])


def test_an_archive_over_the_input_cap_is_refused_before_upload(
    monkeypatch, broker, scene, tmp_path, capsys
):
    report(monkeypatch)
    monkeypatch.setattr(render, "MAX_FOOTAGE_BYTES", 10)
    assert run(scene, tmp_path / "out") == 1
    assert "MAX_FOOTAGE_BYTES" in capsys.readouterr().err and broker.log == []


@pytest.mark.parametrize("frames", ["1-", "5-1", "a-b", "1-100000"])
def test_bad_frames_are_a_usage_error(broker, scene, tmp_path, frames):
    argv = ["submit", str(scene), "--frames", frames, "--out", str(tmp_path / "out")]
    assert render.main(argv, env=ENV) == 2
    assert broker.versions == []


def test_build_tar_is_deterministic(tmp_path):
    a, b = tmp_path / "a.bin", tmp_path / "b.bin"
    a.write_bytes(b"A")
    b.write_bytes(b"B")
    first = render.build_tar([("x/b.bin", b), ("a.bin", a)], tmp_path / "1.tar")
    os.utime(a, (1, 1))
    second = render.build_tar([("a.bin", a), ("x/b.bin", b)], tmp_path / "2.tar")
    assert first == second == hashlib.sha256((tmp_path / "1.tar").read_bytes()).hexdigest()
```

- [ ] **Step 3: Run them to verify they fail**

Run: `cd broker && uv run --python 3.11 pytest tests/test_render_submit.py -q`
Expected: `ImportError: cannot import name 'render' from 'fleet_broker'`.

- [ ] **Step 4: Write the pack script**

`worker/src/fleet_worker/render/pack_blend.py`:

```python
"""Runs inside Blender for `fleet-render submit` (ADR 0094); never imported by the worker.

    blender -b -noaudio --factory-startup -Y SCENE.blend --python pack_blend.py -- COPY.blend REPORT.json

-Y keeps the file's own scripts off; this script is the maintainer's own code, passed with --python. It packs
everything Blender can pack, then lists each file still outside the .blend: `external` (it exists: sent beside the
.blend), `missing` (not found), `unsupported` (image, clip, volume or cache sequences), and saves a packed copy.
COPY must be in SCENE's folder, so the copy's relative paths mean what the original's do. The report also holds the
file's scene names and the active scene's frame rate (fleet-render fetch --mp4 uses it)."""

import json
import os
import sys

import bpy


def survey() -> dict:
    missing, external, unsupported = set(), set(), set()

    def note(path, owner=None, packed=False, sequence=False):
        if packed or not path or path.startswith("<"):  # "<builtin>" fonts
            return
        full = os.path.normpath(bpy.path.abspath(path, library=getattr(owner, "library", None)))
        if sequence:
            unsupported.add(full)
        elif os.path.isfile(full):
            external.add(full)
        else:
            missing.add(full)

    for img in bpy.data.images:
        if img.source in {"GENERATED", "VIEWER"}:
            continue
        note(img.filepath, img, img.packed_file is not None, img.source in {"SEQUENCE", "TILED"})
    for lib in bpy.data.libraries:
        note(lib.filepath, None, lib.packed_file is not None)
    for snd in bpy.data.sounds:
        note(snd.filepath, snd, snd.packed_file is not None)
    for font in bpy.data.fonts:
        note(font.filepath, font, font.packed_file is not None)
    for clip in bpy.data.movieclips:
        note(clip.filepath, clip, False, clip.source == "SEQUENCE")
    for vol in bpy.data.volumes:
        note(
            vol.filepath,
            vol,
            getattr(vol, "packed_file", None) is not None,
            getattr(vol, "is_sequence", False),
        )
    for cache in bpy.data.cache_files:
        note(cache.filepath, cache, False, getattr(cache, "is_sequence", False))
    return {
        "missing": sorted(missing),
        "external": sorted(external),
        "unsupported": sorted(unsupported),
    }


def main() -> None:
    copy, report = sys.argv[sys.argv.index("--") + 1 :][:2]
    for op in (bpy.ops.file.pack_all, bpy.ops.file.pack_libraries):
        try:
            op()
        except RuntimeError as e:  # nothing to pack, or a file it could not read: survey() lists it
            print(f"fleet-render pack: {e}")
    doc = survey()
    scene = bpy.context.scene
    doc["fps"] = scene.render.fps / scene.render.fps_base
    doc["scenes"] = sorted(s.name for s in bpy.data.scenes)
    bpy.ops.wm.save_as_mainfile(filepath=copy, copy=True, relative_remap=False)
    with open(report, "w", encoding="utf-8") as f:
        json.dump(doc, f)


main()
```

The bpy attribute names are checked only by Task 9's opt-in smoke test (images) and the maintainer's run; volumes and caches use `getattr` so a renamed attribute degrades to "external" instead of crashing.

- [ ] **Step 5: Write `fleet_broker/render.py` (submit)**

```python
"""fleet-render (ADR 0094): render a .blend animation on the fleet's workers, and fetch the frames.

  fleet-render submit SCENE.blend --frames 1-240 [--chunk 10] [--blender 5.2.3] [--scene NAME] [--batch NAME]
                      [--out DIR]
  fleet-render fetch BATCH [--out DIR] [--mp4]

submit packs the scene with the local Blender of the chosen version (the same pinned build the workers download),
refuses before uploading anything when a file is missing, builds a deterministic tar, uploads it and one context per
chunk as `open` inputs through the broker's signed URLs, and queues one blender-v1 job per chunk. Job ids come from
each chunk's content address, not the batch name, so submitting the same file, Blender and range again queues
nothing new and finished chunks are reused (a job keeps the batch label of its first submit). The record
(DIR/jobs.json, default renders/<batch>/) is what fetch reads.

FLEET_ADMIN_TOKEN and FLEET_BROKER_URL as for fleet-enqueue (scripts/with-secrets.ps1). Run it as
`uv run --project broker fleet-render ...`: it uses the worker package, a dev dependency of this one."""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import enqueue, transfer
from .enqueue import InputFile, UploadFailed
from .limits import MAX_FOOTAGE_BYTES

try:
    from fleet_worker.protocol import result_key
    from fleet_worker.render import blender as _blender
    from fleet_worker.render import chunk as _chunk
except (
    ImportError
):  # the broker image has no worker package; fleet-render runs on the maintainer's PC
    _blender = _chunk = None

DATA_CLASS = "open"
RECORD = "jobs.json"
MAX_CHUNKS = 9999  # each job's `shot` orders its chunk, and the broker caps a shot at 9999
_FRAMES = re.compile(r"(\d{1,5})-(\d{1,5})")


class Refused(Exception):
    """submit or fetch cannot go on; the message is for the maintainer and holds no token or URL."""


@dataclass(frozen=True)
class PackReport:
    missing: list[str]
    external: list[str]
    unsupported: list[str]
    fps: float
    scenes: list[str]


def _blender_cmd(env: dict[str, str], version: str) -> list[str]:  # tests replace it
    return [str(_blender.ensure_blender(env, version=version))]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _write_json(path: Path, doc: dict) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def pack(cmd: list[str], blend: Path, copy: Path, report: Path) -> PackReport:
    script = Path(_chunk.__file__).with_name("pack_blend.py")
    args = [
        *cmd, "-b", "-noaudio", "--factory-startup", "-Y", str(blend),
        "--python", str(script), "--", str(copy), str(report),
    ]  # fmt: skip
    done = subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if done.returncode != 0 or not report.is_file() or not copy.is_file():
        tail = "\n".join((done.stdout.splitlines() + done.stderr.splitlines())[-20:])
        raise Refused(f"packing the scene failed (Blender exit {done.returncode}):\n{tail}")
    doc = json.loads(report.read_text(encoding="utf-8"))
    return PackReport(
        doc["missing"], doc["external"], doc["unsupported"], float(doc["fps"]), doc["scenes"]
    )


def archive_members(blend: Path, copy: Path, external: list[str]) -> list[tuple[str, Path]]:
    """The packed copy as the .blend's own name, and each existing external file at its path relative to the
    .blend's folder. Refuses files outside that folder and folders."""
    folder = blend.parent.resolve()
    members, outside = {blend.name: copy}, []
    for raw in external:
        path = Path(raw).resolve()
        try:
            rel = path.relative_to(folder).as_posix()
        except ValueError:
            outside.append(raw)
            continue
        if not path.is_file():
            outside.append(raw)
            continue
        members[rel] = path
    if outside:
        listed = "\n".join(f"  {p}" for p in outside)
        raise Refused(
            f"these files are outside the .blend's folder (or are folders) and cannot be sent:\n{listed}"
        )
    return sorted(members.items())


def build_tar(members: list[tuple[str, Path]], dest: Path) -> str:
    """A tar whose bytes depend only on the names and contents: sorted entries, mtime 0, fixed owner and mode."""
    with tarfile.open(dest, "w", format=tarfile.GNU_FORMAT) as tf:
        for name, path in sorted(members):
            info = tarfile.TarInfo(name)
            info.size = path.stat().st_size
            info.mtime, info.mode, info.uid, info.gid, info.uname, info.gname = (
                0,
                0o644,
                0,
                0,
                "",
                "",
            )
            with path.open("rb") as handle:
                tf.addfile(info, handle)
    return _sha256(dest)


def parse_frames(text: str) -> tuple[int, int]:
    m = _FRAMES.fullmatch(text.strip())
    if m is None:
        raise ValueError("--frames is FIRST-LAST, e.g. 1-240")
    return int(m[1]), int(m[2])


def job_id(input_sha: str, model: str, ctx_sha: str, start: int) -> str:
    return f"render-{start:05d}-{result_key(input_sha, model, _chunk.PROMPT_VERSION, ctx_sha)[:16]}"


def submit(a: argparse.Namespace, env: dict[str, str]) -> int:
    blend = Path(a.blend)
    if not blend.is_file() or blend.suffix != ".blend":
        raise ValueError(f"{blend} is not a .blend file")
    _chunk.check_blend_path(blend.name)
    scene_name = _chunk.check_scene_name(a.scene) if a.scene is not None else None
    version = _blender.pinned_version(a.blender or _blender.DEFAULT_VERSION)
    model = _blender.model_name(version)
    ranges = _chunk.split_frames(*parse_frames(a.frames), a.chunk)
    if len(ranges) > MAX_CHUNKS:
        raise ValueError(f"{len(ranges)} chunks; at most {MAX_CHUNKS}: use a bigger --chunk")
    base_url, token, allow_http = transfer.broker_from_env(env)  # before any Blender run
    tag = secrets.token_hex(4)
    copy = blend.with_name(f".fleet-pack-{tag}.blend")
    report = blend.with_name(f".fleet-pack-{tag}.json")
    staging = Path(tempfile.mkdtemp(prefix="fleet-render-"))
    try:
        rep = pack(_blender_cmd(env, version), blend, copy, report)
        problems = [f"  missing: {p}" for p in rep.missing] + [
            f"  not supported (an image, clip, volume or cache sequence): {p}"
            for p in rep.unsupported
        ]
        if problems:
            raise Refused(
                "nothing was uploaded; fix these and submit again:\n" + "\n".join(problems)
            )
        if scene_name is not None and scene_name not in rep.scenes:
            raise Refused(
                f"{blend.name} has no scene {scene_name!r}; it has {', '.join(rep.scenes)}"
            )
        tar = staging / "scene.tar"
        sha = build_tar(archive_members(blend, copy, rep.external), tar)
        size = tar.stat().st_size
        if size > MAX_FOOTAGE_BYTES:
            raise Refused(
                f"the archive is {size} bytes; an input may be at most {MAX_FOOTAGE_BYTES} bytes "
                f"({MAX_FOOTAGE_BYTES // 1024**2} MiB, MAX_FOOTAGE_BYTES)"
            )
        batch = a.batch or f"render-{sha[:12]}"
        out = Path(a.out) if a.out else Path("renders") / batch
        (out / "contexts").mkdir(parents=True, exist_ok=True)
        files, chunks = [InputFile(tar, sha, 0)], []
        for i, (start, end) in enumerate(ranges):
            raw = _chunk.encode_chunk(_chunk.Chunk(start, end, blend.name, scene_name))
            ctx_sha = hashlib.sha256(raw).hexdigest()
            ctx_path = out / "contexts" / f"{ctx_sha}.json"
            ctx_path.write_bytes(raw)
            files.append(InputFile(ctx_path, ctx_sha, i + 1))
            chunks.append(
                {
                    "job_id": job_id(sha, model, ctx_sha, start),
                    "start": start,
                    "end": end,
                    "context_sha256": ctx_sha,
                }
            )
        uploaded, already = transfer.upload_via_broker(
            base_url, token, DATA_CLASS, files, allow_http
        )
        print(f"fleet-render: {uploaded} uploaded, {already} already there", flush=True)
        _write_json(
            out / RECORD,
            {
                "batch": batch, "blend": blend.name, "blender": version, "input_sha256": sha, "model": model,
                "prompt_version": _chunk.PROMPT_VERSION, "fps": rep.fps, "scene": scene_name, "chunks": chunks,
            },
        )  # fmt: skip
        statuses = [
            enqueue.post_job_with_retries(
                base_url,
                token,
                {
                    "job_id": c["job_id"],
                    "input_sha256": sha,
                    "model": model,
                    "prompt_version": _chunk.PROMPT_VERSION,
                    "context_sha256": c["context_sha256"],
                    "data_class": DATA_CLASS,
                    "batch": batch,
                    "shot": i,
                },  # fmt: skip
                allow_http,
            )
            for i, c in enumerate(chunks)
        ]
    finally:
        copy.unlink(missing_ok=True)
        report.unlink(missing_ok=True)
        shutil.rmtree(staging, ignore_errors=True)
    bad = sorted({int(s) for s in statuses if s != 201})
    if bad:
        print(
            f"fleet-render: unexpected statuses {bad}; submit again (it is idempotent)",
            file=sys.stderr,
        )
        return 1
    print(f"fleet-render: {len(chunks)} chunks queued as batch {batch} (record: {out / RECORD})")
    print(batch)
    return 0


def _batch(text: str) -> str:
    if not enqueue.BATCH.fullmatch(text):
        raise argparse.ArgumentTypeError(
            "a batch is lowercase letters, digits and -, up to 63 characters"
        )
    return text


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fleet-render", description="Render a .blend animation on the fleet."
    )
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("submit", help="pack, upload and queue a .blend animation")
    s.add_argument("blend")
    s.add_argument("--frames", required=True, help="FIRST-LAST, e.g. 1-240")
    s.add_argument("--chunk", type=int, default=10, help="frames per job (default 10)")
    s.add_argument("--blender", help="a pinned Blender version (default 5.2.3, the only pin today)")
    s.add_argument("--scene", help="render this scene of the file (default: its active scene)")
    s.add_argument(
        "--batch", type=_batch, help="batch label (default render-<12 hex of the archive>)"
    )
    s.add_argument("--out", help="where the record goes (default renders/<batch>)")
    return p


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    a = _parser().parse_args(argv)
    if _chunk is None:
        print(
            "fleet-render: the worker package is missing; run `uv run --project broker fleet-render`",
            file=sys.stderr,
        )
        return 2
    try:
        return submit(a, env)
    except Refused as e:
        print(f"fleet-render: {e}", file=sys.stderr)
        return 1
    except (UploadFailed, transfer.TransferError) as e:
        print(f"fleet-render: upload failed, no job registered: {e}", file=sys.stderr)
        return 1
    except _blender.RenderUnavailable as e:
        print(e, file=sys.stderr)
        return 1
    except ValueError as e:  # BadChunk too; messages never hold the token
        print(f"fleet-render: {e}", file=sys.stderr)
        return 2
```

In `broker/pyproject.toml` `[project.scripts]` add `fleet-render = "fleet_broker.render:main"`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `cd broker && uv sync --python 3.11 -q && uv run --python 3.11 pytest tests/test_render_submit.py -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add worker/src/fleet_worker/render/pack_blend.py broker/src/fleet_broker/render.py broker/pyproject.toml broker/tests/fake_broker.py broker/tests/fake_blender_pack.py broker/tests/test_render_submit.py
git commit -m "feat(render): fleet-render submit packs, refuses missing files and queues chunks (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: `fleet-render fetch` (and `--mp4`)

**Files:**
- Modify: `broker/src/fleet_broker/render.py` (add `fetch`, `unpack_result`, `encode_mp4`, the `fetch` subcommand)
- Test: `broker/tests/test_render_fetch.py`

**Interfaces:**
- Consumes: the record from Task 6; `transfer.job_states(base_url, token, job_ids, *, sign, allow_http) -> list[dict]` (`transfer.py:185`), `transfer.download(url, limit) -> bytes` (`transfer.py:207`); `chunk.MAX_RESULT_BYTES` (Task 4); `runner.write_result_zip` (Task 4, used by the tests to build results).
- Produces: `render.fetch(a, env) -> int` with exit 0 (every frame present; with `--mp4`, the mp4 written), 3 (frames still missing), 1 (an error), 2 (usage); `render.unpack_result(raw: bytes, start: int, end: int, frames_dir: Path) -> None`; `render._ffmpeg() -> list[str] | None` (tests replace it).

- [ ] **Step 1: Write the failing tests**

`broker/tests/test_render_fetch.py`:

```python
"""fleet-render fetch (ADR 0094): download the finished chunks, check each frame against its manifest hash, write
the frames in order, list what is missing, and exit 3 until every frame is there (scripts poll it)."""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from fake_broker import BROKER, FakeBroker
from fleet_broker import enqueue, render, transfer
from fleet_worker.render.runner import write_result_zip
from tokens import ADMIN

ENV = {"FLEET_ADMIN_TOKEN": ADMIN, "FLEET_BROKER_URL": BROKER}
CHUNKS = ((1, 3), (4, 6), (7, 8))


@pytest.fixture
def broker(monkeypatch) -> FakeBroker:
    b = FakeBroker()
    monkeypatch.setattr(enqueue, "_open", b.open)
    monkeypatch.setattr(enqueue, "_sleep", b.sleeps.append)
    monkeypatch.setattr(transfer, "_clock", b.clock)
    return b


def result_zip(
    tmp_path: Path, start: int, end: int, *, bad_hash=False, name=None, manifest_range=None
) -> bytes:
    d = tmp_path / f"z{start}"
    d.mkdir()
    frames = []
    for n in range(start, end + 1):
        p = d / f"frame_{n:05d}.png"
        p.write_bytes(f"png {n}".encode())
        frames.append((n, p))
    s, e = manifest_range or (start, end)
    manifest = {
        "schema": "render-result-v1", "blender": "9.9.9", "device": "CPU", "start": s, "end": e,
        "scene": None, "seconds_per_frame": 1.0,
        "frames": [{"frame": n, "file": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                   for n, p in frames],
    }  # fmt: skip
    if bad_hash:
        manifest["frames"][0]["sha256"] = "0" * 64
    if name:
        manifest["frames"][0]["file"] = name
    dest = d / "r.zip"
    write_result_zip(frames, manifest, dest)
    return dest.read_bytes()


def jid(start: int) -> str:
    return f"render-{start:05d}-0123456789abcdef"


def setup(tmp_path, broker, states=None, **zip_kw) -> Path:
    out = tmp_path / "out"
    out.mkdir()
    record = {
        "batch": "b1", "blend": "shot.blend", "blender": "9.9.9", "input_sha256": "a" * 64,
        "model": "blender-9.9.9", "prompt_version": "blender-v1", "fps": 24, "scene": None,
        "chunks": [{"job_id": jid(s), "start": s, "end": e, "context_sha256": "c" * 64} for s, e in CHUNKS],
    }  # fmt: skip
    (out / "jobs.json").write_text(json.dumps(record), encoding="utf-8")
    states = states or {}
    for s, e in CHUNKS:
        key = hashlib.sha256(jid(s).encode()).hexdigest()
        broker.jobs[jid(s)] = {
            "state": "queued",
            "attempts": 0,
            "data_class": "open",
            "result_key": key,
        }
        if states.get(s, "done") == "done":
            broker.finish(jid(s), result_zip(tmp_path, s, e, **(zip_kw if s == 1 else {})))
        else:
            broker.jobs[jid(s)]["state"] = states[s]
    return out


def fetch(out: Path, *extra) -> int:
    return render.main(["fetch", "b1", "--out", str(out), *extra], env=ENV)


def frames(out: Path) -> list[str]:
    return sorted(p.name for p in (out / "frames").iterdir())


def test_every_done_chunk_is_written_in_order_and_fetch_exits_0(tmp_path, broker):
    out = setup(tmp_path, broker)
    assert fetch(out) == 0
    assert frames(out) == [f"frame_{n:05d}.png" for n in range(1, 9)]
    assert (out / "frames" / "frame_00005.png").read_bytes() == b"png 5"


def test_a_pending_chunk_is_listed_and_fetch_exits_3_so_scripts_can_poll(tmp_path, broker, capsys):
    out = setup(tmp_path, broker, states={4: "leased"})
    assert fetch(out) == 3
    assert "frames still missing: 4-6" in capsys.readouterr().out
    broker.finish(
        jid(4),
        result_zip(tmp_path / "later", 4, 6) if (tmp_path / "later").mkdir() is None else b"",
    )
    assert fetch(out) == 0


def test_a_dead_chunk_names_the_requeue_command(tmp_path, broker, capsys):
    out = setup(tmp_path, broker, states={7: "dead"})
    assert fetch(out) == 3
    assert f"fleet-enqueue --requeue {jid(7)}" in capsys.readouterr().out


def test_a_frame_that_does_not_match_its_hash_is_not_written(tmp_path, broker, capsys):
    out = setup(tmp_path, broker, bad_hash=True)
    assert fetch(out) == 1
    assert "does not match its manifest hash" in capsys.readouterr().err
    assert not [n for n in frames(out) if n <= "frame_00003.png"]  # nothing of that chunk


def test_a_frame_name_that_could_escape_is_refused(tmp_path, broker):
    out = setup(tmp_path, broker, name="../evil.png")
    assert fetch(out) == 1
    assert not (out / "evil.png").exists() and not (out / "frames" / "evil.png").exists()


def test_a_result_for_another_range_is_refused(tmp_path, broker):
    out = setup(tmp_path, broker, manifest_range=(10, 12))
    assert fetch(out) == 1


def test_a_chunk_already_on_disk_is_not_downloaded_again(tmp_path, broker):
    out = setup(tmp_path, broker)
    fetch(out)
    broker.log.clear()
    assert fetch(out) == 0
    assert not [e for e in broker.log if e[0] in ("get", "states")]


def test_each_download_gets_a_freshly_signed_url(tmp_path, broker):
    out = setup(tmp_path, broker)
    broker.get_seconds = (
        400.0  # three downloads take 1200 s: one signing up front would expire (600 s)
    )
    assert fetch(out) == 0
    signed = [e for e in broker.log if e[0] == "states" and e[2] is True]
    assert len(signed) == 3


def test_mp4_waits_for_every_frame(tmp_path, broker, monkeypatch):
    out = setup(tmp_path, broker, states={4: "queued"})
    ran = []
    monkeypatch.setattr(render, "_ffmpeg", lambda: ["ffmpeg"])
    monkeypatch.setattr(render.subprocess, "run", lambda args, **kw: ran.append(args))
    assert fetch(out, "--mp4") == 3
    assert ran == []


def test_mp4_encodes_from_the_first_frame_at_the_files_frame_rate(tmp_path, broker, monkeypatch):
    out = setup(tmp_path, broker)
    ran = []
    monkeypatch.setattr(render, "_ffmpeg", lambda: ["ffmpeg"])
    monkeypatch.setattr(
        render.subprocess,
        "run",
        lambda args, **kw: ran.append(args) or subprocess.CompletedProcess(args, 0),
    )
    assert fetch(out, "--mp4") == 0
    (args,) = ran
    assert (
        args[args.index("-framerate") + 1] == "24" and args[args.index("-start_number") + 1] == "1"
    )
    assert args[args.index("-i") + 1] == str(out / "frames" / "frame_%05d.png")
    assert args[-1] == str(out / "b1.mp4")


def test_without_a_record_fetch_is_a_usage_error(tmp_path, broker, capsys):
    assert fetch(tmp_path / "nowhere") == 2
    assert "run `fleet-render submit` first" in capsys.readouterr().err
```

Note: in `test_a_pending_chunk_is_listed...`, replace the awkward `finish` line with two plain lines when you write it: `(tmp_path / "later").mkdir()` then `broker.finish(jid(4), result_zip(tmp_path / "later", 4, 6))`; `result_zip` builds under `d = tmp_path / f"z{start}"`, so pass `tmp_path / "later"` as its first argument.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd broker && uv run --python 3.11 pytest tests/test_render_fetch.py -q`
Expected: FAIL: `argparse` exits 2 with "invalid choice: 'fetch'".

- [ ] **Step 3: Implement**

Add to `render.py` (imports: `io`, `zipfile`):

```python
_FRAME_FILE = re.compile(r"frame_(\d{5})\.([A-Za-z0-9]{1,8})")


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _have_all(frames_dir: Path, start: int, end: int) -> bool:
    return all(len(list(frames_dir.glob(f"frame_{n:05d}.*"))) == 1 for n in range(start, end + 1))


def unpack_result(raw: bytes, start: int, end: int, frames_dir: Path) -> None:
    """Check every frame of one chunk's zip against its manifest, then write them all; nothing on any refusal."""
    label = f"chunk {start}-{end}"
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            manifest = json.loads(z.read("manifest.json"))
            if (manifest.get("start"), manifest.get("end")) != (start, end):
                raise Refused(f"{label}: the result is for another frame range")
            listed = {f.get("frame"): f for f in manifest.get("frames", []) if isinstance(f, dict)}
            verified = []
            for n in range(start, end + 1):
                entry = listed.get(n) or {}
                name = entry.get("file") if isinstance(entry.get("file"), str) else ""
                m = _FRAME_FILE.fullmatch(name)
                if m is None or int(m[1]) != n:
                    raise Refused(f"{label}: frame {n} is not in the result")
                data = z.read(f"frames/{name}")
                if hashlib.sha256(data).hexdigest() != entry.get("sha256"):
                    raise Refused(f"{label}: frame {n} does not match its manifest hash")
                verified.append((name, data))
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        raise Refused(f"{label}: not a readable render result ({type(e).__name__})") from None
    for name, data in verified:
        _write_atomic(frames_dir / name, data)


def _spans(frames: list[int]) -> str:
    out, frames = [], sorted(frames)
    i = 0
    while i < len(frames):
        j = i
        while j + 1 < len(frames) and frames[j + 1] == frames[j] + 1:
            j += 1
        out.append(f"{frames[i]}-{frames[j]}" if j > i else str(frames[i]))
        i = j + 1
    return ", ".join(out)


def _ffmpeg() -> list[str] | None:  # tests replace it
    found = shutil.which("ffmpeg")
    return [found] if found else None


def encode_mp4(frames_dir: Path, dest: Path, first: int, fps: float) -> int:
    cmd = _ffmpeg()
    if cmd is None:
        print("fleet-render: --mp4 needs ffmpeg on PATH", file=sys.stderr)
        return 1
    exts = {p.suffix for p in frames_dir.iterdir() if _FRAME_FILE.fullmatch(p.name)}
    if len(exts) != 1:
        print(
            f"fleet-render: --mp4 needs one image format; the frames have {sorted(exts)}",
            file=sys.stderr,
        )
        return 1
    (ext,) = exts
    args = [
        *cmd, "-y", "-loglevel", "error", "-framerate", f"{fps:g}", "-start_number", str(first),
        "-i", str(frames_dir / f"frame_%05d{ext}"),
        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(dest),
    ]  # fmt: skip
    done = subprocess.run(args, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        print(f"fleet-render: ffmpeg exit {done.returncode}", file=sys.stderr)
        return 1
    print(f"fleet-render: wrote {dest}")
    return 0


def fetch(a: argparse.Namespace, env: dict[str, str]) -> int:
    out = Path(a.out) if a.out else Path("renders") / a.batch
    path = out / RECORD
    if not path.is_file():
        raise ValueError(f"no record at {path}: run `fleet-render submit` first (or pass --out)")
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("batch") != a.batch:
        raise ValueError(f"{path} is the record of batch {record.get('batch')!r}, not {a.batch!r}")
    base_url, token, allow_http = transfer.broker_from_env(env)
    frames_dir = out / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    chunks = record["chunks"]
    todo = [c for c in chunks if not _have_all(frames_dir, c["start"], c["end"])]
    states = {}
    if todo:
        found = transfer.job_states(
            base_url, token, [c["job_id"] for c in todo], sign=False, allow_http=allow_http
        )
        states = {s["job_id"]: s["state"] for s in found}
    missing, stuck, errors, fetched = [], [], 0, 0
    for c in todo:
        span = list(range(c["start"], c["end"] + 1))
        state = states.get(c["job_id"], "unknown")
        if state != "done":
            missing += span
            if state in ("dead", "cancelled", "unknown"):
                stuck.append((c["job_id"], state))
            continue
        try:
            # Signed just before its own download: a URL lives 600 s and a chunk can be hundreds of MB.
            (signed,) = transfer.job_states(
                base_url, token, [c["job_id"]], sign=True, allow_http=allow_http
            )
            if not isinstance(signed.get("url"), str):
                raise Refused(
                    f"chunk {c['start']}-{c['end']}: the broker gave no URL for a done job"
                )
            raw = transfer.download(signed["url"], _chunk.MAX_RESULT_BYTES + 1)
            if len(raw) > _chunk.MAX_RESULT_BYTES:
                raise Refused(f"chunk {c['start']}-{c['end']}: the result is over the size cap")
            unpack_result(raw, c["start"], c["end"], frames_dir)
            fetched += 1
        except (Refused, transfer.TransferError) as e:
            print(f"fleet-render: {e}", file=sys.stderr)
            errors += 1
            missing += span
    total = sum(c["end"] - c["start"] + 1 for c in chunks)
    print(
        f"fleet-render: {fetched} chunks fetched; {total - len(missing)}/{total} frames in {frames_dir}"
    )
    if missing:
        print(f"fleet-render: frames still missing: {_spans(missing)}")
    for job, state in stuck:
        if state == "dead":
            print(
                f"fleet-render: job {job} is dead: `uv run --project broker fleet-enqueue --requeue {job}`"
            )
        else:
            print(f"fleet-render: job {job} is {state}: run the same `fleet-render submit` again")
    if errors:
        return 1
    if missing:
        return 3
    if a.mp4:
        return encode_mp4(
            frames_dir, out / f"{a.batch}.mp4", chunks[0]["start"], float(record["fps"])
        )
    return 0
```

In `_parser()` add:

```python
f = sub.add_parser(
    "fetch", help="download the finished frames of a batch (exit 3 while any is missing)"
)
f.add_argument("batch", type=_batch)
f.add_argument("--out", help="the folder submit wrote (default renders/<batch>)")
f.add_argument(
    "--mp4", action="store_true", help="encode BATCH.mp4 with ffmpeg once every frame is there"
)
```

In `main`, replace `return submit(a, env)` with `return submit(a, env) if a.command == "submit" else fetch(a, env)`, and split the transfer error message: `except UploadFailed` keeps "upload failed, no job registered"; `except transfer.TransferError as e: print(f"fleet-render: {e}", file=sys.stderr); return 1`. Update the module docstring's exit statuses: "fetch: 0 every frame present (and, with --mp4, the mp4 written), 3 frames still missing, 1 an error, 2 a usage error".

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd broker && uv run --python 3.11 pytest tests/test_render_fetch.py tests/test_render_submit.py -q`
Expected: all pass.

- [ ] **Step 5: Mutation check**

```bash
uv run --no-project scripts/mutate.py broker/src/fleet_broker/render.py 'if hashlib.sha256(data).hexdigest() != entry.get("sha256"):' 'if False:' --pkg broker -- tests/test_render_fetch.py -q
```
Expected: `CAUGHT`.

- [ ] **Step 6: Commit**

```bash
git add broker/src/fleet_broker/render.py broker/tests/test_render_fetch.py
git commit -m "feat(render): fleet-render fetch checks frame hashes, lists gaps, exits 3 until complete (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Machines, docs and the result-size config

Infra change here: run the `infra-reviewer` agent in the foreground before committing (Step 9), and never `terraform apply`.

**Amended by ruling 9 (homelab out):** skip the Ansible role, its tests and the Debian library list; everything else in this task stands (Colab notebook, Terraform result cap, worker version, runbook, ADR, glossary).

**Files:**
- Modify: `ansible/roles/fleet_worker/defaults/main.yml`, `tasks/main.yml`, `templates/fleet-worker.service.j2`
- Modify: `scripts/tests/test_ansible.py` (`:247-255`, `:290-304`), `scripts/tests/test_notebook.py` (`:216-231`), `scripts/tests/test_gcp_stack.py`
- Modify: `notebooks/fleet-worker.ipynb` (config cell 1, last cell 4) with the NotebookEdit tool
- Modify: `infra/gcp/fleet/variables.tf`, `infra/gcp/fleet/cloudrun.tf` (env block, after `FLEET_ADMIN_TOKEN` at `:119-127`)
- Modify: `worker/pyproject.toml` (version `0.0.9` -> `0.0.10`), `worker/uv.lock`, `broker/uv.lock`
- Modify: `docs/runbook.md` (new section), `docs/adr/0094-blender-render-jobs-and-multi-kind-workers.md` (amendment), `docs/adr/README.md` (index line if it carries status text), `GLOSSARY.md`

**Interfaces:**
- Consumes: `FLEET_RUNNER` lists (Task 5), `FLEET_CACHE`, `FLEET_INPUT_CACHE_GB` (Tasks 1, 3), `fleet-render` (Tasks 6-7).
- Produces: Ansible vars `fleet_worker_extras` (default `[]`), `fleet_worker_render_packages`, `fleet_worker_memory_max` (default `512M`), `fleet_worker_input_cache_gb` (default `1`); Terraform variable `max_result_bytes` (default `536870912`).

- [ ] **Step 1: Find the libraries Blender needs (Debian 13 for the homelab, Ubuntu 22.04 for Colab)**

With the Linux archive from Task 1 Step 1 extracted in its own empty folder `$PINS_DIR/x` (`tar -xJf ... -C "$PINS_DIR/x"`):

```bash
docker run --rm -v "$PINS_DIR/x:/b:ro" debian:trixie sh -c \
  'ldd /b/blender-5.2.3-linux-x64/blender | grep "not found"'
docker run --rm -v "$PINS_DIR/x:/b:ro" debian:trixie sh -c \
  'apt-get update -qq && apt-get install -y -qq apt-file >/dev/null && apt-file update -qq >/dev/null && for l in $(ldd /b/blender-5.2.3-linux-x64/blender | awk "/not found/{print \$1}"); do apt-file search -l "$l" | head -1; done' | sort -u
```

Expected: a short list of X/GL packages; the likely set is `libx11-6 libxi6 libxxf86vm1 libxfixes3 libxrender1 libxkbcommon0 libsm6 libice6 libgl1 libegl1`. Use what the probe prints. Verify the list closes the gap, on both images (repeat with `ubuntu:22.04`, Colab's base):

```bash
docker run --rm -v "$PINS_DIR/x:/b:ro" debian:trixie sh -c \
  'apt-get update -qq && apt-get install -y -qq --no-install-recommends <the list> >/dev/null && ldd /b/blender-5.2.3-linux-x64/blender | grep "not found" || echo ALL-FOUND'
```

Expected: `ALL-FOUND` on both images.

- [ ] **Step 2: Write the failing repo tests**

In `scripts/tests/test_ansible.py`, change the hardening parameter `"MemoryMax=512M",` (`:299`) to `"MemoryMax={{ fleet_worker_memory_max }}",` and add after `test_the_wheel_is_pinned_by_version_and_hash`:

```python
def test_render_is_off_by_default_and_its_libraries_install_only_with_the_extra():
    assert "fleet_worker_extras: []" in DEFAULTS
    assert "fleet_worker_memory_max: 512M" in DEFAULTS
    assert re.search(r"^fleet_worker_input_cache_gb: \d+$", DEFAULTS, re.MULTILINE)
    libs = task(WORKER, "Install the libraries Blender needs")
    assert 'name: "{{ fleet_worker_render_packages }}"' in libs
    assert "when: \"'render' in fleet_worker_extras\"" in libs
    assert "install_recommends: false" in libs


def test_render_caches_inside_the_state_directory():
    service = unit_section("Service")
    assert "Environment=FLEET_CACHE=/var/lib/fleet-worker/cache" in service
    assert "Environment=FLEET_INPUT_CACHE_GB={{ fleet_worker_input_cache_gb }}" in service
```

In `scripts/tests/test_notebook.py`, replace `test_the_runner_is_a_choice_and_smoke_stays_the_default` (`:216-222`) with:

```python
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
```

In `scripts/tests/test_gcp_stack.py`, add:

```python
def test_the_result_cap_holds_a_render_chunk_and_comes_from_a_variable():
    # 512 MiB: about 10 frames of 4K PNG per chunk (ADR 0094); S3's single-PUT ceiling is 5 GiB.
    run = block("cloudrun.tf", 'resource "google_cloud_run_v2_service" "broker"')
    assert re.search(
        r'name\s*=\s*"FLEET_MAX_RESULT_BYTES"\s*\n\s*value\s*=\s*tostring\(var\.max_result_bytes\)',
        run,
    )
    var = block("variables.tf", 'variable "max_result_bytes"')
    assert re.search(r"default\s*=\s*536870912\b", var)
    assert "5368709120" in var  # the validation's upper bound: S3's single PUT
```

Run: `uv run --no-project --python 3.11 --with pytest==9.2.0 pytest scripts/tests/test_ansible.py scripts/tests/test_notebook.py scripts/tests/test_gcp_stack.py -q`
Expected: the new tests and the changed MemoryMax parameter FAIL.

- [ ] **Step 3: Ansible role**

`defaults/main.yml`, after `fleet_worker_runner: echo`:

```yaml
# Job kinds that need more than the wheel (ADR 0094). `render`: the X/GL libraries Blender loads (found with ldd on
# the pinned builds, docs/runbook.md "Rendering on the fleet"); the worker downloads Blender itself, about 400 MB per
# pinned version, into FLEET_CACHE on first use. Also add render to fleet_worker_runner (echo,render).
fleet_worker_extras: []
fleet_worker_render_packages: [libx11-6, libxi6, libxxf86vm1, libxfixes3, libxrender1, libxkbcommon0, libsm6, libice6, libgl1, libegl1]
# The unit's memory cap. 512M fits echo. Blender renders inside the same cgroup: raise it with render, to the VM's
# RAM less about 300M for the OS (the VMs have 1 GB today, infra/homelab/main.tf).
fleet_worker_memory_max: 512M
# Cached render inputs, in GB (FLEET_INPUT_CACHE_GB): the VM disks are 8 GB and a Blender build takes about 1.2 GB.
fleet_worker_input_cache_gb: 1
```

(Use the Step 1 list for `fleet_worker_render_packages`.)

`tasks/main.yml`, after "Install the worker from the checked wheel":

```yaml
- name: Install the libraries Blender needs (render extra, ADR 0094)
  ansible.builtin.apt:
    name: "{{ fleet_worker_render_packages }}"
    state: present
    install_recommends: false
  when: "'render' in fleet_worker_extras"
  notify: Restart the worker
```

`templates/fleet-worker.service.j2`: replace `MemoryMax=512M` with `MemoryMax={{ fleet_worker_memory_max }}`, and after `Environment=FLEET_RESULTS_DIR=/var/lib/fleet-worker/results` add:

```ini
# Render (ADR 0094): Blender builds and cached inputs live in the state directory, the only writable place.
Environment=FLEET_CACHE=/var/lib/fleet-worker/cache
Environment=FLEET_INPUT_CACHE_GB={{ fleet_worker_input_cache_gb }}
```

- [ ] **Step 4: Notebook (use the NotebookEdit tool; keep outputs empty)**

Config cell (cell 1): replace the `RUNNER` comment and line with

```python
# What this worker does: "smoke" (a tiny check of the model server, the default), "pass1" (describes
# footage shots), "render" (Blender chunks, ADR 0094), or a list: "smoke,render", "pass1,render"
RUNNER = "smoke"
```

Last cell (cell 4): replace from `if RUNNER not in ("smoke", "pass1"):` through `pull_model = ...` with

```python
RUNNER_CHOICES = ("smoke", "pass1", "render", "smoke,render", "pass1,render")
if RUNNER not in RUNNER_CHOICES:
    raise SystemExit(f"RUNNER must be one of {', '.join(RUNNER_CHOICES)}, not {RUNNER!r}.")
names = RUNNER.split(",")
# The model to pull: pass1 uses the one pinned in the worker's models.lock (qwen3-vl:8b-instruct); if
# Ollama serves a different build under that name, the worker refuses to start and says so.
pull_model = "qwen3-vl:8b-instruct" if "pass1" in names else MODEL
if "render" in names:
    # Blender's X/GL libraries; the worker downloads Blender itself, sha256-pinned (ADR 0094). No FLEET_* here.
    RENDER_PACKAGES = [
        "libx11-6",
        "libxi6",
        "libxxf86vm1",
        "libxfixes3",
        "libxrender1",
        "libxkbcommon0",
        "libsm6",
        "libice6",
        "libgl1",
        "libegl1",
    ]
    subprocess.run(["apt-get", "update", "-qq"], check=True, env=clean_env)
    subprocess.run(
        ["apt-get", "install", "-y", "-qq", "--no-install-recommends", *RENDER_PACKAGES],
        check=True,
        env=clean_env,
    )
```

(use the Ubuntu list from Step 1), add `FLEET_CACHE="/content/fleet-cache",` to `worker_env.update(...)`, and wrap the pull:

```python
if "smoke" in names or "pass1" in names:
    subprocess.run(["/usr/local/bin/ollama", "pull", pull_model], check=True, env=clean_env)
```

In the intro (cell 0), under the RUNNER instructions, add one line: "`render` downloads Blender (about 400 MB) at each session's start, and spends units like any other job (ADR 0030)."

- [ ] **Step 5: Terraform: the result cap (no apply)**

`infra/gcp/fleet/variables.tf`:

```hcl
variable "max_result_bytes" {
  description = <<-EOT
    The largest result /upload-url signs for (FLEET_MAX_RESULT_BYTES). 512 MiB holds a render chunk of about 10
    frames of 4K PNG (ADR 0094); a description is kilobytes. S3's single PUT caps it at 5 GiB.
  EOT
  type        = number
  default     = 536870912

  validation {
    condition     = var.max_result_bytes >= 1 && var.max_result_bytes <= 5368709120
    error_message = "max_result_bytes must be 1 to 5368709120 (S3's single-PUT ceiling)."
  }
}
```

`infra/gcp/fleet/cloudrun.tf`, after the `FLEET_ADMIN_TOKEN` env block (`:119-127`):

```hcl
      # The result cap (ADR 0094): render chunks are zips of frames, hundreds of MB.
      env {
        name  = "FLEET_MAX_RESULT_BYTES"
        value = tostring(var.max_result_bytes)
      }
```

- [ ] **Step 6: Version bump**

`worker/pyproject.toml`: `version = "0.0.10"`. Then `cd worker && uv lock` and `cd broker && uv lock`.

- [ ] **Step 7: Docs**

`docs/runbook.md`: a new section after "## Running pass 1 from fleet-review (ADR 0069)" (`:902`):

````markdown
## Rendering on the fleet (ADR 0094)

Renders a `.blend` animation (Cycles) across whichever of your machines run a worker with `render` in its runner
list. Data class `open`: only the scene's own files leave the PC.

**Workers.** Each machine downloads the pinned Blender (about 400 MB per version, sha256-checked) into its cache on
first use: `FLEET_CACHE`, else `%LOCALAPPDATA%\fleet` (Windows) or `~/.cache/fleet`. Inputs are cached there too
(`FLEET_INPUT_CACHE_GB`, default 5), so a machine downloads each scene once.
- Laptop or PC (Windows): `FLEET_RUNNER=pass1,render` (or `render`), then start the worker as usual
  (`scripts/pc-worker.ps1` on the PC; ADR 0063: on demand only).
- Colab: set `RUNNER = "pass1,render"` (or `"render"`) in the notebook's config cell. Blender downloads again each
  session.
- Homelab: `fleet_worker_extras: [render]`, `fleet_worker_runner: echo,render` and a `fleet_worker_memory_max` that
  fits the VM, then `scripts/ansible-fleet.ps1`. Needs worker 0.0.10 or later in the role's pin.

**Submit** (on the PC, from the folder you want `renders\` in):

```powershell
./scripts/with-secrets.ps1 -- uv run --project broker fleet-render submit <path>\shot.blend --frames 1-240 --chunk 10
```

`--blender VERSION` picks a pinned Blender (default and only pin today: 5.2.3; another version is refused); `--scene NAME` for a scene other than the active one;
`--batch NAME` for a label (default `render-<12 hex>`). It packs the file with the same Blender; any missing file is
listed and nothing is uploaded. Image, clip and volume sequences are refused for now; a movie clip, volume or cache
that cannot be packed is sent beside the `.blend` if it sits under the `.blend`'s folder. The archive may be at
most 200 MiB. The last line printed is the batch name.

**Watch:** `fleet-dash` or `fleet-progress` with the batch name.

**Fetch:**

```powershell
./scripts/with-secrets.ps1 -- uv run --project broker fleet-render fetch <batch> --mp4
```

Frames land in `renders\<batch>\frames\` in order, each checked against its manifest hash. Exit 3 while frames are
missing (it lists them); a script can poll it. `--mp4` encodes `renders\<batch>\<batch>.mp4` with ffmpeg (on PATH)
once every frame is there, at the file's frame rate.

**Re-submit.** The same file, Blender and range queue nothing new: finished chunks are reused. A dead chunk:
`uv run --project broker fleet-enqueue --requeue <job id>` (fetch prints the id).

**Sizes.** A chunk's zip may be at most 512 MiB (`max_result_bytes`, infra/gcp/fleet): for 4K EXR use `--chunk 2`
or smaller. A job is given up after 6 hours.

**When it fails.** `model_error: blender exit N`: the worker log holds Blender's last 20 lines. A GPU failure is
retried on the CPU by itself (the manifest records the device). `bad_input: ... movie file`: set an image format
in the file's output settings.
````

`docs/adr/0094-blender-render-jobs-and-multi-kind-workers.md`: append

```markdown
## Amendment, 2026-12-07 (planning; Proposed with the rest)

Rulings made while planning (docs/superpowers/plans/2026-12-07-blender-render-jobs.md):
1. `fleet-render` is a console script of the broker package, run with `uv run --project broker`: the admin
   transfer clients it reuses live there. The worker's `[render]` extra is empty.
2. A runner that downloads its own input can declare `wants_context` and gets `fetch_context()`.
3. `/fail` carries `blender exit N`; Blender's last 20 lines go to the worker log (JobFailed details are codes only).
4. Render job ids are `render-<start>-<16 hex of the result key>`, independent of the batch, so a re-submit reuses
   finished chunks; a job keeps its first batch label.
5. Render inputs are cached by sha256 (FLEET_INPUT_CACHE_GB, default 5), re-hashed on reuse. Footage never is.
6. The pin table is keyed by version, with one row: 5.2.3 (the official portable builds). The job's model selects
   the build, so a second version is one more row; `submit --blender` defaults to 5.2.3 and refuses others.
7. The chunk context may name a scene (`-S`, placed before `-o`/`-s`/`-e`).
8. `fleet-render fetch` exits 3 while frames are missing.
9. Homelab VMs (1 GB, 1 core) render only after the maintainer sets the unit's memory cap (and, if needed, resizes).

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Content-derived render job ids | Batch-scoped ids | A job shows under its first batch only | Two batches share chunks often |
| Input cache for render only | Cache every input | Nothing for pass 1 (footage must not persist) | Another `open` kind reuses inputs |
| Lazy download of non-default Blender versions | Provision every pin at startup | A first job on a new version starts slower | A version's download fails often mid-job |
```

and in the ADR index `docs/adr/README.md`, keep 0094's line as is unless it summarises the decision (then add "amended 2026-12-07").

`GLOSSARY.md`: in **Capability** (`:53-56`), change the second line to "together with the models it can run (for `blender-v1`, the pinned Blender versions)." After **Context** add:

```markdown
**Render chunk**:
The frame range (and optionally the scene) one `blender-v1` **Job** renders, carried as its **Context** (ADR 0094).
_Avoid_: Tile, slice
```

- [ ] **Step 8: Run the repo tests and the worker tests**

Run: `uv run --no-project --python 3.11 --with pytest==9.2.0 pytest scripts/tests/test_ansible.py scripts/tests/test_notebook.py scripts/tests/test_gcp_stack.py scripts/tests/test_adr_index.py -q`
Expected: all pass.

- [ ] **Step 9: Infra review (foreground) and the plan for the maintainer**

Run the `infra-reviewer` agent in the foreground with: the diff command `git diff main -- ansible infra notebooks`, and the brief "Ansible: render extra (apt libraries, MemoryMax variable, FLEET_CACHE in the state dir); Terraform: FLEET_MAX_RESULT_BYTES env on the broker service from a validated variable, default 512 MiB; notebook: apt-get of X/GL libraries under clean_env. Check security and cost." Fix every finding, re-run the narrow tests.

Then, on the PC, show the maintainer the plan (do not apply):

```powershell
./scripts/tf-fleet.ps1 plan "-out=tfplan"
```

Expected: one in-place update of `google_cloud_run_v2_service.broker[0]` adding the `FLEET_MAX_RESULT_BYTES` env (a new revision), nothing else. Any other change: stop and ask. The maintainer applies it after review (`./scripts/tf-fleet.ps1 apply tfplan`), not this plan.

- [ ] **Step 10: Commit**

```bash
git add ansible scripts/tests/test_ansible.py scripts/tests/test_notebook.py scripts/tests/test_gcp_stack.py notebooks/fleet-worker.ipynb infra/gcp/fleet/variables.tf infra/gcp/fleet/cloudrun.tf worker/pyproject.toml worker/uv.lock broker/uv.lock docs/runbook.md docs/adr GLOSSARY.md
git commit -m "feat(render): machines, runbook and a 512 MiB result cap for render chunks (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 11: Gated follow-ups (the maintainer decides; list them in the PR body, do not do them here)**

1. Tag `worker-v0.0.10` after merge (tags are restricted; `.github/workflows/release-worker.yml`).
2. Then a follow-up PR: `fleet_worker_version: "0.0.10"`, its wheel sha256 (`gh attestation verify` first), `files/requirements.txt` re-exported, and `test_the_wheel_is_pinned_by_version_and_hash`'s version.
3. Homelab render settings: `fleet_worker_extras: [render]`, `fleet_worker_runner: echo,render`, `fleet_worker_memory_max` (about `700M` on today's 1 GB VMs), or a VM resize in `infra/homelab` first (an infra change with its own review and plan).
4. Apply the reviewed Terraform plan from Step 9.

---

### Task 9: Real-Blender smoke test, end-to-end run, learning log, full check

**Files:**
- Create: `worker/tests/test_render_smoke.py`
- Modify: `docs/learning-log.md`

**Interfaces:**
- Consumes: everything above.
- Produces: an opt-in test (`FLEET_BLENDER_SMOKE=1`), a learning-log entry.

- [ ] **Step 1: Write the opt-in smoke test**

`worker/tests/test_render_smoke.py`:

```python
"""The real Blender, opt-in (FLEET_BLENDER_SMOKE=1; never in CI): the pinned 5.2.3 build renders 3 frames of a
generated cube scene on the CPU through the render runner, and the pack script lists a missing texture. The first
run downloads about 400 MB into FLEET_CACHE (or the platform cache folder)."""

import hashlib
import io
import json
import os
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest
from fleet_worker.protocol import Job
from fleet_worker.render import blender
from fleet_worker.render import chunk as chunk_module
from fleet_worker.render.chunk import Chunk, encode_chunk
from fleet_worker.render.input_cache import InputCache
from fleet_worker.render.runner import make_render

pytestmark = pytest.mark.skipif(
    os.environ.get("FLEET_BLENDER_SMOKE") != "1",
    reason="opt-in: FLEET_BLENDER_SMOKE=1 runs the real Blender",
)

MAKE_SCENE = """
import sys
import bpy
out, missing = sys.argv[sys.argv.index("--") + 1 :][:2]
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 4
scene.render.resolution_x = scene.render.resolution_y = 64
scene.render.resolution_percentage = 100
scene.frame_start, scene.frame_end = 1, 3
scene.render.image_settings.file_format = "PNG"
cube = bpy.data.objects["Cube"]
cube.rotation_euler = (0, 0, 0)
cube.keyframe_insert("rotation_euler", frame=1)
cube.rotation_euler = (0, 0, 1.5)
cube.keyframe_insert("rotation_euler", frame=3)
if missing == "1":
    img = bpy.data.images.new("missing", 4, 4)
    img.source = "FILE"
    img.filepath = "//textures/not-here.png"
    img.use_fake_user = True
bpy.ops.wm.save_as_mainfile(filepath=out)
"""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture(scope="module")
def version() -> str:
    return blender.DEFAULT_VERSION


@pytest.fixture(scope="module")
def exe(version) -> Path:
    return blender.ensure_blender(version=version)


def make_scene(exe: Path, path: Path, missing: bool) -> None:
    subprocess.run(
        [str(exe), "-b", "-noaudio", "--factory-startup", "--python-expr", MAKE_SCENE, "--", str(path),
         "1" if missing else "0"],
        check=True, stdin=subprocess.DEVNULL, capture_output=True,
    )  # fmt: skip


def test_the_real_blender_renders_three_frames_on_the_cpu(exe, version, tmp_path):
    blend = tmp_path / "cube.blend"
    make_scene(exe, blend, missing=False)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        tf.add(blend, arcname="cube.blend")
    archive, ctx = buf.getvalue(), encode_chunk(Chunk(1, 3, "cube.blend"))
    job = Job("smoke", sha(archive), blender.model_name(version), "blender-v1", sha(ctx))
    runner = make_render(
        lambda v: [str(exe)], [version], InputCache(tmp_path / "cache"), force_cpu=True
    )
    raw = runner(
        job,
        lambda: None,
        fetch_input=lambda dest: dest.write_bytes(archive),
        fetch_context=lambda: ctx,
    )
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = sorted(n for n in z.namelist() if n.startswith("frames/"))
        assert names == [f"frames/frame_0000{n}.png" for n in (1, 2, 3)]
        assert all(z.read(n).startswith(b"\x89PNG") for n in names)
        manifest = json.loads(z.read("manifest.json"))
    assert manifest["device"] == "CPU" and manifest["blender"] == version
    print(f"seconds_per_frame={manifest['seconds_per_frame']}")


def test_the_pack_script_lists_a_missing_texture_and_saves_a_copy(exe, tmp_path):
    blend = tmp_path / "cube.blend"
    make_scene(exe, blend, missing=True)
    copy, report = tmp_path / ".copy.blend", tmp_path / "report.json"
    script = Path(chunk_module.__file__).with_name("pack_blend.py")
    subprocess.run(
        [str(exe), "-b", "-noaudio", "--factory-startup", "-Y", str(blend), "--python", str(script),
         "--", str(copy), str(report)],
        check=True, stdin=subprocess.DEVNULL, capture_output=True,
    )  # fmt: skip
    doc = json.loads(report.read_text(encoding="utf-8"))
    assert [Path(p).name for p in doc["missing"]] == ["not-here.png"]
    assert doc["fps"] == 24 and doc["scenes"] == ["Scene"] and copy.is_file()
```

- [ ] **Step 2: Run it skipped, then for real**

Run: `cd worker && uv run --python 3.11 pytest tests/test_render_smoke.py -q`
Expected: `2 skipped`.

Run (PowerShell on the PC, once; the PC worker must be off, ADR 0063): `$env:FLEET_BLENDER_SMOKE='1'; cd worker; uv run --python 3.11 pytest tests/test_render_smoke.py -q -s; Remove-Item Env:FLEET_BLENDER_SMOKE`
Expected: `2 passed`; note the download time and the `seconds_per_frame=` line for the log. If a bpy call fails (the Cycles device API or a pack attribute), fix it in `runner.DEVICE_EXPR` / `pack_blend.py` and re-run; record the failure in the learning log (record-failures rule).

- [ ] **Step 3: Commit the smoke test**

```bash
git add worker/tests/test_render_smoke.py
git commit -m "test(render): opt-in real-Blender smoke test for the runner and the pack script (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 4: Full check, once**

Make sure no other `check.sh` is running (another session's or yours), then run: `scripts/check.sh`
Expected: every stage's summary line says passed. Read the summary lines, not the exit status of a pipe.

- [ ] **Step 5: End-to-end run (the maintainer, after the Terraform apply and the worker release)**

The spec's one real run: submit a 24-frame animation with `--chunk 6`; the laptop and Colab workers take chunks; `fleet-render fetch <batch> --mp4` exits 0 with 24 ordered frames; compare one frame with a local render of the same file (noise only). Record: download time per machine, seconds per frame per device, archive size, chunk zip sizes, total wall time.

- [ ] **Step 6: Learning-log entry**

Append to `docs/learning-log.md`, with the numbers measured in Steps 2 and 5 (write "not run yet" for any not measured, never an estimate):

```markdown
## 2026-12-07: Blender render jobs on the fleet (ADR 0094)

**Built:** a second job kind, `blender-v1`: the worker downloads a pinned Blender (5.2.3) itself, takes several
kinds from one process (`FLEET_RUNNER=pass1,render`), caches render inputs by hash, and `fleet-render` submits a
`.blend` as chunked jobs and fetches hash-checked frames. No broker code changed: the result cap is configuration.

**Learned:**
- A job kind can be nothing more than a prompt version plus a "model" that means something else (the Blender
  version): the content-addressed result key did the rest, including reuse on re-submit, once job ids came from it.
- Blender runs its command-line arguments in order: `-S`, `-o`, `-s`, `-e` before `-a`, or they apply to nothing.
- tarfile's `data` filter (3.11.4+) checks links against the disk as it extracts; a name-only check misses chains.

**Numbers:** Blender download <MB, s> per machine; CPU seconds per frame (64x64 smoke) <s>; e2e 24 frames: archive
<MB>, chunk zips <MB>, wall time <min>, per device seconds per frame <...>.

**Failed / surprised:** <each failed attempt and what it taught, from Steps 2 and 5>
```

- [ ] **Step 7: Commit**

```bash
git add docs/learning-log.md
git commit -m "docs(learning-log): Blender render jobs, first runs (ADR 0094)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Spec coverage

| Spec item | Task |
|---|---|
| 1. Provisioning: pin table, cache, hash refusal, safe extraction, RenderUnavailable | 1 |
| 2. Runner: wants_input, render-chunk-v1, extraction guards, `-b -Y ... -a`, device order, log tail, zip + manifest, refusals | 2 (context), 3 (cache), 4 |
| 3. Multi-kind worker: comma FLEET_RUNNER, union, routing, dropped runner, exit when none | 5 |
| 4. submit: pack script, missing-file refusal, external files, deterministic tar, open upload, one job per chunk, batch name; fetch: download, manifest check, order, missing list, `--mp4`; 200 MiB input cap | 6, 7 |
| 5. FLEET_MAX_RESULT_BYTES 512 MB by configuration | 8 (Terraform, infra-reviewed, plan shown, not applied) |
| 6. Machines: homelab Ansible, Colab, laptop, PC | 8 (homelab enabling gated on the maintainer) |
| Failure handling table | 4 (exit, missing, empty, GPU fallback, escape), 1 (hash), 6 (missing textures) |
| Testing: unit list, opt-in smoke, e2e by the maintainer | 1-7, 9 |
| Coordinator additions: input cache, version-keyed pin table (one row, 5.2.3) with model-selects-build, scene, fetch exit code | 3, 1/4/5/6, 4/6, 7 |

## Execution handoff

The execution method (subagent-driven or native) is not chosen yet; the coordinator relays the choice. Tasks 1-5
are worker-side and build on each other's interfaces in order; 6-7 need 1 and 4; 8 needs 5-7; 9 needs everything.
