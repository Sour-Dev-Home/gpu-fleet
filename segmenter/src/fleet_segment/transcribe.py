"""Speech to text in 10-minute chunks, cached in the footage folder (derived text: it never leaves it)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from .table import SegmentError, write_atomic

CHUNK = 600.0


@dataclass(frozen=True)
class Segment:
    start: float  # first word's start, seconds from the start of the video
    end: float  # last word's end
    text: str


Transcriber = Callable[[Path, float, float], list[Segment]]


def cache_key(source_sha256: str, model: str) -> str:
    return f"{source_sha256[:16]}-{model}"


def cached_chunk(
    cache: Path, key: str, start: float, transcriber: Transcriber, source: Path
) -> list[Segment]:
    path = cache / f"{key}-{int(start):07d}.json"
    if path.is_file():
        try:
            return [Segment(**d) for d in json.loads(path.read_text(encoding="utf-8"))]
        except (
            ValueError,
            TypeError,
            KeyError,
        ):  # JSONDecodeError and UnicodeDecodeError are ValueErrors
            pass  # a damaged chunk is transcribed again below
    segments = transcriber(source, start, CHUNK)
    write_atomic(path, json.dumps([asdict(s) for s in segments]))
    return segments


def _pcm(source: Path, start: float, length: float, run=subprocess.run) -> bytes:
    """Mono 16 kHz signed 16-bit audio of one chunk, as raw bytes."""
    argv = [
        "ffmpeg",
        "-v",
        "error",
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{length:.3f}",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "s16le",
        "-",
    ]
    try:
        p = run(argv, capture_output=True, check=False)
    except FileNotFoundError as e:
        raise SegmentError("ffmpeg is not on PATH") from e
    if p.returncode != 0:
        raise SegmentError(f"ffmpeg could not read the audio of {source.name} at {start:.0f} s")
    return p.stdout


def whisper(model_name: str) -> Transcriber:
    model = None

    def run(source: Path, start: float, length: float) -> list[Segment]:
        nonlocal model
        try:
            import numpy as np
            from faster_whisper import WhisperModel
        except ImportError as e:
            raise SegmentError(
                "transcribing needs the optional extra: uv sync --extra transcribe"
            ) from e
        if model is None:
            model = WhisperModel(model_name, device="cpu", compute_type="int8")
        audio = np.frombuffer(_pcm(source, start, length), np.int16).astype(np.float32) / 32768.0
        segments, _ = model.transcribe(
            audio, language="en", beam_size=1, vad_filter=True, word_timestamps=True
        )
        out = []
        for s in segments:
            words = s.words or []
            t0 = words[0].start if words else s.start
            t1 = words[-1].end if words else s.end
            out.append(Segment(round(start + t0, 3), round(start + t1, 3), s.text.strip()))
        return out

    return run
