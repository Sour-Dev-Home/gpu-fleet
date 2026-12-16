# 0111. Claude usage on the Pipeline page, as small rings

**Status:** Accepted (by the maintainer, 2026-12-16)
**Date:** 2026-12-16
**Amends:** [0091](0091-fleet-review-design-system-inventory-and-rules.md) (a new component kind, the usage ring) and
[0110](0110-a-chapter-runs-from-fleet-review-one-step-at-a-time.md) (what a status read and a command's output carry).

## Context
Describe shots and Write pass 2 spend the maintainer's Claude subscription (ADRs 0104, 0106). Pass 2 alone took about
562,000 tokens on chapter 1 (ADR 0106), and a usage limit stops the run, but the page showed neither what a step had used nor
how close the 5-hour and weekly windows were. The maintainer approved a mockup of small rings: "a circle, clean, simple
visualization of the token cost rather than a text line x out of y", shown "only where relevant on the page".

## Decision
1. **Tokens ring (describe and pass 2 only).** The number is what the step has used in this chapter: input, cache
   creation, cache read and output (`Reply.tokens` in `claude_writer.py`), written short (940, 12k, 1.2M). The ring is its
   share of the chapter's Claude tokens, describe and pass 2 together. It shows while the step runs and after it ends,
   and grows as pieces finish. Nothing known (results made before usage was saved) is no ring, never a 0.
2. **Where the count comes from.** Describe: the `usage` in each `<scene>/describe/*.json` (a redone piece overwrites its
   file, so this is the latest per piece; both attempts of a retried call count). Pass 2: **every** Claude row for the chapter in `review/pass2-runs.jsonl`,
   not the latest per scene: a re-run calls Claude again, and what was really spent is the useful meaning. Only rows
   whose model is `sonnet` count, never a local model's, and a cache hit logs no tokens.
3. **Limit rings (5-hour, weekly), only while the step runs and a reading from this run exists.** Percent in the middle,
   the reset time under. At status `allowed_warning` or `rejected`, or at 80% and over, the ring takes the conflict
   colour and says "near the limit". A window that is missing, or whose reset has passed, is hidden.
4. **How a reading travels.** Claude Code's `stream-json` output has `rate_limit_event` lines. `rate_limit_event` with
   status, `resetsAt` and `utilization` is documented; `unifiedWindows` is not. So every field is optional and untrusted:
   a wrong type, NaN, a missing field, a share out of range or a reset further off than the window is long drops it. `fleet_worker.limits` keeps only the two
   windows' utilization, reset and status and prints one `::limits {...}` line when `FLEET_PROGRESS=1`, as `::progress`
   does. The runner checks the line again, keeps the latest in memory, and shows it only for the running step. Nothing is
   written to a file or sent anywhere. It never fails or slows a call: any error means no reading.
5. **Pass 2 asks for `stream-json`** (with `--verbose`) instead of `json`, because only the stream has the events. Its
   answer, usage, error and limit handling read the final `result` event, the same document `json` printed, and are held
   by the same tests.
6. **A new component kind, `.pl-use figure`**, is in the `/styleguide` inventory ("Usage ring"): a 72 px ring, the number
   in the middle, a name and a small line beside it, a calm and a near-the-limit state, in both themes. Other steps
   show none of it: no empty row, no placeholder, no explanation.

Ruled out: the undocumented `/usage` endpoint, reading Claude's credentials, dollar amounts, and extra Claude calls
only to read the limits.

## Consequences
- The tokens ring and the share are read from files on each poll (describe: one small JSON per shot, about 230 for
  chapter 1; pass 2: one short log). The same files are already read for what is done.
- A limit reading exists only while a run does. Opening the page between runs shows tokens, never a window.
- A pass 2 row with `tokens: null` (cache hit, skipped scene) adds nothing, and a describe file older than the usage field
  adds nothing, so an old chapter's ring undercounts or is absent, and says so by not drawing.
- If Claude Code renames `unifiedWindows`, the limit rings disappear and nothing else changes.
- **Not counted:** a Claude call that failed for good, and a describe piece's earlier runs. So the number is a floor, and
  the share leans a little towards pass 2, whose re-runs all count.
- Checked with one real call on an invented scene (2026-12-16, Claude Code 2.1.348): `stream-json` with `--json-schema`
  returned `structured_output` and usage in its `result` event, and both windows in one `rate_limit_event`.

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Rings: a circle and one number | A text line "x of y" | Exact figures at a glance (the number in the middle is short, 1.2M) | The maintainer wants the split by input and output |
| Share of this chapter's Claude tokens | A share of the subscription's allowance | We cannot say how much of the allowance a chapter takes; the two limit rings say how full it is | A documented token allowance appears |
| Count every pass 2 run | Latest run per scene | A chapter with many re-runs looks heavier than its final text cost | The re-runs are a nuisance rather than information |
| Readings from the worker's own stream | The `/usage` endpoint; Claude credentials | No reading between runs | Claude Code documents a way to ask |
| An undocumented field, treated as untrusted | Only the documented top-level status | The rings stop if the field is renamed | The windows are documented |
| `stream-json` for pass 2 | A second call to read limits | A different output format to parse; proved by one real call, not yet by a full chapter | A real run shows otherwise |
| One `::limits` line beside `::progress` | A file or a callback URL | A reading is lost if the output is | A step runs on another machine |

## Alternatives considered
- **A bar per window:** the page already has a progress bar, and a second kind of bar would blur what each means.
- **Percent text under the step name:** the maintainer asked for a circle instead of a text line.
- **A saved history of readings:** nobody acts on it, and it would put account-adjacent numbers on disk.
