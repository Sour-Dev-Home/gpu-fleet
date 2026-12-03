"""Generate docs/decision-map.html from docs/adr/*.md (ADR 0049).

    uv run --no-project python scripts/decision_map.py          # write the page
    uv run --no-project python scripts/decision_map.py --check  # exit 1 if the committed page is stale

One node per ADR (number, title, status, theme from docs/decisions.md); edges for "supersedes", "builds on"
and links in the text; clicking a node shows its Trade-offs table. Standard library only, no network: the page
carries its own CSS, SVG and script. The output depends only on the ADR files (no timestamps), so the same
inputs always give the same bytes.
"""

import argparse
import html
import math
import re
import sys
from pathlib import Path

HEADER = ["Chosen", "Rejected", "What we give up", "Revisit when"]
SKIP_SECTIONS = {"How decisions are made here"}
UNTHEMED = "Unthemed"
KIND_PRIORITY = {"supersedes": 0, "builds_on": 1, "link": 2}
KIND_LABEL = {"supersedes": "Supersedes", "builds_on": "Builds on", "link": "Mentions"}

# Layout: columns by theme, ADRs in number order, a theme wraps into more columns after ROWS_MAX nodes.
NODE_W, NODE_H, V_GAP, H_GAP = 236, 34, 8, 96
MARGIN, TOP, ROWS_MAX = 24, 64, 14


# --- parsing -----------------------------------------------------------------------------------------------


def split_row(line: str) -> list[str]:
    inner = line.strip()
    inner = inner.removeprefix("|")
    inner = inner[:-1] if inner.endswith("|") and not inner.endswith("\\|") else inner
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", inner)]


def parse_tradeoffs(lines: list[str]) -> dict | None:
    """The table under '## Trade-offs' (header, rows) and any prose around it (note), or None."""
    start = next(
        (i for i, ln in enumerate(lines) if re.match(r"##\s+Trade-?offs\s*$", ln, re.IGNORECASE)),
        None,
    )
    if start is None:
        return None
    body = []
    for ln in lines[start + 1 :]:
        if ln.startswith("## "):
            break
        body.append(ln)
    table = [ln for ln in body if ln.lstrip().startswith("|")]
    note = " ".join(ln.strip() for ln in body if ln.strip() and not ln.lstrip().startswith("|"))
    if not table:
        return {"header": [], "rows": [], "note": note}
    header = split_row(table[0])
    rows = []
    for ln in table[1:]:
        cells = split_row(ln)
        if all(re.fullmatch(r":?-+:?", c) for c in cells):
            continue
        rows.append((cells + [""] * len(header))[: len(header)])
    return {"header": header, "rows": rows, "note": note}


def parse_header_fields(lines: list[str]) -> dict[str, str]:
    """'**Name:** value' (or a plain 'Status: value') lines before the first '## ' heading, with continuations."""
    fields: dict[str, str] = {}
    last = None
    for ln in lines[1:]:
        if ln.startswith("## "):
            break
        m = re.match(r"\*\*([^*:]+):\*\*\s*(.*)", ln) or re.match(r"(Status|Date):\s*(.*)", ln)
        if m:
            last = m.group(1).strip()
            fields[last] = m.group(2).strip()
        elif ln.strip() and last:
            fields[last] += " " + ln.strip()
        else:
            last = None
    return fields


def status_class(status: str) -> str:
    low = status.lower()
    if low.startswith("superseded"):
        return "superseded"
    if low.startswith("proposed"):
        return "proposed"
    if "superseded" in low:
        return "partial"
    if low.startswith("accepted"):
        return "accepted"
    return "other"


def parse_adr(text: str, filename: str) -> dict:
    lines = text.splitlines()
    m = re.match(r"#\s+(\d{4})\s*[.:]\s*(.+)", lines[0]) if lines else None
    number = m.group(1) if m else (filename[:4] if filename[:4].isdigit() else "")
    title = m.group(2).strip() if m else filename
    fields = parse_header_fields(lines)
    status = fields.get("Status", "")
    refs = {}
    for name in ("Supersedes", "Builds on", "Extends", "Amends"):
        if name in fields:
            refs[name] = sorted(set(re.findall(r"\b(\d{4})\b", fields[name])))
    return {
        "number": number,
        "title": title,
        "status": status,
        "status_class": status_class(status),
        "date": (re.search(r"\d{4}-\d{2}-\d{2}", fields.get("Date", "")) or [""])[0],
        "supersedes": refs.get("Supersedes", []),
        "builds_on": sorted(
            {n for k in ("Builds on", "Extends", "Amends") for n in refs.get(k, [])}
        ),
        "superseded_by": sorted(
            set(re.findall(r"(?i)superseded\s+by\s+\[?(?:ADR\s+)?(\d{4})", text))
        ),
        "mentions": sorted(
            set(
                re.findall(r"\]\((\d{4})-[^)\s]*\.md\)", text)
                + re.findall(r"\bADR\s+(\d{4})\b", text)
            )
        ),
        "tradeoffs": parse_tradeoffs(lines),
    }


def parse_themes(text: str) -> dict[str, str]:
    """ADR number -> the first section of docs/decisions.md that links it."""
    themes: dict[str, str] = {}
    current = None
    for ln in text.splitlines():
        m = re.match(r"##\s+(.+?)\s*$", ln)
        if m:
            current = None if m.group(1) in SKIP_SECTIONS else m.group(1)
            continue
        if current:
            for num in re.findall(r"\badr/(\d{4})-", ln):
                themes.setdefault(num, current)
    return themes


def extract_edges(adrs: list[dict]) -> list[dict]:
    """Directed edges src -> dst, one per ordered pair; supersedes beats builds_on beats a plain mention."""
    by_number = {a["number"]: a for a in adrs}
    found: dict[tuple[str, str], str] = {}

    def add(src: str, dst: str, kind: str) -> None:
        if src == dst or src not in by_number or dst not in by_number:
            return
        old = found.get((src, dst))
        if old is None or KIND_PRIORITY[kind] < KIND_PRIORITY[old]:
            found[(src, dst)] = kind

    for a in adrs:
        n = a["number"]
        for t in a["supersedes"]:
            add(n, t, "supersedes")
        for newer in a["superseded_by"]:
            add(newer, n, "supersedes")
        for t in a["builds_on"]:
            add(n, t, "builds_on")
        for t in a["mentions"]:
            add(n, t, "link")
    # The older ADR's pointer back at its replacement ("Superseded by [0020]") is not a separate edge.
    kept = {
        (s, d): k
        for (s, d), k in found.items()
        if k == "supersedes" or found.get((d, s)) != "supersedes"
    }
    return [
        {
            "src": s,
            "dst": d,
            "kind": k,
            "partial": k == "supersedes" and by_number[d]["status_class"] != "superseded",
        }
        for (s, d), k in sorted(kept.items())
    ]


# --- rendering ---------------------------------------------------------------------------------------------


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def inline(text: str) -> str:
    """Escape first, then allow only the few markdown forms the ADRs use (code, bold, link text)."""
    s = esc(text)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    return s.replace("[NEEDS VERIFICATION]", '<span class="nv">[NEEDS VERIFICATION]</span>')


def plain(text: str) -> str:
    """Text for places that cannot hold markup (SVG labels, tooltips): link text only, no backticks."""
    return re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text).replace("`", "")


def short(title: str, limit: int = 30) -> str:
    return title if len(title) <= limit else title[: limit - 1].rstrip() + "…"


def layout(adrs: list[dict], themes: dict[str, str]) -> tuple[dict, list, int, int]:
    groups: dict[str, list[dict]] = {}
    for a in adrs:
        groups.setdefault(themes.get(a["number"], UNTHEMED), []).append(a)
    order = sorted(groups, key=lambda t: (t == UNTHEMED, t))
    pos: dict[str, tuple[int, int]] = {}
    heads = []
    col = 0
    for theme in order:
        members = sorted(groups[theme], key=lambda a: a["number"])
        heads.append((theme, MARGIN + col * (NODE_W + H_GAP), len(members)))
        for i, a in enumerate(members):
            pos[a["number"]] = (
                MARGIN + (col + i // ROWS_MAX) * (NODE_W + H_GAP),
                TOP + (i % ROWS_MAX) * (NODE_H + V_GAP),
            )
        col += math.ceil(len(members) / ROWS_MAX)
    rows = max((min(len(g), ROWS_MAX) for g in groups.values()), default=1)
    return (
        pos,
        heads,
        MARGIN * 2 + max(col, 1) * (NODE_W + H_GAP) - H_GAP,
        TOP + rows * (NODE_H + V_GAP),
    )


def edge_path(a: tuple[int, int], b: tuple[int, int]) -> str:
    (ax, ay), (bx, by) = a, b
    ay, by = ay + NODE_H / 2, by + NODE_H / 2
    if ax == bx:  # same column: a loop on the right-hand side
        x, bow = ax + NODE_W, 28 + min(abs(by - ay) / 10, 40)
        return f"M{x} {ay:g} C{x + bow:g} {ay:g} {x + bow:g} {by:g} {x} {by:g}"
    sx, ex = (ax + NODE_W, bx) if ax < bx else (ax, bx + NODE_W)
    mid = (ex - sx) / 2
    return f"M{sx} {ay:g} C{sx + mid:g} {ay:g} {ex - mid:g} {by:g} {ex} {by:g}"


def tradeoffs_html(t: dict | None) -> str:
    if not t or not t["rows"]:
        return '<p class="muted">No Trade-offs table in this ADR.</p>'
    head = "".join(f"<th>{inline(h)}</th>" for h in t["header"])
    body = "".join(
        "<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>" for row in t["rows"]
    )
    note = f'<p class="note">{inline(t["note"])}</p>' if t["note"] else ""
    return f'{note}<div class="tw"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def render(adrs: list[dict], themes: dict[str, str]) -> str:
    adrs = sorted(adrs, key=lambda a: a["number"])
    edges = extract_edges(adrs)
    pos, heads, width, height = layout(adrs, themes)
    by_number = {a["number"]: a for a in adrs}
    nv = sum(
        c.count("[NEEDS VERIFICATION]")
        for a in adrs
        if a["tradeoffs"]
        for r in a["tradeoffs"]["rows"]
        for c in r
    )
    rows_total = sum(len(a["tradeoffs"]["rows"]) for a in adrs if a["tradeoffs"])
    with_table = sum(1 for a in adrs if a["tradeoffs"] and a["tradeoffs"]["rows"])

    svg = [
        f'<svg id="map" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="group" aria-label="ADR graph">'
    ]
    svg.append("<defs>")
    for kind in KIND_PRIORITY:
        svg.append(
            f'<marker id="ar-{kind}" class="m-{kind}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
            'orient="auto-start-reverse"><path d="M0 0L10 5L0 10z"/></marker>'
        )
    svg.append("</defs>")
    for theme, x, count in heads:
        svg.append(f'<text class="col" x="{x}" y="{TOP - 20}">{esc(theme)} ({count})</text>')
    for e in edges:
        cls = f"edge {e['kind']}" + (" partial" if e["partial"] else "")
        svg.append(
            f'<path class="{cls}" data-from="{e["src"]}" data-to="{e["dst"]}" data-kind="{e["kind"]}" '
            f'd="{edge_path(pos[e["src"]], pos[e["dst"]])}" marker-end="url(#ar-{e["kind"]})"/>'
        )
    for a in adrs:
        x, y = pos[a["number"]]
        label = f"{a['number']} {plain(a['title'])}"
        svg.append(
            f'<g class="node st-{a["status_class"]}" data-adr="{a["number"]}" tabindex="0" role="button" '
            f'aria-label="{esc(label)}" transform="translate({x} {y})"><title>{esc(label)} ({esc(plain(a["status"]))})</title>'
            f'<rect class="box" width="{NODE_W}" height="{NODE_H}" rx="8"/><rect class="stripe" width="6" height="{NODE_H}" rx="3"/>'
            f'<text x="16" y="21"><tspan class="num">{a["number"]}</tspan> {esc(short(plain(a["title"])))}</text></g>'
        )
    svg.append("</svg>")

    details = []
    for a in adrs:
        n = a["number"]
        related = []
        for label, items in (
            (
                "Supersedes",
                [
                    (e["dst"], e["partial"])
                    for e in edges
                    if e["src"] == n and e["kind"] == "supersedes"
                ],
            ),
            (
                "Superseded by",
                [
                    (e["src"], e["partial"])
                    for e in edges
                    if e["dst"] == n and e["kind"] == "supersedes"
                ],
            ),
            (
                "Builds on",
                [(e["dst"], False) for e in edges if e["src"] == n and e["kind"] == "builds_on"],
            ),
            (
                "Built on by",
                [(e["src"], False) for e in edges if e["dst"] == n and e["kind"] == "builds_on"],
            ),
            (
                "Mentions",
                [(e["dst"], False) for e in edges if e["src"] == n and e["kind"] == "link"],
            ),
            (
                "Mentioned by",
                [(e["src"], False) for e in edges if e["dst"] == n and e["kind"] == "link"],
            ),
        ):
            if items:
                links = ", ".join(
                    f'<a href="#d-{o}" data-go="{o}" title="{esc(by_number[o]["title"])}">{o}</a>'
                    + (" (in part)" if part else "")
                    for o, part in items
                )
                related.append(f"<dt>{label}</dt><dd>{links}</dd>")
        details.append(
            f'<article class="detail" id="d-{n}" data-adr="{n}"><h2>{n} {inline(a["title"])}</h2>'
            f'<p class="meta"><span class="pill st-{a["status_class"]}">{inline(a["status"] or "no status")}</span> '
            f"<span>{esc(themes.get(n, UNTHEMED))}</span> <span>{esc(a['date'])}</span></p>"
            f"<h3>Trade-offs</h3>{tradeoffs_html(a['tradeoffs'])}"
            f"{'<dl>' + ''.join(related) + '</dl>' if related else ''}</article>"
        )

    legend = "".join(
        f'<span class="key"><i class="sw st-{c}"></i>{label}</span>'
        for c, label in (
            ("accepted", "accepted"),
            ("proposed", "proposed"),
            ("partial", "partly superseded"),
            ("superseded", "superseded"),
        )
    )
    filters = "".join(
        f'<label class="key"><input type="checkbox" data-kind="{k}" checked> <i class="ln {k}"></i>{label.lower()}</label>'
        for k, label in KIND_LABEL.items()
    )
    return (
        PAGE.replace("{{CSS}}", CSS)
        .replace("{{JS}}", JS)
        .replace(
            "{{SUMMARY}}",
            f"{len(adrs)} decisions, {len(edges)} links, {rows_total} trade-off rows in {with_table} ADRs; {nv} cells marked [NEEDS VERIFICATION].",
        )
        .replace("{{LEGEND}}", legend)
        .replace("{{FILTERS}}", filters)
        .replace("{{SVG}}", "\n".join(svg))
        .replace("{{DETAILS}}", "\n".join(details))
    )


def build(root: Path) -> str:
    adr_dir = root / "docs" / "adr"
    adrs = [
        parse_adr(p.read_text(encoding="utf-8"), p.name)
        for p in sorted(adr_dir.glob("[0-9][0-9][0-9][0-9]-*.md"))
    ]
    decisions = root / "docs" / "decisions.md"
    themes = parse_themes(decisions.read_text(encoding="utf-8")) if decisions.exists() else {}
    return render(adrs, themes)


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Decision map</title>
<style>
{{CSS}}
</style>
</head>
<body>
<header>
<h1>Decision map</h1>
<p class="muted">Generated from docs/adr by scripts/decision_map.py (ADR 0049). Click a decision to see what it costs.</p>
<p class="muted">{{SUMMARY}}</p>
<p class="keys">{{LEGEND}}</p>
<p class="keys">{{FILTERS}}</p>
</header>
<main>
<div class="pane" id="pane">
{{SVG}}
</div>
<aside id="detail" aria-live="polite">
<p class="muted hint">Select a decision in the graph. Arrows point from the newer decision to the one it supersedes, builds on or mentions.</p>
{{DETAILS}}
</aside>
</main>
<script>
{{JS}}
</script>
</body>
</html>
"""

CSS = """:root {
  color-scheme: light dark;
  --paper: #f3efe6; --raised: #faf7f0; --ink: #141414; --ink-soft: #26241f; --muted: #5c574f;
  --accent: #b83a14; --on-accent: #ffffff; --rule: #141414; --rule-soft: #d8d1c2; --radius: 8px;
  --font-display: Georgia, "Times New Roman", serif;
  --font-text: system-ui, -apple-system, "Segoe UI", sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    --paper: #17150f; --raised: #211e17; --ink: #f3efe6; --ink-soft: #ddd6c8; --muted: #a59d8f;
    --accent: #f2794a; --on-accent: #17150f; --rule: #f3efe6; --rule-soft: #3a352b;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--paper); color: var(--ink); font: 1rem/1.5 var(--font-text); }
header { padding: 1rem clamp(1rem, 4vw, 2.5rem) 0; border-bottom: 1px solid var(--rule); }
h1, h2, h3 { font-family: var(--font-display); font-weight: 600; line-height: 1.2; margin: 0 0 .5rem; }
h1 { font-size: 1.8rem; } h2 { font-size: 1.25rem; } h3 { font-size: 1rem; margin-top: 1rem; }
p { margin: .25rem 0 .5rem; } .muted { color: var(--muted); } .keys { display: flex; flex-wrap: wrap; gap: .25rem 1.25rem; font-size: .875rem; }
.key { display: inline-flex; align-items: center; gap: .35rem; }
.sw { width: 12px; height: 12px; border: 1px solid var(--rule); border-radius: 3px; display: inline-block; }
.sw.st-accepted { background: var(--ink); } .sw.st-proposed { background: var(--accent); }
.sw.st-partial { background: var(--muted); } .sw.st-superseded { background: var(--rule-soft); }
.ln { width: 22px; height: 0; border-top: 2px solid var(--muted); display: inline-block; }
.ln.supersedes { border-color: var(--accent); } .ln.builds_on { border-color: var(--ink); }
.ln.link { border-top-width: 1px; }
main { display: grid; grid-template-columns: minmax(0, 1fr) minmax(18rem, 34rem); align-items: start; }
@media (max-width: 60rem) { main { grid-template-columns: 1fr; } }
.pane { overflow: auto; max-height: calc(100vh - 11rem); min-height: 20rem; border-right: 1px solid var(--rule-soft); }
#map { display: block; }
#detail { padding: 1rem clamp(1rem, 2vw, 1.5rem); position: sticky; top: 0; max-height: 100vh; overflow: auto; }
.node { cursor: pointer; outline: none; }
.node .box { fill: var(--raised); stroke: var(--rule); stroke-width: 1; }
.node .stripe { fill: var(--ink); }
.node text { fill: var(--ink); font-size: 12px; font-family: var(--font-text); }
.node .num { font-weight: 700; }
.node.st-proposed .box { stroke-dasharray: 4 3; } .node.st-proposed .stripe { fill: var(--accent); }
.node.st-partial .stripe { fill: var(--muted); }
.node.st-superseded .box { stroke: var(--rule-soft); } .node.st-superseded .stripe { fill: var(--rule-soft); }
.node.st-superseded text { fill: var(--muted); }
.node:focus-visible .box, .node.sel .box { stroke: var(--accent); stroke-width: 3; }
.node.near .box { stroke: var(--accent); }
.col { fill: var(--muted); font: 600 13px var(--font-text); }
.edge { fill: none; stroke: var(--muted); stroke-width: 1; opacity: .35; }
.edge.builds_on { stroke: var(--ink); opacity: .55; } .edge.supersedes { stroke: var(--accent); stroke-width: 2; opacity: .85; }
.edge.partial { stroke-dasharray: 5 3; }
.edge.hot { opacity: 1; stroke-width: 2.5; } .edge.dim { opacity: .06; }
#map.hide-link .edge.link, #map.hide-builds_on .edge.builds_on, #map.hide-supersedes .edge.supersedes { display: none; }
.m-link { fill: var(--muted); } .m-builds_on { fill: var(--ink); } .m-supersedes { fill: var(--accent); }
.detail { display: none; } .detail.on { display: block; } html:not(.js) .detail { display: block; margin-bottom: 2rem; }
.meta { display: flex; flex-wrap: wrap; gap: .25rem .75rem; font-size: .875rem; color: var(--muted); }
.pill { border: 1px solid var(--rule); border-radius: var(--radius); padding: 0 .5rem; color: var(--ink); }
.pill.st-proposed { border-color: var(--accent); color: var(--accent); }
.tw { overflow-x: auto; border: 1px solid var(--rule); border-radius: var(--radius); }
table { border-collapse: collapse; width: 100%; font-size: .875rem; }
th, td { text-align: left; vertical-align: top; padding: .4rem .6rem; border-bottom: 1px solid var(--rule-soft); }
th { border-bottom: 1px solid var(--rule); } tr:last-child td { border-bottom: 0; }
code { font-family: ui-monospace, Consolas, monospace; font-size: .9em; }
.nv { color: var(--accent); font-weight: 600; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .25rem 1rem; font-size: .875rem; margin-top: 1rem; }
dt { color: var(--muted); } dd { margin: 0; }
a { color: var(--ink); text-decoration-color: var(--accent); }
a:focus-visible, input:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
"""

JS = """(function () {
  document.documentElement.classList.add('js');
  var map = document.getElementById('map');
  var nodes = map.querySelectorAll('.node');
  var edges = map.querySelectorAll('.edge');
  var details = document.querySelectorAll('.detail');
  var hint = document.querySelector('.hint');
  function select(n) {
    var near = {};
    edges.forEach(function (e) {
      var on = !!n && (e.dataset.from === n || e.dataset.to === n);
      e.classList.toggle('hot', on);
      e.classList.toggle('dim', !!n && !on);
      if (on) { near[e.dataset.from] = 1; near[e.dataset.to] = 1; }
    });
    nodes.forEach(function (g) {
      g.classList.toggle('sel', g.dataset.adr === n);
      g.classList.toggle('near', g.dataset.adr !== n && !!near[g.dataset.adr]);
    });
    details.forEach(function (d) { d.classList.toggle('on', d.dataset.adr === n); });
    hint.hidden = !!n;
    if (n) { history.replaceState(null, '', '#adr=' + n); }
  }
  nodes.forEach(function (g) {
    g.addEventListener('click', function () { select(g.dataset.adr); });
    g.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); select(g.dataset.adr); }
    });
  });
  document.getElementById('detail').addEventListener('click', function (ev) {
    var a = ev.target.closest('a[data-go]');
    if (a) { ev.preventDefault(); select(a.dataset.go); }
  });
  document.querySelectorAll('input[data-kind]').forEach(function (box) {
    box.addEventListener('change', function () { map.classList.toggle('hide-' + box.dataset.kind, !box.checked); });
  });
  var m = /^#adr=(\\d{4})$/.exec(location.hash);
  if (m) { select(m[1]); }
})();
"""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument(
        "--check", action="store_true", help="exit 1 if docs/decision-map.html is not up to date"
    )
    args = p.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    out = root / "docs" / "decision-map.html"
    page = build(root)
    if args.check:
        stale = not out.exists() or out.read_text(encoding="utf-8") != page
        print(
            "decision map is stale: run scripts/decision_map.py"
            if stale
            else "decision map is up to date"
        )
        return 1 if stale else 0
    out.write_bytes(page.encode("utf-8"))
    print(f"wrote {out.relative_to(root).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
