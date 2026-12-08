# 0046. A local review app with an append-only corrections log

**Status:** Accepted (maintainer, 2026-12-03); its hand-described movies are superseded by
[0067](0067-pass2-v2-typed-entries-dialogue-importance-bible.md) (2026-12-04: movies go through pass 2).
**Date:** 2026-12-03
**Amended by:** [0093](0093-listen-script-view-pass2-one-text-and-page-fixes.md): a revert can be undone, by a new
row that copies the reverted one (`POST /api/correction/{id}/undo`).
**Spec:** [docs/superpowers/specs/2026-12-03-review-app-design.md](../superpowers/specs/2026-12-03-review-app-design.md)

## Context
The Metaphor description pipeline needs a person at several points: scene borders (ch1-s002 took three tries on
2026-12-03), the scene card that pass1-v3 will use as context, then pass 1 claims, pass 2 lines, and the anime movies
that are described by hand. Until now each was an ad-hoc file edit or a message in chat. Footage and derived text stay
on the maintainer's machines (Q150), so the tool cannot be hosted.

## Decision
- A localhost web app, a new package `review/` in this repo (FastAPI + uvicorn + server-rendered HTML and a small
  vanilla-JS file, as the broker; no build step). All data stays outside the repo (`--data`, default the footage
  folder).
- Every human decision is one row in an append-only SQLite table (`set`, `confirm`, `revert`), with the hash of the
  machine output it corrects. Current state is derived; nothing is overwritten or deleted. The pipeline reads
  exported files, never the database.
- Bound to 127.0.0.1 with a random token per start, `Host`/`Origin` checks and id-addressed media.

## Consequences
- Corrections become inputs (a corrected card is the shot jobs' context, cache-correct through ADR 0012), test cases,
  a quality measure per prompt version, and later training data.
- One more package to test and maintain; its CI runs with the others (`scripts/check.sh` finds it).
- SQLite, not the broker's PostgreSQL: one person, one machine, data that must not leave it. Moving it later is a
  table copy; the schema maps one to one.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A localhost FastAPI app with an append-only SQLite log | Hosting it on Cloud Run (footage and derived text on a public endpoint); editing files by hand; JSONL | One more package to test and maintain; SQLite rather than the broker's PostgreSQL (moving later is a table copy) | [NEEDS VERIFICATION] |
| Plain HTML forms, no build step | A React SPA (Node and a second test stack); Gradio (fights the custom slider and localhost token) | A richer UI | A single panel needs a small library |

## Alternatives considered
- **Edit files by hand** (today): no history, no queue, corrections lost as knowledge. Rejected.
- **A React SPA:** richer UI, but adds Node and a second test stack for what are forms around a video. Rejected for
  now; a single panel can adopt a small library if it needs one.
- **Gradio:** the custom slider and video UX and the localhost token fight the framework. Rejected.
- **JSONL instead of SQLite:** simple and diffable, but no transactions, no append-only enforcement, and the queue
  becomes hand-written replay. Rejected.
- **Hosting it** (Cloud Run): puts footage and derived text on a public endpoint. Rejected (Q150).
