"""Facts about review.css for the tests (ADR 0089, ADR 0091): the theme tokens, WCAG contrast, and the declarations
a selector gets. Reads the packaged stylesheet, the same bytes /static/review.css serves."""

import re

from fleet_review.pages import asset

HEX = r"#[0-9a-fA-F]{6}"


def css() -> str:
    """review.css without its comments."""
    return re.sub(r"/\*.*?\*/", "", asset("review.css").decode(), flags=re.DOTALL)


def root_block() -> str:
    """The first `:root { ... }` block: the tokens (the reduced-motion block comes later)."""
    text = css()
    start = text.index(":root {")
    return text[start : text.index("}", start)]


def themes() -> dict[str, dict[str, str]]:
    """Every hex token of the first :root block, per theme: `light-dark(a, b)` gives a to light and b to dark; a plain
    hex (the Night film stage) is the same in both."""
    block = root_block()
    plain = dict(re.findall(rf"--([a-z0-9-]+):\s*({HEX})\s*;", block))
    pairs = re.findall(rf"--([a-z0-9-]+):\s*light-dark\(\s*({HEX})\s*,\s*({HEX})\s*\)", block)
    return {
        "light": {**plain, **{n: a.lower() for n, a, _ in pairs}},
        "dark": {**plain, **{n: b.lower() for n, _, b in pairs}},
    }


def contrast(a: str, b: str) -> float:
    """WCAG 2 contrast ratio of two #rrggbb colours."""

    def lum(h: str) -> float:
        c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _split(selectors: str) -> list[str]:
    """A selector list split on its top-level commas only (`:is(a, b)` stays whole), each whitespace-normalised."""
    parts, cur, depth = [], "", 0
    for ch in selectors:
        depth += ch in "([" and 1 or ch in ")]" and -1 or 0
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [" ".join(p.split()) for p in parts]


def decls(selector: str) -> dict[str, str]:
    """The declarations of every rule whose selector list holds exactly `selector` (later rules win). Rules inside an
    @media block count too; pin those selectors with care."""
    want = " ".join(selector.split())
    out: dict[str, str] = {}
    for sels, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css()):
        if want in _split(sels):
            for d in body.split(";"):
                if ":" in d:
                    k, v = d.split(":", 1)
                    out[k.strip()] = " ".join(v.split())
    return out
