# 0084: On narrow screens the work comes first, the rail below

**Status:** Accepted (the maintainer, 2026-12-06: "Work first, rail below"). Supersedes the narrow-screen order in
[0083](0083-one-page-frame-review-where-heard.md); the rest of 0083 stands.
**Date:** 2026-12-06

## Context

ADR 0083 and its spec put the rail (To do, links, help) above the work area under 900 px. The UI review of the
finished design pass (captures at 900 px) found that this pushes the main thing off the first screen: on the borders
page the video starts at about y 665 of 900, and on the chapter page the scene band starts at about y 830.

## Decision

Under 900 px the header (with its one primary action) stays on top, then the work area, then the rail. The header
still becomes one column. Wide screens are unchanged.

## Consequences

- The video, chapter band, cards or room are visible without scrolling on a narrow window.
- The To do list is no longer the first thing seen on a narrow window. The header's status and primary action still
  are, and they say what to do next.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Work first, rail below | Rail first (0083); rail first but folded to one line | The To do list is below the fold on narrow windows | Review happens mostly on a narrow window and the To do list gets missed |

## Alternatives considered

- **Rail first (0083 as written):** the To do list is seen first, but the work it points to starts below the fold.
- **Rail first, folded to "To do (N)":** keeps the order with little height, but adds a click to read the list.
