"""Drop repeated strings from a list, keeping the first (strip + casefold). A copy of the worker's
fleet_worker/dedupe.py for strings: the two packages do not depend on each other (ADR 0135)."""

from collections.abc import Iterable


def dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out = []
    for item in items:
        key = item.strip().casefold()
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out
