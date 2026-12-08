# Blender render jobs on the fleet: design

**Date:** 2026-12-07. **ADR:** [0094](../../adr/0094-blender-render-jobs-and-multi-kind-workers.md) (Proposed).
**Status:** approved in conversation by the maintainer, section by section (2026-12-07). The spec itself waits for review.

## Intent

What the maintainer said:
- Purpose C: real renders of their own Blender animations, and generalizing the fleet beyond video description as
  the main lesson.
- Renders are animations (Cycles), split by frame range. They don't know if their textures are packed.
- Data class `open`.
- Their own machines first (homelab, Colab, laptop; the PC later, since it can't spare the time now). Volunteers are
  phase two. No spot-check re-renders.
- Option 1: the worker downloads a pinned Blender itself. Option B: one worker offers several job kinds.

Assumptions, open to correction:
- Blender 5.2 LTS is the pin. It is the current LTS, supported until July 2028; 5.3 is the current stable.
- The output format and render settings come from the .blend file. The tools override only the output path and the
  frame range.

Success:
- One command renders a .blend animation across whichever of the maintainer's machines are on.
- The frames come back in order and match a local render of the same file, up to sampling noise.
- No broker code change.
- Re-submitting reuses the chunks that are already finished.

## How it fits what exists

- **The job kind is the prompt version** (`blender-v1`). The broker has no kind registry. A lease matches on the
  worker's declared `capabilities` and `models` (broker app.py `LeaseIn` and the claim). So a new kind needs no broker
  change.
- **One input and one optional context per job** (ADR 0012, 0025), and **one result blob per job** (loop.py's
  `Runner.__call__` returns bytes).
  - The packed archive is the input.
  - The chunk spec is the context.
  - A zip of the frames is the result.
- **Result key:** sha256 of (input, model, prompt_version, context) (ADR 0003/0012).
  - The model field carries the Blender version (`blender-5.2.x`).
  - The context carries the frame range.
  - So the same file, version and range give the same key, and a re-submit is a no-op for finished chunks.
- **Long jobs:** the worker loop heartbeats from a background thread while the runner runs. A chunk of many minutes
  keeps its lease without the runner calling `keepalive`.
- **Data class `open`:**
  - Presigned links work (ADR 0043).
  - Every maintainer worker token is already cleared for `open`: `pc`, `colab2`, the laptop, homelab.
  - Volunteers would be too, in phase two.

## Components

### 1. Blender provisioning (`fleet_worker.render.blender`)
- The pin is a table in code: version, then per platform (linux-x64, windows-x64) the official archive URL and its
  sha256.
- `ensure_blender() -> Path`:
  - returns the cached binary if it is there;
  - otherwise downloads to the cache dir (`FLEET_CACHE` or the platform cache dir) and checks the sha256;
  - extracts with path guards (no absolute paths, no `..`).
- A wrong hash refuses the build and leaves no partial cache.
- An unsupported platform raises `RenderUnavailable`. The worker then doesn't offer `blender-v1` (component 3).

### 2. Render runner (`fleet_worker.render.runner`, kind `blender-v1`)
- **`wants_input=True`:** it gets the archive as a file.
- **Context (JSON, schema `render-chunk-v1`):** `{"start": int, "end": int, "blend": "<path inside archive>"}`.
  Validated: 0 <= start <= end, at most 500 frames, and `blend` is a relative path inside the archive.
- **Steps:**
  1. Extract the archive to a fresh temp dir, with the same guards as component 1.
  2. Run `blender -b -Y <blend> -o <tmp>/out/frame_##### -s <start> -e <end> -a`, with a device-select Python
     expression passed through `--python-expr`. It runs before rendering and is not part of the file, so `-Y` still
     blocks the file's own scripts.
  3. Device order: OPTIX, then CUDA, then HIP, then CPU, taking the first with a usable device.
  4. Stream Blender's log to the worker log. Keep the last 20 lines for `/fail`.
- **Result:** a zip built by the worker, holding `frames/frame_NNNNN.<ext>` and `manifest.json`. The manifest
  lists the frames with their sha256, the device used, the Blender version and the seconds per frame.
- **Refusals:** a nonzero exit, a missing frame or an empty frame raises, so the loop reports `/fail`. Broker retries
  are the existing `max_attempts` (3).

### 3. Multi-kind worker (`fleet_worker.cli`, `loop`)
- `FLEET_RUNNER` accepts a comma list (`pass1,render`). The single-name form keeps working.
- A `MultiRunner` declares the union of `prompt_versions` and `models`, and sends each leased job to the runner whose
  set holds its `prompt_version`.
- A runner whose setup fails is dropped from the union, with one log line saying why. If none are left, the worker
  exits.
- Setup failures look like this:
  - Ollama is not reachable for `pass1`.
  - `RenderUnavailable` for `render`.

### 4. Maintainer tools (`fleet-render`, in the worker package's `[render]` extra)
- **`fleet-render submit scene.blend --frames 1-240 --chunk 10 [--batch NAME]`:**
  1. Runs the local Blender (from `ensure_blender`) headless with `-Y` and a pack script, which:
     - runs `file.pack_all` and `file.pack_libraries`;
     - lists every image, library, sound, font, movie clip, volume and cache path that is still external and doesn't
       exist;
     - saves to a temp copy.
  2. If anything is missing, it prints each path and exits 1 without uploading.
  3. Movie clips, volumes and simulation caches can't be packed. If they exist they are added to the archive beside
     the .blend at their relative paths. If they are outside the .blend's folder, it refuses.
  4. Builds `scene.tar` deterministically: sorted entries, fixed mtimes, so the same files give the same hash.
  5. Uploads it as `open` through `/inputs/upload-urls`, with the existing admin token through `with-secrets`.
  6. Queues one job per chunk through `POST /jobs`: `prompt_version=blender-v1`, `model=blender-5.2.x`, and the chunk
     context.
  7. Prints the batch name.
- **`fleet-render fetch BATCH [--out DIR] [--mp4]`:**
  1. Downloads the finished results through `/results/download-urls`.
  2. Checks each zip's manifest hashes.
  3. Writes the frames in order and lists the frames still missing.
  4. `--mp4` encodes with ffmpeg once every frame is present.
- The input size limit stays 200 MiB (MAX_FOOTAGE_BYTES applies to inputs). A bigger archive is refused with that
  number.

### 5. Broker configuration (no code)
- `FLEET_MAX_RESULT_BYTES` goes from 10 MB to 512 MB in the deployed config (Terraform variable or Cloud Run env).
- 512 MB holds about 10 frames of 4K PNG.
- That is a single S3 PUT, so it stays well below the 5 GiB ceiling.

### 6. Machines
| Machine | Setup |
|---|---|
| Homelab VMs | The Ansible worker role gains `fleet_worker_extras: [render]`. It installs the X/GL libraries Blender needs, listed by running `ldd` on the 5.2 binary. Runner list: `echo,render`. CPU. |
| Colab (`colab2`, Colab Pro with units per ADR 0030) | The notebook installs `[render]`, and the runner list adds `render`. Units are spent only while a session is open. |
| Laptop (8 GB GPU) | `pip install fleet-worker[render]`, runner list `pass1,render`. |
| PC | The same as the laptop, when the maintainer turns it on (on demand, ADR 0063). |
| Volunteers | Phase two: an onboarding doc and an `open`-only token. Out of scope here. |

## Failure handling
| Case | Behaviour |
|---|---|
| Blender exits nonzero, or a frame is missing or empty | `/fail` with the last 20 log lines; broker retries up to 3 |
| Colab disconnects mid-chunk | The lease expires and another worker takes the chunk; at most one chunk of work is lost |
| No GPU, or the GPU's backend fails | Falls back to CPU; the manifest records the device |
| The download hash is wrong | Refused; `blender-v1` isn't offered; one log line |
| The archive escapes its dir (`..`, absolute) | Refused before anything is written |
| Missing textures at submit | Listed; exit 1; nothing uploaded |
| Mixed devices across chunks | Slight noise differences; accepted (fixed seed, as set in the file) |

## Security
- `-Y` (`--disable-autoexec`) blocks scripts embedded in a .blend. The device selection is a separate
  `--python-expr` written by the worker.
- Archive and Blender-build extraction both refuse absolute paths, `..`, and links that point outside the target.
- Blender downloads come only from the pinned URLs and must match the pinned sha256.
- No new credentials: workers use their existing tokens, and submit uses the existing admin token through the vault.

## Testing
- **Unit tests, every one failing without its change:**
  - pin table lookup and hash refusal;
  - extraction guards;
  - context validation;
  - runner with a fake `blender` (a script that writes N frames, or fails, or skips one);
  - manifest and zip;
  - `MultiRunner` dispatch and the dropped runner;
  - comma `FLEET_RUNNER`;
  - deterministic tar (same hash twice);
  - submit refusing missing files (fake pack script output);
  - fetch ordering and missing-frame list.
- **Opt-in smoke test (`FLEET_BLENDER_SMOKE=1`, not in CI):** the real Blender renders 3 frames of a generated cube
  scene on CPU through the runner.
- **One end-to-end run by the maintainer:**
  - submit a short animation (24 frames, chunk 6);
  - homelab and laptop workers take chunks;
  - fetch gives 24 ordered frames;
  - record the times in the learning log.

## Out of scope
- Volunteers (phase two).
- Splitting stills into tiles.
- EEVEE.
- Job priorities.
- Spot-check re-renders (declined).
- A Blender container image (homelab uses pip through Ansible).
- GKE/Cloud Run rendering.
