# 0087: Save an undecided name without its decision, and a strict moment finder for marked names

**Status:** Accepted (maintainer, 2026-12-06)
**Date:** 2026-12-06

Amends [ADR 0070](0070-names-page-game-wide-reveals.md) (an undecided row saved its box and forms only with its
decision) and follows [ADR 0086](0086-exact-case-names-for-ordinary-words.md) (exact-case names).

## Context

ADR 0086 added the "Also an ordinary word" checkbox for More, a character whose name is also an ordinary English word.
The maintainer's first use of it found two gaps on the names page:

- **The box could not be saved on More's row.** More is undecided: his reveal is in a later chapter, so no moment in
  the captured chapters is right. An undecided name row had only "Known from here" and "Never in the game", and
  `names.apply` refused an "edit" on it (ADR 0070: "an undecided row saves its box and forms with its decision"). So
  the box, the forms and the new checkbox could only be saved by picking a moment, which for More would be a wrong one.
- **The moment finder still offered sentence starts.** The finder (`namecands.candidates`, `SaidIndex`) uses the
  guard's matcher, `pass2rules._names_in`, with the exact-case set. For a marked name a sentence-start "More soldiers
  arrive!" still counts. That is right for a guard (fail closed) and wrong for a finder: it offers, and may pre-pick,
  a spoiler-early reveal moment.

## Decision

- **Save, decide later.** An undecided name row (kind name, `known_from` "unset") gets a third button, "Save, decide
  later", disabled until a field changes (like a decided row's Save). It is also in the hidden "Keep a name" buttons of
  a proposed role. It sends action "edit": the box, the forms and `exact_case`, the same fields "edit" saves on a
  decided row (kind stays its own action). `names.apply` now accepts "edit" on any row.
- **What the save leaves alone.** `known_from` stays "unset" and `decided_by` is not touched, as on every other
  "edit". The row stays in the Undecided group, the queue still counts it, chapter views still guard it in every
  chapter (ADR 0085) and a chapter where it talks still waits for its decision. The change is one log row (action
  "edit"), with Undo, like any edit.
- **A strict finder for marked names.** For a speaker whose row has `exact_case`, a "someone says it" candidate must
  also pass `namecands._said_as_name(text, form)` for one of its forms: case-sensitive, whole word, and at a sentence
  start only when called out (followed by ",", "!" or "?"). The default pick follows, since it is the first candidate.
  When no candidate is left (and the speaker never talks), "Known from here: no moment found" shows, disabled.
- Only the finder changes. The guards (`pass2rules`, the worker's `rules.py`), the bible checks, the views' "said
  here" and `propose_role` keep their rules.

## Consequences

- The maintainer can mark More, and fix his box and forms, without dating his reveal.
- A row can hold edits with no decision. It stays visible: the Undecided filter, the header pill and the chapter's
  "waits for" count all still list it.
- "He needs more time.", "More soldiers arrive!" and "More is here." are no longer offered as More's reveal; "More,
  wait!" and "Ask More about it." are. A real reveal that opens a sentence without a call-out ("More is my name.")
  is not offered either; the maintainer then has no candidate and leaves the row undecided, which is the safe side.
- Unmarked names (Wren, say) keep the finder exactly as it was.
- The "their first line" candidate is unchanged: it is where the speaker first talks, not a match on the name.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Save, decide later: "edit" on an undecided row, no decision | Keep ADR 0070's rule (save only with a decision) | A row can hold edits and still be undecided; the queue count keeps it in view | Undecided rows with edits pile up and the queue stops being read |
| An explicit button, disabled until a change | Save on checkbox change, with no button | One more click | Never: an implicit save is surprising, and no other field saves itself |
| The strict rule only for marked names | The strict rule for every name | Unmarked names still offer a sentence-start line ("Wren steps out.") | A sentence-start reveal is picked wrongly for an unmarked name |
| The strict rule only in the finder | No change | A sentence-start reveal of a marked name is never offered; the maintainer finds it by hand | The maintainer misses such a moment |

Why save without a decision is safe: "unset" is guarded everywhere (ADR 0085), and the save does not set
`known_from` or `decided_by`, so no guard, view or role proposal sees a different decision state. Why keep ADR 0070's
rule out: for More it blocks the checkbox entirely, since any moment chosen to save it would be wrong. Why not the
strict rule for every name: it would change the finder for names like Wren that work today, which is out of scope
here.

## Alternatives considered

- **Keep ADR 0070's rule:** simplest, but the checkbox cannot be saved on the row it was built for.
- **Implicit save when the checkbox changes:** no new button, but surprising and unlike the box and forms.
- **Strict finder for every name:** one rule everywhere, but it changes an existing finder that works.
- **No finder change:** offers "More soldiers arrive!" as a reveal, and may pre-pick it.
