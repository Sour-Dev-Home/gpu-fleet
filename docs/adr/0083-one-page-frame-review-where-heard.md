# 0083. One page frame for the review app; texts are marked reviewed where they are heard

**Status:** Accepted (the maintainer, 2026-12-05: option "A", "approve" for the bible mockup, "looks good. yes to both"
for the other pages, the listening-room review and the `S`/`E` keys)
**Date:** 2026-12-05
**Builds on:** [0047](0047-review-app-look-demo-and-browser-check.md) (the look). Spec:
`docs/superpowers/specs/2026-12-05-review-app-design-pass-design.md`.

## Context
Each review page was built on its own and found its own layout. The action that matters was not where the eye goes:
- the bible's Save was at the bottom of tall cards;
- the borders page's loudest button was Listen;
- a placed description (ADR 0080) was tested and correct, but the maintainer looked in the boxes and missed it.

Pass 2 texts were marked reviewed on the pass 2 page, away from where they are heard.

## Decision
- Every page is built with one `frame()` in `pages.py`, which has three parts:
  - a header with a status pill and the page's one primary action (accent) and its reason;
  - the work area;
  - a sticky rail with a server-computed To do list, help folded away, and rare settings folded away.
- Colour follows the design system:
  - the accent is for the next action and unsaved work;
  - red is for problems only;
  - Night film is for video, frames and timelines only.
- The listening room gets **Mark texts reviewed**, which sends the room's texts to the existing pass2-v2 `texts` action.
  The pass 2 page keeps its own save.
- The borders page adds `S` and `E` to set the start and end.
- A page change starts with a short design step and a mockup the maintainer approves (2026-12-05).

## Consequences
- Every page's primary action is in one place, so a new page (the pass 2 runner's screens, the names page) starts in
  the frame.
- The checks' selectors must survive the layout move. The spec makes keeping them a rule.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One frame, each page reworked inside it | Unify components only, keep layouts | A bigger diff, page by page | Never for layout; the frame can grow new slots |
| A string helper in `pages.py` | Jinja2 templates; web components | Templates' readability; a second rendering place | `pages.py` passes about 1,500 lines or pages need inheritance |
| Review texts where they are heard, through the existing action | A new "reviewed" endpoint; review only on the pass 2 page | Two buttons that do the same thing | The two pages merge |

## Alternatives considered
- **Consistency only (option B):** faster, but the "next action is not where you look" problem stays.
- **A React or Preact front end:** a build step and a dependency tree for a single-user local tool. Server-rendered HTML
  plus small JS already covers it.
