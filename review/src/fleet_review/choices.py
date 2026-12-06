"""Choice marks (spec 2026-12-04 open question 1): until the table exporter writes a `choice` field, the maintainer
marks, per scene, the lines that lead to a choice, or that the scene has none. Stored as corrections (scene: the
chapter id, target "choices", value: every scene's mark); fleet-review export writes <chapter>/choices.json, which
pass 2's bundle reads. A key is the room's typed `event:order`; it may name an unvoiced (unplaced) table line, which
has no dot on the chapter view."""

from pathlib import Path

from .listen import write_json_atomic
from .store import Correction, Store

TARGET = "choices"


def _sound(mark: object) -> bool:
    return (
        isinstance(mark, dict)
        and isinstance(mark.get("none"), bool)
        and isinstance(mark.get("keys"), list)
        and all(isinstance(k, str) for k in mark["keys"])
    )


def marks(store: Store, chapter: str) -> dict[str, dict]:
    """Every scene's mark; a stored value that is not the expected shape is skipped, never a crash."""
    c = store.effective(chapter, TARGET)
    if c is None or not isinstance(c.value, dict):
        return {}
    return {s: m for s, m in c.value.items() if isinstance(s, str) and _sound(m)}


def set_mark(
    store: Store, chapter: str, scene: str, event: str, keys: list[str], none: bool
) -> Correction:
    if none and keys:
        raise ValueError("mark the scene's choice lines, or that it has none, not both")
    for k in keys:
        head, _, order = k.partition(":")
        if head != event or not order.isascii() or not order.isdigit():
            raise ValueError(f"a choice line is a key of this scene's event ({event}:<order>)")
    value = marks(store, chapter)
    if keys or none:
        value[scene] = {"keys": sorted(set(keys)), "none": none}
    else:  # nothing and not "none": the scene is unmarked again (choice-unknown)
        value.pop(scene, None)
    return store.add(chapter, TARGET, "set", value)


def write_choices(folder: Path, chapter: str, m: dict[str, dict]) -> Path | None:
    path = folder / "choices.json"
    if not m:
        path.unlink(missing_ok=True)  # every mark cleared: no stale file for pass 2
        return None
    write_json_atomic(path, {"chapter": chapter, "scenes": m})
    return path
