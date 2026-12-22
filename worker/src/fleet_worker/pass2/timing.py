"""fleet-pass2 timing: each movie cue where what its brief names is on screen (ADR 0145). Sonnet through Claude Code on
the subscription says in which frame each thing first shows; code turns that into times. A cue that cannot just move is
reworded once, text only, and the new text is looked at too. Sends frames, one cue's text, the looks of the people it
names and, to reword, the shots' descriptions; never the game's lines.

Printed: scene and cue ids, outcomes, times and counts. Never a text, a name or an exception's message."""

import csv
import dataclasses
import hashlib
import json
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import limits, pass1
from ..describe import _ARGS, _LIMIT, MAX_SIDE, BadAnswer, DescribeError, Unread, _parse, child_env
from ..describe import Limit as LookLimit
from ..loop import JobFailed
from ..packaged import load_prompt
from ..progress import progress
from . import claude_writer
from .bundle import Chapter, _described, drop_script_sentences
from .rules import (
    Checks,
    cue_has_fragment,
    exact_case_forms,
    key_of,
    names_in,
    script_runs,
    validate_answer,
)
from .run import _write_atomic
from .skeleton import cue_time

VERSION = "timing-v1"  # the record's shape and the decisions below
VISIBLE = "visible-v1"
REWORD = "reword-v1"

KEEP = 0.3  # a thing on screen this soon after a cue's time is on screen at it
AGREE = 0.6  # two looks this close say the same (frames are about half a second apart)
GAP = 1.0  # the least time before the next cue
WAIT = 5.0  # the longest a cue may be moved
AHEAD = 3  # shots looked at after the cue's last one
MAX_FRAMES = 36
MAX_TURNS = 60
CALLS = 3  # at once
TRIES = 3  # rewordings of one cue
LOOK_TIMEOUT = 600
REWORD_TIMEOUT = 240
OVERTAKEN = (
    "over-cap",
    "fragment",
    "cue-sentences",
    "cue-over-speech",
)  # reasons about a cue's old text or time


class _Stopped(Exception):
    """Another call of this scene failed: this one is not made."""


class Changed(Exception):
    """pass2.json changed while its cues were looked at."""


@dataclasses.dataclass(frozen=True)
class Piece:
    shot: int
    start: float  # seconds from the scene's start
    length: float
    clip: Path
    sha256: str
    piece: int


@dataclasses.dataclass(frozen=True)
class Thing:
    short: bool  # the brief names it
    what: str  # derived text: to the model only
    at: float | None  # the scene time of the first frame showing it


def pieces_of(data: Path, scene: str, start: float) -> list[Piece]:
    with (data / scene / "manifest.tsv").open(encoding="utf-8", newline="") as f:
        rows = sorted(
            csv.DictReader(f, delimiter="\t"), key=lambda r: (int(r["shot"]), int(r["piece"]))
        )
    return [Piece(int(r["shot"]), float(r["start"]) - start, float(r["length"]), data / scene / r["file"], r["sha256"],
                  int(r["piece"])) for r in rows]  # fmt: skip


def shot_starts(pieces: list[Piece]) -> dict[int, float]:
    out: dict[int, float] = {}
    for p in pieces:
        out[p.shot] = min(p.start, out.get(p.shot, p.start))
    return out


def plan(shots: list[int], pieces: list[Piece]) -> list[tuple[Piece, list[float]]]:
    """(piece, times in its clip) for the cue's shots and the next AHEAD: just after each piece's start, then evenly
    spaced, at most MAX_FRAMES in all."""
    every = sorted({p.shot for p in pieces})
    use = [n for n in every if n >= min(shots)]
    use = use[: sum(n <= max(shots) for n in use) + AHEAD]
    mine = [p for p in pieces if p.shot in use]
    if len(mine) > MAX_FRAMES:
        mine = [mine[round(i * (len(mine) - 1) / (MAX_FRAMES - 1))] for i in range(MAX_FRAMES)]
    room = MAX_FRAMES - len(mine)
    step = max(0.5, sum(p.length for p in mine) / room) if room else float("inf")
    out = []
    for p in mine:
        first = min(0.12, p.length / 2)
        times, k = [first], 1
        while room and (t := first + k * step) < p.length - 0.05:
            times.append(t)
            k, room = k + 1, room - 1
        out.append((p, times))
    return out


def looks_for(ch: Chapter, text: str, runs: set, n: int) -> str:
    """The looks of the people the text really names, each with the name it uses. Matched on the script name(s) or the
    whole label, never on a label's words ("with" once matched the whole cast)."""
    exact = exact_case_forms(ch.names)
    rows = []
    for e in ch.bible:
        if e.get("kind", "character") != "character" or not e.get("full"):
            continue
        names = [
            s.strip()
            for s in [e.get("speaker"), *e.get("also_speakers", [])]
            if isinstance(s, str) and s.strip()
        ]
        said = names_in(text, names, exact)
        label = (e.get("label") or "").strip()
        if not said and not (label and names_in(text, [label])):
            continue
        who = f"{said[0]}, {label}" if said else label
        rows.append(f"- {who}: {drop_script_sentences(e['full'], runs, n)}")
    if not rows:
        return ""
    return "How the people the description names look:\n" + "\n".join(rows) + "\n"


def _things(text: str, times: list[float]) -> list[Thing] | None:
    """The answer's things with frame numbers as scene times; None when it is not the asked shape, names a frame that
    does not exist, or holds nothing the brief names."""
    try:
        rows = json.loads(text[text.index("{") : text.rindex("}") + 1])["things"]
        out = []
        for r in rows:
            form, what, frame = r["form"], r["what"], r["frame"]
            if form not in ("short", "long") or not isinstance(what, str):
                return None
            if frame is not None and not (type(frame) is int and 1 <= frame <= len(times)):
                return None
            out.append(Thing(form == "short", what, None if frame is None else times[frame - 1]))
    except (ValueError, KeyError, TypeError):
        return None
    return out if any(t.short for t in out) else None


def look(
    brief: str, full: str, looks: str, shots: list[int], pieces: list[Piece], run: Callable
) -> list[Thing]:
    """One independent look at the frames. Refused (and asked once more) unless every frame was read and every frame
    number exists."""
    exe = "claude"
    if run is subprocess.run:
        found = shutil.which("claude")
        if found is None:
            raise DescribeError("claude is not on PATH")
        exe = found
    cfg = dataclasses.replace(pass1.VERSIONS["pass1-v2"], max_side=MAX_SIDE)
    args = list(_ARGS)
    args[args.index("--max-turns") + 1] = str(MAX_TURNS)
    with tempfile.TemporaryDirectory() as tmp:
        names, times = [], []
        for piece, wanted in plan(shots, pieces):
            for f in pass1.extract_frames(piece.clip, cfg, times=wanted):
                t = piece.start + f.time
                name = f"f{len(names) + 1:02d}_shot{piece.shot}_t{t:.2f}.jpg"
                (Path(tmp) / name).write_bytes(f.jpeg)
                names.append(name)
                times.append(round(t, 3))
        prompt = load_prompt(VISIBLE)
        for mark, value in (
            ("{files}", " ".join(names)),
            ("{looks}", looks),
            ("{brief}", brief),
            ("{full}", full),
        ):
            prompt = prompt.replace(mark, value)
        failure: DescribeError | None = None
        for _attempt in range(2):
            try:
                proc = run([exe, *args], cwd=tmp, input=prompt, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=child_env(), timeout=LOOK_TIMEOUT, check=False)  # fmt: skip
            except subprocess.TimeoutExpired:
                raise BadAnswer("timeout") from None
            read, result = _parse(proc.stdout or "")
            limits.report(proc.stdout or "")
            got = sum(x in read for x in names)
            bad = result is None or result.get("is_error") or result.get("subtype") != "success"
            said = f"{(result or {}).get('result', '')}\n{proc.stderr or ''}"
            if (bad or got == 0) and _LIMIT.search(said):
                raise LookLimit("usage limit")
            if bad:
                raise BadAnswer("no result" if result is None else "error result")
            if got < len(names):
                failure = Unread(f"read {got} of {len(names)} frames")
                continue
            things = _things(str(result.get("result", "")), times)
            if things is None:
                failure = BadAnswer("not the asked answer")
                continue
            return things
        assert failure is not None
        raise failure


def _missing(things: list[Thing]) -> bool:
    return any(t.short and t.at is None for t in things)


def _when(things: list[Thing], at: float, spans: list, end: float) -> float:
    """The time this look gives the cue: `at` itself when everything the brief names shows by then, else the first
    silence once it does (never mid-line). Only for a look that found everything."""
    target = max(t.at for t in things if t.short)
    return at if target <= at + KEEP else cue_time(target, spans, end)[0]


def _parallel(jobs: list[Callable]) -> list:
    """The jobs' results, at most CALLS at once. One that fails stops those not yet started; the usage limit wins."""
    stop = threading.Event()

    def guarded(job: Callable):
        if stop.is_set():
            raise _Stopped
        try:
            return job()
        except BaseException:
            stop.set()
            raise

    with ThreadPoolExecutor(CALLS) as pool:
        futures = [pool.submit(guarded, j) for j in jobs]
    errors = [
        e for f in futures if (e := f.exception()) is not None and not isinstance(e, _Stopped)
    ]
    if errors:
        raise next(
            (e for e in errors if isinstance(e, (LookLimit, claude_writer.Limit))), errors[0]
        )
    return [f.result() for f in futures]


@dataclasses.dataclass
class Scene:
    """What one scene's cues are checked against."""

    ch: Chapter
    data: Path
    scene: str
    cfg: dict
    run: Callable
    end: float
    spans: list
    lines: list  # (start, key) by time
    pieces: list
    runs: set
    n: int

    def looks(self, brief: str, full: str) -> str:
        return looks_for(self.ch, f"{brief} {full}", self.runs, self.n)

    def look(self, e: dict, brief: str, full: str) -> list[Thing]:
        return look(brief, full, self.looks(brief, full), e["shots"], self.pieces, self.run)

    def limit(self, e: dict) -> float:
        """The start of the shot after the cue's last one, else the scene's end."""
        starts = shot_starts(self.pieces)
        last = max(starts[s] for s in e["shots"])
        return min((t for t in starts.values() if t > last + 1e-6), default=self.end)

    def descriptions(self, first: int, until: float) -> list[dict]:
        out = []
        for shot, start in sorted(shot_starts(self.pieces).items()):
            if shot < first or start > until:
                continue
            said = [_described(self.data / self.scene / "describe" / f"{shot:03d}-{p.piece}.json", p.sha256)
                    for p in self.pieces if p.shot == shot]  # fmt: skip
            text = drop_script_sentences("\n".join(x for x in said if x), self.runs, self.n)
            out.append({"shot": shot, "starts": round(start, 2), "description": text})
        return out


def reword(
    sc: Scene, e: dict, looked: list[list[Thing]], next_at: float | None, checks: Checks
) -> dict | None:
    """One cue in, one cue out: {at, brief, full} that passes the slot, the sentence rules, the scene's answer checks
    and a look at the frames, or None after TRIES."""
    at = e["at"]
    top = min(sc.limit(e), at + WAIT, *([next_at - GAP] if next_at is not None else []))
    things = [t for one in looked for t in one]
    points = [t.at for t in things if t.at is not None] + [
        shot_starts(sc.pieces)[s] + KEEP for s in e["shots"]
    ]
    later = {round(cue_time(p, sc.spans, sc.end)[0], 3) for p in points if p > at + KEEP}
    slots = [at, *sorted(s for s in later if at < s <= top + 1e-6)]
    cap = {k: sc.cfg[f"silent_{k}_cap"] for k in ("brief", "full")}
    payload = {
        "current": {k: e.get(k) for k in ("at", "brief", "full", "importance")},
        "slots": [{"at": s, "visible": list(dict.fromkeys(t.what for t in things if t.at is not None and t.at <= s + KEEP))}
                  for s in slots],
        "later": [{"what": t.what, "from": t.at} for t in looked[0] if t.short and (t.at is None or t.at > at + KEEP)],
        "shots": sc.descriptions(min(e["shots"]), slots[-1] + 0.5),
        "brief_max": cap["brief"],
        "full_max": cap["full"],
    }  # fmt: skip
    note = ""
    for _ in range(TRIES):
        a = claude_writer.ask(REWORD, payload, note, run=sc.run, timeout=REWORD_TIMEOUT).answer
        slot = None
        if a and isinstance(a.get("brief"), str) and isinstance(a.get("full"), str):
            when = a.get("at")
            if isinstance(when, (int, float)) and not isinstance(when, bool):
                slot = next((s for s in slots if abs(s - when) < 0.01), None)
            bad = [] if slot is not None else ["slot: at must be one of the slots"]
            brief, full = a["brief"].strip(), a["full"].strip()
            if cue_has_fragment(full):
                bad.append("fragment: full must be full sentences of at least 4 words")
            entry = {
                "id": e["id"],
                "brief": brief,
                "full": full,
                "importance": e.get("importance") or "detail",
            }
            found = validate_answer({"entries": [entry]}, "movie", [{"id": e["id"], "type": "silent"}], checks,
                                    sc.cfg, partial=True)  # fmt: skip
            bad += [f"{p['code']}: {p['message']}" for p in found]
        else:
            bad = ["schema: answer {at, brief, full}"]
        if not bad:
            seen = sc.look(e, brief, full)
            late = [t for t in seen if t.short and (t.at is None or t.at > slot + KEEP)]
            if not late:
                return {"at": slot, "brief": brief, "full": full}
            bad = [f"'{t.what}' is not on screen" if t.at is None else f"'{t.what}' is on screen only from {t.at:.1f}"
                   for t in late]  # fmt: skip
        note = "Your last answer was refused: " + "; ".join(bad) + "."
    return None


def _cues(doc: dict) -> list[dict]:
    return [
        e
        for e in doc.get("entries", [])
        if e.get("type") == "silent" and isinstance(e.get("at"), (int, float))
    ]


def _checkable(e: dict) -> bool:
    return bool(e.get("shots")) and bool(str(e.get("brief", "")).strip())


def inputs_hash(sc: Scene, doc: dict) -> str:
    """What was checked: the cues' texts, times, shots and the looks sent with them, the shots, the spoken lines and the
    prompt versions."""
    said = {
        "prompts": [VISIBLE, REWORD],
        "end": round(sc.end, 3),
        "spans": [[round(a, 3), round(b, 3)] for a, b in sc.spans],
        "shots": [[p.shot, round(p.start, 3), p.length, p.sha256] for p in sc.pieces],
        "cues": [[e["id"], e.get("brief"), e.get("full"), e["at"], e.get("shots"),
                  sc.looks(e.get("brief", ""), e.get("full", ""))] for e in _cues(doc)],
    }  # fmt: skip
    return hashlib.sha256(
        json.dumps(said, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _retime(sc: Scene, e: dict, at: float) -> None:
    """The new time, and the fields that follow it: only those the entry already has."""
    e["at"] = round(at, 3)
    if "silence_after" in e:
        e["silence_after"] = round(cue_time(at, sc.spans, sc.end)[1], 2)
    if "after" in e:
        e["after"] = next((key for t, key in reversed(sc.lines) if t <= at + 0.02), None)


def _flags(doc: dict, changed: set[str], early: list[str]) -> list[dict]:
    out = []
    for f in doc.get("flags", []):
        if isinstance(f, dict) and f.get("flag") == "cue-early":
            continue
        if (
            isinstance(f, dict)
            and f.get("flag") in OVERTAKEN
            and isinstance(f.get("reasons"), list)
        ):
            left = [
                r for r in f["reasons"] if not (isinstance(r, str) and r.split(" ")[0] in changed)
            ]
            if not left:
                continue
            f = {**f, "reasons": left}
        out.append(f)
    return out + ([{"flag": "cue-early", "reasons": early}] if early else [])


def time_cues(sc: Scene, doc: dict, report: bool) -> list[dict]:
    """Change doc's cues in place; the record's row per checked cue. report: no rewording is asked for."""
    cues = _cues(doc)
    checked = [e for e in cues if _checkable(e)]

    def first_look(e: dict) -> Callable:
        return lambda: sc.look(e, e["brief"], e.get("full", ""))

    looked = {
        e["id"]: [things]
        for e, things in zip(checked, _parallel([first_look(e) for e in checked]), strict=True)
    }
    wanted = [e for e in checked
              if _missing(looked[e["id"]][0]) or _when(looked[e["id"]][0], e["at"], sc.spans, sc.end) != e["at"]]  # fmt: skip
    for e, things in zip(wanted, _parallel([first_look(e) for e in wanted]), strict=True):
        looked[e["id"]].append(things)

    rows: dict[str, dict] = {}
    next_at = None
    # from the last cue back: the next cue's time is its new one
    for e in reversed(cues):
        if e["id"] in looked:
            rows[e["id"]] = _decide(sc, doc, e, looked[e["id"]], next_at, report)
        next_at = e["at"]
    return [rows[e["id"]] for e in checked]


def _decide(
    sc: Scene, doc: dict, e: dict, looked: list, next_at: float | None, report: bool
) -> dict:
    at = e["at"]
    row = {"id": e["id"], "outcome": "keep", "from": at, "to": at}
    if len(looked) == 1:
        return row
    if _missing(looked[0]) != _missing(looked[1]):
        return {**row, "outcome": "unresolved"}
    if not _missing(looked[0]):
        first, second = (_when(x, at, sc.spans, sc.end) for x in looked)
        if abs(first - second) > AGREE:
            return {**row, "outcome": "unresolved"}
        new = max(first, second)
        if new == at:
            return row
        fits = (
            new <= sc.limit(e) + 1e-6
            and new - at <= WAIT
            and (next_at is None or next_at - new >= GAP)
        )
        if fits:
            _retime(sc, e, new)
            return {**row, "outcome": "moved", "to": e["at"]}
    if report:
        return {**row, "outcome": "reword"}
    got = reword(sc, e, looked, next_at, Checks(**doc["checks"]))
    if got is None:
        return {**row, "outcome": "unresolved"}
    e["brief"], e["full"] = got["brief"], got["full"]
    if got["at"] != at:
        _retime(sc, e, got["at"])
    return {**row, "outcome": "reworded", "to": e["at"]}


def time_scene(ch: Chapter, data: Path, s: dict, cfg: dict, report: bool, run: Callable) -> None:
    name, start = s["scene"], s["start"]
    path = data / name / "pass2.json"
    if not path.is_file():
        print(f"{name} timing: skipped, no pass2.json", flush=True)
        return
    raw = path.read_bytes()
    doc = json.loads(raw)
    if doc.get("producer") == "hand" and not report:
        print(f"{name} timing: skipped, made by hand", flush=True)
        return
    n = int(cfg["script_run_words"])
    lines = sorted((x for x in ch.lines if x["scene"] == name), key=lambda x: (x["t"], x["order"]))
    sc = Scene(ch, data, name, cfg, run, end=s["end"] - start,
               spans=[(x["t"] - start, x["end"] - start) for x in lines],
               lines=[(x["t"] - start, key_of(x["event"], x["order"])) for x in lines],
               pieces=pieces_of(data, name, start),
               runs=script_runs([r["text"] for r in ch.rows if isinstance(r.get("text"), str)], n), n=n)  # fmt: skip
    record = doc.get("timing")
    if (
        isinstance(record, dict)
        and record.get("version") == VERSION
        and record.get("inputs") == inputs_hash(sc, doc)
    ):
        print(f"{name} timing: cached", flush=True)
        return
    rows = time_cues(sc, doc, report)
    for r in rows:
        if r["outcome"] != "keep":
            to = "" if r["outcome"] == "reword" else f" -> {r['to']:.2f}"
            print(f"{name} {r['id']} {r['outcome']} {r['from']:.2f}{to}", flush=True)
    counts = " ".join(f"{k}={sum(r['outcome'] == k for r in rows)}" for k in dict.fromkeys(
        ["keep", "moved", "reword" if report else "reworded", "unresolved"]))  # fmt: skip
    if not report:
        changed = {r["id"] for r in rows if r["outcome"] in ("moved", "reworded")}
        early = [f"{r['id']} at {r['to']:.2f} s" for r in rows if r["outcome"] == "unresolved"]
        doc["flags"] = _flags(doc, changed, early)
        doc["timing"] = {"version": VERSION, "inputs": inputs_hash(sc, doc), "cues": rows}
        if (
            path.read_bytes() != raw
        ):  # saved in the editor, or written again, while the model looked
            raise Changed
        _write_atomic(path, doc)
    print(f"{name} timing: done {counts}", flush=True)


def time_chapter(
    ch: Chapter, data: Path, cfg: dict, only: list[str], *, report: bool, run: Callable
) -> int:
    """Every movie scene, or those in `only`. 0 done, 1 a scene failed (its file is untouched), 3 the usage limit
    stopped it (finished scenes are kept)."""
    scenes = [s for s in ch.scenes if not only or s["scene"] in only]
    films = [s for s in scenes if s["kind"] == "movie"]
    for s in scenes:
        if only and s not in films:
            print(f"{s['scene']} timing: skipped, not a movie", flush=True)
    failed = 0
    for i, s in enumerate(films):
        progress("timing", i, len(films), s["scene"])
        try:
            time_scene(ch, data, s, cfg, report, run)
        except (LookLimit, claude_writer.Limit):
            print(
                f"{s['scene']} timing: stopped, Claude usage limit; run again later to resume here",
                flush=True,
            )
            return 3
        except Exception as e:  # noqa: BLE001 - a message may hold derived text: only the kind is printed
            why = e.reason if isinstance(e, JobFailed) else type(e).__name__
            print(f"{s['scene']} timing: failed {why}", flush=True)
            failed += 1
    progress("timing", len(films), len(films))
    return 1 if failed else 0
