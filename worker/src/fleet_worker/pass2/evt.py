"""Metaphor in-engine event files (.EVT): who is on stage and who a camera likely shows (ADR 0076).

Only what the bible reads. Layout, from the mod's findings and the ADR's camera section: a header with the object
table (count, offset, size at +0x30, +0x34, +0x38) and the command table (+0x40, +0x44, +0x48). An object starts
with its id (u32) and type (u32); a person's resource id (u16 at +0x10) equals the script table's `speakerId`. A
command starts with a four-letter code, holds its object id at +0x08, a disabled flag at +0x0C (0 = enabled), its
start frame (30 fps) and duration at +0x10, +0x14, and its data's offset and size at +0x18, +0x1C.

The visibility output is a prior, never a filter: walking actors, occlusion and crowds are not modelled."""

import math
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

FPS = 30
PERSON, EXTRA = 0x01000101, 0x00040101  # object types that are character models
ASPECT = 16 / 9
LIKELY, POSSIBLE = "likely", "possible"
# Body height above the root in cm, GUESSES per resource id (nothing in the file holds a height); the first four
# are ch1's protagonist, Gallica, Russell and the Old Hermitess, eyeballed against the frames. Unknown: the default.
HEIGHTS: dict[int, int] = {1: 175, 11: 25, 81: 100, 80: 150}
DEFAULT_HEIGHT = 170  # GUESS
PROP_HEIGHT = 30  # GUESS: type 0x00040101 models are small
WIDTH_RATIO = 0.3  # GUESS: an actor's width as a share of their height, for the crop
SAMPLES = 10  # points from the root to the top: SAMPLES + 1
EDGE = 0.85  # a median visible point further from the centre than this (of 1.0 at the edge) is "near an edge"
MIN_INSIDE = 3  # fewer visible samples than this: only a head or a foot is in the frame
CAMERA_TOLERANCE = (
    0.25  # seconds: a camera begins this much before its shot's first frame and still belongs to it
)


class EvtError(ValueError):
    pass


@dataclass(frozen=True)
class Actor:
    obj: int
    kind: int
    resource: int


@dataclass(frozen=True)
class Cmd:
    code: str
    obj: int
    frame: int
    dur: int
    data: bytes


@dataclass(frozen=True)
class Evt:
    actors: list[Actor]
    cmds: list[Cmd]  # enabled commands only, in file order

    def speaker_resources(self) -> set[int]:
        """Resource ids of the person models; each equals a script table `speakerId`."""
        return {a.resource for a in self.actors if a.kind == PERSON}


def height_of(kind: int, resource: int) -> int:
    return HEIGHTS.get(resource, DEFAULT_HEIGHT) if kind == PERSON else PROP_HEIGHT


def parse(raw: bytes) -> Evt:
    def u(o: int) -> int:
        return struct.unpack_from("<I", raw, o)[0]

    try:
        if raw[:4] != b"EVT\x00":
            raise EvtError("not an event file (bad magic)")
        n_obj, at_obj, sz_obj = u(0x30), u(0x34), u(0x38)
        n_cmd, at_cmd, sz_cmd = u(0x40), u(0x44), u(0x48)
        actors = []
        for i in range(n_obj):
            o = at_obj + i * sz_obj
            if u(o + 4) in (PERSON, EXTRA):
                actors.append(Actor(u(o), u(o + 4), struct.unpack_from("<H", raw, o + 0x10)[0]))
        cmds = []
        for i in range(n_cmd):
            c = at_cmd + i * sz_cmd
            if u(c + 0x0C):
                continue
            at, size = u(c + 0x18), u(c + 0x1C)
            if at + size > len(raw):
                raise EvtError("a command's data lies beyond the end of the file")
            cmds.append(
                Cmd(
                    raw[c : c + 4].decode("latin1"),
                    u(c + 8),
                    u(c + 0x10),
                    u(c + 0x14),
                    raw[at : at + size],
                )
            )
    except struct.error as e:
        raise EvtError("truncated event file") from e
    return Evt(actors, cmds)


def read(path: Path) -> Evt:
    return parse(path.read_bytes())


def load_scenes(scenes: list[dict], folder: Path) -> dict[str, Evt]:
    """scene id -> its parsed event file, for each `kind: "evt"` scene whose event's .EVT is anywhere under `folder`
    (the layout the mod's extractor leaves, any letter case). A scene with no file (a movie, or not extracted) is
    left out; a file that is not an event file raises EvtError naming it."""
    found = {
        p.stem.lower(): p
        for p in sorted(folder.rglob("*"))
        if p.suffix.lower() == ".evt" and p.is_file()
    }
    out = {}
    for s in scenes:
        path = found.get(str(s.get("event", "")).lower()) if s.get("kind") == "evt" else None
        if path is not None:
            try:
                out[s["scene"]] = read(path)
            except EvtError as e:
                raise EvtError(f"{path.name}: {e}") from e
    return out


def frame_seconds(e: Evt, lines: list[dict]) -> Callable[[int], float]:
    """Seconds from the scene start for a command frame. The event's k-th `Msg_` (a line of dialogue) is its k-th
    heard line, so a frame is placed relative to the next `Msg_` at or after it; after the last one, from the end of
    the last heard line (the game waits for the line), 5 frames of slack. Needs the heard lines of THIS event."""
    msgs = sorted(c.frame for c in e.cmds if c.code == "Msg_")

    def seconds(frame: int) -> float:
        for k, m in enumerate(msgs):
            if m >= frame and k < len(lines):
                return lines[k]["t"] - (m - frame) / FPS
        k = min(len(msgs), len(lines)) - 1
        if k < 0:
            return frame / FPS
        return lines[k]["end"] + max(0, frame - msgs[k] - 5) / FPS

    return seconds


def _floats(data: bytes, at: int, n: int) -> list[float]:
    return list(struct.unpack_from(f"<{n}f", data, at))


def _project(pose: dict, point: tuple[float, float, float]) -> tuple[float, float] | None:
    """(x, y) in normalised screen units (the frame is [-1, 1]), or None behind the camera."""
    yaw, pitch = math.radians(pose["yaw"]), math.radians(pose["pitch"])
    fwd = (-math.sin(yaw) * math.cos(pitch), math.sin(pitch), -math.cos(yaw) * math.cos(pitch))
    right = (math.cos(yaw), 0.0, -math.sin(yaw))
    up = (
        right[1] * fwd[2] - right[2] * fwd[1],
        right[2] * fwd[0] - right[0] * fwd[2],
        right[0] * fwd[1] - right[1] * fwd[0],
    )
    d = [point[i] - pose["pos"][i] for i in range(3)]
    depth = sum(d[i] * fwd[i] for i in range(3))
    if depth <= 1:
        return None
    half = math.tan(math.radians(pose["fov"] / 2))
    return (sum(d[i] * right[i] for i in range(3)) / (depth * half * ASPECT),
            sum(d[i] * up[i] for i in range(3)) / (depth * half))  # fmt: skip


def _level(pose: dict, root: tuple[float, float, float], height: float) -> str | None:
    inside = []
    for k in range(SAMPLES + 1):
        q = _project(pose, (root[0], root[1] + height * k / SAMPLES, root[2]))
        if q and abs(q[0]) <= 1 and abs(q[1]) <= 1:
            inside.append(q)
    if not inside:
        return None
    centre = inside[len(inside) // 2]
    return LIKELY if len(inside) >= MIN_INSIDE and abs(centre[0]) <= EDGE else POSSIBLE


def _cameras(
    e: Evt, seconds: Callable[[int], float]
) -> list[tuple[float, dict, dict[int, tuple[float, float, float]], dict[int, bool]]]:
    """Each enabled camera command (`CSD_` sets a camera, `CMD_` moves it: its end pose) as (seconds, pose, where,
    hidden): actors are where the last enabled `MSD_` put them as of that frame; `MRgs` state 2 hides one."""
    ordered = sorted(
        enumerate(e.cmds), key=lambda ic: (ic[1].frame, ic[1].code not in ("MSD_", "MRgs"), ic[0])
    )
    where: dict[int, tuple[float, float, float]] = {}
    hidden: dict[int, bool] = {}
    out = []
    for _, c in ordered:
        if c.code == "MSD_" and len(c.data) >= 12:
            where[c.obj] = tuple(_floats(c.data, 0, 3))  # type: ignore[assignment]
        elif c.code == "MRgs" and len(c.data) >= 8:
            hidden[c.obj] = struct.unpack_from("<4i", c.data, 0)[1] == 2
        elif c.code in ("CSD_", "CMD_") and len(c.data) >= 0x24:
            v = _floats(c.data, 4, 8)
            pose = {"pos": v[0:3], "yaw": v[3], "pitch": v[4], "fov": v[6]}
            out.append((seconds(c.frame), pose, dict(where), dict(hidden)))
    return out


def poses(e: Evt, seconds: Callable[[int], float]) -> list[tuple[float, dict[int, str]]]:
    """Each enabled camera command as (seconds, {resource id: level})."""
    by_obj = {a.obj: a for a in e.actors}
    out = []
    for t, pose, where, hidden in _cameras(e, seconds):
        seen: dict[int, str] = {}
        for obj, a in by_obj.items():
            if obj not in where or hidden.get(obj):
                continue
            lvl = _level(pose, where[obj], height_of(a.kind, a.resource))
            if lvl and (seen.get(a.resource) != LIKELY):
                seen[a.resource] = lvl
        out.append((t, seen))
    return out


def speaker_box(
    e: Evt, seconds: Callable[[int], float], t: float, resource: int
) -> tuple[float, float, float, float] | None:
    """Where an actor is on screen at event time `t` (seconds from the scene start, as `seconds` places frames):
    (x0, y0, x1, y1), each 0..1 with y down, from the camera active then (the last enabled one at or before t) and
    the actor's held position. The root-to-head samples are projected as `_level` does; the width is a guess
    (WIDTH_RATIO of the height). None when the actor is hidden, behind the camera, not placed, or less than
    `likely` (a box on a half-seen actor is a wrong crop). A walking actor is where the camera command found them."""
    active = None
    for cam in sorted(_cameras(e, seconds), key=lambda c: c[0]):
        if cam[0] <= t:
            active = cam
    if active is None:
        return None
    _, pose, where, hidden = active
    best = None
    for a in e.actors:
        if a.resource != resource or a.obj not in where or hidden.get(a.obj):
            continue
        root, height = where[a.obj], height_of(a.kind, a.resource)
        if _level(pose, root, height) != LIKELY:
            continue
        yaw = math.radians(pose["yaw"])
        side = (math.cos(yaw), 0.0, -math.sin(yaw))
        half = WIDTH_RATIO * height / 2
        pts = []
        for k in range(SAMPLES + 1):
            for sgn in (-1, 1):
                q = _project(
                    pose,
                    (
                        root[0] + sgn * half * side[0],
                        root[1] + height * k / SAMPLES,
                        root[2] + sgn * half * side[2],
                    ),
                )
                if q:
                    pts.append(q)
        if pts:
            xs, ys = [q[0] for q in pts], [q[1] for q in pts]
            best = (
                max(0.0, (min(xs) + 1) / 2),
                max(0.0, (1 - max(ys)) / 2),
                min(1.0, (max(xs) + 1) / 2),
                min(1.0, (1 - min(ys)) / 2),
            )
            break
    return best


def shot_visibility(
    e: Evt, lines: list[dict], shots: list[tuple[int, float, float]]
) -> dict[int, dict[int, str]]:
    """{shot: {resource id: "likely" | "possible"}} (absent = not in frame). `lines` are the event's heard lines
    ({"t", "end"} seconds from the scene start), `shots` are (shot, start, end) from the same start. A shot takes
    the best level over the cameras that begin in it; one with no camera of its own keeps the previous camera."""
    timeline = sorted(poses(e, frame_seconds(e, lines)), key=lambda p: p[0])
    out: dict[int, dict[int, str]] = {}
    for shot, a, b in sorted(shots, key=lambda s: s[1]):
        mine = [p for t, p in timeline if a - CAMERA_TOLERANCE <= t < b - CAMERA_TOLERANCE]
        if not mine:
            before = [p for t, p in timeline if t < a - CAMERA_TOLERANCE]
            mine = before[-1:]
        best: dict[int, str] = {}
        for p in mine:
            for res, lvl in p.items():
                if lvl == LIKELY or res not in best:
                    best[res] = lvl
        out[shot] = best
    return out
