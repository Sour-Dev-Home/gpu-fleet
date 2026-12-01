"""The `pass1` runner: one mp4 shot of game footage in, one validated JSON observation out (Q151-Q157).

Pass 1 of the Metaphor description pipeline (#1013) records plain visual facts, by appearance, with
no names and no story order, so jobs run in any order and are cached. The runner:

  1. downloads the shot (hash-checked) into a temp dir, decodes it with PyAV, keeps a few frames
     in memory as JPEGs, and deletes the clip at once (frames are never stored or uploaded);
  2. sends all frames in one Ollama /api/chat message, with the JSON schema as `format`;
  3. validates the answer against schemas/pass1-v1.json; one repair retry, then bad_output;
  4. returns the validated JSON inside a small envelope that CODE writes (prompt version, model,
     model digest, frame count and times). Nothing in the envelope comes from model output.

`prompt_version` pass1-v1 covers the prompt file, the schema file AND the sampling constants in
VERSIONS: changing any of them means a new version (pass1-v2), or cached results would lie about
how they were made. A runner failure is a JobFailed (loop.py), which the worker reports to /fail.
"""

import base64
import json
import logging
import re
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from importlib import resources
from pathlib import Path
from typing import Any

import av
import httpx

from .loop import JobFailed, Runner
from .protocol import Job
from .smoke import ModelServerUnavailable

log = logging.getLogger(__name__)

PROMPT_VERSION = "pass1-v1"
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
    "pass1-v1": Pass1Config(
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


# --- resources shipped in the package ---


def _resource(*parts: str):
    return resources.files("fleet_worker").joinpath(*parts)


def load_schema(version: str) -> dict:
    return json.loads(_resource("schemas", f"{version}.json").read_text(encoding="utf-8"))


def prompt_path(version: str):
    return _resource("prompts", f"{version}.txt")


def load_prompt(version: str) -> str:
    """The prompt text without its leading `# ` comment lines (the DRAFT notice)."""
    lines = prompt_path(version).read_text(encoding="utf-8").splitlines()
    while lines and lines[0].startswith("# "):
        lines.pop(0)
    return "\n".join(lines).strip() + "\n"


def load_model_lock() -> dict[str, str]:
    """models.lock: model name -> the full sha256 digest Ollama reports for it (Q155)."""
    return json.loads(_resource("models.lock").read_text(encoding="utf-8"))


# --- a small JSON Schema validator ---
# Enough for pass1-v1.json: type, enum, required, properties, additionalProperties: false,
# items, minLength/maxLength, minItems/maxItems. Hand-written so that a message can never quote
# what the model wrote (jsonschema's messages do), which must not reach the broker or the logs.

_TYPES: dict[str, Callable[[Any], bool]] = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _check(value: Any, schema: Mapping, path: str, out: list[str]) -> None:
    if "type" in schema and not _TYPES[schema["type"]](value):
        out.append(f"{path}: expected {schema['type']}")
        return
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{path}: not one of the allowed values")
        return
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            out.append(f"{path}: too short (min {schema['minLength']})")
        if len(value) > schema.get("maxLength", len(value)):
            out.append(f"{path}: too long (max {schema['maxLength']})")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append(f"{path}: too few items (min {schema['minItems']})")
        if len(value) > schema.get("maxItems", len(value)):
            out.append(f"{path}: too many items (max {schema['maxItems']})")
        for i, item in enumerate(value):
            _check(item, schema.get("items", {}), f"{path}[{i}]", out)
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                out.append(f"{path}: missing required property '{key}'")
        if schema.get("additionalProperties") is False and any(k not in props for k in value):
            out.append(f"{path}: unexpected property")  # never the name: it is the model's text
        for key, sub in props.items():
            if key in value:
                _check(value[key], sub, f"{path}.{key}", out)


def validate_observation(doc: Any, version: str = PROMPT_VERSION) -> list[str]:
    """The problems with `doc` against the version's schema; empty when it is valid. Each is a
    path and a fixed phrase, never a piece of the document."""
    out: list[str] = []
    _check(doc, load_schema(version), "$", out)
    return out


# --- sampling and decoding (Q154) ---


def plan_frame_times(duration: float, cfg: Pass1Config) -> list[float]:
    """Seconds into the shot to sample: one frame per cfg.seconds_per_frame of duration, clamped to
    min..max frames, evenly spaced from edge to duration - edge (both ends included)."""
    count = int(duration / cfg.seconds_per_frame + 0.5)
    count = max(cfg.min_frames, min(cfg.max_frames, count))
    lo = min(cfg.edge_seconds, duration / 2)
    hi = max(duration - cfg.edge_seconds, duration / 2)
    return [lo + (hi - lo) * i / (count - 1) for i in range(count)]


@dataclass(frozen=True)
class Frame:
    time: float  # seconds into the shot of the decoded frame
    jpeg: bytes
    width: int
    height: int


def _even(n: float) -> int:
    return max(2, round(n / 2) * 2)


def _to_jpeg(frame: "av.VideoFrame", max_side: int) -> Frame:
    scale = min(1.0, max_side / max(frame.width, frame.height))
    width, height = _even(frame.width * scale), _even(frame.height * scale)
    small = frame.reformat(width=width, height=height, format="yuvj420p")
    codec = av.CodecContext.create("mjpeg", "w")
    codec.width, codec.height, codec.pix_fmt = width, height, "yuvj420p"
    codec.time_base = Fraction(1, 25)
    packets = codec.encode(small) + codec.encode(None)
    jpeg = b"".join(bytes(p) for p in packets)
    return Frame(round(float(frame.time or 0.0), 3), jpeg, width, height)


def _bad_input(detail: str) -> JobFailed:
    return JobFailed("bad_input", detail, retryable=False)  # the same bytes fail the same way


def extract_frames(path: Path, cfg: Pass1Config) -> list[Frame]:
    """Decode the shot and return JPEG frames at (or just after) the planned times, in order.
    Raises JobFailed(bad_input) for a file PyAV cannot read or a video with no frames."""
    try:
        with av.open(str(path)) as container:
            if not container.streams.video:
                raise _bad_input("no video stream")
            stream = container.streams.video[0]
            seconds = (
                container.duration / av.time_base
                if container.duration
                else float(stream.duration * stream.time_base)
                if stream.duration
                else 0.0
            )
            if seconds <= 0:
                raise _bad_input("zero duration")
            targets = plan_frame_times(seconds, cfg)
            picked: list[Frame] = []
            last, done = None, 0  # done: how many targets have been met
            for frame in container.decode(stream):
                last = frame
                t = float(frame.time or 0.0)
                if t >= targets[done]:
                    picked.append(_to_jpeg(frame, cfg.max_side))
                    # two targets can land on one frame of a very short shot: keep it once
                    while done < len(targets) and t >= targets[done]:
                        done += 1
                    if done == len(targets):
                        break
            if last is None:
                raise _bad_input("no frames")
            if done < len(targets):  # the file is shorter than it says: use the last frame
                picked.append(_to_jpeg(last, cfg.max_side))
            return picked
    except JobFailed:
        raise
    except (av.error.FFmpegError, OSError, ValueError) as e:
        raise _bad_input(f"cannot decode: {type(e).__name__}") from None


# --- the model call ---

_OOM = re.compile(
    r"out of memory|\boom\b|cudamalloc|hipmalloc|unable to allocate|failed to allocate|"
    r"insufficient memory|not enough memory|requires more system memory",
    re.IGNORECASE,
)


def _model_failure(status: int, text: str) -> JobFailed:
    """Classify an Ollama error. The detail is the status only: the server's words can echo the
    prompt or the model's output."""
    detail = f"http={status}" if status != 200 else "error in stream"
    return JobFailed("oom" if _OOM.search(text) else "model_error", detail, retryable=True)


def _chat(
    client: httpx.Client,
    body: dict,
    keepalive: Callable[[], None],
    expired: Callable[[], bool],
) -> str:
    """One streamed /api/chat call; returns the answer text. Raises JobFailed on every failure."""
    if expired():
        raise JobFailed("timeout", "time limit", retryable=True)
    parts: list[str] = []
    try:
        with client.stream("POST", "/api/chat", json=body) as r:
            if r.status_code != 200:
                raise _model_failure(r.status_code, r.read().decode("utf-8", "replace"))
            for line in r.iter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except ValueError:
                    raise JobFailed("model_error", "unreadable stream", retryable=True) from None
                if isinstance(chunk, dict) and chunk.get("error"):
                    raise _model_failure(200, str(chunk["error"]))
                parts.append((chunk.get("message") or {}).get("content", ""))
                keepalive()
                if expired():
                    raise JobFailed("timeout", "time limit", retryable=True)
                if chunk.get("done"):
                    break
    except httpx.TimeoutException:
        raise JobFailed("timeout", "model read timeout", retryable=True) from None
    except httpx.TransportError as e:
        raise JobFailed("model_error", f"connection: {type(e).__name__}", retryable=True) from None
    return "".join(parts)


def _problems(text: str) -> tuple[Any, list[str]]:
    try:
        doc = json.loads(text)
    except ValueError:
        return None, ["$: not valid JSON"]
    return doc, validate_observation(doc)


# --- startup check (Q155) ---


def check_models(client: httpx.Client, lock: Mapping[str, str]) -> dict[str, str]:
    """Refuse to start unless every model in the lock is on the server with exactly the locked
    digest. Returns name -> digest. Logs the quantization Ollama reports for each."""
    try:
        tags = client.get("/api/tags").raise_for_status().json()
    except httpx.HTTPError as e:
        raise ModelServerUnavailable(
            f"fleet-worker: model server at {client.base_url} unreachable ({e!r})"
        ) from e
    have = {m["name"]: m for m in tags.get("models", [])}
    for name, wanted in lock.items():
        if name not in have:
            raise ModelServerUnavailable(
                f"fleet-worker: model {name!r} not on the model server; run `ollama pull {name}`"
            )
        got = str(have[name].get("digest", "")).removeprefix("sha256:")
        if got != wanted:
            raise ModelServerUnavailable(
                f"fleet-worker: model {name!r} on the model server has digest {got[:12] or 'none'}, "
                f"but models.lock pins {wanted[:12]}: a different build would give results the "
                "cache cannot tell apart. Pull the pinned build, or update models.lock in a new "
                "prompt version."
            )
        quant = (have[name].get("details") or {}).get("quantization_level", "unknown")
        log.info("model %s digest %s quantization %s", name, got[:12], quant)
    return {name: str(wanted) for name, wanted in lock.items()}


# --- the runner ---


def make_pass1(
    client: httpx.Client,
    digests: Mapping[str, str],
    clock: Callable[[], float] = time.monotonic,
    limit_seconds: float = JOB_TIME_LIMIT_SECONDS,
) -> Runner:
    """digests: the models this worker can run, with the digest check_models verified for each."""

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
        with tempfile.TemporaryDirectory(prefix="fleet-pass1-") as tmp:
            clip = Path(tmp) / "shot.mp4"
            fetch_input(clip)
            frames = extract_frames(clip, cfg)

        prompt = {
            "role": "user",
            "content": load_prompt(job.prompt_version),
            "images": [base64.b64encode(f.jpeg).decode("ascii") for f in frames],
        }
        schema = load_schema(job.prompt_version)

        def ask(messages: list[dict]) -> str:
            body = {
                "model": job.model,  # the job's model: the Result key names it
                "messages": messages,
                "stream": True,
                "think": False,  # qwen3 would otherwise spend the tokens on hidden reasoning
                "format": schema,  # structured outputs
                "options": cfg.options,
            }
            return _chat(client, body, keepalive, lambda: clock() > deadline)

        text = ask([prompt])
        doc, problems = _problems(text)
        if problems:
            # One repair: the model sees its own answer and where it failed, never more.
            fix = "your JSON failed validation: " + "; ".join(problems[:5])
            text = ask(
                [prompt, {"role": "assistant", "content": text}, {"role": "user", "content": fix}]
            )
            doc, problems = _problems(text)
            if problems:
                raise JobFailed(
                    "bad_output", f"invalid after repair: problems={len(problems)}", retryable=True
                )
        result = {
            "prompt_version": job.prompt_version,
            "model": job.model,
            "model_digest": digests[job.model],
            "frame_count": len(frames),
            "frame_times": [f.time for f in frames],
            "observation": doc,
        }
        return (json.dumps(result, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")

    pass1.prompt_versions = frozenset(VERSIONS)
    pass1.models = frozenset(digests)
    pass1.wants_input = True
    return pass1
