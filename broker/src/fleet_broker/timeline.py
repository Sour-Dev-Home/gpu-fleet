"""`fleet-timeline`: draw one batch as a per-worker swimlane SVG (ADR 0041).

  fleet-timeline BATCH -o batch.svg [--save-json batch.json]   fetch, draw, optionally keep the raw answer
  fleet-timeline --from-json batch.json -o batch.svg           draw offline: no token, no network

One row per worker, one bar per job from its lease start to done. Save the JSON while the broker still
has the batch (and Grafana Cloud still has the metrics, 14 days): it is the only way to redraw later.

Reads FLEET_VIEWER_TOKEN, FLEET_BROKER_URL and FLEET_ALLOW_HTTP exactly like fleet-progress (it reuses
progress.fetch). Exit codes: 0 fine, 1 the broker said no, 2 bad usage, configuration or file.
Standard library only.
"""

import argparse
import json
import math
import os
import statistics
import sys
import time
from xml.sax.saxutils import escape

from . import enqueue, progress

WIDTH = 960
PLOT_X0 = 200.0  # the left margin holds the row labels
PLOT_X1 = 936.0
TOP = 70
ROW_H = 38
BAR_H = 22
MIN_BAR = 3.0  # a bar never vanishes
CHAR_W = 6.6  # rough width of one label character at 11 px, to decide whether a label fits

# Colours: light theme on #ffffff, dark theme on #14181c. Each text colour is checked against the fill it
# sits on (WCAG ratios in the brief's hand-back); no state is told by colour alone: bars also differ in
# fill pattern, outline and end marker, and the legend names them.
CSS = """\
:root{--bg:#ffffff;--fg:#1b1f23;--muted:#4b535b;--grid:#c9cfd6;--done:#1b5e8c;--done-text:#ffffff;\
--run:#bcd9ee;--run-edge:#1b5e8c;--run-text:#0b2a40;--stall-bg:#fde9c0;--stall-line:#b26b00;\
--stall-text:#1b1f23;--dead:#a4161a;--dead-text:#ffffff}
@media (prefers-color-scheme: dark){:root{--bg:#14181c;--fg:#e6e9ec;--muted:#a9b2ba;--grid:#3a424a;\
--done:#5aa9e6;--done-text:#06121b;--run:#244a66;--run-edge:#8cc4f0;--run-text:#e6e9ec;\
--stall-bg:#4a3510;--stall-line:#e0a030;--stall-text:#fff3d6;--dead:#ff8a80;--dead-text:#2a0505}}
text{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;fill:var(--fg)}
.bg{fill:var(--bg)}
.heading{font-size:18px;font-weight:600}
.rowname{font-size:13px;font-weight:600}
.rowstat,.footer,.legend,.tick{font-size:11px;fill:var(--muted)}
.footer,.legend{font-size:12px}
.grid{stroke:var(--grid);stroke-width:1}
.lane{fill:none;stroke:var(--grid);stroke-width:1;stroke-opacity:.5}
.done rect{fill:var(--done)}
.running rect{fill:var(--run);stroke:var(--run-edge);stroke-width:1.5;stroke-dasharray:none}
.running .arrow{fill:var(--run-edge)}
.stalled rect{stroke:var(--stall-line);stroke-width:1.5;stroke-dasharray:4 3}
.dead rect{fill:var(--dead);stroke:var(--dead);stroke-width:1.5}
.dead .cross{stroke:var(--dead);stroke-width:2.5;fill:none}
.dead rect + .cross{stroke:var(--dead-text)}
.barlabel{font-size:11px;paint-order:stroke;stroke-width:2px;pointer-events:none}
.done .barlabel{fill:var(--done-text);stroke:var(--done)}
.running .barlabel{fill:var(--run-text);stroke:var(--run)}
.stalled .barlabel{fill:var(--stall-text);stroke:var(--stall-bg)}
.dead .barlabel{fill:var(--dead-text);stroke:var(--dead)}
.hatch-bg{fill:var(--stall-bg)}
.hatch-line{stroke:var(--stall-line);stroke-width:2}
"""


def esc(value) -> str:
    """Text or attribute value: control characters out, then the XML specials escaped."""
    return escape(str(progress.clean(str(value))), {'"': "&quot;", "'": "&apos;"})


def nice_step(raw: float) -> int:
    """The smallest 1, 2 or 5 times a power of ten that is at least `raw`, and at least 1 second."""
    if raw <= 1:
        return 1
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 5, 10):
        if m * mag >= raw:
            return int(m * mag)
    raise AssertionError("unreachable")


def ticks(span: float) -> list[int]:
    """Tick positions in seconds from 0, a handful at most."""
    step = nice_step(span / 5)
    return list(range(0, int(span) + 1, step))


def fmt_tick(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}:{s % 60:02d}"
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _classify(j: dict, now: float) -> tuple[str, str | None]:
    """(kind, worker): kind is one of done, running, stalled, dead (drawn) or queued, cancelled, nolease."""
    state = j.get("state")
    if state == "queued":
        return "queued", None
    if state == "cancelled":
        return "cancelled", None
    if not _num(j.get("leased_at")):
        return "nolease", None
    if state == "done":
        worker = j.get("done_by") or j.get("leased_by")
        return ("done", worker) if _num(j.get("done_at")) and worker else ("nolease", None)
    worker = j.get("leased_by")
    if not worker:
        return "nolease", None
    if state == "dead":
        return "dead", worker
    if state == "leased":
        exp = j.get("lease_expires_at")
        return ("running" if _num(exp) and exp > now else "stalled"), worker
    return "nolease", None


def _shot_label(j: dict) -> str:
    shot, scene = j.get("shot"), j.get("scene")
    if shot is None:
        return ""
    return f"{str(scene).rsplit('-', 1)[-1]}·{shot}" if scene else str(shot)


def _label_text(name: str, labels: dict[str, str]) -> str:
    text = labels.get(name, name)
    return text if len(text) <= 24 else text[:23] + "…"


def render(
    data: dict, now: float, labels: dict[str, str] | None = None, title: str | None = None
) -> str:
    labels = labels or {}
    jobs = data["jobs"]
    batch = str(data.get("batch", ""))
    skipped = {"queued": 0, "cancelled": 0, "nolease": 0}
    drawn: dict[str, list[tuple[str, dict]]] = {}
    for j in jobs:
        kind, worker = _classify(j, now)
        if worker is None:
            skipped[kind] += 1
        else:
            drawn.setdefault(worker, []).append((kind, j))
    workers = sorted(drawn)

    def end_of(kind: str, j: dict) -> float:
        if kind == "done":
            return j["done_at"]
        if kind == "running":
            return now
        if kind in ("stalled", "dead") and _num(j.get("lease_expires_at")):
            return j["lease_expires_at"]
        return j["leased_at"]

    all_drawn = [(k, j) for w in workers for k, j in drawn[w]]
    t0 = min((j["leased_at"] for _, j in all_drawn), default=0.0)
    t_end = max((end_of(k, j) for k, j in all_drawn), default=t0)
    span = max(t_end - t0, 1.0)
    scale = (PLOT_X1 - PLOT_X0) / span

    def x(t: float) -> float:
        return PLOT_X0 + (t - t0) * scale

    done_ats = [j["done_at"] for k, j in all_drawn if k == "done"]
    wall = progress.duration(max(done_ats) - t0) if done_ats else "none done yet"
    heading = title if title is not None else batch
    n_done = sum(1 for j in jobs if j.get("state") == "done")
    desc = (
        f"Swimlane timeline of batch {batch}: {len(jobs)} jobs, {len(workers)} workers, "
        f"wall time {wall}. One row per worker, one bar per job from lease start to done."
    )

    out: list[str] = []
    add = out.append
    rows_h = max(len(workers), 1) * ROW_H
    axis_y = TOP + rows_h + 6
    foot_y = axis_y + 44
    footer = [f"{len(jobs)} jobs, {n_done} done, wall time {wall}"]
    skip_parts = [f"{skipped['queued']} queued"] if skipped["queued"] else []
    if skipped["cancelled"]:
        skip_parts.append(f"{skipped['cancelled']} cancelled")
    if skipped["nolease"]:
        skip_parts.append(f"{skipped['nolease']} without a lease start")
    if skip_parts:
        footer.append(", ".join(skip_parts) + " (not drawn)")
    if data.get("truncated"):
        footer.append("truncated: the broker returned only the first jobs of this batch")
    height = foot_y + 18 * len(footer) + 6

    add(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}" '
        f'viewBox="0 0 {WIDTH} {height}" role="img" aria-labelledby="tl-title tl-desc">'
    )
    add(f'<title id="tl-title">{esc("Timeline of " + heading)}</title>')
    add(f'<desc id="tl-desc">{esc(desc)}</desc>')
    add(f"<style>\n{CSS}</style>")
    add(
        '<defs><pattern id="hatch-stalled" width="7" height="7" patternUnits="userSpaceOnUse" '
        'patternTransform="rotate(45)"><rect class="hatch-bg" width="7" height="7"/>'
        '<line class="hatch-line" x1="0" y1="0" x2="0" y2="7"/></pattern></defs>'
    )
    add(f'<rect class="bg" width="{WIDTH}" height="{height}"/>')
    add(f'<text class="heading" x="16" y="26">{esc(heading)}</text>')
    # legend: shape and pattern as well as colour
    lx = 16
    for cls, text in (
        ("done", "done"),
        ("running", "running (open end)"),
        ("stalled", "stalled (lease expired)"),
        ("dead", "dead"),
    ):
        add(f'<g class="swatch {cls}" aria-hidden="true">{_swatch(cls, lx, 40)}</g>')
        add(f'<text class="legend" x="{lx + 34}" y="50">{esc(text)}</text>')
        lx += 34 + int(len(text) * 6.8) + 18

    if not workers:
        add(
            f'<text class="rowstat" x="{PLOT_X0}" y="{TOP + 24}">No job has a lease start yet: nothing to draw.</text>'
        )
    for i, w in enumerate(workers):
        top = TOP + i * ROW_H
        rows = drawn[w]
        finished = [j["done_at"] - j["leased_at"] for k, j in rows if k == "done"]
        n = len(rows)
        stat = f"{n} job{'s' if n != 1 else ''}"
        if finished:
            stat += f", median {progress.duration(statistics.median(finished))}"
        add(f'<g class="row"><title>{esc(labels.get(w, w))}</title>')
        add(f'<rect class="lane" x="4" y="{top}" width="{WIDTH - 8}" height="{ROW_H}"/>')
        add(f'<text class="rowname" x="12" y="{top + 16}">{esc(_label_text(w, labels))}</text>')
        add(f'<text class="rowstat" x="12" y="{top + 31}">{esc(stat)}</text>')
        by = top + (ROW_H - BAR_H) / 2
        for kind, j in rows:
            add(_bar(kind, j, w, x, end_of(kind, j), by))
        add("</g>")

    if workers:
        for t in ticks(span):
            tx = x(t0 + t)
            add(f'<line class="grid" x1="{tx:.2f}" y1="{TOP}" x2="{tx:.2f}" y2="{axis_y}"/>')
            add(
                f'<text class="tick" x="{tx:.2f}" y="{axis_y + 16}" text-anchor="middle">{fmt_tick(t)}</text>'
            )
        add(
            f'<text class="tick" x="{PLOT_X1}" y="{axis_y + 32}" text-anchor="end">'
            "time since the first lease</text>"
        )
    for i, line in enumerate(footer):
        add(f'<text class="footer" x="16" y="{foot_y + 18 * i}">{esc(line)}</text>')
    add("</svg>")
    return "\n".join(out) + "\n"


def _swatch(cls: str, x0: float, y0: float) -> str:
    w, h = 20, 12
    if cls == "dead":
        return (
            f'<rect x="{x0}" y="{y0}" width="{w}" height="{h}"/>'
            f'<path class="cross" d="M{x0 + 6} {y0 + 2}l8 8m0 -8l-8 8"/>'
        )
    fill = ' fill="url(#hatch-stalled)"' if cls == "stalled" else ""
    arrow = (
        f'<path class="arrow" d="M{x0 + w} {y0}l5 {h / 2}l-5 {h / 2}z"/>'
        if cls == "running"
        else ""
    )
    return f'<rect x="{x0}" y="{y0}" width="{w}" height="{h}"{fill}/>{arrow}'


def _bar(kind: str, j: dict, worker: str, x, end: float, by: float) -> str:
    x0 = x(j["leased_at"])
    width = max(x(end) - x0, MIN_BAR)
    secs = max(0.0, end - j["leased_at"])
    what = {
        "done": "done",
        "running": "running",
        "stalled": "stalled (lease expired)",
        "dead": "dead",
    }[kind]
    shot = _shot_label(j)
    place = (
        f"scene {j.get('scene')} shot {j.get('shot')}"
        if j.get("scene")
        else f"shot {j.get('shot')}"
    )
    tip = f"{worker}: {place}, {what}, {progress.duration(secs)} ({secs:.0f}s), attempts {j.get('attempts')}"
    parts = [f'<g class="bar {kind}"><title>{esc(tip)}</title>']
    mid = by + BAR_H / 2
    if kind == "dead" and not _num(j.get("lease_expires_at")):
        # no span to show: a cross marker at the lease start
        parts.append(
            f'<path class="cross" d="M{x0 - 6:.2f} {mid - 6:.2f}l12 12m0 -12l-12 12"/></g>'
        )
        return "".join(parts)
    fill = ' fill="url(#hatch-stalled)"' if kind == "stalled" else ""
    parts.append(f'<rect x="{x0:.2f}" y="{by}" width="{width:.2f}" height="{BAR_H}" rx="2"{fill}/>')
    if kind == "running":
        parts.append(
            f'<path class="arrow" d="M{x0 + width:.2f} {by} l6 {BAR_H / 2} l-6 {BAR_H / 2} z"/>'
        )
    if kind == "dead":
        parts.append(
            f'<path class="cross" d="M{x0 + width - 14:.2f} {mid - 5:.2f}l10 10m0 -10l-10 10"/>'
        )
    if shot and width >= len(shot) * CHAR_W + 8 + (16 if kind == "dead" else 0):
        parts.append(
            f'<text class="barlabel" x="{x0 + 4:.2f}" y="{mid + 4:.2f}">{esc(shot)}</text>'
        )
    parts.append("</g>")
    return "".join(parts)


def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        raise ValueError(f"cannot read {path}: {e.strerror}") from None
    except ValueError:
        raise ValueError(f"{path} is not JSON") from None
    shaped = isinstance(data, dict) and isinstance(data.get("jobs"), list)
    if not (shaped and all(isinstance(j, dict) for j in data["jobs"])):
        raise ValueError(f"{path} is not a timeline answer (an object with a list of job objects)")
    return data


def _latest_event(data: dict) -> float:
    """For an offline redraw: the clock the data itself knows, so a saved batch looks the same later."""
    times = [
        j[k]
        for j in data["jobs"]
        for k in ("enqueued_at", "leased_at", "done_at")
        if _num(j.get(k))
    ]
    return max(times, default=0.0)


def main(
    argv: list[str] | None = None, env: dict[str, str] | None = None, now: float | None = None
) -> int:
    env = dict(os.environ) if env is None else env
    p = argparse.ArgumentParser(
        prog="fleet-timeline", description="Draw a batch as a swimlane SVG."
    )
    p.add_argument("batch", nargs="?", help="the batch label to fetch")
    p.add_argument("-o", "--output", required=True, help="the SVG to write")
    p.add_argument("--from-json", metavar="PATH", help="draw a saved answer: no token, no network")
    p.add_argument("--save-json", metavar="PATH", help="also write the broker's raw answer here")
    p.add_argument(
        "--label", action="append", default=[], metavar="NAME=TEXT", help="a friendlier row name"
    )
    p.add_argument("--title", help="the heading (default: the batch name)")
    p.add_argument("--force", action="store_true", help="overwrite existing output files")
    try:
        args = p.parse_args(argv)
    except SystemExit as e:  # argparse: 2 for a usage error, 0 for --help
        return e.code if isinstance(e.code, int) else 2

    def fail(message: str, code: int = 2) -> int:
        print(f"fleet-timeline: {message}", file=sys.stderr)
        return code

    if args.from_json and args.batch:
        return fail("give a batch or --from-json, not both")
    if not args.from_json and not args.batch:
        return fail("give a batch to fetch, or --from-json PATH")
    if args.from_json and args.save_json:
        return fail("--save-json only makes sense when fetching")
    if args.batch is not None and not progress.BATCH.fullmatch(args.batch):
        return fail("a batch is lowercase letters, digits and '-', at most 63 characters")
    labels: dict[str, str] = {}
    for item in args.label:
        name, sep, text = item.partition("=")
        if not (sep and name and text):
            return fail(f"--label wants NAME=TEXT, got {item!r}")
        labels[name] = text
    for path in (args.output, args.save_json):
        if path and os.path.exists(path) and not args.force:
            return fail(f"{path} exists; pass --force to overwrite it")

    try:
        if args.from_json:
            data = _load(args.from_json)
        else:
            token = env.get("FLEET_VIEWER_TOKEN", "").strip()
            if not token:
                return fail("missing FLEET_VIEWER_TOKEN")
            if not (token.isascii() and token.isprintable() and " " not in token):
                return fail("FLEET_VIEWER_TOKEN has spaces or control characters")  # never echoed
            base_url = env.get("FLEET_BROKER_URL", "http://127.0.0.1:8000")
            allow_http = env.get("FLEET_ALLOW_HTTP") == "1"
            enqueue.check_url(base_url, allow_http, "viewer")
            status, data = progress.fetch(
                base_url, token, f"/batches/{args.batch}/timeline", allow_http
            )
            if status == 404:
                return fail(
                    f"no such batch (or none of its jobs is within this token's clearance): {args.batch}",
                    1,
                )
            if status != 200 or data is None:
                return fail(f"the broker answered {status or 'nothing'}", 1)
            if not (
                isinstance(data.get("jobs"), list)
                and all(isinstance(j, dict) for j in data["jobs"])
            ):
                return fail("the broker's answer has no jobs list", 1)
        if now is None:
            now = _latest_event(data) if args.from_json else time.time()
        svg = render(data, now, labels, args.title)
        mode = "w" if args.force else "x"
        if args.save_json:
            with open(args.save_json, mode, encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(data, indent=1) + "\n")
        with open(args.output, mode, encoding="utf-8", newline="\n") as f:
            f.write(svg)
    except (ValueError, OSError) as e:  # messages here never contain the token
        return fail(str(e))
    print(f"fleet-timeline: wrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
