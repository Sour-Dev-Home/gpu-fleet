"""Previews and keyframes cut with ffmpeg, cached under <data>/review/cache by (source hash, window). A cut is
written to a unique temp name and renamed, so a failed or concurrent cut never leaves a half file in the cache."""

import hashlib
import subprocess
import uuid
from collections.abc import Callable
from pathlib import Path

MAX_PREVIEW_SECONDS = 600


# Ctrl+C goes to every process in the console; ffmpeg gets its own group so only the server stops
# and a cut in progress finishes instead of failing its request with a traceback.
if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):  # Windows
    _DETACH: dict = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
else:
    _DETACH = {"start_new_session": True}


def _ffmpeg(argv: list[str]) -> None:
    subprocess.run(argv, check=True, capture_output=True, timeout=900, **_DETACH)


class Media:
    def __init__(self, data: Path, run: Callable[[list[str]], None] | None = None):
        self.cache = data / "review" / "cache"
        self._run = run or _ffmpeg

    def _cached(self, key: str, suffix: str, argv_without_out: list[str]) -> Path:
        self.cache.mkdir(parents=True, exist_ok=True)
        out = self.cache / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}{suffix}"
        if out.exists():
            return out
        tmp = self.cache / f"tmp-{uuid.uuid4().hex}{suffix}"
        try:
            self._run([*argv_without_out, str(tmp)])
            tmp.replace(out)
        finally:
            tmp.unlink(missing_ok=True)
        return out

    def preview(self, source: Path, source_sha: str, start: float, end: float) -> Path:
        if not (0 <= start < end and end - start <= MAX_PREVIEW_SECONDS):
            raise ValueError(f"bad preview window {start}-{end}")
        return self._cached(
            # v2: a keyframe every 30 frames (0.5 s at 60 fps) so one-frame steps seek quickly.
            f"preview-v2|{source_sha}|{start:.3f}|{end:.3f}",
            ".mp4",
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                f"{start:.3f}",
                "-i",
                str(source),
                "-t",
                f"{end - start:.3f}",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-g",
                "30",
                "-keyint_min",
                "30",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
            ],
        )

    def frame(self, source: Path, source_sha: str, t: float) -> Path:
        if t < 0:
            raise ValueError(f"bad frame time {t}")
        return self._cached(
            f"frame|{source_sha}|{t:.3f}",
            ".jpg",
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                f"{t:.3f}",
                "-i",
                str(source),
                "-frames:v",
                "1",
                "-vf",
                "scale=480:-2",
                "-q:v",
                "4",
            ],
        )
