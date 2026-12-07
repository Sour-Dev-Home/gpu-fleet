# Names page: a guided card for the next name, a plain table for the rest

**Date:** 2026-12-06 · **ADR:** [0088](../../adr/0088-names-page-guided-card.md) (Accepted) · **Builds on:** ADR 0070
(the names page), 0083 (the page frame), 0085 (guard every unrevealed name), 0086 (exact-case names), 0087 (save an
undecided name)

**Approved by the maintainer, 2026-12-06:**
- Option C: a guided flow for names still to decide, and a clearer table for names already decided.
- The flow is **a card at the top of the Names page** (option A of three placements).
- The four steps, in that order, with step 4 worded "From which line may descriptions use …?"; other spellings stay a
  link, not a step.
- After "Not in the lines loaded yet", a name **waits**: it leaves the card until a newly loaded table says it as a
  name (option a).
- The table layout (columns, "needs a look" reasons, one Save per open row).
- **Design step before code:** high-fidelity mockups in the design system are approved before any implementation.
  The brainstorm wireframes' look (for example black text on a grey input) is **not** the target.

**Spec approved 2026-12-06. Mockups approved 2026-12-06** (invented data except More; the app's own `review.css` and
fonts): https://claude.ai/artifact/N9Gkm6187BJXnZuG4oMJ92. Build note from the mockups (corrected during the build):
the design system flagged the green `done` pill at ~4.4:1, but `--done` was already `#386f44`, which passes 4.5:1; no
colour change was needed, and a contrast test now pins every pill.

**Implementation plan:** [2026-12-06-names-guided-card.md](../plans/2026-12-06-names-guided-card.md) (its "Choices"
section records where it settled what this spec left open: the `undecide` action, the server-side `said` count, and
the step resumed after a save's reload). Rulings made during the build: a waiting name that talks in a chapter is
written guarded all chapter (see Non-goals); the card stays on one name until its last answer (see The card).

**Wireframes** (local only, not committed): `.superpowers/brainstorm/995-1796597062/content/` (`flow-placement.html`,
`card-steps.html`, `table.html`).

## Why
The maintainer's first real session on the names page (31 ch1 speakers, one of them More) needed a walkthrough for
almost every action:
1. **Save, decide later** was hidden until **Keep a name** was clicked: the page asked "Is More a role?" and the real
   action sat behind it.
2. Buttons start greyed out with no reason given.
3. Closed rows hide their controls, so the browser's find could not locate the button.
4. A wrong line was pre-selected for the reveal and could not be cleared; nothing said a pick saves nothing until
   clicked.
5. More was flagged as a possible role with no reason shown.
6. "Forms, one per line" and Name vs Role needed explaining.
7. Three buttons (Known from here, Never in the game, Save, decide later) save different things, and the page did not
   say which.

The model behind the page (a guarded name, a line it becomes usable from, a box text before it) is right. The page
makes you know that model before you can use it.

## Goals
1. **The next decision is the first thing on the page**, as one plain question at a time.
2. **Every question says why it is asked** (the evidence: the flag's reason, the lowercase count, the candidate line).
3. **Every answer saves when you click it**, and no button is shown disabled without a reason next to it.
4. **Nothing is selected for you.** The reveal line is chosen by a click, never pre-picked.
5. **Already-decided names read as results**: what descriptions say before the reveal, and from which line the name is
   usable.

## Non-goals
- No change to the guard, the bible checks, pass 2, or the chapter views' format, beyond the one new record field
  below (which the views never carry); except: a waiting name that talks in a chapter is written into that chapter's
  view guarded all chapter (`shown_from: null`) instead of withholding the view (maintainer, 2026-12-06). An
  undecided name that is not waiting and talks still withholds the view (ADR 0087).
- No change to how candidates are found (ADR 0086/0087 rules stay).
- No other page changes. The queue link keeps its place; only its count's meaning changes (below).

## The card
Shown at the top of `/names`, inside the ADR 0083 frame's work area, above the table. It holds the **next name to
decide**: an undecided name row that is not waiting, in the order of the first line that speaks or says it (today's
undecided sort). When there is none, the card shrinks to one line: "Nothing to decide" plus, if any, "N waiting for
later lines" linking to that table filter.

**The card stays on one name until that name's last answer.** A non-final answer redraws with `?decide=<row id>`; the
pin lasts while the URL carries it (a plain reload, a table save and a 409 refresh keep it) until a last answer clears
it, so an abandoned walk keeps its name on the card in that tab. The queue link never carries a pin.
The usual order picks the next name only when a walk starts or finishes (a step-2 answer can move a name's first line
later, which would otherwise make the card jump to another name). `card_rows` is ordered by `next_key` alone.

The card header: "To decide: i of n · <speaker>", and the steps done (1 ✓ · 2 ✓ …). **Back** reopens the step before;
answering it again overwrites the earlier answer.

**The step is not stored.** The record cannot tell whether step 1 or 3 was answered (most rows are already kind
`name`; keeping the box changes nothing). The card always opens at step 1, and each step shows the row's **current
value as the highlighted answer** (step 1: "A name" when kind is name; step 2: the current `exact_case`; step 3: the
current box), so walking through an already-set name is three quick clicks. Within one visit the page keeps the steps
done and Back; a reload starts at step 1 again, except the reload that follows a save, which resumes at the next step
for the same name. Step 4 is the exception to highlighting: no line is ever pre-selected.

### Step 1: name or label?
"Is "<box text>" one person's name, or a label anyone could have?"
- Reason line: from `propose_role` when it holds ("The text box shows "More" from his first line, and nobody in the
  loaded script calls him by it"), else "Names stay hidden until a line reveals them; labels are shown from the start."
- **A name: hide it until it's revealed** → kind `name` (action `kind`). Next step.
- **A label: show it from the start** → kind `role` (action `kind`). The card is done for this name.

This step replaces the "Roles to confirm" group and its Confirm role / Keep a name buttons.

### Step 2: also an everyday word? (conditional)
Shown only when the speaker or a form occurs, whole word, **in a spelling other than its own** in the loaded script
(case-insensitive match minus exact match). Otherwise skipped, and `exact_case` is left as it is.
- "<lowercase> is also an everyday word. Treat only "<Name>" with a capital as their name?"
- Reason line: "Found in lowercase in N lines, e.g. …" with one short example. The example is a few words around the
  match and stays on the maintainer's machine like every page (derived text is never committed).
- **Yes, capital "<Name>" only** → `exact_case: true` (action `edit`). **No, any spelling** → `exact_case` removed.

### Step 3: the box text before the reveal
"Until then, what does the text box call <them>?", one text field pre-filled with the row's `box`.
- **Keep "<box>"** (the button's label follows the field) → action `edit` with `box`. Enter does the same.
- Pronoun in the question is "them" (no gender is inferred).

### Step 4: from which line?
"From which line may descriptions use "<Name>"?"
- The candidates (said-as-name lines, then "their first line" if it applies) as rows with time, scene and Play, as
  today's candidate list, but **none selected**. Clicking a row selects it; **From this line** (disabled with "pick a
  line above" next to it until one is selected) → action `decide` with that moment.
- **Not in the lines loaded yet** → the name **waits** (below). Always enabled.
- **Never: never named** → action `decide` with `known_from: null`. Always enabled.
- When there is no candidate: "No line in the loaded script says it as a name." in place of the list, and From this
  line is not shown.
- **Other spellings…** link opens the forms field in place (one per line, with the existing shared-form warnings) and
  its own **Save spellings**.

## Waiting for later lines
A new optional record field on a speaker row:

```json
"waiting": {"said": 0}
```

- Written by a new action `wait` on an undecided name row (`kind: name`, `known_from: "unset"`). `said` is the number
  of said-as-name candidates the finder had at that moment (usually 0).
- Removed by any `decide`, by `kind` set to `role`, and by the action `unwait` (the table's "Decide now").
- Like `exact_case`, written only when present, so existing records and views are byte-identical; views never carry it
  (a waiting name is an unset name: guarded in every chapter, ADR 0085).
- **A waiting name returns to the card** when the finder now has **more** said-as-name candidates than `said`: a newly
  loaded table says it as a name. The field stays until a decision is made; the card's selection is computed, not
  stored.
- **Counts:** the queue link "Names · N to decide" and the card's n count undecided rows that are not waiting (or that
  have returned). Waiting names are listed under the table's "waiting for later lines" filter.

ADR 0087's **Save, decide later** button is removed: step 4's choice replaces it, and the table's Save covers edits.

## The table
Below the card. One row per speaker, all of them, with filters: all · names · labels · waiting for later lines ·
needs a look.

| Column | Shows |
|---|---|
| Name | speaker; "Aa" with a tooltip when `exact_case` |
| Kind | name / label |
| Before the reveal | the box text; "-" for a label |
| Usable from | the line (chapter · event · time), "from the start", "never", "waiting for later lines", or "to decide" |
| (note) | "needs a look: <reason>" from `check_reason` (today's check group), with **Looks right: keep it** |

An opened row shows every field with its label, always visible (no hidden spans):
- Kind, with "make it a label" / "make it a name".
- Before the reveal; other spellings; capital only (with the lowercase count from step 2's rule, or "not an everyday
  word in the script (0 lines)").
- Usable from, with **choose another line** (the step 4 list, inline) and **back to undecided** (clears `known_from`
  to unset; it goes back to the card).
- **One Save changes** button. Next to it: "N changes not saved", or "No changes" while it is disabled.

The protagonist row keeps its fixed forms and disabled fields, with the existing hint.

## Server: `names.py`, `namecands.py`, `pages.py`, `app.py`
- `names.apply`: actions `wait`, `unwait` and `undecide` (the table's "back to undecided"); `waiting` validated as
  `{"said": int >= 0}`, only on undecided name rows; removed on decide/kind-to-role/unwait. `_row_ok` accepts it. The
  change log records `wait`/`unwait`/`undecide` like the others. `/api/names` counts `said` itself
  (`namecands.said_count`); a page's number is ignored.
- `namecands`: the row dict gains `waiting`, `returned` (candidates > said), `lowercase` (count and one example) for
  step 2 and the table. The groups become: `card` (undecided, not waiting or returned), `waiting`, `check`, `decided`;
  `role?` is gone (its reason feeds step 1).
- `pages.py`: the card and the new table replace today's names body, inside the ADR 0083 frame. The rail's To do lists
  "1 to decide" (links to the card) and "N need a look" (links to the filter).
- `app.py` `names_todo` counts the card's names.

## Client: `static/names.js`
- Each step's buttons post one action; the page reloads on the card (as it does after every save) and resumes at the
  next step for the same name. An answer that is already the row's value posts nothing and moves on.
- Back is client-side: it shows the previous step with the saved answer selected.
- The table's open row tracks dirty fields for the "N changes not saved" count.
- Keyboard: every step's buttons are reachable by Tab; Enter submits step 3; focus moves to the next step's question.

## Design step (before any code)
High-fidelity mockups in the design system (ADR 0047 look, ADR 0083 frame) with invented data:
1. the card at each step (1-4), with and without candidates, and the "Nothing to decide" state;
2. the table with each filter and an opened row, in the dirty and clean states;
3. narrow screen (ADR 0084: work first).
Fields use the system's input style and colours (the wireframes' black-on-grey field is not the target), with
text contrast checked to WCAG AA. The field's border is the one known gap: about 1.3:1 against the page, below WCAG
1.4.11's 3:1 for a control's edge. It is kept to match the site's other inputs; a site-wide field-border token is a
follow-up (ADR 0088, Trade-offs). Mockups are published as private artifacts and approved by the maintainer before the
implementation plan is written.

## Verification
- **Python (each test red without the change):** `wait`/`unwait`/decide clearing `waiting`; `returned` when
  candidates grow; counts exclude waiting; step 2's lowercase count (match minus exact match); record and views
  byte-identical without the field; the card picks the right next name; the protagonist row is unchanged.
- **Browser (`names-check.mjs`):** walk a name through steps 1-4 with invented data; Back changes an answer; wait
  takes it off the card and the queue count; a table edit shows "1 change not saved" and saves; no button is disabled
  without a reason next to it; nothing is pre-selected in step 4.
- Mutation checks on the return rule and the counts. `check.sh` in full. A ui-reviewer pass is not available for this
  project (its Playwright MCP is configured elsewhere); the capture script makes before/after screenshots for the PR.

## Order
1. Mockups (design step), approved.
2. Implementation plan (writing-plans), approved, with its execution method.
3. One PR, held for the maintainer, with ADR 0088 and a learning-log entry.

## Risks
- **The card hides the wider picture.** Mitigated by the table directly below and the counts in the card header.
- **A waiting name never returns** if a later table reveals it only at a sentence start with no comma, "!" or "?"
  (ADR 0087's accepted gap). The table's waiting filter keeps it findable.
- **More logic in names.js.** Keep each step's state server-side and redraw from the server's answer, so the browser
  holds no decisions.
