"""What is done in a chapter, read from its files and the corrections log (ADR 0110). Nothing here is a saved flag: a
border moved, a new draft or another prompt version changes the answer by itself. Ids and counts only, no game text."""

import hashlib
import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import bible, leftovers, listen, lostlines, pass2review, pass2rules
from .export import (
    MOVED_SINCE,
    NOT_CHECKED,
    _scene_card_for,
    mod_cards,
    outdated,
    seen_blocks,
)
from .runner import PASS1, SCENE, Runner, _rows, check_chapter
from .security import inside
from .sources import SourceError, load_scenes, made_elsewhere
from .state import confirmed, scene_views
from .store import Store

CHAPTER_FILE = "chapter.json"  # {"chapter", "source"}: the video picked in Add video
PIPELINE = "pipeline"  # <data>/review/pipeline/<chapter>.json: each step's time, end, dead jobs, pass 2's inputs
VIDEOS = (".mp4", ".mkv")
CLAUDE_MODEL = "sonnet"  # fleet_worker.pass2.claude_writer.MODEL: the model column of a Claude-written pass 2 row
ROUNDING = 0.001  # fleet_segment.shots.ROUNDING
DESCRIBE_VERSION = "describe-v1"  # fleet_worker.describe.VERSION; this package cannot import it
TIMING_VERSION = "timing-v2"  # fleet_worker.pass2.timing.VERSION; a worker test pins them together


@dataclass(frozen=True)
class Fact:
    """One step's state on disk. `url`: the step waits for the reviewer, on that page."""

    done: int
    total: int
    items: list[dict] = field(default_factory=list)  # [{"scene", "done", "total"}]
    url: str | None = None
    note: str | None = None
    to_time: tuple[str, ...] = ()  # pass 2: the movie scenes the pipeline may time (ADR 0145)
    shut: dict | None = None  # pass 2: {"scene", "why"} keeping the step from starting (ADR 0151)

    @property
    def complete(self) -> bool:
        return self.total > 0 and self.done >= self.total


def _doc(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return doc if isinstance(doc, dict) else {}


def chapters(data: Path) -> list[str]:
    """Folders that are a chapter. A request's chapter is looked up here, never joined onto a path."""
    found = {p.parent.name for n in (CHAPTER_FILE, "borders.json") for p in data.glob(f"*/{n}")}
    return sorted(c for c in found if SCENE.fullmatch(c))


def source_of(data: Path, chapter: str) -> Path | None:
    """The chapter's video: the one picked, else the one borders.json names. None when it is not in the folder."""
    folder = data / chapter
    name = _doc(folder / CHAPTER_FILE).get("source") or _doc(folder / "borders.json").get("source")
    if not isinstance(name, str) or not name:
        return None
    try:
        path = inside(data, data / name)
    except PermissionError:
        return None
    return path if path.is_file() else None


def ffprobe_seconds(path: Path) -> float | None:
    argv = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0"]
    try:
        out = subprocess.run(
            [*argv, str(path)], check=False, capture_output=True, text=True, timeout=20
        )
        return round(float(out.stdout), 1)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def videos(data: Path, seconds: Callable[[Path], float | None] = ffprobe_seconds) -> list[dict]:
    """The videos at the top of the data folder, and the chapters that already use each."""
    used: dict[str, list[str]] = {}
    for ch in chapters(data):
        if (src := source_of(data, ch)) is not None:
            used.setdefault(src.name, []).append(ch)
    return [
        {"name": p.name, "bytes": p.stat().st_size, "seconds": seconds(p), "chapters": used.get(p.name, [])}
        for p in sorted(data.iterdir())
        if p.suffix.lower() in VIDEOS and p.is_file() and not p.is_symlink()
    ]  # fmt: skip


class ChapterExists(Exception):
    """The chapter already has a video."""


NEW = re.compile(r"ch(0|[1-9][0-9]{0,3})")  # ch02 would be ch2 to the segmenter


def next_chapter(data: Path) -> str:
    """The id after the last chapter, or that chapter itself while it has no scenes yet."""
    known = [c for c in chapters(data) if NEW.fullmatch(c)]
    last = max(known, key=lambda c: int(c[2:]), default=None)
    if last is None:
        return "ch1"
    return f"ch{int(last[2:]) + 1}" if (data / last / "borders.json").is_file() else last


def shots(data: Path, chapter: str, store: Store) -> list[dict]:
    """Where each scene sits in the video, and the middle of each of its clips: the page's line and pictures."""
    out = []
    for v in scene_views(load_scenes(data, store), store).values():
        if v.borders.chapter != chapter:
            continue
        try:
            header, rows = _rows(data / v.borders.scene / PASS1.manifest)
            a, n = header.index("start"), header.index("length")
            mid = [round(float(r[a]) + float(r[n]) / 2, 3) for r in rows]
        except (OSError, ValueError, IndexError):
            mid = []  # not cut yet
        out.append({"scene": v.borders.scene, "start": v.start.value, "end": v.end.value, "shots": mid})  # fmt: skip
    return sorted(out, key=lambda s: s["start"])


def add_chapter(data: Path, chapter: str, video: str) -> None:
    """Record the video a chapter is made from. ValueError for a bad id or a video that is not in the list."""
    check_chapter(chapter)
    if not NEW.fullmatch(chapter):
        raise ValueError("chapter is not a chapter id such as ch2")
    if video not in {v["name"] for v in videos(data, lambda p: None)}:
        raise ValueError("pick a video from the list")
    if chapter in chapters(data):
        raise ChapterExists(f"{chapter} already has a video")
    (data / chapter).mkdir(exist_ok=True)
    listen.write_json_atomic(data / chapter / CHAPTER_FILE, {"chapter": chapter, "source": video})


def _described(folder: Path) -> tuple[int, int]:
    """Shots with a description of the clip as it is now (fleet_worker.describe_cli._finished)."""
    try:
        header, rows = _rows(folder / PASS1.manifest)
        at = {k: header.index(k) for k in ("shot", "piece", "sha256")}
        want = [(int(r[at["shot"]]), int(r[at["piece"]]), r[at["sha256"]]) for r in rows]
    except (OSError, ValueError, IndexError):
        return 0, 0
    docs = [(_doc(folder / "describe" / f"{s:03d}-{p}.json"), sha) for s, p, sha in want]
    ok = [d.get("version") == DESCRIBE_VERSION and d.get("input_sha256") == sha for d, sha in docs]
    return sum(ok), len(want)


def _tokens(usage) -> int:
    """input + cache creation + cache read + output: fleet_worker.pass2.claude_writer.Reply.tokens. Whole, non-negative
    numbers only; anything else adds nothing."""
    if not isinstance(usage, dict):
        return 0
    counts = (
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "output_tokens",
    )
    return sum(
        v
        for k in counts
        if isinstance(v := usage.get(k), int) and not isinstance(v, bool) and v > 0
    )


def describe_tokens(data: Path, scenes: list[str]) -> int | None:
    """Claude tokens in the scenes' saved descriptions (ADR 0111). A redone piece overwrites its file, so this is the
    latest per piece. None when no file says: an older result has no usage, and that is not a 0."""
    total = sum(
        _tokens(_doc(p).get("usage"))
        for s in scenes
        for p in (data / s / "describe").glob("*.json")
    )
    return total or None


def pass2_tokens(data: Path, chapter: str) -> int | None:
    """Claude tokens pass 2 spent on a chapter: every logged run, because a re-run calls Claude again and what was spent
    is the meaning. Only Claude's rows count; a local model's carry no tokens, and a cache hit logs none."""
    total = 0
    try:
        with (data / "review" / "pass2-runs.jsonl").open(encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if (
                    isinstance(row, dict)
                    and row.get("chapter") == chapter
                    and row.get("model") == CLAUDE_MODEL
                ):
                    total += _tokens({"output_tokens": row.get("tokens")})
    except OSError:
        return None
    return total or None


def _moved(folder: Path, start: float, end: float) -> bool:
    """The clips were cut for another window than the confirmed one (fleet_segment.shots.same_window's rule). A
    manifest without times cannot tell."""
    try:
        header, rows = _rows(folder / PASS1.manifest)
        a, n = header.index("start"), header.index("length")
        times = [(float(r[a]), float(r[a]) + float(r[n])) for r in rows]
        first, last = min(t[0] for t in times), max(t[1] for t in times)
    except (OSError, ValueError, IndexError):
        return False
    return abs(first - start) > ROUNDING or abs(last - end) > 2 * ROUNDING


def _earlier_casts(data: Path, chapter: str) -> list[Path]:
    """ADR 0075: the confirmed casts of the chapters before this one, which decide who pass 2 introduces. The same
    rule as fleet-pass2's `_earlier`: a folder named ch<number>, and a bible confirmed from the draft beside it."""
    number = re.compile(r"ch([0-9]+)")
    here = number.fullmatch(chapter)
    found = []
    for p in data.iterdir() if here else ():
        m, path = number.fullmatch(p.name), p / bible.CONFIRMED
        if m is None or int(m[1]) >= int(here[1]) or not path.is_file():
            continue
        draft = p / bible.DRAFT
        stamp = _doc(path).get("draft_sha256")
        if not draft.is_file() or stamp == hashlib.sha256(draft.read_bytes()).hexdigest():
            found.append((int(m[1]), path))
    return [path for _, path in sorted(found)]


def pass2_inputs(data: Path, chapter: str, scene: str) -> str:
    """A hash of what pass 2 reads for a scene and a person or an earlier step can change."""
    folder = data / scene
    files = [
        folder / PASS1.manifest,
        data / chapter / bible.CONFIRMED,
        data / chapter / listen.NAMES,
    ]
    files += sorted((folder / "describe").glob("*.json"))
    files += _earlier_casts(data, chapter)
    h = hashlib.sha256()
    for p in files:
        h.update(p.name.encode() + b"\0")
        try:
            h.update(hashlib.sha256(p.read_bytes()).digest())
        except OSError:
            h.update(b"missing")
    return h.hexdigest()


def _sum(items: list[dict]) -> Fact:
    """A scene with nothing to count yet keeps the step open, whatever the others add up to."""
    total = sum(max(1, i["total"]) for i in items)
    return Fact(sum(i["done"] for i in items), total, items)


def _cast(data: Path, chapter: str, store: Store, order: list[str], movies: list[str]) -> Fact:
    """Names (reviewer), the draft (machine), the confirmation (reviewer)."""
    folder = data / chapter
    if not (folder / listen.NAMES).is_file():
        return Fact(0, 1, url="/names")
    try:
        st = bible.bible_state(folder, chapter, store, order)
    except bible.BibleFileError as e:
        # the draft command refuses while a draft file is there, so a Start could only fail
        return Fact(0, 1, url=f"/chapter/{chapter}/bible", note=str(e))
    if st is None:
        return Fact(0, 1)
    n = max(1, len(st.entities))
    if st.confirmed:
        return Fact(n, n)
    seen = _doc(folder / bible.SEEN_FILE)
    asked = seen.get("movies") if seen.get("draft_sha256") == st.draft_sha else None
    asked = asked if isinstance(asked, dict) else {}
    shape = {
        "shots": str,
        "looks": dict,
        "people": dict,
    }  # movie_seen.saved counts anything else as no answer
    left = [s for s in movies if not (isinstance(m := asked.get(s), dict)
                                      and all(isinstance(m.get(k), t) for k, t in shape.items()))]  # fmt: skip
    note = f"Not checked for silent characters: {', '.join(left)}." if left else None
    return Fact(0, n, url=f"/chapter/{chapter}/bible", note=note)


NAMES_STALE = "names.json is out of date: rewrite it on the Names page."


def facts(
    data: Path,
    chapter: str,
    store: Store,
    runner: Runner,
    redo: Callable[[str], bool],
    stale_names: Callable[[str], bool] = lambda chapter: False,
) -> dict[str, Fact]:
    """Every step's Fact. `redo(scene)`: the scene's borders grew after pass 1 read it, so its results do not count.
    `stale_names(chapter)`: its names.json is not what the names log says; asked only with a scene still to write."""
    out = {"video": Fact(1, 1) if source_of(data, chapter) else Fact(0, 1, url=f"/chapter/{chapter}/pipeline")}  # fmt: skip
    if not out["video"].complete and chapter in chapters(data):
        name = _doc(data / chapter / CHAPTER_FILE).get("source") or _doc(data / chapter / "borders.json").get("source")  # fmt: skip
        gone = f"{Path(str(name)).name} is not in the data folder."
        out["video"] = Fact(0, 1, note=gone if name else f"{chapter}'s files do not name its video.")  # fmt: skip
    try:
        scenes = load_scenes(data, store)
    except SourceError as e:
        return out | {"scenes": Fact(0, 1, note=f"pipeline file problem: {e}")}
    views = scene_views(scenes, store)
    mine = [v for v in views.values() if v.borders.chapter == chapter]
    mine.sort(key=lambda v: v.start.value)
    out["scenes"] = Fact(len(mine), len(mine)) if mine else Fact(0, 1)
    if not mine:
        return out
    ids = [v.borders.scene for v in mine]

    def flags(ok: dict[str, bool]) -> list[dict]:
        return [{"scene": s, "done": int(v), "total": 1} for s, v in ok.items()]

    left = len(leftovers.find(chapter, scenes, views, store))
    ok = flags({v.borders.scene: confirmed(v) for v in mine})
    note = f"Time in no scene yet: {left} leftover{'' if left == 1 else 's'}." if left else None
    n = sum(i["done"] for i in ok)
    out["borders"] = Fact(n, len(ok) + left, ok, url=f"/chapter/{chapter}", note=note)

    read, described = [], []
    for v in mine:
        s = v.borders.scene
        again = redo(s) or _moved(data / s, v.start.value, v.end.value)
        done, total = (0, 0) if again else runner.disk_counts(s, PASS1)
        read.append({"scene": s, "done": done, "total": total})
    # pass 2 does not write leftovers (ADR 0090): describing one would spend Claude usage on text nothing reads
    told = [v.borders.scene for v in mine if v.borders.kind != "leftover"]
    for s in told:
        done, total = _described(data / s)
        described.append({"scene": s, "done": done, "total": total})
    out["pass1"], out["describe"] = _sum(read), _sum(described)
    out["cast"] = _cast(data, chapter, store, ids, [v.borders.scene for v in mine if v.borders.kind == "movie"])  # fmt: skip

    # what the last whole run from here read; a chapter written by command has none, and its files count as they are
    last = _doc(data / "review" / PIPELINE / f"{chapter}.json").get("pass2")
    read_by = last.get("inputs") if isinstance(last, dict) else None
    read_by = read_by if isinstance(read_by, dict) else {}

    def written(s: str) -> bool:
        try:
            loaded = pass2review.load_v2(data / s)
        except pass2review.Unreadable:
            return False
        if loaded is None:
            return False
        if pass2rules.is_hand(loaded[0]):  # ADR 0102 flags a stale one; a run never rewrites it
            return True
        if made_elsewhere(data, store, s):  # ADR 0153
            return False
        if s not in read_by:
            return True
        return read_by[s] == pass2_inputs(data, chapter, s)

    def untimed(s: str) -> bool:
        """A movie scene pass 2 wrote with a cue time still to check (ADR 0145). A hand-made one never is."""
        doc = _doc(data / s / "pass2.json")
        record = doc.get("timing")
        return (doc.get("kind") == "movie" and not pass2rules.is_hand(doc)
                and (not isinstance(record, dict) or record.get("version") != TIMING_VERSION
                     or record.get("complete") is False))  # fmt: skip

    def reviewed_as_is(s: str) -> bool:
        """Work saved on this very pass2.json, an undone one too: timing changes the file and would make it stale."""
        try:
            sha = hashlib.sha256((data / s / "pass2.json").read_bytes()).hexdigest()
        except OSError:
            return False
        return any(c.based_on == sha and c.target.startswith("pass2") for c in store.history(s))

    done = {s: written(s) for s in told}
    out["pass2"] = _sum(flags(done))
    # only what is still to be written: a scene already written keeps its text, so nothing here makes one stale
    to_write = [v for v in mine if not done.get(v.borders.scene, True)]
    if to_write:
        shut = lostlines.shut(data / chapter, to_write)
        if shut is None and stale_names(chapter):
            shut = {"scene": None, "why": NAMES_STALE}
        out["pass2"] = replace(out["pass2"], shut=shut)
    if late := [s for s in told if untimed(s) and not made_elsewhere(data, store, s)]:
        held = [s for s in late if reviewed_as_is(s)]
        to_time = tuple(s for s in late if s not in held)
        note = f"Cue times not checked: {', '.join(late)}."
        if held:  # before the command, so that the note ends where the command does
            note += f" {', '.join(held)} has a saved review, which timing would make stale."
        if to_time:
            only = "".join(f" --scene {s}" for s in to_time)
            note += f" To check, run: fleet-pass2 timing --data <data> --chapter {chapter} --table <table>{only}"
        out["pass2"] = replace(out["pass2"], note=note, to_time=to_time)
    blocked = seen_blocks(data, store, [s for s in scenes if s.chapter == chapter])  # ADR 0116
    cards = {s: _scene_card_for(data, s, store, blocked) for s in told}
    reviewed = _sum(flags({s: isinstance(c, dict) for s, c in cards.items()}))
    todo = next((i["scene"] for i in reviewed.items if not i["done"]), told[0] if told else None)
    url = f"/scene/{todo}/pass2" if todo else f"/chapter/{chapter}"
    held = [s for s in told if s in blocked]
    out["review"] = Fact(reviewed.done, reviewed.total, reviewed.items, url=url,
                         note=f"On-screen answers still open in {', '.join(held)}." if held else None)  # fmt: skip
    unsettled = frozenset(s for s, v in views.items() if not confirmed(v))
    good, bad = mod_cards(data, cards, {s: (v.borders.chapter, v.borders.event, v.borders.kind) for s, v in views.items()}, unsettled)  # fmt: skip
    same = {
        s: s in good and _doc(data / s / "scene-card.json") == c and _doc(good[s][0]) == good[s][1]
        for s, c in cards.items()
    }
    why = "; ".join(f"{s}: {reason}" for s, reason in bad.items())
    notes = [f"{s}: {MOVED_SINCE}." for s, c in cards.items() if c == MOVED_SINCE]
    if why:
        notes.append(f"No card for the mod: {why}.")
    old = [p.parent.name for p in outdated(data, good, chapter)]
    if old:
        notes.append(f"Export removes outdated cards from the mod's folder: {', '.join(old)}.")
    if unseen := [s for s, reason in bad.items() if reason.startswith(NOT_CHECKED)]:
        only = "".join(
            f" --scene {s}" for s in unseen
        )  # last, so that the note ends where the command does
        notes.append("Export, check, then export again. To check, run: "
                     f"fleet-pass2 check --data <data> --chapter {chapter} --table <table>{only}")  # fmt: skip
    fact = _sum(flags(same))
    out["export"] = replace(fact, total=fact.total + len(old), note=" ".join(notes) or None)
    return out
