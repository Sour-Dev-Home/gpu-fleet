# Pass 2 windows: a scene too big for one call — design

**Date:** 2026-12-09. **ADR:** [0099](../../adr/0099-pass2-splits-a-scene-too-big-for-one-call.md) (Proposed).
**Decided by the maintainer (2026-12-09):** approach 1 (windows), 10,000-token windows, the previous window's
entries as context, `card` in window 1, `recap` in its own call at the end, and the seven run/save/fail rules below.
Quality comes before passes or time.

## Goal
`fleet-pass2 run` writes a complete, checked `pass2.json` for a scene whose prompt does not fit one call
(ch1-s001: ~46,980 estimated tokens against 28,672 of room at `MAX_NUM_CTX`). Every scene that fits today runs
exactly as today: same prompt version, same cache key, no re-run.

**Done when:** ch1-s001 is written and passes the same whole-scene checks as a single-call scene; the existing
worker and review suites pass unchanged; no single-call scene's cache key changes.

## Terms
- **Split scene:** a scene whose single-call prompt does not fit `MAX_NUM_CTX` (`bundle.num_ctx_for` is `None`).
- **Shot-tied entry:** every skeleton entry except the scene-wide ones (`card`, `orientation`, `recap`).
- **Window:** a run of consecutive shot-tied entries and the shots they play over.
- **Opening call:** the first call of a split scene (amended 2026-12-09); it writes `card`/`orientation` only.
- **Recap call:** the last call of a split scene; it writes `recap` only.

## Cutting a scene into windows (`window.plan`)
1. Take the skeleton's shot-tied entries in `seq` order. Add them to the current window while the window's estimated
   prompt (`bundle.estimate` with the window prompt version, the previous window's entries counted at their caps)
   stays at or under `WINDOW_BUDGET`; otherwise close it and start the next. Cuts fall only between entries.
2. `card` and `orientation` are in no window: they get the opening call (amended 2026-12-09; was: window 1 holds them).
3. Shots: window *n* holds every shot from the one after window *n-1*'s last shot up to its own last entry's last
   shot; the last window runs to the scene's last shot. Every shot is in exactly one window; the opening shots are
   in window 1.
4. A single entry that alone exceeds `WINDOW_BUDGET` makes a window of its own (it is asked at the pinned or larger
   `num_ctx`, as ADR 0098), unless it brings no new shots (none, or none past every earlier entry's): such an entry
   joins the current window. If a window exceeds `MAX_NUM_CTX` room, the scene is skipped with a reason naming the
   entry. A window closes only once it holds an entry with shots, so a shotless entry never makes a window of its own.
   The opening call and the recap call (every other entry at its caps) are checked against `MAX_NUM_CTX` room too,
   before any call; too big, and the scene is skipped naming the opening call (`open`) or the recap.
5. `config.WINDOW_BUDGET = 10000` (a module constant beside `MAX_NUM_CTX`; ruling in the plan).

## What each call is given
Amended 2026-12-09 by the maintainer (ADR 0099 Amendment): the start entries get an opening call, and a window sees
no dialogue past its end. Where this table and the sections above disagree, the table and the ADR hold.

| Call | `shots` | `entries` (to answer) | `earlier_entries` (context only) | dialogue | bible slice |
|---|---|---|---|---|---|
| Opening call `open` (only when the skeleton has `card`/`orientation`) | the shots starting before the first placed line; at least the first shot | `card`/`orientation` | none | none | yes |
| Window 1 | its shots, from the first shot | its entries | none (not the opening call's) | up to its end | yes |
| Window *n* > 1 | its shots | its entries | window *n-1*'s written entries (`id`, `brief`, `full`) | up to its end | yes |
| Recap call | none | `recap` | every other call's written entries (the opening call's included), in order | whole scene's | yes |

A window's end is the start of the shot after its last shot (the scene's end for the last window); it gets every
placed line before that, and every unplaced line that comes before the last line kept. `windows: N` counts the shot
windows only; `failed_call` may be `open`; the opening call caches to `pass2.windows/open.json`.

- Split scenes use a new prompt version, `pass2-v4w`: the `pass2-v4` text plus one paragraph saying that
  `earlier_entries` are already written, are context only, and must not appear in the answer; and that `entries` is
  the full list to answer. Its `OPTIONS` equal `pass2-v4`'s. Single-call scenes keep `pass2-v4`.
- The recap call's context is the whole scene, which is correct: `recap` plays at the end, after every reveal in it.

## Checks
- `rules.validate_answer(..., partial=True)` skips only `check_skeleton` (the whole-scene structure: a movie holds
  exactly one `card`, and so on). Every other rule applies to a window or the recap call: names (with the scene's
  real `Checks`; `shown` is per entry id, so it holds), script runs, literals, ids (`extra`, `missing` against the
  call's own entries), caps (soft).
- The joined answer is validated once more with `partial=False` and the whole scene's skeleton before it is written.
  A problem there fails the scene (no repair: the windows already passed).
- The review app's mirror (`fleet_review/pass2rules.py`) needs no rule change: it reads the joined `pass2.json`. The
  review app's loader (`fleet_review/listen.py`, `V2_MACHINE_KEYS`) accepts the new `windows` key, or it would refuse
  every split scene's `pass2.json` as having unknown keys.

## Running, saving, failing
1. The opening call, then the windows in order (each needs the previous window's entries), then the recap call.
2. Each call is cached on its own in `<scene>/pass2.windows/` (`open.json`, `w1.json` … `wN.json`, `recap.json`), keyed by
   `cache_key` of its own input with `pass2-v4w`. Window *n*'s key covers window *n-1*'s entries, so a changed window
   re-runs everything after it, and a re-run after a failure resumes at the failed call.
3. Each call gets the same one repair as a single-call scene (`run_scene`'s loop), with `partial=True`.
4. All or nothing: if any call still fails after its repair, no `pass2.json` is written and an old one stays. The run
   log names the failed call and its codes.
5. The joined `pass2.json` has the same schema (`pass2-v2`), `prompt_version: "pass2-v4w"`, `key` = `cache_key` of
   the whole scene's input with `pass2-v4w` (so the existing "cached" check works unchanged), and a new field
   `windows: N`. Flags (`answer_flags`, `over-cap`) are computed on the joined entries.
6. `review/pass2-runs.jsonl` gains `windows` (N or null) and `failed_call` (`open`, `w6`, `recap`, `joined` or null).
7. A scene that fits takes today's path: `run_scene` unchanged, `pass2-v4`, no `windows` field.

## Units
- `worker/src/fleet_worker/pass2/window.py` (new): `plan(inp, cfg) -> list[Window] | Skip` (pure: cutting and
  shots), `bundle_for(inp, window, earlier) -> dict`, `recap_bundle(inp, written) -> dict`,
  `run_split(inp, ask_fn, model, digest, cfg, cps, out_path, budget=config.WINDOW_BUDGET) -> Outcome` (`out_path` is
  the scene's `pass2.json`; the per-call caches go beside it in `pass2.windows/`).
- `run.py`: `run_scene` gains a `partial` flag passed to `validate_answer` and an optional `version`; `cli._run`
  sends a scene whose `num_ctx_for` is `None` to `window.run_split` instead of skipping it.
- `rules.py`: `validate_answer(..., partial=False)`. The review app's mirror gets the same parameter for parity
  (unused there), kept in step by the mirror test.
- `prompts/pass2-v4w.txt` (new) and its `config.OPTIONS` entry.
- `config.WINDOW_BUDGET` (a module constant, not a `pass2-config.json` key: config keys are mirrored by the review app).
- `review/src/fleet_review/listen.py`: `windows` added to `V2_MACHINE_KEYS`.

## Testing (fake model; no GPU)
Each fails without its change:
- `plan`: cuts only between entries; every shot in exactly one window; `card`/`orientation` in window 1; no window over
  budget unless a single entry is; an entry over `MAX_NUM_CTX` room skips the scene with its id.
- Every bundle (ADR 0099 amendment 2) drops the shots' `on_screen_text` items that hold a `script_run_words`-word run of the scene's script (burned-in subtitles; the same test as `script-run`).
- Bundles: window *n* carries window *n-1*'s entries; the recap bundle has no shots and every window's entries.
- `partial=True` skips only the structure check (a window without a `card` passes; a window naming someone early
  still fails `name`).
- Resume: after window 3 fails, a re-run asks only from window 3; a changed window 2 re-asks 3 onward.
- All or nothing: a failed call leaves an existing `pass2.json` untouched.
- The joined document validates with the full checks, and a joined problem fails the scene.
- A single-call scene's cache key and output are unchanged (an existing cache-key golden stays green).
Then one GPU run of ch1-s001 with the maintainer's go-ahead; the numbers go in `docs/learning-log.md`.

## Not in scope
- A compact shot format (20% smaller prompts): its own change later.
- Splitting scenes that fit, or parallel windows.
- Any review-page change beyond accepting the `windows` key: a split scene's `pass2.json` otherwise reads like any
  other.

## Risks
- Seams: two windows may describe the same person differently. The bible slice and the previous window's entries
  limit it; reviewers will see it. Revisit with ADR 0099's trade-off row.
- The recap reads condensed entries, not shot detail (accepted, ADR 0099).
