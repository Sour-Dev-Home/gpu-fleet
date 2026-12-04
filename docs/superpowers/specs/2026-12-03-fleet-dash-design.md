# fleet-dash: a live batch dashboard and a portfolio snapshot (design)

**Status:** design approved by the maintainer 2026-12-03; ADR 0057.
**Builds on:** ADR 0038 (batches and the progress view, viewer tokens), ADR 0041 (the job timeline endpoint and
`fleet-timeline`), ADR 0047 (fleet-review's look: the portfolio site's base tokens).

## Why

`fleet-progress` (terminal) and `fleet-timeline` (a plain SVG) show a batch, but neither is pleasant to watch live or
fit to show on the portfolio site. The maintainer wants both: a local live page while a batch runs, and a static,
safe snapshot of a finished batch for the portfolio.

## Decisions (maintainer, 2026-12-03)

| # | Decision |
|---|---|
| D1 | Both: a local live page and a static snapshot export (option 3) |
| D2 | Content: headline numbers, worker lanes, a race chart, a per-worker table (live only), a replay (snapshot). No cost line |
| D3 | A new `fleet-dash` command in the broker package (option A), not a fleet-review page or a portfolio-native build |
| D4 | REST: the broker's existing viewer endpoints; no broker change |

## Architecture

- Module `broker/src/fleet_broker/dash/` and console script `fleet-dash`, next to `fleet-progress` and `fleet-timeline`.
  It reuses their broker client and URL rules (https except loopback, no redirects followed) and reads
  `FLEET_VIEWER_TOKEN` and `FLEET_BROKER_URL` the same way.
- `fleet-dash serve <batch> [--port N] [--label name="text"]... [--no-browser]`
  - A local server bound to 127.0.0.1, with a one-run access key in the address (the fleet-review pattern; requests
    without it get 403).
  - It polls `GET /batches/{batch}` and `GET /batches/{batch}/timeline` every 5 s, and keeps the last good answer
    when a poll fails (the page shows "last update N s ago" and the error kind, never the token or URL).
  - The browser polls only the local server's `/data`, which returns the **trimmed** view (below). The token and the
    broker address never reach the browser.
  - The batch ending does not stop the server; Ctrl+C does.
- `fleet-dash snapshot <batch> -o <folder> [--label ...] [--title "..."] [--caption "..."] [--no-anonymize]`, or
  `fleet-dash snapshot --from-json <saved timeline> -o <folder>` (the JSON `fleet-timeline --save-json` writes), so a
  finished batch can be drawn after the broker has forgotten it.
  - Writes `<folder>/index.html`: one self-contained file (script, styles, the two font files as data URLs, data
    inlined). Refuses to overwrite without `--force`. The folder defaults to outside the repository; refuses a path
    inside the repository's working tree unless `--force`.
- **One renderer:** plain JavaScript building SVG, no build step, no third-party code. The live page feeds it from
  `/data`; the snapshot feeds it the inlined data and adds the replay.

## The trimmed view (an allow-list)

The only fields that leave the server or enter a snapshot:

- batch: `name` (the snapshot may replace it with `--title`), `total`, counts by state;
- per job: `scene`, `shot`, `state`, `worker` (as a label), `enqueued_at`, `leased_at`, `done_at`, `attempts`;
- times are made relative to the batch's first event (seconds from 0) in the snapshot; the live page keeps absolute
  times for "last update".

Never: job ids, result keys, input hashes, model names or digests, prompt versions, data class, broker URL, tokens,
error texts from the broker. Unknown fields from the broker are dropped, not passed through.

**Worker names:** a `--label name="text"` replaces a name. In a snapshot, any worker without a label becomes
"GPU 1", "GPU 2"... in order of first lease (`--no-anonymize` keeps raw names). The live page shows raw names unless
labelled (it is local).

## The page

Look: the portfolio's base tokens as fleet-review uses them (paper and ink, Fraunces for headings, Public Sans for
text), light and dark (prefers-color-scheme), a scene colour scale checked for contrast in both themes.

1. **Headline row:** shots done of total; elapsed time; shots per minute (last 10 minutes when live); estimated time
   left (live only; the snapshot shows the total duration instead).
2. **Worker lanes:** one row per worker, one bar per job from lease to finish (a running job grows to "now"),
   coloured by scene. Retried jobs (attempts > 1) and failed ones are marked with a pattern, not colour alone.
   Hover or keyboard focus shows scene, shot, seconds and attempts.
3. **Race chart:** cumulative finished shots per worker over time, one line per worker, labelled at its end.
4. **Per-worker table (live only):** shots done, median seconds per shot, failures.
5. **Replay (snapshot only):** plays the batch's events in about 15 s (lanes grow, race lines extend, counters run),
   with play, pause and restart. With `prefers-reduced-motion`, the snapshot opens on the finished picture and the
   replay starts only on request. It opens on the finished picture in every case; play is opt-in.
6. **Accessibility:** every control keyboard-reachable with visible focus; each chart has a text table alternative
   (a disclosure under it); an `aria-live` region announces the headline numbers at most once a minute when live.

## Errors

- No viewer token or an invalid URL: exit 2 with the same messages as `fleet-progress`.
- 401/403 from the broker: the page says "the viewer token was refused" (likely a stale vault copy; runbook pointer).
- 404 batch: "no such batch (or not cleared for it)", as the broker answers.
- Broker unreachable: keep the last data, show its age.

## Testing

- Python unit tests (each fails without its code): the allow-list trim (a broker answer with every forbidden field
  in it, and an unknown field, yields none of them), anonymizing order, relative times, the snapshot refusing to
  overwrite and refusing a path in the repo, the local server's 403 without the key, `/data` never containing the
  token or broker URL, polling keeping the last good answer on failure.
- A headless browser check (as fleet-review's, ADR 0047) on invented demo data: lanes and race lines drawn, the replay
  reaching the finished state, reduced motion opening on the finished picture, the text tables present.
- `fleet-dash demo`: serves invented data (three invented workers, two invented scenes) for the browser check and for
  light and dark screenshots.

## Trade-offs

| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A tool in the broker package | A fleet-review page; a portfolio-native build | The portfolio look is shared tokens, not the site's own components | The portfolio needs the chart in its own framework |
| Local server holds the token; browser gets trimmed data | Browser calls the broker with the token | One more local process | - |
| Allow-list of fields | Deny-list | New broker fields need adding before they show | Never: new fields default to private |
| Hand-written SVG, no libraries | Observable Plot, D3 | More code for axes and lines | Charts get complex (zoom, 1000+ bars) |
| Polling every 5 s | Server-sent events or WebSockets from the broker | Up to 5 s delay; ~720 requests an hour per open page | Many viewers, or sub-second updates matter |
| One self-contained HTML snapshot | Separate files; a JSON-only export | A larger file (fonts inlined) | The file passes ~2 MB |

## Out of scope

A public live dashboard. Grafana panels (ADR 0041 stays for ops). Any broker change. Writing into the portfolio
repository (the maintainer, or the portfolio-updater agent, copies the snapshot there).

## Decisions made while planning (2026-12-03)

1. The trimmed job `state` is the *display* state (`done`, `running`, `stalled`, `dead`, `queued`, `cancelled`,
   `unknown`), decided on the local server from `lease_expires_at` with `timeline._classify`; one more time field,
   `stopped_at`, ends a stalled or dead bar (the lease expiry capped at now). `lease_expires_at` itself never leaves.
   `worker` is `done_by`, else `leased_by`, after labelling or anonymizing.
2. The view also carries `title`, `caption`, `live`, `now`, `truncated` and two computed blocks, `workers` (name,
   done, median seconds, failures) and `headline`; all are derived from allow-listed fields.
3. Elapsed and duration count from the first lease (as fleet-timeline's wall time). Snapshot times are relative to
   the first event (spec). The snapshot shows three tiles: shots done of total, duration (first lease to last
   finish), shots per minute overall; the live page shows four (done, elapsed, per minute over the last 10 minutes,
   time left).
4. The live `now` is the broker's clock (`as_of` plus the time since that poll), so a PC clock that is off from the
   broker's does not hide new bars.
5. `-o DIR` is required (no default folder); "outside the repository" is enforced by refusing any `DIR` with a `.git`
   in it or above it.
6. Per-worker "failures" = dead jobs last held by that worker.
7. Two workers given the same label share one lane (the browser only ever sees display names).
8. Copied, not imported, with the reason: the local-server guard (Host, Origin, key then an HttpOnly SameSite=Strict
   cookie) from fleet-review's `security.py`, and two font files (Fraunces normal, Public Sans normal) with their OFL
   licences. The broker package must not depend on fleet-review, and its wheel must carry the fonts it inlines.
   Shared without copying: viewer config (`progress.viewer_config`, new), label parsing (`timeline.parse_labels`,
   new), the HTTP client (`progress.fetch`), validation and atomic writes (`timeline._classify`, `_num`, `_load`,
   `_write`, ...), and the CDP harness (`review/tools/cdp.mjs`, generalized).
9. `fleet-dash snapshot --demo` exists so the browser check can open a snapshot of invented data.
10. A scene colour key sits under the lanes; colours cycle after six scenes.
11. The snapshot's CSP is a `<meta>` with sha256 hashes of its inline script and style; `connect-src 'none'`.
12. A poll fetches the batch answer and the timeline as a pair; a half-failed poll keeps the previous pair.
13. The live headline numbers are computed in Python (tested and mutation-checked); the replay's running counters
    are computed in JavaScript from the same view.
14. The key cookie is named `dash_key_<port>`, not a fixed name: browsers share cookies across ports on one
    host, so a second instance would overwrite the first one's key and lock it out.
