# 0086: Exact-case names for names that are ordinary words

**Status:** Proposed (design approved by the maintainer, 2026-12-06; awaiting approval of this record)
**Date:** 2026-12-06

## Context

One character is called "More". Every name check in the review app shares one matcher, `pass2rules._names_in`: whole
word and case-blind, so "Wren" also catches "wren said". For "More" that turns every ordinary "more" into the name.
It has four callers, and each one goes wrong:

- **pass 2's guard** (`validate_answer`, the room's `check`): any description with the word "more" is refused as naming
  More before the reveal. That is noise, on the safe side.
- **the bible checks** (`bible.problems`, the label suggestions): the same noise on bible labels and texts.
- **the names view** (`names.chapter_view`): More counts as "said" in any chapter with the word "more", so the view
  lists More where nothing names them.
- **the moment finder** (`namecands.candidates`, `SaidIndex`): the names page proposes "known from here" moments where
  someone says the name. For More it proposes, and by default pre-picks, the first line that holds the word "more".
  A maintainer who accepts the default dates the reveal too early, and every later guard then lets pass 2 name More
  before the game does: a spoiler risk, not just noise.

## Decision

A names record row may carry `"exact_case": true` ("Also an ordinary word: count only this exact spelling", a
checkbox under Forms on the names page). For a marked speaker, the speaker name and all its forms match
case-sensitively, whole word, with the same word boundaries; every other name stays case-blind.

- The field is written only when true (absent is false), in the record and in each chapter view's speaker entry, so
  existing records and views stay byte-identical. Readers (the room's `read_names`, the worker's bundle) accept it
  only as `true`.
- `pass2rules.exact_case_forms(rows)` gives the exact set; `_names_in(text, names, exact)` takes it; `Checks` gains an
  `exact` field (default empty). Every caller passes it: the room's checks, the bible's, the views' "said here", and
  the moment finder (the word index still finds candidate lines by casefolded words; the matcher then drops the ones
  with another spelling).
- A sentence-start "More" still counts (fail closed). The protagonist's row cannot be marked (its name is fixed).

## Consequences

- "He needs more time." passes the guard; "The stranger, More, smiles." and "More steps out." are refused, as before.
- The moment finder no longer proposes a line where only the word "more" is said.
- Known gap: an all-caps "MORE" in a text is not caught for a marked name. Accepted: pass 2 writes sentence-case prose,
  and an all-caps line in the script is rare. A lowercase use of the name as a name ("more said") also slips; same
  reason.
- Review-side only for matching: the worker's copy of the rules (`fleet_worker/pass2/rules.py`) still matches every
  name case-blind, so pass 2 itself still refuses a description with "more" (noise, on the safe side), and the checks
  it stores in `pass2.json` carry no `exact` set, so the room's checks on a machine draft stay case-blind too. Only the
  worker's view reader changes, to accept the field. Teaching the worker the rule changes `Checks`, which is part of
  every pass 2 cache key, so all results would be re-run: a separate decision.
- The maintainer must notice the clash and tick the box; nothing marks it for them.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A per-name checkbox: exact spelling for the marked name only; every other name stays fully case-blind | Case-sensitive matching for every name | The maintainer has to notice each clash and tick the box | Several names clash and one is missed |
| The same checkbox, set by a person | Auto-detect: treat a name as exact-case when its lowercase form occurs in the script | A clash nobody notices stays noisy (and the moment finder may pre-pick a wrong line) | The checkbox proves easy to forget; then show a hint, still not decide for the maintainer |
| Accept that all-caps "MORE" slips for a marked name | Also match the all-caps spelling | A shouted name in a text passes the guard | Pass 2 starts writing all-caps text |

Why not case-sensitive for all: a lowercase leak ("wren said", a model that lowercases a name mid-sentence) would slip
the guard for every character, to fix a problem only a few names have. Why not auto-detect: invisible and data
dependent; a new script export could flip a name's matching without anyone deciding it, and a name the script only
ever capitalises would never be marked.

## Alternatives considered

- **Case-sensitive for every name:** simplest rule, but weakens the guard for all names.
- **Auto-detect from the script:** no checkbox to forget, but invisible and changes with the data.
- **A stop list of ordinary words:** a list to maintain, and still wrong for a name that is a rare word.
