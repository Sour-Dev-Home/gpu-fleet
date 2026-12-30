"""The game-wide names record (ADR 0070): when the player first knows each name, decided once on the names page.
The corrections log is the truth (one row per change, Undo by revert); <data>/names/names.json and each captured
chapter's names.json are mirrors, written atomically. Messages name speakers and event:order keys, never a line."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import listen, pass2rules
from .chapter import chapter_dirs, load_run
from .sources import SceneBorders, SourceError, canonical_sha, load_scenes
from .store import Correction, Store

RECORD_PARTS = ("names", "names.json")
TARGET = "names"  # the corrections log's target
SCOPE = "names"  # the log's scene column: the record is game-wide
UNSET = "unset"
KINDS = ("name", "role")
DECIDERS = ("maintainer", "migrated")
ROW_KEYS = {"speaker", "box", "forms", "kind", "known_from", "decided_by"}
OPTIONAL_KEYS = {
    "exact_case",
    "waiting",
}  # ADR 0086, ADR 0088: written only when set, so older records stay as they are
_PREFIX = re.compile(r"e(\d+)_")


class RecordError(ValueError):
    """The record, or a migration source, is not what ADR 0070 says."""


def record_path(data: Path) -> Path:
    return data.joinpath(*RECORD_PARTS)


def _known_ok(k) -> bool:
    return k is None or k == UNSET or (
        isinstance(k, dict) and set(k) == {"event", "order"} and isinstance(k["event"], str) and k["event"] != ""
        and isinstance(k["order"], int) and not isinstance(k["order"], bool) and k["order"] >= 0
    )  # fmt: skip


def waiting_ok(w) -> bool:
    """ADR 0088: {"said": n}, n the said-as-name lines the finder had when the name was set to wait."""
    return (
        isinstance(w, dict) and set(w) == {"said"} and isinstance(w["said"], int)
        and not isinstance(w["said"], bool) and w["said"] >= 0
    )  # fmt: skip


def _row_ok(r) -> bool:
    # exact_case (ADR 0086) and waiting (ADR 0088) are optional: absent is false / not waiting. Only an undecided name
    # can wait.
    return (
        isinstance(r, dict)
        and ROW_KEYS <= set(r) <= ROW_KEYS | OPTIONAL_KEYS
        and ("exact_case" not in r or isinstance(r["exact_case"], bool))
        and ("waiting" not in r or (waiting_ok(r["waiting"]) and r["kind"] == "name" and r["known_from"] == UNSET))
        and isinstance(r["speaker"], str) and r["speaker"].strip() != ""
        and isinstance(r["box"], str) and isinstance(r["forms"], list)
        and all(isinstance(f, str) and f.strip() != "" for f in r["forms"])
        and r["kind"] in KINDS and _known_ok(r["known_from"]) and r["decided_by"] in DECIDERS
    )  # fmt: skip


def check_record(doc) -> dict:
    if (
        not isinstance(doc, dict)
        or set(doc) != {"speakers", "shared_forms"}
        or not isinstance(doc["speakers"], list)
    ):
        raise RecordError("the names record is {speakers, shared_forms}")
    if not isinstance(doc["shared_forms"], list) or not all(
        isinstance(f, str) and f.strip() for f in doc["shared_forms"]
    ):
        raise RecordError("shared_forms is a list of forms")
    seen: set[str] = set()
    for r in doc["speakers"]:
        if not _row_ok(r):
            raise RecordError("a speaker is {speaker, box, forms, kind, known_from, decided_by}")
        if r["speaker"] in seen:
            raise RecordError(f"{r['speaker']}: listed twice")
        seen.add(r["speaker"])
    return doc


def game_rows(table: Path | None) -> list[dict] | None:
    """Every script-table row (the whole game, local only) with a str scene (the event id) and an int order."""
    if table is None or not (table / "script-table.jsonl").is_file():
        return None
    path = table / "script-table.jsonl"
    out = []
    with path.open(encoding="utf-8") as f:
        for n, raw in enumerate(f, 1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except ValueError as e:
                raise SourceError(f"{path} line {n} is not JSON") from e
            if (
                isinstance(row, dict)
                and isinstance(row.get("scene"), str)
                and isinstance(row.get("order"), int)
            ):
                out.append(row)
    return out


def chapter_of_event(event: str, captured: dict[str, str]) -> str | None:
    if event in captured:
        return captured[event]
    m = _PREFIX.match(event)
    return f"ch{int(m.group(1))}" if m else None


def chapter_rank(chapter: str | None) -> int | None:
    m = re.search(r"(\d+)$", chapter or "")
    return int(m.group(1)) if m else None


@dataclass(frozen=True)
class ChapterScenes:
    chapter: str
    order: tuple[str, ...]  # scene ids by start: the room's order
    event_of: dict[str, str]  # scene -> event
    scene_of_line: dict[
        tuple[str, int], str
    ]  # (event, order) -> scene, from lines.json (heard lines)
    times: dict[tuple[str, int], tuple[float, float]]  # (event, order) -> (t, end), heard lines
    dropped: frozenset[str] = frozenset()  # ADR 0150: in `order`, but never in a written view

    def first_live(self) -> str | None:
        return next((s for s in self.order if s not in self.dropped), None)

    def shown_at(self, scene: str, order: int) -> dict | None:
        """A reveal as a view writes it. The player still sees a dropped scene's reveal (ADR 0150), so it counts from
        the start of the next described one; with none after it, the name stays guarded."""
        if scene not in self.dropped:
            return {"scene": scene, "order": order}
        later = self.order[self.order.index(scene) + 1 :]
        nxt = next((s for s in later if s not in self.dropped), None)
        return None if nxt is None else {"scene": nxt, "order": 0}

    def scene_for(self, event: str, order: int) -> str | None:
        """The scene holding a line: lines.json's, else the first scene of that event, else None (a gap)."""
        # an unheard line falls back to the event's LAST scene: a name is withheld longer, never shorter
        return self.scene_of_line.get((event, order)) or next(
            (s for s in reversed(self.order) if self.event_of[s] == event), None
        )


def chapter_scenes(data: Path, scenes: list[SceneBorders]) -> dict[str, ChapterScenes]:
    out = {}
    for ch, folder in chapter_dirs(data, scenes).items():
        mine = sorted((s for s in scenes if s.chapter == ch), key=lambda s: s.start)
        lines = load_run(folder, mine[0].source_sha256).lines or []
        out[ch] = ChapterScenes(
            ch, tuple(s.scene for s in mine), {s.scene: s.event for s in mine},
            {(x["event"], x["order"]): x["scene"] for x in lines},
            {(x["event"], x["order"]): (x["t"], x["end"]) for x in lines},
            frozenset(s.scene for s in mine if s.dropped),
        )  # fmt: skip
    return out


@dataclass(frozen=True)
class View:
    chapter: str
    doc: dict | None  # None: not written, so the chapter's names are "not confirmed"
    why: str  # "written", or why not
    waiting: tuple[str, ...] = ()
    on_disk: bool = (
        True  # False: the chapter's file differs from this view (names.on_disk; review I2)
    )


def chapter_view(
    record: dict,
    cs: ChapterScenes,
    rows: list[dict],
    captured: dict[str, str],
    *,
    said: set[str] | None = None,
) -> View:
    """said: the speakers whose name or a form is said in this chapter, when the caller knows it already (the names
    page's word index); None scans the chapter's lines here. Keyword-only, so a writer never passes it by position
    (re-review N3): the written views always come from the full scan.

    ADR 0085: every character whose name is not yet revealed by this chapter is listed (so guarded), whether or not
    they talk or are named here: pass 2 can name a character it only sees. A row that needs no guard here (a role, a
    name revealed in an earlier chapter) is listed only if it talks, is said or is migrated, as under ADR 0070."""
    here = chapter_rank(cs.chapter)
    talking = _talking(rows)
    texts = [r["text"] for r in rows if isinstance(r.get("text"), str)]
    known = {r["speaker"] for r in record["speakers"]}
    waiting = sorted(talking - known, key=str.lower)  # a table speaker with no row yet is undecided

    def present(
        r,
    ) -> bool:  # talks here, is said here, or is migrated (ch1's view stays byte-equal)
        if r["speaker"] in talking or r["decided_by"] == "migrated":
            return True
        if said is not None:
            return r["speaker"] in said
        own, exact = [r["speaker"], *r["forms"]], pass2rules.exact_case_forms([r])
        return any(pass2rules._names_in(t, own, exact) for t in texts)

    speakers, gaps, roles = [], [], []
    for r in record["speakers"]:
        k = r["known_from"]
        if r["kind"] == "role":
            if not present(r):
                continue  # never guarded: nothing to list
            roles.append(r["speaker"])
            at = cs.shown_at(cs.order[0], 0)  # the box shows it from line 1; never guarded
        elif k == UNSET:
            if r["speaker"] in talking and "waiting" not in r:
                waiting.append(
                    r["speaker"]
                )  # undecided and talking here: the chapter waits for a decision
                continue
            at = None  # undecided, or waiting for later lines (ADR 0088): guarded in every chapter (ADR 0085)
        elif k is None:
            at = None  # never in the game: guarded in every chapter (ADR 0085)
        else:
            where = chapter_of_event(k["event"], captured)
            rank = chapter_rank(where)
            if where == cs.chapter:
                scene = cs.scene_for(k["event"], k["order"])
                if scene is None and not present(r):
                    at = None  # no scene holds the reveal: guard this one name all chapter (re-review N3)
                elif scene is None:
                    gaps.append(
                        f"{r['speaker']}: {k['event']}:{k['order']} is in no scene of {cs.chapter}"
                    )
                    continue
                else:
                    at = cs.shown_at(scene, k["order"])
            elif rank is not None and here is not None and rank < here:
                if not present(r):
                    continue  # known before this chapter: nothing to guard
                at = cs.shown_at(cs.order[0], 0)
            else:
                at = None  # a later chapter, or one the record cannot place: hidden (the safe side)
        sp = {"speaker": r["speaker"], "box": r["box"], "forms": list(r["forms"]), "shown_from": at}
        if r.get("exact_case") is True:
            sp["exact_case"] = (
                True  # written only when true: views without it stay byte-equal (ADR 0086)
            )
        speakers.append(sp)
    if gaps:
        return View(cs.chapter, None, "; ".join(gaps))
    if waiting:
        w = tuple(sorted(set(waiting), key=str.lower))
        return View(cs.chapter, None, f"waits for {len(w)}: {', '.join(w)}", w)
    doc = {"chapter": cs.chapter, "speakers": speakers}
    if roles:
        doc["roles"] = roles  # written only when not empty: ch1's migrated view stays byte-equal
    return View(cs.chapter, doc, "written")


def _same(path: Path, doc: dict) -> bool:
    try:
        return path.is_file() and listen._read_json(path) == doc
    except SourceError:
        return False  # an unreadable file is replaced


def on_disk(data: Path, view: View) -> bool:
    """The chapter's names.json is what `view` says: the same document, or no file for a withheld view. False after
    a crash between the log row and the views, a hand edit, or re-segmentation (review I2)."""
    path = data / view.chapter / listen.NAMES
    return _same(path, view.doc) if view.doc is not None else not path.exists()


def view_folders(data: Path) -> list[str]:
    """Every chapter folder that can hold a view (a borders.json beside it), even when the borders do not load."""
    return sorted(p.parent.name for p in data.glob("*/borders.json"))


def withdraw(data: Path, chapters) -> list[str]:
    """Remove every given chapter's view (a missing view is the safe default: pass 2 refuses, the room names nobody).
    Returns the chapters whose view is still there because the removal failed."""
    left = []
    for ch in chapters:
        try:
            (data / ch / listen.NAMES).unlink(missing_ok=True)
        except OSError:
            left.append(ch)
    return left


def game_record(record: dict, every: list[dict], chapters: dict[str, ChapterScenes],
                captured: dict[str, str]) -> dict:  # fmt: skip
    """The record the views are built from: every script-table speaker of the whole game with no record row yet is
    added as undecided, as the names page shows them (namecands.with_table_speakers), so ADR 0085 guards them in
    every chapter, not only where they talk (re-review N1). Only the views use it; the log keeps the record."""
    from .namecands import game_lines, with_table_speakers  # namecands imports names

    return {
        **record,
        "speakers": with_table_speakers(record, game_lines(every, chapters, captured)),
    }


def build_views(record: dict, chapters: dict[str, ChapterScenes],
                rows_by_chapter: dict[str, list[dict]], captured: dict[str, str], *,
                every: list[dict]) -> dict[str, View]:  # fmt: skip
    """Every captured chapter's view, in memory: what a change will write. Raises before anything is logged.
    `every`: the whole game's table rows (names.inputs), whose speakers without a record row are guarded too."""
    lacking = sorted(set(chapters) - set(rows_by_chapter))
    if lacking:  # no rows would mean nobody "talks" there: a view with no withholding
        raise RecordError(f"no script-table rows given for {', '.join(lacking)}")
    full = game_record(record, every, chapters, captured)
    return {
        ch: chapter_view(full, cs, rows_by_chapter[ch], captured) for ch, cs in chapters.items()
    }


def put_views(data: Path, views: dict[str, View]) -> dict[str, View]:
    """Write views built by build_views. On any failure every view is withdrawn, not only the ones left: a stale view
    could name a character too early (review I1)."""
    try:
        for ch, v in views.items():
            path = data / ch / listen.NAMES
            if v.doc is None:
                path.unlink(
                    missing_ok=True
                )  # "names not confirmed": pass 2 refuses, the room names nobody
            elif not _same(path, v.doc):
                listen.write_json_atomic(path, v.doc)
    except Exception:
        withdraw(data, set(views) | set(view_folders(data)))
        raise
    return views


def write_views(data: Path, record: dict, chapters: dict[str, ChapterScenes],
                rows_by_chapter: dict[str, list[dict]], captured: dict[str, str], *,
                every: list[dict]) -> dict[str, View]:  # fmt: skip
    try:
        views = build_views(record, chapters, rows_by_chapter, captured, every=every)
    except Exception:
        withdraw(data, set(chapters) | set(view_folders(data)))
        raise
    return put_views(data, views)


def _talking(rows: list[dict]) -> set[str]:
    return {
        r["speakerName"]
        for r in rows
        if isinstance(r.get("speakerName"), str) and r["speakerName"].strip()
    }


def migrate(speakers: list[dict], cs: ChapterScenes, rows: list[dict]) -> dict:
    missing = sorted(_talking(rows) - {sp["speaker"] for sp in speakers}, key=str.lower)
    if missing:
        raise RecordError(
            f"{cs.chapter}/names.json lacks {len(missing)} speaker(s) who talk in it: {', '.join(missing)}"
        )
    out = []
    for sp in speakers:
        at = sp["shown_from"]
        if at is not None and at["scene"] not in cs.event_of:
            raise RecordError(
                f"{sp['speaker']}: shown_from {at['scene']} is not in {cs.chapter}'s borders"
            )
        k = None if at is None else {"event": cs.event_of[at["scene"]], "order": at["order"]}
        out.append({"speaker": sp["speaker"], "box": sp["box"], "forms": list(sp["forms"]), "kind": "name",
                    "known_from": k, "decided_by": "migrated"})  # fmt: skip
    return check_record({"speakers": out, "shared_forms": []})


def current(store: Store) -> tuple[dict | None, Correction | None]:
    c = store.effective(SCOPE, TARGET)
    return (c.value["record"], c) if c is not None else (None, None)


def save(data: Path, store: Store, record: dict, change: dict, *, producer: str,
         reason: str | None = None) -> Correction:  # fmt: skip
    check_record(record)
    before, _ = current(store)
    # the mirror first: if this write fails nothing is logged, so a rerun can still complete
    listen.write_json_atomic(record_path(data), record)
    try:
        return store.add(SCOPE, TARGET, "set", {"record": record, "change": change},
                         based_on=canonical_sha(before) if before is not None else None,
                         producer=producer, reason=reason)  # fmt: skip
    except Exception as e:
        # the log did not take the row: put the mirror back as the log has it
        if before is not None:
            try:
                listen.write_json_atomic(record_path(data), before)
            except Exception as restore_error:
                # the original error is the one to report; "rewrite" heals the file from the log
                raise e from restore_error
        raise


def migrate_chapter(data: Path, store: Store, chapter: str, table: Path | None) -> str:
    if current(store)[0] is not None:
        raise RecordError("the names record exists already; the names page owns it now")
    scenes = load_scenes(data)
    folder = chapter_dirs(data, scenes).get(chapter)
    if folder is None:
        raise RecordError(f"no chapter {chapter}")
    speakers = listen.read_names(folder)
    if speakers is None:
        raise RecordError(f"no {chapter}/names.json to migrate")
    every = game_rows(table)
    if every is None:
        raise RecordError("the migration needs the script table: pass --table")
    captured = {s.event: s.chapter for s in scenes}
    rows = [r for r in every if chapter_of_event(r["scene"], captured) == chapter]
    cs = chapter_scenes(data, scenes)[chapter]
    rec = migrate(speakers, cs, rows)
    got = chapter_view(rec, cs, rows, captured).doc
    today = {sp["speaker"]: sp for sp in speakers}
    differ = [
        sp["speaker"] for sp in (got or {}).get("speakers", []) if today.get(sp["speaker"]) != sp
    ]
    if got is None or differ or len(got["speakers"]) != len(speakers):
        raise RecordError(
            f"the regenerated {chapter}/names.json would differ for: {', '.join(differ) or '(all)'}"
        )
    if record_path(data).exists():
        try:
            same = json.loads(record_path(data).read_text("utf-8")) == rec
        except (OSError, ValueError):
            same = False
        if (
            not same
        ):  # a leftover of a failed run is ours to finish; anything else is not ours to overwrite
            raise RecordError(
                "names/names.json exists but the log has no names record; move it aside or restore the log"
            )
    save(
        data,
        store,
        rec,
        {"action": "migrate", "chapter": chapter},
        producer="names-migrate",
        reason=chapter,
    )
    return (
        f"migrated {len(rec['speakers'])} speaker(s) from {chapter}; {chapter}/names.json unchanged"
    )


MAX_BOX, MAX_FORM, MAX_FORMS, MAX_SPEAKER = 200, 100, 40, 200  # a name box and its forms are short


def _forms(v) -> list[str]:
    if (
        not isinstance(v, list)
        or len(v) > MAX_FORMS
        or not all(isinstance(f, str) and f.strip() and len(f) <= MAX_FORM for f in v)
    ):
        raise ValueError(
            f"forms is a list of up to {MAX_FORMS} non-empty strings of up to {MAX_FORM} characters"
        )
    seen, out = set(), []
    for f in (x.strip() for x in v):
        if f.casefold() not in seen:
            seen.add(f.casefold())
            out.append(f)
    return out


def _pick(p) -> dict | None:
    if p is None:
        return None
    from .namecands import pick_ok  # namecands imports names

    ok = (pick_ok(p) and set(p) == {"kind", "index", "event", "order", "approximate"}
          and p["kind"] in ("said", "first") and p["index"] >= 0 and len(p["event"]) <= MAX_SPEAKER
          and isinstance(p["approximate"], bool))  # fmt: skip
    if not ok:
        raise ValueError("pick is {kind, index, event, order, approximate}")
    return p


def _with_row(record: dict, speaker: str, row: dict) -> dict:
    """The record with `row` in place of the speaker's row, or added (a table speaker with no row yet), checked."""
    out = [row if r["speaker"] == speaker else r for r in record["speakers"]]
    if speaker not in {r["speaker"] for r in record["speakers"]}:
        out.append(row)
    return check_record({**record, "speakers": out})


WAIT_KEYS = {"action", "speaker", "said", "based_on"}


def _wait(record: dict, row: dict, body: dict, action: str) -> tuple[dict, dict]:
    """ADR 0088: "Not in the lines loaded yet" (wait) and the table's "Decide now" (unwait). `said` is the finder's
    count of said-as-name lines when the name was set to wait; the endpoint puts it in, never the page."""
    extra = sorted(set(body) - WAIT_KEYS)
    if extra:
        raise ValueError(f"{action} takes the speaker only, not {', '.join(extra)}")
    speaker = row["speaker"]
    if action == "unwait":
        if "waiting" not in row:
            raise ValueError("unwait: this name is not waiting")
        del row["waiting"]
        return _with_row(record, speaker, row), {"action": "unwait", "speaker": speaker}
    if row["kind"] != "name" or row["known_from"] != UNSET:
        raise ValueError("only an undecided name can wait for later lines")
    w = {"said": body.get("said")}
    if not waiting_ok(w):
        raise ValueError("wait needs said: how many lines say the name now (0 or more)")
    row["waiting"] = w
    return _with_row(record, speaker, row), {
        "action": "wait",
        "speaker": speaker,
        "said": w["said"],
    }


def apply(
    record: dict, rows: list[dict], body: dict, keys: set[tuple[str, int]]
) -> tuple[dict, dict]:
    """One change to the record: (new record, the change to log). ValueError is a bad body, LookupError an
    unknown speaker. `rows` is the record's speakers plus the table's (namecands.with_table_speakers)."""
    from .bible import (
        token_fallback,  # bible imports listen; kept local so `names` imports first cleanly
    )

    action = body.get("action")
    if action == "shared":
        form, on = body.get("form"), body.get("on")
        if (not isinstance(form, str) or not form.strip() or len(form) > MAX_FORM
                or not isinstance(on, bool)):  # fmt: skip
            raise ValueError(
                f"shared needs a form (up to {MAX_FORM} characters) and on (true or false)"
            )
        known = {f.casefold() for r in rows for f in r["forms"]} | {
            f.casefold() for f in record["shared_forms"]
        }
        if form.strip().casefold() not in known:
            raise ValueError("shared: no speaker has that form")
        kept = [f for f in record["shared_forms"] if f.casefold() != form.strip().casefold()]
        new = {**record, "shared_forms": kept + ([form.strip()] if on else [])}
        return check_record(new), {"action": "shared", "form": form.strip(), "on": on}
    if action not in ("decide", "edit", "kind", "wait", "unwait", "undecide"):
        raise ValueError(
            "action must be decide, edit, kind, wait, unwait, undecide, shared or rewrite"
        )
    speaker = body.get("speaker")
    if not isinstance(speaker, str) or len(speaker) > MAX_SPEAKER:
        raise ValueError("speaker is a string")
    row = next((dict(r) for r in rows if r["speaker"] == speaker), None)
    if row is None:
        raise LookupError(f"no speaker {speaker!r} in the record or the script table")
    if action in ("wait", "unwait"):
        return _wait(record, row, body, action)
    if action == "edit" and not ("box" in body and "forms" in body):
        raise ValueError("edit saves a box and forms")
    # before any field changes: the box is how the protagonist is recognised
    tok = token_fallback(row)
    if tok is not None and body.get("kind") == "role":
        raise ValueError("the protagonist is a name")
    if "box" in body:
        if not isinstance(body["box"], str) or len(body["box"]) > MAX_BOX:
            raise ValueError(f"box is a string of up to {MAX_BOX} characters")
        if tok is not None and body["box"].strip() != row["box"]:
            raise ValueError("the protagonist's box is fixed")
        row["box"] = body["box"].strip()
    if "forms" in body:
        forms = _forms(body["forms"])
        if tok is not None and forms != row["forms"]:
            raise ValueError("the protagonist's forms are fixed")
        row["forms"] = forms
    if "exact_case" in body:  # ADR 0086; a page that does not send it keeps the row's flag
        if not isinstance(body["exact_case"], bool):
            raise ValueError("exact_case is true or false")
        if tok is not None and body["exact_case"]:
            raise ValueError("the protagonist's name is matched in any case")
        row.pop("exact_case", None)
        if body["exact_case"]:
            row["exact_case"] = True  # stored only when true: absent is false
    change: dict = {"action": action, "speaker": speaker}
    if action == "decide":
        if "known_from" not in body:
            raise ValueError("decide needs known_from: {event, order} or null (never in the game)")
        k = body["known_from"]
        # the row's own stored moment is kept as it is (review I3: a migrated "from line 1" is order 0, which no
        # table line has); any other moment must be a line of the table
        own = isinstance(k, dict) and _known_ok(k) and k == row["known_from"]
        if (
            k is not None
            and not own
            and not (_known_ok(k) and k != UNSET and (k["event"], k["order"]) in keys)
        ):
            raise ValueError(
                "known_from is null or {event, order} of a line in the script table: not a line"
            )
        row.update(known_from=k, decided_by="maintainer")
        row.pop("waiting", None)  # ADR 0088: any decision ends the wait
        pick = _pick(body.get("pick"))
        if pick is not None and (
            k is None or (pick["event"], pick["order"]) != (k["event"], k["order"])
        ):
            raise ValueError("pick must be the moment chosen as known_from")
        change.update(known_from=k, pick=pick)
    elif action == "kind":
        if body.get("kind") not in KINDS:
            raise ValueError("kind is name or role")
        row.update(kind=body["kind"], decided_by="maintainer")
        if body["kind"] == "role":
            row.pop("waiting", None)  # ADR 0088: a label never waits
        change["kind"] = body["kind"]
    elif (
        action == "undecide"
    ):  # ADR 0088: the table's "back to undecided"; the name goes back to the card
        if row["kind"] != "name":
            raise ValueError("only a name can go back to undecided")
        if row["known_from"] == UNSET:
            raise ValueError("this name is already undecided")
        row.update(known_from=UNSET, decided_by="maintainer")
    # "edit" saves only the fields above, on any row. An undecided one (ADR 0087 amends ADR 0070) keeps known_from
    # "unset", its decided_by and its `waiting`: still undecided, guarded everywhere (ADR 0085).
    return _with_row(record, speaker, row), change


def inputs(data: Path, table: Path | None, scenes: list[SceneBorders]):
    """(chapters, rows_by_chapter, captured, every_row) for the generator; every_row None without the table."""
    every = game_rows(table)
    captured = {s.event: s.chapter for s in scenes}
    chapters = chapter_scenes(data, scenes)
    by: dict[str, list[dict]] = {}
    for r in every or []:
        if (ch := chapter_of_event(r["scene"], captured)) in chapters:
            by.setdefault(ch, []).append(r)
    return chapters, by, captured, every


def mirror(
    data: Path, store: Store, table: Path | None, scenes: list[SceneBorders]
) -> dict[str, View] | None:
    """Rewrite the record file and every captured chapter's view from the log. None: no record. Any failure (an
    unreadable table, lines or borders, no table, a write) withdraws every view, then raises (review I1)."""
    record, _ = current(store)
    if record is None:
        return None
    try:
        chapters, by, captured, every = inputs(data, table, scenes)
        if every is None:  # who talks where is unknown: no view can be told to match the log
            raise RecordError(no_table(data, table))
        listen.write_json_atomic(record_path(data), record)
    except Exception:
        withdraw(data, view_folders(data))
        raise
    return write_views(data, record, chapters, by, captured, every=every)


def no_table(data: Path, table: Path | None) -> str:
    """Why the names page has no script table (re-review N2). Started without --table: say so; started with it but
    the file is gone: name the file, from the data folder when it is inside it, and never suggest the flag again."""
    if table is None:
        return "no script table: start fleet-review with --table; nothing saved"
    path = table / "script-table.jsonl"
    try:
        shown = path.relative_to(data).as_posix()
    except ValueError:
        shown = (
            path.name
        )  # outside the data folder: the file name only, never a user's absolute path
    return f"the script table {shown} cannot be read (it is missing); nothing saved"


def after_revert(store: Store, correction_id: int) -> dict | None:
    """The record as the log will have it once `correction_id` is reverted (store.effective, minus that row)."""
    rows = [c for c in store.history(SCOPE) if c.target == TARGET]
    undone = {c.supersedes for c in rows if c.kind == "revert"} | {correction_id}
    live = [c for c in rows if c.kind != "revert" and c.id not in undone]
    return live[-1].value["record"] if live else None


def publish(data: Path, record: dict, views: dict[str, View]) -> dict[str, View]:
    """After the log row: the record file, then the views built before it. Any failure withdraws every view."""
    try:
        listen.write_json_atomic(record_path(data), record)
    except Exception:
        withdraw(data, set(views) | set(view_folders(data)))
        raise
    return put_views(data, views)
