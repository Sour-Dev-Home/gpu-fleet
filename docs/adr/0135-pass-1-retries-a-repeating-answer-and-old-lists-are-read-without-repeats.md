# 0135. Pass 1 retries a repeating answer once, and old results are read without repeats

**Status:** Accepted (maintainer, 2026-12-20)
**Date:** 2026-12-20

## Context
Pass 1 asks qwen3-vl:8b for JSON at temperature 0 with no repeat penalty. Sometimes the model falls into a loop and
fills `people` or `actions` up to the schema's maxItems with one string. Eight of chapter 1's shots have an entry
repeated 12-20 times. The lists show in the scene editor and are merged into pass 2's input, where the repeats cost
context and read as many people doing the same thing.

## Decision
- **Guard.** After a schema-valid answer, pass 1 checks `people` and `actions` (not `on_screen_text`: a sign or caption can
  truly show three times, and would fail every retry). An item (strip + casefold; a `people` entry by its normalised values) that appears more than
  twice marks the shot as looping. The shot is asked once more with the same prompt, temperature 0 and Ollama
  `repeat_penalty` 1.15. If that answer is invalid or still loops, the job fails as `bad_output` (retryable), the
  same as an invalid repair. The prompt version stays `pass1-v2`: the penalty applies only to the retry and no
  good result changes.
- **Tidy on read.** Pass 2's bundle (`_merge_observations`) and the review app's edit context drop repeated items
  (first kept, strip + casefold) from `people` and `actions`. The worker has `fleet_worker/dedupe.py`; the review
  package keeps a strings-only copy, since the two packages do not depend on each other. The bundle's dedupe also runs
  across a shot's pieces after the merge, so a person or action two pieces both report appears once. Stored results
  are not rewritten.

## Consequences
- A looping shot costs one more local call (about the length of the first); a clean shot costs nothing extra.
- Existing results display and feed pass 2 clean without a re-run. New loops are caught at the source.
- Two copies of a 10-line helper, each with its own test.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| One retry with `repeat_penalty` 1.15 | Retry with no change; fail at once | One extra local call per looping shot; the retry's wording may differ slightly from an unpenalised run | Retries often loop again (raise the penalty or change the prompt) |
| Threshold: more than 2 copies | More than 1; more than 5 | A shot with a real item three times (rare) is retried; one repeated twice passes | Real shots trip it, or loops of 2 slip through |
| Dedupe on read | Re-run the 8 shots | The fault stays in the stored files and is hidden on screen; the good answer a re-run might give is not found | The next full pass 1 re-run (it replaces the old files) |
| A helper in each package | A shared dependency | Two copies to keep in step | The packages share code for another reason |

## Alternatives considered
- **A repeat penalty on every call:** it would change every result's wording and need a new prompt version
  (pass1-v3) with all cached results re-made.
- **Fixing the files by hand:** one-off, and the next loop would need it again.
