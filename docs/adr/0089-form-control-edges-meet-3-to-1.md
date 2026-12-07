# 0089: Form-control borders get their own token and meet 3:1

**Status:** Accepted (maintainer, 2026-12-06: "approve both")
**Date:** 2026-12-06

Amends the look of [ADR 0047](0047-review-app-look-demo-and-browser-check.md) (one soft rule colour for every border)
and resolves the field-border trade-off recorded in [ADR 0088](0088-names-page-guided-card.md).

## Context

The review app drew every border, dividers and form fields alike, in `--rule-soft` (light `#d8d1c2`, dark `#3a352b`).
That is right for a divider: it should be quiet. For a text field it is too quiet. Against `--raised` the light value
is 1.42:1 and the dark value is 1.37:1. WCAG 1.4.11 (Non-text Contrast) asks 3:1 for the parts of a control needed to
find it, and for a text box that is its edge. ADR 0088 noticed this on the names card and left it, with a promise to
make a site-wide token. This is that token.

## Decision

1. **A new token, `--field-edge`**, used for the border of anything the user types into or chooses from, and nothing
   else. Light `#857d70`, dark `#7a7263`.
2. **`--rule-soft` stays as it is**, for dividers, card outlines, table rules and decoration.
3. Seven of the 34 `--rule-soft` uses are switched: `textarea`, `.bible input.label`, `.filters input[type=search]`,
   `.ncard .field`, `.nrow .fields input.box` and `textarea.forms` (one rule), the clickable candidate card `.cand`
   (a choice control), and the outer edge of the `.seg` filter group. The other 27 stay on `--rule-soft`: dividers,
   card outlines, table rules, SVG fills and strokes, and the `.seg` inner separators (each button's label and the
   outer edge already mark that control). Buttons and `select` already use `--rule`.
4. Two tests pin it: the token is at least 3:1 against `--raised` and `--paper` in both themes, and every rule that
   borders an input or textarea uses it.

| Token | On `--raised` | On `--paper` |
|---|---|---|
| light `--field-edge` `#857d70` | 3.80 | 3.54 |
| dark `--field-edge` `#7a7263` | 3.50 | 3.84 |

## Consequences

- Fields look more defined on every page. Dividers do not change.
- A new field style must use `--field-edge`; the rule test fails otherwise.
- The change also fixes two guarded-save details of the names page (buttons come back in the state the page says now,
  not the state before the save; the card's shared-form box goes through the same guard). They need no decision.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A separate `--field-edge` token | Darken `--rule-soft` for everything | A second border colour to keep in step with the palette | The palette is redone, or more than two border roles appear |
| A site-wide change to every field | The darker border on the names card only | The look of the older pages changes with no per-page review | Someone finds a field that now looks heavy next to its page |
| The lightest values that reach 3:1 on both backgrounds | A darker edge with more margin | A thin margin: 3.50 is the lowest, and a palette change can drop it below 3 | A background token changes; the contrast test then fails |

## Alternatives considered

- **Darken `--rule-soft`.** Every table rule and divider would get heavier, and the quiet look of ADR 0047 would go.
- **A box-shadow or outline on fields.** The border is what the browser and the test can read; a shadow hides the same
  problem.
