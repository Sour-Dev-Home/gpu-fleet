# 0057. fleet-dash: a local live batch page and a static portfolio snapshot from one renderer

**Status:** Accepted (maintainer, 2026-12-03)
**Date:** 2026-12-03
**Builds on:** [0038](0038-batches-and-progress-view.md), [0041](0041-job-timeline.md),
[0047](0047-review-app-look-demo-and-browser-check.md). Design: `docs/superpowers/specs/2026-12-03-fleet-dash-design.md`.

## Context
A batch can be watched in the terminal (`fleet-progress`) or drawn as a plain SVG (`fleet-timeline`). Neither is good
to watch live, and neither fits the portfolio site. The broker already serves everything needed through its viewer
endpoints (REST): batch counts and a per-job timeline.

## Decision
- A new `fleet-dash` command in the broker package with two modes: `serve` (a local live page) and `snapshot` (one
  self-contained HTML file, optionally from a saved timeline JSON).
- A local server on 127.0.0.1 holds the viewer token, polls the broker every 5 s and gives the browser a trimmed view.
  The token and the broker address never reach the browser.
- The trimmed view is an allow-list (scene, shot, state, worker label, times, attempts). Snapshots anonymize unlabelled
  workers and use times relative to the batch start.
- One plain JavaScript SVG renderer, no build step or libraries, in the portfolio's base tokens. Content: headline
  numbers, worker lanes, a race chart, a per-worker table (live), a replay (snapshot).
- No broker change.

## Consequences
- A finished batch can be published to the portfolio as one file with no secret or identifier in it; a test enforces
  the allow-list.
- The live page needs the viewer token from the vault, like `fleet-progress`.
- The chart code is ours to maintain (axes, scales, the replay).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| A tool in the broker package | A fleet-review page; a portfolio-native build | The portfolio's own components | The portfolio needs the chart in its own framework |
| Token stays in a local server | The browser calls the broker | One more local process | - |
| Allow-list of fields | Deny-list | New fields need adding to show | Never |
| Hand-written SVG | Observable Plot, D3 | More code for axes | Zoom or 1000+ bars are needed |
| Polling every 5 s | Server-sent events from the broker | Up to 5 s delay | Many viewers or sub-second updates |
| One self-contained snapshot file | Separate files; JSON only | A larger file | It passes ~2 MB |

## Alternatives considered
- **A page in fleet-review:** it has the server and the look, but it is the footage tool and holds no broker
  credentials; the snapshot export would sit in the wrong package.
- **Build the charts in the portfolio site:** the most native look, but the charts would be written twice and the
  portfolio would track this repo's data format.
- **Grafana:** fine for operations (ADR 0041 keeps it), but it cannot take the portfolio's look or be exported as a
  static page.
