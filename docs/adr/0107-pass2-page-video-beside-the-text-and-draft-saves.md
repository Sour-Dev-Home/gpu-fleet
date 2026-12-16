# 0107. The pass 2 page shows the video beside the text, saves unfinished work as a draft, and asks only sampled texts for a verdict

**Status:** Accepted (by the maintainer, 2026-12-15)
**Date:** 2026-12-15
**Amends:** ADR 0093 (the pass 2 page's layout, its Save rule and its automatic move to the next text).

## Amendments
- **2026-12-16 (the maintainer's yes):** the queue's "Pass 2 flagged this scene" goes once the scene's texts are reviewed,
  and comes back when pass 2 runs again or the review is undone. Until then the queue reads the draft too, and judges
  `pause-needed` and `gap-overflow` of the quiet moments again on the drafted briefs. A brief longer than its room has a
  note beside it on the page, live and after the review. **Trade-off:** a reviewed brief that is still too long is no
  longer in the queue, only on the page; before, a finished scene stayed in the queue for good.

## Context
Measured on chapter 1's pass 2 pages (8 scenes, 91 texts) and read in the code:
- **Work could be lost.** Save was off until every importance was set (79 of the 91 texts ask for one), the server refused
  an unfinished review, and nothing warned on leaving.
- **The page asked for too much.** It asked 91 texts for a verdict; the chapter's sample needs 20 (ADR 0046).
- **The page showed stills only,** while the texts describe action. A text with 16 shots made the page 4,108 px tall at
  1440 px wide; at 900 px wide its first text box started 1,480 px down.
- **The list did not fit.** 30 rows were 1,462 px tall in a 900 px window, and under 60rem there was no list.
- The demo's only pass 2 scene has 3 texts of one shot each, so no check saw any of this.

## Decision
1. **The scene's video sits beside the text.** "Play this text" plays from its first shot's start to its last shot's end.
   The shots are one sideways strip; a click moves the video there.
2. **The list scrolls by itself,** shows each text's own words, and filters to what still misses something. Under 62rem the
   video stays pinned and the list is a closed fold below the text.
3. **Save works at any time.** Finished texts go through the existing `review` action. Anything else is a new `draft`
   action, which writes a `pass2.draft` correction. The export, the queue and the listening room never read it.
   - A draft holds only the fields that differ from what is in effect, so a later edit in the room to another text shows.
   - A finished review clears the draft with a `finished` row. Undoing that review, on the page or in History, brings the
     draft back, unless newer finished texts stand.
   - **Each verdict records the wording it judged** (a hash per text). A Wrong stands until a later answer judged the
     wording in use; a Correct or Unsure counts only for its own wording. So a Wrong counts for the whole chapter at once,
     and a Correct for a fix that is only a draft, or was undone, never releases the old text to the export.
   - A wording that had an answer before takes it back when it is typed again; only a new wording takes over the answer
     shown on the page.
   - Verdict rows from before this ADR carry no wording and count as they did.
   - Each save carries what the page was opened on (the `pass2.json` hash and the rows in effect). If that changed, the
     server answers 409; the page takes the new state over, keeps what was typed, and asks for a second Save. If pass 2 ran
     again, the saved draft counts as typed. An unsaved verdict is dropped when its text's words changed.
   - If the server's rules refuse finished texts, the page saves them as a draft and says why.
4. **Only sampled texts ask for a verdict,** until any text in the chapter is Wrong; then every text asks, as the queue does.
5. **The verdict judges the text as it is written now,** after the reviewer's edits.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Drafts in the corrections log | The browser's localStorage | A simpler server: every reader must know to ignore drafts | Another reader of the log has to learn the rule |
| A separate `draft` action | `review` accepting unfinished texts | One action for every save | The export and queue can tell a half review from a whole one |
| The verdict judges the edited text | Judging the model's own text | A direct measure of the writer; the saved edits still show what changed | We compare writers by verdicts |
| A verdict counts only for its wording | A verdict per text, whatever it says | Some clicks: a text edited in the room asks again | Re-asking is often noise |
| A stale save is refused, then merged | The last save wins | A second click on Save after a change elsewhere | The room's saves need the same check |
| Only sampled texts ask for a verdict | Asking for all of them | Marking an unsampled text Wrong while the chapter has none | Wrong texts are found outside the sample |

## Consequences
- A text edited in the listening room after its verdict asks for a new one, and an earlier Wrong on it counts again.
- **Trade-off: verdicts no longer measure the model.** A fixed text is Correct. The saved edits still show what was changed.
- **Trade-off: an unsampled text cannot be marked Wrong** while the chapter has no Wrong; the reviewer fixes its wording.
- If the same text is edited in a draft and then in the room, the page shows the draft's wording until it is saved.
- A draft on an older `pass2.json` is not applied, as every correction made on one (ADR 0055). The page says so and links
  to History.
- The listening room's own saves do not carry this check yet: a room opened before a page's save can still write over it.
- The page builds the scene's preview video on first open, as the borders page and the editor do.
- The browser checks now open an invented scene of 30 texts, one with 16 shots (`review/tools/long-scene.mjs`).
