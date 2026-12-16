"""Previews and keyframes cut with ffmpeg, cached under <data>/review/cache by (source hash, window). A cut is
written to a unique temp name and renamed, so a failed or concurrent cut never leaves a half file in the cache."""

import hashlib
import math
import subprocess
import threading
import uuid
from collections.abc import Callable
from pathlib import Path

from . import files

MAX_PREVIEW_SECONDS = 600


# Ctrl+C goes to every process in the console; ffmpeg gets its own group so only the server stops
# and a cut in progress finishes instead of failing its request with a traceback.
if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):  # Windows
    _DETACH: dict = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
else:
    _DETACH = {"start_new_session": True}


def _ffmpeg(argv: list[str], running: set | None = None) -> None:
    """Run ffmpeg; `running` (if given) holds the Popen while it works so a shutdown can stop it."""
    p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **_DETACH)
    if running is not None:
        running.add(p)
    try:
        try:
            _, err = p.communicate(timeout=900)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            raise
    finally:
        if running is not None:
            running.discard(p)
    if p.returncode:
        raise subprocess.CalledProcessError(p.returncode, argv, stderr=err)


PROXY_FPS = 60  # the proxy is encoded with -r 60
GRID = (
    0.5  # the proxy has a keyframe every 30 frames at 60 fps; a stream copy starts exactly on one
)


def snap(t: float) -> float:
    """Down to the 0.5 s keyframe grid (437.97 -> 437.5); the epsilon keeps 438.0 from sliding to 437.5."""
    return max(0.0, math.floor(t / GRID + 1e-6) * GRID)


Span = tuple[float, float]  # a chapter's source seconds, start .. end


class Media:
    def __init__(self, data: Path, run: Callable[[list[str]], None] | None = None):
        self.cache = data / "review" / "cache"
        self._running: set = set()
        self._closing = False
        self._builder: threading.Thread | None = None
        self._run = run or (lambda argv: _ffmpeg(argv, self._running))
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def clean_stale_tmp(self) -> None:
        """Delete tmp-* files a killed run left in the cache (only that pattern, only that folder)."""
        for f in self.cache.glob("tmp-*"):
            if f.is_file():
                f.unlink(missing_ok=True)

    def close(self) -> None:
        """Server shutdown: stop the builder's ffmpeg (terminate, then kill) and remove its temp file."""
        self._closing = True
        for p in list(self._running):
            p.terminate()
        for p in list(self._running):
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        if self._builder is not None:
            self._builder.join(5)  # its cut fails and its own cleanup unlinks the temp file
        self.clean_stale_tmp()

    def _lock(self, name: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(name, threading.Lock())

    def _path(self, key: str, suffix: str) -> Path:
        return self.cache / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}{suffix}"

    @staticmethod
    def _span(span: Span) -> Span:
        return snap(span[0]), span[1]

    def _proxy_key(self, sha: str, span: Span) -> str:
        s, e = self._span(span)
        return f"proxy-v1|{sha}|{s:.3f}|{e:.3f}"

    def proxy_path(self, sha: str, span: Span) -> Path:
        return self._path(self._proxy_key(sha, span), ".mp4")

    def proxy_covers(self, sha: str, span: Span | None, start: float, end: float) -> bool:
        """True when the chapter's proxy is built and holds the window (start snapped down)."""
        if span is None:
            return False
        s, e = self._span(span)
        return s <= snap(start) and end <= e + 0.001 and self.proxy_path(sha, span).exists()

    def _encode_key(self, sha: str, start: float, end: float) -> str:
        # v3: 540p (the review screen never shows more), crf 26; a keyframe every 30 frames
        # (0.5 s at 60 fps) so one-frame steps seek quickly.
        return f"preview-v3-enc|{sha}|{start:.3f}|{end:.3f}"

    def _from_proxy(self, sha: str, span: Span | None, start: float, end: float) -> bool:
        """Cut this window from the proxy? Not once it has been encoded: one window keeps one file, because
        the browser fetches a video in byte ranges and ranges from two different cuts fail to decode."""
        return (
            self.proxy_covers(sha, span, start, end)
            and not self._path(self._encode_key(sha, start, end), ".mp4").exists()
        )

    def window_start(self, sha: str, span: Span | None, start: float, end: float) -> float:
        """Where a preview of this window really starts: snapped down when it is cut from the proxy."""
        return snap(start) if self._from_proxy(sha, span, start, end) else start

    def build_proxy(self, source: Path, sha: str, span: Span) -> Path:
        """The chapter's 540p proxy. One build per proxy at a time; a second caller waits, then finds the file."""
        s, e = self._span(span)
        if not 0 <= s < e:
            raise ValueError(f"bad proxy span {span}")
        key = self._proxy_key(sha, span)
        with self._lock(key):
            return self._cached(
                key,
                ".mp4",
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-ss",
                    f"{s:.3f}",
                    "-i",
                    str(source),
                    "-t",
                    f"{e - s:.3f}",
                    "-vf",
                    "scale=-2:540",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "26",
                    "-g",
                    "30",
                    "-keyint_min",
                    "30",
                    "-sc_threshold",
                    "0",
                    "-r",
                    "60",
                    "-c:a",
                    "aac",
                    "-movflags",
                    "+faststart",
                ],
            )

    def build_proxies_in_background(
        self,
        jobs: list[tuple[Path, str, Span]],
        on_error: Callable[[Exception], None] | None = None,
    ) -> threading.Thread:
        """One at a time, in a daemon thread: a failed build is reported and the next one still runs."""

        def work() -> None:
            for source, sha, span in jobs:
                if self._closing:
                    return
                try:
                    self.build_proxy(source, sha, span)
                except Exception as e:  # noqa: BLE001 - previews fall back to the slow path
                    if on_error:
                        on_error(e)

        t = threading.Thread(target=work, name="proxy-builder", daemon=True)
        self._builder = t
        t.start()
        return t

    def _cached(self, key: str, suffix: str, argv_without_out: list[str]) -> Path:
        self.cache.mkdir(parents=True, exist_ok=True)
        out = self._path(key, suffix)
        if out.exists():
            return out
        tmp = self.cache / f"tmp-{uuid.uuid4().hex}{suffix}"
        try:
            self._run([*argv_without_out, str(tmp)])
            files.replace(tmp, out)
        finally:
            tmp.unlink(missing_ok=True)
        return out

    def preview(
        self, source: Path, source_sha: str, start: float, end: float, span: Span | None = None
    ) -> tuple[Path, float]:
        """The cut file and the source time its t=0 is: decided once, so the two always agree."""
        if not (0 <= start < end and end - start <= MAX_PREVIEW_SECONDS):
            raise ValueError(f"bad preview window {start}-{end}")
        if self._from_proxy(source_sha, span, start, end):
            # A stream copy from the chapter's proxy: no encode. The start is on the keyframe grid, so the
            # copy begins exactly there (its t=0 is the snapped start; the page is told the same value).
            s = snap(start)
            offset = s - self._span(span)[0]
            out = self._cached(
                f"preview-v3|{source_sha}|{s:.3f}|{end:.3f}|{self._span(span)[0]:.3f}",
                ".mp4",
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-ss",
                    f"{offset:.3f}",
                    "-i",
                    str(self.proxy_path(source_sha, span)),
                    "-t",
                    f"{end - s:.3f}",
                    # -t alone overshoots by the B-frame delay (5 frames measured); the frame cap is exact
                    "-frames:v",
                    str(round((end - s) * PROXY_FPS)),
                    "-c",
                    "copy",
                    "-avoid_negative_ts",
                    # not make_zero: that shifts the first frame by the B-frame delay (0.05 s measured);
                    # the proxy's own timestamps already start at 0 on every keyframe boundary.
                    "disabled",
                    "-movflags",
                    "+faststart",
                ],
            )
            return out, s
        out = self._cached(
            self._encode_key(source_sha, start, end),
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
                "-vf",
                "scale=-2:540",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "26",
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
        return out, start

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
