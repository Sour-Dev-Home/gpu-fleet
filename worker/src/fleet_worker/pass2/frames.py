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
) -> bytes:
    """The frame at t seconds, a JPEG of at most LONG_SIDE px on the long side, written to `out` and returned."""
    side = f"scale='if(gt(iw,ih),min({LONG_SIDE},iw),-2)':'if(gt(iw,ih),-2,min({LONG_SIDE},ih))'"
    argv = [exe, "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
            "-vf", side, "-q:v", "4", str(out)]  # fmt: skip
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

    def __init__(self, video: Path, grab: Callable[..., bytes] | None = None, exe: str = "ffmpeg"):
        self.video = video
        self._grab = grab or (lambda v, t, out: _grab(v, t, out, exe=exe))

    def one(self, t: float, out: Path) -> bytes:
        return self._grab(self.video, t, out)
