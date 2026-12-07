---
name: fleet-design
description: Design rules for fleet-review's UI. Use before changing what a review-app page shows (review.css, pages.py markup, static/*.js that draws), mocking up a page, or reviewing a UI change.
---

# fleet-review design rules

The **canonical set** lives in two places: the inventory page (`fleet-review demo`, then `/styleguide`) and the tokens
in `review/src/fleet_review/static/review.css`. Read values there; this skill holds the rules. The why, the colour and
glyph tables and the migration order are in `docs/superpowers/specs/2026-12-07-design-system-design.md` and ADR 0091.

## Rules

1. **One primary.** At most one enabled `.btn.p` per screen; it follows the state.
2. **Act, then confirm.** The click does the thing; a toast confirms it, with **Undo** when it can be undone. Explain
   before the click only when the action is hard to undo. Delete any line that says what a button will do ("Save
   keeps it"). Long explanations go in the closed "How this page works" fold.
3. **Reason beside every disabled control**, visible and linked with `aria-describedby`: one short line that states
   the blocker ("Start must be before end."), shown only while the control is disabled.
4. **Nothing pre-selected.** A decision starts empty; only a view filter shows its current value, and a saved answer
   (from the server) shows as pressed with `data-saved`.
5. **Work first** on narrow screens (ADR 0084): the header, then the work, then the rail.
6. **AA contrast**: text 4.5:1, control edges 3:1 (`--field-edge`), in both themes and on the stage.
7. **One meaning, said once**: one colour per meaning (the spec's colour table), one of colour, pill or sentence per
   fact, and a tag only when it changes what the user does next.
8. **Calm motion**: durations from `--dur`/`--dur-fast` (zero under `prefers-reduced-motion`), no pulse or flash, and
   every state readable in greyscale.
9. **Only what's needed to act.** Put anything only occasionally useful behind a closed fold or a link, or drop it: internal ids, raw log text, counts nobody acts on.
10. **Canonical only**: every control is a canonical kind at its canonical size. A new kind or a new meaning needs an
   ADR that amends 0091 and an inventory entry first.

## Steps for any page change

1. **Census the page.** Open it in the demo at 1440 and 900, light and dark; list every component, its kind, and each
   rule it breaks. Done when every visible control is named as a canonical kind or a drift id.
2. **Mock up in the canonical set**, with invented data and the real `review.css`. Done when the mockup uses no value
   absent from the inventory page.
3. **Screenshot and critique** both themes and both widths against rules 1-10, one line per rule. Done when every rule
   has a pass or a fix.
4. **Get the maintainer's approval** of the mockup (a private artifact). Done when the maintainer has said yes.
5. **Build**, then delete the page's entries from `styleguide.DRIFT` and run `node review/tools/design-check.mjs`.
   Done when the check passes with the shorter allowlist.
