"""The `pass1` runner: one mp4 shot of game footage in, one validated JSON observation out (Q151-Q157).

Pass 1 of the Metaphor description pipeline (#1013) records plain visual facts, by appearance, with
no names and no story order, so jobs run in any order and are cached. The runner:

  1. downloads the shot (hash-checked) into a temp dir, decodes it with PyAV, keeps a few frames
     in memory as JPEGs, and deletes the clip at once (frames are never stored or uploaded);
  2. sends all frames in one Ollama /api/chat message, with the JSON schema as `format`;
  3. validates the answer against schemas/pass1-v2.json; one repair retry, then bad_output;
  4. returns the validated JSON inside a small envelope that CODE writes (prompt version, model,
     model digest, frame count and times). Nothing in the envelope comes from model output.

`prompt_version` pass1-v2 covers the prompt file, the schema file AND the sampling constants in
VERSIONS: changing any of them means a new version (pass1-v3), or cached results would lie about
how they were made. pass1-v1 was the draft prompt (shipped in worker 0.0.3); it is not implemented
here, so this worker never claims a v1 job and v1 results are never mixed with v2 ones (Q163).
A runner failure is a JobFailed (loop.py), which the worker reports to /fail.
"""

import base64
import contextlib
import json
import logging
import shutil
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

import av
import httpx

from .dedupe import repeats
from .loop import JobFailed, Runner
from .ollama import (  # noqa: F401 (re-exported: tests and cli use pass1.check_models etc.)
    Answer,
    _capabilities,
    _chat,
    _check,
    _model_failure,
    check_models,
    validate_doc,
)
from .packaged import load_model_lock, load_prompt, load_schema, prompt_path  # noqa: F401 (re-exported)
from .packaged import resource as _resource  # noqa: F401 (tests patch pass1._resource)
from .protocol import Job

log = logging.getLogger(__name__)

PROMPT_VERSION = "pass1-v2"
# The runner's own wall-clock limit for one job, models included. Operational, not part of the
# version: it decides when a job is given up, not what a finished result says.
JOB_TIME_LIMIT_SECONDS = 900.0


@dataclass(frozen=True)
class Pass1Config:
    """Everything besides the prompt and schema files that shapes a result (Q154)."""

    seconds_per_frame: float  # one frame per this many seconds of shot duration
    min_frames: int
    max_frames: int
    edge_seconds: float  # frames fall inside [edge, duration - edge]: shot cuts blur the ends
    max_side: int  # the long side of a frame is scaled down to at most this many pixels
    # num_ctx and use_mmap=false: the project rule for the local AMD GPU (CLAUDE.md). seed and
    # num_predict make a run repeatable and bound a runaway answer.
    options: dict[str, Any] = field(default_factory=dict)


VERSIONS: dict[str, Pass1Config] = {
    "pass1-v2": Pass1Config(  # the same sampling as the pass1-v1 draft; only the prompt changed
        seconds_per_frame=2.0,
        min_frames=2,
        max_frames=8,
        edge_seconds=0.2,
        max_side=1280,
        options={
            "temperature": 0,
            "seed": 0,
            "num_ctx": 12288,
            "num_predict": 2048,
            "use_mmap": False,
        },
    ),
}


def validate_observation(doc: Any, version: str = PROMPT_VERSION) -> list[str]:
    """The problems with `doc` against the version's schema; empty when it is valid. Each is a
    path and a fixed phrase, never a piece of the document."""
    return validate_doc(doc, load_schema(version))


# --- sampling and decoding (Q154) ---


def plan_frame_times(duration: float, cfg: Pass1Config) -> list[float]:
    """Seconds into the shot to sample: one frame per cfg.seconds_per_frame of duration, clamped to
    min..max frames, evenly spaced from edge to duration - edge (both ends included)."""
    count = int(duration / cfg.seconds_per_frame + 0.5)
    count = max(cfg.min_frames, min(cfg.max_frames, count))
    # A shot under 4 x edge (0.8 s) pulls the edge in to a quarter of its length, so even a
    # 0.3 s shot gets 2 distinct times inside it (a half-way clamp gave one time twice).
    edge = min(cfg.edge_seconds, duration / 4)
    lo, hi = edge, duration - edge
    return [lo + (hi - lo) * i / (count - 1) for i in range(count)]


@dataclass(frozen=True)
class Frame:
    time: float  # seconds into the shot of the decoded frame
    jpeg: bytes
    width: int
    height: int


def _even(n: float) -> int:
    return max(2, round(n / 2) * 2)


def _to_jpeg(frame: "av.VideoFrame", max_side: int, start: float = 0.0) -> Frame:
    scale = min(1.0, max_side / max(frame.width, frame.height))
    width, height = _even(frame.width * scale), _even(frame.height * scale)
    small = frame.reformat(width=width, height=height, format="yuvj420p")
    codec = av.CodecContext.create("mjpeg", "w")
    codec.width, codec.height, codec.pix_fmt = width, height, "yuvj420p"
    codec.time_base = Fraction(1, 25)
    packets = codec.encode(small) + codec.encode(None)
    jpeg = b"".join(bytes(p) for p in packets)
    return Frame(round(float(frame.time or 0.0) - start, 3), jpeg, width, height)


def _bad_input(detail: str) -> JobFailed:
    return JobFailed("bad_input", detail, retryable=False)  # the same bytes fail the same way


# What a shot may be before it is decoded (the clips are cut at 720p, at most 30 s: this is a
# fence for a file that is not what the cutter made, not a tuning knob).
MAX_WIDTH, MAX_HEIGHT = 3840, 2160
MAX_SHOT_SECONDS = 120.0
MAX_STREAMS = 4


def _container_seconds(container) -> float | None:
    return container.duration / av.time_base if container.duration else None


def _stream_seconds(stream) -> float | None:
    return float(stream.duration * stream.time_base) if stream.duration else None


def _duration_seconds(container, stream) -> float:
    """The shot's length: the container's, else the stream's, else frames over frame rate (some
    muxers write no duration). 0.0 when none is known."""
    for got in (_container_seconds(container), _stream_seconds(stream)):
        if got:
            return got
    if stream.frames and stream.average_rate:
        return float(stream.frames / stream.average_rate)
    return 0.0


def _start_seconds(container, stream) -> float:
    """Where the stream's clock starts: a clip cut from a longer file may keep the original's."""
    if stream.start_time is not None:
        return float(stream.start_time * stream.time_base)
    if container.start_time is not None:
        return container.start_time / av.time_base
    return 0.0


def _check_caps(container, stream, seconds: float) -> None:
    """Refuse an oversized input from its headers, before a single frame is decoded."""
    if len(container.streams) > MAX_STREAMS:
        raise _bad_input(f"too many streams: {len(container.streams)}")
    width, height = stream.codec_context.width, stream.codec_context.height
    if width > MAX_WIDTH or height > MAX_HEIGHT:
        raise _bad_input(f"resolution too large: {width}x{height}")
    if seconds > MAX_SHOT_SECONDS:
        raise _bad_input(f"duration too long: {seconds:.0f}s")


def frame_times(
    path: Path, expired: Callable[[], bool] = lambda: False
) -> tuple[float, list[float]]:
    """The shot's duration and every decoded frame's time from the shot's own start. The same
    caps and errors as extract_frames."""
    try:
        with av.open(str(path), format="mp4", options={"protocol_whitelist": "file"}) as container:
            if not container.streams.video:
                raise _bad_input("no video stream")
            stream = container.streams.video[0]
            seconds = _duration_seconds(container, stream)
            if seconds <= 0:
                raise _bad_input("zero duration")
            _check_caps(container, stream, seconds)
            start = _start_seconds(container, stream)
            times: list[float] = []
            for frame in container.decode(stream):
                if expired():
                    raise JobFailed("timeout", "time limit", retryable=True)
                times.append(float(frame.time or 0.0) - start)
            if not times:
                raise _bad_input("no frames")
            return seconds, times
    except JobFailed:
        raise
    except (av.error.FFmpegError, OSError, ValueError) as e:
        raise _bad_input(f"cannot decode: {type(e).__name__}") from None


def extract_frames(
    path: Path,
    cfg: Pass1Config,
    expired: Callable[[], bool] = lambda: False,
    times: list[float] | None = None,
) -> list[Frame]:
    """Decode the shot and return JPEG frames at (or just after) the planned times (or `times`, when
    given), in order, with times counted from the shot's own start. Raises JobFailed: bad_input for
    a file PyAV cannot read, a video with no frames or one over the caps; timeout when `expired()`
    turns true."""
    try:
        # The input is untrusted bytes: only the mp4 demuxer (no sniffing for a playlist), and
        # only local files (no http(s)/concat/tcp references from inside the file).
        with av.open(str(path), format="mp4", options={"protocol_whitelist": "file"}) as container:
            if not container.streams.video:
                raise _bad_input("no video stream")
            stream = container.streams.video[0]
            seconds = _duration_seconds(container, stream)
            if seconds <= 0:
                raise _bad_input("zero duration")
            _check_caps(container, stream, seconds)
            start = _start_seconds(container, stream)
            targets = times if times is not None else plan_frame_times(seconds, cfg)
            picked: list[Frame] = []
            last, done = None, 0  # done: how many targets have been met
            for frame in container.decode(stream):
                if expired():
                    raise JobFailed("timeout", "time limit", retryable=True)
                last = frame
                t = float(frame.time or 0.0) - start
                if t >= targets[done]:
                    picked.append(_to_jpeg(frame, cfg.max_side, start))
                    # two targets can land on one frame of a very short shot: keep it once
                    while done < len(targets) and t >= targets[done]:
                        done += 1
                    if done == len(targets):
                        break
            if last is None:
                raise _bad_input("no frames")
            if done < len(targets):  # the file is shorter than it says: use the last frame
                picked.append(_to_jpeg(last, cfg.max_side, start))
            return picked
    except JobFailed:
        raise
    except (av.error.FFmpegError, OSError, ValueError) as e:
        raise _bad_input(f"cannot decode: {type(e).__name__}") from None


IMAGE_PIXELS_PER_TOKEN_CEILING = 2048
TEXT_CHARS_PER_TOKEN_CEILING = 8


def image_token_floor(frames: list[Frame], text: str) -> int:
    """The fewest prompt tokens the images and the text can cost together. Qwen3-VL reads one
    token per 32x32 pixels (about 900 for a 1280x720 frame); this assumes one per 2048, half
    that. Text is about 4 characters a token; this assumes 8. A healthy run is never below the
    sum, while a prompt that lost its images costs the text alone, which is below it however
    small the frames (measured: 2 frames of 640x360 + 900 chars = 2323 tokens, cached or not)."""
    images = sum(f.width * f.height // IMAGE_PIXELS_PER_TOKEN_CEILING for f in frames)
    return images + len(text) // TEXT_CHARS_PER_TOKEN_CEILING


# --- the model call: the client lives in ollama.py ---


def _problems(text: str) -> tuple[Any, list[str]]:
    try:
        doc = json.loads(text)
    except ValueError:
        return None, ["$: not valid JSON"]
    return doc, validate_observation(doc)


REPEAT_PENALTY = 1.15  # the retry's Ollama repeat_penalty (ADR 0135)
# on_screen_text is left out: a sign or caption can truly show three times
LIST_FIELDS = ("people", "actions")


def _loops(doc: dict) -> bool:
    """True when any list in the observation holds one item more than twice (a repetition loop)."""
    return any(repeats(doc.get(name) or []) for name in LIST_FIELDS)


# --- temp files (Q157) ---

TEMP_PREFIX = "fleet-pass1-"


def sweep_stale_temp(max_age_seconds: float = 2 * JOB_TIME_LIMIT_SECONDS) -> None:
    """Remove `fleet-pass1-*` dirs in the temp root older than max_age_seconds. Younger ones may
    belong to another worker on this machine, in the middle of a job. Never raises: a denied
    delete (Windows) is logged and left for the next start."""
    try:
        root = Path(tempfile.gettempdir())
        cutoff = time.time() - max_age_seconds
        for d in root.glob(f"{TEMP_PREFIX}*"):
            try:
                if d.is_dir() and d.stat().st_mtime < cutoff:
                    shutil.rmtree(d)
                    log.info("removed a stale pass1 temp dir")
            except OSError as e:
                log.warning("could not remove a stale pass1 temp dir: %s", type(e).__name__)
    except OSError as e:
        log.warning("temp sweep skipped: %s", type(e).__name__)


# --- the runner ---


def make_pass1(
    client: httpx.Client,
    digests: Mapping[str, str],
    clock: Callable[[], float] = time.monotonic,
    limit_seconds: float = JOB_TIME_LIMIT_SECONDS,
) -> Runner:
    """digests: the models this worker can run, with the digest check_models verified for each."""
    sweep_stale_temp()  # a crashed run (or a Windows file lock) may have left a clip behind

    def pass1(
        job: Job,
        keepalive: Callable[[], None],
        /,
        fetch_input: Callable[[Path], None] | None = None,
    ) -> bytes:
        cfg = VERSIONS[job.prompt_version]
        deadline = clock() + limit_seconds
        if fetch_input is None:
            raise _bad_input("no input available (S3 mode needed)")
        if job.model not in digests:
            raise JobFailed("model_error", "model not served here", retryable=True)

        # The clip lives in a temp dir only while it is decoded, whatever happens (Q157). The
        # frames stay in memory; nothing but the JSON result ever leaves this function.
        # ignore_cleanup_errors: on Windows a handle still open on the clip makes the removal
        # fail, and that must never turn a finished job into a crashed worker.
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX, ignore_cleanup_errors=True) as tmp:
            clip = Path(tmp) / "shot.mp4"
            try:
                fetch_input(clip)
                frames = extract_frames(clip, cfg, lambda: clock() > deadline)
            finally:
                with contextlib.suppress(OSError):
                    clip.unlink(missing_ok=True)

        content = load_prompt(job.prompt_version)
        images = [base64.b64encode(f.jpeg).decode("ascii") for f in frames]
        schema = load_schema(job.prompt_version)

        def ask(text: str, options: dict[str, Any] = cfg.options) -> str:
            floor = image_token_floor(frames, text)
            body = {
                "model": job.model,  # the job's model: the Result key names it
                "messages": [{"role": "user", "content": text, "images": images}],
                "stream": True,
                "think": False,  # a Thinking edition ignores this; check_models refuses those (ADR 0042)
                "format": schema,  # structured outputs
                "options": options,
            }
            answer = _chat(client, body, keepalive, lambda: clock() > deadline)
            # Both guards come before the text is looked at: when the prompt outgrows num_ctx,
            # Ollama silently drops the oldest messages (the images), and the model then invents
            # a description that can pass the schema. Such an answer must never become a result.
            if answer.done_reason == "length":
                detail = "output cut off (done_reason=length)"
                if answer.thinking_chars:
                    detail = (
                        f"output cut off: the model spent its budget reasoning "
                        f"({answer.thinking_chars} chars); use a non-thinking model"
                    )
                raise JobFailed("bad_output", detail, retryable=True)
            if answer.prompt_tokens is None or answer.prompt_tokens < floor:
                raise JobFailed(
                    "model_error",
                    f"prompt truncated: prompt_tokens={answer.prompt_tokens} floor={floor}",
                    retryable=True,
                )
            return answer.text

        text = ask(content)
        doc, problems = _problems(text)
        if problems:
            # One repair: the same images and prompt again, plus where the answer failed. The bad
            # answer is not sent back: it would only add context to a window that may be full.
            note = "\n\nyour previous output was invalid: " + "; ".join(problems[:5])
            text = ask(content + note)
            doc, problems = _problems(text)
            if problems:
                raise JobFailed(
                    "bad_output", f"invalid after repair: problems={len(problems)}", retryable=True
                )
        if _loops(doc):
            # A repetition loop (ADR 0135): one more try, same prompt and temperature 0, with a
            # repeat penalty. A second loop is a failed shot, like an invalid repair.
            text = ask(content, {**cfg.options, "repeat_penalty": REPEAT_PENALTY})
            doc, problems = _problems(text)
            if problems or _loops(doc):
                raise JobFailed(
                    "bad_output", f"repeating answer after retry: problems={len(problems)}",
                    retryable=True,
                )  # fmt: skip
        result = {
            "prompt_version": job.prompt_version,
            "model": job.model,
            "model_digest": digests[job.model],
            "input_sha256": job.input_sha256,
            "frame_count": len(frames),
            "frame_times": [f.time for f in frames],
            "observation": doc,
        }
        return (json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")

    pass1.prompt_versions = frozenset(VERSIONS)
    pass1.models = frozenset(digests)
    pass1.wants_input = True
    return pass1
