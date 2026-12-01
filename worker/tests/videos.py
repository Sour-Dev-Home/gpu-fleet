"""Tiny synthetic mp4 shots for the pass 1 tests: PyAV encodes them, no ffmpeg binary, no footage."""

from fractions import Fraction
from pathlib import Path

import av


def jpeg_size(data: bytes) -> tuple[int, int]:
    """(width, height) from a JPEG's start-of-frame marker."""
    i = 2
    while i < len(data):
        marker, length = data[i + 1], int.from_bytes(data[i + 2 : i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7 : i + 9], "big"), int.from_bytes(
                data[i + 5 : i + 7], "big"
            )
        i += 2 + length
    raise ValueError("no frame header")


def make_mp4(
    path: Path,
    seconds: float = 6,
    width: int = 320,
    height: int = 240,
    fps: int = 10,
    start_seconds: int = 0,
):
    """A moving-colour clip: every frame differs, so a frame is told apart by its colour.
    start_seconds: the first timestamp (a cut from a longer file keeps the original's clock)."""
    container = av.open(str(path), "w")
    stream = container.add_stream("libx264", rate=fps)
    stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
    if start_seconds:
        stream.codec_context.options = {"bf": "0"}  # no B-frames: the first pts is the start
    for i in range(int(seconds * fps)):
        frame = av.VideoFrame(width, height, "rgb24")
        frame.planes[0].update(bytes([(i * 3) % 256, 80, 160]) * (width * height))
        frame = frame.reformat(format="yuv420p")
        if start_seconds:
            frame.pts, frame.time_base = start_seconds * fps + i, Fraction(1, fps)
        for packet in stream.encode(frame):
            container.mux(packet)
    for packet in stream.encode():
        container.mux(packet)
    container.close()
    return path
