"""The FastAPI app (spec sections 2 and 3). Files are re-read on each request: they are small, and the pipeline may
rewrite them while the app runs."""

import dataclasses
import datetime
import hashlib
import re
import threading
from contextlib import asynccontextmanager
from math import isfinite
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)

from . import (
    bible,
    choices,
    editcontext,
    editor,
    leftovers,
    listen,
    lostlines,
    missed,
    namecands,
    names,
    pages,
    pass2page,
    pass2review,
    pass2rules,
    pipeline,
    pipeline_state,
)
from . import styleguide as inventory
from .chapter import chapter_dirs, chapter_payload, line_detail, load_run
from .chapter import scene_state as chapter_scene_state
from .gcloud import TokenError
from .media import Media, snap
from .runner import PASS1, AlreadyRunning, ConfigError, RequeueFailed, Runner, check_scene
from .security import inside, install_guard
from .sources import (
    DROP,
    PLACE,
    SourceError,
    border_sha,
    canonical_sha,
    drops,
    load_card_draft,
    load_scenes,
    place_entry,
    story_scenes,
    validate_card,
    write_moved,
)
from .state import (
    EPS,
    PLACED,
    STAGES,
    Progress,
    QueueItem,
    SceneView,
    build_queue,
    card_state,
    confirmed,
    leftover_item,
    progress,
    scene_views,
)
from .store import StaleUndo, Store

LEFTOVER_LOCK = threading.Lock()  # the check that a leftover still exists and its rows are one step
DROP_LOCK = threading.Lock()  # as above, for "Don't describe" and Bring back (two tabs)

PLACES_LOCK = (
    threading.Lock()
)  # one writer of bible.places.json at a time (ADR 0080): the click row and its mirror
NAMES_LOCK = (
    threading.Lock()
)  # one names change at a time: read the record, change it, log it, mirror it


def _names_unfinished(
    data: Path, row_id: int | None, record: dict | None, e: Exception
) -> JSONResponse:
    """The log has the change but a mirror write failed. names.publish / mirror withdrew every chapter view, so none
    names a character too early (review I1); the page says so and tells the maintainer to press Rewrite."""
    said = f"saved (row {row_id}); " if row_id is not None else ""
    left = [ch for ch in names.view_folders(data) if (data / ch / listen.NAMES).exists()]
    gone = (
        f"the views of {', '.join(left)} could not be withdrawn either"
        if left
        else "every chapter view was withdrawn"
    )
    return JSONResponse(
        {
            "detail": f"{said}the record file or chapter views were not rewritten ({type(e).__name__}); {gone}: "
            "press Rewrite",
            "recorded": [row_id] if row_id is not None else [],
            "record_sha": canonical_sha(record) if record is not None else None,
        },
        status_code=500,
    )


def chapter_spans(views) -> dict[tuple[str, str], tuple[float, float]]:
    """Per (chapter, source hash): the widened windows of all its scenes, movies included, as one span."""
    spans: dict[tuple[str, str], tuple[float, float]] = {}
    for v in views:
        lo, hi = pages.window(v, widen=True)
        key = (v.borders.chapter, v.borders.source_sha256)
        a, b = spans.get(key, (lo, hi))
        spans[key] = (min(a, lo), max(b, hi))
    return spans


def _neighbour(name: str | None, side: str, views, lines) -> pages.Neighbour | None:
    if name is None or name not in views:
        return None
    v = views[name]
    line = None
    if lines is not None and v.borders.kind != "leftover" and v.borders.event:
        mine = sorted((x for x in lines if x["event"] == v.borders.event), key=lambda x: x["t"])
        if mine:
            x = mine[-1] if side == "before" else mine[0]
            line = (x["event"], x["order"])
    return pages.Neighbour(side, name, v.borders.kind, v.end.value - v.start.value, line)


def _spoken(lo, scenes, lines) -> str:
    """The lines.json entries placed inside the leftover, and whose events they are (ADR 0090)."""
    if lines is None:
        return "Spoken lines not known"
    inside = [x for x in lines if x["t"] < lo.end - EPS and x["end"] > lo.start + EPS]
    if not inside:
        return "No spoken lines"
    mine = [s for s in scenes if s.chapter == lo.chapter]
    order = {s.scene: i for i, s in enumerate(mine)}
    by_event = {s.event: s.scene for s in mine if s.event}
    names = {by_event.get(x["event"]) for x in inside}
    known = sorted((n for n in names if n is not None), key=order.__getitem__)
    said = [f"{n}'s" for n in known] + (["no scene's"] if None in names else [])
    n = len(inside)
    head = "1 spoken line" if n == 1 else f"{n} spoken lines"
    return f"{head}, from {' and '.join(said)} event{'s' if len(said) > 1 else ''}"


def decision_for(lo, scenes, views, lines: list[dict] | None, has_table: bool) -> pages.Decision:
    """The leftover's decision block (ADR 0090): its neighbours as shown, each with its nearest placed line (the
    before scene's last, the after scene's first), and the spoken lines inside it. `lines` is the chapter's
    lines.json (None without one)."""
    return pages.Decision(
        leftover=lo,
        before=_neighbour(lo.before, "before", views, lines),
        after=_neighbour(lo.after, "after", views, lines),
        spoken=_spoken(lo, scenes, lines),
        has_table=has_table,
    )


def span_inside(lo, start, end) -> tuple[float, float]:
    """A start and end a request chose inside the leftover, or a 400."""
    try:
        start, end = round(float(start), 3), round(float(end), 3)
    except (TypeError, ValueError) as e:
        raise HTTPException(400, "start and end are seconds") from e
    if not (isfinite(start) and isfinite(end) and lo.start - EPS <= start < end <= lo.end + EPS):
        raise HTTPException(400, "start and end must stay inside the leftover, start before end")
    return start, end


def proxy_jobs(data: Path, store: Store) -> list[tuple[Path, str, tuple[float, float]]]:
    """What `serve` builds at start: one proxy per chapter whose source video exists inside the data folder."""
    data = data.resolve()
    # dropped scenes too (ADR 0150): a drop or its Undo never changes a chapter's proxy
    views = scene_views(load_scenes(data, store, keep_dropped=True), store)
    spans = chapter_spans(views.values())
    jobs, seen = [], set()
    for v in views.values():
        key = (v.borders.chapter, v.borders.source_sha256)
        if key in seen:
            continue
        seen.add(key)
        try:
            path = inside(data, data / v.borders.source)
        except PermissionError:
            continue
        if path.exists():
            jobs.append((path, key[1], spans[key]))
    return jobs


def create_app(
    data: Path,
    token: str,
    port: int,
    *,
    store: Store | None = None,
    media: Media | None = None,
    table: Path | None = None,
    cues: Path | None = None,
    runner: Runner | None = None,
    styleguide: bool = False,
) -> FastAPI:
    """`runner` runs jobs from the scene page (ADR 0069); None (the demo, ruling C10) offers no run anywhere.
    `styleguide` registers /styleguide, the design inventory (ADR 0091): the demo only, so `fleet-review serve` on
    real data keeps its route surface (ADR 0046)."""
    data = data.resolve()
    table = (
        table.resolve() if table is not None else None
    )  # the script table: read per line, on request
    cues = cues.resolve() if cues is not None else None  # the mod's cue sounds, local only
    store = store or Store(data / "review" / "corrections.db")
    media = media or Media(data)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        media.close()  # Ctrl+C: stop the proxy builder's ffmpeg and remove its temp file
        if runner is not None:
            runner.close()  # and every run's child tree (M11): no `fleet-results wait` left holding the token
            steps.close()  # the chapter's step too (ADR 0110)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    install_guard(app, token, port)

    @app.exception_handler(SourceError)
    async def source_error(_: Request, e: SourceError):
        return PlainTextResponse(f"pipeline file problem: {e}", status_code=500)

    def drafts(scenes) -> dict:
        return {s.scene: d for s in scenes if (d := load_card_draft(data, s.scene)) is not None}

    def state():
        scenes = load_scenes(data, store)
        return scenes, scene_views(scenes, store), drafts(scenes)

    def all_scenes():
        """Dropped scenes too (ADR 0150), marked."""
        return load_scenes(data, store, keep_dropped=True)

    def view_of(scene: str, dropped_ok: bool = False):
        """A dropped scene (ADR 0150) is a 409 for whatever would write to it; `dropped_ok`: its page and what that
        page reads, which get the scene's own borders, with no neighbour applied."""
        scenes, views, ds = state()
        if scene in views:
            return scenes, views[scene], ds
        gone = next((s for s in all_scenes() if s.scene == scene and s.dropped), None)
        if gone is None:
            raise HTTPException(404, f"no scene {scene}")
        if not dropped_ok:
            raise HTTPException(409, f"{scene} is not described: reload")
        return [*scenes, gone], scene_views([gone], store)[scene], drafts([gone])

    def names_model(scenes):
        """What the names page, its queue item and the bible's link share (ADR 0070), computed and never written:
        (record, last log row, lines, page rows, captured chapters in order, views, shown). None without a record
        or a script table."""
        record, last = names.current(store)
        if record is None:
            return None
        chapters, by, captured, every = names.inputs(data, table, scenes)
        if every is None:
            return None
        lines = namecands.game_lines(every, chapters, captured)
        order = sorted(chapters, key=namecands.chapter_order)
        rows = namecands.page_rows(record, lines, namecands.last_picks(store), order)
        said = {ch: {r["speaker"] for r in rows if ch in r["said_in"]} for ch in order}
        full = {
            **record,
            "speakers": namecands.with_table_speakers(record, lines),
        }  # as build_views (N1)
        views = {
            ch: names.chapter_view(full, chapters[ch], by[ch], captured, said=said[ch])
            if ch in by
            else names.View(ch, None, "no script-table rows for this chapter")
            for ch in order
        }
        # the file on disk against the computed view: a crash after the log row, a hand edit or re-segmentation
        # leaves it out of date, and the page and the queue say so (review I2)
        views = {
            ch: dataclasses.replace(v, on_disk=names.on_disk(data, v)) for ch, v in views.items()
        }
        return record, last, lines, rows, order, views, namecands.display_names(rows)

    def names_views_for(record: dict) -> dict:
        """Every captured chapter's view of `record`, built in memory before a names row is logged (review I1): no
        table, an unreadable table, lines or borders, or a chapter the table has no rows for refuses the change (400,
        nothing logged), so no logged change can leave a stale view."""
        try:
            scenes = story_scenes(data, store)
            chapters, by, captured, every = names.inputs(data, table, scenes)
            if every is None:
                raise HTTPException(400, names.no_table(data, table))
            return names.build_views(record, chapters, by, captured, every=every)
        except (SourceError, names.RecordError) as e:
            raise HTTPException(400, f"nothing saved: {e}") from e

    def names_once():
        """One request's names model: `names_model` on the first call, its answer (or SourceError) on every later one.
        Never kept across requests: other processes write the files and the database."""
        got: list = []

        def model():
            if not got:
                try:
                    got.append((names_model(story_scenes(data, store)), None))
                except SourceError as e:
                    got.append((None, e))
            value, error = got[0]
            if error is not None:
                raise error
            return value

        return model

    def names_items(first, names_of):
        try:
            model = names_of()
        # never fail the whole queue for the table (as bible.queue_items): a note above the deck
        except SourceError as e:
            return [QueueItem(next(iter(first.values())), "names", 0, f"Can't read: {e}", url="/names", kind="problem")] if first else []  # fmt: skip
        if model is None:
            return []
        return namecands.queue_items(model[5], first, model[6])

    def scene_orders() -> dict[str, list[str]]:
        """Each chapter's scenes in time order: how bible.json orders seen appearances (ADR 0097). Dropped scenes
        (ADR 0150) stay in: the bible's cards still name them, and a drop must not change the confirmed bible."""
        out: dict[str, list[str]] = {}
        for s in sorted(all_scenes(), key=lambda s: s.start):
            out.setdefault(s.chapter, []).append(s.scene)
        return out

    def first_scenes(scenes) -> dict[str, str]:
        first = {}
        for s in sorted(scenes, key=lambda s: s.start):
            first.setdefault(s.chapter, s.scene)
        return first

    def hand_stale(scenes, views):
        """ADR 0102: (scene, doc) -> whether a hand-made pass2.json's inputs changed after Use. A scene whose inputs
        cannot be read gets no item (never a failed queue); the rates and the script table are read once per queue
        load."""
        rates, every, told = [], [], []

        def with_dropped() -> list:
            """Dropped scenes too (ADR 0150): a name shown in one is still known after it."""
            if not told:
                told.append(all_scenes())
            return told[0]

        def rows_of(events: set[str]) -> list[dict] | None:
            if not every:
                every.append(listen.table_rows(table, {s.event for s in with_dropped()}))
            rows = every[0]
            return None if rows is None else [r for r in rows if r.get("scene") in events]

        def stale(scene: str, doc: dict) -> bool:
            try:
                if not rates:
                    rates.append(editor_rates())
                view = views[scene]
                folder = chapter_dirs(data, scenes)[view.borders.chapter]
                ctx = listen.context(data, with_dropped(), view, folder, table, rows_of)
                return editor.is_stale(ctx, *rates[0], doc)
            except (SourceError, HTTPException, OSError, ValueError):
                return False

        return stale

    def extra_items(scenes, views, names_of):
        first = first_scenes(scenes)
        gone = {s.scene for s in all_scenes() if s.dropped}
        asked = bible.queue_items(chapter_dirs(data, scenes), first, store, scene_orders())
        return (
            [i for i in asked if i.scene not in gone]
            + names_items(first, names_of)
            + pass2review.scene_cards(
                pass2review.queue_items(data, scenes, store, hand_stale(scenes, views))
                + pass2review.verdict_items(data, scenes, store)
            )
        )

    def plain_id(scene: str) -> bool:
        """ADR 0039's scene id rule, checked before a scene id reaches the runner (which refuses any other)."""
        try:
            check_scene(scene)
        except ValueError:
            return False
        return True

    def runnable(view) -> bool:
        """A confirmed scene, in-engine or movie, with a plain id: the scenes a job may run on (maintainer,
        2026-12-06)."""
        return runner is not None and plain_id(view.borders.scene) and confirmed(view)

    # "Skip for now" (ADR 0092): item key -> the stage it was skipped in, insertion order = oldest skip first. In
    # memory like the runner's runs, so every page and /next agree; a restart forgets them.
    skips: dict[tuple[str, str, str], int] = {}
    skips_lock = threading.Lock()

    def live_joins(scene: str, view: SceneView) -> list:
        """The scene's leftover joins that still apply: live rows (leftovers.joined) whose border is not stale."""
        return [
            c
            for c in leftovers.joined(store, scene)
            if not (view.start if c.target == "border.start" else view.end).stale
        ]

    def described_before_join(scene: str, view: SceneView, t) -> bool:
        """A job's results on disk are older than a live join: they do not cover the added seconds (ADR 0090)."""
        rows = live_joins(scene, view)
        folder = data / scene / t.results
        if not rows or not folder.is_dir():
            return False
        newest = max((p.stat().st_mtime for p in folder.rglob("*") if p.is_file()), default=None)
        made = max(datetime.datetime.fromisoformat(c.made_at).timestamp() for c in rows)
        return newest is not None and made > newest

    def job_states(scene: str, view: SceneView) -> list[tuple[str, object, str]]:
        """(type name, type, state) per job type on a runnable scene; a done job described before a join is
        "again". Empty without a runner or for a scene no job may run on."""
        if not runnable(view):
            return []
        out = []
        for name, t in runner.types.items():
            st = runner.snapshot(scene, name)["state"]
            if st == "done" and described_before_join(scene, view, t):
                st = "again"
            out.append((name, t, st))
        return out

    def leftover_items(scenes, views) -> list[QueueItem]:
        first = first_scenes(scenes)
        return [
            leftover_item(lo, first[ch])
            for ch, found in leftovers.all_leftovers(scenes, views, store).items()
            for lo in found
        ]

    def queue(scenes, ds, names_of=None):
        """The review queue in stage order (ADR 0092): borders, leftovers, the jobs to run on confirmed scenes, then
        the checks; skipped items last in their stage. `names_of`: the request's `names_once`, when it has one."""
        views = scene_views(scenes, store)

        def not_run(scene: str) -> list[tuple[str, str]]:
            out = []
            for name, t, st in job_states(scene, views[scene]):
                label = t.label.lower()
                if st == "none":
                    reason = f"The borders are confirmed; {label} has not run on this scene yet."
                elif st == "again":
                    reason = f"Described before the leftover was joined; {label} has to run again."
                else:
                    continue
                out.append((f"run-{name}", reason))
            return out

        with skips_lock:
            skipped = dict(skips)
        items = build_queue(
            scenes,
            store,
            ds,
            more=extra_items(scenes, views, names_of or names_once()),
            not_run=not_run if runner else None,
            leftover_items=leftover_items(scenes, views),
            skips=skipped,
        )
        # a skip ends when its item leaves the queue or changes stage
        here = {(i.key, i.stage) for i in items}
        with skips_lock:
            for k, st in skipped.items():
                if (k, st) not in here:
                    skips.pop(k, None)
        return items

    def deck(items: list[QueueItem]) -> list[QueueItem]:
        """The cards: file problems (stage 0) are notes, never a card, a skip or /next's target."""
        return [i for i in items if i.stage > 0]

    def next_url(scenes, ds) -> str | None:
        q = deck(queue(scenes, ds))
        if not q:
            return None
        return q[0].url or f"/scene/{q[0].scene}#{q[0].panel}"

    def stage_done(chapter: str, scenes, views, ds, items, names_of) -> dict[int, int]:
        """The finished units of one chapter per stage (ADR 0092's progress), derived on each call. A unit with an
        open item in `items` (the queue) is open, never done as well: a pass 2 scene whose texts are confirmed but
        still flagged, or decided names whose file is out of date (fix wave 9)."""
        mine = [views[s.scene] for s in scenes if s.chapter == chapter and s.scene in views]
        chapter_of = {s.scene: s.chapter for s in scenes}
        open_at = {(i.panel, i.scene) for i in items if i.stage > 0}
        names_open = any(p == "names" and chapter_of.get(sc) == chapter for p, sc in open_at)
        done = dict.fromkeys(STAGES, 0)
        done[2] = sum(1 for v in mine if confirmed(v) and v.borders.kind != "leftover")
        # a skipped stretch is done; a leftover made a scene only while that scene is confirmed (a stale one is
        # open in Borders, never done here as well)
        done[3] = sum(
            1
            for st in leftovers.stretches(store)
            if st.chapter == chapter
            and (st.as_ != "scene" or (st.id in views and confirmed(views[st.id])))
        )
        done[3] += sum(len(live_joins(v.borders.scene, v)) for v in mine)
        if runner is not None:
            done[4] = sum(
                1
                for v in mine
                for _, _, st in job_states(v.borders.scene, v)
                if st in ("done", "running")
            )
        for v in mine:
            d = ds.get(v.borders.scene)
            if d is not None and card_state(v, d, store).reviewed:
                done[5] += 1
            try:
                got = pass2review.load_v2(data / v.borders.scene)
            except pass2review.Unreadable:
                got = None  # the queue carries the note
            if got is not None and ("pass2", v.borders.scene) not in open_at:
                texts = pass2review.effective_on(store, v.borders.scene, pass2review.TEXTS, got[1])
                done[5] += int(texts[0] is not None)
        folder = chapter_dirs(data, scenes).get(chapter)
        try:
            st = (
                bible.bible_state(folder, chapter, store, scene_orders().get(chapter))
                if folder is not None
                else None
            )
        except bible.BibleFileError:
            st = None
        done[5] += int(st is not None and bool(st.confirmed))
        try:
            model = names_of()
        except SourceError:
            model = None
        view = model[5].get(chapter) if model is not None else None
        done[5] += int(view is not None and view.doc is not None and not names_open)
        return done

    def queue_progress(chapter: str) -> Progress:
        scenes, views, ds = state()
        chapter_of = {s.scene: s.chapter for s in scenes}
        names_of = names_once()
        items = queue(scenes, ds, names_of)
        done = stage_done(chapter, scenes, views, ds, items, names_of)
        return progress(items, chapter_of, chapter, done)

    # the card page's progress line (Task 7) reads it; so do the tests
    app.state.queue_progress = queue_progress

    def agreement_table():
        try:
            refs = pass2review.reference_scenes(data)
        except pass2review.Unreadable:
            return {}  # the queue carries the "unreadable" reason
        return pass2review.agreement_by_model(store, refs)

    def load_v2(scene: str):
        try:
            return pass2review.load_v2(data / scene)
        except pass2review.Unreadable as e:
            raise HTTPException(422, str(e)) from e

    def last_chapter(chapter_of: dict[str, str], chapters: list[str]) -> str | None:
        """The chapter of the newest correction on one of its scenes, else the first chapter (the all-clear link)."""
        c = store.latest()
        if c is not None and c.scene in chapter_of:
            return chapter_of[c.scene]
        return chapters[0] if chapters else None

    def card_decision(item: QueueItem, scenes, views):
        """The current leftover and its decision block, or None if the item's address no longer matches one."""
        chapter, _, span = (item.url or "").removeprefix("/leftover/").partition("/")
        try:
            a, b = leftovers.parse_address(span)
        except ValueError:
            return None
        lo = leftovers.match(leftovers.find(chapter, scenes, views, store), a, b)
        if lo is None:
            return None
        return decision_of(lo, scenes, views)

    def decision_of(lo, scenes, views) -> pages.Decision:
        """The leftover's decision block, with its chapter's lines.json when it can be read."""
        folder = chapter_dirs(data, scenes).get(lo.chapter)
        sha = next(s.source_sha256 for s in scenes if s.chapter == lo.chapter)
        try:
            lines = load_run(folder, sha).lines if folder is not None else None
        except SourceError:
            lines = None  # an unreadable lines.json: the spoken lines are not known
        return decision_for(lo, scenes, views, lines, has_table=table is not None)

    @app.get("/", response_class=HTMLResponse)
    def home(view: str = ""):
        """The queue as one card (ADR 0092), or every item grouped by stage with `?view=all`."""
        scenes, views, ds = state()
        names_of = names_once()
        items = queue(scenes, ds, names_of)
        cards = deck(items)
        chapters = list(chapter_dirs(data, scenes))
        chapter_of = {s.scene: s.chapter for s in scenes}
        first = cards[0] if cards else None
        chapter = chapter_of.get(first.scene) if first else last_chapter(chapter_of, chapters)
        decision = span = run_label = None
        if first is not None and first.panel == "leftover":
            decision = card_decision(first, scenes, views)
            if decision is not None:
                span = (decision.leftover.start, decision.leftover.end)
        elif first is not None and first.scene in views and first.panel not in pages.CHAPTER_ITEMS:
            span = (views[first.scene].start.value, views[first.scene].end.value)
        if first is not None and first.panel.startswith("run-") and runner is not None:
            t = runner.types.get(first.panel.removeprefix("run-"))
            run_label = t.label.lower() if t is not None else None
        return pages.queue_page(
            pages.QueuePage(
                items=items,
                chapters=chapters,
                chapter=chapter,
                progress=progress(
                    items,
                    chapter_of,
                    chapter,
                    stage_done(chapter, scenes, views, ds, items, names_of),
                )
                if chapter
                else None,
                card_span=span,
                scenes_spans=[
                    (v.start.value, v.end.value)
                    for s in scenes
                    if s.chapter == chapter and (v := views.get(s.scene)) is not None
                ],
                extent=leftovers.extent(chapter, scenes, views, store) if chapter else None,
                decision=decision,
                run_label=run_label,
                agreement=agreement_table() if view == "all" else {},
                names_todo=names_todo(names_of),
                view_all=view == "all",
                new_chapter=pipeline_state.next_chapter(data) if runner is not None else None,
            )
        )

    if styleguide:

        @app.get("/styleguide", response_class=HTMLResponse)
        def styleguide_page():
            return inventory.page()

    def names_todo(names_of) -> int | None:
        """The names link's count: the names on the card (ADR 0088: undecided and not waiting, or back from waiting).
        None (a plain link) without a record or a readable table, so the home page never fails for the names data."""
        try:
            model = names_of()
        except SourceError:
            return None
        return None if model is None else len(namecands.card_rows(model[3]))

    @app.get("/api/queue")
    def api_queue():
        scenes, _, ds = state()
        # `key` is the skip key, so the page never builds it
        return [dict(i.__dict__) | {"key": list(i.key)} for i in queue(scenes, ds)]

    @app.post("/api/queue/skip")
    def skip_item(body: dict):
        """Skip for now (`on: true`) or its Undo (`on: false`) for one deck item, by its key (ADR 0092)."""
        k, on = body.get("key"), body.get("on")
        if not (isinstance(k, list) and len(k) == 3 and all(isinstance(x, str) for x in k)):
            raise HTTPException(400, "key must be [panel, scene, url], three strings")
        if not isinstance(on, bool):
            raise HTTPException(400, "on must be true or false")
        k = tuple(k)
        scenes, _, ds = state()
        items = deck(queue(scenes, ds))
        with skips_lock:
            if on:
                stage = next((i.stage for i in items if i.key == k), None)
                if stage is None:
                    raise HTTPException(400, "no such item in the queue")
                skips.pop(k, None)  # a new skip is the newest: it goes behind every other skip
                skips[k] = stage
            elif skips.pop(k, None) is None:
                raise HTTPException(400, "this item is not skipped")
        return {"skipped": on}

    @app.get("/next")
    def next_item():
        scenes, _, ds = state()
        return RedirectResponse(next_url(scenes, ds) or "/", status_code=303)

    @app.get("/scene/{scene}", response_class=HTMLResponse)
    def scene_page(scene: str, widen: int = 0, at: float | None = None):
        if at is not None and not isfinite(at):
            raise HTTPException(400, "at must be a finite number of seconds")
        scenes, view, ds = view_of(scene, dropped_ok=True)
        if view.borders.dropped:
            return pages.scene_page(view, None, bool(widen), at)
        d = ds.get(scene)
        runs = (
            pages.run_section(scene, [runner.snapshot(scene, n) for n in runner.types])
            if runnable(view)
            else ""
        )
        return pages.scene_page(
            view,
            card_state(view, d, store) if d else None,
            bool(widen),
            at,
            runs=runs,
            lines=strong_lines_of(scenes, view.borders.chapter),
        )

    def strong_lines_of(scenes, chapter: str) -> list[dict] | None:
        """ADR 0151: the chapter's strong lines, a dropped scene's left out; None when they cannot be read."""
        lines = lostlines.strong_lines(chapter_dirs(data, scenes)[chapter])
        if lines is None:
            return None
        gone = {s.scene for s in all_scenes() if s.dropped}
        return [x for x in lines if x["scene"] not in gone]

    @app.get("/scene/{scene}/listen", response_class=HTMLResponse)
    def listen_page(scene: str):
        _, view, _ = view_of(scene, dropped_ok=True)
        has_v2 = reviewed = unreadable = False
        sha = ""
        try:  # an unreadable pass2.json must not break the room: it just cannot mark texts reviewed
            got = load_v2(scene)
        except HTTPException:
            got, unreadable = None, True
        if got is not None:
            has_v2, sha = True, got[1]
            # the same reading as the queue's "pass 2 not reviewed": a review made on this pass2.json
            reviewed = pass2review.effective_on(store, scene, pass2review.TEXTS, sha)[0] is not None
        return pages.listen_page(
            view, has_v2=has_v2, reviewed=reviewed, unreadable=unreadable, sha=sha
        )

    @app.get("/scene/{scene}/edit", response_class=HTMLResponse)
    def edit_page(scene: str):
        _, view, _ = view_of(scene)
        if not pass2rules.has_editor(
            view.borders.kind
        ):  # ADR 0100, 0136: movie and in-engine scenes
            return HTMLResponse(pages.editor_unavailable(view), status_code=404)
        return pages.editor_page(view)

    @app.get("/chapter/{chapter}", response_class=HTMLResponse)
    def chapter_page(chapter: str):
        scenes, views, ds = state()
        folders = chapter_dirs(
            data, all_scenes()
        )  # one with every scene dropped is still a chapter
        if chapter not in folders:
            raise HTTPException(404, f"no chapter {chapter}")
        # only ids, states and ends: no run files are read, so a bad heard.json cannot break this page
        items = {i.scene: i for i in build_queue(scenes, store, ds) if i.panel == "borders"}
        listed = [
            {
                "scene": v.borders.scene,
                "state": chapter_scene_state(v, items)[0],
                "end": v.end.value,
            }
            for v in views.values()
            if v.borders.chapter == chapter
        ]
        try:  # an unreadable bible file must not break the chapter page: the header says so
            bible_text = pages.bible_status(
                bible.bible_state(folders[chapter], chapter, store, scene_orders().get(chapter))
            )
        except bible.BibleFileError:
            bible_text = "unreadable"
        found = leftovers.find(chapter, scenes, views, store)
        lefts = [{"start": x.start, "end": x.end, "url": x.url} for x in found]
        summary = pages.chapter_summary(
            listed, lefts, leftovers.coverage(chapter, scenes, views, store)
        )
        first = first_scenes(scenes).get(chapter, "")  # the value the queue passes to leftover_item
        decisions = [(decision_of(lo, scenes, views), leftover_item(lo, first).key) for lo in found]
        gone = [
            (d.scene, d.start, d.end) for d in drops(store).values()
            if d.chapter == chapter and d.scene not in views
            and any(s.scene == d.scene and s.dropped for s in all_scenes())
        ]  # fmt: skip
        offered = missed_in(chapter, scenes, views, found)
        first_found = next((x.url for x in found if x.address in offered), None)
        return pages.chapter_page(
            chapter,
            table is not None,
            summary,
            listed,
            bible_text,
            decisions=decisions,
            first=first,
            runs_steps=runner is not None,
            dropped=sorted(gone, key=lambda g: g[1]),
            found=(sum(len(x) for x in offered.values()), first_found),
        )

    @app.get("/history/{scene}", response_class=HTMLResponse)
    def history(scene: str):
        return pages.history_page(scene, store.history(scene))

    def source_of(view) -> Path:
        try:
            path = inside(data, data / view.borders.source)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if not path.exists():
            raise HTTPException(404, f"source video not found: {view.borders.source}")
        return path

    @app.get("/media/{scene}/preview")
    def preview(scene: str, request: Request):
        _, view, _ = view_of(scene, dropped_ok=True)
        views = scene_views(all_scenes(), store)  # the spans proxy_jobs built
        lo, hi = pages.window(view, widen=True)
        lo = snap(lo)  # the same value the page was given
        try:
            raw_start = float(request.query_params.get("from", lo))
            raw_end = float(request.query_params.get("to", hi))
        except ValueError as e:
            raise HTTPException(400, "from and to are seconds") from e
        if not (isfinite(raw_start) and isfinite(raw_end)):
            raise HTTPException(400, "from and to must be finite")
        start, end = max(lo, raw_start), min(hi, raw_end)
        path = source_of(view)
        sha = view.borders.source_sha256
        span = chapter_spans(views.values()).get((view.borders.chapter, sha))
        try:
            out, start = media.preview(path, sha, start, end, span)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        # t=0 of the file is this source time (the page already knows it: see pages.scene_page)
        return FileResponse(
            out, media_type="video/mp4", headers={"X-Preview-Start": f"{start:.3f}"}
        )

    def leftover_of(chapter: str, span: str):
        """(scenes, views, ds, the current leftover) or 404/409; nothing is written before this passes."""
        try:
            a, b = leftovers.parse_address(span)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        scenes, views, ds = state()
        if chapter not in {s.chapter for s in scenes}:
            raise HTTPException(404, f"no chapter {chapter}")
        lo = leftovers.match(leftovers.find(chapter, scenes, views, store), a, b)
        if lo is None:
            raise HTTPException(409, "This stretch changed: reload to see the current leftovers")
        return scenes, views, ds, lo

    @app.get("/leftover/{chapter}/{span}", response_class=HTMLResponse)
    def leftover_page(chapter: str, span: str):
        """The leftover page (ADR 0090), or "This stretch changed" when the address is no current leftover."""
        try:
            a, b = leftovers.parse_address(span)
        except ValueError as e:
            raise HTTPException(404, str(e)) from e
        scenes, views, _ = state()
        if chapter not in {s.chapter for s in scenes}:
            raise HTTPException(404, f"no chapter {chapter}")
        found = leftovers.find(chapter, scenes, views, store)
        lo = leftovers.match(found, a, b)
        if lo is None:
            now = [
                (x.url, "Leftover", x.start, x.end)
                for x in found
                if x.start < b - EPS and x.end > a + EPS
            ] + [
                (f"/scene/{v.borders.scene}", v.borders.scene, v.start.value, v.end.value)
                for v in views.values()
                if v.borders.chapter == chapter
                and v.start.value < b - EPS
                and v.end.value > a + EPS
            ]
            return pages.stretch_changed_page(chapter, a, b, sorted(now, key=lambda r: r[2]))
        cuts = [
            t
            for name in (lo.before, lo.after)
            if name is not None and name in views
            for t in views[name].borders.cuts
        ]
        offered = missed_in(chapter, scenes, views, found).get(lo.address, [])
        return pages.leftover_page(
            decision_of(lo, scenes, views), cuts, [x for x in found if x != lo], offered
        )

    @app.get("/media/leftover/{chapter}/{span}/preview")
    def leftover_preview(chapter: str, span: str, request: Request):
        try:
            _, views, _, lo = leftover_of(chapter, span)
        except HTTPException as e:
            if e.status_code == 409:
                raise HTTPException(404, "no such leftover") from e
            raise
        first, hi = pages.leftover_window(lo)
        try:
            raw_start = float(request.query_params.get("from", first))
            raw_end = float(request.query_params.get("to", hi))
        except ValueError as e:
            raise HTTPException(400, "from and to are seconds") from e
        if not (isfinite(raw_start) and isfinite(raw_end)):
            raise HTTPException(400, "from and to must be finite")
        start, end = max(first, raw_start), min(hi, raw_end)
        view = next(v for v in views.values() if v.borders.chapter == chapter)
        path = source_of(view)
        sha = view.borders.source_sha256
        span_ = chapter_spans(views.values()).get((chapter, sha))
        try:
            out, start = media.preview(path, sha, start, end, span_)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return FileResponse(
            out, media_type="video/mp4", headers={"X-Preview-Start": f"{start:.3f}"}
        )

    @app.post("/api/leftover/{chapter}/{span}")
    def leftover_action(chapter: str, span: str, body: dict):
        action = body.get("action")
        if action not in ("before", "after", "scene", "skip", "found"):
            raise HTTPException(400, "action must be before, after, scene, skip or found")
        if body.get("reason") is not None and not isinstance(body.get("reason"), str):
            raise HTTPException(400, "reason is text")
        with LEFTOVER_LOCK:  # the check and the rows are one step
            scenes, views, _, lo = leftover_of(chapter, span)
            if action == "found":
                return place_scene(chapter, lo, scenes, views, body)
            n = leftovers.secs(lo.seconds)
            if action in ("before", "after"):
                name = lo.before if action == "before" else lo.after
                if name is None:
                    raise HTTPException(400, f"no scene {action} this leftover")
                v = views[name]
                target, value = (
                    ("border.end", lo.end) if action == "before" else ("border.start", lo.start)
                )
                c = store.add(
                    name,
                    target,
                    "set",
                    round(value, 3),
                    based_on=v.borders.sha256,
                    producer=v.borders.producer,
                    reason=f"{leftovers.JOINED}{lo.address}",
                )
                return {"recorded": [c.id], "said": f"Added {n} s to {name}."}
            sha = next(s.source_sha256 for s in scenes if s.chapter == chapter)
            new = leftovers.next_id(store, chapter)
            if action == "skip":
                c = store.add(
                    new,
                    leftovers.TARGET,
                    "set",
                    {
                        "chapter": chapter,
                        "as": "skip",
                        "start": lo.start,
                        "end": lo.end,
                        "source_sha256": sha,
                    },
                    based_on=sha,
                    producer="fleet-review",
                    reason=body.get("reason") or "nothing to describe here",
                )
                return {"recorded": [c.id], "said": f"Marked {n} s as nothing to describe."}
            start, end = span_inside(lo, body.get("start", lo.start), body.get("end", lo.end))
            entry = {"scene": new, "event": "", "kind": "leftover", "start": start, "end": end}
            rows = [
                store.add(
                    new,
                    leftovers.TARGET,
                    "set",
                    {
                        "chapter": chapter,
                        "as": "scene",
                        "start": start,
                        "end": end,
                        "source_sha256": sha,
                    },
                    based_on=sha,
                    producer="fleet-review",
                    reason=body.get("reason"),
                )
            ]
            for k in ("start", "end"):
                rows.append(
                    store.add(
                        new,
                        f"border.{k}",
                        "confirm",
                        entry[k],
                        based_on=border_sha(entry),
                        producer="fleet-review",
                    )
                )
            return {
                "recorded": [c.id for c in rows],
                "said": f"Made {new} from {leftovers.secs(end - start)} s.",
            }

    @app.get("/media/{scene}/frame")
    def frame(scene: str, t: float):
        _, view, _ = view_of(scene, dropped_ok=True)
        if not isfinite(t) or t < 0:
            raise HTTPException(400, "t must be a finite number of seconds, 0 or more")
        out = media.frame(source_of(view), view.borders.source_sha256, t)
        return FileResponse(out, media_type="image/jpeg")

    @app.get("/static/{name:path}")
    def static(name: str):
        kind = pages.assets().get(name)  # an allow-list: no path from the request reaches the disk
        if kind is None:
            raise HTTPException(404)
        return Response(pages.asset(name), media_type=kind, headers={"Cache-Control": "no-cache"})

    @app.post("/api/scene/{scene}/borders")
    def save_borders(scene: str, body: dict):
        _, view, _ = view_of(scene)
        s = view.borders
        action = body.get("action")
        if action == "confirm":
            values = {"start": view.start.value, "end": view.end.value}
        elif action == "save":
            try:
                values = {k: round(float(body[k]), 3) for k in ("start", "end")}
            except (KeyError, TypeError, ValueError) as e:
                raise HTTPException(400, "save needs start and end in seconds") from e
            lo, hi = pages.window(view, widen=True)
            if not lo - EPS <= values["start"] < values["end"] <= hi + EPS:
                raise HTTPException(400, "start must be before end, inside the ±50 s window")
        else:
            raise HTTPException(400, "action must be confirm or save")
        recorded = []
        for k in ("start", "end"):
            shown = view.start.value if k == "start" else view.end.value
            kind = "confirm" if abs(values[k] - shown) < EPS else "set"
            c = store.add(
                scene,
                f"border.{k}",
                kind,
                values[k],
                based_on=s.sha256,
                producer=s.producer,
                reason=body.get("reason"),
            )
            recorded.append(c.id)
        # no next item: the page goes to the queue, and building it here as well only delayed that
        return {"recorded": recorded}

    @app.post("/api/scene/{scene}/drop")
    def drop_scene(scene: str, body: dict):
        """ "Don't describe" (`on: true`) and Bring back (`on: false`), ADR 0150: one correction row, or its revert.
        Nothing else is written, so an Undo of either restores the state exactly."""
        on = body.get("on")
        if not isinstance(on, bool):
            raise HTTPException(400, "on must be true or false")
        with DROP_LOCK:  # the check and the row are one step
            if on:
                _, view, _ = view_of(scene)
                s = view.borders
                value = {"chapter": s.chapter, "event": s.event,
                         "start": view.start.value, "end": view.end.value}  # fmt: skip
                c = store.add(scene, DROP, "set", value, based_on=s.sha256, producer="fleet-review")
                return {"recorded": [c.id], "said": f"{scene} won't be described."}
            _, view, _ = view_of(scene, dropped_ok=True)
            if not view.borders.dropped:
                raise HTTPException(409, f"{scene} is described already: reload")
            c = store.revert(drops(store)[scene].correction.id)
            return {"recorded": [c.id], "said": f"{scene} is back."}

    @app.post("/api/scene/{scene}/card")
    def save_card(scene: str, body: dict):
        _, view, ds = view_of(scene)
        d = ds.get(scene)
        if d is None:
            raise HTTPException(404, "no card draft for this scene")
        cs = card_state(view, d, store)
        if cs.blocked:
            raise HTTPException(409, "confirm the scene's borders first")
        action = body.get("action")
        if action == "accept":
            kind, value = "confirm", cs.card
        elif action == "save":
            try:
                value = validate_card(body.get("card"))
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            kind = "confirm" if value == cs.card else "set"
        else:
            raise HTTPException(400, "action must be accept or save")
        c = store.add(
            scene,
            "card",
            kind,
            value,
            based_on=d.sha256,
            producer=d.producer,
            reason=body.get("reason"),
        )
        return {"recorded": [c.id]}

    def mirror_moved(chapter: str) -> None:
        folder = chapter_dirs(data, all_scenes()).get(chapter)
        if folder is not None:
            write_moved(folder, store)

    def missed_in(chapter: str, scenes, views, gaps) -> dict[str, list[missed.Suggestion]]:
        """ADR 0153: the missed scenes to offer on the chapter's leftovers `gaps`, by address. {} when the chapter
        has no missed.json, or a file it is checked against cannot be read."""
        folder = chapter_dirs(data, scenes).get(chapter)
        if folder is None or not gaps:
            return {}
        sha = next(s.source_sha256 for s in scenes if s.chapter == chapter)
        found = missed.read(folder, sha)
        if not found:
            return {}
        try:
            lines = load_run(folder, sha).lines or []
        except SourceError:
            return {}  # without the line times a well-placed scene cannot be told
        listed = {
            v.borders.event: v
            for v in views.values()
            if v.borders.chapter == chapter and v.borders.event
        }
        gone = {
            d.event: d.scene
            for d in drops(store).values()
            if d.chapter == chapter and d.scene not in views and d.event not in listed
        }
        return missed.suggestions(found, listed, gone, gaps, lines)

    def next_placed_id(chapter: str) -> str:
        """A new id no scene and no place row, a reverted one included, ever had; the segmenter counts -s only."""
        pat = re.compile(rf"{re.escape(chapter)}-m(\d{{3,}})")
        used = [c.scene for c in store.history() if c.target == PLACE]
        used += [s.scene for s in all_scenes()]
        n = max((int(m.group(1)) for x in used if (m := pat.fullmatch(x))), default=0)
        return f"{chapter}-m{n + 1:03d}"

    def pass2_sha(scene: str) -> str | None:
        """What a place row and its revert keep of the pass2.json there is now (sources.made_elsewhere)."""
        path = data / scene / "pass2.json"
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None

    def move_confirms(put) -> list:
        """The border confirmations made with a place row: add_many numbered them right after it."""
        out = []
        for row in (store.get(put.id + 1), store.get(put.id + 2)):
            if row is None or row.scene != put.scene or row.reason != PLACED:
                break
            if row.target not in ("border.start", "border.end"):
                break
            out.append(row)
        return out

    def revert_move(put):
        """A move is three rows, and History reverts them as one (ADR 0153): a border confirmation left alone would
        go on hiding the approval before it. The place row's revert."""
        with LEFTOVER_LOCK:
            undone = {c.supersedes for c in store.history(put.scene) if c.kind == "revert"}
            if put.id in undone:
                raise HTTPException(400, f"correction {put.id} is already reverted")
            rows = [put, *(c for c in move_confirms(put) if c.id not in undone)]
            seen = {"described": pass2_sha(put.scene)}
            return store.add_many(
                [{"scene": c.scene, "target": c.target, "kind": "revert",
                  "value": seen if c.target == PLACE else None, "supersedes": c.id} for c in rows]
            )[0]  # fmt: skip

    def restore_move(undone_by):
        """History's Undo of that: the three rows again. A border row that a later save was hiding stays reverted,
        so the save still counts. The place row's copy."""
        with LEFTOVER_LOCK:
            put = store.get(undone_by.supersedes)
            newest = [c for c in store.history(put.scene) if c.target == PLACE][-1]
            if newest.id != undone_by.id:
                raise HTTPException(409, "changed since: reload")
            copies = [(put, {**put.value, "described": pass2_sha(put.scene)})]
            for c in move_confirms(put):
                last = [x for x in store.history(c.scene) if x.target == c.target][-1]
                if last.kind != "revert" or last.supersedes != c.id:
                    raise HTTPException(409, "changed since: reload")
                now = store.effective(c.scene, c.target)
                if now is None or now.id < c.id:
                    copies.append((c, c.value))
            return store.add_many(
                [{"scene": c.scene, "target": c.target, "kind": c.kind, "value": value,
                  "based_on": c.based_on, "producer": c.producer,
                  "reason": f"undoes revert #{undone_by.id}" if c.target == PLACE else PLACED}
                 for c, value in copies]
            )[0]  # fmt: skip

    def place_scene(chapter: str, lo, scenes, views, body: dict) -> dict:
        """ "Move it here", "Bring it back here", "Add it here" (ADR 0153): one place row and the two border
        confirmations on it, in one transaction, so the toast's Undo restores the state exactly."""
        gaps = leftovers.find(chapter, scenes, views, store)
        offered = missed_in(chapter, scenes, views, gaps).get(lo.address, [])
        s = next((x for x in offered if x.event == body.get("event")), None)
        if s is None:
            raise HTTPException(409, "this scene is not offered here any more: reload")
        start, end = span_inside(lo, body.get("start", s.start), body.get("end", s.end))
        scene = s.scene or next_placed_id(chapter)
        was = None
        if s.action == "move":
            was = [views[scene].start.value, views[scene].end.value]
        elif s.action == "back":
            was = [drops(store)[scene].start, drops(store)[scene].end]
        sha = next(x.source_sha256 for x in scenes if x.chapter == chapter)
        described = pass2_sha(scene)
        value = {"chapter": chapter, "event": s.event, "kind": s.kind, "start": start, "end": end,
                 "was": was, "lines": list(s.lines), "described": described}  # fmt: skip
        based_on = border_sha(place_entry(scene, s.event, s.kind, start, end))
        by = {"scene": scene, "producer": "fleet-review"}
        put = {**by, "target": PLACE, "kind": "set", "value": value, "based_on": sha}
        confirms = [
            {**by, "target": f"border.{k}", "kind": "confirm", "value": v, "based_on": based_on,
             "reason": PLACED}
            for k, v in (("start", start), ("end", end))
        ]  # fmt: skip
        rows = store.add_many([put, *confirms])
        mirror_moved(chapter)
        at = leftovers.clock(start)
        said = {
            "move": f"{scene} moved to {at}.",
            "back": f"{scene} is back, at {at}.",
            "add": f"Added {scene} at {at}.",
        }[s.action]
        if described:
            said += " It was described at its old place: describe it again."
        return {"recorded": [c.id for c in rows], "said": said}

    def mirror_places_after(row) -> None:
        """A place click or a bible card that a revert or its undo changed: bible.places.json follows (ADR 0080),
        only for the draft the row was made on. A move (ADR 0153): lines.moved.json follows."""
        if row.target == PLACE:
            mirror_moved(row.value["chapter"])
            return
        if row.target not in (bible.PLACE, bible.TARGET):
            return
        folder = chapter_dirs(data, state()[0]).get(row.scene)
        with PLACES_LOCK:
            cur = bible.bible_state(folder, row.scene, store) if folder is not None else None
            if cur is not None and cur.draft_sha == row.based_on:
                bible.mirror_places(folder, row.scene, row.based_on, store, cur.entities)

    @app.post("/api/correction/{correction_id}/revert")
    def revert(correction_id: int):
        c0 = store.get(correction_id)
        if c0 is not None and c0.target == names.TARGET:
            if c0.kind != "revert" and c0.value.get("change", {}).get("action") == "migrate":
                raise HTTPException(400, "the migration is not undone here")
            # the check, the revert row and the mirror are one step (like save_names)
            with NAMES_LOCK:
                cur = names.current(store)[1]
                if c0.kind != "revert" and (cur is None or cur.id != c0.id):
                    # every row is a full snapshot: reverting an older one would change nothing now
                    # and the next Undo would then drop two decisions
                    raise HTTPException(409, "the names changed in another tab: reload")
                # everything the Undo will write is built before its row is logged (review I1): a missing or
                # unreadable table, lines or borders, or a chapter with no table rows, refuses it with nothing logged
                after = names.after_revert(store, c0.id)
                if c0.kind != "revert" and after is None:
                    raise HTTPException(400, "nothing to go back to")
                views = names_views_for(after) if c0.kind != "revert" else {}
                try:
                    c = store.revert(correction_id)
                except KeyError as e:
                    raise HTTPException(404, "no such correction") from e
                except ValueError as e:
                    raise HTTPException(400, str(e)) from e
                try:
                    names.publish(data, after, views)
                except Exception as e:  # noqa: BLE001 - any write failure: the log has the row
                    return _names_unfinished(data, c.id, names.current(store)[0], e)
            return JSONResponse({"recorded": [c.id]})
        if c0 is not None and c0.target == PLACE and c0.kind != "revert":
            c = revert_move(c0)
            mirror_places_after(c0)
            return JSONResponse({"recorded": [c.id]})
        try:
            c = store.revert(correction_id)
        except KeyError as e:
            raise HTTPException(404, "no such correction") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if c.supersedes is not None:
            mirror_places_after(store.get(c.supersedes))
        return JSONResponse({"recorded": [c.id]})

    @app.post("/api/correction/{correction_id}/undo")
    def undo_revert(correction_id: int):
        """ADR 0093 (amends 0046): History's Undo of a Revert, a copy of the reverted row."""
        r0 = store.get(correction_id)
        if r0 is not None and r0.target == names.TARGET:
            raise HTTPException(400, "the names keep their own Undo")
        if r0 is not None and r0.target == PLACE and r0.kind == "revert":
            c = restore_move(r0)
            mirror_places_after(c)
            return JSONResponse({"recorded": [c.id]})
        try:
            c = store.undo_revert(correction_id)
        except KeyError as e:
            raise HTTPException(404, "no such correction") from e
        except StaleUndo as e:
            raise HTTPException(409, "changed since: reload") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        mirror_places_after(c)
        return JSONResponse({"recorded": [c.id]})

    @app.post("/api/names")
    def save_names(body: dict):
        with NAMES_LOCK:
            record, _ = names.current(store)
            if record is None:
                raise HTTPException(
                    409, "no names record yet: run fleet-review names-migrate --chapter ch1"
                )
            scenes = story_scenes(data, store)
            if table is None:
                raise HTTPException(400, names.no_table(data, table))
            if body.get("based_on") != canonical_sha(record):
                raise HTTPException(409, "the names changed in another tab: reload")
            if body.get("action") == "rewrite":
                try:  # the record file and every view, from the log; any failure withdraws every view
                    views = names.mirror(data, store, table, scenes)
                except Exception as e:  # noqa: BLE001 - any failure: tell the page
                    return _names_unfinished(data, None, record, e)
                return {"recorded": [], "record_sha": canonical_sha(record),
                        "views": {ch: v.why for ch, v in (views or {}).items()}}  # fmt: skip
            try:
                chapters, by, captured, every = names.inputs(data, table, scenes)
            except SourceError as e:
                raise HTTPException(400, f"nothing saved: {e}") from e
            if every is None:
                raise HTTPException(400, names.no_table(data, table))
            lines = namecands.game_lines(every, chapters, captured)
            rows = namecands.with_table_speakers(record, lines)
            if (
                body.get("action") == "wait"
            ):  # ADR 0088: the count is the finder's, never the page's
                who = next((r for r in rows if r["speaker"] == body.get("speaker")), None)
                body = {**body, "said": namecands.said_count(who, lines) if who is not None else 0}
            try:
                record, change = names.apply(
                    record, rows, body, {(x.event, x.order) for x in lines}
                )
            except LookupError as e:
                raise HTTPException(404, str(e)) from e
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            # every view is built before the log row (review I1): a refusal here logs nothing
            try:
                views = names.build_views(record, chapters, by, captured, every=every)
            except (SourceError, names.RecordError) as e:
                raise HTTPException(400, f"nothing saved: {e}") from e
            # the record file first, then the log row (names.save); a failed log write restores the file
            ids = [names.save(data, store, record, change, producer="fleet-review").id]
            # the views last: the log is the truth, and {"action": "rewrite"} completes a failed run
            try:
                views = names.put_views(data, views)
            except Exception as e:  # noqa: BLE001 - any write failure: every view is withdrawn
                return _names_unfinished(data, ids[0], record, e)
            return {"recorded": ids, "record_sha": canonical_sha(record),
                    "views": {ch: v.why for ch, v in views.items()}}  # fmt: skip

    @app.get("/names", response_class=HTMLResponse)
    def names_page(decide: str | None = None):
        """The names page (ADR 0070, ADR 0088). It only reads: the chapter files' state is computed, never written.
        `decide`: a row id to put on the card (the table's "decide it in the card"), when that name is to decide."""
        if names.current(store)[0] is None:
            return pages.names_page({"migrated": False, "has_table": table is not None})
        scenes = story_scenes(data, store)
        try:
            model = names_model(scenes)
        except SourceError as e:  # a broken table: the page says so, never a 500
            return pages.names_page({"migrated": True, "has_table": True, "unreadable": str(e)})
        if model is None:
            return pages.names_page({"migrated": True, "has_table": False})
        record, last, lines, rows, order, views, shown = model
        live = last if last.value.get("change", {}).get("action") != "migrate" else None
        counts = {"total": len(rows), "unset": sum(r["unset"] for r in rows)}
        counts |= {g: sum(r["group"] == g for r in rows) for g in namecands.GROUPS}
        return pages.names_page({
            "rows": rows, "based_on": canonical_sha(record), "views": views, "counts": counts,
            "chapters_total": len({x.chapter for x in lines if x.chapter} | set(order)),
            "captured": order, "last": live, "shown": shown,
            "last_text": namecands.describe_change(live.value.get("change", {}), lines, shown) if live else None,
            "migrated": True, "has_table": True, "decide": decide,
        })  # fmt: skip

    def chapter_of(chapter: str):
        """The chapter's scene views, its queue items (borders panel) and its run; 404 if not a loaded chapter."""
        scenes, views, ds = state()
        every = all_scenes()
        folder = chapter_dirs(data, every).get(chapter)
        if folder is None:
            raise HTTPException(404, f"no chapter {chapter}")
        mine = [v for v in views.values() if v.borders.chapter == chapter]
        items = {i.scene: i for i in build_queue(scenes, store, ds) if i.panel == "borders"}
        sha = next(s.source_sha256 for s in every if s.chapter == chapter)
        return mine, items, load_run(folder, sha)

    def _bible_frames(st, mine, views, rows, marks):
        """Each card's frames (ADR 0092): current picks, candidates and every marked shot, the first 8 flagged.
        Also the strips (entity_strips), which the page's card header still counts."""
        order = [s.scene for s in mine]
        # ADR 0150: a dropped scene's frames are not listed, so none of them has to be marked
        gone = {s.scene for s in all_scenes() if s.dropped}
        entities = [
            {**e, **{k: [a for a in e[k] if a["scene"] not in gone]
                     for k in ("appearances", "candidates") if e.get(k)}}
            for e in st.entities
        ]  # fmt: skip
        marks = {
            i: {k: v for k, v in m.items() if k.rpartition(":")[0] not in gone}
            for i, m in marks.items()
        }
        wanted = {a["scene"] for e in entities for a in e["appearances"]} & set(order)
        extra = {k.rpartition(":")[0] for m in marks.values() for k in m}
        cand_scenes = {c["scene"] for e in entities for c in e.get("candidates") or []}
        read = {
            s: listen.read_shots(inside(data, data / s))
            for s in (wanted | cand_scenes | extra) & set(order)
        }
        cands = bible.candidate_frames(entities, read)
        strips = bible.entity_strips(entities, order, {s: read[s] for s in wanted},
                                     {s: views[s].end.value for s in wanted if s in views})  # fmt: skip
        frames = bible.card_frames(
            entities, strips, cands, bible.line_texts(rows), order, marks, read
        )
        return {i: bible.flag_shown(f) for i, f in frames.items()}, strips

    @app.get("/chapter/{chapter}/bible", response_class=HTMLResponse)
    def bible_page(chapter: str):
        scenes, views, _ = state()
        folder = chapter_dirs(data, scenes).get(chapter)
        if folder is None:
            raise HTTPException(404, f"no chapter {chapter}")
        mine = sorted((s for s in scenes if s.chapter == chapter), key=lambda s: s.start)
        st = bible.bible_state(folder, chapter, store, scene_orders().get(chapter))
        if st is None:
            return HTMLResponse(pages.bible_page(chapter, None, [], {}, None), status_code=404)
        names, roles = listen.read_names_and_roles(folder)
        rows = listen.table_rows(table, {s.event for s in mine})
        marks = bible.current_marks(store, chapter, st.draft_sha, st.entities)
        frames, strips = _bible_frames(st, mine, views, rows, marks)
        run = load_run(folder, mine[0].source_sha256)
        cards = bible.speaker_cards([(s.scene, s.event) for s in mine], run.lines, rows, names)
        if cards:  # "name known from", the names page's own label (ADR 0070)
            try:
                model = names_model(scenes)
            except SourceError:
                model = None
            by_row = {r["speaker"]: r for r in model[3]} if model else {}
            for c in cards:
                if r := by_row.get(c["speaker"]):
                    c["known"] = (r["reveal"], f"/names#{r['id']}")
        labels = bible.speaker_labels(st.entities, names, rows or [],
                                      [r["text"] for r in rows or [] if isinstance(r.get("text"), str)],
                                      listen.load_config(data), roles=roles)  # fmt: skip
        placed, stale_placed = bible.placed_descriptions(folder, st.draft_sha)
        places = bible.current_places(store, chapter, st.draft_sha, st.entities)
        placed, moved = bible.placed_for_clicks(placed, places, st.entities)
        drafted = datetime.date.fromtimestamp((folder / bible.DRAFT).stat().st_mtime).isoformat()
        return pages.bible_page(
            chapter, st, [sp["speaker"] for sp in names or []], strips, cards,
            has_names=names is not None, has_lines=run.lines is not None, labels=labels,
            shown={sp["speaker"]: bible.display_name(sp) for sp in names or []},
            frames=frames, marks=marks, places=places, placed=placed, stale_placed=stale_placed, moved=moved,
            drafted=drafted, seen=bible.current_seen(store, chapter, st.draft_sha, st.entities),
            seen_shots={s: listen.read_shots(inside(data, data / s))
                        for s in {g["scene"] for e in st.entities for g in e.get("seen_suggestions") or []}
                        & {m.scene for m in mine}},
        )  # fmt: skip

    def _no_names_why(chapter: str) -> str:
        """Why a chapter has no names.json, from the names page's own view (ADR 0070): most often a speaker who talks
        here is undecided, and the view waits for that decision."""
        try:
            model = names_model(story_scenes(data, store))
        except (SourceError, names.RecordError):
            model = None
        view = model[5].get(chapter) if model else None
        if view is not None and view.waiting:
            shown = model[6] or {}
            who = ", ".join(shown.get(s, s) for s in view.waiting)
            return f"nothing saved: {chapter}'s names wait for a decision on {who}; decide on the Names page (/names)"
        why = f" ({view.why})" if view is not None and view.why != "written" else ""
        return f"nothing saved: {chapter} has no names.json{why}; open the Names page (/names)"

    def _checked(
        folder: Path, new: list[dict], rows: list[dict] | None, order: list[str], draft: bool
    ):
        """Today's blockers before a bible row: the script table (final review I4) and bible.problems."""
        if rows is None:  # the script-run and table-name checks need it, as the room's do
            raise HTTPException(400, pass2rules.NO_SCRIPT)
        names, roles = listen.read_names_and_roles(folder)
        # no names.json while a card links a speaker: one reason, not "speaker must be one of names.json's" per card
        if names is None and any(e.get("speaker") or e.get("also_speakers") for e in new):
            raise HTTPException(400, _no_names_why(folder.name))
        found = bible.problems(new, names, rows,
                               [r["text"] for r in rows if isinstance(r.get("text"), str)],
                               listen.load_config(data), draft=draft,
                               scene_ids=order, roles=roles)  # fmt: skip
        if found:
            raise HTTPException(400, "; ".join(found))

    def _mark(chapter: str, folder: Path, st, body: dict, mine, views, rows, order):
        """ADR 0092 (ruling B1): the reviewer's Keep/Drop answers for one card. A Keep on an unpicked shot or a Drop
        on a picked one changes the pick (today's bible row, through the checks); every answer then writes one marks
        row, unless it repeats the stored answers and changes no pick (then nothing is written and `recorded` is
        empty). What changes is computed from the server's entity, not the page's (two tabs)."""
        answers, id_ = body.get("marks"), body.get("id")
        if not (isinstance(answers, dict) and answers
                and all(isinstance(k, str) and v in bible.ANSWERS for k, v in answers.items())):  # fmt: skip
            raise HTTPException(400, 'marks maps frame keys to "keep" or "drop"')
        e = next((x for x in st.entities if x["id"] == id_), None)
        if e is None:
            raise HTTPException(400, f"no entity {id_}")
        marks = bible.current_marks(store, chapter, st.draft_sha, st.entities)
        frames, _ = _bible_frames(st, mine, views, rows, marks)
        listed = {
            bible.frame_key(f["scene"], f["shot"]): (f["scene"], f["shot"]) for f in frames[id_]
        }
        if bad := sorted(k for k in answers if k not in listed):
            raise HTTPException(400, f"not a frame of {id_}: {', '.join(bad)}")
        picked = {(a["scene"], n) for a in e["appearances"] for n in a["shots"]}
        # any listed tile may be kept, a dropped one too (ruling B4)
        also = frozenset(listed.values())
        new = st.entities
        try:
            for k, answer in answers.items():
                scene, shot = listed[k]
                if answer == "keep" and (scene, shot) not in picked:
                    new = bible.set_shot(new, id_, scene, shot, True, order, also=also)
                elif answer == "drop" and (scene, shot) in picked:
                    new = bible.set_shot(new, id_, scene, shot, False, order)
        except ValueError as err:
            raise HTTPException(400, f"bad mark: {err}") from err
        recorded = []
        changed = new != st.entities
        after = bible.with_answers(marks, id_, answers)
        if (
            not changed and after == marks
        ):  # the stored answers again: nothing to write (and nothing to undo)
            return {"recorded": [],
                    "picked": [[a["scene"], n] for a in e["appearances"] for n in a["shots"]],
                    "marks": marks.get(id_, {}), "warnings": bible.warnings(st.entities, bible.current_seen(store, chapter, st.draft_sha, st.entities))}  # fmt: skip
        if changed:  # a pick changed: today's shot path (ruling B2)
            _checked(folder, new, rows, order, draft=True)
            recorded.append(store.add(chapter, bible.TARGET, "set", new,
                                      based_on=st.draft_sha, producer=st.draft["model"]).id)  # fmt: skip
        recorded.append(store.add(chapter, bible.MARKS, "set", after,
                                  based_on=st.draft_sha, producer=st.draft["model"]).id)  # fmt: skip
        # both rows first: a failed mirror write cannot leave a bible row without its marks row
        if changed and (folder / bible.PLACES).exists():
            bible.mirror_places(folder, chapter, st.draft_sha, store, new)
        ne = next(x for x in new if x["id"] == id_)
        return {"recorded": recorded,
                "picked": [[a["scene"], n] for a in ne["appearances"] for n in a["shots"]],
                "marks": after[id_], "warnings": bible.warnings(new, bible.current_seen(store, chapter, st.draft_sha, new))}  # fmt: skip

    def _save_bible(chapter: str, body: dict):
        scenes, views, _ = state()
        folder = chapter_dirs(data, scenes).get(chapter)
        if folder is None:
            raise HTTPException(404, f"no chapter {chapter}")
        order = scene_orders()[chapter]
        st = bible.bible_state(folder, chapter, store, order)
        if st is None:
            raise HTTPException(404, "no bible.draft.json: run fleet-pass2 bible")
        action = body.get("action")
        if action == "seen":  # ADR 0097: one answer per suggested scene, a correction of its own
            try:
                bible.check_seen(st.entities, body["id"], body["scene"], body["accept"])
            except (KeyError, ValueError, TypeError) as e:
                raise HTTPException(400, f"bad seen: {type(e).__name__}: {e}") from e
            # the answer covers the shots the card suggests now (ADR 0097 amendment); a client's `shots` is ignored
            c = store.add(
                chapter, bible.SEEN, "set",
                bible.seen_value(st.entities, body["id"], body["scene"], body["accept"]),
                based_on=st.draft_sha, producer=st.draft["model"],
            )  # fmt: skip
            return {"recorded": [c.id]}
        speaker = body.get("speaker") or None
        scenes_arg = body.get("scenes")
        strings = [
            body.get(k) for k in ("id", "label", "full", "keep", "drop", "scene") if k in body
        ]
        shot = body.get("shot")
        if (
            not all(isinstance(v, str) for v in strings)
            or ("shot" in body and (isinstance(shot, bool) or not isinstance(shot, int)))
            or ("on" in body and not isinstance(body["on"], bool))
            or not (speaker is None or isinstance(speaker, str))
            or ("scenes" in body
                and not (isinstance(scenes_arg, list) and all(isinstance(s, str) for s in scenes_arg)))
            or any(k in body and (isinstance(body[k], bool) or not isinstance(body[k], int | float))
                   for k in ("x", "y"))
        ):  # fmt: skip
            raise HTTPException(
                400,
                "id, label, full, keep, drop, scene and speaker are strings; shot is an integer; "
                "on is a boolean; scenes is a list of strings; x and y are numbers",
            )
        if (
            action == "place"
        ):  # ADR 0080: a click is a correction of its own, not a change of the entity list
            try:  # M4: the shot must be a candidate of the draft's card, the one the worker crops from
                bible.check_place(
                    st.entities, body["id"], body["scene"], body["shot"], body["x"], body["y"],
                    st.draft.get("entities"),
                )  # fmt: skip
            except (KeyError, ValueError, TypeError) as e:
                raise HTTPException(400, f"bad place: {type(e).__name__}: {e}") from e
            c = store.add(
                chapter, bible.PLACE, "set",
                {k: body[k] for k in ("id", "scene", "shot", "x", "y")},
                based_on=st.draft_sha, producer=st.draft["model"],
            )  # fmt: skip
            bible.mirror_places(folder, chapter, st.draft_sha, store, st.entities)
            return {"recorded": [c.id]}
        mine = sorted((s for s in scenes if s.chapter == chapter), key=lambda s: s.start)
        rows = listen.table_rows(table, {s.event for s in mine})
        if action == "mark":
            return _mark(chapter, folder, st, body, mine, views, rows, order)
        try:
            if action == "edit":
                if st.draft.get("method") == "speaker-first":
                    cur = next(e for e in st.entities if e["id"] == body["id"])["speaker"]
                    if cur is not None and speaker != cur:
                        raise HTTPException(400, "the speaker link is set from the script")
                new = bible.edit(st.entities, body["id"], body["label"], body["full"], speaker)
            elif action == "merge":
                new = bible.merge(st.entities, body["keep"], body["drop"], order)
            elif action == "split":
                new = bible.split(st.entities, body["id"], body["scenes"], order, st.seen_ids)
            elif action == "shot":
                known = {}
                if body["scene"] in order:
                    cut = listen.read_shots(inside(data, data / body["scene"])) or []
                    known = {body["scene"]: {s["shot"] for s in cut}}
                new = bible.set_shot(
                    st.entities, body["id"], body["scene"], body["shot"], body["on"], order, known
                )
            elif action == "confirm":
                new = st.entities
            else:
                raise HTTPException(
                    400, "action must be edit, merge, split, shot, place, mark or confirm"
                )
        except (KeyError, StopIteration, ValueError, TypeError, AttributeError) as e:
            raise HTTPException(400, f"bad {action}: {type(e).__name__}: {e}") from e
        speaker_first = (
            st.draft.get("method") == "speaker-first"
        )  # skips there are blank cards, checked below
        if (
            action == "confirm"
            and st.skipped
            and not speaker_first
            and body.get("ack_skipped") is not True
        ):
            raise HTTPException(
                400,
                f"{len(st.skipped)} scene(s) were not read: tick the acknowledgement to confirm anyway",
            )
        _checked(folder, new, rows, order, draft=action != "confirm")
        marks = (
            bible.current_marks(store, chapter, st.draft_sha, st.entities)
            if action in ("confirm", "split")
            else {}
        )
        if action == "confirm":
            # ADR 0092: every listed frame of every card is answered, hidden ones too
            frames, _ = _bible_frames(st, mine, views, rows, marks)
            if left := bible.to_mark(new, frames, marks):
                raise HTTPException(400, f"{pages.count(len(left), 'character')} still to mark")
            # first: a failed write leaves no confirm row. Unanswered seen suggestions do not block (ADR 0097)
            bible.confirm(folder, st, new, bible.current_seen(store, chapter, st.draft_sha, new),
                          order)  # fmt: skip
        kind = "confirm" if action == "confirm" else "set"
        c = store.add(
            chapter, bible.TARGET, kind, new, based_on=st.draft_sha, producer=st.draft["model"]
        )
        recorded = [c.id]
        if action == "merge":  # ADR 0097: the dropped card's seen answers move to the kept card
            recorded += bible.apply_merged_answers(
                store, chapter, st.draft_sha, st.draft["model"], st.entities, new,
                body["keep"], body["drop"],
            )  # fmt: skip
        moved = body["scenes"] if action == "split" else []
        if action == "split" and any(
            k.rpartition(":")[0] in moved for k in marks.get(body["id"], {})
        ):
            # the moved scenes' answers leave the old card (ruling B3); the new card starts unmarked
            recorded.append(store.add(chapter, bible.MARKS, "set",
                                      bible.without_scenes(marks, body["id"], moved),
                                      based_on=st.draft_sha, producer=st.draft["model"]).id)  # fmt: skip
        if (
            folder / bible.PLACES
        ).exists():  # a card an edit filled is no longer waiting for the worker
            bible.mirror_places(folder, chapter, st.draft_sha, store, new)
        return {
            "recorded": recorded,
            "warnings": bible.warnings(new, bible.current_seen(store, chapter, st.draft_sha, new)),
        }

    @app.post("/api/chapter/{chapter}/bible")
    def save_bible(chapter: str, body: dict):
        # final review M9: the state is read, changed and stored under one lock, so two saves at once (two tabs)
        # cannot both start from the same entity list and lose one change; clicks and their mirror share it
        with PLACES_LOCK:
            return _save_bible(chapter, body)

    @app.get("/scene/{scene}/pass2", response_class=HTMLResponse)
    def pass2_page(scene: str):
        scenes, view, _ = view_of(scene)
        got = load_v2(scene)
        if got is None:
            raise HTTPException(
                404,
                "no pass2.json (pass2-v2) for this scene: the pass 2 runner is not built yet (plan Task 8)",
            )
        doc, sha = got
        texts, _ = pass2review.effective_on(store, scene, pass2review.TEXTS, sha)
        imp, _ = pass2review.effective_on(store, scene, pass2review.IMPORTANCE_T, sha)
        words = pass2review.page_wording(store, scene, doc, sha)
        shots = {s["shot"]: s["start"] for s in listen.read_shots(data / scene) or []}
        return pass2page.render(
            view,
            doc,
            texts.value if texts else None,
            imp.value if imp else None,
            {"entries": pass2review.verdicts_on(store, scene, sha, words)},
            shots,
            listen.load_config(data),
            frozenset(pass2review.sampled(data, scenes, scene)),
            draft=pass2review.draft_entries(store, scene, sha),
            stale_draft=pass2review.draft_is_stale(store, scene, sha),
            base=pass2review.page_base(store, scene, sha),
            wrong_elsewhere=pass2review.wrong_elsewhere(data, scenes, store, scene),
            open_seen=bible.open_in(
                data, store, [s for s in scenes if s.chapter == view.borders.chapter]
            ).get(scene),
        )

    VERDICT_WHY = "a verdict is correct, wrong or unsure, on an entry of this scene"
    IMPORTANCE_WHY = "entries must map entry ids to essential or detail"

    def texts_answer(doc: dict, entries) -> tuple[str, dict]:
        """The texts row (kind, value) as the texts action writes it, checked with pass 2's own rules;
        ValueError naming every problem."""
        if not isinstance(entries, list) or not all(
            isinstance(e, dict) and isinstance(e.get("id"), str) for e in entries
        ):
            raise ValueError("entries must be a list of {id, brief, full} objects")
        answer = {"entries": entries}
        skeleton = [
            {k: v for k, v in e.items() if k not in ("brief", "full")} for e in doc["entries"]
        ]
        for e in skeleton:  # pass 2's skeleton, with importance only where it is fixed
            if e["type"] in pass2rules.PROPOSES:
                e.pop("importance", None)
        found = pass2rules.validate_answer(answer, doc["kind"], skeleton, pass2rules.Checks(**doc["checks"]),
                                           listen.load_config(data))  # fmt: skip
        if found:
            raise ValueError("; ".join(p["message"] for p in found))
        mine = {e["id"]: e for e in entries}

        def unchanged(e: dict) -> bool:
            m = mine[e["id"]]
            same_imp = e["type"] not in pass2rules.PROPOSES or m.get("importance") == e.get(
                "importance"
            )
            return m["brief"] == e["brief"] and m["full"] == e["full"] and same_imp

        return ("confirm" if all(unchanged(e) for e in doc["entries"]) else "set"), answer

    def verdicts_ok(doc: dict, entries) -> bool:
        ids = {e["id"] for e in doc["entries"]}
        return (
            isinstance(entries, dict)
            and set(entries) <= ids
            and all(isinstance(v, str) and v in pass2review.VERDICTS for v in entries.values())
        )

    def review_rows(scene: str, doc: dict, sha: str, body: dict) -> list[dict]:
        """Save review (ADR 0093): the texts row, then the importance and verdict rows when sent, with the
        values the single actions write; every check runs first and HTTPException(400) names every problem,
        nothing written. The verdicts replace the saved map: the page holds every verdict, so a cleared one
        must clear."""
        problems: list[str] = []
        rows: list[dict] = []
        texts, imp, ver = body.get("texts"), body.get("importance"), body.get("verdicts")
        try:
            kind, answer = texts_answer(doc, texts)
            rows.append({"scene": scene, "target": pass2review.TEXTS, "kind": kind, "value": answer,
                         "based_on": sha, "producer": doc["model"]})  # fmt: skip
        except ValueError as e:
            problems.append(str(e))
        if imp is not None:
            if not isinstance(imp, dict) or not all(isinstance(v, str) for v in imp.values()):
                problems.append(IMPORTANCE_WHY)
            else:
                try:
                    value = pass2review.importance_value(doc, imp)
                except ValueError as e:
                    problems.append(str(e))
                else:
                    said = {e.get("id"): e.get("importance") for e in texts if isinstance(e, dict)} if isinstance(
                        texts, list) else {}  # fmt: skip
                    if any(said.get(i) != v for i, v in imp.items()):
                        problems.append("the texts and the importance answers disagree")
                    agree = all(x["model"] == x["confirmed"] for x in value["entries"].values())
                    rows.append({"scene": scene, "target": pass2review.IMPORTANCE_T,
                                 "kind": "confirm" if agree else "set", "value": value, "based_on": sha,
                                 "producer": doc["model"]})  # fmt: skip
        if ver is not None and not verdicts_ok(doc, ver):
            problems.append(VERDICT_WHY)
        if problems:
            raise HTTPException(400, "; ".join(problems))
        words = pass2review.wording(doc, rows[0]["value"])
        said = pass2review.verdict_value(store, scene, sha, doc, words, ver)
        if said is not None:
            rows.append({"scene": scene, "target": pass2review.VERDICT_T, "kind": "set", "value": said,
                         "based_on": sha})  # fmt: skip
        if pass2review.has_draft(store, scene):  # finished: the draft is cleared (ADR 0107)
            empty = {
                "model": doc["model"],
                "prompt_version": doc["prompt_version"],
                "entries": {},
                "finished": True,
            }
            rows.append({"scene": scene, "target": pass2review.DRAFT_T, "kind": "set", "value": empty,
                         "based_on": sha, "producer": doc["model"]})  # fmt: skip
        return rows

    def draft_rows(scene: str, doc: dict, sha: str, body: dict) -> list[dict]:
        """Save on an unfinished review (ADR 0107): the changed texts and importance as a draft, and the verdicts with
        the wording they judged, so only a Wrong reaches past the draft."""
        texts, _ = pass2review.effective_on(store, scene, pass2review.TEXTS, sha)
        imp, _ = pass2review.effective_on(store, scene, pass2review.IMPORTANCE_T, sha)
        confirmed = {i: x["confirmed"] for i, x in imp.value["entries"].items()} if imp else {}
        want, rows = body.get("verdicts"), []
        if want is not None and not verdicts_ok(doc, want):
            raise HTTPException(400, VERDICT_WHY)
        try:
            value = pass2review.draft_value(
                doc, body.get("texts"), texts.value if texts else None, confirmed
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if value["entries"] or pass2review.draft_entries(store, scene, sha):
            rows.append({"scene": scene, "target": pass2review.DRAFT_T, "kind": "set", "value": value,
                         "based_on": sha, "producer": doc["model"]})  # fmt: skip
        words = pass2review.wording(doc, texts.value if texts else None, value["entries"])
        said = pass2review.verdict_value(store, scene, sha, doc, words, want)
        if said is not None:
            rows.append({"scene": scene, "target": pass2review.VERDICT_T, "kind": "set", "value": said,
                         "based_on": sha})  # fmt: skip
        return rows

    @app.post("/api/scene/{scene}/pass2v2")
    def save_pass2v2(scene: str, body: dict):
        scenes, _, _ = view_of(scene)
        got = load_v2(scene)
        if got is None:
            raise HTTPException(404, "no pass2.json (pass2-v2) for this scene")
        doc, sha = got
        action = body.get("action")
        entries = body.get("entries")
        if action in ("review", "draft"):
            base = body.get("base")  # the page sends it always; a script may leave it out
            if base is not None and base != pass2review.page_base(store, scene, sha):
                raise HTTPException(409, "This scene changed after the page was opened.")
            rows = (review_rows if action == "review" else draft_rows)(scene, doc, sha, body)
            recorded = [c.id for c in store.add_many(rows)]
            words = pass2review.page_wording(store, scene, doc, sha)
            return {"recorded": recorded, "base": pass2review.page_base(store, scene, sha),
                    "verdicts": pass2review.verdicts_on(store, scene, sha, words),
                    "wrong_elsewhere": pass2review.wrong_elsewhere(data, scenes, store, scene)}  # fmt: skip
        if action == "texts":
            try:
                kind, answer = texts_answer(doc, entries)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            c = store.add(
                scene, pass2review.TEXTS, kind, answer, based_on=sha, producer=doc["model"]
            )
        elif action == "importance":
            if not isinstance(entries, dict) or not all(
                isinstance(v, str) for v in entries.values()
            ):
                raise HTTPException(400, IMPORTANCE_WHY)
            try:
                value = pass2review.importance_value(doc, entries)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            agree = all(x["model"] == x["confirmed"] for x in value["entries"].values())
            c = store.add(scene, pass2review.IMPORTANCE_T, "confirm" if agree else "set", value, based_on=sha,
                          producer=doc["model"])  # fmt: skip
        elif action == "verdicts":
            if not verdicts_ok(doc, entries):
                raise HTTPException(400, VERDICT_WHY)
            words = pass2review.effective_wording(store, scene, doc, sha)
            merged = {**pass2review.verdicts_on(store, scene, sha, words), **entries}
            c = store.add(scene, pass2review.VERDICT_T, "set", {"model": doc["model"],
                          "prompt_version": doc["prompt_version"], "entries": merged, "judged": words}, based_on=sha)  # fmt: skip
        else:
            raise HTTPException(400, "action must be texts, importance, verdicts, draft or review")
        return {"recorded": [c.id]}

    @app.get("/api/chapter/{chapter}")
    def api_chapter(chapter: str):
        mine, items, run = chapter_of(chapter)
        scenes, views, _ = state()
        ext = leftovers.extent(chapter, scenes, views, store)
        # ADR 0150: a dropped scene's lines go with it, and its time shows as skipped
        gone = {s.scene for s in all_scenes() if s.dropped}
        if run.lines is not None:
            run = dataclasses.replace(run, lines=[x for x in run.lines if x["scene"] not in gone])
        dropped = [
            leftovers.Stretch(d.scene, d.chapter, d.start, d.end, "skip", d.correction)
            for d in drops(store).values()
            if d.chapter == chapter and d.scene not in views
        ]
        # the script table's text per line (ADR 0093), as the listening room reads it; None without --table
        rows = listen.table_rows(table, {x["event"] for x in run.lines or []})
        texts = {
            (r["scene"], r["order"]): r["text"]
            for r in rows or []
            if isinstance(r.get("text"), str)
        }
        gaps = leftovers.find(chapter, scenes, views, store)
        offered = missed_in(chapter, scenes, views, gaps)
        return chapter_payload(
            chapter,
            mine,
            items,
            run,
            choices.marks(store, chapter),
            leftovers=gaps,
            heard={address: [s.name for s in x] for address, x in offered.items()},
            skipped=[
                s for s in leftovers.stretches(store) if s.chapter == chapter and s.as_ == "skip"
            ]
            + dropped,
            extent_end=ext[1] if ext else 0.0,
            texts=texts,
        )

    @app.post("/api/chapter/{chapter}/choices")
    def save_choices(chapter: str, body: dict):
        scene, keys, none = body.get("scene"), body.get("keys", []), body.get("none", False)
        if (
            not isinstance(scene, str)
            or not (isinstance(keys, list) and all(isinstance(k, str) for k in keys))
            or not isinstance(none, bool)
        ):
            raise HTTPException(400, "scene is a string, keys a list of strings, none a boolean")
        _, views, _ = state()
        v = views.get(scene)
        if v is None or v.borders.chapter != chapter:
            raise HTTPException(404, "no such scene in this chapter")
        try:
            c = choices.set_mark(store, chapter, v.borders.scene, v.borders.event, keys, none)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"recorded": [c.id]}

    @app.get("/api/chapter/{chapter}/line/{event}/{order}")
    def api_line(chapter: str, event: str, order: int):
        _, _, run = chapter_of(chapter)
        out = line_detail(run, event, order, table)
        if out is None:
            raise HTTPException(404, f"no line {event}:{order} in {chapter}/lines.json")
        return out

    def room(scene: str, dropped_ok: bool = False) -> listen.Context:
        scenes, view, _ = view_of(scene, dropped_ok)
        folder = chapter_dirs(data, scenes)[view.borders.chapter]
        try:
            # dropped scenes too (ADR 0150): a name shown in one is still known after it
            return listen.context(data, all_scenes(), view, folder, table)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e

    def refuse_extra(body: dict, allowed: set[str]) -> None:
        extra = sorted(set(body) - allowed)
        if extra:
            raise HTTPException(400, f"unknown keys: {', '.join(extra)}")

    def wrong_schema(doc: dict, body: dict) -> None:
        """A v2 document takes {entries}; a v1 one takes {summary, lines}: never a mix (400, naming the way out)."""
        if listen.is_v2(doc):
            if "summary" in body or "lines" in body or "entries" not in body:
                raise HTTPException(
                    400,
                    "this document is pass2-v2: save {entries: [{id, brief, full}]}, not summary and lines",
                )
        elif "entries" in body:
            raise HTTPException(
                400,
                f"this document is a v1 draft, which takes summary and lines: {listen.MIGRATE_HINT}",
            )

    def texts_from(body: dict) -> dict:
        return {"summary": body.get("summary"), "lines": body.get("lines")}

    @app.get("/api/scene/{scene}/listen")
    def api_listen(scene: str):
        ctx = room(scene, dropped_ok=True)
        body = listen.payload(ctx, data, store, list(listen.cue_files(cues)))
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @app.post("/api/scene/{scene}/pass2")
    def save_pass2(scene: str, body: dict):
        ctx = room(scene)
        refuse_extra(body, {"action", "summary", "lines", "entries", "reason"})
        if body.get("action") != "save":
            raise HTTPException(400, "action must be save")
        reason = body.get("reason")
        if reason is not None and not isinstance(reason, str):
            raise HTTPException(400, "reason is text")
        try:
            got = listen.load_machine(ctx.scene_dir)
        except SourceError as e:
            raise HTTPException(409, str(e)) from e
        if got is None:
            raise HTTPException(404, "no pass2.json for this scene: pass 2 has not run")
        machine, machine_sha = got
        wrong_schema(machine, body)
        if listen.is_v2(machine):
            entries = body.get("entries")
            errors = listen.check_v2(
                ctx, machine, entries, listen.load_config(data), allow_empty=False
            )
            if errors:
                raise HTTPException(400, "; ".join(errors))
            c = store.add(
                scene,
                listen.TARGET,
                "confirm" if listen.same_entries(machine, entries) else "set",
                {"entries": entries},
                based_on=machine_sha,
                producer=machine.get("model"),
                reason=reason,
            )
            return {"recorded": [c.id]}
        texts = texts_from(body)
        errors = listen.check(ctx, machine, texts, listen.load_config(data), allow_empty=False)
        if errors:
            raise HTTPException(400, "; ".join(errors))
        kind = "confirm" if listen.same_texts(texts, listen.texts_of(machine)) else "set"
        c = store.add(
            scene,
            listen.TARGET,
            kind,
            texts,
            based_on=machine_sha,  # the SHA-256 of pass2.json's bytes, as pass 2's plan expects
            producer=machine.get("model"),
            reason=reason,
        )
        return {"recorded": [c.id]}

    @app.post("/api/speech-rate")
    def speech_rate(body: dict):
        try:
            return listen.write_rate(data, body)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/speech-rate/undo")
    def speech_rate_undo():
        try:
            return {"rate": listen.undo_rate(data)}
        except (listen.RateChanged, SourceError) as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/pass2-config")
    def pass2_config(body: dict):
        if set(body) != set(pass2rules.TUNABLE):
            raise HTTPException(400, "send {snap_t}: T, the only value the room may set")
        try:
            return listen.save_t(data, body["snap_t"])
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/media/cue/{name}")
    def cue(name: str):
        # looked up in the allow-list, never joined onto a path
        path = listen.cue_files(cues).get(name)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type=listen.CUE_TYPES[path.suffix])

    # ---- runs (ADR 0069): the page talks to fleet-review only; answers carry states and counts, never the token,
    # a signed URL, the broker's address or a raw output line (ruling C6; runner.scrubber replaces the token and
    # the broker's URL and host in the one failure line a message may carry) ----
    def run_scene(scene: str) -> tuple[Runner, SceneView]:
        """The runner and the scene's view: 404 without a runner, for an id that is not a plain scene id (ADR
        0039, checked before any other use) or a scene that is not loaded."""
        if runner is None:
            raise HTTPException(404, "this app runs no jobs")
        if not plain_id(scene):
            raise HTTPException(404, "no scene with that id")
        return runner, view_of(scene)[1]

    def job_type(r: Runner, body: dict) -> str:
        name = body.get("type")
        if not isinstance(name, str) or name not in r.types:
            raise HTTPException(400, "unknown job type")
        return name

    def runs_payload(r: Runner, scene: str) -> dict:
        snaps = [r.snapshot(scene, name) for name in r.types]
        return {
            "scene": scene,
            "runs": snaps,
            "status": pages.run_status(snaps),
            "html": pages.run_panels(snaps),
        }

    @app.get("/api/run/{scene}")
    def api_run(scene: str):
        r, _ = run_scene(scene)
        return runs_payload(r, scene)

    @app.post("/api/run/{scene}")
    def start_run(scene: str, body: dict):
        r, view = run_scene(scene)
        if not runnable(view):
            raise HTTPException(409, "confirm the scene's borders first")
        name = job_type(r, body)
        try:
            with start_lock:
                if why := steps.going():
                    raise AlreadyRunning(why)
                r.start(scene, view.borders.chapter, name)
        except AlreadyRunning as e:
            raise HTTPException(409, str(e)) from e
        except (ConfigError, ValueError) as e:
            raise HTTPException(400, str(e)) from e
        return runs_payload(r, scene)

    @app.post("/api/run/{scene}/requeue")
    def requeue_run_job(scene: str, body: dict):
        r, _ = run_scene(scene)
        name, job_id = job_type(r, body), body.get("job_id")
        if not isinstance(job_id, str):
            raise HTTPException(400, "requeue needs a job id")
        try:  # the runner refuses any id that is not a dead job of this scene's last run of this type
            r.requeue(scene, name, job_id)
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except ConfigError as e:  # local config, as on Run (the brief: 400 for a bad runner.json)
            raise HTTPException(400, str(e)) from e
        except (TokenError, RequeueFailed) as e:
            raise HTTPException(502, str(e)) from e
        return runs_payload(r, scene)

    @app.get("/api/chapter/{chapter}/runs")
    def api_chapter_runs(chapter: str):
        """A dot per scene and job type: none, running, done or failed (ADR 0069). States only."""
        mine, _, _ = chapter_of(chapter)
        if runner is None:
            return {"types": [], "scenes": {}}
        return {
            "types": [{"name": t.name, "label": t.label} for t in runner.types.values()],
            "scenes": {
                v.borders.scene: {
                    n: runner.snapshot(v.borders.scene, n)["state"] for n in runner.types
                }
                for v in mine
                if plain_id(v.borders.scene)
            },
        }

    # ---- the chapter pipeline (ADR 0110): video to export, one step at a time. A request names a chapter, a step or
    # a video from a list built here; never a command or a path ----
    start_lock = threading.Lock()  # a scene's run and a chapter's step never start at once

    def grown(scene: str) -> bool:
        views = scene_views(load_scenes(data, store), store)
        return runner is not None and described_before_join(scene, views[scene], PASS1)

    def preview_video(chapter: str, step: str) -> None:
        """Find scenes gives a new chapter its first borders: build the preview the border pages play."""
        if step == "scenes":
            shas = {s.source_sha256 for s in all_scenes() if s.chapter == chapter}
            jobs = [j for j in proxy_jobs(data, store) if j[1] in shas]
            media.build_proxies_in_background(jobs)

    def names_stale(chapter: str) -> bool:
        """names.json is not what the names log says (names.on_disk): Pass 2 would write from the old one."""
        try:
            model = names_model(story_scenes(data, store))
        except (SourceError, names.RecordError):
            return False  # unknown: the names page says why
        view = model[5].get(chapter) if model else None
        return view is not None and not view.on_disk

    steps = None
    if runner:
        steps = pipeline.for_app(
            data, table, store, runner, grown, preview_video, stale_names=names_stale
        )
    lengths: dict[tuple[str, int, int], float | None] = {}  # (name, bytes, mtime) -> seconds

    def video_seconds(path: Path) -> float | None:
        st = path.stat()
        key = (path.name, st.st_size, st.st_mtime_ns)
        if key not in lengths:
            lengths[key] = pipeline_state.ffprobe_seconds(path)
        return lengths[key]

    def chapter_steps(chapter: str, new: bool = False) -> pipeline.ChapterRunner:
        """`new`: a chapter with no video yet may be read; only POST /api/chapters makes one."""
        if steps is None:
            raise HTTPException(404, "this app runs no jobs")
        if chapter not in pipeline_state.chapters(data) and not (
            new and pipeline_state.NEW.fullmatch(chapter)
        ):
            raise HTTPException(404, "no chapter with that id")
        return steps

    @app.get("/chapter/{chapter}/pipeline", response_class=HTMLResponse)
    def pipeline_page(chapter: str):
        chapter_steps(chapter, new=True)
        placed = any(s.chapter == chapter for s in all_scenes())
        return pages.pipeline_page(chapter, placed)

    @app.get("/api/chapter/{chapter}/shots")
    def api_chapter_shots(chapter: str):
        chapter_steps(chapter)
        return {"scenes": pipeline_state.shots(data, chapter, store)}

    @app.get("/api/videos")
    def api_videos():
        if steps is None:
            raise HTTPException(404, "this app runs no jobs")
        return {"videos": pipeline_state.videos(data, video_seconds)}

    @app.post("/api/chapters", status_code=201)
    def api_add_chapter(body: dict):
        if steps is None:
            raise HTTPException(404, "this app runs no jobs")
        chapter, video = body.get("chapter"), body.get("video")
        if not isinstance(chapter, str) or not isinstance(video, str):
            raise HTTPException(400, "a chapter needs an id and a video")
        try:
            pipeline_state.add_chapter(data, chapter, video)
        except pipeline_state.ChapterExists as e:
            raise HTTPException(409, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return steps.snapshot(chapter)

    @app.get("/api/chapter/{chapter}/pipeline")
    def api_pipeline(chapter: str):
        return chapter_steps(chapter, new=True).snapshot(chapter)

    @app.post("/api/chapter/{chapter}/steps/{step}/start")
    def api_start_step(chapter: str, step: str):
        r = chapter_steps(chapter)
        try:
            with start_lock:
                r.start(chapter, step)
        except KeyError as e:
            raise HTTPException(404, "no step with that name to start") from e
        except (AlreadyRunning, pipeline.NotReady) as e:
            raise HTTPException(409, str(e)) from e
        except ConfigError as e:
            raise HTTPException(400, str(e)) from e
        return r.snapshot(chapter)

    @app.post("/api/chapter/{chapter}/steps/{step}/stop")
    def api_stop_step(chapter: str, step: str):
        r = chapter_steps(chapter)
        try:
            r.stop(chapter, step)
        except LookupError as e:
            raise HTTPException(409, str(e)) from e
        return r.snapshot(chapter)

    # ---- the scene editor (ADR 0100, 0136): movie and in-engine scenes ----
    def editor_room(scene: str) -> listen.Context:
        ctx = room(scene)
        if not pass2rules.has_editor(ctx.view.borders.kind):
            raise HTTPException(404, editor.NO_EDITOR)
        return ctx

    def editor_rates() -> tuple[dict, float]:
        cfg = listen.load_config(data)
        return cfg, pass2rules.speech_cps(listen.read_rate(data), cfg)

    @app.get("/api/scene/{scene}/edit")
    def api_edit(scene: str):
        ctx = editor_room(scene)
        cfg, cps = editor_rates()
        try:
            scenes, view, _ = view_of(scene)
            folder = chapter_dirs(data, scenes)[view.borders.chapter]
            body = editor.payload(ctx, cfg, cps, store) | {
                "context": editcontext.context_of(ctx, folder, store)
            }
        except editor.EditError as e:
            raise HTTPException(e.status, str(e)) from e
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @app.post("/api/scene/{scene}/edit")
    def post_edit(scene: str, body: dict):
        ctx = editor_room(scene)
        cfg, cps = editor_rates()
        try:
            out = editor.act(ctx, cfg, cps, body, store)
        except editor.EditError as e:
            raise HTTPException(e.status, str(e)) from e
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    return app
