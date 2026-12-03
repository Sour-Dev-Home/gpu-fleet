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
_WORD = re.compile(r"[a-z0-9']{3,}")


@dataclass(frozen=True)
class Match:
    line: Line
    start: float
    end: float
    score: float
    heard: str = (
        ""  # the transcript text of the 1-3 segments the match spans (derived text: stays local)
    )


def norm(text: str) -> str:
    text = re.sub(r"[^a-z0-9' ]+", " ", text.lower())
    return " ".join(text.split())


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text))


def _score(
    matcher: difflib.SequenceMatcher, text: str, words: frozenset[str], want_words: frozenset[str]
) -> float:
    # the line is seq1 (set once per line); ratio() is not symmetric, so the order matches _score(line, window)
    if want_words and not (want_words & words):
        return 0.0  # no shared 3+ letter word: no pairing
    matcher.set_seq2(text)
    if matcher.real_quick_ratio() < FLOOR or matcher.quick_ratio() < FLOOR:
        return 0.0
    return matcher.ratio()


def align(lines: list[Line], segments: list[Segment]) -> list[Match]:
    n, m = len(lines), len(segments)
    want = [norm(x.text) for x in lines]
    heard = [norm(s.text) for s in segments]
    # every window of 1..MAX_SPAN segments, built once: (start, end) -> (text, words)
    windows: dict[tuple[int, int], tuple[str, frozenset[str]]] = {}
    for j in range(1, m + 1):
        for w in range(1, min(MAX_SPAN, j) + 1):
            text = " ".join(heard[j - w : j])
            windows[(j - w, j)] = (text, _words(text))
    matcher = difflib.SequenceMatcher(None, autojunk=False)
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    step = [
        [0] * (m + 1) for _ in range(n + 1)
    ]  # 0 skip line, -1 skip segment, w > 0: line took w segments
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        matcher.set_seq1(want[i - 1])
        want_words = _words(want[i - 1])
        for j in range(m + 1):
            b, s, sc = best[i - 1][j], 0, 0.0
            if j and best[i][j - 1] > b:
                b, s = best[i][j - 1], -1
            for w in range(1, min(MAX_SPAN, j) + 1):
                text, words = windows[(j - w, j)]
                r = _score(matcher, text, words, want_words)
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
                    lines[i - 1],
                    segments[j - s].start,
                    segments[j - 1].end,
                    round(score[i][j], 3),
                    " ".join(seg.text.strip() for seg in segments[j - s : j]),
                )
            )
            i, j = i - 1, j - s
    out.reverse()
    return out
