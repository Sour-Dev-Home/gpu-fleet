# 0091: fleet-review gets a canonical component set, an inventory page, a design-rules skill and a consistency check

**Status:** Accepted (2026-12-07)
**Date:** 2026-12-07

Amends the look of [ADR 0047](0047-review-app-look-demo-and-browser-check.md) (one stylesheet, no written component
rules). Builds on [ADR 0083](0083-one-page-frame-review-where-heard.md) (page frame),
[ADR 0084](0084-narrow-screens-work-first.md) (work first), [ADR 0088](0088-names-page-guided-card.md) (names card) and
[ADR 0089](0089-form-control-edges-meet-3-to-1.md) (`--field-edge`). Design:
[spec](../superpowers/specs/2026-12-07-design-system-design.md).

## Context

ADR 0047 set the review app's look as tokens in one stylesheet, and each page since has added its own variants. A
census of every page in the demo (8 pages, both themes, 1440 and 900 wide) found 115 component variants, 24 drift cases
with no stated reason, control heights from 33 to 58px, `--accent` carrying 14 meanings, and 7 contrast failures. The
maintainer called the result "inconsistent" and "jank", and said the tags don't tell him what he needs to know.
Per-page audits fix one page (the bible audit, ADR 0089) but leave nothing the next page can be checked against.

## Decision

1. **A canonical set** (the spec's "The canonical set"): one 40px control height; four button kinds plus the segmented
   choice and the image button; one pill with four kinds (`todo`, `ok`, `bad`, `stale`); one field box; list row,
   current row, work card, reference panel, stage panel, frame tile, note and empty state; one caps label. Today's
   variants fold into these. Added by ADR 0092: the progress bar (`.progress-bar`, 6px), the chapter-position bar
   (`.posbar`, 8px) and the leftover player (`.lplayer`), each with an inventory row.
2. **One meaning per colour.** `--accent` means "act here": the primary fill, the focus outline, links, and the one
   card that holds the next action. Every other use moves to the token of its meaning (the spec's colour table).
   `--neighbour` is renamed `--event`; `--low` is deleted; a new `--step--2` and `--on-conflict` are added.
3. **Glyphs always with a word**, from a fixed list; no emoji.
4. **An inventory page**, `/styleguide`, registered only by `fleet-review demo`. It is built from the same `pages.py`
   helpers and `review.css` as the pages, shows every canonical component in every state with its measured size and
   token names, and has a drift section that renders today's variants beside their replacements until the pages are
   migrated.
5. **A project skill**, `.claude/skills/fleet-design/SKILL.md`: the maintainer's eight rules as leading words, a
   pointer to the inventory page and the tokens for values, and five steps for any page change (census, mock up,
   critique, approval, build).
6. **A browser check**, `review/tools/design-check.mjs`, in `check.sh` and CI: it fails when two controls of one kind
   differ in size, a token is used outside its meaning, more than one primary is enabled, a disabled control has no
   reason, a decision is pre-selected, motion ignores `prefers-reduced-motion`, or contrast falls below AA. Open drift
   cases are allowlisted from the same list the inventory's drift section shows.
7. **Migration order:** the foundation, then the AA failures, then the queue, the story bible, and the rest, one PR per
   page.

## Amendments

- **2026-12-16, [ADR 0111](0111-claude-usage-rings-on-the-pipeline-page.md) (Proposed):** one new component kind, the
  **usage ring** (`.pl-use figure`: a 72 px ring, a short number inside, a name and a small line beside it). Its
  near-the-limit state uses `--fleet-conflict`, the existing meaning of a problem. It is in the inventory under "Rows,
  cards and callouts" and appears only on the Pipeline page's two Claude steps.

## Consequences

- A new component or colour meaning needs an amendment to this ADR and an inventory entry before a page uses it.
- Every page changes look as it is migrated; the first PR changes none.
- The check starts with 24 allowlisted drift cases and fails on a stale one, so the list only shrinks.
- Concept work for the queue and the bible arranges canonical components rather than inventing new ones.
- The real app (`fleet-review serve`) gains no route.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Our own canonical set in `review.css`, kept by a check | A third-party component library | Ready-made, tested widgets; we maintain every component ourselves | The app needs a widget we cannot build accessibly in a page of CSS and JS (a date picker, a virtualised table) |
| A shared set plus an inventory page and a check | Per-page audits only | Speed on the first page: the foundation PR changes nothing visible | The app shrinks to one or two pages |
| An inventory route in the demo, built by `pages.py` | Storybook | Its addons (controls panel, visual regression service) and a familiar tool for the portfolio | The UI moves to a JS framework with a build step |
| `/styleguide` only under `fleet-review demo` | The route in every mode | Seeing the inventory beside real data in one run | The maintainer needs it while reviewing real scenes |
| `--accent` = "act here" only | Keeping accent for state (selected, unsaved, error) | The strongest colour no longer flags state; state relies on ink, pills and words | Users miss a state change that only the accent caught |

## Alternatives considered

- **A third-party component library** (for example a web-component kit). It needs a download or a build step, which
  ADR 0046/0047 rule out (nothing from the network, no build), and it brings its own look, which would replace ADR
  0047's instead of tidying it.
- **Per-page audits only.** The bible audit shows they find real bugs, but each fixes one page against no shared
  reference; the census's 24 drift cases came from exactly that. Audits stay, as step 1 of the skill.
- **Storybook.** It needs a Node build toolchain and its own server, and its stories would be hand-written copies of
  markup that `pages.py` produces in Python; the copies would drift from the pages they document, the problem this ADR
  addresses.
