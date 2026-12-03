# 0049. Every ADR carries a Trade-offs table; the decision map is generated from the ADRs

**Status:** Accepted (2026-12-03)
**Date:** 2026-12-03
**Builds on:** [0001](0001-record-decisions.md)

## Context
ADR 0001 says what was decided and why, but the cost of each choice sits in prose (Consequences, Alternatives
considered), where it is hard to scan and easy to omit. The maintainer decided on 2026-12-03 that every decision
must state its trade-offs, past ones included: they matter when deciding again and for the portfolio. With 47
decisions, the links between them (supersedes, builds on) are also hard to see in a list.

## Decision
- Every ADR has a `## Trade-offs` section: a table with the columns `Chosen | Rejected | What we give up | Revisit
  when`, one to four rows. Rows come from the ADR's own text, the decision log, the specs and the code. A cost
  that no source supports is written as `[NEEDS VERIFICATION]` rather than guessed. A superseded ADR keeps one row
  and points to the ADR that replaced it. ADRs 0001-0047 were backfilled on this date; the template in
  `docs/adr/README.md` now lists the section.
- `scripts/decision_map.py` (standard library only) parses `docs/adr/*.md` and writes `docs/decision-map.html`: a
  self-contained, offline page with one node per ADR (number, title, status, theme from `docs/decisions.md`),
  edges for "supersedes", "builds on" and links in the text, and the Trade-offs table shown when a node is clicked.
  The page is generated on demand (`uv run --no-project python scripts/decision_map.py`), git-ignored and never
  committed or edited by hand.

## Consequences
- A few minutes more per ADR, and the backfilled rows are only as good as the text they came from: many "Revisit
  when" cells are `[NEEDS VERIFICATION]` until the maintainer fills them in.
- The map cannot drift from the ADRs, because it is built from them. It depends on the ADR header format
  (`**Status:**`, a `# NNNN.` title, a `## Trade-offs` heading); a malformed ADR shows as a node with missing fields.
- There is no ready copy of the map in the repository: whoever needs it (the portfolio, for one) runs the script.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A table in every ADR | Trade-offs left in the Consequences prose | A few minutes per ADR, and a rigid format that can force a thin row | Rows are mostly `[NEEDS VERIFICATION]` after a review pass |
| A map generated from the ADRs | A hand-maintained diagram | The parser depends on the ADR header format; the layout is simple, not designed | The ADR format changes |
| A stdlib-only script writing one static HTML file | A docs-site generator (a dependency, a build step, a hosting question) | No search, no theming system, no navigation beyond the map | The ADRs outgrow one page |
| The page generated on demand | Committing the generated page | No ready copy in the repository for the portfolio | The portfolio needs a stable published copy |

## Alternatives considered
- **A hand-maintained diagram:** it drifts from the ADRs the first time one changes, and nothing flags it.
- **A docs-site generator:** a dependency, a build step and a hosting question, for one page.
- **Committing the generated page:** rejected. Every parallel ADR branch would conflict on it, and GitHub shows
  `.html` as source, not as a page.
