"""Place the chapter's lines on the transcript: one dynamic-programming pass that keeps story order (spec: align)."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from .table import Line
from .transcribe import Segment

FLOOR = 0.4  # below this a pairing is no match
GOOD = 0.6  # a line counts as aligned at or above this
MAX_SPAN = 3  # a line may span up to 3 transcript segments


@dataclass(frozen=True)
class Match:
    line: Line
    start: float
    end: float
    score: float


def norm(text: str) -> str:
    text = re.sub(r"[^a-z0-9' ]+", " ", text.lower())
    return " ".join(text.split())


def _score(a: str, b: str) -> float:
    m = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if m.real_quick_ratio() < FLOOR or m.quick_ratio() < FLOOR:
        return 0.0
    return m.ratio()


def align(lines: list[Line], segments: list[Segment]) -> list[Match]:
    n, m = len(lines), len(segments)
    want = [norm(x.text) for x in lines]
    heard = [norm(s.text) for s in segments]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    step = [
        [0] * (m + 1) for _ in range(n + 1)
    ]  # 0 skip line, -1 skip segment, w > 0: line took w segments
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(m + 1):
            b, s, sc = best[i - 1][j], 0, 0.0
            if j and best[i][j - 1] > b:
                b, s = best[i][j - 1], -1
            for w in range(1, min(MAX_SPAN, j) + 1):
                r = _score(want[i - 1], " ".join(heard[j - w : j]))
                if r >= FLOOR and best[i - 1][j - w] + r > b:
                    b, s, sc = best[i - 1][j - w] + r, w, r
            best[i][j], step[i][j], score[i][j] = b, s, sc
    out: list[Match] = []
    i, j = n, m
    while i > 0:
        s = step[i][j]
        if s == 0:
            i -= 1
        elif s == -1:
            j -= 1
        else:
            out.append(
                Match(
                    lines[i - 1], segments[j - s].start, segments[j - 1].end, round(score[i][j], 3)
                )
            )
            i, j = i - 1, j - s
    out.reverse()
    return out
