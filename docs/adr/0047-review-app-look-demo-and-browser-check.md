# 0047. The review app's look, a synthetic demo, and a browser check

**Status:** Accepted (maintainer, 2026-12-03)
**Date:** 2026-12-03
**Builds on:** [0046](0046-local-review-app-and-corrections-log.md)

## Context
The review app (ADR 0046) works but looks like a debugging page. The maintainer wants it on the portfolio
site as screenshots and a short GIF. Two constraints: the footage and derived text never leave the
maintainer's machines (Q150), so nothing published may show the game; and the app must keep ADR 0046's shape (no
build step, nothing loaded from the network, strict localhost security). Acceptance on real data (2026-12-03) also
showed that HTML unit tests miss script bugs: seven faults were found by hand, and a throwaway headless-Edge check
caught them once written.

## Decision
- **Look.** One stylesheet, `review/src/fleet_review/static/review.css`, served like the script (content hash in
  the URL, `Cache-Control: no-cache`). The page uses the portfolio's base tokens (paper and ink, Fraunces headings,
  Public Sans text, 1 px rules, 8 px radius, its burnt-orange accent; light or dark by the system). The video stage
  is a gpu-fleet "world" in the portfolio's pattern, palette **Night film** (the maintainer's pick in the palette
  round): fixed colour roles as `--fleet-*` variables; red means a problem (a conflict, a failed save) and nothing else.
- **Fonts are bundled**, not fetched: the same OFL-licensed `.woff2` files the portfolio serves, with their licence
  texts, under `static/fonts/`. About 175 KB, served from 127.0.0.1.
- **`fleet-review demo`** builds a throwaway data folder (a 60 fps ffmpeg test pattern, made-up scenes, one made-up
  scene card, seeded corrections so every queue reason shows) and serves it. Portfolio images are taken only from it.
- **Browser tools in `review/tools/`**, Node only (its built-in WebSocket over the Chrome DevTools protocol, driving
  the installed Edge; no npm packages): `browser-check.mjs` checks the page's behaviour on the demo;
  `capture.mjs` saves screenshots and a GIF (ffmpeg) into a git-ignored folder. The headless profile is a fresh
  temporary folder with sign-in, sync and extensions off.
- The browser check runs locally (runbook), not in CI yet: CI would need a browser on the runner, a separate
  decision.

## Consequences
- The app looks like the site it will be shown on, and the GIF cannot leak footage because the demo has none.
- Behaviour bugs in the script now have a repeatable check; it depends on Edge and Node being installed.
- Fonts add about 175 KB to the package; their licences travel with them.
- Rejected: a CSS framework or bundler (a build step, ADR 0046); fonts from a CDN (network, and a third party
  seeing each page load); Playwright (a new dependency the maintainer declined to install, 2026-12-03).

## Trade-offs
| Chosen | Rejected | What we give up | Revisit when |
|---|---|---|---|
| Bundled fonts served from 127.0.0.1 | Fonts from a CDN (network, a third party seeing each page load) | About 175 KB in the package, with licence texts travelling along | [NEEDS VERIFICATION] |
| A Node-only browser check driving the installed Edge | Playwright (a new dependency the maintainer declined) | It depends on Edge and Node being installed, and runs locally, not in CI | CI gets a browser on the runner (a separate decision) |
| One stylesheet, no framework | A CSS framework or bundler (a build step) | [NEEDS VERIFICATION] | [NEEDS VERIFICATION] |
