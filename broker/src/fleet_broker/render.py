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
`uv run --project broker fleet-render ...`: it uses the worker package, a dev dependency of this one.

Exit statuses: submit 0 queued, 1 refused or failed, 2 usage. fetch 0 every frame present (and, with --mp4, the
mp4 written), 3 frames still missing (scripts poll it), 1 an error, 2 a usage error."""

import argparse
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from . import enqueue, transfer
from .enqueue import InputFile, UploadFailed
from .limits import MAX_FOOTAGE_BYTES

try:
    from fleet_worker.protocol import result_key
    from fleet_worker.render import blender as _blender
    from fleet_worker.render import chunk as _chunk
    from fleet_worker.render.runner import _blender_env, _sha256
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
    # simulation caches kept on disk (fluid, geometry-nodes bakes, disk point caches): "<object>: <what> <path>"
    caches: list[str]


def _blender_cmd(env: dict[str, str], version: str) -> list[str]:  # tests replace it
    return [str(_blender.ensure_blender(env, version=version))]


def _write_atomic(path: Path, data: bytes) -> None:
    """Write to NAME.part, then rename: a reader never sees half a file, and an interrupted write leaves a
    .part file that the frame check ignores."""
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _write_json(path: Path, doc: dict) -> None:
    _write_atomic(path, (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def pack(cmd: list[str], blend: Path, copy: Path, report: Path) -> PackReport:
    script = Path(_chunk.__file__).with_name("pack_blend.py")
    args = [
        *cmd, "-b", "-noaudio", "--factory-startup", "-Y", str(blend),
        "--python", str(script), "--", str(copy), str(report),
    ]  # fmt: skip
    # no FLEET_* variable reaches Blender: the admin token lives in the environment
    done = subprocess.run(
        args,
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_blender_env(force_cpu=False),
    )
    if done.returncode != 0 or not report.is_file() or not copy.is_file():
        tail = "\n".join((done.stdout.splitlines() + done.stderr.splitlines())[-20:])
        raise Refused(f"packing the scene failed (Blender exit {done.returncode}):\n{tail}")
    doc = json.loads(report.read_text(encoding="utf-8"))
    return PackReport(
        doc["missing"],
        doc["external"],
        doc["unsupported"],
        float(doc["fps"]),
        doc["scenes"],
        doc["caches"],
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
        problems = (
            [f"  missing: {p}" for p in rep.missing]
            + [
                f"  not supported (an image, clip, volume or cache sequence): {p}"
                for p in rep.unsupported
            ]
            + [
                f"  not supported (a simulation cache on disk; frames would render without it): {c}"
                for c in rep.caches
            ]
        )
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
                },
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


_FRAME_FILE = re.compile(r"frame_(\d{5})\.([A-Za-z0-9]{1,8})")


def _have_all(frames_dir: Path, start: int, end: int) -> bool:
    """True when each frame of the chunk is on disk once. A leftover NAME.part from an interrupted download does
    not count, so it cannot make a finished chunk look incomplete for ever."""
    return all(
        sum(1 for p in frames_dir.glob(f"frame_{n:05d}.*") if p.suffix != ".part") == 1
        for n in range(start, end + 1)
    )


MANIFEST_MAX_BYTES = (
    1024**2
)  # one row per frame: far below this for any chunk of at most 500 frames


def _read_entry(z: zipfile.ZipFile, name: str, cap: int, label: str) -> bytes:
    """One zip entry, bounded twice: its declared size must be within cap, and the bytes it really holds must be
    exactly that size. A result is made by a worker machine, so its declared sizes can lie and a deflate bomb
    can expand far past them."""
    declared = z.getinfo(name).file_size
    if declared > cap:
        raise Refused(f"{label}: {name} is over its size cap")
    with z.open(name) as f:
        data = f.read(declared + 1)
    if len(data) != declared:
        raise Refused(f"{label}: {name} does not match its declared size")
    return data


def unpack_result(raw: bytes, start: int, end: int, frames_dir: Path) -> None:
    """Check every frame of one chunk's zip against its manifest, then write them all; nothing on any refusal.
    A frame name must be exactly frame_NNNNN.<ext> for its own number: no folder, no drive, no backslash, no `..`
    (the names come from the result, so they are not trusted)."""
    label = f"chunk {start}-{end}"
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            manifest = json.loads(_read_entry(z, "manifest.json", MANIFEST_MAX_BYTES, label))
            if not isinstance(manifest, dict):
                raise Refused(f"{label}: the manifest is not an object")
            if (manifest.get("start"), manifest.get("end")) != (start, end):
                raise Refused(f"{label}: the result is for another frame range")
            rows = manifest.get("frames")
            if not isinstance(rows, list):
                raise Refused(f"{label}: the manifest lists no frames")
            listed = {
                f.get("frame"): f
                for f in rows
                if isinstance(f, dict)
                and isinstance(f.get("frame"), int)
                and not isinstance(f.get("frame"), bool)
            }
            picked = []
            for n in range(start, end + 1):
                entry = listed.get(n) or {}
                name = entry.get("file") if isinstance(entry.get("file"), str) else ""
                m = _FRAME_FILE.fullmatch(name)
                if m is None or int(m[1]) != n:
                    raise Refused(f"{label}: frame {n} is not in the result")
                picked.append((n, name, entry))
            cap = _chunk.MAX_RESULT_BYTES
            if sum(z.getinfo(f"frames/{name}").file_size for _, name, _ in picked) > cap:
                raise Refused(f"{label}: the frames are over the size cap")
            verified = []
            for n, name, entry in picked:
                data = _read_entry(z, f"frames/{name}", cap, label)
                if hashlib.sha256(data).hexdigest() != entry.get("sha256"):
                    raise Refused(f"{label}: frame {n} does not match its manifest hash")
                verified.append((name, data))
    except (
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        RuntimeError,
        NotImplementedError,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
    ) as e:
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
    done = subprocess.run(args, check=False, stdin=subprocess.DEVNULL)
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
    f = sub.add_parser(
        "fetch", help="download the finished frames of a batch (exit 3 while any is missing)"
    )
    f.add_argument("batch", type=_batch)
    f.add_argument("--out", help="the folder submit wrote (default renders/<batch>)")
    f.add_argument(
        "--mp4", action="store_true", help="encode BATCH.mp4 with ffmpeg once every frame is there"
    )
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
        return submit(a, env) if a.command == "submit" else fetch(a, env)
    except Refused as e:
        print(f"fleet-render: {e}", file=sys.stderr)
        return 1
    except (UploadFailed, transfer.TransferError) as e:
        where = "upload failed, no job registered: " if a.command == "submit" else ""
        print(f"fleet-render: {where}{e}", file=sys.stderr)
        return 1
    except _blender.RenderUnavailable as e:
        print(e, file=sys.stderr)
        return 1
    except ValueError as e:  # BadChunk too; messages never hold the token
        print(f"fleet-render: {e}", file=sys.stderr)
        return 2
