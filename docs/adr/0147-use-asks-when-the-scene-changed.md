# 0147. The scene editor asks before Use when the scene changed since the draft

**Status:** Accepted (maintainer, 2026-12-25)
**Date:** 2026-12-24
**Amends:** [0100](0100-scene-editor-and-hand-made-pass2.md) (Use may ask first, a draft can start from a hand-made file,
kept files are numbered), [0102](0102-flag-a-stale-hand-made-pass2.md) (the queue's sentence for a changed scene)
**Spec:** [corrected scenes](../superpowers/specs/2026-12-23-corrected-scenes-in-the-editor-design.md), parts 1 and 2

## Context

Four hand-made scenes were corrected by writing `pass2.json` directly, since no page can move or split a cue. Their
drafts still looked "in use", so one edit, Save and Use would have put the old texts and times back. Two earlier designs
tried to work out which of the draft, the file, the page's corrections and the set-aside files was *newer*. Review found
six ways around the first and seven around the second, because every route that changes a file needed its own rule.

## Decision

Do not rank versions. Compare one description of the scene with the one the draft saw, and ask when they differ
(optimistic locking).

- **State of a scene:** the hash of `pass2.json`; a digest of the texts and importance its Pass 2 page shows, when that
  differs from the file; whether a model's file has a finished review (with or without edits); and the hashes of every
  `pass2.hand*.json`. Its token is the SHA-256 of that, as JSON.
- **`pass2-draft.seen.json`** holds the state the draft was made from or last used at, and the SHA-256 of that draft.
  Use asks when it is missing, damaged, about another draft (one renamed back, restored or written by a script) or
  different. **Save** moves the draft's hash on only when it matched before, and writes the draft first, so a crash asks.
  With no `pass2.json` and nothing set aside there is nothing to lose, so it does not ask. Asking is a 409; the page's
  **Use this draft anyway** sends back the token it was showing, which must still be today's.
- **A page save during a Use:** after the swap, what the log holds on the replaced file is read again. If it is not what
  Use read, nothing is recorded as seen.
- **What the page says:** with a record for this draft, "This scene changed since this draft"; without one, only "This
  draft may be missing changes made to this scene"; when the draft holds what the file in place holds, "This draft has the
  same texts as the scene's pass 2".
- A new draft gets a seen file only if it holds all the work there: made from the hand-made file in place; or, with no
  set-aside hand file, made from the file in place or made while there was nothing hand-made, changed or reviewed.
- **Start again from the scene's pass 2** is the primary on a changed scene: a new draft from the file in place with its
  page corrections, the old draft kept. A scene whose entries are not today's (split by hand, for one) cannot, and the
  button says so. When it would only make the draft that is already there, it is not offered and **Use this draft
  anyway** is the primary.
- **One way to change `pass2.json`** (Use, Stop using, Put back and their Undos): forget what the draft has seen, set
  aside what is in place under the first free numbered name, then write or remove. Kept files are copied from, never
  moved. Only a model's file with nothing saved on it may be replaced, in `pass2.before-hand.json` or a numbered one.
- **Earlier versions** on the page lists the kept files, each with **Put back**; one that does not read is listed as
  unreadable, with Put back off.
- **One Undo rule:** an action returns the state token after it and the name and hash of the file it kept. The Undo
  sends them back, and is refused unless the token is still today's and that file still has those bytes.
- **Messages** (no change to what they guard): the queue says "This scene changed after your review. Save it again to
  keep its card." The export prints `<scene>: changed since its review: save it on its Pass 2 page`.
- The review backup takes the seen file, the kept drafts and every kept file, `pass2.before-hand.json` included: it can
  be the only copy of an approved model file.

## Consequences

- It asks more often than strictly needed: after any Undo of a change to `pass2.json` or of Start again, after a model
  rerun, after Start again from a model's file while a hand-made one is set aside, and once for every draft that exists
  today (none has a seen file).
- The editor cannot say *what* changed, only that something did. The person decides.
- A script that writes `pass2.json` can still destroy what was there; the editor only notices afterwards.
- The Pass 2 page's own saves are not under the editor's lock. A page save landing during a Use is not vouched for, so
  the next Use asks, but that Use has already replaced the file it was made on (the log keeps it).
  Start again before that next Use takes the file Use wrote, without the correction, and ends the question; **Put back**
  brings the corrected file back. A save whose request read the file before the swap and writes its row after the second
  read is still missed.
- **A gap from before this change, not fixed here:** the listening room's saves (`save_pass2`, and `save_pass2v2` with
  `action: "texts"`) do not check which file the page was opened on, so a stale listening-room tab can save its older
  texts over a scene approved since. The Pass 2 page's saves send what they were opened on, and are checked.
- Corrections saved on a kept file can be hidden in History by a later review of another file (the log keeps one row in
  effect per target). Its row in Earlier versions says so.
- A scene whose entries are not the skeleton's (one split by hand) cannot start again: its texts are changed on its
  Pass 2 page until a cue can be split on a page (spec part 3). **Put back** recovers it after Stop using.
- Numbered files pile up in a scene folder. Nothing prunes them.
- Two review apps on one data folder are not guarded against each other (the lock is in one process).

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Ask when the state differs | Work out which version is newer | Questions after changes that would have been harmless | The question is answered "anyway" nearly every time |
| Forget what was seen before moving any file | Record the new state first and put it back on failure | One more question after an Undo or a failed write | Undo becomes common enough to annoy |
| A yes names the state it saw | A plain "force" flag | A reload when something changed while the page was open | Never expected |
| One command-free start: existing drafts have no seen file, so ask once | A one-time command that records what each draft has seen | One question per existing scene | More scenes than one can answer by hand |
| Kept files copied, numbered, never pruned | Move the file back on Undo | Files pile up in a scene folder | A folder holds more than a few |
| Start again is the primary | A disabled Use with a second button | A second button in the header on a changed scene | The plain button is pressed by mistake |
| One sentence for every change since a review | A sentence per cause | The card does not say what changed | Reviewers ask what changed |

## Alternatives considered

- **Refuse instead of ask, with a record of what Use last wrote and a command to seed it** (the first two designs).
  Rejected: every route needed its own condition, and each review found routes without one.
- **Compare modification times.** Rejected: a copy or a restore changes them.
- **Delete the drafts whenever a script writes `pass2.json`.** Rejected: it destroys hand work to protect hand work.
