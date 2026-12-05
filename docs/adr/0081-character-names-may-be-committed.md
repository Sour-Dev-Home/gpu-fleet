# 0081. Character names may be committed; dialogue and derived text may not

**Status:** Accepted (the maintainer, 2026-12-05: "ill allow character names in the repo since anyone can play the game
and find them")
**Date:** 2026-12-05
**Refines:** the data-class rule in `CLAUDE.md` and GLOSSARY.md ("Data class"): copyrighted footage goes only to the
maintainer's backends, and `derived` text stays there too.

## Context
The final review of `feat/pass2-v2` found the names of three ch1 characters in 16 files (ADRs 0072-0079, the learning
log, two prompt headers, `evt.py`, `config.py`, a test), against a working rule of "ids and counts only" that the
sessions had been following. The repo is public. The names are what a reader needs to follow the bible's failures
("the model picked the protagonist instead of the fairy"); ids alone made the ADRs and the learning log hard to read.

## Decision
- **Allowed in the repo:** the names of the game's characters, places and groups, in docs, comments, test fixtures and
  prompt examples. They are public knowledge: anyone who plays the game learns them.
- **Still kept out of the repo:** dialogue lines and any other text from the script table; descriptions, labels and
  answers produced from the footage by real runs (`derived` data: bible drafts, `bible.json`, pass 2 drafts, model
  answers); gold files; footage and frames. Tests keep using invented text for these.
- The lore and gold files stay on `D:` with the footage: they are data the runs read, not documentation.

## Consequences
- No scrub of the 16 files; the merge of `feat/pass2-v2` to main keeps its history (a merge commit, as chosen).
- A reviewer flags dialogue or derived text, not names.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Names allowed, text and derived output kept out | Ids and counts only | A search of the public repo finds the game's character names | The game's publisher asks, or names start carrying plot reveals a player would not know yet |
| Names allowed | Scrub the branch and squash-merge to main | Nothing the maintainer wants: the scrub would cost the branch's history for public information | Never for names; still required for dialogue or derived text |

## Alternatives considered
- **Ids and counts only** (the working rule until now): safe, but ADRs and the learning log became hard to follow,
  and it protected nothing a player does not already know.
- **Names in a private, git-ignored glossary, ids in the repo:** keeps docs readable only on the maintainer's machine;
  a portfolio reader would see ids.
