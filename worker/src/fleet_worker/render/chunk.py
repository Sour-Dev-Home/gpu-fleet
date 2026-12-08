"""A render chunk (ADR 0094): the frame range one `blender-v1` job renders, carried as the job's context, plus the
constants the runner and fleet-render share. Standard library only."""

import json
from dataclasses import dataclass

PROMPT_VERSION = "blender-v1"
CONTEXT_SCHEMA = "render-chunk-v1"
RESULT_SCHEMA = "render-result-v1"
MAX_FRAMES = 500
MAX_FRAME = 99_999  # frame_##### names: five digits
MAX_RESULT_BYTES = 512 * 1024**2  # the deployed broker's FLEET_MAX_RESULT_BYTES (536870912)
_KEYS = {"schema", "start", "end", "blend"}


class BadChunk(ValueError):
    """Not a valid render chunk. The message is codes only: safe to send to /fail."""


@dataclass(frozen=True)
class Chunk:
    start: int
    end: int
    blend: str
    scene: str | None = None  # None: the file's active scene


def check_blend_path(blend: object) -> str:
    if not isinstance(blend, str) or not blend.endswith(".blend") or len(blend) > 255:
        raise BadChunk("blend is not a .blend path")
    if blend.startswith("/") or "\\" in blend or ":" in blend or any(ord(c) < 32 for c in blend):
        raise BadChunk("blend is not a relative POSIX path")
    if any(part in ("", ".", "..") for part in blend.split("/")):
        raise BadChunk("blend has an empty, . or .. part")
    return blend


def check_scene_name(scene: object) -> str:
    """A plain Blender scene name: 1-63 characters, no separator or control character, not starting with "-" (it
    is passed as the argument after -S and must never read as a flag)."""
    if not isinstance(scene, str) or not 1 <= len(scene) <= 63:
        raise BadChunk("scene is not a name of 1 to 63 characters")
    if (
        scene.startswith("-")
        or "/" in scene
        or "\\" in scene
        or any(ord(c) < 32 or ord(c) == 127 for c in scene)
    ):
        raise BadChunk("scene is not a plain name")
    return scene


def _frame(value: object, name: str) -> int:
    if type(value) is not int:
        raise BadChunk(f"{name} is not an integer")
    if not 0 <= value <= MAX_FRAME:
        raise BadChunk(f"{name} is outside 0..{MAX_FRAME}")
    return value


def parse_chunk(raw: bytes) -> Chunk:
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise BadChunk("not JSON") from None
    if not isinstance(doc, dict) or not (_KEYS <= set(doc) <= _KEYS | {"scene"}):
        raise BadChunk("not a render chunk")
    if doc["schema"] != CONTEXT_SCHEMA:
        raise BadChunk("unknown schema")
    start, end = _frame(doc["start"], "start"), _frame(doc["end"], "end")
    if start > end:
        raise BadChunk("start is after end")
    if end - start + 1 > MAX_FRAMES:
        raise BadChunk(f"more than {MAX_FRAMES} frames")
    scene = check_scene_name(doc["scene"]) if "scene" in doc else None
    return Chunk(start, end, check_blend_path(doc["blend"]), scene)


def encode_chunk(chunk: Chunk) -> bytes:
    """Canonical JSON: sorted keys, no spaces, `scene` only when set. One chunk, one hash, one result key."""
    doc = {"schema": CONTEXT_SCHEMA, "start": chunk.start, "end": chunk.end, "blend": chunk.blend}
    if chunk.scene is not None:
        doc["scene"] = chunk.scene
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")


def split_frames(first: int, last: int, size: int) -> list[tuple[int, int]]:
    if not 0 <= first <= last <= MAX_FRAME:
        raise ValueError(f"frames must be 0 <= first <= last <= {MAX_FRAME}")
    if not 1 <= size <= MAX_FRAMES:
        raise ValueError(f"a chunk is 1 to {MAX_FRAMES} frames")
    return [(s, min(s + size - 1, last)) for s in range(first, last + 1, size)]
