"""Repeated list items: spotting a model's repetition loop and tidying old results (ADR 0135).

Items are compared after strip + casefold. A string is its own key; an object (a pass 1 `people`
entry) is keyed by its normalised values. review/src/fleet_review/dedupe.py has a strings-only copy:
the two packages do not depend on each other.
"""

from collections import Counter
from collections.abc import Iterable
from typing import Any

MAX_REPEATS = 2  # an item may appear this many times; one more is a loop


def _norm(x: Any) -> Any:
    return x.strip().casefold() if isinstance(x, str) else x


def _key(item: Any) -> Any:
    if isinstance(item, dict):
        return tuple(sorted((str(k), repr(_norm(v))) for k, v in item.items()))
    return repr(_norm(item))


def dedupe(items: Iterable[Any]) -> list[Any]:
    """`items` without repeats; the first occurrence of each is kept, in order."""
    seen: set[Any] = set()
    out = []
    for item in items:
        k = _key(item)
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out


def repeats(items: Iterable[Any]) -> bool:
    """True when any one item appears more than MAX_REPEATS times."""
    return any(n > MAX_REPEATS for n in Counter(_key(i) for i in items).values())
