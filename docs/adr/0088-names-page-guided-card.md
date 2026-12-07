# 0088: The names page asks one question at a time for the next name, and names can wait for later lines

**Status:** Accepted (maintainer, 2026-12-06: "approve")
**Date:** 2026-12-06

Changes the page of [ADR 0070](0070-names-page-game-wide-reveals.md) (groups of rows with their own buttons), replaces
the **Save, decide later** button of [ADR 0087](0087-save-undecided-names-and-a-strict-finder.md), and keeps the rules
of ADRs 0085-0087 (what is guarded, how names match, how moments are found). Spec:
[`2026-12-06-names-guided-card-design.md`](../superpowers/specs/2026-12-06-names-guided-card-design.md).

## Context

The maintainer's first real session on the names page (31 ch1 speakers) needed a walkthrough for nearly every action.
The worst case was More: an undecided name whose reveal is in a later chapter. The page asked "Is More a role?". The
action he needed (save without a moment) sat behind **Keep a name**, its button started disabled, a wrong line was
pre-selected, and none of it said why. The data model (a guarded name, the line it becomes usable from, the box text
before it) was right; the page made you know the model before you could use it.

## Decision

1. **A card at the top of the Names page** holds the next name to decide and asks four questions, one at a time:
   name or label; also an everyday word (only when the lowercase word occurs); the box text before the reveal; from
   which line descriptions may use it. Each answer saves when clicked. Back reopens the step before.
2. **Nothing is pre-selected** in step 4, and every question shows its evidence (the flag's reason, the lowercase
   count, the candidate lines).
3. **A name can wait for later lines**: "Not in the lines loaded yet" stores `waiting: {"said": n}` on the record row
   (written only when set; views never carry it). The server counts `said`; the page never sends it. It leaves the
   card and the to-decide count, and returns when the finder has more said-as-name candidates than `n`. A waiting name
   is an unset name: guarded everywhere (ADR 0085). A waiting name that talks in a chapter is written into that
   chapter's view guarded all chapter (`shown_from: null`) instead of withholding the view (maintainer, 2026-12-06).
4. **A table of every name** below the card shows results in plain columns (before the reveal, usable from), the
   "needs a look" reason in the row, and one Save per opened row with a count of unsaved changes.
5. The "Roles to confirm" group and ADR 0087's Save, decide later button are removed: step 1 and step 4 replace them.

## Consequences

- The queue's "Names · N to decide" counts only names on the card. With More waiting, today's count drops to 0 and
  the link reads "Names".
- A new record field (`waiting`) and three actions (`wait`, `unwait`, and `undecide` for the table's "back to
  undecided"; `decide` still refuses "unset"). Records and views without the field are byte-identical.
- A chapter no longer waits for a name the maintainer has marked as waiting; pass 2 runs with that name hidden all
  chapter. An undecided name that is not waiting and talks still withholds the view (ADR 0087).
- The card stays on one name until that name's last answer (`?decide=<row id>` on non-final answers). The pin stays
  in the URL while the URL carries it (a plain reload, a table save and a 409 refresh keep it) until a last answer
  clears it. The queue link never carries a pin.
- A name that comes back from waiting keeps its `waiting` field until a decision, so it too is written guarded
  rather than withholding a view.
- A waiting name revealed only at a sentence start with no comma, "!" or "?" never returns by itself (ADR 0087's
  accepted gap); the table's waiting filter keeps it findable.
- names.js grows: each step posts one action and the page reloads on the card, so the browser holds no decisions.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A card for the next name, a table for the rest | A separate decide page | Two views of the same rows to keep consistent; decided names are not on the card | The table is used more than the card |
| A card for the next name, a table for the rest | Steps inside the opened row | The card is a second place that holds the same row | Never: a job hidden in a list is how Save got lost |
| A card and a table | Keep the grouped rows, only relabel | More code than a relabel | Someone who knows the model is the only user |
| A `waiting` field on the record row | Waiting names stay on the card (no field) | One new optional field and three actions | Waiting names fail to return too often |
| The card's field keeps the site's input border | A darker border on this page only | The border is about 1.3:1 against the page, below WCAG 1.4.11's 3:1; the field is labelled, pre-filled and takes an ink border on focus | Resolved by [ADR 0089](0089-form-control-edges-meet-3-to-1.md): the site-wide `--field-edge` token (3:1 on both backgrounds, light and dark) is made |

## Alternatives considered

- **Auto-detect everyday-word names silently** (rejected in ADR 0086): step 2 instead *asks*, using the same
  evidence, so the choice stays visible and the maintainer's.
- **Store the card's current step**: rejected. The record cannot say whether step 1 or 3 was answered (most rows are
  already kind `name`, and keeping the box changes nothing), and a stored step can disagree with the record. Instead
  the card always opens at step 1, except that a reload after a save resumes at the next step for the same name, and
  it highlights each step's current value as its answer, so walking through is a few clicks; within one visit, Back
  and the steps done are kept in the page.
