# fleet-dash Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `fleet-dash` command in the broker package that shows one batch as a local live page (`serve`) and
writes a finished batch as one self-contained, anonymized HTML file for the portfolio (`snapshot`), from one renderer.

**Architecture:** Python does everything that decides *what* leaves the machine: a pure allow-list trim of the
broker's two viewer answers (`dash/view.py`), a poller that keeps the last good answer (`dash/poller.py`), a
127.0.0.1-only FastAPI server holding the token and serving only the trimmed view (`dash/server.py`), and the
snapshot builder that inlines styles, script, fonts and data under a hash-based CSP (`dash/page.py`). One plain
JavaScript file (`dash/static/dash.js`) draws the headline, lanes, race chart and tables as SVG from that view, for
both the live page (polling `/data`) and the snapshot (inlined data plus a replay). Invented demo data (`dash/demo.py`)
feeds a headless-Edge browser check built on fleet-review's CDP helper.

**Tech Stack:** Python ≥ 3.11 (stdlib, FastAPI and uvicorn, already broker dependencies), pytest, uv; plain browser
JavaScript and SVG (no library, no build step); Node 22+ with headless Microsoft Edge over CDP (`review/tools/cdp.mjs`).

**Spec:** `docs/superpowers/specs/2026-12-03-fleet-dash-design.md` (binding) and
`docs/adr/0057-fleet-dash-live-page-and-snapshot.md` (Accepted). Read both before Task 1. The code this builds on:
`broker/src/fleet_broker/progress.py` (viewer env vars, URL rules, `fetch`, `clean`, `BATCH`),
`broker/src/fleet_broker/timeline.py` (`_classify`, `_num`, `_scene`, `_shot`, `_attempts`, `_load`,
`_latest_event`, `_write`, the `--save-json` format with `drawn_at`), the viewer endpoints in
`broker/src/fleet_broker/app.py` (`GET /batches/{batch}`, `GET /batches/{batch}/timeline`), and fleet-review's look
and tooling (`review/src/fleet_review/static/review.css`, `review/src/fleet_review/security.py`, `review/tools/cdp.mjs`,
`review/tools/browser-check.mjs`; ADR 0047).

## Global Constraints

- No broker change: `app.py`, `store.py` and the broker's endpoints stay as they are. fleet-dash only reads
  `GET /batches/{batch}` and `GET /batches/{batch}/timeline` with the viewer token.
- Configuration, verbatim from fleet-progress: `FLEET_VIEWER_TOKEN` (required), `FLEET_BROKER_URL` (default
  `http://127.0.0.1:8000`), `FLEET_ALLOW_HTTP=1` (plain http to a single-label name). Same error messages
  (`missing FLEET_VIEWER_TOKEN`, `FLEET_VIEWER_TOKEN has spaces or control characters`, `enqueue.check_url`'s
  messages). Exit codes: 0 fine, 1 the broker said no, 2 bad usage, configuration or file. Messages never contain the
  token. stderr lines start `fleet-dash: `.
- Commands, verbatim: `fleet-dash serve <batch> [--port N] [--label NAME=TEXT]... [--no-browser]`;
  `fleet-dash snapshot (<batch> | --from-json PATH | --demo) -o DIR [--label NAME=TEXT]... [--title T] [--caption C]
  [--no-anonymize] [--force]`; `fleet-dash demo [--port N] [--no-browser]`.
- The local server binds `127.0.0.1` only and prints `fleet-dash: http://127.0.0.1:<port>/?t=<key>`; every request
  without the key (then its cookie `dash_key_<port>`) gets 403. The browser talks only to that server.
- Polling: the server polls the broker every 5 s (`POLL_SECONDS = 5.0`); the page polls `/data` every 5 s
  (`POLL_MS = 5000`). The replay lasts 15 s (`REPLAY_MS = 15000`). The `aria-live` region speaks at most once a
  minute (`ANNOUNCE_MS = 60000`).
- The allow-list, verbatim (`dash/view.py`): job keys `scene, shot, state, worker, enqueued_at, leased_at, done_at,
  stopped_at, attempts`; view keys `title, caption, live, now, total, states, truncated, jobs, workers, headline`.
  Never: job ids, result keys, hashes, models, prompt versions, data classes, `lease_expires_at`, error texts, the
  broker URL, the token. Unknown broker fields are dropped by construction (fields are copied one by one).
- Snapshot worker names: a `--label` wins; every unlabelled worker becomes `GPU 1`, `GPU 2`... in order of first
  lease (`--no-anonymize` keeps raw names). The live page shows raw names unless labelled.
- Snapshot: writes `DIR/index.html` only; one file (styles, script, both fonts as `data:` URLs, data inlined), no
  network reference; refuses an existing `index.html` and any `DIR` inside a git working tree unless `--force`;
  stays under 2 MB for 2000 jobs (the broker's timeline cap).
- Look: the portfolio base tokens as fleet-review uses them (paper/ink, Fraunces headings, Public Sans text),
  light and dark by `prefers-color-scheme`. Six scene colours per theme, each at least 3:1 against `--paper` and
  `--raised` (a test checks). Retried and failed bars are told by pattern, not colour alone.
- JavaScript: no libraries, no build step, no network except the live page's own `/data`. Every data string is set
  with `textContent` or `setAttribute`; `dash.js` contains no `innerHTML`, `outerHTML`, `insertAdjacentHTML`,
  `document.write`, `eval(` or `new Function` (a test checks).
- Invented data only in tests, the demo and captures: workers `atlas`, `birch`, `cedar`; scenes `demo-s1`,
  `demo-s2`; batch `demo-batch`. Never copy a real saved timeline, a footage scene name or the maintainer's worker
  names into the repo.
- Python 3.11 syntax (no PEP 701 nested same-quote f-strings), ruff line length 100, no new dependencies.
- Commits: conventional subject; the body ends with the attribution lines your session's instructions give (at
  least `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`). Never commit absolute paths or personal info.
  Per task: run the narrow tests, then `pre-commit run --files <the task's files>`; the full `scripts/check.sh` runs
  once, in Task 7.
- Broker tests in this plan need no Postgres: run them as `uv run --directory broker pytest tests/<file> -q`.
- Mutation checks: `uv run --no-project scripts/mutate.py FILE FROM TO --pkg broker -- tests/<file>`; each listed
  one must print `CAUGHT`.

### Decisions made while planning (Task 7 records them in the spec)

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

## Review Focus

1. **Names that look like markup.** A worker label, scene or `--title` such as `</script><script>alert(1)</script>`
   must show as text on both pages and must not end the snapshot's data block. Tests: Task 4
   `test_data_block_round_trips_and_cannot_close_the_script`, `test_title_is_escaped_once`; Task 6
   `test_dash_js_has_no_html_sinks`.
2. **The broker goes away or the token is rotated mid-run.** The page keeps the last good picture, says how old it
   is and why ("the viewer token was refused"), and never shows a status text or URL. Tests: Task 3
   `test_failure_keeps_the_last_good_pair`, `test_error_kinds`; Task 5 `test_failed_poll_shows_the_kind_and_no_view`.
3. **The PC's clock differs from the broker's.** New bars must still appear and running bars must not stretch.
   Test: Task 5 `test_view_now_runs_on_the_broker_clock`.
4. **Nothing leased yet (a fresh or all-queued batch).** Both pages draw "No shot has started yet." with zeroed
   numbers, no exception. Tests: Task 2 `test_queued_jobs_are_counted_not_drawn`; Task 6 browser check
   "a batch with nothing leased".
5. **Odd or old input.** A saved timeline without `drawn_at`, jobs with strings for times, bools for shots,
   non-dict jobs: dropped or shown as unknown, never a crash. Tests: Task 2
   `test_malformed_jobs_do_not_crash`; Task 5 `test_snapshot_from_json_without_drawn_at_uses_the_latest_event`.

---

## File map

| Path | Action | Responsibility |
|---|---|---|
| `broker/src/fleet_broker/progress.py` | modify | `viewer_config(env)`: the shared env and URL check |
| `broker/src/fleet_broker/timeline.py` | modify | `parse_labels(items)`; use `viewer_config` |
| `broker/src/fleet_broker/dash/__init__.py` | create | package docstring |
| `broker/src/fleet_broker/dash/view.py` | create | the allow-list trim, naming, relative times, numbers |
| `broker/src/fleet_broker/dash/poller.py` | create | broker polling, last good pair, error kinds |
| `broker/src/fleet_broker/dash/page.py` | create | static allow-list, live page, snapshot inlining and CSP |
| `broker/src/fleet_broker/dash/static/page.html` | create | the one HTML template |
| `broker/src/fleet_broker/dash/static/dash.css` | create | tokens, scene palette, layout |
| `broker/src/fleet_broker/dash/static/dash.js` | create (stub in Task 4, full in Task 6) | the renderer |
| `broker/src/fleet_broker/dash/static/fonts/*` | copy | two woff2 files and two OFL licences |
| `broker/src/fleet_broker/dash/server.py` | create | the 127.0.0.1 app: guard, `/`, `/data`, `/static` |
| `broker/src/fleet_broker/dash/demo.py` | create | invented batch for `demo` and `snapshot --demo` |
| `broker/src/fleet_broker/dash/cli.py` | create | `fleet-dash serve | snapshot | demo` |
| `broker/pyproject.toml` | modify | console script `fleet-dash` |
| `broker/tests/test_progress.py`, `test_timeline_cli.py` | modify | tests for the two shared helpers |
| `broker/tests/test_dash_view.py`, `test_dash_poller.py`, `test_dash_page.py`, `test_dash_server.py`, `test_dash_cli.py`, `test_dash_demo.py`, `test_dash_js.py` | create | unit tests |
| `review/tools/cdp.mjs` | modify | `startServer(project, args)`; `startDemo` uses it |
| `broker/tools/dash-check.mjs` | create | headless-Edge check and optional screenshots |
| `docs/runbook.md`, `docs/learning-log.md`, the spec | modify | how to run it, what was learned, planning decisions |

---

### Task 1: Shared viewer config and label parsing

**Model tier:** haiku (a mechanical extraction under existing tests).

**Files:**
- Modify: `broker/src/fleet_broker/progress.py:153-200` (main's token and URL block)
- Modify: `broker/src/fleet_broker/timeline.py:503-528` (label loop and token block)
- Test: `broker/tests/test_progress.py`, `broker/tests/test_timeline_cli.py`

**Interfaces:**
- Produces: `progress.viewer_config(env: dict[str, str]) -> tuple[str, str, bool]` returning
  `(base_url, token, allow_http)`, raising `ValueError` with fleet-progress's exact messages.
  `timeline.parse_labels(items: list[str]) -> dict[str, str]`, raising `ValueError("--label wants NAME=TEXT, got '...'")`.

- [ ] **Step 1: Write the failing tests**

Append to `broker/tests/test_progress.py`:

```python
def test_viewer_config_reads_and_checks_the_environment():
    env = {
        "FLEET_VIEWER_TOKEN": "fake\n",
        "FLEET_BROKER_URL": "https://broker.example.test",
    }
    assert progress.viewer_config(env) == ("https://broker.example.test", "fake", False)
    assert progress.viewer_config({"FLEET_VIEWER_TOKEN": "t"}) == (
        "http://127.0.0.1:8000",
        "t",
        False,
    )


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "missing FLEET_VIEWER_TOKEN"),
        ({"FLEET_VIEWER_TOKEN": "a b"}, "FLEET_VIEWER_TOKEN has spaces or control characters"),
        ({"FLEET_VIEWER_TOKEN": "a\x1bb"}, "FLEET_VIEWER_TOKEN has spaces or control characters"),
    ],
)
def test_viewer_config_refuses_a_bad_token(env, message):
    with pytest.raises(ValueError, match=message):
        progress.viewer_config(env)


def test_viewer_config_refuses_plain_http_to_a_remote_host():
    env = {"FLEET_VIEWER_TOKEN": "secret-token", "FLEET_BROKER_URL": "http://broker.example.test"}
    with pytest.raises(ValueError) as e:
        progress.viewer_config(env)
    assert "secret-token" not in str(e.value)
```

(If `test_progress.py` does not import `pytest` and `progress` under those names, add
`import pytest` and `from fleet_broker import progress` at the top.)

Append to `broker/tests/test_timeline_cli.py`:

```python
def test_parse_labels():
    assert timeline.parse_labels(["pc=Maintainer PC", "a=b=c"]) == {
        "pc": "Maintainer PC",
        "a": "b=c",
    }
    assert timeline.parse_labels([]) == {}
    for bad in ("nolabel", "=text", "name="):
        with pytest.raises(ValueError, match="--label wants NAME=TEXT"):
            timeline.parse_labels([bad])
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --directory broker pytest tests/test_progress.py tests/test_timeline_cli.py -q -k "viewer_config or parse_labels"`
Expected: FAIL with `AttributeError: module 'fleet_broker.progress' has no attribute 'viewer_config'` (and the same
for `parse_labels`).

- [ ] **Step 3: Implement**

In `progress.py`, add above `main`:

```python
def viewer_config(env: dict[str, str]) -> tuple[str, str, bool]:
    """(base_url, token, allow_http) from the environment, checked. Shared by fleet-progress,
    fleet-timeline and fleet-dash. ValueError messages never contain the token."""
    token = env.get("FLEET_VIEWER_TOKEN", "").strip()  # a secret store may add "\n"
    if not token:
        raise ValueError("missing FLEET_VIEWER_TOKEN")
    if not (token.isascii() and token.isprintable() and " " not in token):
        raise ValueError("FLEET_VIEWER_TOKEN has spaces or control characters")  # never echoed
    base_url = env.get("FLEET_BROKER_URL", "http://127.0.0.1:8000")
    allow_http = env.get("FLEET_ALLOW_HTTP") == "1"
    enqueue.check_url(base_url, allow_http, "viewer")
    return base_url, token, allow_http
```

In `progress.main`, replace everything from `token = env.get("FLEET_VIEWER_TOKEN", ...` through
`enqueue.check_url(base_url, allow_http, "viewer")` (inside the `try`) with:

```python
    try:
        base_url, token, allow_http = viewer_config(env)
        while True:
```

keeping the loop body and the `except ValueError as e: return fail(str(e))` unchanged (the messages and exit code 2
stay the same).

In `timeline.py`, add above `render`:

```python
def parse_labels(items: list[str]) -> dict[str, str]:
    """`--label NAME=TEXT` items -> {NAME: TEXT}; shared with fleet-dash."""
    labels: dict[str, str] = {}
    for item in items:
        name, sep, text = item.partition("=")
        if not (sep and name and text):
            raise ValueError(f"--label wants NAME=TEXT, got {item!r}")
        labels[name] = text
    return labels
```

In `timeline.main`, replace the `labels` loop with:

```python
    try:
        labels = parse_labels(args.label)
    except ValueError as e:
        return fail(str(e))
```

and in the fetch branch replace the token lines through `enqueue.check_url(...)` with
`base_url, token, allow_http = progress.viewer_config(env)` (it is already inside the `try` that turns `ValueError`
into exit 2). Remove `enqueue` from timeline's imports only if nothing else there uses it.

- [ ] **Step 4: Run the narrow tests, then both whole files**

Run: `uv run --directory broker pytest tests/test_progress.py tests/test_timeline_cli.py -q`
Expected: all pass (the existing tests pin the unchanged messages and exit codes).

- [ ] **Step 5: Mutation check**

Run: `uv run --no-project scripts/mutate.py broker/src/fleet_broker/timeline.py "if not (sep and name and text):" "if not (sep and name):" --pkg broker -- tests/test_timeline_cli.py`
Expected: `CAUGHT`.

- [ ] **Step 6: Commit**

```bash
pre-commit run --files broker/src/fleet_broker/progress.py broker/src/fleet_broker/timeline.py broker/tests/test_progress.py broker/tests/test_timeline_cli.py
git add broker/src/fleet_broker/progress.py broker/src/fleet_broker/timeline.py broker/tests/test_progress.py broker/tests/test_timeline_cli.py
git commit -F - <<'EOF'
refactor(broker): share the viewer config and label parsing (for fleet-dash, ADR 0057)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 2: The trimmed view (allow-list, naming, relative times, numbers)

**Model tier:** sonnet (the security boundary; many small rules).

**Files:**
- Create: `broker/src/fleet_broker/dash/__init__.py`, `broker/src/fleet_broker/dash/view.py`
- Test: `broker/tests/test_dash_view.py`

**Interfaces:**
- Consumes: `progress.clean`, `timeline._classify(j, now) -> (kind, worker|None)`, `timeline._num`,
  `timeline._scene`, `timeline._shot`, `timeline._attempts`.
- Produces:
  - `view.STATES = ("queued", "leased", "done", "dead", "cancelled")`, `view.JOB_KEYS`, `view.VIEW_KEYS` (frozensets),
    `view.NAME_MAX = 64`, `view.RATE_WINDOW = 600.0`.
  - `view.trim(detail: dict | None, tl: dict, now: float, *, labels: dict[str, str] | None = None,
    anonymize: bool = False, live: bool = True, title: str | None = None, caption: str | None = None) -> dict`
    returning `{title, caption, live, now, total, states, truncated, jobs, workers, headline}` where each job is
    `{scene, shot, state, worker, enqueued_at, leased_at, done_at, stopped_at, attempts}`, `workers` is
    `[{name, done, median_seconds, failures}]` in first-lease order, and `headline` is `{done, total,
    elapsed_seconds, per_minute, eta_seconds, duration_seconds}` (unused ones `None`). With `live=False`, every time
    (and `now`) is seconds from the batch's first event.
  - `view.worker_names(jobs, now, labels, anonymize) -> dict[str, str]` (raw -> shown).

- [ ] **Step 1: Write the failing tests**

Create `broker/tests/test_dash_view.py`:

```python
"""fleet-dash's trimmed view (ADR 0057): the allow-list, worker naming, relative times and the numbers.
Plain dicts in, plain dicts out: no broker, no network. All data here is invented."""

import json

import pytest
from fleet_broker.dash import view

NOW = 1_800_000_000.0
T0 = NOW - 1000.0
SECRETS = (
    "JOB-SENTINEL", "MODEL-SENTINEL", "PV-SENTINEL", "CLASS-SENTINEL", "EXTRA-SENTINEL",
    "ERR-SENTINEL", "HASH-SENTINEL",
)  # fmt: skip


def job(n, state="done", by="pc", leased_at=T0, done_at=None, **kw):
    if done_at is None and state == "done" and leased_at is not None:
        done_at = leased_at + 30
    j = {
        "job_id": f"JOB-SENTINEL-{n}", "scene": "ch1-s7", "shot": n, "state": state, "attempts": 1,
        "model": "MODEL-SENTINEL", "prompt_version": "PV-SENTINEL", "data_class": "CLASS-SENTINEL",
        "enqueued_at": T0 - 10, "leased_at": leased_at, "lease_expires_at": None,
        "leased_by": by, "done_at": done_at, "done_by": by if state == "done" else None,
        "input_sha256": "HASH-SENTINEL", "unknown_field": "EXTRA-SENTINEL",
    }  # fmt: skip
    j.update(kw)
    return j


def detail(**states):
    s = {"queued": 0, "leased": 0, "done": 0, "dead": 0, "cancelled": 0, **states}
    return {
        "batch": "b1", "total": sum(s.values()), "states": s, "as_of": NOW,
        "models": {"MODEL-SENTINEL": 1}, "data_classes": {"CLASS-SENTINEL": 1},
        "workers": [{"name": "pc", "done": 1, "last_activity": NOW}],
        "stuck": {"retried": 0, "expired_leases": [], "dead": [
            {"job_id": "JOB-SENTINEL-9", "last_error": "ERR-SENTINEL", "attempts": 3, "last_leased_by": "pc"}]},
        "unknown_top": "EXTRA-SENTINEL",
    }  # fmt: skip


def tl(*jobs, truncated=False):
    return {
        "batch": "b1",
        "jobs": list(jobs),
        "truncated": truncated,
        "unknown_top": "EXTRA-SENTINEL",
    }


def test_only_allow_listed_fields_leave():
    jobs = (job(1), job(2, by="laptop"), job(3, state="dead", lease_expires_at=T0 + 50))
    v = view.trim(detail(done=2, dead=1), tl(*jobs), NOW)
    text = json.dumps(v)
    for secret in SECRETS:
        assert secret not in text
    assert set(v) == view.VIEW_KEYS
    assert all(set(j) == view.JOB_KEYS for j in v["jobs"])
    assert view.JOB_KEYS == {
        "scene", "shot", "state", "worker", "enqueued_at", "leased_at", "done_at", "stopped_at", "attempts",
    }  # fmt: skip


def test_snapshot_anonymizes_in_order_of_first_lease():
    jobs = (
        job(1, by="zeta", leased_at=T0 + 20),
        job(2, by="alpha", leased_at=T0 + 40),
        job(3, by="mid"),
    )
    v = view.trim(None, tl(*jobs), NOW, anonymize=True, live=False)
    assert [w["name"] for w in v["workers"]] == ["GPU 1", "GPU 2", "GPU 3"]
    assert [j["worker"] for j in v["jobs"]] == ["GPU 2", "GPU 3", "GPU 1"]
    for raw in ("zeta", "alpha", "mid"):
        assert raw not in json.dumps(v)


def test_a_label_wins_and_numbering_counts_unlabelled_workers_only():
    jobs = (job(1, by="a"), job(2, by="b", leased_at=T0 + 10), job(3, by="c", leased_at=T0 + 20))
    v = view.trim(None, tl(*jobs), NOW, labels={"a": "Main PC"}, anonymize=True, live=False)
    assert [w["name"] for w in v["workers"]] == ["Main PC", "GPU 1", "GPU 2"]


def test_live_keeps_raw_names_unless_labelled():
    v = view.trim(
        None, tl(job(1, by="a"), job(2, by="b", leased_at=T0 + 5)), NOW, labels={"b": "Laptop"}
    )
    assert [w["name"] for w in v["workers"]] == ["a", "Laptop"]


def test_two_workers_with_one_label_share_a_lane():
    v = view.trim(None, tl(job(1, by="a"), job(2, by="b")), NOW, labels={"a": "Same", "b": "Same"})
    assert v["workers"] == [{"name": "Same", "done": 2, "median_seconds": 30.0, "failures": 0}]


def test_snapshot_times_are_relative_to_the_first_event():
    v = view.trim(None, tl(job(1)), NOW, live=False)
    j = v["jobs"][0]
    assert (j["enqueued_at"], j["leased_at"], j["done_at"]) == (0.0, 10.0, 40.0)
    assert v["now"] == NOW - (T0 - 10)


def test_live_times_stay_absolute():
    v = view.trim(None, tl(job(1)), NOW)
    assert v["jobs"][0]["leased_at"] == T0
    assert v["now"] == NOW


def test_running_stalled_and_dead_from_the_lease_expiry():
    jobs = (
        job(1, state="leased", lease_expires_at=NOW + 60),
        job(2, state="leased", lease_expires_at=NOW - 5),
        job(
            3, state="dead", lease_expires_at=NOW + 100
        ),  # died by /fail: the old expiry may be ahead
        job(4, state="dead"),  # no expiry at all
    )
    got = [(j["state"], j["stopped_at"]) for j in view.trim(None, tl(*jobs), NOW)["jobs"]]
    assert got == [("running", None), ("stalled", NOW - 5), ("dead", NOW), ("dead", T0)]


def test_queued_jobs_are_counted_not_drawn():
    v = view.trim(None, tl(job(1, state="queued", leased_at=None, leased_by=None)), NOW)
    assert v["workers"] == []
    assert v["jobs"][0]["worker"] is None and v["jobs"][0]["state"] == "queued"
    assert v["states"]["queued"] == 1 and v["total"] == 1
    assert v["headline"]["elapsed_seconds"] is None and v["headline"]["per_minute"] is None


def test_states_come_from_the_batch_answer_when_there_is_one():
    v = view.trim(detail(done=5000, queued=10), tl(job(1), truncated=True), NOW)
    assert v["total"] == 5010 and v["states"]["done"] == 5000
    assert v["truncated"] is True


def test_malformed_jobs_do_not_crash():
    jobs = [
        {}, job(1, leased_at="yesterday", done_at=T0), job(2, shot=True, attempts=-1, scene=5),
        "not a job",
    ]  # fmt: skip
    v = view.trim(None, {"batch": "b1", "jobs": jobs}, NOW)
    assert len(v["jobs"]) == 3
    assert [(j["state"], j["worker"]) for j in v["jobs"][:2]] == [
        ("unknown", None),
        ("unknown", None),
    ]
    assert v["jobs"][1]["leased_at"] is None
    assert (
        v["jobs"][2]["shot"] is None
        and v["jobs"][2]["attempts"] is None
        and v["jobs"][2]["scene"] is None
    )
    assert [w["name"] for w in v["workers"]] == ["pc"]


def test_names_are_cleaned_and_capped():
    v = view.trim(None, tl(job(1, by="\x1b[31m" + "x" * 100)), NOW)
    name = v["workers"][0]["name"]
    assert "\x1b" not in name and len(name) == view.NAME_MAX


def test_headline_live_rate_over_the_elapsed_time_and_eta():
    start = NOW - 300
    done = [job(n, leased_at=start + 10 * n, done_at=start + 10 * n + 40) for n in range(6)]
    v = view.trim(detail(done=6, queued=3, leased=1), tl(*done), NOW)
    h = v["headline"]
    assert h["elapsed_seconds"] == 300 and h["per_minute"] == 1.2
    assert h["eta_seconds"] == pytest.approx(200)
    assert h["done"] == 6 and h["total"] == 10 and h["duration_seconds"] is None


def test_headline_live_rate_counts_the_last_10_minutes_only():
    old = job(1, leased_at=NOW - 1200, done_at=NOW - 900)
    recent = [job(n, leased_at=NOW - 500, done_at=NOW - 100 * n) for n in (2, 3, 4)]
    h = view.trim(detail(done=4, queued=3), tl(old, *recent), NOW)["headline"]
    assert h["per_minute"] == 0.3 and h["eta_seconds"] == pytest.approx(600)


def test_headline_snapshot_duration_and_rate():
    jobs = (job(1, done_at=T0 + 30), job(2, leased_at=T0 + 30, done_at=T0 + 90))
    h = view.trim(None, tl(*jobs), NOW, live=False)["headline"]
    assert h["duration_seconds"] == 90 and h["per_minute"] == 1.33
    assert h["elapsed_seconds"] is None and h["eta_seconds"] is None


def test_worker_stats_median_and_failures():
    jobs = (
        job(1, done_at=T0 + 10), job(2, done_at=T0 + 20), job(3, done_at=T0 + 60),
        job(4, state="dead", lease_expires_at=T0 + 5),
    )  # fmt: skip
    assert view.trim(None, tl(*jobs), NOW)["workers"] == [
        {"name": "pc", "done": 3, "median_seconds": 20.0, "failures": 1}
    ]
```

- [ ] **Step 2: Run to see it fail**

Run: `uv run --directory broker pytest tests/test_dash_view.py -q`
Expected: collection error `ModuleNotFoundError: No module named 'fleet_broker.dash'`.

- [ ] **Step 3: Implement**

Create `broker/src/fleet_broker/dash/__init__.py`:

```python
"""fleet-dash (ADR 0057): one batch as a local live page or a static portfolio snapshot."""
```

Create `broker/src/fleet_broker/dash/view.py`:

```python
"""fleet-dash's trimmed view (ADR 0057): the only fields that leave the local server or enter a snapshot.

Built field by field (an allow-list), so anything the broker adds later stays out until it is added here.
Job ids, result keys, hashes, models, prompt versions, data classes, lease expiries, error texts, the broker
URL and the token never appear. Strings are cleaned of control characters and capped. Pure functions.
"""

import statistics

from .. import progress, timeline

STATES = ("queued", "leased", "done", "dead", "cancelled")
JOB_KEYS = frozenset(
    {
        "scene",
        "shot",
        "state",
        "worker",
        "enqueued_at",
        "leased_at",
        "done_at",
        "stopped_at",
        "attempts",
    }
)
VIEW_KEYS = frozenset(
    {
        "title",
        "caption",
        "live",
        "now",
        "total",
        "states",
        "truncated",
        "jobs",
        "workers",
        "headline",
    }
)
NAME_MAX = 64
RATE_WINDOW = 600.0  # live shots per minute: the last 10 minutes
_num = timeline._num


def _text(value, limit: int = NAME_MAX) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    value = progress.clean(value)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _count(value) -> int:
    return int(value) if _num(value) and value >= 0 else 0


def _states(detail: dict | None, jobs: list[dict]) -> tuple[int, dict[str, int]]:
    """Counts by state: the batch answer's when there is one (it sees past the timeline's 2000-job cap),
    else counted from the jobs (a saved timeline has no batch answer)."""
    if (
        isinstance(detail, dict)
        and isinstance(detail.get("states"), dict)
        and _num(detail.get("total"))
    ):
        return _count(detail["total"]), {k: _count(detail["states"].get(k)) for k in STATES}
    states = dict.fromkeys(STATES, 0)
    for j in jobs:
        if j.get("state") in states:
            states[j["state"]] += 1
    return len(jobs), states


def worker_names(
    jobs: list[dict], now: float, labels: dict[str, str], anonymize: bool
) -> dict[str, str]:
    """Raw worker name -> the name shown, in order of first lease. A label wins; with `anonymize`,
    every unlabelled worker becomes "GPU 1", "GPU 2"... (only unlabelled workers are counted)."""
    first: dict[str, float] = {}
    for j in jobs:
        _, worker = timeline._classify(j, now)
        if worker is not None and (worker not in first or j["leased_at"] < first[worker]):
            first[worker] = j["leased_at"]
    names: dict[str, str] = {}
    n = 0
    for worker in sorted(first, key=lambda w: (first[w], w)):
        if worker in labels:
            names[worker] = _text(labels[worker]) or "?"
        elif anonymize:
            n += 1
            names[worker] = f"GPU {n}"
        else:
            names[worker] = _text(worker) or "?"
    return names


def worker_stats(jobs: list[dict], order: list[str]) -> list[dict]:
    out = []
    for name in order:
        mine = [j for j in jobs if j["worker"] == name]
        secs = [j["done_at"] - j["leased_at"] for j in mine if j["state"] == "done"]
        out.append(
            {
                "name": name,
                "done": len(secs),
                "median_seconds": round(statistics.median(secs), 1) if secs else None,
                "failures": sum(1 for j in mine if j["state"] == "dead"),
            }
        )
    return out


def headline(jobs: list[dict], total: int, states: dict[str, int], now: float, live: bool) -> dict:
    h = {
        "done": states["done"], "total": total, "elapsed_seconds": None, "per_minute": None,
        "eta_seconds": None, "duration_seconds": None,
    }  # fmt: skip
    starts = [j["leased_at"] for j in jobs if j["worker"] is not None]
    if not starts:
        return h
    start = min(starts)
    finishes = [j["done_at"] for j in jobs if j["state"] == "done"]
    if live:
        elapsed = max(0.0, now - start)
        window = min(RATE_WINDOW, elapsed)
        h["elapsed_seconds"] = elapsed
        if window > 0:
            per_second = sum(1 for t in finishes if t > now - window) / window
            h["per_minute"] = round(per_second * 60, 2)
            left = states["queued"] + states["leased"]
            h["eta_seconds"] = 0.0 if left == 0 else (left / per_second if per_second else None)
    else:
        end = max(finishes, default=start)
        h["duration_seconds"] = end - start
        if end > start:
            h["per_minute"] = round(len(finishes) / ((end - start) / 60), 2)
    return h


def trim(
    detail: dict | None,
    tl: dict,
    now: float,
    *,
    labels: dict[str, str] | None = None,
    anonymize: bool = False,
    live: bool = True,
    title: str | None = None,
    caption: str | None = None,
) -> dict:
    """The view the page draws. `live=False` (a snapshot) makes every time relative to the first event."""
    raw = [j for j in tl.get("jobs") or [] if isinstance(j, dict)]
    names = worker_names(raw, now, labels or {}, anonymize)
    events = [j[k] for j in raw for k in ("enqueued_at", "leased_at", "done_at") if _num(j.get(k))]
    shift = 0.0 if live else min(events, default=now)

    def at(value):
        return value - shift if _num(value) else None

    jobs = []
    for j in raw:
        kind, worker = timeline._classify(j, now)
        stopped = None
        if kind in ("stalled", "dead"):
            expiry = j.get("lease_expires_at")
            stopped = max(min(expiry, now), j["leased_at"]) if _num(expiry) else j["leased_at"]
        jobs.append(
            {
                "scene": _text(timeline._scene(j)),
                "shot": timeline._shot(j),
                "state": "unknown" if kind == "nolease" else kind,
                "worker": names[worker] if worker is not None else None,
                "enqueued_at": at(j.get("enqueued_at")),
                "leased_at": at(j.get("leased_at")),
                "done_at": at(j.get("done_at")) if kind == "done" else None,
                "stopped_at": at(stopped),
                "attempts": timeline._attempts(j),
            }
        )
    total, states = _states(detail, raw)
    shown_now = now - shift
    return {
        "title": title if title is not None else (_text(tl.get("batch")) or "batch"),
        "caption": caption,
        "live": live,
        "now": shown_now,
        "total": total,
        "states": states,
        "truncated": tl.get("truncated") is True,
        "jobs": jobs,
        "workers": worker_stats(jobs, list(dict.fromkeys(names.values()))),
        "headline": headline(jobs, total, states, shown_now, live),
    }
```

Note: `timeline._shot` accepts any int; `_scene` any non-empty string (then capped here). `_num` rejects bools,
NaN, infinities and values past `1e12`, so no NaN reaches JSON.

- [ ] **Step 4: Run the tests**

Run: `uv run --directory broker pytest tests/test_dash_view.py -q`
Expected: all pass.

- [ ] **Step 5: Mutation checks**

```bash
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/view.py 'names[worker] = f"GPU {n}"' 'names[worker] = worker' --pkg broker -- tests/test_dash_view.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/view.py 'shift = 0.0 if live else min(events, default=now)' 'shift = 0.0' --pkg broker -- tests/test_dash_view.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/view.py 'stopped = max(min(expiry, now), j["leased_at"])' 'stopped = max(expiry, j["leased_at"])' --pkg broker -- tests/test_dash_view.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/view.py 'window = min(RATE_WINDOW, elapsed)' 'window = elapsed' --pkg broker -- tests/test_dash_view.py
```

Expected: `CAUGHT` for each.

- [ ] **Step 6: Commit**

```bash
pre-commit run --files broker/src/fleet_broker/dash/__init__.py broker/src/fleet_broker/dash/view.py broker/tests/test_dash_view.py
git add broker/src/fleet_broker/dash/__init__.py broker/src/fleet_broker/dash/view.py broker/tests/test_dash_view.py
git commit -F - <<'EOF'
feat(dash): the trimmed batch view, an allow-list (ADR 0057)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 3: The poller

**Model tier:** haiku (small, fully specified).

**Files:**
- Create: `broker/src/fleet_broker/dash/poller.py`
- Test: `broker/tests/test_dash_poller.py`

**Interfaces:**
- Consumes: a `fetch(path: str) -> tuple[int, dict | None]` callable (the CLI wraps `progress.fetch`; status 0 means
  no answer; `progress.fetch` may raise `ValueError`).
- Produces: `poller.POLL_SECONDS = 5.0`; `poller.error_kind(status: int) -> str` (one of `token_refused`,
  `no_batch`, `unreachable`, `bad_answer`); `poller.Poller(batch: str, fetch, clock=time.time)` with attribute
  `batch`, `poll_once() -> None`, `latest() -> tuple[dict | None, dict | None, float | None, str | None]` =
  `(detail, timeline, good_at, error)`, and `run_forever(stop: threading.Event, interval: float = POLL_SECONDS)`.

- [ ] **Step 1: Write the failing tests**

Create `broker/tests/test_dash_poller.py`:

```python
"""fleet-dash's broker polling (ADR 0057): a pair of answers, the last good pair kept, error kinds only."""

import threading

import pytest
from fleet_broker.dash.poller import Poller, error_kind

D1 = {"batch": "b1", "total": 1, "as_of": 1.0}
T1 = {"batch": "b1", "jobs": [], "truncated": False}
D2 = {"batch": "b1", "total": 2, "as_of": 2.0}
T2 = {"batch": "b1", "jobs": [{"scene": "s"}], "truncated": False}


class Fake:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.paths = []

    def __call__(self, path):
        self.paths.append(path)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_a_good_poll_keeps_the_pair():
    fake = Fake((200, D1), (200, T1))
    p = Poller("b1", fake, clock=lambda: 10.0)
    p.poll_once()
    assert p.latest() == (D1, T1, 10.0, None)
    assert fake.paths == ["/batches/b1", "/batches/b1/timeline"]


def test_failure_keeps_the_last_good_pair():
    t = [10.0]
    p = Poller("b1", Fake((200, D1), (200, T1), (0, None)), clock=lambda: t[0])
    p.poll_once()
    t[0] = 20.0
    p.poll_once()
    assert p.latest() == (D1, T1, 10.0, "unreachable")


def test_a_half_failed_poll_keeps_the_previous_pair():
    p = Poller("b1", Fake((200, D1), (200, T1), (200, D2), (503, None)), clock=lambda: 1.0)
    p.poll_once()
    p.poll_once()
    assert p.latest()[:2] == (D1, T1)


def test_a_recovered_poll_clears_the_error():
    p = Poller("b1", Fake((401, None), (200, D2), (200, T2)), clock=lambda: 5.0)
    p.poll_once()
    assert p.latest() == (None, None, None, "token_refused")
    p.poll_once()
    assert p.latest() == (D2, T2, 5.0, None)


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "token_refused"), (403, "token_refused"), (404, "no_batch"), (0, "unreachable"),
     (429, "unreachable"), (503, "unreachable"), (400, "bad_answer"), (302, "bad_answer")],
)  # fmt: skip
def test_error_kinds(status, kind):
    assert error_kind(status) == kind


@pytest.mark.parametrize(
    "answers",
    [
        ((200, ["not", "a", "dict"]),),
        ((200, D1), (200, {"jobs": "nope"})),
        ((200, D1), (200, {"jobs": [1, 2]})),
        (ValueError("the request could not be sent"),),
    ],
)
def test_bad_answers_store_nothing(answers):
    p = Poller("b1", Fake(*answers))
    p.poll_once()
    assert p.latest() == (None, None, None, "bad_answer")


def test_an_unexpected_transport_error_is_unreachable():
    p = Poller("b1", Fake(OSError("connection reset")))
    p.poll_once()
    assert p.latest()[3] == "unreachable"


def test_run_forever_stops_on_the_event():
    stop = threading.Event()
    calls = []

    def fetch(path):
        calls.append(path)
        if len(calls) == 2:
            stop.set()
        return 200, (T1 if path.endswith("/timeline") else D1)

    Poller("b1", fetch).run_forever(stop, interval=0)
    assert len(calls) == 2
```

- [ ] **Step 2: Run to see it fail**

Run: `uv run --directory broker pytest tests/test_dash_poller.py -q`
Expected: `ModuleNotFoundError: No module named 'fleet_broker.dash.poller'`.

- [ ] **Step 3: Implement**

Create `broker/src/fleet_broker/dash/poller.py`:

```python
"""fleet-dash serve's broker polling (ADR 0057): every POLL_SECONDS, GET the batch and its timeline with
the viewer token, as a pair; keep the last good pair when a poll fails. Only an error kind leaves this
module (token_refused, no_batch, unreachable, bad_answer), never a status text, URL or token."""

import threading
import time
from collections.abc import Callable

POLL_SECONDS = 5.0
Fetch = Callable[[str], tuple[int, dict | None]]


def error_kind(status: int) -> str:
    if status in (401, 403):
        return "token_refused"
    if status == 404:
        return "no_batch"
    if status in (0, 429) or status >= 500:
        return "unreachable"
    return "bad_answer"


class _Refused(Exception):
    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class Poller:
    def __init__(self, batch: str, fetch: Fetch, clock: Callable[[], float] = time.time):
        self.batch = batch
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.Lock()
        self._detail: dict | None = None
        self._timeline: dict | None = None
        self._good_at: float | None = None
        self._error: str | None = None

    def _get(self, path: str) -> dict:
        try:
            status, body = self._fetch(path)
        except ValueError:  # progress.fetch: the request could not be sent
            raise _Refused("bad_answer") from None
        except Exception:  # a transport error urllib does not wrap (e.g. IncompleteRead)
            raise _Refused("unreachable") from None
        if status != 200:
            raise _Refused(error_kind(status))
        if not isinstance(body, dict):
            raise _Refused("bad_answer")
        return body

    def poll_once(self) -> None:
        try:
            detail = self._get(f"/batches/{self.batch}")
            tl = self._get(f"/batches/{self.batch}/timeline")
            jobs = tl.get("jobs")
            if not (isinstance(jobs, list) and all(isinstance(j, dict) for j in jobs)):
                raise _Refused("bad_answer")
        except _Refused as e:
            with self._lock:
                self._error = e.kind
            return
        with self._lock:
            self._detail, self._timeline = detail, tl
            self._good_at, self._error = self._clock(), None

    def latest(self) -> tuple[dict | None, dict | None, float | None, str | None]:
        with self._lock:
            return self._detail, self._timeline, self._good_at, self._error

    def run_forever(self, stop: threading.Event, interval: float = POLL_SECONDS) -> None:
        while not stop.is_set():
            self.poll_once()
            stop.wait(interval)
```

- [ ] **Step 4: Run the tests**

Run: `uv run --directory broker pytest tests/test_dash_poller.py -q`
Expected: all pass.

- [ ] **Step 5: Mutation check**

Run: `uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/poller.py "self._error = e.kind" "self._error, self._detail = e.kind, None" --pkg broker -- tests/test_dash_poller.py`
Expected: `CAUGHT`.

- [ ] **Step 6: Commit**

```bash
pre-commit run --files broker/src/fleet_broker/dash/poller.py broker/tests/test_dash_poller.py
git add broker/src/fleet_broker/dash/poller.py broker/tests/test_dash_poller.py
git commit -F - <<'EOF'
feat(dash): poll the broker and keep the last good answer (ADR 0057)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 4: The page: template, styles, fonts, snapshot inlining

**Model tier:** sonnet (CSP and escaping need care; the CSS is given).

**Files:**
- Create: `broker/src/fleet_broker/dash/page.py`, `broker/src/fleet_broker/dash/static/page.html`,
  `broker/src/fleet_broker/dash/static/dash.css`, `broker/src/fleet_broker/dash/static/dash.js` (a stub; Task 6
  writes the renderer)
- Copy: `review/src/fleet_review/static/fonts/{fraunces-latin-full-normal.woff2, public-sans-latin-wght-normal.woff2,
  LICENSE-fraunces.txt, LICENSE-public-sans.txt}` to `broker/src/fleet_broker/dash/static/fonts/`
- Test: `broker/tests/test_dash_page.py`

**Interfaces:**
- Produces: `page.ASSETS: dict[str, str]` (served name -> content type: `dash.css`, `dash.js`, the two woff2);
  `page.asset(name: str) -> bytes` (`KeyError` outside `ASSETS`); `page.live_page(title: str) -> str`;
  `page.snapshot_page(v: dict) -> str`; `page.json_for_html(obj) -> str`; `page.source_hash(text: str) -> str`
  (`"sha256-<base64>"`).
- The template's element ids, used by Task 6 (verbatim): `title`, `caption`, `status`, `headline`, `announce`,
  `replay`, `play`, `pause`, `restart`, `replay-clock`, `lanes`, `tip`, `scene-key`, `lanes-table`, `race`,
  `race-table`, `workers-sec`, `workers`, `foot`, `data` (snapshot only). Pattern ids: `p-retry`, `p-failed`.
  `<body data-mode="live|snapshot">`.

- [ ] **Step 1: Copy the fonts (why: the broker wheel must carry what it inlines; it cannot depend on fleet-review)**

```bash
mkdir -p broker/src/fleet_broker/dash/static/fonts
cp review/src/fleet_review/static/fonts/fraunces-latin-full-normal.woff2 \
   review/src/fleet_review/static/fonts/public-sans-latin-wght-normal.woff2 \
   review/src/fleet_review/static/fonts/LICENSE-fraunces.txt \
   review/src/fleet_review/static/fonts/LICENSE-public-sans.txt \
   broker/src/fleet_broker/dash/static/fonts/
```

The italic Public Sans is not copied: the dash has no italics. The broker image (`COPY src ./src`) grows by about
150 KB; no Dockerfile change.

- [ ] **Step 2: Write the failing tests**

Create `broker/tests/test_dash_page.py`:

```python
"""fleet-dash's page (ADR 0057): the static allow-list, the live page, and the snapshot: one file, no
network reference, data that cannot close its script element, a CSP that matches its inline code,
scene colours that hold 3:1 in both themes."""

import json
import re

import pytest
from fleet_broker.dash import page


def tiny_view(**kw):
    v = {
        "title": "b1", "caption": None, "live": False, "now": 100.0, "total": 1, "truncated": False,
        "states": {"queued": 0, "leased": 0, "done": 1, "dead": 0, "cancelled": 0},
        "jobs": [{"scene": "s1", "shot": 1, "state": "done", "worker": "GPU 1", "enqueued_at": 0.0,
                  "leased_at": 10.0, "done_at": 40.0, "stopped_at": None, "attempts": 1}],
        "workers": [{"name": "GPU 1", "done": 1, "median_seconds": 30.0, "failures": 0}],
        "headline": {"done": 1, "total": 1, "elapsed_seconds": None, "per_minute": 2.0,
                     "eta_seconds": None, "duration_seconds": 30.0},
    }  # fmt: skip
    v.update(kw)
    return v


def data_block(html: str) -> str:
    return re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(
        1
    )


def test_snapshot_is_self_contained():
    html = page.snapshot_page(tiny_view())
    bare = html.replace(
        "http://www.w3.org/2000/svg", ""
    )  # the SVG namespace is a name, not a fetch
    assert "http://" not in bare and "https://" not in bare
    assert not re.search(r"\b(?:src|href)\s*=", html)
    assert not re.search(r"url\((?!\"data:|#)", html)
    assert html.count('url("data:font/woff2;base64,') == 2


def test_data_block_round_trips_and_cannot_close_the_script():
    evil = "</script><script>alert(1)</script><!--"
    v = tiny_view(title="t", caption=evil)
    v["workers"][0]["name"] = evil
    html = page.snapshot_page(v)
    block = data_block(html)
    assert "</script" not in block.lower() and "<!--" not in block
    assert json.loads(block) == v


def test_title_is_escaped_once():
    html = page.snapshot_page(tiny_view(title="<b>x</b> & {{CSP}}"))
    assert "<title>&lt;b&gt;x&lt;/b&gt; &amp; {{CSP}}</title>" in html
    assert html.count("Content-Security-Policy") == 1


def test_csp_hashes_match_the_inline_script_and_style():
    html = page.snapshot_page(tiny_view())
    csp = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html).group(1)
    script = re.search(r"<script>(.*?)</script>", html, re.S).group(1)
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    assert f"'{page.source_hash(script)}'" in csp and f"'{page.source_hash(style)}'" in csp
    assert "default-src 'none'" in csp and "connect-src 'none'" in csp
    assert html.index("Content-Security-Policy") < html.index("<style>")


def test_a_2000_job_batch_stays_under_2_mb():
    job = tiny_view()["jobs"][0]
    v = tiny_view(jobs=[{**job, "shot": n, "scene": f"ch9-s{n % 40:03d}"} for n in range(2000)])
    assert len(page.snapshot_page(v).encode("utf-8")) < 2_000_000


def test_live_page_links_only_allow_listed_assets_and_has_no_inline_code():
    html = page.live_page("b1")
    linked = re.findall(r'(?:src|href)="/static/([^"]+)"', html)
    assert linked and set(linked) <= set(page.ASSETS)
    assert 'data-mode="live"' in html
    assert not re.search(r"<script>|<style>", html)


def test_the_asset_allow_list():
    assert page.asset("dash.css").startswith(b"/*")
    for name in ("../view.py", "page.html", "fonts/LICENSE-fraunces.txt", "/etc/passwd"):
        with pytest.raises(KeyError):
            page.asset(name)


def _lum(hex_: str) -> float:
    def channel(i: int) -> float:
        c = int(hex_[i : i + 2], 16) / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5)


def _ratio(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})", block))


def test_scene_colours_hold_3_to_1_on_paper_and_raised_in_both_themes():
    css = page.asset("dash.css").decode("utf-8")
    light = _tokens(css.split(":root {", 1)[1].split("}", 1)[0])
    dark_media = css.split("@media (prefers-color-scheme: dark)", 1)[1]
    dark = _tokens(dark_media.split(":root {", 1)[1].split("}", 1)[0])
    for theme in (light, dark):
        scenes = [theme[f"scene-{i}"] for i in range(6)]
        for bg in (theme["paper"], theme["raised"]):
            assert all(_ratio(c, bg) >= 3.0 for c in scenes), (bg, scenes)
```

- [ ] **Step 3: Run to see it fail**

Run: `uv run --directory broker pytest tests/test_dash_page.py -q`
Expected: `ImportError: cannot import name 'page' from 'fleet_broker.dash'`.

- [ ] **Step 4: Write the template**

Create `broker/src/fleet_broker/dash/static/page.html`:

```html
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
{{CSP}}
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{{TITLE}}</title>
{{STYLE}}
</head>
<body data-mode="{{MODE}}">
<svg class="defs" width="0" height="0" aria-hidden="true" focusable="false">
  <defs>
    <pattern id="p-retry" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
      <line class="pat-retry" x1="0" y1="0" x2="0" y2="6"/>
    </pattern>
    <pattern id="p-failed" width="6" height="6" patternUnits="userSpaceOnUse">
      <path class="pat-failed" d="M0 0L6 6M6 0L0 6"/>
    </pattern>
  </defs>
</svg>
<main class="dash">
  <header>
    <p class="eyebrow">gpu-fleet · batch</p>
    <h1 id="title">{{TITLE}}</h1>
    <p id="caption" class="caption" hidden></p>
    <p id="status" class="status"></p>
  </header>
  <section class="headline" aria-label="Headline numbers"><dl id="headline"></dl></section>
  <div id="announce" class="visually-hidden" aria-live="polite"></div>
  <div id="replay" class="replay" hidden>
    <button type="button" id="play">Play</button>
    <button type="button" id="pause">Pause</button>
    <button type="button" id="restart">Restart</button>
    <span id="replay-clock" class="replay-clock"></span>
  </div>
  <section aria-labelledby="lanes-h">
    <h2 id="lanes-h">Worker lanes</h2>
    <div class="chart-wrap"><div id="lanes" class="chart"></div><div id="tip" class="tip" role="tooltip" hidden></div></div>
    <ul class="legend" aria-label="How bars are marked">
      <li><svg viewBox="0 0 28 14" aria-hidden="true"><rect class="fill s0" width="28" height="14" rx="2"/></svg>colour: scene</li>
      <li><svg viewBox="0 0 28 14" aria-hidden="true"><rect class="fill s0" width="28" height="14" rx="2"/><rect width="28" height="14" rx="2" fill="url(#p-retry)"/></svg>stripes: retried</li>
      <li><svg viewBox="0 0 28 14" aria-hidden="true"><g class="bar dead"><rect class="fill s0" x="1" y="1" width="26" height="12" rx="2"/><rect x="1" y="1" width="26" height="12" rx="2" fill="url(#p-failed)"/></g></svg>cross-hatch and outline: failed</li>
      <li><svg viewBox="0 0 28 14" aria-hidden="true"><g class="bar stalled"><rect class="fill s0" x="1" y="1" width="26" height="12" rx="2"/></g></svg>dashed outline: stalled (lease expired)</li>
      <li><svg viewBox="0 0 28 14" aria-hidden="true"><rect class="fill s0" width="21" height="14" rx="2"/><path class="open-end" d="M21 0l6 7l-6 7z"/></svg>arrow: still running</li>
    </ul>
    <ul id="scene-key" class="legend" aria-label="Scene colours"></ul>
    <details>
      <summary>The lanes as a table</summary>
      <table>
        <thead><tr><th scope="col">Worker</th><th scope="col">Scene</th><th scope="col">Shot</th><th scope="col">State</th><th scope="col">Start</th><th scope="col">Duration</th><th scope="col">Attempts</th></tr></thead>
        <tbody id="lanes-table"></tbody>
      </table>
    </details>
  </section>
  <section aria-labelledby="race-h">
    <h2 id="race-h">Finished shots per worker</h2>
    <div id="race" class="chart"></div>
    <details>
      <summary>The race as a table</summary>
      <table>
        <thead><tr><th scope="col">Worker</th><th scope="col">Shots done</th><th scope="col">Last finish</th></tr></thead>
        <tbody id="race-table"></tbody>
      </table>
    </details>
  </section>
  <section id="workers-sec" aria-labelledby="workers-h" hidden>
    <h2 id="workers-h">Workers</h2>
    <table>
      <thead><tr><th scope="col">Worker</th><th scope="col">Shots done</th><th scope="col">Median per shot</th><th scope="col">Failures</th></tr></thead>
      <tbody id="workers"></tbody>
    </table>
  </section>
  <p id="foot" class="foot"></p>
</main>
{{DATA}}
{{SCRIPT}}
</body>
</html>
```

- [ ] **Step 5: Write the styles**

Create `broker/src/fleet_broker/dash/static/dash.css` (keep `:root {` and
`@media (prefers-color-scheme: dark)` spelled exactly so; the contrast test splits on them):

```css
/* fleet-dash (ADR 0057). The portfolio site's base tokens as fleet-review uses them (paper and ink, Fraunces and
   Public Sans, 1 px rules, 8 px radius; light or dark by the system). Fonts are bundled (OFL, licences beside
   them); nothing here reaches the network. A snapshot inlines this file with the two font urls replaced by
   data: URLs (page.py), so keep them spelled exactly as below. */

@font-face {
  font-family: "Fraunces";
  src: url("fonts/fraunces-latin-full-normal.woff2") format("woff2-variations");
  font-weight: 100 900;
  font-display: swap;
}
@font-face {
  font-family: "Public Sans";
  src: url("fonts/public-sans-latin-wght-normal.woff2") format("woff2-variations");
  font-weight: 100 900;
  font-style: normal;
  font-display: swap;
}

:root {
  color-scheme: light dark;
  --paper: #f3efe6;
  --raised: #faf7f0;
  --ink: #141414;
  --ink-soft: #26241f;
  --muted: #5c574f;
  --accent: #b83a14;
  --rule-soft: #d8d1c2;
  --problem: #a4161a;
  --font-display: "Fraunces", Georgia, "Times New Roman", serif;
  --font-text: "Public Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
  --display-axes: "SOFT" 50, "WONK" 1;
  --step--1: clamp(0.83rem, 0.8rem + 0.15vw, 0.9rem);
  --step-0: clamp(1rem, 0.97rem + 0.15vw, 1.0625rem);
  --step-1: clamp(1.3rem, 1.2rem + 0.5vw, 1.5rem);
  --step-2: clamp(1.7rem, 1.4rem + 1.4vw, 2.4rem);
  --space-2: 0.5rem;
  --space-3: 0.75rem;
  --space-4: 1rem;
  --space-5: 1.5rem;
  --space-6: 2.5rem;
  --radius: 8px;
  --page: 76rem;
  --gutter: clamp(1rem, 4vw, 2.5rem);
  /* scene colours: each at least 3:1 against --paper and --raised (non-text contrast; test_dash_page.py) */
  --scene-0: #1b5e8c;
  --scene-1: #8a4b08;
  --scene-2: #2f6b3a;
  --scene-3: #6d3a8c;
  --scene-4: #00676f;
  --scene-5: #8c2f5b;
}
@media (prefers-color-scheme: dark) {
  :root {
    --paper: #17150f;
    --raised: #211e17;
    --ink: #f3efe6;
    --ink-soft: #ddd6c8;
    --muted: #a59d8f;
    --accent: #f2794a;
    --rule-soft: #3a352b;
    --problem: #ff8a80;
    --scene-0: #5aa9e6;
    --scene-1: #e0a030;
    --scene-2: #6cc07a;
    --scene-3: #c29be0;
    --scene-4: #4fc1c9;
    --scene-5: #e889b0;
  }
}

[hidden] { display: none !important; }
* { box-sizing: border-box; }
html {
  background: var(--paper);
  color: var(--ink);
  font-family: var(--font-text);
  font-size: var(--step-0);
  line-height: 1.5;
}
body { margin: 0; }
.defs { position: absolute; }
.dash { max-width: var(--page); margin: 0 auto; padding: var(--space-5) var(--gutter) var(--space-6); }
.eyebrow {
  margin: 0;
  color: var(--muted);
  font-size: var(--step--1);
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
h1, h2 {
  font-family: var(--font-display);
  font-variation-settings: var(--display-axes);
  font-weight: 600;
  line-height: 1.15;
}
h1 { font-size: var(--step-2); margin: var(--space-2) 0; overflow-wrap: anywhere; }
h2 { font-size: var(--step-1); margin: var(--space-6) 0 var(--space-3); }
.caption { margin: 0; color: var(--ink-soft); max-width: 60ch; }
.status { margin: var(--space-2) 0 0; color: var(--muted); font-size: var(--step--1); min-height: 1.5em; }
.status.problem { color: var(--problem); font-weight: 600; }
.headline dl {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
  gap: var(--space-4);
  margin: var(--space-5) 0 0;
}
.tile {
  background: var(--raised);
  border: 1px solid var(--rule-soft);
  border-radius: var(--radius);
  padding: var(--space-3) var(--space-4);
}
.tile dt { color: var(--muted); font-size: var(--step--1); }
.tile dd {
  margin: 0;
  font-family: var(--font-display);
  font-size: var(--step-2);
  font-variant-numeric: tabular-nums;
}
.replay { display: flex; flex-wrap: wrap; gap: var(--space-3); align-items: center; margin-top: var(--space-5); }
button {
  font: inherit;
  color: var(--ink);
  background: var(--raised);
  border: 1px solid var(--ink);
  border-radius: var(--radius);
  padding: var(--space-2) var(--space-4);
  cursor: pointer;
}
button:hover { background: var(--paper); }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
.replay-clock { color: var(--muted); font-variant-numeric: tabular-nums; }
.chart-wrap { position: relative; }
.chart {
  background: var(--raised);
  border: 1px solid var(--rule-soft);
  border-radius: var(--radius);
  padding: var(--space-3);
}
.chart svg { display: block; width: 100%; height: auto; }
.chart text { fill: var(--ink); font-family: var(--font-text); }
.lane-name { font-size: 13px; font-weight: 600; }
.chart .tick, .chart .ytick { font-size: 11px; fill: var(--muted); }
.chart .empty { font-size: 14px; fill: var(--muted); }
.grid { stroke: var(--rule-soft); stroke-width: 1; }
.lane-bg { fill: none; stroke: var(--rule-soft); stroke-width: 1; }
.fill.s0 { fill: var(--scene-0); }
.fill.s1 { fill: var(--scene-1); }
.fill.s2 { fill: var(--scene-2); }
.fill.s3 { fill: var(--scene-3); }
.fill.s4 { fill: var(--scene-4); }
.fill.s5 { fill: var(--scene-5); }
.race { fill: none; stroke-width: 2.5; }
.race.c0 { stroke: var(--scene-0); }
.race.c1 { stroke: var(--scene-1); }
.race.c2 { stroke: var(--scene-2); }
.race.c3 { stroke: var(--scene-3); }
.race.c4 { stroke: var(--scene-4); }
.race.c5 { stroke: var(--scene-5); }
.race-label { font-size: 12px; font-weight: 600; }
.bar:focus { outline: none; }
.bar.dead .fill { stroke: var(--ink); stroke-width: 1.5; }
.bar.stalled .fill { stroke: var(--ink); stroke-width: 1.5; stroke-dasharray: 4 3; }
.bar:focus-visible .fill { stroke: var(--accent); stroke-width: 3; }
.open-end { fill: var(--ink); }
.pat-retry { stroke: var(--paper); stroke-width: 2.5; }
.pat-failed { stroke: var(--paper); stroke-width: 2; }
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2) var(--space-4);
  margin: var(--space-3) 0 0;
  padding: 0;
  list-style: none;
  color: var(--muted);
  font-size: var(--step--1);
}
.legend svg { width: 28px; height: 14px; vertical-align: middle; margin-right: var(--space-2); }
.tip {
  position: absolute;
  z-index: 2;
  max-width: 22rem;
  padding: var(--space-2) var(--space-3);
  background: var(--ink);
  color: var(--paper);
  border-radius: var(--radius);
  font-size: var(--step--1);
  pointer-events: none;
}
details { margin-top: var(--space-3); }
summary { cursor: pointer; color: var(--ink-soft); }
table {
  border-collapse: collapse;
  width: 100%;
  margin-top: var(--space-3);
  font-size: var(--step--1);
  font-variant-numeric: tabular-nums;
}
th, td { text-align: left; padding: var(--space-2) var(--space-3); border-bottom: 1px solid var(--rule-soft); }
th { color: var(--muted); font-weight: 600; }
.foot { margin-top: var(--space-6); color: var(--muted); font-size: var(--step--1); }
.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
```

Create the stub `broker/src/fleet_broker/dash/static/dash.js` (one line; Task 6 replaces it):

```js
// fleet-dash's renderer (ADR 0057): written in Task 6 of the plan.
```

- [ ] **Step 6: Write `page.py`**

Create `broker/src/fleet_broker/dash/page.py`:

```python
"""fleet-dash's page (ADR 0057): one HTML template for the live page and the snapshot, the allow-list of
static files the live server may serve, and the snapshot's inlining: styles, script and both fonts (as
data: URLs) inline under a CSP of sha256 hashes, and the view as a JSON block that cannot close its
<script> element. The template is filled in one pass, so a value is never scanned for more slots."""

import base64
import hashlib
import html
import json
import re
from importlib import resources

STATIC = resources.files("fleet_broker.dash") / "static"
ASSETS = {
    "dash.css": "text/css; charset=utf-8",
    "dash.js": "text/javascript; charset=utf-8",
    "fonts/fraunces-latin-full-normal.woff2": "font/woff2",
    "fonts/public-sans-latin-wght-normal.woff2": "font/woff2",
}
FONTS = tuple(name for name in ASSETS if name.startswith("fonts/"))
_SLOT = re.compile(r"\{\{([A-Z]+)\}\}")


def asset(name: str) -> bytes:
    if name not in ASSETS:
        raise KeyError(name)
    return STATIC.joinpath(*name.split("/")).read_bytes()


def json_for_html(obj) -> str:
    """JSON that is safe inside <script type="application/json">: no '<', '>' or '&' survives, so
    neither '</script' nor '<!--' can appear; JSON.parse reads the \\u escapes back."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def source_hash(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode(
        "ascii"
    )


def _fill(**slots: str) -> str:
    template = STATIC.joinpath("page.html").read_text(encoding="utf-8")
    return _SLOT.sub(lambda m: slots[m.group(1)], template)


def live_page(title: str) -> str:
    return _fill(
        MODE="live",
        TITLE=html.escape(title),
        CSP="",  # the live server sends its CSP as a header
        STYLE='<link rel="stylesheet" href="/static/dash.css">',
        DATA="",
        SCRIPT='<script src="/static/dash.js"></script>',
    )


def snapshot_page(v: dict) -> str:
    css = asset("dash.css").decode("utf-8")
    for name in FONTS:
        data = base64.b64encode(asset(name)).decode("ascii")
        css = css.replace(f'url("{name}")', f'url("data:font/woff2;base64,{data}")')
    js = asset("dash.js").decode("utf-8")
    if "</style" in css.lower() or "</script" in js.lower():
        raise ValueError("an inlined asset would close its own element")
    csp = (
        "default-src 'none'; "
        f"style-src '{source_hash(css)}'; "
        "font-src data:; "
        f"script-src '{source_hash(js)}'; "
        "img-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'"
    )
    return _fill(
        MODE="snapshot",
        TITLE=html.escape(v["title"]),
        CSP=f'<meta http-equiv="Content-Security-Policy" content="{csp}">',
        STYLE=f"<style>{css}</style>",
        DATA=f'<script type="application/json" id="data">{json_for_html(v)}</script>',
        SCRIPT=f"<script>{js}</script>",
    )
```

- [ ] **Step 7: Run the tests**

Run: `uv run --directory broker pytest tests/test_dash_page.py -q`
Expected: all pass. If the contrast test fails for one colour, darken it (light theme) or lighten it (dark theme)
until it passes; do not lower the 3.0 bar.

- [ ] **Step 8: Mutation checks**

```bash
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/page.py 'return text.replace("<", "\\u003c")' 'return text.replace("<!", "\\u003c!")' --pkg broker -- tests/test_dash_page.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/page.py 'TITLE=html.escape(v["title"]),' 'TITLE=v["title"],' --pkg broker -- tests/test_dash_page.py
```

Expected: `CAUGHT` for both (run them from bash, where single quotes keep the backslashes literal).

- [ ] **Step 9: Commit**

```bash
pre-commit run --files broker/src/fleet_broker/dash/page.py broker/src/fleet_broker/dash/static/page.html broker/src/fleet_broker/dash/static/dash.css broker/src/fleet_broker/dash/static/dash.js broker/tests/test_dash_page.py
git add broker/src/fleet_broker/dash/page.py broker/src/fleet_broker/dash/static broker/tests/test_dash_page.py
git commit -F - <<'EOF'
feat(dash): page template, portfolio look and self-contained snapshot builder (ADR 0057)

The two font files and their OFL licences are copied from fleet-review: the broker wheel must carry
the fonts it inlines, and the broker must not depend on fleet-review.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 5: The local server, the CLI and the demo data

**Model tier:** sonnet.

**Files:**
- Create: `broker/src/fleet_broker/dash/server.py`, `broker/src/fleet_broker/dash/demo.py`,
  `broker/src/fleet_broker/dash/cli.py`
- Modify: `broker/pyproject.toml` (`[project.scripts]`)
- Test: `broker/tests/test_dash_server.py`, `broker/tests/test_dash_cli.py`, `broker/tests/test_dash_demo.py`

**Interfaces:**
- Consumes: `view.trim`, `view.JOB_KEYS`, `Poller`, `page.live_page`, `page.asset`, `page.ASSETS`,
  `page.snapshot_page`, `progress.viewer_config`, `progress.fetch`, `progress.BATCH`, `timeline.parse_labels`,
  `timeline._load`, `timeline._latest_event`, `timeline._num`, `timeline._write(path, text, force)`.
- Produces:
  - `server.HOST = "127.0.0.1"`, `server.COOKIE = "dash_key"`, `server.CSP`, `server.view_now(detail, good_at, now)
    -> float`, `server.create_app(poller, key, port, *, labels, clock=time.time) -> FastAPI`.
    Routes: `GET /` (sets the cookie from `?t=` with a 303, else the live page), `GET /data` ->
    `{"view": <trimmed view> | null, "poll": {"error": <kind> | null, "age_seconds": float | null}}`,
    `GET /static/{name}` (only `page.ASSETS`).
  - `demo.WORKERS = ("atlas", "birch", "cedar")`, `demo.SCENES = ("demo-s1", "demo-s2")`, `demo.BATCH =
    "demo-batch"`, `demo.schedule() -> list[dict]`, `demo.END: float`, `demo.timeline_at(t0, now) -> dict`,
    `demo.detail_at(t0, now) -> dict`, `demo.fetcher(t0, clock=time.time)`, `demo.finished_batch(t0=1_700_000_000.0)
    -> tuple[dict, dict, float]`.
  - `cli.main(argv=None, env=None) -> int`, `cli.inside_repo(path: Path) -> bool`,
    `cli._serve(app, poller, port, url, open_browser) -> None` (replaced in tests).

- [ ] **Step 1: Write the failing demo tests**

Create `broker/tests/test_dash_demo.py`:

```python
"""fleet-dash's invented demo batch (ADR 0057): three invented workers, two invented scenes."""

from fleet_broker.dash import demo


def test_the_demo_batch_has_its_cast():
    jobs = demo.schedule()
    assert len(jobs) == 24
    assert {j["worker"] for j in jobs} == set(demo.WORKERS)
    assert {j["scene"] for j in jobs} == set(demo.SCENES)
    assert [j for j in jobs if j["state"] == "dead"][0]["attempts"] == 3
    assert any(j["state"] == "done" and j["attempts"] == 2 for j in jobs)
    assert demo.schedule() == jobs  # deterministic


def test_a_worker_runs_one_job_at_a_time():
    for w in demo.WORKERS:
        mine = sorted((j["lease"], j["end"]) for j in demo.schedule() if j["worker"] == w)
        assert all(a[1] <= b[0] for a, b in zip(mine, mine[1:]))


def test_finished_batch_is_final():
    detail, tl, now = demo.finished_batch()
    assert {j["state"] for j in tl["jobs"]} == {"done", "dead"}
    assert (
        detail["total"] == 24 and detail["states"]["done"] == 23 and detail["states"]["dead"] == 1
    )
    assert now >= max(j["done_at"] or 0 for j in tl["jobs"])


def test_mid_batch_has_running_and_queued_jobs():
    t0 = 1_700_000_000.0
    now = t0 + demo.END / 2
    jobs = demo.timeline_at(t0, now)["jobs"]
    assert any(j["state"] == "leased" and j["lease_expires_at"] > now for j in jobs)
    assert any(j["state"] == "queued" for j in jobs)
```

- [ ] **Step 2: Write the failing server tests**

Create `broker/tests/test_dash_server.py`:

```python
"""fleet-dash serve's local server (ADR 0057): the one-run key, Host and Origin checks, and /data's
trimmed view. No broker: the poller is fed by a fake fetch. All data here is invented."""

import pytest
from fastapi.testclient import TestClient
from fleet_broker.dash import server, view
from fleet_broker.dash.poller import Poller

PORT = 8765
KEY = "k" * 43
BASE = f"http://127.0.0.1:{PORT}"
NOW = 1_800_000_000.0


def answers(status=200, as_of=NOW):
    detail = {
        "batch": "b1", "total": 1, "as_of": as_of, "models": {"MODEL-SENTINEL": 1},
        "states": {"queued": 0, "leased": 0, "done": 1, "dead": 0, "cancelled": 0},
    }  # fmt: skip
    tl = {"batch": "b1", "truncated": False, "jobs": [{
        "job_id": "JOB-SENTINEL", "scene": "s1", "shot": 1, "state": "done", "attempts": 1,
        "model": "MODEL-SENTINEL", "enqueued_at": NOW - 100, "leased_at": NOW - 90,
        "lease_expires_at": None, "leased_by": "pc", "done_at": NOW - 60, "done_by": "pc"}]}  # fmt: skip

    def fetch(path):
        if status != 200:
            return status, None
        return 200, (tl if path.endswith("/timeline") else detail)

    return fetch


def make_client(fetch, clock_now=NOW + 3):
    poller = Poller("b1", fetch, clock=lambda: NOW)
    poller.poll_once()
    app = server.create_app(poller, KEY, PORT, labels={}, clock=lambda: clock_now)
    return TestClient(app, base_url=BASE, follow_redirects=False)


@pytest.fixture
def client():
    with make_client(answers()) as c:
        yield c


def test_without_the_key_everything_is_403(client):
    for path in ("/", "/data", "/static/dash.css"):
        assert client.get(path).status_code == 403


def test_a_wrong_key_is_403(client):
    assert client.get("/?t=wrong").status_code == 403


def test_the_key_sets_a_strict_cookie_and_leaves_the_address(client):
    r = client.get(f"/?t={KEY}")
    assert r.status_code == 303 and r.headers["location"] == "/"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_a_wrong_host_or_origin_is_403(client):
    client.cookies.set(server.COOKIE, KEY)
    assert client.get("/data", headers={"host": f"evil.example:{PORT}"}).status_code == 403
    assert client.get("/data", headers={"origin": "http://evil.example"}).status_code == 403
    assert client.get("/data", headers={"origin": BASE}).status_code == 200


def test_data_is_the_trimmed_view(client):
    client.cookies.set(server.COOKIE, KEY)
    r = client.get("/data")
    assert r.status_code == 200
    body = r.json()
    assert set(body["view"]["jobs"][0]) == view.JOB_KEYS
    assert "JOB-SENTINEL" not in r.text and "MODEL-SENTINEL" not in r.text
    assert body["poll"] == {"error": None, "age_seconds": 3.0}
    assert r.headers["content-security-policy"] == server.CSP
    assert r.headers["cache-control"] == "no-store"


def test_view_now_runs_on_the_broker_clock():
    # the broker's clock is 50 s behind the PC's; the poll was 3 s ago
    with make_client(answers(as_of=NOW - 50)) as c:
        c.cookies.set(server.COOKIE, KEY)
        assert c.get("/data").json()["view"]["now"] == NOW - 47
    assert server.view_now(None, NOW, NOW + 3) == NOW + 3
    assert server.view_now({"as_of": "soon"}, NOW, NOW + 3) == NOW + 3


def test_failed_poll_shows_the_kind_and_no_view():
    with make_client(answers(status=0)) as c:
        c.cookies.set(server.COOKIE, KEY)
        assert c.get("/data").json() == {
            "view": None,
            "poll": {"error": "unreachable", "age_seconds": None},
        }


def test_static_serves_the_allow_list_only(client):
    client.cookies.set(server.COOKIE, KEY)
    r = client.get("/static/dash.css")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/css")
    for bad in ("/static/page.html", "/static/..%2Fview.py", "/static/fonts/LICENSE-fraunces.txt"):
        assert client.get(bad).status_code == 404


def test_the_page_is_the_live_page(client):
    client.cookies.set(server.COOKIE, KEY)
    r = client.get("/")
    assert r.status_code == 200 and 'data-mode="live"' in r.text
```

- [ ] **Step 3: Write the failing CLI tests**

Create `broker/tests/test_dash_cli.py`:

```python
"""`fleet-dash` (ADR 0057): serve, snapshot and demo. No broker: progress.fetch is replaced, or the data
comes from a saved timeline or the invented demo."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fleet_broker import progress
from fleet_broker.dash import cli, demo, server

VTOKEN = "viewer-token-0123456789abcdefghijklmnop"
URL = "https://broker.example.test"
ENV = {"FLEET_VIEWER_TOKEN": VTOKEN, "FLEET_BROKER_URL": URL}


@pytest.fixture(autouse=True)
def outside_any_repo(tmp_path):
    assert not cli.inside_repo(tmp_path), "these tests need a temp folder outside any git tree"


def saved(tmp_path: Path, drawn_at=True) -> Path:
    _, tl, now = demo.finished_batch()
    body = {**tl, "drawn_at": now} if drawn_at else tl
    path = tmp_path / "saved.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def without_fonts(html: str) -> str:
    """The page minus its base64 fonts: a short name could occur in them by chance."""
    return re.sub(r"base64,[A-Za-z0-9+/=]+", "", html)


def data_of(index: Path) -> dict:
    html = index.read_text(encoding="utf-8")
    return json.loads(re.search(r'id="data">(.*?)</script>', html, re.S).group(1))


@pytest.fixture
def broker(monkeypatch):
    asked = []
    answers = {}

    def fake(base_url, token, path, allow_http=False):
        assert token == VTOKEN and base_url == URL
        asked.append(path)
        return answers.get(path, (404, {"detail": "no such batch"}))

    monkeypatch.setattr(progress, "fetch", fake)
    detail, tl, _ = demo.finished_batch()
    answers["/batches/demo-batch"] = (200, detail)
    answers["/batches/demo-batch/timeline"] = (200, tl)
    return asked


def test_snapshot_from_json_writes_one_anonymized_file(tmp_path):
    out = tmp_path / "site"
    assert cli.main(["snapshot", "--from-json", str(saved(tmp_path)), "-o", str(out)], env={}) == 0
    html = without_fonts((out / "index.html").read_text(encoding="utf-8"))
    assert "GPU 1" in html
    for raw in (*demo.WORKERS, "demo-model", "demo-v1", "demo-00"):
        assert raw not in html
    assert sorted(p.name for p in out.iterdir()) == ["index.html"]


def test_snapshot_from_json_without_drawn_at_uses_the_latest_event(tmp_path):
    out = tmp_path / "site"
    assert (
        cli.main(
            ["snapshot", "--from-json", str(saved(tmp_path, drawn_at=False)), "-o", str(out)],
            env={},
        )
        == 0
    )
    v = data_of(out / "index.html")
    latest = max(
        j[k] for j in v["jobs"] for k in ("enqueued_at", "leased_at", "done_at") if j[k] is not None
    )
    assert v["now"] == latest


def test_snapshot_refuses_to_overwrite(tmp_path, capsys):
    out = tmp_path / "site"
    out.mkdir()
    (out / "index.html").write_text("old", encoding="utf-8")
    assert cli.main(["snapshot", "--demo", "-o", str(out)], env={}) == 2
    assert "exists" in capsys.readouterr().err
    assert (out / "index.html").read_text(encoding="utf-8") == "old"
    assert cli.main(["snapshot", "--demo", "-o", str(out), "--force"], env={}) == 0
    assert (out / "index.html").read_text(encoding="utf-8") != "old"


@pytest.mark.parametrize("git", ["dir", "file"])  # a worktree has a .git file
def test_snapshot_refuses_a_folder_in_a_git_tree(tmp_path, capsys, git):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir() if git == "dir" else (repo / ".git").write_text(
        "gitdir: x", encoding="utf-8"
    )
    out = repo / "site"
    assert cli.main(["snapshot", "--demo", "-o", str(out)], env={}) == 2
    assert "inside a git working tree" in capsys.readouterr().err
    assert not out.exists()
    assert cli.main(["snapshot", "--demo", "-o", str(out), "--force"], env={}) == 0


def test_snapshot_from_the_broker(tmp_path, broker):
    out = tmp_path / "site"
    argv = ["snapshot", "demo-batch", "-o", str(out), "--label", "atlas=Main PC", "--title", "Ch 1"]
    assert cli.main(argv, env=ENV) == 0
    assert broker == ["/batches/demo-batch", "/batches/demo-batch/timeline"]
    v = data_of(out / "index.html")
    assert v["title"] == "Ch 1"
    assert [w["name"] for w in v["workers"]] == ["Main PC", "GPU 1", "GPU 2"]  # atlas leases first


def test_snapshot_of_an_unknown_batch_exits_1(tmp_path, broker, capsys):
    assert cli.main(["snapshot", "nope", "-o", str(tmp_path / "s")], env=ENV) == 1
    assert "no such batch" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["snapshot", "serve"])
def test_missing_token_exits_2_like_fleet_progress(command, tmp_path, capsys):
    # -o under tmp_path: a relative folder would sit in this repository and be refused first
    argv = (
        ["snapshot", "b1", "-o", str(tmp_path / "s")] if command == "snapshot" else ["serve", "b1"]
    )
    assert cli.main(argv, env={}) == 2
    assert "fleet-dash: missing FLEET_VIEWER_TOKEN" in capsys.readouterr().err


def test_plain_http_to_a_remote_broker_exits_2(capsys):
    env = {**ENV, "FLEET_BROKER_URL": "http://broker.example.test"}
    assert cli.main(["serve", "b1", "--no-browser"], env=env) == 2
    assert VTOKEN not in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["snapshot", "b1", "--demo", "-o", "x"],
        ["snapshot", "-o", "x"],
        ["snapshot", "Bad_Batch", "-o", "x"],
        ["serve", "b1", "--label", "nolabel"],
    ],
)
def test_usage_errors_exit_2(argv):
    assert cli.main(argv, env=ENV) == 2


def test_serve_keeps_the_token_and_url_out_of_the_browser(monkeypatch, broker):
    started = {}
    monkeypatch.setattr(cli, "_serve", lambda app, poller, port, url, open_browser: started.update(
        app=app, port=port, url=url, open_browser=open_browser))  # fmt: skip
    assert cli.main(["serve", "demo-batch", "--no-browser", "--port", "8799"], env=ENV) == 0
    assert (
        started["url"].startswith("http://127.0.0.1:8799/?t=") and started["open_browser"] is False
    )
    key = started["url"].split("?t=", 1)[1]
    with TestClient(started["app"], base_url="http://127.0.0.1:8799") as c:
        c.cookies.set(server.COOKIE, key)
        r = c.get("/data")
    assert r.status_code == 200 and r.json()["view"]["total"] == 24
    assert VTOKEN not in r.text and "broker.example.test" not in r.text


def test_demo_serves_invented_data(monkeypatch):
    started = {}
    monkeypatch.setattr(cli, "_serve", lambda app, poller, port, url, open_browser: started.update(
        poller=poller))  # fmt: skip
    assert cli.main(["demo", "--no-browser"], env={}) == 0
    assert started["poller"].batch == demo.BATCH and started["poller"].latest()[3] is None
```

- [ ] **Step 4: Run all three to see them fail**

Run: `uv run --directory broker pytest tests/test_dash_demo.py tests/test_dash_server.py tests/test_dash_cli.py -q`
Expected: import errors for `demo`, `server`, `cli`.

- [ ] **Step 5: Write `demo.py`**

```python
"""Invented data for `fleet-dash demo` and `fleet-dash snapshot --demo` (ADR 0057): three invented
workers, two invented scenes, 24 shots, one retried and one failed. Generated, not recorded; the
broker-only fields (job ids, model, prompt version, data class) are here so the tests and the browser
check can prove the trim drops them."""

import time

WORKERS = ("atlas", "birch", "cedar")
SCENES = ("demo-s1", "demo-s2")
BATCH = "demo-batch"
_SPEED = {"atlas": 18.0, "birch": 25.0, "cedar": 34.0}  # seconds per shot


def schedule() -> list[dict]:
    """Each job's worker, lease start and end as offsets in seconds from the first lease."""
    clocks = {w: 2.0 * i for i, w in enumerate(WORKERS)}
    shots = dict.fromkeys(SCENES, 0)
    jobs = []
    for n in range(24):
        worker = min(WORKERS, key=lambda w: (clocks[w], w))
        scene = SCENES[0] if n < 14 else SCENES[1]
        shots[scene] += 1
        took = _SPEED[worker] * (1.0 + 0.15 * ((n * 7) % 5) / 4)
        jobs.append(
            {
                "job_id": f"demo-{n:02d}", "scene": scene, "shot": shots[scene], "worker": worker,
                "lease": clocks[worker], "end": clocks[worker] + took,
                "state": "dead" if n == 17 else "done",
                "attempts": 3 if n == 17 else 2 if n == 5 else 1,
            }
        )  # fmt: skip
        clocks[worker] += took + 1.0
    return jobs


END = max(j["end"] for j in schedule())


def timeline_at(t0: float, now: float) -> dict:
    """The broker's timeline answer for the demo batch as it stands at `now` (first lease at `t0`)."""
    out = []
    for s in schedule():
        lease, end = t0 + s["lease"], t0 + s["end"]
        j = {
            "job_id": s["job_id"], "scene": s["scene"], "shot": s["shot"], "state": "queued",
            "attempts": s["attempts"], "model": "demo-model", "prompt_version": "demo-v1",
            "data_class": "open", "enqueued_at": t0 - 5.0, "leased_at": None,
            "lease_expires_at": None, "leased_by": None, "done_at": None, "done_by": None,
        }  # fmt: skip
        if now >= lease:
            j.update(
                state="leased", leased_at=lease, leased_by=s["worker"], lease_expires_at=now + 60
            )
            if now >= end and s["state"] == "done":
                j.update(state="done", done_at=end, done_by=s["worker"])
            elif now >= end:
                j.update(state="dead", lease_expires_at=end)
        out.append(j)
    return {"batch": BATCH, "jobs": out, "truncated": False}


def detail_at(t0: float, now: float) -> dict:
    states = dict.fromkeys(("queued", "leased", "done", "dead", "cancelled"), 0)
    for j in timeline_at(t0, now)["jobs"]:
        states[j["state"]] += 1
    return {"batch": BATCH, "total": sum(states.values()), "states": states, "as_of": now}


def fetcher(t0: float, clock=time.time):
    """A fetch(path) for Poller that answers like the broker, from the clock."""

    def fetch(path: str) -> tuple[int, dict]:
        now = clock()
        return 200, (timeline_at(t0, now) if path.endswith("/timeline") else detail_at(t0, now))

    return fetch


def finished_batch(t0: float = 1_700_000_000.0) -> tuple[dict, dict, float]:
    now = t0 + END + 10.0
    return detail_at(t0, now), timeline_at(t0, now), now
```

- [ ] **Step 6: Write `server.py`**

```python
"""fleet-dash serve's local web server (ADR 0057). It holds the viewer token (in the poller's fetch);
the browser gets only the trimmed view.

The guard is fleet-review's (review/src/fleet_review/security.py), copied, not imported: the broker
package must not depend on fleet-review. Binding to 127.0.0.1 stops other machines, not other websites
in the same browser (CSRF) or DNS rebinding, so: a random key per run in the printed address, swapped
for an HttpOnly SameSite=Strict cookie; Host must be this server; an Origin, when sent, must be too."""

import hmac
import time

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response

from .. import timeline
from . import page, view
from .poller import Poller

HOST = "127.0.0.1"
COOKIE = "dash_key"  # not fleet-review's name: cookies are shared across ports on one host
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
HEADERS = {
    "Content-Security-Policy": CSP,
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def view_now(detail: dict | None, good_at: float | None, now: float) -> float:
    """The broker's clock: its `as_of` plus the time since that poll, so a PC clock that is off from
    the broker's neither hides new bars nor stretches running ones."""
    as_of = detail.get("as_of") if isinstance(detail, dict) else None
    if good_at is None or not timeline._num(as_of):
        return now
    return as_of + max(0.0, now - good_at)


def create_app(
    poller: Poller, key: str, port: int, *, labels: dict[str, str], clock=time.time
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in hosts:
            return PlainTextResponse("wrong Host header", status_code=403)  # DNS rebinding
        origin = request.headers.get("origin")
        if origin is not None and origin not in origins:
            return PlainTextResponse("cross-origin request refused", status_code=403)  # CSRF
        if request.method == "GET" and request.url.path == "/" and "t" in request.query_params:
            if not _same(request.query_params["t"], key):
                return PlainTextResponse("wrong key", status_code=403)
            response = RedirectResponse("/", status_code=303)  # drops the key from the address bar
            response.set_cookie(COOKIE, key, httponly=True, samesite="strict", path="/")
            return response
        if not _same(request.cookies.get(COOKIE, ""), key):
            return PlainTextResponse("open the address fleet-dash printed", status_code=403)
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.get("/")
    def index() -> HTMLResponse:
        return HTMLResponse(page.live_page(poller.batch))

    @app.get("/data")
    def data() -> dict:
        detail, tl, good_at, error = poller.latest()
        now = clock()
        age = None if good_at is None else round(max(0.0, now - good_at), 1)
        poll = {"error": error, "age_seconds": age}
        if tl is None:
            return {"view": None, "poll": poll}
        trimmed = view.trim(detail, tl, view_now(detail, good_at, now), labels=labels, live=True)
        return {"view": trimmed, "poll": poll}

    @app.get("/static/{name:path}")
    def static(name: str) -> Response:
        try:
            body = page.asset(name)
        except KeyError:
            return PlainTextResponse("not found", status_code=404)
        return Response(body, media_type=page.ASSETS[name])

    return app
```

- [ ] **Step 7: Write `cli.py`**

```python
"""`fleet-dash`: one batch as a live local page or a static snapshot (ADR 0057).

  fleet-dash serve BATCH [--port N] [--label NAME=TEXT]... [--no-browser]
  fleet-dash snapshot BATCH -o DIR [--label ...] [--title T] [--caption C] [--no-anonymize] [--force]
  fleet-dash snapshot --from-json SAVED.json -o DIR [...]    a fleet-timeline --save-json file; offline
  fleet-dash snapshot --demo -o DIR [...]                    invented data (the browser check uses it)
  fleet-dash demo [--port N] [--no-browser]                  the live page on invented data

serve and snapshot BATCH read FLEET_VIEWER_TOKEN, FLEET_BROKER_URL and FLEET_ALLOW_HTTP exactly like
fleet-progress. The token stays in this process; the browser sees only the trimmed view (dash/view.py).
A snapshot is DIR/index.html, one self-contained file, workers anonymized unless labelled.
Exit codes: 0 fine, 1 the broker said no, 2 bad usage, configuration or file.
"""

import argparse
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .. import progress, timeline
from . import demo, page, view
from .poller import Poller
from .server import HOST, create_app


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def inside_repo(path: Path) -> bool:
    """True if `path` (existing or not) is in a git working tree: a .git (folder, or file in a
    worktree) in it or any folder above it."""
    resolved = path.resolve()
    return any((d / ".git").exists() for d in (resolved, *resolved.parents))


def _serve(
    app, poller: Poller, port: int, url: str, open_browser: bool
) -> None:  # replaced in tests
    import uvicorn

    stop = threading.Event()
    threading.Thread(
        target=poller.run_forever, args=(stop,), daemon=True, name="fleet-dash-poll"
    ).start()
    if open_browser:
        webbrowser.open(url)
    try:
        uvicorn.run(app, host=HOST, port=port, log_level="warning")
    finally:
        stop.set()


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="fleet-dash", description="A batch as a live page or a snapshot."
    )
    sub = p.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="watch a batch live in the browser")
    serve.add_argument("batch")
    snap = sub.add_parser("snapshot", help="write one self-contained HTML file")
    snap.add_argument("batch", nargs="?")
    snap.add_argument("--from-json", metavar="PATH", help="a fleet-timeline --save-json file")
    snap.add_argument("--demo", action="store_true", help="invented data")
    snap.add_argument("-o", "--output", required=True, metavar="DIR", help="writes DIR/index.html")
    snap.add_argument("--title", help="the heading (default: the batch name)")
    snap.add_argument("--caption", help="a line under the heading")
    snap.add_argument("--no-anonymize", action="store_true", help="keep raw worker names")
    snap.add_argument(
        "--force", action="store_true", help="overwrite index.html; allow a folder in a git tree"
    )
    show = sub.add_parser("demo", help="the live page on invented data")
    for sp in (serve, show):
        sp.add_argument("--port", type=int, default=0, help="default: a free port")
        sp.add_argument("--no-browser", action="store_true")
    for sp in (serve, snap):
        sp.add_argument(
            "--label",
            action="append",
            default=[],
            metavar="NAME=TEXT",
            help="a worker's shown name",
        )
    return p


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:  # argparse: 2 for a usage error, 0 for --help
        return e.code if isinstance(e.code, int) else 2

    def fail(message: str, code: int = 2) -> int:
        print(f"fleet-dash: {message}", file=sys.stderr)
        return code

    try:
        labels = timeline.parse_labels(getattr(args, "label", []))
    except ValueError as e:
        return fail(str(e))
    batch = getattr(args, "batch", None)
    if batch is not None and not progress.BATCH.fullmatch(batch):
        return fail("a batch is lowercase letters, digits and '-', at most 63 characters")
    if args.command == "snapshot":
        return _snapshot(args, env, labels, fail)
    if args.command == "demo":
        poller = Poller(demo.BATCH, demo.fetcher(time.time() - 0.6 * demo.END))
        print("fleet-dash: demo data (invented workers and scenes)")
    else:
        try:
            base_url, token, allow_http = progress.viewer_config(env)
        except ValueError as e:  # messages here never contain the token
            return fail(str(e))
        poller = Poller(batch, lambda path: progress.fetch(base_url, token, path, allow_http))
    poller.poll_once()
    error = poller.latest()[3]
    if error:
        print(
            f"fleet-dash: first poll: {error.replace('_', ' ')}; the page keeps trying",
            file=sys.stderr,
        )
    port = args.port or _free_port()
    key = secrets.token_urlsafe(32)
    url = f"http://{HOST}:{port}/?t={key}"
    print(f"fleet-dash: {url}\n(Ctrl+C stops it; the address works only for this run)", flush=True)
    _serve(create_app(poller, key, port, labels=labels), poller, port, url, not args.no_browser)
    return 0


def _snapshot(args, env: dict[str, str], labels: dict[str, str], fail) -> int:
    if sum(bool(s) for s in (args.batch, args.from_json, args.demo)) != 1:
        return fail("give one of: a batch, --from-json PATH, --demo")
    out = Path(args.output)
    index = out / "index.html"
    if not args.force:
        if inside_repo(out):
            return fail(
                f"{out} is inside a git working tree; write snapshots outside the repository"
                " (or pass --force)"
            )
        if index.exists():
            return fail(f"{index} exists; pass --force to overwrite it")
    detail = None
    try:
        if args.demo:
            detail, tl, now = demo.finished_batch()
        elif args.from_json:
            tl = timeline._load(args.from_json)
            drawn = tl.get("drawn_at")
            now = drawn if timeline._num(drawn) else timeline._latest_event(tl)
        else:
            base_url, token, allow_http = progress.viewer_config(env)
            answers = []
            for path in (f"/batches/{args.batch}", f"/batches/{args.batch}/timeline"):
                status, body = progress.fetch(base_url, token, path, allow_http)
                if status == 404:
                    return fail(
                        "no such batch (or none of its jobs is within this token's clearance): "
                        f"{args.batch}",
                        1,
                    )
                if status != 200 or not isinstance(body, dict):
                    return fail(f"the broker answered {status or 'nothing'}", 1)
                answers.append(body)
            detail, tl = answers
            jobs = tl.get("jobs")
            if not (isinstance(jobs, list) and all(isinstance(j, dict) for j in jobs)):
                return fail("the broker's answer is not a batch with a list of jobs", 1)
            now = time.time()
        v = view.trim(
            detail, tl, now, labels=labels, anonymize=not args.no_anonymize, live=False,
            title=args.title, caption=args.caption,
        )  # fmt: skip
        out.mkdir(parents=True, exist_ok=True)
        timeline._write(str(index), page.snapshot_page(v), args.force)
    except (ValueError, OSError) as e:  # messages here never contain the token
        return fail(str(e))
    print(f"fleet-dash: wrote {index}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

Note: `timeline._write` claims `index.html` with `open(path, "x")` when not forced, so a file created between the
early check and the write is still never overwritten.

In `broker/pyproject.toml`, under `[project.scripts]`, add after `fleet-timeline`:

```toml
fleet-dash = "fleet_broker.dash.cli:main"
```

- [ ] **Step 8: Run the tests**

Run: `uv run --directory broker pytest tests/test_dash_demo.py tests/test_dash_server.py tests/test_dash_cli.py -q`
Expected: all pass. Then `uv run --directory broker fleet-dash --help` prints the three commands (if uv reports the
lock out of date, run `uv lock --directory broker` and include `broker/uv.lock` in the commit).

- [ ] **Step 9: Mutation checks**

```bash
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/server.py "return as_of + max(0.0, now - good_at)" "return now" --pkg broker -- tests/test_dash_server.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/cli.py "if inside_repo(out):" "if False:" --pkg broker -- tests/test_dash_cli.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/cli.py "anonymize=not args.no_anonymize" "anonymize=False" --pkg broker -- tests/test_dash_cli.py
uv run --no-project scripts/mutate.py broker/src/fleet_broker/dash/server.py 'if origin is not None and origin not in origins:' 'if False:' --pkg broker -- tests/test_dash_server.py
```

Expected: `CAUGHT` for each.

- [ ] **Step 10: Commit**

```bash
pre-commit run --files broker/src/fleet_broker/dash/server.py broker/src/fleet_broker/dash/demo.py broker/src/fleet_broker/dash/cli.py broker/pyproject.toml broker/tests/test_dash_server.py broker/tests/test_dash_cli.py broker/tests/test_dash_demo.py
git add broker/src/fleet_broker/dash/server.py broker/src/fleet_broker/dash/demo.py broker/src/fleet_broker/dash/cli.py broker/pyproject.toml broker/tests/test_dash_server.py broker/tests/test_dash_cli.py broker/tests/test_dash_demo.py
git commit -F - <<'EOF'
feat(dash): fleet-dash serve, snapshot and demo (ADR 0057)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 6: The renderer and the browser check

**Model tier:** opus (the largest piece: SVG layout, keyboard model, replay, and a real-browser check).

**Files:**
- Replace: `broker/src/fleet_broker/dash/static/dash.js`
- Modify: `review/tools/cdp.mjs` (generalize `startDemo` into `startServer`)
- Create: `broker/tools/dash-check.mjs`
- Test: `broker/tests/test_dash_js.py`

**Interfaces:**
- Consumes: the template ids and pattern ids from Task 4; the view shape from Task 2; `/data`'s
  `{view, poll}` from Task 5; `fleet-dash demo` printing `fleet-dash: http://127.0.0.1:<port>/?t=<key>`;
  `fleet-dash snapshot --demo` and `--from-json`.
- Produces (for the browser check): `body[data-ready="1"]` after the first draw; `body[data-replay]` in
  `finished | playing | paused` (snapshot); headline values in `#h-done`, `#h-elapsed`, `#h-rate`, `#h-left` (live) or
  `#h-done`, `#h-duration`, `#h-rate` (snapshot); bars are `#lanes g.bar` with classes `done|running|stalled|dead` and
  `retried`; race lines are `#race path.race`; the empty message is `No shot has started yet.`
- `review/tools/cdp.mjs` gains `export async function startServer(project, args, what)` returning
  `{base, login, stop}`; `startDemo(name)` keeps its signature and behaviour.

- [ ] **Step 1: Write the failing static test**

Create `broker/tests/test_dash_js.py`:

```python
"""fleet-dash's renderer (ADR 0057): no HTML parsing of data anywhere, the constants the spec fixes, and
the ids the template provides. Behaviour is checked in a real browser by broker/tools/dash-check.mjs."""

import re

from fleet_broker.dash import page

JS = page.asset("dash.js").decode("utf-8")


def test_dash_js_has_no_html_sinks():
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
    ):
        assert sink not in JS, sink


def test_the_spec_constants():
    assert "const POLL_MS = 5000;" in JS
    assert "const REPLAY_MS = 15000;" in JS
    assert "const ANNOUNCE_MS = 60000;" in JS


def test_every_id_the_script_uses_is_in_the_template():
    template = (page.STATIC / "page.html").read_text(encoding="utf-8")
    ids = set(re.findall(r'\$\("([a-z-]+)"\)', JS)) - {"data"}  # "data": page.snapshot_page adds it
    missing = {i for i in ids if f'id="{i}"' not in template}
    assert ids and not missing, missing
```

Run: `uv run --directory broker pytest tests/test_dash_js.py -q`
Expected: FAIL on the constants and ids (the stub has neither).

- [ ] **Step 2: Write the renderer**

Replace `broker/src/fleet_broker/dash/static/dash.js` with:

```js
// fleet-dash's one renderer (ADR 0057): plain JavaScript building SVG; no libraries, no build step, no network
// except the live page's own /data. The live page polls /data every 5 s; a snapshot reads its inlined data and
// adds a replay. Every string from the data is set with textContent or setAttribute, never parsed as HTML.
"use strict";
(() => {
  const SVG = "http://www.w3.org/2000/svg";
  const MODE = document.body.dataset.mode;
  const POLL_MS = 5000;
  const REPLAY_MS = 15000;
  const ANNOUNCE_MS = 60000;
  const STEP_MS = 100; // the replay redraws at most 10 times a second, so 2000 bars stay smooth
  const PALETTE = 6; // --scene-0 .. --scene-5 in dash.css
  const W = 960, LEFT = 150, PLOT_R = 830, TOP = 8, AXIS = 36, LANE_H = 34, BAR_H = 20, RACE_H = 280;
  const LADDER = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200];
  const STATE_WORDS = { done: "done", running: "running", stalled: "stalled (lease expired)", dead: "failed" };
  const ERRORS = {
    token_refused: "The viewer token was refused (likely a stale vault copy; see the runbook, \"Watching a batch on a page\").",
    no_batch: "No such batch (or not cleared for it).",
    unreachable: "The broker did not answer; showing the last data.",
    bad_answer: "The broker's answer was not understood; showing the last data.",
  };

  const $ = id => document.getElementById(id);
  function el(tag, text) {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = String(text);
    return e;
  }
  function svg(tag, attrs = {}, text) {
    const e = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
    if (text !== undefined) e.textContent = String(text);
    return e;
  }
  const pad = n => String(n).padStart(2, "0");
  function clock(s, hours = false) {
    s = Math.max(0, Math.floor(s));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return hours || h ? `${h}:${pad(m)}:${pad(x)}` : `${m}:${pad(x)}`;
  }
  function ticks(span) {
    const step = LADDER.find(s => Math.floor(span / s) + 1 <= 8) ?? 86400 * Math.ceil(span / (7 * 86400));
    const out = [];
    for (let t = 0; t <= span; t += step) out.push(t);
    return out;
  }
  const short = (s, n = 22) => (s.length <= n ? s : s.slice(0, n - 1) + "…");

  // The bars as they stood at time `at`: a job not yet leased is absent; one that finished later is running.
  function bars(view, at) {
    const out = [];
    for (const j of view.jobs) {
      if (j.worker == null || j.leased_at == null || j.leased_at > at) continue;
      let kind = j.state;
      let end = kind === "done" ? j.done_at : kind === "stalled" || kind === "dead" ? j.stopped_at : at;
      if (end == null) end = j.leased_at;
      if (end > at) { kind = "running"; end = at; }
      out.push({ j, kind, start: j.leased_at, end: Math.max(end, j.leased_at) });
    }
    return out;
  }

  // One time frame for both charts, fixed per view, so a replay grows into it instead of rescaling.
  function frameOf(view) {
    const all = bars(view, view.now);
    const t0 = all.length ? Math.min(...all.map(b => b.start)) : view.now;
    const end = all.length ? Math.max(...all.map(b => b.end)) : view.now;
    return { t0, end, span: Math.max(end - t0, 1), empty: all.length === 0 };
  }
  const xOf = fr => t => LEFT + ((t - fr.t0) / fr.span) * (PLOT_R - LEFT);

  function axis(root, fr, yBase) {
    const x = xOf(fr), long = fr.span >= 3600;
    for (const t of ticks(fr.span)) {
      const tx = x(fr.t0 + t);
      root.append(svg("line", { class: "grid", x1: tx, x2: tx, y1: TOP, y2: yBase }));
      root.append(svg("text", { class: "tick", x: tx, y: yBase + 16, "text-anchor": "middle" }, clock(t, long)));
    }
    root.append(svg("text", { class: "tick", x: PLOT_R, y: yBase + 32, "text-anchor": "end" },
      `time since the first lease (${long ? "h:mm:ss" : "m:ss"})`));
  }

  function describe(b) {
    const j = b.j, parts = [`${j.worker}: scene ${j.scene ?? "?"}`];
    if (j.shot != null) parts.push(`shot ${j.shot}`);
    parts.push(STATE_WORDS[b.kind] ?? b.kind, `${clock(b.end - b.start)}${b.kind === "running" ? " so far" : ""}`);
    if (j.attempts != null) parts.push(`attempt ${j.attempts}`);
    return parts.join(", ");
  }

  function tip(g) {
    const t = $("tip");
    if (!g) { t.hidden = true; return; }
    t.textContent = g.getAttribute("aria-label");
    const box = g.getBoundingClientRect(), host = t.parentElement.getBoundingClientRect();
    t.style.left = `${Math.max(0, Math.min(box.left - host.left, host.width - 280))}px`;
    t.style.top = `${box.bottom - host.top + 6}px`;
    t.hidden = false;
  }

  // Keyboard: one tab stop for the lanes (roving tabindex); arrows move along a lane or to the nearest bar
  // in the next lane that has one; Home and End jump to the first and last bar.
  function rove(e, list, gs, lanes) {
    const cur = e.target.closest && e.target.closest("g.bar");
    if (!cur) return;
    const i = Number(cur.dataset.i), lane = Number(cur.dataset.lane);
    let next = null;
    if (e.key === "ArrowRight" && i + 1 < gs.length && gs[i + 1].dataset.lane === cur.dataset.lane) next = i + 1;
    else if (e.key === "ArrowLeft" && i > 0 && gs[i - 1].dataset.lane === cur.dataset.lane) next = i - 1;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = gs.length - 1;
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const dir = e.key === "ArrowDown" ? 1 : -1;
      for (let l = lane + dir; l >= 0 && l < lanes && next == null; l += dir) {
        gs.forEach((g, k) => {
          if (Number(g.dataset.lane) !== l) return;
          if (next == null || Math.abs(list[k].start - list[i].start) < Math.abs(list[next].start - list[i].start)) next = k;
        });
      }
    }
    if (next == null) return;
    e.preventDefault();
    cur.setAttribute("tabindex", "-1");
    gs[next].setAttribute("tabindex", "0");
    gs[next].focus();
  }

  function drawLanes(view, fr, at, scenes) {
    const x = xOf(fr);
    const names = view.workers.map(w => w.name);
    const lane = new Map(names.map((n, i) => [n, i]));
    const yBase = TOP + Math.max(names.length, 1) * LANE_H;
    const root = svg("svg", { viewBox: `0 0 ${W} ${yBase + AXIS}`, role: "group",
      "aria-label": "Worker lanes: one row per worker, one bar per shot from lease to finish. Arrow keys move between bars." });
    if (fr.empty) {
      root.append(svg("text", { class: "empty", x: LEFT, y: TOP + LANE_H / 2 + 5 }, "No shot has started yet."));
      $("lanes").replaceChildren(root);
      return [];
    }
    names.forEach((n, i) => {
      const y = TOP + i * LANE_H;
      root.append(svg("rect", { class: "lane-bg", x: LEFT, y, width: PLOT_R - LEFT, height: LANE_H }));
      const label = svg("text", { class: "lane-name", x: LEFT - 10, y: y + LANE_H / 2 + 4, "text-anchor": "end" }, short(n));
      label.append(svg("title", {}, n));
      root.append(label);
    });
    axis(root, fr, yBase);
    const list = bars(view, at).filter(b => lane.has(b.j.worker))
      .sort((a, b) => lane.get(a.j.worker) - lane.get(b.j.worker) || a.start - b.start);
    list.forEach((b, i) => {
      const y = TOP + lane.get(b.j.worker) * LANE_H + (LANE_H - BAR_H) / 2;
      const x0 = x(b.start), w = Math.max(x(b.end) - x0, 3);
      const retried = b.j.attempts != null && b.j.attempts > 1;
      const g = svg("g", { class: `bar ${b.kind}${retried ? " retried" : ""}`, tabindex: -1, role: "img",
        "data-i": i, "data-lane": lane.get(b.j.worker), "data-key": `${b.j.worker}|${b.j.scene}|${b.j.shot}|${b.start}`,
        "aria-label": describe(b) });
      g.append(svg("rect", { class: `fill s${scenes.get(b.j.scene) ?? 0}`, x: x0, y, width: w, height: BAR_H, rx: 2 }));
      if (retried) g.append(svg("rect", { x: x0, y, width: w, height: BAR_H, rx: 2, fill: "url(#p-retry)" }));
      if (b.kind === "dead") g.append(svg("rect", { x: x0, y, width: w, height: BAR_H, rx: 2, fill: "url(#p-failed)" }));
      if (b.kind === "running") g.append(svg("path", { class: "open-end", d: `M${x0 + w} ${y} l6 ${BAR_H / 2} l-6 ${BAR_H / 2} z` }));
      root.append(g);
    });
    const gs = [...root.querySelectorAll("g.bar")];
    if (gs.length) gs[0].setAttribute("tabindex", "0");
    root.addEventListener("keydown", e => rove(e, list, gs, names.length));
    root.addEventListener("focusin", e => tip(e.target.closest("g.bar")));
    root.addEventListener("focusout", () => tip(null));
    root.addEventListener("mouseover", e => tip(e.target.closest("g.bar")));
    root.addEventListener("mouseleave", () => tip(null));
    $("lanes").replaceChildren(root);
    return gs;
  }

  function drawRace(view, fr, at) {
    const x = xOf(fr);
    const names = view.workers.map(w => w.name);
    const root = svg("svg", { viewBox: `0 0 ${W} ${RACE_H}`, role: "img",
      "aria-label": "Race chart: finished shots per worker over time. The table below has the numbers." });
    if (fr.empty) {
      root.append(svg("text", { class: "empty", x: LEFT, y: TOP + 20 }, "No shot has started yet."));
      $("race").replaceChildren(root);
      return;
    }
    const doneAt = new Map(names.map(n => [n, []]));
    for (const j of view.jobs) {
      if (j.state === "done" && j.done_at != null && doneAt.has(j.worker)) doneAt.get(j.worker).push(j.done_at);
    }
    for (const a of doneAt.values()) a.sort((p, q) => p - q);
    const most = Math.max(1, ...[...doneAt.values()].map(a => a.length));
    const yBase = RACE_H - AXIS, plotH = yBase - TOP;
    const y = n => yBase - (n / most) * plotH;
    axis(root, fr, yBase);
    const step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find(s => most / s <= 5) ?? 1000;
    for (let n = 0; n <= most; n += step) {
      root.append(svg("line", { class: "grid", x1: LEFT, x2: PLOT_R, y1: y(n), y2: y(n) }));
      root.append(svg("text", { class: "ytick", x: LEFT - 8, y: y(n) + 4, "text-anchor": "end" }, n));
    }
    const until = Math.min(at, fr.end), ends = [];
    names.forEach((n, i) => {
      const times = doneAt.get(n).filter(t => t <= at);
      let d = `M${x(fr.t0)} ${y(0)}`;
      times.forEach((t, k) => { d += ` H${x(t)} V${y(k + 1)}`; });
      d += ` H${x(until)}`;
      root.append(svg("path", { class: `race c${i % PALETTE}`, d }));
      ends.push({ name: n, count: times.length, y: y(times.length) });
    });
    ends.sort((a, b) => a.y - b.y);
    let prev = -Infinity;
    for (const e of ends) { // labelled at the line's end, pushed apart so none overlap
      const ly = Math.max(e.y + 4, prev + 14);
      prev = ly;
      root.append(svg("text", { class: "race-label", x: x(until) + 8, y: ly }, `${short(e.name, 16)} ${e.count}`));
    }
    $("race").replaceChildren(root);
  }

  function tiles(items) {
    $("headline").replaceChildren(...items.map(([id, label, value]) => {
      const box = el("div");
      box.className = "tile";
      const dd = el("dd", value);
      dd.id = `h-${id}`;
      box.append(el("dt", label), dd);
      return box;
    }));
  }

  function headline(view, fr, at) {
    const h = view.headline;
    if (view.live) {
      tiles([["done", "Shots done", `${h.done} of ${h.total}`],
             ["elapsed", "Elapsed", h.elapsed_seconds == null ? "not started" : clock(h.elapsed_seconds)],
             ["rate", "Shots per minute (last 10 min)", h.per_minute == null ? "–" : h.per_minute.toFixed(2)],
             ["left", "Time left", h.eta_seconds == null ? "unknown" : clock(h.eta_seconds)]]);
    } else if (at >= fr.end) {
      tiles([["done", "Shots done", `${h.done} of ${h.total}`],
             ["duration", "Duration", h.duration_seconds == null ? "–" : clock(h.duration_seconds)],
             ["rate", "Shots per minute", h.per_minute == null ? "–" : h.per_minute.toFixed(2)]]);
    } else { // the replay's running counters
      const done = view.jobs.filter(j => j.state === "done" && j.done_at != null && j.done_at <= at).length;
      const secs = Math.max(0, at - fr.t0);
      tiles([["done", "Shots done", `${done} of ${h.total}`],
             ["duration", "Elapsed", clock(secs)],
             ["rate", "Shots per minute", secs > 0 ? (done / (secs / 60)).toFixed(2) : "–"]]);
    }
  }

  function rowsInto(id, rows) {
    $(id).replaceChildren(...rows.map(cells => {
      const tr = el("tr");
      tr.append(...cells.map(c => el("td", c ?? "–")));
      return tr;
    }));
  }

  function tables(view, fr) {
    const order = new Map(view.workers.map((w, i) => [w.name, i]));
    const all = bars(view, view.now).sort((a, b) => (order.get(a.j.worker) ?? 0) - (order.get(b.j.worker) ?? 0) || a.start - b.start);
    rowsInto("lanes-table", all.map(b => [b.j.worker, b.j.scene, b.j.shot, STATE_WORDS[b.kind] ?? b.kind,
      clock(b.start - fr.t0), clock(b.end - b.start), b.j.attempts]));
    rowsInto("race-table", view.workers.map(w => {
      const mine = view.jobs.filter(j => j.worker === w.name && j.state === "done" && j.done_at != null);
      const last = mine.length ? Math.max(...mine.map(j => j.done_at)) : null;
      return [w.name, w.done, last == null ? null : clock(last - fr.t0)];
    }));
    rowsInto("workers", view.workers.map(w => [w.name, w.done,
      w.median_seconds == null ? null : clock(w.median_seconds), w.failures]));
  }

  function sceneKey(scenes) {
    $("scene-key").replaceChildren(...[...scenes].map(([name, i]) => {
      const li = el("li");
      const s = svg("svg", { viewBox: "0 0 28 14", "aria-hidden": "true" });
      s.append(svg("rect", { class: `fill s${i}`, width: 28, height: 14, rx: 2 }));
      li.append(s, document.createTextNode(name));
      return li;
    }));
  }

  let view = null, fr = null, scenes = new Map();

  function setView(v) {
    view = v;
    fr = frameOf(v);
    const names = [...new Set(v.jobs.map(j => j.scene).filter(s => s != null))].sort();
    scenes = new Map(names.map((s, i) => [s, i % PALETTE]));
    $("title").textContent = v.title;
    document.title = v.title;
    const cap = $("caption");
    cap.hidden = !v.caption;
    cap.textContent = v.caption ?? "";
    sceneKey(scenes);
    tables(v, fr);
    const foot = ["Times are counted from the first lease."];
    if (v.truncated) foot.push("Only the first 2000 jobs are shown (the broker's limit).");
    $("foot").textContent = foot.join(" ");
  }

  function draw(at) {
    const active = document.activeElement;
    const focused = active && active.closest ? active.closest("#lanes g.bar") : null;
    const key = focused ? focused.dataset.key : null;
    const gs = drawLanes(view, fr, at, scenes);
    drawRace(view, fr, at);
    headline(view, fr, at);
    if (key) { // a redraw keeps keyboard focus on the same bar
      const g = gs.find(x => x.dataset.key === key);
      if (g) {
        gs.forEach(x => x.setAttribute("tabindex", "-1"));
        g.setAttribute("tabindex", "0");
        g.focus({ preventScroll: true });
      }
    }
  }

  function live() {
    $("workers-sec").hidden = false;
    let last = null, received = 0, localError = false, announced = -Infinity;
    function status() {
      const p = $("status");
      if (localError) {
        p.textContent = "The local fleet-dash server did not answer.";
        p.classList.add("problem");
        return;
      }
      if (!last) return;
      const age = last.age_seconds == null ? null : last.age_seconds + (Date.now() - received) / 1000;
      const parts = [age == null ? "No data yet." : `Last update ${Math.round(age)} s ago.`];
      if (last.error) parts.push(ERRORS[last.error] ?? ERRORS.bad_answer);
      p.textContent = parts.join(" ");
      p.classList.toggle("problem", Boolean(last.error));
    }
    async function poll() {
      try {
        const r = await fetch("/data", { cache: "no-store", credentials: "same-origin" });
        if (!r.ok) throw new Error(`status ${r.status}`);
        const d = await r.json();
        last = d.poll;
        received = Date.now();
        localError = false;
        if (d.view) {
          setView(d.view);
          draw(d.view.now);
          if (Date.now() - announced >= ANNOUNCE_MS) {
            announced = Date.now();
            const h = d.view.headline;
            $("announce").textContent = `${h.done} of ${h.total} shots done; ${h.per_minute ?? 0} per minute; ` +
              `time left ${h.eta_seconds == null ? "unknown" : clock(h.eta_seconds)}.`;
          }
          document.body.dataset.ready = "1";
        }
      } catch {
        localError = true;
      }
      status();
      setTimeout(poll, POLL_MS);
    }
    setInterval(status, 1000);
    poll();
  }

  // The snapshot opens on the finished picture in every case (and so under prefers-reduced-motion);
  // the replay runs only when asked.
  function snapshot() {
    setView(JSON.parse($("data").textContent));
    $("replay").hidden = false;
    let at = fr.end, playing = false, startedAt = 0, lastDraw = 0;
    const show = state => {
      document.body.dataset.replay = state;
      $("replay-clock").textContent = `${clock(at - fr.t0)} of ${clock(fr.end - fr.t0)}`;
    };
    function tick() {
      if (!playing) return;
      const now = performance.now();
      at = Math.min(fr.end, fr.t0 + ((now - startedAt) / REPLAY_MS) * (fr.end - fr.t0));
      if (at >= fr.end || now - lastDraw >= STEP_MS) { draw(at); lastDraw = now; show("playing"); }
      if (at >= fr.end) { playing = false; show("finished"); return; }
      setTimeout(tick, 16);
    }
    function play() {
      if (playing) return;
      if (at >= fr.end) at = fr.t0;
      startedAt = performance.now() - ((at - fr.t0) / Math.max(fr.end - fr.t0, 1e-9)) * REPLAY_MS;
      playing = true;
      lastDraw = 0;
      show("playing");
      tick();
    }
    $("play").addEventListener("click", play);
    $("pause").addEventListener("click", () => { if (playing) { playing = false; show("paused"); } });
    $("restart").addEventListener("click", () => { playing = false; at = fr.t0; play(); });
    draw(at);
    show("finished");
    document.body.dataset.ready = "1";
  }

  if (MODE === "snapshot") snapshot();
  else live();
})();
```

Run: `node --check broker/src/fleet_broker/dash/static/dash.js` (expected: no output) and
`uv run --directory broker pytest tests/test_dash_js.py tests/test_dash_page.py -q` (expected: all pass; the page
tests re-run because the CSP hash and the 2 MB bound now cover the real script).

- [ ] **Step 3: Generalize the CDP harness**

In `review/tools/cdp.mjs`, replace `startDemo` with a general `startServer` and a `startDemo` that calls it:

```js
// Start a uv-run command that prints a one-run address (http://127.0.0.1:<port>/?t=<key>) on stdout; the
// address never leaves this process. Used for fleet-review's demo and fleet-dash's (ADR 0047, ADR 0057).
export async function startServer(project, args, what = args.join(" ")) {
  const proc = spawn("uv", ["run", "-q", "--project", project, ...args],
    { stdio: ["ignore", "pipe", "pipe"], env: { ...process.env, PYTHONUNBUFFERED: "1" } });
  let out = "";
  proc.stdout.on("data", d => { out += d; });
  proc.stderr.on("data", d => { out += d; });
  for (let i = 0; i < 1200; i++) { // fleet-review's first run encodes the test pattern
    const m = out.match(/http:\/\/127\.0\.0\.1:(\d+)\/\?t=(\S+)/);
    if (m) return { base: `http://127.0.0.1:${m[1]}`, login: m[0], stop: () => killTree(proc) };
    if (proc.exitCode !== null) throw new Error(`${what} exited:\n` + out);
    await sleep(100);
  }
  killTree(proc);
  throw new Error(`${what} did not print its address in 120 s`);
}

// Each tool has its own demo folder (a demo resets its log, so two cannot share one); the video is reused.
export function startDemo(name) {
  return startServer(REVIEW, ["fleet-review", "demo", "--no-browser", "--data", join(tmpdir(), name)],
    "fleet-review demo");
}
```

- [ ] **Step 4: Write the browser check**

Create `broker/tools/dash-check.mjs`:

```js
// fleet-dash in a real browser on invented data (ADR 0057, with the ADR 0047 tooling).
//   node broker/tools/dash-check.mjs [--shots DIR]        (needs uv, Node 22+ and Microsoft Edge)
// Checks the live demo page and three snapshots: the finished demo, the same under reduced motion, and a batch
// with nothing leased. --shots DIR also writes light and dark PNGs of both pages (keep DIR outside the repo).
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { click, press, sleep, startEdge, startServer } from "../../review/tools/cdp.mjs";

const BROKER = resolve(fileURLToPath(import.meta.url), "../..");
const at = process.argv.indexOf("--shots");
const SHOTS = at > 0 ? resolve(process.argv[at + 1]) : null;
const BROKER_ONLY = ["demo-model", "demo-v1", "demo-00"]; // job ids, model, prompt version: the trim drops them
const RAW_WORKERS = ["atlas", "birch", "cedar"]; // a snapshot anonymizes them

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };

function snapshot(args, dir) {
  const r = spawnSync("uv", ["run", "-q", "--project", BROKER, "fleet-dash", "snapshot", ...args, "-o", dir],
    { encoding: "utf8" });
  if (r.status !== 0) throw new Error(`fleet-dash snapshot ${args.join(" ")} failed:\n${r.stdout}${r.stderr}`);
  return pathToFileURL(join(dir, "index.html")).href;
}

async function shoot(b, name) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  for (const dark of [false, true]) {
    await b.theme(dark);
    await sleep(300);
    const r = await b.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
    writeFileSync(join(SHOTS, `${name}-${dark ? "dark" : "light"}.png`), Buffer.from(r.result.data, "base64"));
  }
  await b.theme(false);
}

const page = b => b.js(`({
  ready: document.body.dataset.ready, replay: document.body.dataset.replay,
  lanes: document.querySelectorAll('#lanes .lane-name').length,
  bars: document.querySelectorAll('#lanes g.bar').length,
  dead: document.querySelectorAll('#lanes g.bar.dead rect[fill="url(#p-failed)"]').length,
  retried: document.querySelectorAll('#lanes g.bar.retried rect[fill="url(#p-retry)"]').length,
  race: document.querySelectorAll('#race path.race').length,
  done: document.getElementById('h-done')?.textContent,
  laneRows: document.querySelectorAll('#lanes-table tr').length,
  tables: document.querySelectorAll('details > table').length,
  workers: document.querySelectorAll('#workers tr').length,
  workersShown: !document.getElementById('workers-sec').hidden,
  empty: document.getElementById('lanes').textContent,
  status: document.getElementById('status').textContent,
  announce: document.getElementById('announce').textContent,
  html: document.documentElement.outerHTML.replace(/base64,[A-Za-z0-9+\/=]+/g, ""), // a name could occur in a font
  fonts: [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family).join(','),
})`);

let server, b;
const work = mkdtempSync(join(tmpdir(), "fleet-dash-check-"));
try {
  server = await startServer(BROKER, ["fleet-dash", "demo", "--no-browser"], "fleet-dash demo");
  b = await startEdge();
  const offsite = [], errors = [];
  b.on(e => {
    if (e.method === "Network.requestWillBeSent") {
      const u = e.params.request.url;
      if (!u.startsWith(server.base) && !u.startsWith("data:") && !u.startsWith("file:")) offsite.push(u);
    }
    if (e.method === "Runtime.exceptionThrown") errors.push(e.params.exceptionDetails.exception?.description ?? "exception");
    if (e.method === "Log.entryAdded" && /Content.Security.Policy/i.test(e.params.entry.text)) errors.push(e.params.entry.text);
  });
  await b.send("Network.enable");
  await b.send("Log.enable");

  // the live page, on the demo's moving batch
  await b.go(server.login);
  check("the live page draws", await b.until("document.body.dataset.ready === '1'", 20000), "data-ready");
  let p = await page(b);
  check("three worker lanes", p.lanes === 3, p.lanes);
  check("bars are drawn", p.bars > 0, p.bars);
  check("three race lines", p.race === 3, p.race);
  check("the headline counts shots", /^\d+ of 24$/.test(p.done), p.done);
  check("the per-worker table has three rows", p.workers === 3 && p.workersShown, p.workers);
  check("the lanes table lists every bar", p.laneRows === p.bars, `${p.laneRows} rows, ${p.bars} bars`);
  check("both charts have a text table", p.tables >= 2, p.tables);
  check("headings use the bundled Fraunces", p.fonts.includes("Fraunces"), p.fonts);
  check("the announcer spoke once", p.announce.includes("shots done"), p.announce);
  const data = await b.js("(async () => await (await fetch('/data')).text())()");
  check("/data carries no broker-only field", BROKER_ONLY.every(s => !data.includes(s) && !p.html.includes(s)), "");
  await sleep(6000);
  p = await page(b);
  const age = Number((p.status.match(/Last update (\d+) s ago/) ?? [])[1]);
  check("the status says how fresh the data is", age >= 0 && age <= 10, p.status);
  await b.js("document.querySelector('#lanes g.bar[tabindex=\"0\"]').focus(); 0");
  await press(b, "ArrowRight");
  const k = await b.js(`(() => { const a = document.activeElement, f = a.querySelector('.fill');
    return {bar: a.matches('#lanes g.bar'), i: a.dataset.i, tip: !document.getElementById('tip').hidden,
            text: document.getElementById('tip').textContent, ring: getComputedStyle(f).strokeWidth}; })()`);
  check("ArrowRight moves to the next bar", k.bar && k.i === "1", k.i);
  check("keyboard focus shows the bar's details", k.tip && /shot \d+/.test(k.text), k.text);
  check("the focused bar has a visible ring", k.ring === "3px", k.ring);
  await shoot(b, "dash-live");

  // the snapshot of the finished demo
  const finished = snapshot(["--demo"], join(work, "demo"));
  await b.go(finished);
  check("the snapshot draws", await b.until("document.body.dataset.ready === '1'", 10000), "data-ready");
  p = await page(b);
  check("it opens on the finished picture", p.replay === "finished" && p.done === "23 of 24", `${p.replay} ${p.done}`);
  check("all 24 bars", p.bars === 24, p.bars);
  check("the failed shot is cross-hatched", p.dead === 1, p.dead);
  check("the retried shot is striped", p.retried >= 1, p.retried);
  check("workers are anonymized", p.html.includes("GPU 1") && RAW_WORKERS.every(w => !p.html.includes(w)), "");
  check("no broker-only field in the file", BROKER_ONLY.every(s => !p.html.includes(s)), "");
  check("no per-worker table in a snapshot", !p.workersShown, p.workersShown);
  await click(b, "#play");
  await sleep(3000);
  p = await page(b);
  check("the replay runs", p.replay === "playing" && parseInt(p.done, 10) < 23, `${p.replay} ${p.done}`);
  await click(b, "#pause");
  const paused = await b.js("document.getElementById('replay-clock').textContent");
  await sleep(1000);
  check("pause holds", await b.js("document.getElementById('replay-clock').textContent") === paused, paused);
  await click(b, "#play");
  check("the replay reaches the end", await b.until("document.body.dataset.replay === 'finished'", 20000), "finished");
  p = await page(b);
  check("and ends on the finished picture", p.done === "23 of 24" && p.bars === 24, `${p.done} ${p.bars}`);
  await shoot(b, "dash-snapshot");

  // reduced motion: still opens on the finished picture and plays only on request
  await b.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
  await b.go(finished);
  await sleep(1000);
  p = await page(b);
  check("reduced motion opens finished and still", p.replay === "finished" && p.done === "23 of 24", `${p.replay} ${p.done}`);
  await b.send("Emulation.setEmulatedMedia", { features: [] });

  // a batch with nothing leased
  const empty = join(work, "empty.json");
  writeFileSync(empty, JSON.stringify({ batch: "nothing-leased", truncated: false, jobs: [1, 2, 3].map(n => ({
    job_id: `e${n}`, scene: "demo-s1", shot: n, state: "queued", attempts: 0, enqueued_at: 1000 + n,
    leased_at: null, lease_expires_at: null, leased_by: null, done_at: null, done_by: null })) }));
  await b.go(snapshot(["--from-json", empty], join(work, "empty")));
  p = await page(b);
  check("a batch with nothing leased", p.empty.includes("No shot has started yet.") && p.done === "0 of 3", `${p.done}`);

  check("no script error or CSP violation", errors.length === 0, errors.join(" | ") || "none");
  check("nothing was fetched from outside", offsite.length === 0, offsite.join(" ") || "none");
} catch (e) {
  check("harness", false, e.stack);
} finally {
  b?.close();
  server?.stop();
  rmSync(work, { recursive: true, force: true, maxRetries: 5 });
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  await sleep(600);
  process.exit(ok ? 0 : 1);
}
```

- [ ] **Step 5: Run the browser check, then fleet-review's (the shared harness changed)**

Run: `node broker/tools/dash-check.mjs`
Expected: `ALL PASS (n)`. A failing check names what it saw; fix `dash.js` (or the check, only if the check itself is
wrong), and re-run. Then run `node review/tools/browser-check.mjs`; expected `ALL PASS` as before (needs ffmpeg).

- [ ] **Step 6: Look at it**

Run: `node broker/tools/dash-check.mjs --shots <a folder outside the repo>` and look at the four PNGs in both themes:
the lanes read left to right, the race labels do not overlap, the failed bar's cross-hatch and the retried bar's
stripes are visible on every scene colour, the headline tiles fit. Fix what reads badly in `dash.css` or `dash.js`.

- [ ] **Step 7: Commit**

```bash
pre-commit run --files broker/src/fleet_broker/dash/static/dash.js broker/tests/test_dash_js.py broker/tools/dash-check.mjs review/tools/cdp.mjs
git add broker/src/fleet_broker/dash/static/dash.js broker/tests/test_dash_js.py broker/tools/dash-check.mjs review/tools/cdp.mjs
git commit -F - <<'EOF'
feat(dash): the SVG renderer, replay and a headless-Edge check (ADR 0057)

review/tools/cdp.mjs gains startServer so both tools share the CDP harness.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

---

### Task 7: Runbook, spec record, learning log, full check

**Model tier:** sonnet (prose with exact commands; the full suite).

**Files:**
- Modify: `docs/runbook.md` (a new section after "Watching a batch"),
  `docs/superpowers/specs/2026-12-03-fleet-dash-design.md` (append the planning decisions), `docs/learning-log.md`
  (append an entry), `docs/decisions.md` (one line under the theme that lists ADR 0041, pointing at 0057)

- [ ] **Step 1: Add the runbook section**

Insert after the "Watching a batch" section of `docs/runbook.md`:

````markdown
## Watching a batch on a page (fleet-dash)

**When.** A batch runs and you want to watch it in the browser, or it has finished and you want one picture of it
for the portfolio (ADR 0057). `fleet-progress` and `fleet-timeline` stay for the terminal and the plain SVG.

**Steps.**
1. Live page. The token is read from the vault and stays in the local fleet-dash process; the browser gets only the
   trimmed view. **Name mismatch:** the vault holds the viewer token as `FLEET_WORKER_TOKEN_VIEWER`, while fleet-dash
   (like fleet-progress) reads `FLEET_VIEWER_TOKEN`; the command maps one to the other until the live-secret-reads
   change (ADR pending) settles one name. Set `FLEET_BROKER_URL` as in "Watching a batch".
   `./scripts/with-secrets.ps1 -Names FLEET_WORKER_TOKEN_VIEWER -- pwsh -NoProfile -Command '$env:FLEET_VIEWER_TOKEN = $env:FLEET_WORKER_TOKEN_VIEWER; uv run --directory broker fleet-dash serve ch1-s007-pass1 --label pc="Main PC"'`
   It prints `fleet-dash: http://127.0.0.1:<port>/?t=<key>` and opens it; the address works only for this run.
   Ctrl+C stops it; the batch finishing does not.
2. If the page says "the viewer token was refused": the vault copy is likely stale (a rolled registry entry).
   Check the registry entry and the vault copy (docs/secrets.md, "Named worker tokens"). "No such batch": the name is
   wrong, or none of its jobs is within the viewer's clearance. "The broker did not answer": the page keeps the last
   data and shows its age.
3. Snapshot of a finished batch, while the broker still has it (same token wrapper as step 1):
   `uv run --directory broker fleet-dash snapshot ch1-s007-pass1 -o <a folder outside the repo> --title "..." --caption "..."`.
   Later, offline and without a token, from the JSON `fleet-timeline --save-json` wrote:
   `uv run --directory broker fleet-dash snapshot --from-json <saved>.json -o <folder>` (`--directory broker` runs
   from `broker/`, so give absolute paths or paths relative to it). It writes `<folder>/index.html`, one file.
   Worker names become "GPU 1", "GPU 2"... unless labelled; it holds scene ids, shot numbers, states and relative
   times only. It refuses an existing file and any folder inside a git working tree unless `--force`.
4. Before the snapshot goes to the portfolio: open it, check the title, caption and labels, and that no worker name
   you would not publish shows. The maintainer (or the portfolio-updater agent) copies it into the portfolio
   repository; fleet-dash never writes there.
5. Check the page itself after changing it: `node broker/tools/dash-check.mjs` (needs uv, Node 22+ and Edge; prints
   `ALL PASS (n)`); `--shots <dir>` writes light and dark PNGs.

**Expected.** The live page refreshes every 5 s: shots done of total, elapsed, shots per minute over the last 10
minutes, time left; one lane per worker; a race chart; a per-worker table. The snapshot opens on the finished
picture; Play replays the batch in about 15 s.
````

- [ ] **Step 2: Record the planning decisions in the spec**

Append to `docs/superpowers/specs/2026-12-03-fleet-dash-design.md` a section `## Decisions made while planning
(2026-12-03)` containing the numbered list from this plan's "Decisions made while planning" section, verbatim.

- [ ] **Step 3: Learning log and decisions index**

Append an entry to `docs/learning-log.md` in the file's existing format: what was built (fleet-dash serve, snapshot,
demo, the check), what was learned (allow-list vs deny-list at a trust boundary; a token-holding local proxy vs the
browser calling the broker; CSP hashes for a self-contained file; roving tabindex for chart keyboard access), and the
numbers measured now: the demo snapshot's size in KB (`(Get-Item <folder>/index.html).Length / 1KB` after
`fleet-dash snapshot --demo -o <folder>`), the browser check's run time, and the requests per hour per open page
(720 to the broker, 720 to `/data`). Add one line to `docs/decisions.md` under the theme that lists ADR 0041:
`fleet-dash shows a batch live or as a portfolio snapshot; the token stays in a local process and only allow-listed
fields leave. [0057](adr/0057-fleet-dash-live-page-and-snapshot.md)`.

- [ ] **Step 4: Full check**

Run: `scripts/check.sh` (bash; it starts a throwaway Postgres for the broker's store tests unless
`FLEET_TEST_DATABASE_URL` is set).
Expected: `pre-commit: ok` and every package's tests ok. Read the summary lines, not the exit code of a pipe.

- [ ] **Step 5: Commit**

```bash
git add docs/runbook.md docs/superpowers/specs/2026-12-03-fleet-dash-design.md docs/learning-log.md docs/decisions.md
git commit -F - <<'EOF'
docs: fleet-dash runbook, planning decisions and learning log (ADR 0057)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
```

After the whole-branch review, ship with `scripts/ship-pr.sh` (the controller decides `--hold`). In the hand-off to
the maintainer, give the short concept review the project's learning mode asks for (allow-list at a trust boundary,
the local token-holding proxy, CSP hashes, roving tabindex), with the measured numbers.
