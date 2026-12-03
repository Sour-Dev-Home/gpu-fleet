# Review app: a local corrections tool for the description pipeline

**Date:** 2026-12-03. **Status:** approved by the maintainer (2026-12-03). **ADR:**
[0046](../../adr/0046-local-review-app-and-corrections-log.md) (Accepted).

## Why
Every human step in the Metaphor pipeline so far has been a correction of a machine guess: scene borders (three tries
for ch1-s002 on 2026-12-03), the gold set, and next the scene card, pass 1 claims and pass 2 lines. The anime movies'
manual path is the same activity starting from a blank page. Kept as scattered file edits, corrections are lost
knowledge; kept as a formal record, each one is an effective input, a test case, a quality measure (corrections per
shot, per prompt version) and, later, training data. The maintainer chose this tool before pass1-v3 (2026-12-03), so
even the first scene card check is logged.

## Scope
In: the app core (store, queue, security, media), the **borders** panel and the **scene card** panel, the
`borders.json` contract with the segmenter, and `review export`.
Out (later panels or specs): the segmenter itself (EVT timeline + audio alignment, its own spec), shot observations
(pass1-v3), description lines (pass 2), manual authoring (movies), gold marking.

## Decisions (maintainer, 2026-12-03)
- Code lives in the gpu-fleet repo as a new package `review/`; all data stays on `D:` (`--data`, default
  `D:\fleet-footage`). Derived text and footage never enter git (ADR 0046).
- Whole-game scale: a few hundred in-engine scenes; chapter 1 first.
- UI: FastAPI + uvicorn (as the broker), server-rendered HTML and one small vanilla-JS file; no build step.
- The corrections app comes before pass1-v3.

## 1. The corrections store
One SQLite file, `<data>\review\corrections.db`. One append-only table:

| column | type | meaning |
|---|---|---|
| `id` | INTEGER PRIMARY KEY | PostgreSQL: `bigint GENERATED ALWAYS AS IDENTITY` |
| `made_at` | TEXT NOT NULL | UTC ISO-8601 (PG: `timestamptz DEFAULT now()`) |
| `scene` | TEXT NOT NULL | `ch1-s002` |
| `target` | TEXT NOT NULL | `border.start`, `border.end`, `card` (later `shot:004`, `line:12`) |
| `kind` | TEXT NOT NULL | `set`, `confirm` or `revert` (CHECK constraint) |
| `value` | TEXT NOT NULL | JSON: the new value (seconds for a border, the whole card for `card`) |
| `based_on` | TEXT | sha256 of the machine output corrected; NULL for manual work |
| `producer` | TEXT | what made that output: `segmenter@<commit>`, `card-v1/<model>`, `manifest`, `manual` |
| `reason` | TEXT | optional, the maintainer's words |
| `supersedes` | INTEGER REFERENCES correction(id) | the correction a `revert` undoes |

- Triggers abort any UPDATE or DELETE (PG equivalent: `REVOKE UPDATE, DELETE` from the app's role).
- **Effective state** = machine output, then the latest non-reverted correction per (scene, target). A `revert`
  re-exposes the previous correction or the machine value. Nothing is erased.
- `confirm` records "this is right" with the value seen. Confirmed values are gold data and fixed points for the
  queue.
- **Stale:** a correction whose `based_on` differs from the current machine output's hash is not applied
  silently; its item is marked stale and queued.
- `review export` writes the effective state as files the pipeline reads (`<scene>\card.json`, a chapter's
  confirmed borders); the pipeline never opens the database.
- The file holds derived text: local only. Backup = copy the file.

## 2. The app's shape and security
- Start: `uv run --project review fleet-review --data D:\fleet-footage`; it prints and opens
  `http://127.0.0.1:<port>/?t=<token>`.
- Binds 127.0.0.1 only; refuses any other host.
- A random token per start (`secrets.token_urlsafe(32)`), checked in constant time. The query string `?t=` is
  accepted only on a GET of `/`, which sets an HttpOnly, SameSite=Strict cookie and redirects to drop it from the
  URL; every other request needs the cookie.
- Writes are POST only and need the token; `Host` must be `127.0.0.1:<port>` or `localhost:<port>` (DNS
  rebinding) and `Origin`, when present, the same (CSRF).
- Media and data are addressed by id (`/media/<scene>/preview?from=&to=`), never by path; a resolved path outside
  `--data` is refused.
- Pages: `/` the queue with **Next**; `/scene/<id>` one scene's panels; `/history/<id>` its corrections with revert.
- Media: previews cut on demand with ffmpeg (H.264 + AAC), cached under `<data>\review\cache` keyed by
  (source sha, from, to); served with HTTP range requests so seeking is instant.
- **Source adapters** read pipeline outputs (cut manifests, `borders.json`, EVT timeline, card drafts) and give each
  machine value with its sha256 and producer. A new stage adds an adapter and a panel; the core does not change.

## 3. Panels and the queue
### Borders
- The scene with 30 s of context on each side (a **widen** button: 50 s), the assumed scene shaded.
- Two range sliders (start, end) with ticks for detected shot cuts and predicted game events (`CSD_` cuts,
  `Wp__`/`Fd__` transitions); optional snap to the nearest tick.
- Play 3 s either side of a border; `,` and `.` step one frame.
- **Looks right** → `confirm` of both borders; **Save** → `set` for each moved border; **Skip**.
- Moving scene A's end re-derives scene B's *proposed* start (B's window starts after A's end). A **confirmed** B
  that now overlaps A becomes a **conflict**; it is never changed silently.

### Scene card
- The keyframes the card job saw, beside a form: `time_of_day` (day / night / dusk-dawn / indoors / unclear),
  `setting`, `lighting`, `recurring_people` (labels A, B, C fixed by code; appearance editable; add/remove),
  `recurring_objects`.
- **Accept as is** → `confirm`; **Save** → `set` of the whole card, `based_on` = the draft's sha256.
- A card can be reviewed only after its scene's borders are confirmed (the card is drafted from the cut scene).
- Until the card runner exists (pass1-v3), the panel is tested with fixture drafts.

### The queue and Next
Items rank by reason class, then story order; each shows its reason ("neighbour changed: s002 end moved +2.2 s"):
1. conflict; 2. neighbour of the latest correction; 3. stale; 4. low confidence (from the adapter, e.g. predicted
cuts with no video cut, too few lines aligned); 5. not yet reviewed. Blocked items (a card whose borders are not
confirmed) are hidden. Confirmed, non-stale items leave the queue.

## The `borders.json` contract (segmenter → app)
One file per chapter, `<data>\<chapter>\borders.json`:
```json
{"chapter": "ch1", "source": "FawnTjwGHBM.mkv", "source_sha256": "...", "producer": "segmenter@<commit>",
 "scenes": [{"scene": "ch1-s002", "event": "e01_007_001", "kind": "evt", "start": 779.333, "end": 841.583,
             "confidence": "high", "reasons": [], "cuts": [788.717, 794.183],
             "events": [{"t": 841.583, "code": "Wp__"}]}]}
```
`kind` is `evt` or `movie` (movies appear as neighbours only). Until the segmenter exists, a `manifest` adapter
builds this from `ch1-s001` and `ch1-s002` (both confirmed by eye: 273.000-436.000 and 779.333-841.583).

## Testing
- Store: append-only (UPDATE and DELETE abort), effective state, revert, stale `based_on`, export.
- Security, each rule with a test that fails without it: no token, wrong token, `?t=` on anything but GET `/`
  without the cookie, bad `Host`, cross `Origin`, a path that resolves outside `--data`, a non-loopback bind.
- Queue: one test per reason class and for the blocked rule.
- Panels: API tests with FastAPI's TestClient; one browser smoke test (sliders move, Save records a correction).
- Media: range requests return 206 with the right bytes; a cached preview is reused.
- Acceptance: the two confirmed scenes load as confirmed and leave the queue; moving s001's end by hand creates a
  `set` that survives a restart and is listed in History; the confirmed neighbour stays out of the queue unless the
  move makes it overlap (then it is a conflict, section 3); a revert restores the machine value; `review export`
  reproduces the confirmed borders and leaves out scenes in conflict. (Amended 2026-12-03 by the maintainer: the first
  wording queued a confirmed, non-overlapping neighbour, which contradicted section 3.)
