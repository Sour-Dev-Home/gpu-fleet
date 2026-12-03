"""scripts/decision_map.py (ADR 0049): docs/adr/*.md become one self-contained HTML graph.

The parser, the edge extraction, the escaping and the determinism are tested on small synthetic ADRs; the last
test checks the real repository (every ADR has a Trade-offs table). The page itself is not committed."""

import importlib.util
import random
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("decision_map", ROOT / "scripts" / "decision_map.py")
dm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(dm)

TABLE = """## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A | B | C | D |
| `x` | y \\| z | [NEEDS VERIFICATION] | later |
"""


def adr(num="0001", title="Record things", status="Accepted", body="", extra=""):
    return f"# {num}. {title}\n\n**Status:** {status}\n**Date:** 2026-12-03\n{extra}\n## Context\nc\n\n{body}"


def parse(text, name="0001-x.md"):
    return dm.parse_adr(text, name)


# --- parsing -------------------------------------------------------------------------------------------------


def test_title_number_and_status():
    a = parse(adr("0007", "HTTP contract", "Accepted (maintainer, Q18)"), "0007-http.md")
    assert (a["number"], a["title"], a["status"]) == (
        "0007",
        "HTTP contract",
        "Accepted (maintainer, Q18)",
    )
    assert a["status_class"] == "accepted"


def test_date_ignores_continuation_text():
    text = adr(extra="").replace(
        "**Date:** 2026-12-03",
        "**Date:** 2026-11-25\n**Amended by** [0023](0023-x.md) (2026-11-26)",
    )
    assert parse(text)["date"] == "2026-11-25"


def test_colon_title_and_plain_status_line():
    text = "# 0016: SQLite busy handling\n\nStatus: Accepted. Partly superseded by [0020](0020-x.md): items 1\nDate: x\n"
    a = parse(text, "0016-b.md")
    assert a["title"] == "SQLite busy handling"
    assert a["status_class"] == "partial"


@pytest.mark.parametrize(
    "status,cls",
    [
        ("Proposed", "proposed"),
        ("Superseded by [0020](0020-x.md) (2026-11-25). Was: Accepted", "superseded"),
        ("Accepted; SQLite parts superseded by 0020", "partial"),
        ("Accepted (phase 3b)", "accepted"),
        ("Draft", "other"),
    ],
)
def test_status_classes(status, cls):
    assert parse(adr(status=status))["status_class"] == cls


def test_tradeoffs_table_rows_and_escaped_pipe():
    t = parse(adr(body=TABLE))["tradeoffs"]
    assert t["header"] == ["Chosen", "Rejected", "What we give up", "Revisit when"]
    assert t["rows"][0] == ["A", "B", "C", "D"]
    assert t["rows"][1][1] == "y | z"
    assert t["rows"][1][2] == "[NEEDS VERIFICATION]"
    assert len(t["rows"]) == 2


def test_tradeoffs_stops_at_next_heading_and_keeps_note():
    body = (
        TABLE.replace(
            "| A |", "Superseded by [0020](0020-x.md).\n\n| Chosen2 | Rejected | G | R |\n| A |"
        )
        + "\n## Alternatives considered\n| not | a | row | here |\n"
    )
    t = parse(adr(body=body))["tradeoffs"]
    assert "Superseded by" in t["note"]
    assert all("not" not in row for row in t["rows"])


def test_missing_tradeoffs_is_none():
    assert parse(adr(body="## Consequences\n- a\n"))["tradeoffs"] is None


# --- edges ---------------------------------------------------------------------------------------------------


def adrs(*pairs):
    return [parse(text, f"{num}-x.md") for num, text in pairs]


def edge_set(items):
    return {(e["src"], e["dst"], e["kind"], e["partial"]) for e in dm.extract_edges(items)}


def test_superseded_by_status_points_from_the_new_adr():
    items = adrs(
        ("0005", adr("0005", "Old", "Superseded by [0020](0020-x.md) (2026-11-25)")),
        ("0020", adr("0020", "New")),
    )
    assert ("0020", "0005", "supersedes", False) in edge_set(items)


def test_partial_supersede_is_flagged():
    items = adrs(
        ("0016", adr("0016", "Busy", "Accepted. Partly superseded by [0020](0020-x.md)")),
        ("0020", adr("0020", "New")),
    )
    assert ("0020", "0016", "supersedes", True) in edge_set(items)


def test_supersedes_header_and_body_note():
    items = adrs(
        (
            "0042",
            adr("0042", "Model", extra="**Supersedes:** the model line of [0039](0039-x.md).\n"),
        ),
        ("0039", adr("0039", "Pass 1")),
        ("0045", adr("0045", "Pin")),
        ("0029", adr("0029", "Tokens", body="(Superseded by [0045](0045-x.md), which pins it.)\n")),
    )
    e = edge_set(items)
    assert ("0042", "0039", "supersedes", True) in e
    assert ("0045", "0029", "supersedes", True) in e


def test_builds_on_header():
    items = adrs(
        ("0047", adr("0047", "Look", extra="**Builds on:** [0046](0046-x.md)\n")),
        ("0046", adr("0046", "Review")),
    )
    assert ("0047", "0046", "builds_on", False) in edge_set(items)


def test_in_text_links_and_adr_mentions_become_link_edges():
    items = adrs(
        (
            "0003",
            adr(
                "0003", "Keys", body="See [0012](0012-x.md) and ADR 0004. In 2026 and 1024 bytes.\n"
            ),
        ),
        ("0004", adr("0004", "Leases")),
        ("0012", adr("0012", "Ctx")),
    )
    e = edge_set(items)
    assert ("0003", "0012", "link", False) in e
    assert ("0003", "0004", "link", False) in e
    assert len(e) == 2  # the year and the byte count are not ADR numbers


def test_no_self_unknown_or_duplicate_edges():
    items = adrs(
        (
            "0003",
            adr(
                "0003",
                "Keys",
                body="[0003](0003-x.md) [0099](0099-x.md) [0004](0004-x.md) ADR 0004\n",
            ),
        ),
        ("0004", adr("0004", "L")),
    )
    edges = dm.extract_edges(items)
    assert [(e["src"], e["dst"]) for e in edges] == [("0003", "0004")]


def test_supersedes_wins_over_a_plain_link_for_the_same_pair():
    items = adrs(
        ("0005", adr("0005", "Old", "Superseded by [0020](0020-x.md)")),
        ("0020", adr("0020", "New", body="Replaces [0005](0005-x.md).\n")),
    )
    assert [(e["src"], e["dst"], e["kind"]) for e in dm.extract_edges(items)] == [
        ("0020", "0005", "supersedes")
    ]


# --- themes ---------------------------------------------------------------------------------------------------


def test_themes_use_the_first_decisions_section_that_links_the_adr():
    text = (
        "# Decisions\n## How decisions are made here\n[ADR 0001](adr/0001-a.md)\n"
        "## Security\n- [0002](adr/0002-b.md) and [0003](adr/0003-c.md)\n"
        "## Cost\n- [0003](adr/0003-c.md) [0004](adr/0004-d.md)\n"
    )
    themes = dm.parse_themes(text)
    assert themes == {"0002": "Security", "0003": "Security", "0004": "Cost"}


# --- rendering ------------------------------------------------------------------------------------------------


def sample():
    return adrs(
        ("0001", adr("0001", "First", body=TABLE)),
        (
            "0002",
            adr(
                "0002", "Second", "Proposed", extra="**Builds on:** [0001](0001-x.md)\n", body=TABLE
            ),
        ),
        ("0003", adr("0003", "Third", "Superseded by [0002](0002-x.md)")),
    )


def test_render_is_deterministic_and_input_order_independent():
    themes = {"0001": "Security", "0002": "Cost"}
    first = dm.render(sample(), themes)
    shuffled = sample()
    random.Random(4).shuffle(shuffled)
    assert dm.render(shuffled, themes) == first
    assert dm.render(sample(), themes) == first


def test_render_escapes_adr_text():
    evil = '<script>alert("t")</script>'
    items = adrs(
        (
            "0001",
            adr(
                "0001",
                evil,
                "Accepted <b>x</b>",
                body=TABLE.replace("| A |", "| <img src=x onerror=alert(1)> |"),
            ),
        )
    )
    html = dm.render(items, {"0001": evil})
    assert evil not in html
    assert "<img" not in html
    assert (
        "&lt;script&gt;alert(&quot;t&quot;)&lt;/script&gt;" in html
        or "&lt;script&gt;alert(&#x27;t&#x27;)" in html
    )
    assert html.count("<script") == 1  # only the page's own script
    assert "&lt;img src=x onerror=alert(1)&gt;" in html


def test_a_placeholder_in_an_adr_title_renders_literally():
    def page(title):
        return dm.render(adrs(("0001", adr("0001", title, "Accepted", body=TABLE))), {})

    assert page("Use {{DETAILS}} and {{SVG}}") == page("Use QQQ and WWW").replace(
        "QQQ", "{{DETAILS}}"
    ).replace("WWW", "{{SVG}}")


def test_render_shows_trade_offs_cells_and_marks_unverified_ones():
    html = dm.render(sample(), {})
    assert "What we give up" in html
    assert 'class="nv"' in html
    assert "<code>x</code>" in html


def test_render_is_self_contained_and_follows_the_color_scheme():
    html = dm.render(sample(), {})
    assert not re.search(r"https?://|<link\b|<img\b|\bsrc=|@import|url\((?!#)", html)
    assert "prefers-color-scheme: dark" in html
    assert "#b83a14" in html and "#f2794a" in html
    assert html.startswith("<!doctype html>")


def test_every_adr_is_a_node_and_edges_carry_their_ends():
    html = dm.render(sample(), {})
    for n in ("0001", "0002", "0003"):
        assert f'data-adr="{n}"' in html
    assert 'data-from="0002" data-to="0001"' in html
    assert 'data-from="0002" data-to="0003"' in html


# --- the repository ---------------------------------------------------------------------------------------------


def repo_adrs():
    return sorted((ROOT / "docs" / "adr").glob("[0-9][0-9][0-9][0-9]-*.md"))


def test_every_adr_in_the_repository_has_a_trade_offs_table():
    missing = []
    for path in repo_adrs():
        t = parse(path.read_text(encoding="utf-8"), path.name)["tradeoffs"]
        if (
            not t
            or not t["rows"]
            or t["header"] != ["Chosen", "Rejected", "What we give up", "Revisit when"]
        ):
            missing.append(path.name)
    assert missing == []
