"""One frame per bible candidate (ADR 0074, prompt bible-sf5): the middle of the candidate line's heard time, clamped
inside the candidate shot, grabbed from the maintainer's source video with ffmpeg at call time.

The frames are footage: they are written only to a temporary directory that the caller removes at the end of each
speaker, are sent only to the local model server, and are never stored, uploaded or committed."""

import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

LONG_SIDE = 448  # px on the long side; never scaled up (ADR 0074)
MARGIN = 0.3  # of the box's width and height, on each side, around a speaker's box (bible-sf6)
MIN_CROP = 0.2  # of the frame's height, in both directions in pixels: a tiny box still gets a readable crop
ASPECT = 16 / 9  # the source video's frame, to keep the minimum square in pixels
INSET = 0.1  # seconds kept clear of a shot's ends: a seek that lands on a cut shows the neighbouring shot


class FramesError(Exception):
    """The frames cannot be found or grabbed. The message holds paths' names and codes, never footage."""


def frame_time(line_t: float, line_end: float, shot_start: float, shot_end: float) -> float:
    """The middle of the line's heard time, clamped to [shot_start + inset, shot_end - inset] (the inset is
    min(INSET, a quarter of the shot), so a very short shot still gives a time inside it). Times are chapter
    (source) seconds."""
    inset = min(INSET, (shot_end - shot_start) / 4)
    mid = (line_t + line_end) / 2
    return min(max(mid, shot_start + inset), shot_end - inset)


def crop_rect(box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """The crop around a speaker's box (0..1, y down): the box plus MARGIN of its size on each side, at least MIN_CROP of
    the frame's height (and the same in pixels across), shifted back inside the frame at the edges rather than cut."""
    x0, y0, x1, y1 = box
    w, h = (x1 - x0) * (1 + 2 * MARGIN), (y1 - y0) * (1 + 2 * MARGIN)
    w, h = min(1.0, max(w, MIN_CROP / ASPECT)), min(1.0, max(h, MIN_CROP))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    nx, ny = min(max(cx - w / 2, 0.0), 1 - w), min(max(cy - h / 2, 0.0), 1 - h)
    return (nx, ny, min(1.0, nx + w), min(1.0, ny + h))


def source_video(data: Path, chapter: str) -> Path:
    """The chapter's source video: `source` in <data>/<chapter>/borders.json (fleet-review's borders file), relative
    to the data folder and kept inside it, as fleet-review serves it."""
    path = data / chapter / "borders.json"
    try:
        source = json.loads(path.read_text(encoding="utf-8"))["source"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise FramesError(
            f"{chapter}: cannot read the source video's name from {chapter}/borders.json "
            f"({type(e).__name__}); frames need it"
        ) from e
    video = (data / str(source)).resolve()
    if not video.is_relative_to(data.resolve()):
        raise FramesError(f"{chapter}: the source video is outside the data folder")
    if not video.is_file():
        raise FramesError(f"{chapter}: source video not found: {source}")
    return video


def ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        raise FramesError("ffmpeg is not on PATH; frames need it (or run with --no-frames)")
    return found


def grab(
    video: Path,
    t: float,
    out: Path,
    *,
    run: Callable = subprocess.run,
    exe: str = "ffmpeg",
    rect: tuple[float, float, float, float] | None = None,
) -> bytes:
    """The frame at t seconds, a JPEG of at most LONG_SIDE px on the long side, written to `out` and returned. With
    `rect` (0..1 fractions x0, y0, x1, y1) only that part of the full-size frame is kept, then scaled the same way."""
    side = f"scale='if(gt(iw,ih),min({LONG_SIDE},iw),-2)':'if(gt(iw,ih),-2,min({LONG_SIDE},ih))'"
    cut = ""
    if rect is not None:
        x0, y0, x1, y1 = rect
        cut = f"crop=iw*{x1 - x0:.5f}:ih*{y1 - y0:.5f}:iw*{x0:.5f}:ih*{y0:.5f}"
    argv = [exe, "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
            "-vf", (cut + "," if cut else "") + side, "-q:v", "4", str(out)]  # fmt: skip
    try:
        run(argv, check=True, capture_output=True, timeout=120)
        data = out.read_bytes()
    except (subprocess.SubprocessError, OSError) as e:
        raise FramesError(f"cannot grab a frame at {t:.1f}s ({type(e).__name__})") from e
    if not data:
        raise FramesError(f"no frame at {t:.1f}s: the time is past the end of the video?")
    return data


_grab = grab


class Frames:
    """The source video and how to grab from it; `grab` is replaceable for tests."""

    def __init__(
        self,
        video: Path,
        grab: Callable[..., bytes] | None = None,
        exe: str = "ffmpeg",
        crop: Callable[..., bytes] | None = None,
    ):
        self.video = video
        self._grab = grab or (lambda v, t, out: _grab(v, t, out, exe=exe))
        self._crop = crop or (lambda v, t, rect, out: _grab(v, t, out, exe=exe, rect=rect))

    def one(self, t: float, out: Path) -> bytes:
        return self._grab(self.video, t, out)

    def crop(self, t: float, rect: tuple[float, float, float, float], out: Path) -> bytes:
        return self._crop(self.video, t, rect, out)
