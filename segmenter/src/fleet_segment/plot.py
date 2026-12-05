"""A dot plot of the alignment: story order against video time. No line text, so it can leave the PC."""

from __future__ import annotations

from html import escape

from .align import GOOD, Match

W, H, PAD = 1200, 600, 40


def svg(scenes: list[dict], matches: list[Match]) -> str:
    times = [s["start"] for s in scenes] + [s["end"] for s in scenes] + [m.start for m in matches]
    t0, t1 = (min(times) - 5, max(times) + 5) if times else (0.0, 1.0)
    n = max(len(matches), 1)

    def x(t: float) -> float:
        return PAD + (t - t0) / (t1 - t0) * (W - 2 * PAD)

    def y(i: int) -> float:
        return H - PAD - i / n * (H - 2 * PAD)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="sans-serif" font-size="11">',
        "<style>.scene{fill:#f2794a;opacity:.12}.border{stroke:#b83a14}.good{fill:#1f1b16}.weak{fill:#a59d8f}</style>",
        f'<rect width="{W}" height="{H}" fill="#fbf8f1"/>',
    ]
    for s in scenes:
        a, b = x(s["start"]), x(s["end"])
        parts.append(
            f'<rect class="scene" x="{a:.1f}" y="{PAD}" width="{max(b - a, 1):.1f}" height="{H - 2 * PAD}"/>'
        )
        parts.append(f'<line class="border" x1="{a:.1f}" x2="{a:.1f}" y1="{PAD}" y2="{H - PAD}"/>')
        parts.append(f'<line class="border" x1="{b:.1f}" x2="{b:.1f}" y1="{PAD}" y2="{H - PAD}"/>')
        parts.append(f'<text x="{a + 3:.1f}" y="{PAD - 6}">{escape(s["scene"])}</text>')
    for i, m in enumerate(matches, 1):
        cls = "good" if m.score >= GOOD else "weak"
        parts.append(f'<circle class="{cls}" cx="{x(m.start):.1f}" cy="{y(i):.1f}" r="3"/>')
    parts.append(
        f'<text x="{PAD}" y="{H - 12}">{t0:.0f} s</text><text x="{W - PAD}" y="{H - 12}" text-anchor="end">{t1:.0f} s</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)
