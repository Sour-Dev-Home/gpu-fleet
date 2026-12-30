"""Speech to text in 10-minute chunks, cached in the footage folder (derived text: it never leaves it)."""

from __future__ import annotations

import json
import math
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from .table import SegmentError, write_atomic

CHUNK = 600.0
# A segment this long with this few words is Whisper failing, not silence: it is transcribed again (ADR 0152).
COLLAPSED_OVER = 40.0  # seconds
COLLAPSED_BELOW = 0.2  # words a second
PIECE = 28.0  # seconds, under Whisper's 30 s window


@dataclass(frozen=True)
class Segment:
    start: float  # first word's start, seconds from the start of the video
    end: float  # last word's end
    text: str


Transcriber = Callable[[Path, float, float], list[Segment]]


def cache_key(source_sha256: str, model: str) -> str:
    return f"{source_sha256[:16]}-{model}"


def cached_chunk(
    cache: Path,
    key: str,
    start: float,
    transcriber: Transcriber,
    source: Path,
    failed: list[tuple[Segment, str]] | None = None,
) -> list[Segment]:
    """One chunk's segments. `failed` collects the stretches whose second try raised, with the error's name."""
    path = cache / f"{key}-{int(start):07d}.json"
    segments = None
    if path.is_file():
        try:
            segments = [Segment(**d) for d in json.loads(path.read_text(encoding="utf-8"))]
        except (
            ValueError,
            TypeError,
            KeyError,
        ):  # JSONDecodeError and UnicodeDecodeError are ValueErrors
            pass  # a damaged chunk is transcribed again below
    if segments is None:
        segments = transcriber(source, start, CHUNK)
        _save(path, segments)
    return _heal(
        path, segments, start + CHUNK, transcriber, source, failed if failed is not None else []
    )


def _save(path: Path, segments: list[Segment]) -> None:
    write_atomic(path, json.dumps([asdict(s) for s in segments]))


def _words(segments: list[Segment]) -> int:
    return sum(len(s.text.split()) for s in segments)


def _collapsed(s: Segment) -> bool:
    length = s.end - s.start
    return length > COLLAPSED_OVER and _words([s]) / length < COLLAPSED_BELOW


def _pieces(lo: float, hi: float) -> list[tuple[float, float]]:
    """(start, length) of the second try's pieces: end to end from lo to hi, a tail under 1 s joined to the last."""
    n = math.ceil((hi - lo) / PIECE)
    if n > 1 and hi - lo - (n - 1) * PIECE < 1.0:
        n -= 1
    return [(lo + i * PIECE, PIECE if i < n - 1 else hi - lo - i * PIECE) for i in range(n)]


def _quiet(marker: Path) -> set[tuple[float, float]]:
    """(start, end) of the stretches a second try found nothing more in."""
    try:
        return {(a, b) for a, b in json.loads(marker.read_text(encoding="utf-8"))}
    except (OSError, ValueError, TypeError):  # none yet, or damaged: they are tried again
        return set()


def _again(
    transcriber: Transcriber, source: Path, lo: float, hi: float, others: list[Segment]
) -> list[Segment]:
    """What the second try hears from lo to hi: each time inside its own piece, nothing the others already hold."""
    out = []
    for at, length in _pieces(lo, hi):
        for s in transcriber(source, at, length):
            a = min(max(s.start, at), at + length)
            b = min(max(s.end, a), at + length)
            if s.text and not any(o.start <= (a + b) / 2 <= o.end for o in others):
                out.append(Segment(a, b, s.text))
    return out


def _heal(
    path: Path,
    segments: list[Segment],
    chunk_end: float,
    transcriber: Transcriber,
    source: Path,
    failed: list[tuple[Segment, str]],
) -> list[Segment]:
    """Transcribe each collapsed stretch again in short pieces (ADR 0152). More words replace it in the chunk file;
    otherwise it is kept and listed in the `.quiet` file beside it. Both are saved after each stretch. A second try
    that fails keeps the stretch as it is, for the next run to try, and adds it to `failed`."""
    marker = path.with_suffix(".quiet")  # its own file, so the chunk file keeps its shape
    quiet = _quiet(marker)
    for old in [s for s in segments if _collapsed(s)]:
        hi = min(old.end, chunk_end)  # the next chunk has its own audio
        if (old.start, old.end) in quiet or hi <= old.start:
            continue
        others = [s for s in segments if s is not old]
        try:
            new = _again(
                transcriber, source, old.start, hi, [s for s in others if not _collapsed(s)]
            )
        except Exception as e:  # noqa: BLE001 - any model or ffmpeg error: the text already there is still usable
            failed.append((old, type(e).__name__))
            continue
        if _words(new) > _words([old]):
            segments = sorted([*others, *new], key=lambda s: s.start)
            _save(path, segments)
        else:
            quiet.add((old.start, old.end))
            write_atomic(marker, json.dumps(sorted(quiet)))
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
