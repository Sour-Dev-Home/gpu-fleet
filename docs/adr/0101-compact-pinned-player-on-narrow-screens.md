# 0101. A compact player pinned to the top on narrow screens

**Status:** Proposed (approved in the scene editor mockup by the maintainer 2026-12-09)
**Amends:** [0091](0091-fleet-review-design-system-inventory-and-rules.md) (a new canonical layout)

## Context

The listening room and the new scene editor ([0100](0100-scene-editor-and-hand-made-pass2.md)) put a sticky player
beside the script. Under 62rem the layout stacks: the player becomes full width and scrolls away, so "Play span" in
the scene editor plays about 450 px above the entry being edited, out of sight. The canonical set has no layout for a
player that stays in view on narrow screens.

## Decision

Under 62rem a page with a player pins a compact player to the top of the viewport: the video at a reduced height, its
transport and the current entry's label, above the work (rule 5, work first). It joins the inventory page as a
canonical layout with its token values; the scene editor uses it first, and the listening room may adopt it.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A compact pinned player | The full player scrolling away (today) | Some vertical space on small screens | Pages need more of the screen for text |
| One canonical layout | A per-page fix | An ADR and an inventory entry before use | — |
