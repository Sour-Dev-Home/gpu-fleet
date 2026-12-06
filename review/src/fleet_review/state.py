"""What the maintainer sees: machine values with corrections applied, neighbours re-derived, and the queue
(spec section 3).

Pass 1: each border is its non-stale correction, else the machine value. Pass 2: an uncorrected border yields to
its neighbour's pass-1 border (B starts no earlier than A ends), shown as "proposed". A corrected border is never
moved; if it now overlaps a neighbour, the scene is a conflict. Stale = the correction's based_on is not the
machine output's current hash: shown, queued, never applied.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .sources import CardDraft, SceneBorders
from .store import Correction, Store

EPS = 0.0005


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
    for i, s in enumerate(scenes):
        prev = scenes[i - 1] if i > 0 and scenes[i - 1].chapter == s.chapter else None
        nxt = scenes[i + 1] if i + 1 < len(scenes) and scenes[i + 1].chapter == s.chapter else None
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
    panel: str  # borders | card
    rank: int  # 1 conflict, 2 neighbour, 3 stale, 4 low confidence, 5 not reviewed, 6 job not run (ADR 0069)
    reason: str
    url: str | None = None  # a page that is not a scene panel (the chapter's bible)


def _moved(c: Correction, views: dict[str, SceneView]) -> str:
    view = views.get(c.scene)
    if view is None or c.kind == "revert" or not c.target.startswith("border."):
        return f"{c.target} {c.kind}"
    machine = view.borders.start if c.target == "border.start" else view.borders.end
    delta = float(c.value) - machine
    return f"{c.target} confirmed" if abs(delta) < EPS else f"{c.target} moved {delta:+.1f} s"


def confirmed(v: SceneView) -> bool:
    """Borders reviewed, not stale, no conflict: done for the queue, and the scenes a job may run on (ADR 0069)."""
    return v.reviewed and not v.stale and not v.conflict


def build_queue(
    scenes: list[SceneBorders],
    store: Store,
    drafts: dict[str, CardDraft],
    more: Iterable[QueueItem] = (),
    not_run: Callable[[str], list[tuple[str, str]]] | None = None,
) -> list[QueueItem]:
    """`not_run(scene)` gives (panel, reason) per job type not run yet on a confirmed scene (rank 6, after every
    review reason); None (the demo, chapter-only callers) adds none."""
    views = scene_views(scenes, store)
    # the newest border row (a revert of one included): a names, bible or pass 2 save moves no border, so it must
    # neither hide "neighbour changed" nor invent it (final review M1)
    last = store.latest(target_prefix="border.")
    near: set[str] = set()
    if last is not None and last.scene in views:
        near = {n for n in (views[last.scene].prev, views[last.scene].next) if n}
    order = {s.scene: i for i, s in enumerate(scenes)}
    items: list[QueueItem] = []
    for name, v in views.items():
        if v.conflict:
            items.append(QueueItem(name, "borders", 1, f"conflict: {v.conflict}"))
        elif confirmed(v):
            if not_run is not None:
                items += [QueueItem(name, panel, 6, reason) for panel, reason in not_run(name)]
        elif name in near:
            items.append(
                QueueItem(
                    name, "borders", 2, f"neighbour changed: {last.scene} {_moved(last, views)}"
                )
            )
        elif v.stale:
            items.append(
                QueueItem(
                    name, "borders", 3, "stale: the machine borders changed since your correction"
                )
            )
        elif v.borders.confidence != "high":
            why = "; ".join(v.borders.reasons) or v.borders.confidence
            items.append(QueueItem(name, "borders", 4, f"low confidence: {why}"))
        else:
            items.append(QueueItem(name, "borders", 5, "not reviewed"))
        d = drafts.get(name)
        if d is not None:
            cs = card_state(v, d, store)
            if cs.blocked or cs.reviewed:
                continue
            if cs.stale:
                items.append(
                    QueueItem(
                        name, "card", 3, "stale: the card draft changed since your correction"
                    )
                )
            else:
                items.append(QueueItem(name, "card", 5, "card not reviewed"))
    items += more
    return sorted(items, key=lambda i: (i.rank, order[i.scene], i.panel != "borders"))
