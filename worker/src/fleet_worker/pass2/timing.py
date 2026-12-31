"""fleet-pass2 timing: each movie cue where what its brief names is on screen (ADR 0145). Sonnet through Claude Code on
the subscription says in which frame each thing first shows; code turns that into times. A cue that cannot just move is
reworded once, text only, and the new text is looked at too. Sends frames, one cue's text as it is, the looks of the
people it names and, to reword, the shots' descriptions. No line of the script table is put in a prompt, but frames can
show burned-in subtitles.

Finished looks are kept in <scene>/timing-looks.json (derived text), so a run after the usage limit does not ask again.

Printed: scene and cue ids, outcomes, times and counts. Never a text, a name or an exception's message."""

import contextlib
import csv
import dataclasses
import hashlib
import json
import math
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
from .bundle import Chapter, _described, drop_script_sentences, timed_lines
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

VERSION = "timing-v2"  # the record's shape and the decisions below
VISIBLE = "visible-v1"
REWORD = "reword-v1"

KEEP = 0.3  # a thing on screen this soon after a cue's time is on screen at it
AGREE = 0.6  # two looks this close say the same; where frames are further apart than this, one step of them does
FRAME = 0.05  # a frame taken for a time sits this close to it
GAP = 1.0  # the least time before the next cue
WAIT = 5.0  # the longest a cue may be moved
# The game cuts 1-2 frames after our cut times and the mod stops 0.01-0.04 s after a cue's time, so a cue on a cut
# freezes the movie on the shot before.
AFTER = 0.2  # the least time between a cut and a cue
LEAST = 0.1  # the same when a line leaves no room for AFTER
ROOM = 0.05  # the least time between a cue and the line after it
BEFORE_END = 0.1  # a shot shorter than AFTER and this is too short to hold a cue
SAME = 0.02  # a time this close before a cut is meant for the shot after it
NEAR = (
    0.1  # the check judges the frames this long before a cue, at it and after it: all in one shot
)
AHEAD = 3  # shots looked at after the cue's last one
MAX_FRAMES = 36
LATER = (
    8  # of them, for the shots after the cue's own (more only when those shots have more pieces)
)
STEP = 0.5  # the closest two frames are taken
MAX_TURNS = 60
CALLS = 3  # at once
TRIES = 3  # rewordings of one cue
LOOK_TIMEOUT = 600
REWORD_TIMEOUT = 240
TEXT_FLAGS = ("over-cap", "fragment", "cue-sentences")  # reasons about a cue's text
TIME_FLAGS = ("cue-over-speech",)  # reasons about its time
FAILED_LOOK = (
    BadAnswer,
    Unread,
)  # a look that timed out or was refused: its cue waits, the scene goes on
LOOKS_FILE = "timing-looks.json"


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


def shot_at(starts: dict[int, float], t: float) -> int:
    """The shot on screen at t (the first one for a t before it)."""
    begun = [n for n in starts if starts[n] <= t + 1e-6]
    return max(begun, key=starts.get) if begun else min(starts, key=starts.get)


def one_shot(starts: dict[int, float], at: float) -> bool:
    """The frames NEAR before, at and after `at` are one shot's; the scene's start counts as a cut. `check` fails a
    cue without it (ADR 0146), so `timing` flags one."""
    return at - NEAR >= -1e-6 and len({shot_at(starts, t) for t in (at - NEAR, at, at + NEAR)}) == 1


def _spaced(pieces: list[Piece], room: int) -> list[tuple[Piece, list[float], float]]:
    """Each piece's first frame, then `room` more spread evenly over them; with the most two frames are apart."""
    step = max(STEP, sum(p.length for p in pieces) / room) if room else float("inf")
    out = []
    for p in pieces:
        first = min(0.12, p.length / 2)
        times, k = [first], 1
        while room and (t := first + k * step) < p.length - 0.05:
            times.append(t)
            k, room = k + 1, room - 1
        out.append((p, times, min(step, p.length)))
    return out


def plan(shots: list[int], pieces: list[Piece]) -> list[tuple[Piece, list[float], float]]:
    """(piece, times in its clip, step) for the cue's shots and the next AHEAD, at most MAX_FRAMES: always one just
    after each piece's start; most of the rest on the cue's own shots, where it can move to."""
    every = sorted({p.shot for p in pieces})
    ahead = [n for n in every if n > max(shots)][:AHEAD]
    mine = [p for p in pieces if min(shots) <= p.shot <= max(shots)]
    later = [p for p in pieces if p.shot in ahead]
    if len(mine) + len(later) > MAX_FRAMES:
        later = [next(p for p in later if p.shot == n) for n in ahead]  # one after each cut
        most = MAX_FRAMES - len(later)
        if len(mine) > most:
            mine = [mine[round(i * (len(mine) - 1) / (most - 1))] for i in range(most)]
    extra = max(0, min(LATER - len(later), MAX_FRAMES - len(mine) - len(later))) if later else 0
    return _spaced(mine, MAX_FRAMES - len(mine) - len(later) - extra) + _spaced(later, extra)


def looks_for(ch: Chapter, text: str, runs: set, n: int) -> str:
    """The looks of the people the text really names, each with the name it uses. Matched on the script name(s) or the
    whole label, never on a label's words ("with" once matched the whole cast). The forms names.json lists for a
    script name count as that name."""
    exact = exact_case_forms(ch.names)
    forms: dict[str, list[str]] = {}
    for sp in ch.names or []:
        forms.setdefault(sp["speaker"].casefold(), []).extend(f.strip() for f in sp["forms"])
    rows = []
    for e in ch.bible:
        if e.get("kind", "character") != "character" or not e.get("full"):
            continue
        names = [
            s.strip()
            for s in [e.get("speaker"), *e.get("also_speakers", [])]
            if isinstance(s, str) and s.strip()
        ]
        names += [f for name in names for f in forms.get(name.casefold(), [])]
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
    cfg = dataclasses.replace(pass1.VERSIONS["pass1-v2"], max_side=MAX_SIDE)
    with tempfile.TemporaryDirectory() as tmp:
        names, times = [], []
        for piece, wanted, _ in plan(shots, pieces):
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
        return ask_frames(run, tmp, names, prompt, lambda said: _things(said, times))


def ask_frames(run: Callable, cwd: str, names: list[str], prompt: str, parse: Callable):
    """One `claude` call that must read every one of the frames in `cwd`, asked once more when its answer is refused.
    parse: the answer's text -> the value, or None when it is not the asked shape."""
    exe = "claude"
    if run is subprocess.run:
        found = shutil.which("claude")
        if found is None:
            raise DescribeError("claude is not on PATH")
        exe = found
    args = list(_ARGS)
    args[args.index("--max-turns") + 1] = str(MAX_TURNS)
    failure: DescribeError | None = None
    for _attempt in range(2):
        try:
            proc = run([exe, *args], cwd=cwd, input=prompt, capture_output=True, text=True, encoding="utf-8",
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
            failure = BadAnswer("no result" if result is None else "error result")
            continue
        if got < len(names):
            failure = Unread(f"read {got} of {len(names)} frames")
            continue
        value = parse(str(result.get("result", "")))
        if value is None:
            failure = BadAnswer("not the asked answer")
            continue
        return value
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


def saved(path: Path) -> dict:
    """A file these commands wrote for themselves; {} when it is missing or damaged. JSON can also hold half a
    character (a lone surrogate), which cannot be written again: that counts as damaged."""
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        json.dumps(got, ensure_ascii=False).encode("utf-8")
    except (OSError, ValueError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


class Kept:
    """A scene's finished looks, on disk in its folder (their words are derived text), so that a run stopped by the
    usage limit does not ask them again. write False (--report): read only."""

    row = Thing  # what each answer is a list of

    def __init__(self, path: Path, write: bool):
        self.path, self.write, self.lock = path, write, threading.Lock()
        looks = saved(path).get("looks")
        self.looks: dict = looks if isinstance(looks, dict) else {}

    @staticmethod
    def sound(things: list) -> bool:
        """Whether these could be an accepted answer: a damaged one is asked again."""
        return any(t.short for t in things) and all(
            isinstance(t.short, bool)
            and isinstance(t.what, str)
            and (t.at is None or (type(t.at) in (int, float) and 0 <= t.at < 1e6))
            for t in things
        )

    def get(self, key: str) -> list[Thing] | None:
        with self.lock:
            rows = self.looks.get(key)
        try:
            things = [self.row(*r) for r in rows]
        except TypeError:  # None: not kept
            return None
        return things if self.sound(things) else None

    def put(self, key: str, things: list[Thing]) -> None:
        with self.lock:
            self.looks[key] = [dataclasses.astuple(t) for t in things]
            if self.write:
                # only a saving of calls: a file another process holds must not fail the scene
                with contextlib.suppress(OSError):
                    _write_atomic(self.path, {"looks": self.looks})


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
    kept: Kept
    answered: int = 0  # looks that gave an answer, kept ones included
    failed: int = 0

    def looks(self, brief: str, full: str) -> str:
        return looks_for(self.ch, f"{brief} {full}", self.runs, self.n)

    def look(self, e: dict, brief: str, full: str, number: int) -> list[Thing]:
        """Look `number` at this text: the kept answer when everything it was made from is the same."""
        looks = self.looks(brief, full)
        frames = [[p.shot, round(p.start, 3), p.sha256, [round(t, 3) for t in times]]
                  for p, times, _ in plan(e["shots"], self.pieces)]  # fmt: skip
        said = [VISIBLE, brief, full, looks, e["shots"], frames, number]
        key = hashlib.sha256(json.dumps(said, ensure_ascii=False).encode("utf-8")).hexdigest()
        things = self.kept.get(key)
        if things is None:
            try:
                things = look(brief, full, looks, e["shots"], self.pieces, self.run)
            except FAILED_LOOK:
                with self.kept.lock:
                    self.failed += 1
                raise
            self.kept.put(key, things)
        with self.kept.lock:
            self.answered += 1
        return things

    def agreement(self, shots: list[int], seen: list[float]) -> float:
        """How far apart two looks' times may be: AGREE, or one step of the frames where the thing was seen. Only a
        cue's own shots widen it: the shots after them have few frames, seconds apart."""
        steps = []
        for t in seen:
            hit = [
                s
                for p, _, s in plan(shots, self.pieces)
                if p.shot in shots and p.start - 1e-6 <= t < p.start + p.length
            ]
            if not hit:
                return AGREE + 1e-6
            steps += hit
        return max(AGREE, max(steps, default=0.0) + FRAME) + 1e-6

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
    later = {_whole(sc, cue_time(p, sc.spans, sc.end)[0]) for p in points if p > at + KEEP}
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
            seen = sc.look(e, brief, full, 1)
            # the long form too: what it names shows by then, or showed earlier in these frames
            late = [t for t in seen if t.at is None or t.at > slot + KEEP]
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


def _every_line(sc: Scene, ch: Chapter, name: str, start: float) -> Scene:
    """The scene with every one of its lines, as timed before ADR 0151; only to recognise an older inputs hash."""
    lines = sorted(
        (x for x in ch.lines if x["scene"] == name and x.get("t") is not None),
        key=lambda x: (x["t"], x["order"]),
    )
    return dataclasses.replace(sc, spans=[(x["t"] - start, x["end"] - start) for x in lines])


def _whole(sc: Scene, at: float) -> float:
    """To the nearest millisecond, but never back into the line it was moved past."""
    near = round(at, 3)
    if any(a < near < b - 1e-6 and at >= b - 1e-6 for a, b in sc.spans):
        return math.ceil(at * 1000 - 1e-6) / 1000
    return near


def _retime(sc: Scene, e: dict, at: float) -> None:
    """The new time, and the fields that follow it: only those the entry already has."""
    e["at"] = _whole(sc, at)
    if "silence_after" in e:
        e["silence_after"] = round(cue_time(at, sc.spans, sc.end)[1], 2)
    if "after" in e:
        e["after"] = next((key for t, key in reversed(sc.lines) if t <= at + 0.02), None)


def margin(sc: Scene, e: dict, next_at: float | None) -> float | None:
    """Where the cue sits so that the movie has cut to its shot when it stops: at least AFTER past the cut. Its own
    time when it already is, None when there is no room. Arithmetic on the cuts and lines only, and the same again on
    its own answer."""
    at = e["at"]
    starts = shot_starts(sc.pieces)

    def shot_of(t: float) -> int:
        # with a tolerance: a sum a hair under its whole millisecond is in the same shot as the rounded time
        return max(starts, key=lambda n: (starts[n] <= t + SAME + 1e-6, starts[n]))

    def end_of(n: int) -> float:
        return min((t for t in starts.values() if t > starts[n] + 1e-6), default=sc.end)

    def roomy(n: int) -> bool:
        return end_of(n) - starts[n] >= AFTER + BEFORE_END - 1e-6

    def line_at(t: float) -> float | None:
        """The start of the line that t is in, or less than ROOM before."""
        return min((a for a, b in sc.spans if a - ROOM + 1e-6 < t < b - 1e-6), default=None)

    def early_in_shot(t: float) -> bool:
        return t - starts[shot_of(t)] < AFTER - 1e-6

    n = shot_of(at)
    cut = starts[n]
    if at - cut >= AFTER - 1e-6:
        return at
    if not roomy(n):
        # On to a later shot of its own, by the WAIT and the GAP. The WAIT is counted from this shot's cut, not from
        # `at`, so that a cue already put in the middle gets the same answer again.
        n = next((m for m in sorted(e["shots"]) if m > n and roomy(m) and starts[m] + AFTER - cut <= WAIT
                  and (next_at is None or next_at - (starts[m] + AFTER) >= GAP)), n)  # fmt: skip
    if roomy(n):
        cut = starts[n]
        new = cut + AFTER
    else:
        # the middle of the shot, and never so late that it counts as the next one's
        new = max(at, min((cut + end_of(n)) / 2, end_of(n) - SAME - 0.001))
    if (line := line_at(new)) is not None:
        new = line - ROOM
        if new < cut + LEAST - 1e-6 or line_at(new) is not None:
            new = line
            # past every line and every cut at once: getting past one can land on the other
            for _ in range(2 * (len(sc.spans) + len(starts))):
                if (line := line_at(new)) is not None:
                    new = cue_time(line, sc.spans, sc.end)[0]  # the first silence after it
                elif early_in_shot(new):
                    new = starts[shot_of(new)] + AFTER
                else:
                    break
            if (
                line_at(new) is not None
                or early_in_shot(new)
                or new > sc.limit(e) - 1e-6
                or new - at > WAIT
                or (next_at is not None and next_at - new < GAP)
            ):
                return None
    # to whole milliseconds, away from what it keeps clear of: a cut or a line's end before it, else a line's start or
    # a cut after it, unless down is then into the line before it or under LEAST after its cut
    down, up = (math.floor(new * 1000 + 1e-6) / 1000, math.ceil(new * 1000 - 1e-6) / 1000)
    after = not early_in_shot(new) and line_at(new) is None
    into_line = any(a < down < b - 1e-6 and new >= b - 1e-6 for a, b in sc.spans)
    least = starts[shot_of(new)] + LEAST - 1e-6
    raw, new = new, up if after or into_line or down < least <= new else down
    if starts[shot_of(new)] > starts[shot_of(raw)]:  # rounded into the next shot: its margin counts
        new = margin(sc, e | {"at": new}, next_at)
        # the limits count from where this cue was, not from where the rounding put it
        if (
            new is None
            or new > sc.limit(e) - 1e-6
            or new - at > WAIT
            or (next_at is not None and next_at - new < GAP)
        ):
            return None
    return new if next_at is None or new < next_at - 1e-6 else None


def _flags(doc: dict, reworded: set[str], retimed: set[str], early: list[str]) -> list[dict]:
    """The flags without the reasons a change overtook: about a text only when it was reworded, about a time only when
    the time changed."""
    gone = dict.fromkeys(TEXT_FLAGS, reworded) | dict.fromkeys(TIME_FLAGS, retimed)
    out = []
    for f in doc.get("flags", []):
        if isinstance(f, dict) and f.get("flag") == "cue-early":
            continue
        if isinstance(f, dict) and f.get("flag") in gone and isinstance(f.get("reasons"), list):
            ids = gone[f["flag"]]
            left = [r for r in f["reasons"] if not (isinstance(r, str) and r.split(" ")[0] in ids)]
            if not left:
                continue
            f = {**f, "reasons": left}
        out.append(f)
    return out + ([{"flag": "cue-early", "reasons": early}] if early else [])


def time_cues(sc: Scene, doc: dict, report: bool) -> list[dict]:
    """Change doc's cues in place; the record's row per checked cue. report: no rewording is asked for."""
    cues = _cues(doc)
    checked = [e for e in cues if _checkable(e)]

    def a_look(e: dict, number: int) -> Callable:
        def job() -> list[Thing] | None:  # None: this look failed
            try:
                return sc.look(e, e["brief"], e.get("full", ""), number)
            except FAILED_LOOK:
                return None

        return job

    looked = {
        e["id"]: [things]
        for e, things in zip(checked, _parallel([a_look(e, 1) for e in checked]), strict=True)
    }
    wanted = [e for e in checked if (first := looked[e["id"]][0]) is not None
              and (_missing(first) or _when(first, e["at"], sc.spans, sc.end) != e["at"])]  # fmt: skip
    for e, things in zip(wanted, _parallel([a_look(e, 2) for e in wanted]), strict=True):
        looked[e["id"]].append(things)
    if sc.failed and not sc.answered:
        raise BadAnswer("every look failed")

    rows: dict[str, dict] = {}
    next_at = None
    # from the last cue back: the next cue's time is its new one
    for e in reversed(cues):
        if e["id"] in looked:
            row = rows[e["id"]] = _decide(sc, doc, e, looked[e["id"]], next_at, report)
            _after_cut(sc, e, row, next_at)
        next_at = e["at"]
    return [rows[e["id"]] for e in checked]


def _after_cut(sc: Scene, e: dict, row: dict, next_at: float | None) -> None:
    """The margin, on whatever was decided for the cue (ADR 0145); then flagged when the check would find its frames
    in two shots."""
    new = margin(sc, e, next_at)
    if new is not None and new != e["at"]:
        _retime(sc, e, new)
        row["to"] = e["at"]
        if row["outcome"] == "keep":
            row["outcome"] = "margin"
    if new is None or not one_shot(shot_starts(sc.pieces), e["at"]):
        row["early"] = True
        if row["outcome"] in ("keep", "moved"):
            row["outcome"] = "unresolved"


def _decide(
    sc: Scene, doc: dict, e: dict, looked: list, next_at: float | None, report: bool
) -> dict:
    at = e["at"]
    row = {"id": e["id"], "outcome": "keep", "from": at, "to": at}
    failed = {**row, "outcome": "unresolved", "failed": True}  # asked again on the next run
    if None in looked:
        return failed
    if len(looked) == 1:
        return row
    if _missing(looked[0]) != _missing(looked[1]):
        return {**row, "outcome": "unresolved"}
    if not _missing(looked[0]):
        first, second = (_when(x, at, sc.spans, sc.end) for x in looked)
        # as seen, or as they come out once past speech: either may agree
        seen = [max(t.at for t in one if t.short) for one in looked]
        limit = sc.agreement(e["shots"], seen)
        if abs(seen[0] - seen[1]) > limit and abs(first - second) > limit:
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
    try:
        got = reword(sc, e, looked, next_at, Checks(**doc["checks"]))
    except (*FAILED_LOOK, JobFailed):  # the rewording call or its look timed out or was refused
        return failed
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
    lines = sorted(timed_lines(ch, s), key=lambda x: (x["t"], x["order"]))
    sc = Scene(ch, data, name, cfg, run, end=s["end"] - start,
               spans=[(x["t"] - start, x["end"] - start) for x in lines],
               lines=[(x["t"] - start, key_of(x["event"], x["order"])) for x in lines],
               pieces=pieces_of(data, name, start),
               runs=script_runs([r["text"] for r in ch.rows if isinstance(r.get("text"), str)], n), n=n,
               kept=Kept(data / name / LOOKS_FILE, write=not report))  # fmt: skip
    record = doc.get("timing")
    if (
        isinstance(record, dict)
        and record.get("version") == VERSION
        and record.get("complete") is not False  # a call failed: that cue is asked again
        # or as checked before weak lines outside the borders were left out (ADR 0151): landing that re-times nothing
        and record.get("inputs")
        in (inputs_hash(sc, doc), inputs_hash(_every_line(sc, ch, name, start), doc))
    ):
        print(f"{name} timing: cached", flush=True)
        return
    rows = time_cues(sc, doc, report)
    for r in rows:
        if r["outcome"] != "keep":
            to = "" if r["outcome"] == "reword" else f" -> {r['to']:.2f}"
            to += " (a call failed)" if r.get("failed") else ""
            print(f"{name} {r['id']} {r['outcome']} {r['from']:.2f}{to}", flush=True)
    counts = " ".join(f"{k}={sum(r['outcome'] == k for r in rows)}" for k in dict.fromkeys(
        ["keep", "moved", "margin", "reword" if report else "reworded", "unresolved"]))  # fmt: skip
    if not report:
        reworded = {r["id"] for r in rows if r["outcome"] == "reworded"}
        retimed = {r["id"] for r in rows if r["to"] != r["from"]}
        early = [f"{r['id']} at {r['to']:.2f} s" for r in rows
                 if r["outcome"] == "unresolved" or r.get("early")]  # fmt: skip
        doc["flags"] = _flags(doc, reworded, retimed, early)
        complete = not any(r.get("failed") for r in rows)
        doc["timing"] = {"version": VERSION, "inputs": inputs_hash(sc, doc), "complete": complete,
                         "cues": rows}  # fmt: skip
        if (
            path.read_bytes() != raw
        ):  # saved in the editor, or written again, while the model looked
            raise Changed
        _write_atomic(path, doc)
    print(f"{name} timing: done {counts}", flush=True)


def time_chapter(
    ch: Chapter, data: Path, cfg: dict, only: list[str], *, report: bool, run: Callable
) -> int:
    """Every movie scene, or those in `only`. 0 done, 1 a scene failed (its file is untouched) or one in `only` is not
    in the chapter, 3 the usage limit stopped it (finished scenes are kept)."""
    scenes = [s for s in ch.scenes if not only or s["scene"] in only]
    films = [s for s in scenes if s["kind"] == "movie"]
    for s in scenes:
        if only and s not in films:
            print(f"{s['scene']} timing: skipped, not a movie", flush=True)
    failed = 0
    known = {s["scene"] for s in ch.scenes}
    for name in dict.fromkeys(only):
        if name not in known:
            print(f"{name} timing: skipped, not in the chapter", flush=True)
            failed += 1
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
