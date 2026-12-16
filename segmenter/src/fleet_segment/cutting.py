"""`fleet-segment shots` (ADR 0052): cut each confirmed scene into shot clips and write manifest.tsv.

Everything it writes stays in the footage folder (<data>/<scene>/): copyrighted footage never enters the
repository. A clip is named by its SHA-256, so the source's title never reaches a file name or a message.
Reruns reuse clips whose file still has the manifest's hash; a changed confirmed window cuts the scene
again and removes what described the old shots (clips no row names, pass1-jobs.json, pass1/).
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from .edges import Edges
from .pipeline import _read_json, _scenes_of, sha256_file
from .progress import progress
from .shots import Row, format_manifest, parse_manifest, plan_rows, same_window, spans
from .table import SegmentError, write_atomic

SCENE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")  # the broker's rule for a scene id (ADR 0039)
MANIFEST = "manifest.tsv"


class SkipScene(SegmentError):
    """The scene is left untouched and reported as skipped; the run goes on."""


class ForeignManifest(SkipScene):
    """The scene already has a manifest this tool did not write (a hand-cut one): never overwritten."""


class LinkedFolder(SkipScene):
    """The scene folder, its shots/ or its pass1/ is a link: following it could write or delete elsewhere."""


@dataclass(frozen=True)
class ShotTools:
    edges: Callable[[Path, float, float], Edges]
    fps: Callable[[Path], float]
    cut: Callable[[Path, float, float, Path], str]  # -> sha256; the clip is <out_dir>/<sha256>.mp4
    sha256: Callable[[Path], str]


def cut_clip(video: Path, start: float, length: float, out_dir: Path, run=subprocess.run) -> str:
    """One clip with scripts/cut-clip.ps1's encoding; returns its SHA-256 (the file's name)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / f".cut-{uuid.uuid4().hex}.mp4"
    argv = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-i", str(video), "-t", f"{length:.3f}",
        "-an", "-vf", "scale=-2:720",
        "-c:v", "libx264", "-crf", "23", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(tmp),
    ]  # fmt: skip
    try:
        try:
            p = run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace")
        except FileNotFoundError as e:
            raise SegmentError("ffmpeg is not on PATH") from e
        if p.returncode != 0:
            raise SegmentError(f"ffmpeg could not cut the video at {start:.1f} s")
        sha = sha256_file(tmp)
        final = out_dir / f"{sha}.mp4"
        if final.is_file() and sha256_file(final) == sha:
            tmp.unlink()  # a healthy clip may be open in a player: replacing it fails on Windows
        else:
            os.replace(tmp, final)  # missing, or damaged under the same name
    except BaseException:  # Ctrl+C during ffmpeg too: no .cut-* file is left behind
        tmp.unlink(missing_ok=True)
        raise
    return sha


def _is_link(path: Path) -> bool:
    """A symlink, or on Windows any reparse point (a junction too; Path.is_junction needs 3.12)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    reparse = getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISLNK(st.st_mode) or bool(reparse)


def _drop_pass1(folder: Path) -> None:
    """Before a recut: the pass 1 record and results describe the old shots."""
    (folder / "pass1-jobs.json").unlink(missing_ok=True)
    if (folder / "pass1").exists():
        shutil.rmtree(folder / "pass1")  # errors stop the run: stale results must not survive


def _drop_clips(folder: Path, keep: set[str]) -> None:
    """After the manifest is written over one of ours: clips no row names (and leftover .cut-* files)."""
    for clip in (folder / "shots").glob("*.mp4"):
        if f"shots/{clip.name}" not in keep:
            clip.unlink()


def cut_scene(folder: Path, video: Path, start: float, end: float, tools: ShotTools) -> dict:
    """Cut one scene's window; returns counts only (no game text). Writes and deletes only inside
    `folder`, never through a link."""
    for part, name in (
        (folder, folder.name),
        (folder / "shots", "shots"),
        (folder / "pass1", "pass1"),
    ):
        if _is_link(part):
            raise LinkedFolder(
                f"{name} is a link or a cloud placeholder (reparse point): "
                "shots are only cut into real folders"
            )
    path = folder / MANIFEST
    old: list[Row] | None = None
    if path.is_file():
        try:
            old = parse_manifest(path.read_text(encoding="utf-8"), MANIFEST)
        except SegmentError as e:
            raise ForeignManifest(f"{e}: move manifest.tsv aside to cut this scene") from None
    recut = old is not None and not same_window(old, start, end)
    if old is not None and not recut:
        rows = old
    else:
        if recut:
            _drop_pass1(folder)  # first, so a failed cut cannot leave old results beside new shots
        cuts = tools.edges(video, start, end).cuts
        rows = plan_rows(spans(start, end, cuts, tools.fps(video)))
    done: list[Row] = []
    reused = 0
    for r in rows:
        if r.file and (folder / r.file).is_file() and tools.sha256(folder / r.file) == r.sha256:
            done.append(r)
            reused += 1
            continue
        sha = tools.cut(video, r.start, r.length, folder / "shots")
        done.append(replace(r, file=f"shots/{sha}.mp4", sha256=sha))
    write_atomic(path, format_manifest(done))
    if (
        old is not None
    ):  # shots/ is ours once our manifest was there; also sweeps a crashed run's orphans
        _drop_clips(folder, {r.file for r in done})
    return {
        "shots": len({r.shot for r in done}),
        "pieces": len(done),
        "cut": len(done) - reused,
        "reused": reused,
        "recut": recut,
    }


def cut_chapter(data: Path, chapter: str, only: list[str], tools: ShotTools) -> dict:
    """Cut every confirmed scene of the chapter (or the `only` ones); a scene that isn't confirmed is
    skipped with the reason."""
    ch = data / chapter
    confirmed_doc = _read_json(ch / "borders.confirmed.json")
    if confirmed_doc is None:
        raise SegmentError(
            f"no {chapter}/borders.confirmed.json: confirm scenes and run fleet-review export first"
        )
    confirmed = {s["scene"]: s for s in _scenes_of(confirmed_doc, "borders.confirmed.json")}
    placed_doc = _read_json(ch / "borders.json")
    if placed_doc is None:
        raise SegmentError(
            f"no {chapter}/borders.json: run fleet-segment run first (it names the video)"
        )
    source = placed_doc.get("source")
    if not isinstance(source, str) or not source:
        raise SegmentError("borders.json does not name its video (source)")
    video = data / source
    if not video.is_file():
        raise SegmentError("the video borders.json names (source) is not in the --data folder")
    placed = [s["scene"] for s in _scenes_of(placed_doc, "borders.json")]
    ids = list(dict.fromkeys(only or [*placed, *confirmed]))
    report: dict = {"chapter": chapter, "scenes": [], "skipped": []}
    for n, sid in enumerate(ids):
        progress("cut", n, len(ids), sid)
        if not SCENE_ID.fullmatch(sid):
            report["skipped"].append({"scene": sid, "reason": "not a counter id such as ch1-s007"})
            continue
        c = confirmed.get(sid)
        if c is None:
            report["skipped"].append({"scene": sid, "reason": "not confirmed in fleet-review"})
            continue
        try:
            counts = cut_scene(data / sid, video, float(c["start"]), float(c["end"]), tools)
        except SkipScene as e:  # caught before SegmentError, its base
            report["skipped"].append({"scene": sid, "reason": str(e)})
            continue
        except SegmentError as e:
            raise SegmentError(f"{sid}: {e}") from None
        except OSError as e:  # a file held open or read-only; the file's name only, never its path
            name = Path(e.filename).name if e.filename else "a file"
            reason = e.strerror or type(e).__name__
            raise SegmentError(
                f"{sid}: could not read, write or delete {name} ({reason})"
            ) from None
        report["scenes"].append({"scene": sid, **counts})
    progress("cut", len(ids), len(ids))
    return report
