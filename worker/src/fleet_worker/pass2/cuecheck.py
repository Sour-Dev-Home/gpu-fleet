"""fleet-pass2 check: every movie cue of the card an export would write, judged against its frames before the export
puts the card in the mod's folder (ADR 0146). It reads <scene>/scene-card.json, which `fleet-review export` writes
with the page's edits in it, and changes neither that nor pass2.json. Sends frames, one cue's short text and the looks
of the people it names; for what a new wording dropped, the old and new texts of one scene.

Printed: scene and cue ids, verdicts and counts. Never a text, a name or an exception's message."""

import contextlib
import csv
import dataclasses
import hashlib
import json
import tempfile
from collections.abc import Callable
from pathlib import Path

from .. import pass1
from ..describe import MAX_SIDE
from ..describe import Limit as LookLimit
from ..loop import JobFailed
from ..packaged import load_prompt
from ..progress import progress
from . import claude_writer
from .bundle import Chapter
from .rules import script_runs
from .run import _write_atomic
from .timing import (
    FAILED_LOOK,
    NEAR,  # the frames judged: this long before the cue, at it, and after it
    Kept,
    Piece,
    _parallel,
    ask_frames,
    looks_for,
    one_shot,
    pieces_of,
    shot_at,
    shot_starts,
)

JUDGE = "cue-check-v1"  # the prompt, and the result file's version
DROPPED = "cue-dropped-v1"
RESULT = "cue-check.json"  # ids, verdicts and hashes: the export reads it
ANSWERS = (
    "cue-check-answers.json"  # derived text: what the judge said, so that a rerun does not ask
)
EXPORTED = "cue-exported.json"  # the texts of the last exported card, kept by the export
LOST = "cue-dropped.json"  # derived text
EARLIER = 17  # frames of what came before, at most
DROPPED_TIMEOUT = 400


@dataclasses.dataclass(frozen=True)
class Seen:
    what: str  # derived text
    seen: str  # now, partly, earlier or no
    before: bool | None  # partly: whether an earlier frame showed it


def cue_hash(e: dict, shots: list[int]) -> str:
    """One cue as it was checked: its id, time, short text and own shots. The same in fleet_review.export."""
    said = json.dumps([e["id"], e["at"], e["brief"], shots], ensure_ascii=False)
    return hashlib.sha256(said.encode("utf-8")).hexdigest()


def cues_hash(hashes: list[str]) -> str:
    return hashlib.sha256(json.dumps(hashes).encode("utf-8")).hexdigest()


def own_shots(folder: Path) -> dict[str, list[int]]:
    """{entry: its shots} from pass2.json: the card does not carry them."""
    doc = json.loads((folder / "pass2.json").read_bytes())
    return {e["id"]: e.get("shots") or [] for e in doc["entries"]}


def footage_hash(folder: Path, start: float) -> str:
    """The scene's start and every piece of its manifest. The same in fleet_review.export."""
    with (folder / "manifest.tsv").open(encoding="utf-8", newline="") as f:
        rows = sorted(
            [int(r["shot"]), int(r["piece"]), r["start"], r["length"], r["sha256"]]
            for r in csv.DictReader(f, delimiter="\t")
        )
    return hashlib.sha256(json.dumps([f"{start:.3f}", rows]).encode("utf-8")).hexdigest()


def card_cues(folder: Path) -> list[dict] | None:
    """The movie cues of the scene's card; None when there is no card or it is not a movie's."""
    path = folder / "scene-card.json"
    if not path.is_file():
        return None
    card = json.loads(path.read_text(encoding="utf-8"))
    if card.get("kind") != "movie":
        return None
    return [e for e in card["entries"] if e.get("type") == "silent"]


def _things(said: str) -> list[Seen] | None:
    try:
        rows = json.loads(said[said.index("{") : said.rindex("}") + 1])["things"]
        out = []
        for r in rows:
            what, seen, before = r["what"], r["seen"], r.get("before")
            if not isinstance(what, str) or seen not in ("now", "partly", "earlier", "no"):
                return None
            if seen == "partly" and not isinstance(before, bool):
                return None
            out.append(Seen(what, seen, before if seen == "partly" else None))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return out or None


def _fails(things: list[Seen]) -> bool:
    return any(t.seen == "no" or (t.seen == "partly" and not t.before) for t in things)


class Answers(Kept):
    row = Seen

    @staticmethod
    def sound(things: list) -> bool:
        """As `_things` accepts them: an empty or odd kept answer would otherwise count as a pass."""
        return bool(things) and all(
            isinstance(t.what, str)
            and t.seen in ("now", "partly", "earlier", "no")
            and (isinstance(t.before, bool) if t.seen == "partly" else t.before is None)
            for t in things
        )


@dataclasses.dataclass
class Cue:
    """What one cue's judge call is made of."""

    brief: str
    looks: str
    frames: list[tuple[str, float, Piece]]  # (file name, scene time, its piece)
    same_shot: bool


def _spread(items: list, most: int) -> list:
    """At most `most` of them, evenly."""
    if len(items) <= most:
        return items
    return [items[round(i * (len(items) - 1) / (most - 1))] for i in range(most)]


def _earlier(shots: list[int], pieces: list[Piece], until: float) -> list[float]:
    """Times before `until` in these shots and no other: one in each first, then more spread over them, at most
    EARLIER."""
    spans = []
    for n in sorted(shots):
        mine = [p for p in pieces if p.shot == n]
        a, b = min(p.start for p in mine), min(until, max(p.start + p.length for p in mine))
        if a < b:
            spans.append((a + min(0.12, (b - a) / 2), b))
    first = _spread([a for a, _ in spans], EARLIER)
    room = EARLIER - len(first)
    more = []
    if room:
        step = max(0.5, sum(b - a for a, b in spans) / (room + 1))
        for a, b in spans:
            k = 1
            while (t := a + step * k) < b - 1e-9:
                more.append(t)
                k += 1
    return sorted([*first, *_spread(more, room)]) if room else first


def _cue(e: dict, shots: list[int], pieces: list[Piece], looks: str) -> Cue:
    starts = shot_starts(pieces)

    def piece_of(t: float) -> Piece:
        return max(pieces, key=lambda p: (p.start <= t + 1e-6, p.start))

    at = e["at"]
    now = [max(0.0, at - NEAR), at, at + NEAR]
    # the cue's own shots up to the pause: what showed there has already happened for the player
    shots = [s for s in shots if s in starts] or [shot_at(starts, at)]
    early = _earlier(shots, pieces, at - 0.25)
    frames = [(f"earlier_{k:02d}.jpg", t, piece_of(t)) for k, t in enumerate(early, 1)]
    frames += [(f"now_{n}.jpg", t, piece_of(t)) for n, t in zip("abc", now, strict=True)]
    return Cue(str(e["brief"]), looks, frames, one_shot(starts, at))


def _extract(cue: Cue, folder: Path) -> None:
    cfg = dataclasses.replace(pass1.VERSIONS["pass1-v2"], max_side=MAX_SIDE)
    by: dict[Piece, list[tuple[str, float]]] = {}
    for name, t, piece in cue.frames:
        by.setdefault(piece, []).append((name, max(0.0, t - piece.start)))
    for piece, wanted in by.items():
        got = pass1.extract_frames(piece.clip, cfg, times=sorted({t for _, t in wanted}))
        for name, t in wanted:
            frame = next((f for f in got if f.time >= t - 1e-6), got[-1])
            (folder / name).write_bytes(frame.jpeg)


def judge(cue: Cue, number: int, kept: Answers, run: Callable) -> list[Seen]:
    """Call `number` on this cue: the kept answer when the prompt, the text, the looks and the frames are the same."""
    prompt = load_prompt(JUDGE)
    frames = [[name, round(t, 3), p.sha256, round(t - p.start, 3)] for name, t, p in cue.frames]
    said = [prompt, cue.brief, cue.looks, frames, number]
    key = hashlib.sha256(json.dumps(said, ensure_ascii=False).encode("utf-8")).hexdigest()
    things = kept.get(key)
    if things is not None:
        return things
    with tempfile.TemporaryDirectory() as tmp:
        _extract(cue, Path(tmp))
        for mark, value in (
            ("{files}", " ".join(name for name, _, _ in cue.frames)),
            ("{looks}", cue.looks),
            ("{brief}", cue.brief),
        ):
            prompt = prompt.replace(mark, value)
        things = ask_frames(run, tmp, [n for n, _, _ in cue.frames], prompt, _things)
    kept.put(key, things)
    return things


def judge_cues(cues: list[Cue], kept: Answers, run: Callable) -> list[tuple[str, str | None]]:
    """(verdict, reason) per cue: pass, fail (cut or judged) or unchecked (a call failed). A judged fail needs a
    second call that fails it too."""

    def call(cue: Cue, number: int) -> Callable:
        def job() -> bool | None:  # True: it fails the cue. None: the call failed
            try:
                return _fails(judge(cue, number, kept, run))
            except FAILED_LOOK:
                return None

        return job

    out: list[tuple[str, str | None]] = [("fail", "cut")] * len(cues)
    asked = [i for i, c in enumerate(cues) if c.same_shot]
    first = dict(zip(asked, _parallel([call(cues[i], 1) for i in asked]), strict=True))
    again = [i for i in asked if first[i]]
    second = dict(zip(again, _parallel([call(cues[i], 2) for i in again]), strict=True))
    for i in asked:
        failed = second[i] if first[i] else first[i]
        out[i] = (
            ("unchecked", None)
            if failed is None
            else ("fail", "judged")
            if failed
            else ("pass", None)
        )
    return out


def _previous(path: Path) -> dict:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return got if isinstance(got, dict) else {}


def _last_result(folder: Path) -> dict:
    """The last check's result; a damaged one counts as none, its acceptances too."""
    got = _previous(folder / RESULT)
    cues, accepted = got.get("cues"), got.get("accepted", [])
    if (
        not isinstance(cues, list)
        or not all(
            isinstance(r, dict)
            and all(isinstance(r.get(k), str) for k in ("id", "verdict", "sha256"))
            for r in cues
        )
        or not isinstance(accepted, list)
        or not all(isinstance(h, str) for h in accepted)
    ):
        return {}
    return got


def _writable(rows: list[dict]) -> bool:
    """JSON can hold half a character (a lone surrogate), which no file or prompt can."""
    try:
        json.dumps(rows, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _old_texts(folder: Path, cues: list[dict]) -> list[dict] | None:
    """The last exported card's texts, when the new short texts differ from them. A damaged file counts as none."""
    old = _previous(folder / EXPORTED).get("cues")
    if not isinstance(old, list) or not all(
        isinstance(e, dict)
        and "at" in e
        and isinstance(e.get("id"), str)
        and isinstance(e.get("brief"), str)
        for e in old
    ):
        return None
    if not _writable(old):
        return None
    if not old or [(e["id"], e["brief"]) for e in old] == [(e["id"], e["brief"]) for e in cues]:
        return None
    return old


def dropped(folder: Path, name: str, old: list[dict], cues: list[dict], run: Callable) -> bool:
    """What the last exported card's short texts (`old`) said that no new short text says: written for the maintainer,
    never a reason to hold a card back. False: the call failed, which is printed."""

    def texts(rows: list[dict]) -> list[dict]:
        return [{"id": e["id"], "at": e["at"], "short": e["brief"], "long": e.get("full", "")}
                for e in rows]  # fmt: skip

    payload = {"old": texts(old), "new": texts(cues)}
    said = json.dumps([load_prompt(DROPPED), payload], ensure_ascii=False, sort_keys=True)
    key = hashlib.sha256(said.encode("utf-8")).hexdigest()
    kept = _previous(folder / LOST)
    ids = {e["id"] for e in old}

    def sound(things: object) -> bool:
        return isinstance(things, list) and all(
            isinstance(t, dict) and isinstance(t.get("old_id"), str) and t["old_id"] in ids
            for t in things
        )

    things = kept.get("things")
    if kept.get("key") != key or not sound(things):
        try:
            answer = claude_writer.ask(DROPPED, payload, run=run, timeout=DROPPED_TIMEOUT).answer
        except JobFailed:
            answer = None
        things = (answer or {}).get("lost")
        if not sound(things):
            print(f"{name} dropped: not checked, run check again", flush=True)
            return False
        with contextlib.suppress(OSError):
            _write_atomic(folder / LOST, {"key": key, "things": things})
    which = " ".join(dict.fromkeys(t["old_id"] for t in things))
    important = sum(bool(t.get("important")) for t in things)
    print(f"{name} dropped: {len(things)} ({important} important) {which}".rstrip(), flush=True)
    return True


def inside_a_line(cues: list[dict], spans: list[tuple[float, float]]) -> list[str]:
    """The essential cues whose time is inside a spoken line: they stop the movie, a detail does not. To the
    millisecond, as cue times are, so a cue exactly where a line starts or ends is outside it."""
    spans = [(round(a, 3), round(b, 3)) for a, b in spans]
    return [e["id"] for e in cues
            if e.get("importance") == "essential" and any(a < round(e["at"], 3) < b for a, b in spans)]  # fmt: skip


def check_scene(ch: Chapter, data: Path, s: dict, cfg: dict, run: Callable) -> bool:
    """Judge one movie scene's card and write its result. False: a cue could not be checked."""
    name, start = s["scene"], s["start"]
    folder = data / name
    cues = card_cues(folder)
    if cues is None:
        print(f"{name} check: skipped, no scene card (run fleet-review export first)", flush=True)
        return False
    # a warning only: a pause within the line can be the right place, and only the maintainer hears that. Before the
    # judge, which the usage limit can stop.
    for cue_id in inside_a_line(
        cues, [(x["t"] - start, x["end"] - start) for x in ch.lines if x["scene"] == name]
    ):
        print(f"{name} {cue_id} warning: stops the movie inside a spoken line", flush=True)
    shots = own_shots(folder)
    n = int(cfg["script_run_words"])
    runs = script_runs([r["text"] for r in ch.rows if isinstance(r.get("text"), str)], n)
    footage = footage_hash(folder, start)
    pieces = pieces_of(data, name, start)
    made = [_cue(e, shots.get(e["id"], []), pieces, looks_for(ch, str(e["brief"]), runs, n))
            for e in cues]  # fmt: skip
    found = judge_cues(made, Answers(folder / ANSWERS, write=True), run)
    hashes = [cue_hash(e, shots.get(e["id"], [])) for e in cues]
    rows = [{"id": e["id"], "sha256": h, "verdict": verdict}
            | ({"reason": reason} if reason else {})
            for e, h, (verdict, reason) in zip(cues, hashes, found, strict=True)]  # fmt: skip
    # an acceptance was given on these frames: it goes with them
    before = _last_result(folder)
    accepted = before.get("accepted", []) if before.get("footage_sha256") == footage else []
    result = {"version": JUDGE, "cues_sha256": cues_hash(hashes), "footage_sha256": footage,
              "cues": rows, "accepted": accepted}  # fmt: skip
    old = _old_texts(folder, cues)
    # said before the comparison is tried, so that the export keeps the old texts whatever happens to it
    _write_atomic(folder / RESULT, result | ({"dropped": "pending"} if old else {}))
    for r in rows:
        if r["verdict"] != "pass":
            why = f" {r['reason']}" if "reason" in r else ""
            mine = " (accepted)" if r["sha256"] in accepted else ""
            print(f"{name} {r['id']} {r['verdict']}{why}{mine}", flush=True)
    counts = " ".join(f"{k}={sum(r['verdict'] == k for r in rows)}" for k in ("pass", "fail", "unchecked"))  # fmt: skip
    print(f"{name} check: done {counts}", flush=True)
    if old and dropped(folder, name, old, cues, run):
        _write_atomic(folder / RESULT, result)
    return all(r["verdict"] != "unchecked" for r in rows)


def check_chapter(ch: Chapter, data: Path, cfg: dict, only: list[str], *, run: Callable) -> int:
    """Every movie scene with a card, or those in `only`. 0 checked (a failed cue is a result, not an error), 1 a scene
    or a cue could not be checked, 3 the usage limit stopped it (finished scenes and answers are kept)."""
    films = [s for s in ch.scenes if s["kind"] == "movie" and (not only or s["scene"] in only)]
    failed = 0
    known = {s["scene"] for s in ch.scenes}
    for name in dict.fromkeys(only):
        if name not in known:
            print(f"{name} check: skipped, not in the chapter", flush=True)
            failed += 1
        elif name not in {s["scene"] for s in films}:
            print(f"{name} check: skipped, not a movie", flush=True)
    for i, s in enumerate(films):
        progress("check", i, len(films), s["scene"])
        try:
            # a scene not reviewed yet has no card: an error only when it was asked for
            if not check_scene(ch, data, s, cfg, run):
                failed += bool(only) or (data / s["scene"] / "scene-card.json").is_file()
        except (LookLimit, claude_writer.Limit):
            print(
                f"{s['scene']} check: stopped, Claude usage limit; run again later to resume here",
                flush=True,
            )
            return 3
        except Exception as e:  # noqa: BLE001 - a message may hold derived text: only the kind is printed
            why = e.reason if isinstance(e, JobFailed) else type(e).__name__
            print(f"{s['scene']} check: failed {why}", flush=True)
            failed += 1
    progress("check", len(films), len(films))
    return 1 if failed else 0


def _footage_now(data: Path, scene: str) -> str | None:
    """The footage hash as it is now; None when the scene's border is not confirmed or it cannot be read."""
    try:
        for path in sorted(data.glob("*/borders.confirmed.json")):
            for s in json.loads(path.read_text(encoding="utf-8"))["scenes"]:
                if s["scene"] == scene:
                    return footage_hash(data / scene, s["start"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def accept(data: Path, what: str) -> int:
    """SCENE:CUE. The maintainer's word on a failed cue, for that id, time, text and shots on that footage only (as
    ADR 0144)."""
    scene, _, cue_id = what.partition(":")
    folder = data / scene
    result = _last_result(folder)
    row = next((r for r in result.get("cues", []) if r["id"] == cue_id), None)
    now = next((e for e in card_cues(folder) or [] if e["id"] == cue_id), None)
    if (row is None or row["verdict"] != "fail" or now is None
            or cue_hash(now, own_shots(folder).get(cue_id, [])) != row["sha256"]):  # fmt: skip
        print(f"{scene} {cue_id}: not accepted: only a cue that failed its check, unchanged since, can be")  # fmt: skip
        return 1
    if result.get("footage_sha256") != _footage_now(data, scene):
        print(f"{scene} {cue_id}: not accepted: the footage or the scene's start is not what was checked, check again")  # fmt: skip
        return 1
    result["accepted"] = sorted({*result.get("accepted", []), row["sha256"]})
    _write_atomic(folder / RESULT, result)
    print(f"{scene} {cue_id} accepted")
    return 0
