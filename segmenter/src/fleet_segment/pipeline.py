"""Wiring: transcribe, align, place, write (spec: Commands, Reruns and fleet-review)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .align import GOOD, Match, align
from .borders import Calibration, assign_ids, map_blank, mark_overlaps, place, place_missing
from .calibrate import fit, samples_from
from .edges import Edges
from .plot import svg
from .table import Scene, SegmentError, load_chapter, write_atomic
from .transcribe import CHUNK, Segment, Transcriber, cache_key, cached_chunk


@dataclass(frozen=True)
class Job:
    data: Path
    chapter: str
    source: Path
    table: Path
    start_at: float = 0.0
    max_hours: float = 6.0
    model: str = "small"


@dataclass(frozen=True)
class Tools:
    transcriber: Transcriber
    edges: Callable[[Path, float, float], Edges]
    duration: Callable[[Path], float]
    sha256: Callable[[Path], str]
    producer: str


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise SegmentError(f"{path.name} is not valid JSON") from e
    if not isinstance(doc, dict):
        raise SegmentError(f"{path.name} is not a JSON object")
    return doc


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _scenes_of(doc: dict | None, name: str) -> list[dict]:
    """The scene entries of a borders file, checked so later code can trust them."""
    scenes = (doc or {}).get("scenes", [])
    if not isinstance(scenes, list):
        raise SegmentError(f"{name} has no list of scenes")
    for s in scenes:
        if not isinstance(s, dict):
            raise SegmentError(f"{name} has a scene that is not an object")
        for key in ("scene", "start", "end"):
            if key not in s:
                raise SegmentError(f"{name} has a scene with no {key}")
        if not isinstance(s["scene"], str):
            raise SegmentError(f"{name} has a scene id that is not text")
        for key in ("start", "end"):
            if not _is_number(s[key]):
                raise SegmentError(f"{name} {key} is not a number")
    return scenes


def _calibration_of(raw: dict, name: str) -> Calibration:
    for key in ("fps", "delay", "fallback"):
        if key not in raw:
            raise SegmentError(f"{name} has no {key}")
    if not _is_number(raw["fps"]) or raw["fps"] <= 0:
        raise SegmentError(f"{name} fps must be above 0")
    if not _is_number(raw["delay"]):
        raise SegmentError(f"{name} delay is not a number")
    if not isinstance(raw["fallback"], bool):
        raise SegmentError(f"{name} fallback is not true or false")
    return Calibration(float(raw["fps"]), float(raw["delay"]), raw["fallback"])


def _dump(obj) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False) + "\n"


def _hear(job: Job, tools: Tools, scenes: list[Scene], sha: str) -> tuple[list[Match], float]:
    if not job.source.is_file():
        raise SegmentError(f"the video {job.source.name} does not exist")
    lines = [line for s in scenes for line in s.lines]
    # The stop check looks only at the last scene's lines and only at each new chunk:
    # a full re-alignment after every chunk would cost minutes over a long cap.
    target_lines = next((s.lines for s in reversed(scenes) if s.lines), [])
    end = min(job.start_at + job.max_hours * 3600, tools.duration(job.source))
    key = cache_key(sha, job.model)
    segments: list[Segment] = []
    t, stop_after = job.start_at, None
    while t < end and (stop_after is None or t < stop_after):
        new = cached_chunk(job.data / "transcript", key, t, tools.transcriber, job.source)
        segments += new
        t += CHUNK
        if (
            stop_after is None
            and target_lines
            and any(m.score >= GOOD for m in align(target_lines, new))
        ):
            stop_after = t + CHUNK
    return align(lines, segments), (t - job.start_at) / 60


def _by_event(matches: list[Match]) -> dict[str, list[Match]]:
    out: dict[str, list[Match]] = {}
    for m in matches:
        out.setdefault(m.line.event, []).append(m)
    return out


def _known(chapter_dir: Path) -> tuple[dict[str, str], list[dict]]:
    known: dict[str, str] = {}
    blank: list[dict] = []
    for name in ("borders.confirmed.json", "borders.json"):
        doc = _read_json(chapter_dir / name)
        for s in _scenes_of(doc, name):
            if s.get("event"):
                # confirmed ids come first; an old id already taken by another event is dropped
                if s["event"] not in known and s["scene"] not in known.values():
                    known[s["event"]] = s["scene"]
            elif s["scene"] not in [b["scene"] for b in blank]:
                blank.append(
                    {"scene": s["scene"], "start": float(s["start"]), "end": float(s["end"])}
                )
    return known, blank


def calibrate(job: Job, tools: Tools) -> dict:
    chapter_dir = job.data / job.chapter
    confirmed = _read_json(chapter_dir / "borders.confirmed.json")
    if not confirmed or not _scenes_of(confirmed, "borders.confirmed.json"):
        raise SegmentError(
            f"no {job.chapter}/borders.confirmed.json: confirm scenes and run fleet-review export first"
        )
    scenes = load_chapter(job.table, job.chapter)
    sha = tools.sha256(job.source) if job.source.is_file() else ""
    matches, minutes = _hear(job, tools, scenes, sha)
    by_event = _by_event(matches)
    known: dict[str, str] = {}
    notes = map_blank(
        [s for s in confirmed["scenes"] if not s.get("event")],
        {ev: ms[0].start for ev, ms in by_event.items()},
        known,
    )
    events_by_scene = {sid: ev for ev, sid in known.items()}
    cal, residuals, fit_notes = fit(samples_from(confirmed["scenes"], events_by_scene, by_event))
    write_atomic(
        chapter_dir / "calibration.json",
        _dump(
            {"fps": cal.fps, "delay": cal.delay, "fallback": cal.fallback, "residuals": residuals}
        ),
    )
    return {
        "samples": len(residuals),
        "fps": cal.fps,
        "delay_s": cal.delay,
        "fallback": cal.fallback,
        "residual_ms": {k: round(v * 1000) for k, v in residuals.items()},
        "minutes_transcribed": round(minutes, 1),
        "notes": notes + fit_notes,
    }


def run(job: Job, tools: Tools, plot: bool = False) -> dict:
    chapter_dir = job.data / job.chapter
    raw = _read_json(chapter_dir / "calibration.json")
    if raw is None:
        raise SegmentError(f"no {job.chapter}/calibration.json: run fleet-segment calibrate first")
    cal = _calibration_of(raw, "calibration.json")
    scenes = load_chapter(job.table, job.chapter)
    sha = tools.sha256(job.source) if job.source.is_file() else ""
    matches, minutes = _hear(job, tools, scenes, sha)
    by_event = _by_event(matches)
    known, blank = _known(chapter_dir)
    notes = map_blank(blank, {ev: ms[0].start for ev, ms in by_event.items()}, known)
    ids = assign_ids(job.chapter, [s.event for s in scenes], known)

    def edges(lo: float, hi: float) -> Edges:
        return tools.edges(job.source, lo, hi)

    placed: list[dict | None] = [place(s, by_event.get(s.event, []), cal, edges) for s in scenes]
    for i, s in enumerate(scenes):
        if placed[i] is None:
            prev_end = next((p["end"] for p in reversed(placed[:i]) if p is not None), None)
            next_start = next((p["start"] for p in placed[i + 1 :] if p is not None), None)
            placed[i] = place_missing(s, prev_end, next_start)
    entries = [{"scene": ids[s.event], **p} for s, p in zip(scenes, placed)]
    for e in entries:
        if e["start"] < 0:  # a scene at the very start of the video, EVT offset past the beginning
            e["start"] = max(0.0, e["start"])
            e["reasons"].append("start clamped to 0")
    mark_overlaps(entries)
    doc = {
        "chapter": job.chapter,
        "source": job.source.name,
        "source_sha256": sha,
        "producer": tools.producer,
        "scenes": entries,
    }
    write_atomic(chapter_dir / "borders.json", _dump(doc))
    write_atomic(
        chapter_dir / "lines.json",
        _dump(
            {
                "chapter": job.chapter,
                "lines": [
                    {
                        "scene": ids[m.line.event],
                        "event": m.line.event,
                        "order": m.line.order,
                        "t": m.start,
                        "end": m.end,
                        "score": m.score,
                    }
                    for m in matches
                ],
            }
        ),
    )
    if plot:
        write_atomic(chapter_dir / "alignment.svg", svg(entries, matches))
    not_found = [
        s.event for s, e in zip(scenes, entries) if "not found by voice" in " ".join(e["reasons"])
    ]
    return {
        "scenes": len(entries),
        "high": sum(e["confidence"] == "high" for e in entries),
        "low": sum(e["confidence"] == "low" for e in entries),
        "lines_aligned": sum(m.score >= GOOD for m in matches),
        "lines": sum(len(s.lines) for s in scenes),
        "minutes_transcribed": round(minutes, 1),
        "not_found": not_found,
        "notes": notes,
    }
