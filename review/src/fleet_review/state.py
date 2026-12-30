"""What the maintainer sees: machine values with corrections applied, neighbours re-derived, and the queue
(spec section 3).

Pass 1: each border is its non-stale correction, else the machine value. Pass 2: an uncorrected border yields to
its neighbour's pass-1 border (B starts no earlier than A ends), shown as "proposed". A corrected border is never
moved; if it now overlaps a neighbour, the scene is a conflict. Stale = the correction's based_on is not the
machine output's current hash: shown, queued, never applied.
"""

import dataclasses
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from .sources import CardDraft, SceneBorders
from .store import Correction, Store

EPS = 0.0005
PLACED = "moved to its speech"  # the reason on a move's two border confirmations (ADR 0153)


@dataclass(frozen=True)
class Border:
    value: float
    origin: str  # machine | proposed | corrected
    correction: Correction | None
    stale: bool


@dataclass(frozen=True)
class SceneView:
    borders: SceneBorders
    start: Border
    end: Border
    reviewed: bool
    stale: bool
    conflict: str | None
    prev: str | None
    next: str | None


def _pass1(s: SceneBorders, store: Store, target: str) -> Border:
    machine = s.start if target == "start" else s.end
    c = store.effective(s.scene, f"border.{target}")
    if c is None:
        return Border(machine, "machine", None, False)
    if c.based_on is not None and c.based_on != s.sha256:
        return Border(machine, "machine", c, True)
    return Border(float(c.value), "corrected", c, False)


def scene_views(scenes: list[SceneBorders], store: Store) -> dict[str, SceneView]:
    first = {s.scene: (_pass1(s, store, "start"), _pass1(s, store, "end")) for s in scenes}
    views: dict[str, SceneView] = {}
    # neighbours by where the scenes start now, not by the machine's starts: a leftover scene (ADR 0090) fills the
    # time a neighbour's moved border left, which can be after that neighbour's machine start (Task 10's walk)
    rank: dict[str, int] = {}
    for s in scenes:
        rank.setdefault(s.chapter, len(rank))
    order = sorted(
        range(len(scenes)),
        key=lambda i: (rank[scenes[i].chapter], first[scenes[i].scene][0].value, i),
    )
    near = [scenes[k] for k in order]
    # the views come out in this story order, so build_queue sorts a stage by it too (fix wave 10)
    for i, s in enumerate(near):
        prev = near[i - 1] if i > 0 and near[i - 1].chapter == s.chapter else None
        nxt = near[i + 1] if i + 1 < len(near) and near[i + 1].chapter == s.chapter else None
        start, end = first[s.scene]
        conflicts = []
        # A conflict needs two corrected borders that overlap; only the older correction is flagged (the newer
        # one is the fix that contradicted it). A machine border that overlaps yields as "proposed".
        if prev is not None:
            prev_b = first[prev.scene][1]
            prev_end = prev_b.value
            if prev_end > start.value + EPS:
                if (
                    start.origin == "corrected"
                    and prev_b.origin == "corrected"
                    and start.correction.id < prev_b.correction.id
                ):
                    conflicts.append(
                        f"{prev.scene} now ends at {prev_end:.3f} s, after this start {start.value:.3f} s"
                    )
                elif start.origin == "machine":
                    start = Border(prev_end, "proposed", start.correction, start.stale)
        if nxt is not None:
            next_b = first[nxt.scene][0]
            next_start = next_b.value
            if next_start < end.value - EPS:
                if (
                    end.origin == "corrected"
                    and next_b.origin == "corrected"
                    and end.correction.id < next_b.correction.id
                ):
                    conflicts.append(
                        f"{nxt.scene} now starts at {next_start:.3f} s, before this end {end.value:.3f} s"
                    )
                elif end.origin == "machine":
                    end = Border(next_start, "proposed", end.correction, end.stale)
        stale = start.stale or end.stale
        views[s.scene] = SceneView(
            borders=s,
            start=start,
            end=end,
            reviewed=start.origin == "corrected" and end.origin == "corrected",
            stale=stale,
            conflict="; ".join(conflicts) or None,
            prev=prev.scene if prev else None,
            next=nxt.scene if nxt else None,
        )
    return views


@dataclass(frozen=True)
class CardState:
    draft: CardDraft
    card: dict
    correction: Correction | None
    stale: bool
    reviewed: bool
    blocked: bool


def card_state(view: SceneView, draft: CardDraft, store: Store) -> CardState:
    c = store.effective(view.borders.scene, "card")
    stale = c is not None and c.based_on is not None and c.based_on != draft.sha256
    applied = c is not None and not stale
    return CardState(
        draft=draft,
        card=c.value if applied else draft.card,
        correction=c,
        stale=stale,
        reviewed=applied,
        blocked=not view.reviewed or view.stale,
    )


@dataclass(frozen=True)
class QueueItem:
    scene: str
    panel: str  # borders | leftover | run-<type> | card | names | bible | pass2
    stage: int  # 0 file problem (a note, not a card), then STAGES (ADR 0092)
    reason: str  # one plain sentence
    url: str | None = None  # a page that is not a scene panel (the chapter's bible, a leftover)
    kind: str = ""  # the chapter page's state word (R2): conflict, neighbour, new, not-run, ...
    skipped: bool = False
    editable: bool = False  # a movie scene's pass 2 card: it offers "Edit by hand" (ADR 0100)

    @property
    def key(self) -> tuple[str, str, str]:
        """The item's identity for a skip: stable while the item stays in the queue."""
        return (self.panel, self.scene, self.url or "")


# the queue's stages in dependency order (ADR 0092): a border fix can make or remove a leftover, a leftover choice
# changes what pass 1 describes, and Check reviews what ran
STAGES = {1: "Disagree", 2: "Borders", 3: "Leftovers", 4: "Describe", 5: "Check"}
# inside a stage and a scene; run-<type> panels sort as 2. Check order: names feed the bible, the bible feeds pass 2
PANEL_ORDER = {"borders": 0, "leftover": 1, "card": 3, "names": 4, "bible": 5, "pass2": 6}


def _side(target: str) -> str:
    return "start" if target == "border.start" else "end"


def _neighbour_reason(c: Correction, view: SceneView, name: str) -> str:
    """Why `name` should follow `c`, the newest border row, on its neighbour `view`. The touching neighbour (the
    next scene when an end moved, the previous one when a start moved) follows with its own border; the far one is
    asked to check it still meets the neighbour (both are flagged, leftover spec "Adding to a neighbour")."""
    s, side = c.scene, _side(c.target)
    touching = view.next == name if side == "end" else view.prev == name
    this = "start" if view.next == name else "end"
    tail = (
        f", so this {this} may need to follow."
        if touching
        else f"; check that this scene still meets {s}."
    )
    if c.kind == "revert":
        return f"You undid a change to {s}'s {side}{tail}"
    machine = view.borders.start if side == "start" else view.borders.end
    delta = float(c.value) - machine
    if c.kind == "confirm" or abs(delta) < EPS:
        return f"You confirmed {s}'s {side}{tail}"
    return f"You moved {s}'s {side} by {delta:+.1f} s{tail}"


def _conflict_reason(v: SceneView, views: dict[str, SceneView]) -> str:
    """The plain sentence for a conflict, from the views (the same test as scene_views; SceneView.conflict keeps its
    own wording for the scene page's note)."""
    out = []
    p = views.get(v.prev) if v.prev else None
    if p is not None and p.end.value > v.start.value + EPS and _older(v.start, p.end):
        out.append(
            f"Two saves disagree: {v.prev} now ends at {_clock(p.end.value)}, "
            f"after this scene starts at {_clock(v.start.value)}."
        )
    n = views.get(v.next) if v.next else None
    if n is not None and n.start.value < v.end.value - EPS and _older(v.end, n.start):
        out.append(
            f"Two saves disagree: {v.next} now starts at {_clock(n.start.value)}, "
            f"before this scene ends at {_clock(v.end.value)}."
        )
    return " ".join(out) or f"Two saves disagree: {v.conflict}."


def _older(mine: Border, theirs: Border) -> bool:
    return (
        mine.origin == "corrected"
        and theirs.origin == "corrected"
        and mine.correction.id < theirs.correction.id
    )


def _clock(t: float) -> str:
    from .leftovers import clock  # leftovers imports this module

    return clock(t)


def confirmed(v: SceneView) -> bool:
    """Borders reviewed, not stale, no conflict: done for the queue, and the scenes a job may run on (ADR 0069)."""
    return v.reviewed and not v.stale and not v.conflict


def leftover_item(lo, first_scene: str) -> QueueItem:
    """A leftover's queue item (ADR 0090): placed after the scene before it, or the chapter's first scene."""
    from .leftovers import secs  # leftovers imports this module

    if lo.before:
        reason = f"{secs(lo.seconds)} s after {lo.before} are in no scene."
    elif lo.after:
        reason = f"{secs(lo.seconds)} s before {lo.after} are in no scene."
    else:
        reason = f"{secs(lo.seconds)} s are in no scene."
    return QueueItem(lo.before or first_scene, "leftover", 3, reason, url=lo.url, kind="leftover")


def _border_item(name: str, v: SceneView, views, last: Correction | None, near) -> QueueItem:
    if v.conflict:
        return QueueItem(name, "borders", 1, _conflict_reason(v, views), kind="conflict")
    if name in near:
        reason = _neighbour_reason(last, views[last.scene], name)
        return QueueItem(name, "borders", 2, reason, kind="neighbour")
    if v.stale:
        reason = (
            "The video changed since this leftover was confirmed."
            if v.borders.kind == "leftover"
            else "The machine borders changed after you confirmed them; check them again."
        )
        return QueueItem(name, "borders", 2, reason, kind="stale")
    if v.borders.confidence != "high":
        why = "; ".join(v.borders.reasons) or v.borders.confidence
        return QueueItem(name, "borders", 2, f"The machine is unsure here: {why}.", kind="low")
    return QueueItem(name, "borders", 2, "Nobody has checked these borders yet.", kind="new")


def _last_border_save(store: Store) -> Correction | None:
    """The newest border row, leaving out those a move wrote and their reverts (ADR 0153): a scene put somewhere else
    asks nothing of the neighbours it left, and Undo must give the queue back as it was."""
    newest = store.latest(target_prefix="border.")
    if newest is None or not _of_a_move(newest, store):
        return newest
    for c in reversed(store.history()):
        if c.target.startswith("border.") and not _of_a_move(c, store):
            return c
    return None


def _of_a_move(c: Correction, store: Store) -> bool:
    return (store.get(c.supersedes) if c.kind == "revert" else c).reason == PLACED


def build_queue(
    scenes: list[SceneBorders],
    store: Store,
    drafts: dict[str, CardDraft],
    more: Iterable[QueueItem] = (),
    not_run: Callable[[str], list[tuple[str, str]]] | None = None,
    leftover_items: Iterable[QueueItem] = (),
    skips: Mapping[tuple, int] = MappingProxyType({}),
) -> list[QueueItem]:
    """`not_run(scene)` gives (panel, sentence) per job type to run on a confirmed scene (stage 4); None (the demo,
    chapter-only callers) adds none. `skips` maps an item's key to the stage it was skipped in, oldest skip first: a
    skipped item goes to the end of its stage until it leaves the queue or changes stage (ADR 0092)."""
    views = scene_views(scenes, store)
    # the newest border row (a revert of one included): a names, bible or pass 2 save moves no border, so it must
    # neither hide "neighbour changed" nor invent it (final review M1)
    last = _last_border_save(store)
    near: set[str] = set()
    if last is not None and last.scene in views:
        near = {n for n in (views[last.scene].prev, views[last.scene].next) if n}
    order = {name: i for i, name in enumerate(views)}  # story order: chapters, then current starts
    items: list[QueueItem] = []
    for name, v in views.items():
        if confirmed(v):
            if not_run is not None:
                items += [
                    QueueItem(name, panel, 4, reason, kind="not-run")
                    for panel, reason in not_run(name)
                ]
        else:
            items.append(_border_item(name, v, views, last, near))
        d = drafts.get(name)
        if d is not None:
            cs = card_state(v, d, store)
            if cs.blocked or cs.reviewed:
                continue
            reason = (
                "The card draft changed after you reviewed it."
                if cs.stale
                else "The scene card draft is waiting for you."
            )
            items.append(QueueItem(name, "card", 5, reason, kind="card"))
    items += leftover_items
    items += more
    skip_pos = {k: i for i, k in enumerate(skips)}

    def is_skipped(i: QueueItem) -> bool:
        return i.key in skips and skips[i.key] == i.stage

    items = [dataclasses.replace(i, skipped=is_skipped(i)) for i in items]
    return sorted(
        items,
        key=lambda i: (
            i.stage,
            skip_pos[i.key] + 1 if i.skipped else 0,
            order.get(i.scene, len(order)),
            PANEL_ORDER.get(i.panel, 2),
        ),
    )


@dataclass(frozen=True)
class Progress:
    done: int
    total: int
    stage_done: dict[int, int]
    stage_open: dict[int, int]


def progress(
    items: list[QueueItem],
    chapter_of: Mapping[str, str],
    chapter: str,
    stage_done: Mapping[int, int],
) -> Progress:
    """One chapter's progress, derived, never stored (ADR 0092): open = its deck items (file problems excluded),
    done = the finished units the app counts per stage, total = done + open."""
    done_by = {s: int(stage_done.get(s, 0)) for s in STAGES}
    open_by = dict.fromkeys(STAGES, 0)
    for i in items:
        if i.stage in open_by and chapter_of.get(i.scene) == chapter:
            open_by[i.stage] += 1
    done = sum(done_by.values())
    return Progress(done, done + sum(open_by.values()), done_by, open_by)
