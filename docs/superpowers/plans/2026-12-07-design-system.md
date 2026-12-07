# fleet-review design system: foundation and AA fixes, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the design system's foundation in one PR: the seven contrast fixes, the tokens and canonical rules in
`review.css`, the demo-only `/styleguide` inventory with its drift section, the `fleet-design` skill, and
`design-check.mjs`, which fails when a page drifts from the canonical set.

**Architecture:** `review.css` stays the one source. Theme tokens move to `light-dark()` so one page can show both
themes. Shared base rules get the canonical values, and every state rule can be forced with `data-force` so the
inventory can show it. `fleet_review/styleguide.py` builds `/styleguide` with the pages' own helpers, and holds
`DRIFT`, the list of open drift cases. The page embeds `DRIFT` as JSON. `review/tools/design-check.mjs` collects
records from every demo route in headless Edge (through `cdp.mjs`) and judges them with the pure rules in
`review/tools/design-rules.mjs`. Those rules are unit-tested in `js-check.mjs`.

**Tech Stack:** Python 3.11+ / FastAPI / pytest (uv), plain CSS (`light-dark()`), classic browser scripts, Node 22+
ESM tools with no npm packages, headless Microsoft Edge over CDP.

**Spec:** `docs/superpowers/specs/2026-12-07-design-system-design.md` (approved 2026-12-07). ADR:
`docs/adr/0091-fleet-review-design-system-inventory-and-rules.md` (stays **Proposed** until the PR is approved).

**Out of scope:** page migrations (queue, story bible, borders, listen, pass 2, chapter, names, history), the frame
tile (it comes with the bible migration), and per-page Undo wiring. Each page migration gets its own plan after the
maintainer picks a concept direction. This plan only lists each page's open cases in `styleguide.DRIFT`.

## Global Constraints

- No absolute user paths or personal information in the repo (pre-commit and CI enforce it); repo-relative paths only.
- Invented demo data only: every sample, drift case and test string is made up (no game text, no dialogue).
- Conventional commit subjects. Every commit message ends with these two trailers:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7`.
- `scripts/check.sh` must pass before the PR. Ship as **one PR** with `scripts/ship-pr.sh --hold`, because ADR 0091 is Proposed. Do not edit the ADR.
- Never run `check.sh` or a browser check in two tracks at once. Never kill processes by name, and leave no Edge or
  demo process running (the `cdp.mjs` teardown does this; always stop in `finally`).
- WCAG AA: text 4.5:1, control edges 3:1 (`--field-edge`), in both themes and on the stage.
- `prefers-reduced-motion` is respected: every duration comes from `--dur`/`--dur-fast`, which are 0ms under reduce. Nothing pulses or flashes.
- Values verbatim from the spec: `--step--2` = 0.82rem; single-line control min-height 40px; list row min 44px;
  disabled opacity .45; pill `padding: 0.08em 0.65em`, radius 999px, 1px currentColor; buttons `0.5em 0.9em`;
  fields `var(--space-2) var(--space-3)`, `--step--1`/1.5; radius `--radius` (8px); gap `var(--space-2)`; stage
  button edge `--fleet-dim` (about 6:1); `--on-conflict` #fff light, the dark `--paper` (#17150f) dark (about 6:1);
  "moved" `--fleet-ink` 600; segment dividers `--field-edge`; Undo toast 10 s after pointer and focus leave.
- Rule 2 against rule 3: no line says what a button will do (the toast says what happened, afterwards). A disabled
  control keeps one short line that states its blocker, shown only while it is disabled.
- No component library, no build step, no network dependency, no npm packages (ADR 0046/0047).
- Every behaviour change has a test that fails without it (narrow test first, full suite last); prove the key ones with `scripts/mutate.py`.
- Edit with the Edit/Write tools, not shell scripts; keep tool output bounded; `set -o pipefail` when piping a test run.
- No `.github/` change is planned. If one becomes necessary (for example the review-js job's timeout), run the
  `infra-reviewer` agent in the foreground first.

## Review Focus

1. A keyboard user tabs into the Undo toast, then the pointer leaves: the toast stays while focus is inside (Task 4, `focus inside keeps an Undo notice`).
2. A new notice arrives while an Undo notice is up: it replaces the old one, timing included, and the old Undo button goes (Task 4, `a new notice replaces an Undo notice`).
3. The inventory's dark column must actually render the dark tokens; `light-dark()` resolves per container only if the tokens are never resolved early (Task 7, `the dark column is dark`).
4. At 900px the fluid `--step--1` makes every canonical size smaller than at 1440; the size rule must compare against the canonical value at the same width (Task 6, `canonical values are per width`).
5. A drift case excuses only its own rules: a D1 size case must not hide a contrast failure on the same element (Task 6, `judge: a drift case excuses only its own rules`).

---

## File structure

| File | Responsibility |
|---|---|
| `review/src/fleet_review/static/review.css` | tokens (`light-dark()`), canonical rules, forced states, AA fixes, the `/styleguide` sample grid |
| `review/tests/cssfacts.py` (new) | test helpers: theme tokens, WCAG contrast, the declarations a selector gets |
| `review/tests/test_frame.py` | token and contrast pins (moves its helpers to `cssfacts.py`) |
| `review/tests/test_canon.py` (new) | the canonical rules in `review.css` |
| `review/src/fleet_review/static/toast-plan.js` (new) | the toast's timing, pure |
| `review/src/fleet_review/static/review.js` | `toast()` with Undo, the role switch |
| `review/src/fleet_review/pages.py` | `assets()`, `_page()` toast markup, `pill()` docstring |
| `review/src/fleet_review/styleguide.py` (new) | `/styleguide` page, `SECTIONS`, `RULES`, `Drift`, `DRIFT` |
| `review/src/fleet_review/static/styleguide.js` (new) | measured values and token names beside each sample, width toggle |
| `review/src/fleet_review/app.py`, `cli.py` | `create_app(styleguide=...)`, the demo passes `True` |
| `review/tests/test_styleguide.py` (new) | route, demo-only, page content, drift data |
| `review/tools/design-rules.mjs` (new) | pure rules: colour maths, kinds, findings, judge |
| `review/tools/design-check.mjs` (new) | the browser harness and the in-page collector, `--mutate` |
| `review/tools/js-check.mjs` | unit tests for toast-plan.js, styleguide.js, design-rules.mjs |
| `scripts/check.sh` | `design-check` joins the `review_js` loop (CI runs it through `check.sh review-js`) |
| `review/tools/capture.mjs` | `/styleguide` screenshots |
| `.claude/skills/fleet-design/SKILL.md` (new) | the design-rules skill |
| `docs/learning-log.md` | the entry for this PR |

Tests run from `review/`: `cd review && uv run --locked pytest tests/<file> -q -p no:cacheprovider`.

---

### Task 1: Theme tokens in one place (`light-dark()`), `--step--2`, `--event`, `--on-conflict`

**Files:**
- Create: `review/tests/cssfacts.py`
- Modify: `review/src/fleet_review/static/review.css` (the `:root` block, the `@media (prefers-color-scheme: dark)` block, the two `var(--neighbour)` uses)
- Modify: `review/tests/test_frame.py` (helpers move to `cssfacts.py`; new tests)

**Interfaces:**
- Produces (in `review/tests/cssfacts.py`): `css() -> str` (review.css without comments), `root_block() -> str`,
  `themes() -> dict[str, dict[str, str]]` (`{"light": {token: "#rrggbb"}, "dark": {...}}`),
  `contrast(a: str, b: str) -> float` (hex in), `decls(selector: str) -> dict[str, str]` (every rule whose
  top-level selector list holds exactly `selector`, whitespace-normalised, later rules winning; values
  whitespace-normalised).
- Produces (CSS): tokens `--step--2`, `--event`, `--on-conflict`; `--neighbour` and `--low` gone.

- [ ] **Step 1: Write the failing tests** (append to `review/tests/test_frame.py`)

```python
THEMED = {  # ADR 0047/0089 values, unchanged by the move to light-dark() (ADR 0091): (light, dark)
    "paper": ("#f3efe6", "#17150f"),
    "raised": ("#faf7f0", "#211e17"),
    "ink": ("#141414", "#f3efe6"),
    "ink-soft": ("#26241f", "#ddd6c8"),
    "muted": ("#5c574f", "#a59d8f"),
    "accent": ("#b83a14", "#f2794a"),
    "on-accent": ("#ffffff", "#17150f"),
    "rule": ("#141414", "#f3efe6"),
    "rule-soft": ("#d8d1c2", "#3a352b"),
    "field-edge": ("#857d70", "#7a7263"),
    "conflict": ("#c2362f", "#ef6b5f"),
    "on-conflict": ("#ffffff", "#17150f"),
    "event": ("#96560f", "#e0a050"),
    "stale": ("#7a5b9e", "#b8a0e0"),
    "done": ("#386f44", "#7cc68e"),
}


def test_theme_tokens_are_light_dark_pairs_in_one_place():
    # ADR 0091: one value pair per token, so a box with color-scheme: dark shows the dark theme beside a light one
    import re

    from cssfacts import css, root_block

    assert "prefers-color-scheme: dark" not in css()
    for name, pair in THEMED.items():
        m = re.search(
            rf"--{name}:\s*light-dark\((#[0-9a-fA-F]{{6}}),\s*(#[0-9a-fA-F]{{6}})\)", root_block()
        )
        assert m and (m.group(1).lower(), m.group(2).lower()) == pair, (name, m and m.groups())


def test_step_minus_2_is_the_one_small_text_size():
    from cssfacts import root_block

    assert "--step--2: 0.82rem;" in root_block()


def test_event_replaces_neighbour_and_low_is_gone():
    import re

    from cssfacts import css

    assert not re.search(r"--neighbour\b|--low\b", css())
    assert "var(--event)" in css()
```

Also put this import at the top of `test_frame.py`, under the existing `from fleet_review.pages import ...` line.
`cssfacts.py` does not exist yet, which is part of the red.

```python
from cssfacts import contrast as _contrast
from cssfacts import themes as _themes
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run --locked pytest tests/test_frame.py -q -p no:cacheprovider`
Expected: a collection error, `ModuleNotFoundError: No module named 'cssfacts'`.

- [ ] **Step 3: Create `review/tests/cssfacts.py`**

```python
"""Facts about review.css for the tests (ADR 0089, ADR 0091): the theme tokens, WCAG contrast, and the declarations
a selector gets. Reads the packaged stylesheet, the same bytes /static/review.css serves."""

import re

from fleet_review.pages import asset

HEX = r"#[0-9a-fA-F]{6}"


def css() -> str:
    """review.css without its comments."""
    return re.sub(r"/\*.*?\*/", "", asset("review.css").decode(), flags=re.DOTALL)


def root_block() -> str:
    """The first `:root { ... }` block: the tokens (the reduced-motion block comes later)."""
    text = css()
    start = text.index(":root {")
    return text[start : text.index("}", start)]


def themes() -> dict[str, dict[str, str]]:
    """Every hex token of the first :root block, per theme: `light-dark(a, b)` gives a to light and b to dark; a plain
    hex (the Night film stage) is the same in both."""
    block = root_block()
    plain = dict(re.findall(rf"--([a-z0-9-]+):\s*({HEX})\s*;", block))
    pairs = re.findall(rf"--([a-z0-9-]+):\s*light-dark\(\s*({HEX})\s*,\s*({HEX})\s*\)", block)
    return {
        "light": {**plain, **{n: a.lower() for n, a, _ in pairs}},
        "dark": {**plain, **{n: b.lower() for n, _, b in pairs}},
    }


def contrast(a: str, b: str) -> float:
    """WCAG 2 contrast ratio of two #rrggbb colours."""

    def lum(h: str) -> float:
        c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _split(selectors: str) -> list[str]:
    """A selector list split on its top-level commas only (`:is(a, b)` stays whole), each whitespace-normalised."""
    parts, cur, depth = [], "", 0
    for ch in selectors:
        depth += ch in "([" and 1 or ch in ")]" and -1 or 0
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    parts.append(cur)
    return [" ".join(p.split()) for p in parts]


def decls(selector: str) -> dict[str, str]:
    """The declarations of every rule whose selector list holds exactly `selector` (later rules win). Rules inside an
    @media block count too; pin those selectors with care."""
    want = " ".join(selector.split())
    out: dict[str, str] = {}
    for sels, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css()):
        if want in _split(sels):
            for d in body.split(";"):
                if ":" in d:
                    k, v = d.split(":", 1)
                    out[k.strip()] = " ".join(v.split())
    return out
```

- [ ] **Step 4: Delete the old helpers from `test_frame.py`**

Delete the `def _tokens(...)`, `def _themes(...)` and `def _contrast(...)` functions (about lines 99-124). The
imports from Step 1 replace them, and every existing test keeps calling `_themes()` and `_contrast()` by the same
names.

- [ ] **Step 5: Rewrite the token block in `review.css`**

Replace the whole `:root { ... }` block at the top of the file, and the `@media (prefers-color-scheme: dark) { ... }`
block after it, with this. The reduced-motion block stays as it is.

```css
:root {
  color-scheme: light dark;
  /* the site's base (portfolio src/design/tokens.css). Each theme token is light-dark(light, dark) (ADR 0091): one
     place per token, the system theme picks on the pages, and a box with color-scheme: dark shows the dark theme
     beside a light one (/styleguide) */
  --paper: light-dark(#f3efe6, #17150f);
  --raised: light-dark(#faf7f0, #211e17);
  --ink: light-dark(#141414, #f3efe6);
  --ink-soft: light-dark(#26241f, #ddd6c8);
  --muted: light-dark(#5c574f, #a59d8f);
  --accent: light-dark(#b83a14, #f2794a); /* act here: the primary, focus, links, the card with the next action */
  --on-accent: light-dark(#ffffff, #17150f);
  --rule: light-dark(#141414, #f3efe6);
  --rule-soft: light-dark(#d8d1c2, #3a352b);
  /* control borders, 3:1 on paper and raised (ADR 0089); dividers stay on --rule-soft */
  --field-edge: light-dark(#857d70, #7a7263);
  --font-display: "Fraunces", Georgia, "Times New Roman", serif;
  --font-text: "Public Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
  --display-axes: "SOFT" 50, "WONK" 1;
  --step--2: 0.82rem; /* the one small size: .why, hints, pills, the caps label (ADR 0091) */
  --step--1: clamp(0.83rem, 0.8rem + 0.15vw, 0.9rem);
  --step-0: clamp(1rem, 0.97rem + 0.15vw, 1.0625rem);
  --step-1: clamp(1.3rem, 1.2rem + 0.5vw, 1.5rem);
  --step-2: clamp(1.7rem, 1.4rem + 1.4vw, 2.4rem);
  --space-1: 0.25rem;
  --space-2: 0.5rem;
  --space-3: 0.75rem;
  --space-4: 1rem;
  --space-5: 1.5rem;
  --space-6: 2.5rem;
  --radius: 8px;
  --page: 76rem;
  --gutter: clamp(1rem, 4vw, 2.5rem);
  --dur-fast: 150ms;
  --dur: 250ms;
  --ease-out: cubic-bezier(0.2, 0.7, 0.2, 1);

  /* status roles: one meaning per colour (ADR 0091); red is a problem only */
  --conflict: light-dark(#c2362f, #ef6b5f);
  --on-conflict: light-dark(#ffffff, #17150f); /* text on --conflict: about 5.4:1 light, 6:1 dark */
  --event: light-dark(#96560f, #e0a050); /* a game event (was --neighbour); 5.0:1 on the light --paper */
  --stale: light-dark(#7a5b9e, #b8a0e0);
  --done: light-dark(#386f44, #7cc68e); /* 5.2:1 on --paper (was 4.49) */

  /* the gpu-fleet world, Night film (same in both themes) */
  --fleet-stage: #1b1813;
  --fleet-stage-2: #24201a;
  --fleet-track: #2c271f;
  --fleet-line: #3d362b;
  --fleet-ink: #e9e2d3;
  --fleet-dim: #a59d8f;
  --fleet-scene: #f2794a;
  --fleet-cut: #b9ad97;
  --fleet-event: #e0b44c;
  --fleet-head: #f3efe6;
  --fleet-ghost: #8a7f6c;
}
```

Then rename the two uses: `.entry-row.moving { border-left-color: var(--neighbour); }` becomes `var(--event)`, and
`.moves { color: var(--neighbour); ... }` becomes `var(--event)`. Leave the class names `.strip .fill.neighbour`
and `.strip .fill.low` alone: they are queue reasons, not tokens.

- [ ] **Step 6: Run the file to verify it passes**

Run: `cd review && uv run --locked pytest tests/test_frame.py -q -p no:cacheprovider`
Expected: all pass. The old pins (`--field-edge` 3:1, the pills at 4.5:1) now read the pairs.

- [ ] **Step 7: Mutation check**

Run: `uv run --no-project scripts/mutate.py review/src/fleet_review/static/review.css "--paper: light-dark(#f3efe6, #17150f);" "--paper: #f3efe6;" --pkg review -- tests/test_frame.py -q`
Expected: `CAUGHT`.

- [ ] **Step 8: Commit**

```bash
git add review/tests/cssfacts.py review/tests/test_frame.py review/src/fleet_review/static/review.css
git commit -m "$(cat <<'EOF'
refactor(review): theme tokens as light-dark() pairs; --step--2, --event, --on-conflict (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 2: The seven contrast failures, fixed globally

The census's seven failures, numbered as in the spec. Failure 5, "a collapsed button's text 1.04:1", is the bible's
"view large" button (`bible.js` gives it the classes `thumb view-large`). `.bible button.thumb` collapses it with
`line-height: 0`, and it keeps the `--ink` text of the base `button` rule on the stage: #141414 on #24201a is about
1.04:1. Task 7's contrast rule confirms that no other text is below 4.5:1.

**Files:**
- Modify: `review/src/fleet_review/static/review.css`
- Test: `review/tests/test_frame.py`

**Interfaces:**
- Consumes: `cssfacts.decls`, `themes`, `contrast` (Task 1).
- Produces: the rules `.stage button` (edge `--fleet-dim`), `.bible .cands figure.cand` (edge `--fleet-dim`),
  `.seg button` (divider `--field-edge`), `.bible button.thumb` (`border: 0`),
  `.bible .cands button.thumb.view-large`, `.moved`, `#toast.error` (`--on-conflict`).

- [ ] **Step 1: Write the failing tests** (append to `test_frame.py`)

```python
STAGE_BACKS = ("fleet-stage", "fleet-stage-2")


def test_stage_button_edge_meets_3_to_1():
    # census failure 1: --fleet-line on the stage, 1.48:1; --fleet-dim is about 6:1 (spec, Buttons)
    from cssfacts import decls

    assert decls(".stage button")["border-color"] == "var(--fleet-dim)"
    t = _themes()["light"]
    for bg in STAGE_BACKS:
        assert _contrast(t["fleet-dim"], t[bg]) >= 3.0, bg


def test_unpicked_frame_tile_edge_meets_3_to_1():
    # census failure 2: the tile's 2px --fleet-line edge on the dark paper, 1.48:1. On the light paper the tile's dark
    # fill is its edge.
    from cssfacts import decls

    assert decls(".bible .cands figure.cand")["border"] == "2px solid var(--fleet-dim)"
    th = _themes()
    for bg in ("paper", "raised"):
        assert _contrast(th["dark"]["fleet-dim"], th["dark"][bg]) >= 3.0, bg
        assert _contrast(th["light"]["fleet-stage-2"], th["light"][bg]) >= 3.0, bg


def test_segment_dividers_meet_3_to_1():
    # census failure 3: --rule-soft dividers, 1.32:1
    from cssfacts import decls

    assert decls(".seg button")["border-right"] == "1px solid var(--field-edge)"


def test_image_buttons_have_no_edge_of_their_own():
    # census failure 4: a --rule-soft edge, 1.42:1; the frame's container gives the edge (spec, Buttons)
    from cssfacts import decls

    assert decls(".bible button.thumb")["border"] == "0"


def test_view_large_is_a_readable_stage_button():
    # census failure 5: "view large" took button.thumb's line-height 0 and the --ink text on the stage, 1.04:1
    from cssfacts import decls

    d = decls(".bible .cands button.thumb.view-large")
    assert d["line-height"] == "1.2" and d["color"] == "var(--fleet-ink)"
    assert d["border"] == "1px solid var(--fleet-dim)" and d["min-height"] == "40px"
    t = _themes()["light"]
    assert _contrast(t["fleet-ink"], t["fleet-stage-2"]) >= 4.5


def test_moved_on_the_stage_reads_at_4_5():
    # census failure 6: --accent on the stage, 3.08:1
    from cssfacts import decls

    d = decls(".moved")
    assert (
        d["color"] == "var(--fleet-ink)"
        and d["font-weight"] == "600"
        and d["font-size"] == "var(--step--2)"
    )
    t = _themes()["light"]
    assert _contrast(t["fleet-ink"], t["fleet-stage"]) >= 4.5


def test_error_toast_text_meets_4_5_in_both_themes():
    # census failure 7: #fff on the dark theme's --conflict, 3.03:1
    from cssfacts import decls

    d = decls("#toast.error")
    assert d["color"] == "var(--on-conflict)" and d["background"] == "var(--conflict)"
    for name, t in _themes().items():
        assert _contrast(t["on-conflict"], t["conflict"]) >= 4.5, name
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run --locked pytest tests/test_frame.py -q -p no:cacheprovider -k "stage_button_edge or tile_edge or dividers or image_buttons or view_large or moved or error_toast"`
Expected: 7 failed. Each is a `KeyError` on `line-height`, or an assertion on the old value.

- [ ] **Step 3: Fix the seven rules in `review.css`**

1. In `.stage button { ... }`, change `border-color: var(--fleet-line);` to `border-color: var(--fleet-dim);`
   and add this comment above the rule: `/* census failure 1: the edge was --fleet-line, 1.48:1 (ADR 0091) */`.
2. In `.bible .cands figure.cand { ... }`, change `border: 2px solid var(--fleet-line);` to
   `border: 2px solid var(--fleet-dim); /* census failure 2: 1.48:1 on the dark paper */`.
3. In `.seg button { ... }`, change `border-right: 1px solid var(--rule-soft);` to
   `border-right: 1px solid var(--field-edge);`.
4. In `.bible button.thumb { ... }`, change `border: 1px solid var(--rule-soft);` to
   `border: 0; /* census failure 4: an image button has no edge of its own (ADR 0091) */`.
5. Directly after the `.bible .cands button.thumb { width: 100%; cursor: zoom-in; }` rule, add:

```css
/* "view large" is a stage button, not an image (bible audit P5): button.thumb's line-height 0 collapsed its text and
   left it --ink on the stage, 1.04:1 (census failure 5, ADR 0091) */
.bible .cands button.thumb.view-large {
  width: auto;
  min-height: 40px;
  padding: 0.5em 0.9em;
  line-height: 1.2;
  color: var(--fleet-ink);
  background: var(--fleet-stage-2);
  border: 1px solid var(--fleet-dim);
  border-radius: var(--radius);
  cursor: pointer;
}
```

6. Replace `.moved { font-size: 0.82rem; font-weight: 600; color: var(--accent); }` with
   `.moved { font-size: var(--step--2); font-weight: 600; color: var(--fleet-ink); } /* census failure 6: accent was 3.08:1 */`.
7. In `#toast.error { ... }`, change `color: #fff;` to
   `color: var(--on-conflict); /* census failure 7: #fff was 3.03:1 on the dark --conflict */`.

- [ ] **Step 4: Run the file to verify it passes**

Run: `cd review && uv run --locked pytest tests/test_frame.py -q -p no:cacheprovider`
Expected: all pass.

- [ ] **Step 5: Mutation checks**

Run each of these. Expected: `CAUGHT` each time.
- `uv run --no-project scripts/mutate.py review/src/fleet_review/static/review.css "color: var(--on-conflict);" "color: #fff;" --pkg review -- tests/test_frame.py -q`
- `uv run --no-project scripts/mutate.py review/src/fleet_review/static/review.css "border-right: 1px solid var(--field-edge);" "border-right: 1px solid var(--rule-soft);" --pkg review -- tests/test_frame.py -q`

- [ ] **Step 6: Run the bible page's browser check** (it changes look on that page; nothing else runs meanwhile)

Run: `node review/tools/bible-check.mjs`
Expected: last line `ALL PASS (N)`.

- [ ] **Step 7: Commit**

```bash
git add review/src/fleet_review/static/review.css review/tests/test_frame.py
git commit -m "$(cat <<'EOF'
fix(review): the seven contrast failures, globally: stage and tile edges, dividers, view large, moved, error toast (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 3: Canonical shared rules, forced states, and the kinds no page uses yet

Ruling on a spec gap: the spec says of the foundation "no page changes look", and it also says the canonical set
lives in `review.css`'s tokens and rules and that the inventory measures them. Both can hold only if the **shared**
base rules carry the canonical values. Those are the rules every page inherits: control height, focus, select,
segment text, the small-text token, "Not saved", natives and hover. So this task sets them, and each page moves a few
pixels at most. Page-specific overrides that still differ stay listed in `styleguide.DRIFT` until their page
migrates.

**Files:**
- Create: `review/tests/test_canon.py`
- Modify: `review/src/fleet_review/static/review.css`
- Modify: `review/src/fleet_review/pages.py` (the `pill()` docstring, D24)

**Interfaces:**
- Consumes: `cssfacts.css`, `cssfacts.decls` (Task 1).
- Produces (CSS, used by Tasks 5 and 7): forced selectors `:is(:hover, [data-force~=hover])`, `:is(:focus-visible, [data-force~=focus])` and `:is(:active, [data-force~=active])`. New classes: `details.how`, `p.empty`, `.note.plain`, `.lrow` with `.lrow[aria-current=true]`, `.ref-panel`, `.field-error`, `.field-large`, `.stage .row-title`. Also `.toast` (alias of `#toast`, with `.show`, `.error` and `.has-undo`), `.toast .undo`, and the stage segment rules.

- [ ] **Step 1: Write the failing tests** (`review/tests/test_canon.py`)

```python
"""The canonical set in review.css (ADR 0091; spec "The canonical set"): the shared rules every page uses carry the
canonical values, every state of a canonical control can be forced for /styleguide, and the kinds no page uses yet
exist so the inventory can show them."""

import re

import pytest
from cssfacts import css, decls

FIELD = "input:is([type=text], [type=search], [type=number], :not([type]))"
NATIVES = "input:is([type=checkbox], [type=radio], [type=range])"


def test_one_single_line_control_height():
    for sel in ("button", ".btn", "select", FIELD):
        assert decls(sel)["min-height"] == "40px", sel
    assert (
        decls(".btn")["display"] == "inline-flex"
    )  # a link styled as a button centres its text in 40px


FORCED = {  # selector as written in review.css: a property it sets
    "button:is(:hover, [data-force~=hover]):not(:disabled)": "background",
    ".btn:is(:hover, [data-force~=hover])": "background",
    "button:is(:active, [data-force~=active]):not(:disabled)": "transform",
    ":is(:focus-visible, [data-force~=focus])": "outline",
    ".btn.p:is(:hover, [data-force~=hover])": "filter",
    "button.p:is(:hover, [data-force~=hover]):not(:disabled)": "filter",
    ".stage button:is(:hover, [data-force~=hover]):not(:disabled)": "border-color",
    ".linkish:is(:hover, [data-force~=hover]):not(:disabled)": "color",
    "a:is(:hover, [data-force~=hover])": "color",
}
UNFORCED = (
    "button:hover:not(:disabled)",
    ".btn:hover",
    "button:active:not(:disabled)",
    ":focus-visible",
    ".btn.p:hover",
    "button.p:hover:not(:disabled)",
    ".stage button:hover:not(:disabled)",
    ".linkish:hover:not(:disabled)",
    "a:hover",
)


@pytest.mark.parametrize(("selector", "prop"), FORCED.items())
def test_every_canonical_state_can_be_forced(selector, prop):
    assert prop in decls(selector), selector


@pytest.mark.parametrize("selector", UNFORCED)
def test_no_canonical_state_is_written_unforced(selector):
    assert decls(selector) == {}, selector  # a plain :hover would show nothing on /styleguide


def test_focus_is_the_outline_only():  # spec, Fields: the edge and the radius do not change on focus (D18)
    d = decls(":is(:focus-visible, [data-force~=focus])")
    assert d["outline"] == "2px solid var(--accent)" and "border-radius" not in d
    assert decls("textarea:focus") == {}  # was an --accent edge (accent use 12)


def test_secondary_hover_fill_is_rule_soft():  # D7
    assert (
        decls("button:is(:hover, [data-force~=hover]):not(:disabled)")["background"]
        == "var(--rule-soft)"
    )


def test_stage_button_size_and_hover_edge():  # D4
    assert decls(".stage button")["padding"] == "0.5em 0.9em"
    hover = decls(".stage button:is(:hover, [data-force~=hover]):not(:disabled)")
    assert hover["border-color"] == "var(--fleet-head)"


def test_segment_text_is_control_text_and_the_stage_has_its_own():  # D2
    assert decls(".seg button")["font"] == "600 var(--step--1) / 1.2 var(--font-text)"
    assert decls(".stage .seg")["border-color"] == "var(--fleet-dim)"
    pressed = decls(".stage .seg button[aria-pressed=true]")
    assert pressed["background"] == "var(--fleet-head)" and pressed["color"] == "var(--fleet-stage)"


@pytest.mark.parametrize(
    "selector", (".pill", ".phead .why", ".kick", ".sect", ".rail h2", ".reason")
)
def test_small_text_is_step_minus_2(selector):  # D15, D17
    d = decls(selector)
    assert "var(--step--2)" in d.get("font-size", "") + d.get("font", ""), (selector, d)


@pytest.mark.parametrize("selector", (FIELD, "textarea", "select"))
def test_one_field_box(selector):  # F1-F5, D11
    d = decls(selector)
    assert d["border"] == "1px solid var(--field-edge)", selector
    assert d["background"] == "var(--raised)" and d["padding"] == "var(--space-2) var(--space-3)", (
        selector
    )
    assert d["min-height"] == "40px", selector
    assert d["font"].endswith("var(--step--1) / 1.5 var(--font-text)"), selector


def test_select_has_no_top_margin_and_the_large_field_is_step_0():
    assert decls("select")["margin-top"] == "0"
    assert decls(".field-large")["font-size"] == "var(--step-0)"


def test_natives_take_ink_on_paper_and_head_on_the_stage():  # D13
    assert decls(NATIVES)["accent-color"] == "var(--ink)"
    assert decls(".stage " + NATIVES)["accent-color"] == "var(--fleet-head)"
    box = decls("input:is([type=checkbox], [type=radio])")
    assert box["width"] == box["height"] == "1.1rem"
    assert "accent-color" not in decls(".check input")  # was --accent


def test_not_saved_is_words_only():  # D12, rule 8
    assert decls(".dirty")["color"] == "var(--ink-soft)"
    assert decls(".dirty::before") == {}
    assert "@keyframes pulse" not in css()


def test_every_duration_comes_from_the_motion_tokens():  # rule 8: zero under prefers-reduced-motion
    for prop, value in re.findall(
        r"(?<![\w-])(transition|animation)(?:-duration)?\s*:\s*([^;}]+)", css()
    ):
        assert not re.search(r"\d(?:m?s)\b", value), (prop, value)
    assert "infinite" not in css()


NEW_KINDS = {  # selector: one declaration that makes it the canonical kind (spec tables)
    "details.how": ("border-bottom", "1px solid var(--rule-soft)"),
    "p.empty": ("color", "var(--muted)"),
    ".note.plain": ("color", "var(--ink)"),
    ".lrow": ("min-height", "44px"),
    ".lrow[aria-current=true]": ("box-shadow", "inset 3px 0 0 var(--ink)"),
    ".stage .lrow[aria-current=true]": ("box-shadow", "inset 3px 0 0 var(--fleet-head)"),
    ".ref-panel": ("border", "1px solid var(--rule-soft)"),
    ".field-error": ("color", "var(--conflict)"),
    ".stage .row-title": ("color", "var(--fleet-dim)"),
    ".toast": ("position", "fixed"),
    ".toast.error": ("color", "var(--on-conflict)"),
    ".toast.has-undo.show": ("pointer-events", "auto"),
}


@pytest.mark.parametrize(("selector", "decl"), NEW_KINDS.items())
def test_canonical_kinds_no_page_uses_yet_exist(selector, decl):
    assert decls(selector).get(decl[0]) == decl[1], (selector, decls(selector))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run --locked pytest tests/test_canon.py -q -p no:cacheprovider`
Expected: most fail (`KeyError: 'min-height'`, unforced selectors still present, `@keyframes pulse` present).

- [ ] **Step 3: Base buttons, focus, links.** In `review.css`:

Replace the whole `/* ---- buttons ---- */` section, from `button,` to the end of `button:disabled { ... }`, with:

```css
/* ---- buttons (ADR 0091: one control height; every state can be forced with data-force for /styleguide) ---- */
button,
.btn,
select {
  font: 600 var(--step--1) / 1.2 var(--font-text);
  color: var(--ink);
  background: transparent;
  border: 1px solid var(--rule);
  border-radius: var(--radius);
  padding: 0.5em 0.9em;
  min-height: 40px;
  cursor: pointer;
  text-decoration: none;
  display: inline-block;
  transition:
    background var(--dur-fast) var(--ease-out),
    color var(--dur-fast) var(--ease-out),
    transform var(--dur-fast) var(--ease-out);
}
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
button:is(:hover, [data-force~=hover]):not(:disabled),
.btn:is(:hover, [data-force~=hover]) {
  background: var(--rule-soft);
  color: var(--ink);
}
button:is(:active, [data-force~=active]):not(:disabled) {
  transform: translateY(1px);
}
button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
```

Replace `a:hover { color: var(--accent); }` (the multi-line rule under `a { ... }`) with:

```css
a:is(:hover, [data-force~=hover]) {
  color: var(--accent);
}
```

Replace the `:focus-visible { ... }` rule with this. The `border-radius: 2px` goes: it made a focused button's
radius change.

```css
:is(:focus-visible, [data-force~=focus]) {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
```

- [ ] **Step 4: Stage button, primary, link button, segments.**

Replace the two `.stage button` rules with:

```css
/* census failure 1: the edge was --fleet-line, 1.48:1 (ADR 0091) */
.stage button {
  color: var(--fleet-ink);
  border-color: var(--fleet-dim);
  background: var(--fleet-stage-2);
  padding: 0.5em 0.9em;
}
.stage button:is(:hover, [data-force~=hover]):not(:disabled) {
  background: var(--fleet-track);
  color: var(--fleet-head);
  border-color: var(--fleet-head);
}
```

Replace `button.p:hover:not(:disabled), .btn.p:hover { ... }` with
`button.p:is(:hover, [data-force~=hover]):not(:disabled), .btn.p:is(:hover, [data-force~=hover]) { background: var(--accent); color: var(--on-accent); filter: brightness(1.08); }`.

Replace `.linkish:hover:not(:disabled) { background: none; color: var(--accent); }` with
`.linkish:is(:hover, [data-force~=hover]):not(:disabled) { background: none; color: var(--accent); }`.

In `.seg button { ... }`, change `font: 600 0.85rem var(--font-text);` to `font: 600 var(--step--1) / 1.2 var(--font-text);`.
After `.seg button .n { ... }`, add:

```css
.stage .seg { border-color: var(--fleet-dim); }
.stage .seg button { color: var(--fleet-ink); border-right-color: var(--fleet-dim); }
.stage .seg button[aria-pressed=true] { background: var(--fleet-head); color: var(--fleet-stage); }
```

- [ ] **Step 5: Small text.** Make these changes:
- In `.pill { ... }`, change `font-size: 0.8rem;` to `font-size: var(--step--2);`.
- In `.kick { ... }`, change `font-size: 0.8rem;` to `font-size: var(--step--2);`.
- In `.phead .why { ... }`, change `font-size: 0.82rem;` to `font-size: var(--step--2);`.
- In `.rail h2, .sect { ... }`, change `font: 600 0.78rem var(--font-text);` to `font: 600 var(--step--2) var(--font-text);`.
- In `.reason { ... }`, change `font-size: 0.82rem;` to `font-size: var(--step--2);`.

- [ ] **Step 6: Fields and natives.** Replace the `textarea { ... }`, `textarea:focus { ... }` and `select { ... }`
rules (the ones after `.card label`) with:

```css
/* one field box (ADR 0091): focus is the global outline only, the edge stays --field-edge */
input:is([type=text], [type=search], [type=number], :not([type])),
textarea {
  font: var(--step--1) / 1.5 var(--font-text);
  color: var(--ink);
  background: var(--raised);
  border: 1px solid var(--field-edge);
  border-radius: var(--radius);
  padding: var(--space-2) var(--space-3);
  min-height: 40px;
}
textarea {
  width: 100%;
  resize: vertical;
}
select {
  font: 400 var(--step--1) / 1.5 var(--font-text);
  background: var(--raised);
  border: 1px solid var(--field-edge);
  padding: var(--space-2) var(--space-3);
  margin-top: 0;
}
.field-large { font-size: var(--step-0); }
```

Replace `.check input { accent-color: var(--accent); }` with:

```css
input:is([type=checkbox], [type=radio], [type=range]) { accent-color: var(--ink); }
input:is([type=checkbox], [type=radio]) { width: 1.1rem; height: 1.1rem; margin: 0; }
.stage input:is([type=checkbox], [type=radio], [type=range]) { accent-color: var(--fleet-head); }
```

- [ ] **Step 7: "Not saved" and the toast.** Replace `.dirty { ... }`, `.dirty::before { ... }`,
`@keyframes pulse { ... }` and the `@media (prefers-reduced-motion: reduce) { .dirty::before { ... } }` block
that follows them with:

```css
/* "Not saved" in words (ADR 0091, rule 8): no dot, no pulse */
.dirty {
  flex-basis: 100%;
  color: var(--ink-soft);
  font-weight: 600;
}
```

In the `/* ---- toast ---- */` section, turn each selector into a list: `#toast { ... }` becomes
`#toast, .toast { ... }`, `#toast.show { ... }` becomes `#toast.show, .toast.show { ... }`, and
`#toast.error { ... }` becomes `#toast.error, .toast.error { ... }`. Then add:

```css
/* an Undo notice takes the pointer while it shows (ADR 0091); a plain one never blocks the page under it */
.toast.has-undo.show { pointer-events: auto; }
.toast .undo { margin-left: var(--space-3); }
```

- [ ] **Step 8: The kinds no page uses yet.** Append to the end of `review.css`:

```css
/* ---- canonical kinds no page uses yet (ADR 0091): /styleguide shows them; pages adopt them as they migrate ---- */
details.how { margin: 0 0 var(--space-5); border-bottom: 1px solid var(--rule-soft); font-size: var(--step--1);
  color: var(--ink-soft); }
details.how > summary { cursor: pointer; font-weight: 600; color: var(--ink); padding: var(--space-2) 0; }
details.how > :not(summary) { margin: 0 0 var(--space-3); }
p.empty { margin: var(--space-4) 0; padding: 0; color: var(--muted); }
.note.plain { color: var(--ink); }
.lrow { min-height: 44px; padding: var(--space-3) 0; border-bottom: 1px solid var(--rule-soft); }
.lrow[aria-current=true] { box-shadow: inset 3px 0 0 var(--ink); padding-left: var(--space-3); }
.stage .lrow { border-bottom-color: var(--fleet-line); }
.stage .lrow[aria-current=true] { box-shadow: inset 3px 0 0 var(--fleet-head); }
.ref-panel { background: var(--raised); border: 1px solid var(--rule-soft); border-radius: var(--radius);
  padding: var(--space-3) var(--space-4); }
.field-error { color: var(--conflict); font-size: var(--step--1); }
.stage .row-title { font: 600 var(--step--1) var(--font-text); color: var(--fleet-dim); text-transform: none;
  letter-spacing: 0; }
```

- [ ] **Step 9: The `pill()` docstring (D24)** in `review/src/fleet_review/pages.py`:

```python
def pill(kind: str, text: str) -> str:
    """A status pill (ADR 0083, ADR 0091): one to three words the user acts on. todo = still yours to do (--ink-soft),
    ok = done, confirmed, saved or in effect, bad = a problem (red), stale = made against something that changed.
    plain (muted) is drift: a fact belongs in the meta text, and pages drop it as they migrate."""
```

- [ ] **Step 10: Run both CSS test files to verify they pass**

Run: `cd review && uv run --locked pytest tests/test_canon.py tests/test_frame.py -q -p no:cacheprovider`
Expected: all pass. `test_every_rule_that_borders_a_text_field_uses_field_edge` still passes.

- [ ] **Step 11: Mutation check**

Run: `uv run --no-project scripts/mutate.py review/src/fleet_review/static/review.css "a:is(:hover, [data-force~=hover]) {" "a:hover {" --pkg review -- tests/test_canon.py -q`
and `uv run --no-project scripts/mutate.py review/src/fleet_review/static/review.css ".stage .seg { border-color: var(--fleet-dim); }" ".stage .seg { border-color: var(--fleet-line); }" --pkg review -- tests/test_canon.py -q`.
Expected: `CAUGHT` each time.

- [ ] **Step 12: Run the page browser checks once, one after another** (base sizes moved by a few px)

Run: `node review/tools/browser-check.mjs && node review/tools/names-check.mjs && node review/tools/listen-check.mjs`
Expected: each ends `ALL PASS (N)`. If a layout assertion now fails by a few pixels, the 40px min-height is the cause.
Fix the page-specific rule so it keeps the canonical size; do not loosen the check. Note the page rule in Task 5's
`DRIFT` if it can only be fixed by that page's migration.

- [ ] **Step 13: Commit**

```bash
git add review/tests/test_canon.py review/src/fleet_review/static/review.css review/src/fleet_review/pages.py
git commit -m "$(cat <<'EOF'
feat(review): canonical shared rules, forced states and the new canonical kinds in review.css (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 4: The Undo toast (timing, markup, role)

**Files:**
- Create: `review/src/fleet_review/static/toast-plan.js`
- Modify: `review/src/fleet_review/static/review.js` (the `toast()` function)
- Modify: `review/src/fleet_review/pages.py` (`assets()`, `_page()`)
- Test: `review/tools/js-check.mjs`, `review/tests/test_frame.py`

**Interfaces:**
- Consumes: `.toast`, `.toast.has-undo.show`, `.toast .undo` (Task 3).
- Produces: `globalThis.ToastPlan = { step(state, event, now) -> state, hideAt(state) -> number | null, PLAIN_MS, UNDO_MS }`.
  The events are `"plain" | "error" | "undo" | "pointerin" | "pointerout" | "focusin" | "focusout" | "act"`, and the
  state is `{ kind, shownAt, pointer, focus, leftAt, actedAt }`.
  `toast(message, error = false, undo = null)` in review.js; `undo` is a function to call when Undo is pressed.
  Every page loads `toast-plan.js` before `review.js`, and its toast is `<div id=toast class=toast role=status aria-live=polite>`.

- [ ] **Step 1: Write the failing tests.** Append to `review/tools/js-check.mjs`:

```js
// toast-plan.js: the toast's timing (ADR 0091, WCAG 2.2.1)
const TP = load("toast-plan.js").ToastPlan;
test("a plain notice hides after 2.6 s and an error never hides by itself", () => {
  assert.equal(TP.hideAt(TP.step(null, "plain", 1000)), 3600);
  assert.equal(TP.hideAt(TP.step(null, "error", 1000)), null);
});
test("an Undo notice waits for the next action, then 10 s after the pointer and focus left", () => {
  let s = TP.step(null, "undo", 0);
  assert.equal(TP.hideAt(s), null); // no action yet: it stays
  s = TP.step(s, "act", 3000);
  assert.equal(TP.hideAt(s), 10000); // never entered: 10 s after it appeared
  s = TP.step(s, "pointerin", 4000);
  assert.equal(TP.hideAt(s), null); // being read
  s = TP.step(s, "pointerout", 5000);
  assert.equal(TP.hideAt(s), 15000);
});
test("an Undo notice whose action comes late hides at the action", () => {
  assert.equal(TP.hideAt(TP.step(TP.step(null, "undo", 0), "act", 60000)), 60000);
});
test("focus inside keeps an Undo notice even after the pointer leaves", () => {
  let s = TP.step(TP.step(TP.step(null, "undo", 0), "act", 100), "focusin", 200);
  s = TP.step(TP.step(s, "pointerin", 300), "pointerout", 400);
  assert.equal(TP.hideAt(s), null);
  s = TP.step(s, "focusout", 900);
  assert.equal(TP.hideAt(s), 10900);
});
test("a new notice replaces an Undo notice and its timing", () => {
  let s = TP.step(TP.step(null, "undo", 0), "pointerin", 10);
  s = TP.step(s, "plain", 500);
  assert.deepStrictEqual(plain(s), { kind: "plain", shownAt: 500, pointer: false, focus: false, leftAt: 500, actedAt: null });
  assert.equal(TP.hideAt(s), 3100);
});
test("only the first action counts", () => {
  assert.equal(TP.step(TP.step(TP.step(null, "undo", 0), "act", 100), "act", 200).actedAt, 100);
});
test("every static script of the toast parses", () => {
  for (const f of ["toast-plan.js", "review.js"])
    assert.doesNotThrow(() => new vm.Script(readFileSync(join(STATIC, f), "utf8"), { filename: f }), f);
});
```

Append to `review/tests/test_frame.py`:

```python
def test_every_page_has_one_toast_and_loads_its_timing_before_review_js():
    from fleet_review.pages import _page, assets

    html = _page("t", "<p>b</p>")
    assert "<div id=toast class=toast role=status aria-live=polite></div>" in html
    assert html.index("/static/toast-plan.js") < html.index("/static/review.js")
    assert "toast-plan.js" in assets()
```

- [ ] **Step 2: Run them to verify they fail**

Run: `node review/tools/js-check.mjs 2>&1 | tail -n 15` and then
`cd review && uv run --locked pytest tests/test_frame.py -q -p no:cacheprovider -k toast_and_loads`
Expected: js-check reports `ENOENT ... toast-plan.js`, and the pytest test fails. (Check the `fail` count line, not the exit code of `tail`.)

- [ ] **Step 3: Create `review/src/fleet_review/static/toast-plan.js`**

```js
// The toast's timing (ADR 0091; WCAG 2.2.1), pure so review/tools/js-check.mjs can test it; review.js does the DOM.
// A plain notice hides after 2.6 s and an error stays until the next one (as before). A notice with Undo stays until
// the next action or 10 s after the pointer and focus have both left it, whichever is later: a person who is reading
// it, or about to press Undo, never loses it.
"use strict";
(function (root) {
  const PLAIN_MS = 2600, UNDO_MS = 10000;
  // the state after `event` at `now` (ms): { kind, shownAt, pointer, focus, leftAt, actedAt }
  function step(s, event, now) {
    switch (event) {
      case "plain": case "error": case "undo":
        return { kind: event, shownAt: now, pointer: false, focus: false, leftAt: now, actedAt: null };
      case "pointerin": return { ...s, pointer: true };
      case "pointerout": return { ...s, pointer: false, leftAt: s.focus ? s.leftAt : now };
      case "focusin": return { ...s, focus: true };
      case "focusout": return { ...s, focus: false, leftAt: s.pointer ? s.leftAt : now };
      case "act": return s.actedAt === null ? { ...s, actedAt: now } : s;
      default: return s;
    }
  }
  // when to hide (ms), or null: not by itself (an error, or an Undo notice not yet due)
  function hideAt(s) {
    if (!s || s.kind === "error") return null;
    if (s.kind === "plain") return s.shownAt + PLAIN_MS;
    if (s.pointer || s.focus || s.actedAt === null) return null;
    return Math.max(s.actedAt, s.leftAt + UNDO_MS);
  }
  root.ToastPlan = { step, hideAt, PLAIN_MS, UNDO_MS };
})(globalThis);
```

- [ ] **Step 4: Replace `toast()` in `review/src/fleet_review/static/review.js`**

Replace the comment line `// A short notice at the bottom of the page; errors stay until the next one.`, the line
`let toastTimer;` and the whole `function toast(...) { ... }` with:

```js
// A short notice at the bottom of the page (ADR 0091). toast(message) hides after a moment; toast(message, true) is
// an error (role=alert) and stays until the next notice; toast(message, false, undo) carries an Undo button and stays
// until the next action or 10 s after the pointer and focus leave it, whichever is later (toast-plan.js).
let toastTimer, toastState = null;
function toastHide() {
  const el = document.getElementById("toast");
  el.classList.remove("show", "has-undo");
  el.querySelector(".undo")?.remove(); // a hidden Undo must not stay in the tab order
  toastState = null;
}
function toastSchedule() {
  clearTimeout(toastTimer);
  const at = ToastPlan.hideAt(toastState);
  if (at !== null) toastTimer = setTimeout(toastHide, Math.max(0, at - Date.now()));
}
function toastEvent(event) {
  if (!toastState) return;
  toastState = ToastPlan.step(toastState, event, Date.now());
  toastSchedule();
}
function toast(message, error = false, undo = null) {
  const el = document.getElementById("toast");
  el.textContent = message; // drops an earlier notice's Undo button with its text
  el.setAttribute("role", error ? "alert" : "status");
  el.classList.toggle("error", error);
  el.classList.toggle("has-undo", !!undo);
  if (undo) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "linkish undo";
    b.textContent = "Undo";
    b.addEventListener("click", () => { clearTimeout(toastTimer); toastHide(); undo(); });
    el.append(" ", b);
  }
  el.classList.add("show");
  toastState = ToastPlan.step(null, error ? "error" : undo ? "undo" : "plain", Date.now());
  toastSchedule();
}
(() => {
  const el = document.getElementById("toast");
  if (!el) return;
  el.addEventListener("pointerenter", () => toastEvent("pointerin"));
  el.addEventListener("pointerleave", () => toastEvent("pointerout"));
  el.addEventListener("focusin", () => toastEvent("focusin"));
  el.addEventListener("focusout", e => { if (!el.contains(e.relatedTarget)) toastEvent("focusout"); });
  // the next action: a click or a key anywhere but the toast itself
  for (const type of ["click", "keydown"])
    document.addEventListener(type, e => { if (!el.contains(e.target)) toastEvent("act"); }, true);
})();
```

- [ ] **Step 5: Load it on every page** (`review/src/fleet_review/pages.py`)

In `assets()`, change `names += ["run-plan.js", "run-panel.js"]` to
`names += ["run-plan.js", "run-panel.js", "toast-plan.js"]`. In `_page()`, replace:

```python
        f"<main>{body}</main><div id=toast role=status aria-live=polite></div>"
        f"<script src='{asset_url('review.js')}'></script>{extra}</body></html>"
```

with:

```python
        f"<main>{body}</main><div id=toast class=toast role=status aria-live=polite></div>"
        f"<script src='{asset_url('toast-plan.js')}'></script>"
        f"<script src='{asset_url('review.js')}'></script>{extra}</body></html>"
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `node review/tools/js-check.mjs > /tmp/js.txt 2>&1; echo "exit $?"; grep -E "^# (pass|fail)" /tmp/js.txt`
and `cd review && uv run --locked pytest tests/test_frame.py tests/test_js.py -q -p no:cacheprovider`
Expected: `exit 0`, `# fail 0`; pytest all pass.

- [ ] **Step 7: The existing toast behaviour still holds in a browser**

Run: `node review/tools/browser-check.mjs && node review/tools/names-check.mjs`
Expected: both `ALL PASS`. Their error-toast and saved-toast checks exercise the plain and error paths.

- [ ] **Step 8: Commit**

```bash
git add review/src/fleet_review/static/toast-plan.js review/src/fleet_review/static/review.js review/src/fleet_review/pages.py review/tools/js-check.mjs review/tests/test_frame.py
git commit -m "$(cat <<'EOF'
feat(review): toast with Undo that stays until the next action or 10 s after leaving it (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 5: The `/styleguide` inventory (demo only) with its drift section

**Files:**
- Create: `review/src/fleet_review/styleguide.py`
- Create: `review/src/fleet_review/static/styleguide.js`
- Modify: `review/src/fleet_review/app.py` (`create_app` signature, the route)
- Modify: `review/src/fleet_review/cli.py` (the `create_app(...)` call near the end of `main`)
- Modify: `review/src/fleet_review/pages.py` (`assets()`)
- Modify: `review/src/fleet_review/static/review.css` (the sample grid section)
- Test: `review/tests/test_styleguide.py`, `review/tools/js-check.mjs`

**Interfaces:**
- Consumes: `pages.frame`, `pages._page`, `pages.pill`, `pages.rail_section`, `pages.count`; the Task 3 classes.
- Produces: `create_app(..., styleguide: bool = False)`. In `fleet_review.styleguide`: `page() -> str`,
  `SECTIONS: tuple[str, ...]`, `RULES: tuple[str, ...]` (`"size", "colour", "primary", "disabled", "preselect",
  "motion", "contrast"`), `@dataclass(frozen=True) Drift(id, page, line, selectors: tuple[str, ...], rules:
  tuple[str, ...], today: str, canonical: str)`, and `DRIFT: tuple[Drift, ...]`.
  Markup contract for Task 7: every sample is inside `[data-sg-sample]`, and the measured element carries
  `data-sg-measure`. The light column's rest samples sit inside `[data-canon]`. Decision groups carry
  `data-decision`. The columns are `.sg-theme.light` and `.sg-theme.dark`. The drift list is JSON in
  `<script type=application/json id=sg-drift>`, shaped `[{"id", "selectors": [...], "rules": [...]}]`.
  `globalThis.Styleguide = { TOKENS, tokenNames(colour, resolved) -> string[], format(m) -> string }`.

- [ ] **Step 1: Write the failing tests** (`review/tests/test_styleguide.py`)

```python
"""/styleguide (ADR 0091): demo only, behind the token, every canonical kind in both themes, and the drift data."""

import json
import re

from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import styleguide
from fleet_review.app import create_app
from fleet_review.media import Media


def _app(data, store, **kw):
    return create_app(
        data, TOKEN, PORT, store=store, media=Media(data, run=lambda argv: None), **kw
    )


def _client(data, store, **kw):
    c = TestClient(_app(data, store, **kw), base_url=BASE, raise_server_exceptions=False)
    assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
    return c


def test_styleguide_is_not_served_by_default(data, store):
    assert _client(data, store).get("/styleguide").status_code == 404


def test_styleguide_is_served_when_asked_and_only_with_the_token(data, store):
    assert _client(data, store, styleguide=True).get("/styleguide").status_code == 200
    assert (
        TestClient(_app(data, store, styleguide=True), base_url=BASE).get("/styleguide").status_code
        == 403
    )


def test_only_the_demo_asks_for_the_styleguide(tmp_path, data, monkeypatch):
    import uvicorn
    from fleet_review import app as app_module
    from fleet_review import cli

    seen: dict = {}
    monkeypatch.setattr(
        cli, "build_demo", lambda d: (d / "table").mkdir(parents=True, exist_ok=True)
    )
    monkeypatch.setattr(
        Media, "build_proxies_in_background", lambda self, jobs, on_error=None: None
    )
    monkeypatch.setattr(app_module, "create_app", lambda *a, **kw: seen.update(kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    assert cli.main(["demo", "--data", str(tmp_path / "demo"), "--no-browser"]) == 0
    assert seen["styleguide"] is True
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert seen["styleguide"] is False


def test_the_inventory_shows_every_canonical_kind_in_both_themes():
    html = styleguide.page()
    for title in styleguide.SECTIONS:
        assert f">{title}</h2>" in html, title
    for mark in (
        "btn p",
        "class=btn ",
        "class=seg ",
        "class=linkish",
        "class=thumb",
        "pill todo",
        "pill ok",
        "pill bad",
        "pill stale",
        "field-large",
        "class=lrow",
        "aria-current=true",
        "card-rule needs",
        "ref-panel",
        "class=stage",
        "note conflict",
        "note stale",
        "note plain",
        "p class=empty",
        "details class=how",
        "class=sect",
        "row-title",
        "toast show has-undo",
        "toast show error",
        "class=dirty",
        "field-error",
        "class=moved",
        "type=checkbox",
        "type=radio",
        "type=range",
    ):
        assert mark in html, mark
    assert (
        html.count("class='sg-theme light'")
        == html.count("class='sg-theme dark'")
        == len(styleguide.SECTIONS)
    )


def test_forced_states_and_canonical_samples_are_marked():
    html = styleguide.page()
    for s in ("hover", "focus", "active"):
        assert f"data-force={s}" in html, s
    assert "data-canon" in html and "data-sg-measure" in html


def test_every_disabled_sample_names_a_visible_reason():  # rule 3
    html = styleguide.page()
    found = re.findall(r"<(?:button|input|select|textarea)\b[^>]*\sdisabled\b[^>]*>", html)
    assert found
    for tag in found:
        rid = re.search(r"aria-describedby=([\w-]+)", tag)
        assert rid and f"id={rid.group(1)}>" in html, tag


def test_no_decision_sample_is_pre_selected():  # rule 4
    groups = re.findall(r"<div class=seg [^>]*data-decision[^>]*>(.*?)</div>", styleguide.page())
    assert groups and all("aria-pressed=true" not in g for g in groups)


def test_ids_are_unique_on_the_page():
    ids = re.findall(r"\bid=([\w-]+)", styleguide.page())
    assert len(ids) == len(set(ids))


def _drift_data(html: str):
    return json.loads(
        re.search(r"<script type=application/json id=sg-drift>(.*?)</script>", html, re.S).group(1)
    )


def test_the_drift_section_shows_each_open_case_and_carries_it_as_data(monkeypatch):
    d = styleguide.Drift(
        "D99",
        "queue",
        "an invented case",
        (".x-today",),
        ("size",),
        "<span class=x-today>a</span>",
        "<span>b</span>",
    )
    monkeypatch.setattr(styleguide, "DRIFT", (d,))
    html = styleguide.page()
    assert (
        ">D99 <span>queue · an invented case</span></p>" in html
        and "<span class=x-today>a</span>" in html
    )
    assert _drift_data(html) == [{"id": "D99", "selectors": [".x-today"], "rules": ["size"]}]


def test_no_drift_left_says_so(monkeypatch):
    monkeypatch.setattr(styleguide, "DRIFT", ())
    html = styleguide.page()
    assert "<p class=empty>No drift left.</p>" in html and _drift_data(html) == []


def test_drift_cases_are_unique_known_and_checked_ones_name_selectors():
    ids = [d.id for d in styleguide.DRIFT]
    assert len(ids) == len(set(ids))
    for d in styleguide.DRIFT:
        assert set(d.rules) <= set(styleguide.RULES), d.id
        assert d.selectors or not d.rules, d.id
        assert " disabled" not in d.today, (
            d.id
        )  # a drift sample never shows a disabled control without its reason
```

Append to `review/tools/js-check.mjs`:

```js
// styleguide.js: the inventory's measured line and token names (ADR 0091)
const SG = load("styleguide.js").Styleguide;
test("the inventory names every token a colour resolves to, and none for transparent", () => {
  const resolved = { ink: "rgb(20, 20, 20)", rule: "rgb(20, 20, 20)", paper: "rgb(243, 239, 230)" };
  assert.deepStrictEqual(plain(SG.tokenNames("rgb(20, 20, 20)", resolved)), ["ink", "rule"]);
  assert.deepStrictEqual(plain(SG.tokenNames("rgba(0, 0, 0, 0)", resolved)), []);
});
test("the inventory's measured line", () => {
  assert.equal(SG.format({ height: 40, padTop: "7.65px", padRight: "13.77px", padBottom: "7.65px",
                           padLeft: "13.77px", radius: "8px", fontSize: "15.3px" }),
               "40 high · pad 7.7/13.8 · radius 8 · 15.3px");
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd review && uv run --locked pytest tests/test_styleguide.py -q -p no:cacheprovider`
Expected: a collection error, `ImportError: cannot import name 'styleguide'`.

- [ ] **Step 3: Create `review/src/fleet_review/styleguide.py`**

```python
"""The /styleguide inventory (ADR 0091; spec docs/superpowers/specs/2026-12-07-design-system-design.md): every
canonical component in every state it has, light and dark side by side, built with the pages' own helpers and
review.css, and the open drift cases (DRIFT) beside their canonical replacement. Registered only by
`fleet-review demo` (create_app's `styleguide` flag). Every sample text is invented.

Markup contract with review/tools/design-check.mjs: samples sit in [data-sg-sample]; the element measured carries
data-sg-measure; the light column's rest samples sit in [data-canon] (the canonical size of their kind); decision
groups carry data-decision; DRIFT is JSON in script#sg-drift."""

import json
from dataclasses import dataclass
from html import escape as esc
from itertools import count

from . import pages

RULES = ("size", "colour", "primary", "disabled", "preselect", "motion", "contrast")
SECTIONS = (
    "Buttons",
    "Pills",
    "Fields",
    "Rows, cards and callouts",
    "Headings and labels",
    "Toast and inline status",
)
FORCED = ("hover", "focus", "active")
REASON = "Start must be before end."  # a blocker, never what the button would do (rules 2 and 3)


@dataclass(frozen=True)
class Drift:
    """One open drift case. `selectors` are today's, the check's allowlist; `rules` are the check rules it excuses
    (empty: shown here, not checked); `today` and `canonical` are the markup shown side by side (invented text)."""

    id: str
    page: str
    line: str
    selectors: tuple[str, ...]
    rules: tuple[str, ...]
    today: str
    canonical: str


class _Ids:
    """Ids unique on the page: every sample is drawn once per theme."""

    def __init__(self, theme: str):
        self._n = count(1)
        self._theme = theme

    def __call__(self) -> str:
        return f"sg-{self._theme}-{next(self._n)}"


def _cell(state: str, html: str, canon: bool = False) -> str:
    mark = " data-canon" if canon else ""
    return (
        f"<figure class=sg-cell><div class=sg-sample data-sg-sample{mark}>{html}</div>"
        f"<figcaption>{esc(state)}</figcaption><dl class=sg-measure></dl></figure>"
    )


def _row(title: str, selector: str, cells: list[str]) -> str:
    return (
        f"<div class=sg-row><p class=sect>{esc(title)} <span>{esc(selector)}</span></p>"
        f"<div class=sg-cells>{''.join(cells)}</div></div>"
    )


def _states(make, ids: _Ids, light: bool, *, disabled: bool = True) -> list[str]:
    """Rest (canonical in the light column), each forced state, and disabled with its reason beside it (rule 3).
    `make(attrs)` returns the sample with `attrs` on the element that is measured."""
    cells = [_cell("rest", make(" data-sg-measure"), canon=light)]
    cells += [_cell(s, make(f" data-sg-measure data-force={s}")) for s in FORCED]
    if disabled:
        rid = ids()
        cells.append(
            _cell(
                "disabled",
                make(f" data-sg-measure disabled aria-describedby={rid}")
                + f"<span class=why id={rid}>{esc(REASON)}</span>",
            )
        )
    return cells


def _buttons(ids: _Ids, light: bool) -> str:
    decision = lambda a: (  # a decision starts empty (rule 4)
        "<div class=seg role=group aria-label=Kind data-decision>"
        f"<button type=button aria-pressed=false{a}>Name</button>"
        "<button type=button aria-pressed=false>Label</button></div>"
    )
    return "".join(
        [
            _row(
                "Primary",
                ".btn.p",
                _states(
                    lambda a: f"<button type=button class='btn p'{a}>Confirm</button>", ids, light
                ),
            ),
            _row(
                "Secondary",
                ".btn",
                _states(
                    lambda a: f"<button type=button class=btn {a}>Merge into&hellip;</button>",
                    ids,
                    light,
                ),
            ),
            _row(
                "Stage button",
                ".stage button",
                _states(
                    lambda a: (
                        f"<div class=stage><button type=button{a}>Next shot &rarr;</button></div>"
                    ),
                    ids,
                    light,
                ),
            ),
            _row(
                "Link button",
                ".linkish",
                _states(
                    lambda a: (
                        f"<button type=button class=linkish{a}>&larr; Back to the queue</button>"
                    ),
                    ids,
                    light,
                )
                + [
                    _cell(
                        "pressed",
                        "<button type=button class=linkish aria-pressed=true data-sg-measure>Names</button>",
                    )
                ],
            ),
            _row(
                "Segmented choice",
                ".seg",
                _states(decision, ids, light)
                + [
                    _cell(
                        "pressed (a view filter)",
                        "<div class=seg role=group aria-label=Show>"
                        "<button type=button aria-pressed=true data-sg-measure>All</button>"
                        "<button type=button aria-pressed=false>Names</button></div>",
                    ),
                    _cell(
                        "on the stage",
                        "<div class=stage><div class=seg role=group aria-label=Show>"
                        "<button type=button aria-pressed=true data-sg-measure>Shots</button>"
                        "<button type=button aria-pressed=false>Lines</button></div></div>",
                    ),
                ],
            ),
            _row(
                "Image button",
                "button.thumb",
                _states(
                    lambda a: (
                        "<div class=bible><div class=frames><button type=button class=thumb "
                        f"aria-label='Show the frame large'{a}><span class='thumb none'>no frame</span></button></div></div>"
                    ),
                    ids,
                    light,
                    disabled=False,
                ),
            ),
        ]
    )


def _pills(ids: _Ids, light: bool) -> str:
    samples = (("todo", "to review"), ("ok", "saved"), ("bad", "conflict"), ("stale", "stale"))
    cells = [
        _cell(
            kind,
            pages.pill(kind, text).replace("<span ", "<span data-sg-measure ", 1),
            canon=light and i == 0,
        )
        for i, (kind, text) in enumerate(samples)
    ]
    return _row("Pill", ".pill", cells)


def _fields(ids: _Ids, light: bool) -> str:
    eid = ids()
    error = _cell(
        "error",
        "<label>Start<input type=text value='2:14' aria-invalid=true "
        f"aria-describedby={eid} data-sg-measure></label>"
        f"<span class=field-error id={eid}>The start must be before the end.</span>",
    )
    radio = ids()
    natives = [
        _cell("checkbox", "<label class=check><input type=checkbox data-sg-measure> Keep</label>"),
        _cell(
            "radio",
            f"<label class=check><input type=radio name={radio} data-sg-measure> Shot</label>",
        ),
        _cell("range", "<input type=range aria-label=Zoom data-sg-measure>"),
        _cell(
            "on the stage",
            "<div class=stage><label class=check><input type=checkbox data-sg-measure> Mute</label></div>",
        ),
    ]
    return "".join(
        [
            _row(
                "Text input",
                "input",
                _states(
                    lambda a: f"<label>Name in the script<input type=text value='Wren'{a}></label>",
                    ids,
                    light,
                )
                + [error],
            ),
            _row(
                "Text area",
                "textarea",
                _states(
                    lambda a: (
                        f"<label>Full<textarea rows=2{a}>Wren of the ferry</textarea></label>"
                    ),
                    ids,
                    light,
                ),
            ),
            _row(
                "Select",
                "select",
                _states(
                    lambda a: (
                        f"<label>Who is this<select{a}><option value=''>(none)</option><option>Wren</option></select></label>"
                    ),
                    ids,
                    light,
                ),
            ),
            _row(
                "Large field",
                ".field-large",
                _states(
                    lambda a: (
                        f"<label>Name<input type=text class=field-large value='Wren'{a}></label>"
                    ),
                    ids,
                    light,
                ),
            ),
            _row("Checkbox, radio, range", "accent-color", natives),
        ]
    )


def _rows(ids: _Ids, light: bool) -> str:
    rows = (
        "<div class=lrow>Ch. 1, scene 3 " + pages.pill("todo", "to review") + "</div>"
        "<div class=lrow aria-current=true>Ch. 1, scene 4</div>"
    )
    return "".join(
        [
            _row(
                "List row, current row",
                ".lrow",
                [_cell("paper", rows), _cell("on the stage", f"<div class=stage>{rows}</div>")],
            ),
            _row(
                "Work card",
                ".card-rule",
                [
                    _cell(
                        "holds the next action",
                        "<article class='card-rule needs'><h3>Wren</h3><p class=dim>Ferry, chapter 1</p></article>",
                    ),
                    _cell(
                        "other",
                        "<article class=card-rule><h3>Pell</h3><p class=dim>Market, chapter 1</p></article>",
                    ),
                ],
            ),
            _row(
                "Reference panel",
                ".ref-panel",
                [
                    _cell(
                        "rest",
                        "<div class=ref-panel><h3>Characters in the script</h3>"
                        "<p class=dim>Wren, Pell, the Ferryman</p></div>",
                    )
                ],
            ),
            _row(
                "Stage panel",
                ".stage",
                [
                    _cell(
                        "rest",
                        "<div class=stage><p class=row-title>Shots</p><p>Shot 4, 2:14</p></div>",
                    )
                ],
            ),
            _row(
                "Note",
                ".note",
                [
                    _cell(
                        "conflict",
                        "<p class='note conflict'><b>Conflict</b>two scenes claim 2:14.</p>",
                    ),
                    _cell(
                        "stale",
                        "<p class='note stale'><b>Stale</b>made before the borders moved.</p>",
                    ),
                    _cell("plain ask", "<p class='note plain'><b>Ask</b>who speaks first?</p>"),
                ],
            ),
            _row(
                "Empty state",
                "p.empty",
                [
                    _cell(
                        "rest",
                        "<p class=empty>Nothing to review. Run pass 1 on the next chapter.</p>",
                    )
                ],
            ),
            _row(
                "How this page works",
                "details.how",
                [
                    _cell(
                        "closed",
                        "<details class=how><summary>How this page works</summary>"
                        "<p>Invented help text.</p></details>",
                    )
                ],
            ),
        ]
    )


def _headings(ids: _Ids, light: bool) -> str:
    return "".join(
        [
            _row("Section heading", "h2", [_cell("rest", "<h2>Frames</h2>")]),
            _row("Small heading", "h3", [_cell("rest", "<h3>Wren</h3>")]),
            _row(
                "Caps label",
                ".sect",
                [_cell("rest", "<p class=sect>Frames <span>2 to pick</span></p>")],
            ),
            _row(
                "Stage row title",
                ".stage .row-title",
                [_cell("rest", "<div class=stage><p class=row-title>Alignment</p></div>")],
            ),
        ]
    )


def _toasts(ids: _Ids, light: bool) -> str:
    return "".join(
        [
            _row(
                "Toast",
                ".toast",
                [
                    _cell(
                        "plain",
                        "<div class='toast show' data-sg-measure>Saved · start frame 2304</div>",
                    ),
                    _cell(
                        "with Undo",
                        "<div class='toast show has-undo' data-sg-measure>Confirmed d1-s003 "
                        "<button type=button class='linkish undo'>Undo</button></div>",
                    ),
                    _cell(
                        "error",
                        "<div class='toast show error' data-sg-measure>The start must be before the end.</div>",
                    ),
                ],
            ),
            _row(
                "Inline status",
                ".dirty, .field-error, .moved",
                [
                    _cell("not saved", "<span class=dirty data-sg-measure>Not saved</span>"),
                    _cell(
                        "validation",
                        "<span class=field-error data-sg-measure>The start must be before the end.</span>",
                    ),
                    _cell(
                        "moved",
                        "<div class=stage><span class=moved data-sg-measure>moved +12 frames</span></div>",
                    ),
                ],
            ),
        ]
    )


BUILDERS = (_buttons, _pills, _fields, _rows, _headings, _toasts)

DRIFT: tuple[Drift, ...] = (
    Drift(
        "D1",
        "all",
        "controls 33 to 58px high; canonical is 40",
        (
            ".cand .play",
            ".bible .cands .row button",
            "#lightbox button",
            ".filters input[type=search]",
            ".nrow .fields input.box",
            ".nrow .fields textarea.forms",
            ".ncard .field",
            ".nrow .open-row",
        ),
        ("size",),
        "<div class=cand><button type=button class=play>Play</button></div>",
        "<div class=stage><button type=button>Play</button></div>",
    ),
    Drift(
        "D3",
        "bible",
        "Save fades to .6 when saved; canonical is .45 with a reason",
        (),
        (),
        "<div class=bible><button type=button class=save>Saved</button></div>",
        "<button type=button class=btn>Save</button>",
    ),
    Drift(
        "D4",
        "bible",
        "stage-like buttons outside .stage, edged in --fleet-ink",
        ("#lightbox button", ".bible .cands .row button"),
        ("size", "contrast"),
        "<div class=bible><div class=cands><div class=row><button type=button>Not this one</button></div></div></div>",
        "<div class=stage><button type=button>Not this one</button></div>",
    ),
    Drift(
        "D5",
        "names, chapter, bible",
        "five selected styles; canonical is the pressed segment",
        (".ncard button.ans.p", ".strip .ring", ".bible .cands .place-marker"),
        ("primary", "colour"),
        "<div class=ncard><button type=button class='ans p'>Name</button></div>",
        "<div class=seg role=group aria-label=Kind><button type=button aria-pressed=true>Name</button>"
        "<button type=button aria-pressed=false>Label</button></div>",
    ),
    Drift(
        "D6",
        "names",
        "a pill-shaped button",
        (".cand .play",),
        ("size",),
        "<div class=cand><button type=button class=play>Play</button></div>",
        "<div class=stage><button type=button>Play</button></div>",
    ),
    Drift(
        "D8",
        "pass 2",
        "a badge inside a small heading",
        ("h3 .badge",),
        (),
        "<h3>box:demo_002:3 <span class=badge>sampled</span></h3>",
        "<h3>box:demo_002:3</h3><p class=dim>sampled</p>",
    ),
    Drift(
        "D9",
        "queue",
        "pills that hold whole sentences",
        (),
        (),
        "<span class='pill plain'>the start moved after pass 1 ran on this scene</span>",
        "<span class='pill stale'>stale</span> the start moved after pass 1 ran",
    ),
    Drift(
        "D10",
        "history",
        "kinds as coloured chips; revert in --stale",
        (".kind.revert",),
        ("colour",),
        "<table class=history><tr><td><span class='kind revert'>revert</span></td></tr></table>",
        "<p>Revert</p>",
    ),
    Drift(
        "D12",
        "bible",
        "unsaved marked in --accent",
        (".bible input.filled", ".bible textarea.filled", ".bible .flag"),
        ("colour",),
        "<div class=bible><p class=flag>edited</p></div>",
        "<span class=dirty>Not saved</span>",
    ),
    Drift(
        "D15",
        "names",
        "a caps label at its own size",
        (".nhead",),
        (),
        "<div class=nhead><span>Name</span></div>",
        "<p class=sect>Name</p>",
    ),
    Drift(
        "D16",
        "chapter",
        "uppercase labels on the stage",
        (".stage.plot .sect",),
        (),
        "<div class='stage plot'><p class=sect>Alignment</p></div>",
        "<div class=stage><p class=row-title>Alignment</p></div>",
    ),
    Drift(
        "D17",
        "all",
        "body text at 0.78 to 0.92rem",
        (".nrow .more", ".nrow .hint", ".cand .frow"),
        (),
        "<div class=nrow><p class=hint>Invented hint.</p></div>",
        "<p class=why>Invented hint.</p>",
    ),
    Drift(
        "D18",
        "names",
        "an ink edge on focus",
        (".nrow .fields input.box:focus", ".ncard .field:focus"),
        (),
        "<div class=ncard><input class=field value='Wren' aria-label=Name></div>",
        "<input type=text value='Wren' aria-label=Name>",
    ),
    Drift(
        "D19",
        "listen, history",
        "current rows marked with an --accent bar",
        (".entry-row.open", ".history tr.live td:first-child"),
        ("colour",),
        "<div class='entry-row open'>Line 4</div>",
        "<div class=lrow aria-current=true>Line 4</div>",
    ),
    Drift(
        "D20",
        "names, listen, history",
        "back links worded three ways",
        (".linkish.back",),
        (),
        "<button type=button class='linkish back'>&larr; Back</button>",
        "<button type=button class=linkish>&larr; Back to the queue</button>",
    ),
    Drift(
        "D22",
        "bible",
        "buttons with no gap between them",
        (".bible .card-actions",),
        (),
        "<div class=bible><span class=card-actions><button type=button>Split</button> <button type=button>Merge</button></span></div>",
        "<div class=actions><button type=button class=btn>Split</button><button type=button class=btn>Merge</button></div>",
    ),
    Drift(
        "D23",
        "all",
        "three empty states",
        (".todo-none", ".cand .nofr"),
        (),
        "<p class=todo-none>Nothing left to do.</p>",
        "<p class=empty>Nothing left to do.</p>",
    ),
    Drift(
        "T1",
        "pass 2, bible, names",
        "facts as chips: the plain pill and .badge",
        (".pill.plain", ".badge"),
        (),
        "<span class='pill plain'>sampled</span>",
        "<span class=dim>sampled</span>",
    ),
    Drift(
        "R2",
        "borders, pass 2",
        "a header line that says what the button will do (rule 2)",
        (),
        (),
        "<span class=why>Looks right keeps the machine's borders.</span>",
        "<p class=dim>No line; the toast says what happened, with Undo.</p>",
    ),
)


def _drift_section() -> str:
    data = json.dumps(
        [{"id": d.id, "selectors": list(d.selectors), "rules": list(d.rules)} for d in DRIFT]
    )
    if DRIFT:
        body = "".join(
            f"<div class=sg-row><p class=sect>{esc(d.id)} <span>{esc(d.page)} · {esc(d.line)}</span></p>"
            f"<div class=sg-cells>{_cell('today', d.today)}{_cell('canonical', d.canonical)}</div></div>"
            for d in DRIFT
        )
    else:
        body = "<p class=empty>No drift left.</p>"
    script = data.replace("</", "<\\/")
    return f"<h2 id=sg-drift-cases>Drift</h2>{body}<script type=application/json id=sg-drift>{script}</script>"


def page() -> str:
    light, dark = _Ids("light"), _Ids("dark")
    sections = "".join(
        f"<h2 id=sg-{i}>{esc(title)}</h2><div class=sg-themes>"
        f"<div class='sg-theme light'>{build(light, True)}</div>"
        f"<div class='sg-theme dark'>{build(dark, False)}</div></div>"
        for i, (title, build) in enumerate(zip(SECTIONS, BUILDERS, strict=True))
    )
    toc = "".join(f"<li><a href='#sg-{i}'>{esc(t)}</a></li>" for i, t in enumerate(SECTIONS))
    width = (
        "<div class=seg role=group aria-label='Sample width' id=sg-width>"
        "<button type=button aria-pressed=true data-w=''>Full</button>"
        "<button type=button aria-pressed=false data-w=900>900</button>"
        "<button type=button aria-pressed=false data-w=390>390</button></div>"
    )
    rail = pages.rail_section(
        "Sections", f"<ul class=rail-links>{toc}<li><a href='#sg-drift-cases'>Drift</a></li></ul>"
    ) + pages.rail_section("Sample width", width)
    status = ("todo", pages.count(len(DRIFT), "drift case")) if DRIFT else ("ok", "no drift")
    body = pages.frame(
        kicker="Design system",
        title="Components",
        status=status,
        summary="Every canonical component in every state, light and dark side by side.",
        work=f"<div class=sg>{sections}{_drift_section()}</div>",
        rail=rail,
    )
    return pages._page("Components", body, crumb="styleguide", scripts=("styleguide.js",))
```

Note: the Secondary sample is `class=btn {a}` with a space, so the tests can find `"class=btn "`. Writing
`class=btn{a}` would fuse the class with `data-sg-measure`.

- [ ] **Step 4: Create `review/src/fleet_review/static/styleguide.js`**

```js
// /styleguide (ADR 0091): prints each sample's measured size and the tokens its colours resolve to, and sets the
// sample width (Full / 900 / 390). The pure helpers first (review/tools/js-check.mjs tests them), then the DOM.
"use strict";
(function (root) {
  const TOKENS = ["paper", "raised", "ink", "ink-soft", "muted", "accent", "on-accent", "rule", "rule-soft",
    "field-edge", "conflict", "on-conflict", "event", "stale", "done", "fleet-stage", "fleet-stage-2", "fleet-track",
    "fleet-line", "fleet-ink", "fleet-dim", "fleet-scene", "fleet-cut", "fleet-event", "fleet-head", "fleet-ghost"];
  // a computed colour: the token names that resolve to it in this theme column
  function tokenNames(colour, resolved) {
    if (!colour || colour === "transparent" || colour === "rgba(0, 0, 0, 0)") return [];
    return TOKENS.filter(t => resolved[t] === colour);
  }
  const px = v => `${Math.round(parseFloat(v) * 10) / 10}`;
  // "40 high · pad 7.7/13.8 · radius 8 · 15.3px"
  function format(m) {
    const even = px(m.padTop) === px(m.padBottom) && px(m.padLeft) === px(m.padRight);
    const pad = even ? `${px(m.padTop)}/${px(m.padLeft)}`
                     : `${px(m.padTop)} ${px(m.padRight)} ${px(m.padBottom)} ${px(m.padLeft)}`;
    return `${px(m.height)} high · pad ${pad} · radius ${px(m.radius)} · ${px(m.fontSize)}px`;
  }
  root.Styleguide = { TOKENS, tokenNames, format };
  if (typeof document === "undefined") return;

  const resolve = box => { // each token's computed colour inside this theme column
    const probe = box.appendChild(document.createElement("i")), out = {};
    for (const t of TOKENS) { probe.style.color = `var(--${t})`; out[t] = getComputedStyle(probe).color; }
    probe.remove();
    return out;
  };
  const measure = () => {
    for (const theme of document.querySelectorAll(".sg-theme")) {
      const resolved = resolve(theme);
      for (const cell of theme.querySelectorAll(".sg-cell")) {
        const el = cell.querySelector("[data-sg-measure]"), dl = cell.querySelector(".sg-measure");
        if (!el || !dl) continue;
        const cs = getComputedStyle(el), r = el.getBoundingClientRect();
        const size = format({ height: r.height, padTop: cs.paddingTop, padRight: cs.paddingRight,
                              padBottom: cs.paddingBottom, padLeft: cs.paddingLeft,
                              radius: cs.borderTopLeftRadius, fontSize: cs.fontSize });
        const edge = parseFloat(cs.borderTopWidth) ? cs.borderTopColor : "";
        const tokens = [["text", cs.color], ["fill", cs.backgroundColor], ["edge", edge]]
          .map(([what, c]) => [what, tokenNames(c, resolved)]).filter(([, n]) => n.length)
          .map(([what, n]) => `${what} --${n.join(" / --")}`).join(" · ") || "none";
        dl.replaceChildren();
        for (const [k, v] of [["size", size], ["tokens", tokens]]) {
          const dt = document.createElement("dt"), dd = document.createElement("dd");
          dt.textContent = k;
          dd.textContent = v;
          dl.append(dt, dd);
        }
      }
    }
  };
  const seg = document.getElementById("sg-width");
  seg?.addEventListener("click", e => {
    const b = e.target.closest("button[data-w]");
    if (!b) return;
    for (const x of seg.querySelectorAll("button")) x.setAttribute("aria-pressed", String(x === b));
    document.querySelector(".sg").style.setProperty("--sg-w", b.dataset.w ? `${b.dataset.w}px` : "none");
    measure();
  });
  document.fonts.ready.then(measure);
})(globalThis);
```

- [ ] **Step 5: The sample grid CSS.** Append to the end of `review.css`:

```css
/* ---- /styleguide sample grid (ADR 0091): layout only; every sample uses the rules above ---- */
.sg { --sg-w: none; }
.sg-themes { display: flex; flex-wrap: wrap; gap: var(--space-4); margin-bottom: var(--space-6); }
.sg-theme { flex: 1 1 24rem; max-width: var(--sg-w); min-width: 0; padding: var(--space-4); background: var(--paper);
  color: var(--ink); border: 1px solid var(--rule-soft); border-radius: var(--radius); }
.sg-theme.light { color-scheme: light; }
.sg-theme.dark { color-scheme: dark; }
.sg-row { margin: 0 0 var(--space-5); }
.sg-cells { display: flex; flex-wrap: wrap; gap: var(--space-4); align-items: flex-start; }
.sg-cell { margin: 0; display: grid; gap: var(--space-1); justify-items: start; min-width: 0; }
.sg-cell figcaption, .sg-measure { font-size: var(--step--2); color: var(--muted); }
.sg-measure { margin: 0; display: grid; grid-template-columns: auto 1fr; gap: 0 var(--space-2); }
.sg-measure dd { margin: 0; }
.sg-sample .toast { position: static; transform: none; opacity: 1; }
```

- [ ] **Step 6: Register the route, pass the flag, serve the script**

In `review/src/fleet_review/app.py`, add `from . import styleguide as inventory` to the imports from `.`. Add the
parameter after `runner: Runner | None = None,`, and replace the docstring line:

```python
    runner: Runner | None = None,
    styleguide: bool = False,
) -> FastAPI:
    """`runner` runs jobs from the scene page (ADR 0069); None (the demo, ruling C10) offers no run anywhere.
    `styleguide` registers /styleguide, the design inventory (ADR 0091): the demo only, so `fleet-review serve` on
    real data keeps its route surface (ADR 0046)."""
```

Directly after the `home()` route, add:

```python
    if styleguide:

        @app.get("/styleguide", response_class=HTMLResponse)
        def styleguide_page():
            return inventory.page()
```

In `review/src/fleet_review/cli.py`, change the call near the end of `main` to:

```python
app = app_module.create_app(
    a.data,
    token,
    port,
    store=store,
    media=media,
    table=table,
    cues=cues,
    runner=runner,
    styleguide=a.cmd == "demo",  # the inventory is demo-only (ADR 0091)
)
```

In `pages.assets()`, change the toast line from Task 4 to
`names += ["run-plan.js", "run-panel.js", "toast-plan.js", "styleguide.js"]`.

- [ ] **Step 7: Run the tests to verify they pass**

Run: `cd review && uv run --locked pytest tests/test_styleguide.py tests/test_cli.py tests/test_demo.py -q -p no:cacheprovider`
and `node review/tools/js-check.mjs > /tmp/js.txt 2>&1; echo "exit $?"; grep -E "^# (pass|fail)" /tmp/js.txt`
Expected: pytest all pass; `exit 0`, `# fail 0`.

- [ ] **Step 8: Mutation check (demo-only)**

Run: `uv run --no-project scripts/mutate.py review/src/fleet_review/app.py "    if styleguide:" "    if True:" --pkg review -- tests/test_styleguide.py -q`
Expected: `CAUGHT`.

- [ ] **Step 9: Look at it once**

Run `cd review && uv run fleet-review demo --data "$TMPDIR/sg-look"`, open the printed address, then `/styleguide`.
Check that both columns show, the dark column is dark, the measured lines fill in, and the 900/390 toggle narrows the
columns. Stop the demo with Ctrl+C. Check that no `fleet-review` process is left (`tasklist` / `ps`; do not kill by
name).

- [ ] **Step 10: Commit**

```bash
git add review/src/fleet_review/styleguide.py review/src/fleet_review/static/styleguide.js review/src/fleet_review/app.py review/src/fleet_review/cli.py review/src/fleet_review/pages.py review/src/fleet_review/static/review.css review/tests/test_styleguide.py review/tools/js-check.mjs
git commit -m "$(cat <<'EOF'
feat(review): /styleguide inventory, demo only, both themes side by side, with the drift section (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 6: The design check's rules, pure (`design-rules.mjs`)

**Files:**
- Create: `review/tools/design-rules.mjs`
- Test: `review/tools/js-check.mjs`

**Interfaces:**
- Consumes: the `Drift` JSON shape (Task 5).
- Produces (ESM exports): `RULES`, `KINDS: [kind, selector][]`, `SIZED: string[]`, `CONTROLS: string`, `EDGED: string`,
  `COLOUR_RULES: {token, props, allow}[]`, `parseColor(s) -> [r, g, b, a] | null`, `over(top, bottom) -> [r, g, b, 1]`,
  `luminance(c)`, `contrast(a, b)`, `sizeFindings(records, canon)`, `colourFindings`, `primaryFindings`,
  `disabledFindings`, `preselectFindings`, `motionFindings`, `contrastFindings` (each `records -> Finding[]`),
  `findings(records, canon)`, and `judge(findings, drift) -> {fails, drifts, stale}`.
  A record is `{page, width, sel, drift: [{id, rules}], sample, canon, kind, noKind, h, pad: [t, r, b, l], radius,
  singleLine, enabled, visible, disabled, reasonOk, decision, preset, motion, colour: [{token, prop}], textRatio,
  edgeRatio}`, and all fields after `drift` are optional. A finding is `{rule, page, sel, drift, got}`. `canon` is
  `{[width]: {[kind]: record}}`.

- [ ] **Step 1: Write the failing tests.** Add `import * as DR from "./design-rules.mjs";` to the imports at the
top of `review/tools/js-check.mjs`, and append:

```js
// design-rules.mjs: the design check's rules (ADR 0091)
const rec = o => ({ page: "/ 1440 light", sel: "button", width: 1440, singleLine: true, pad: [7.7, 13.8, 7.7, 13.8],
                    radius: 8, h: 40, drift: [], ...o });
const CANON = { 1440: { secondary: rec({ kind: "secondary" }) } };
test("contrast follows WCAG's formula", () => {
  assert.equal(Math.round(DR.contrast([0, 0, 0, 1], [255, 255, 255, 1]) * 100) / 100, 21);
  // --field-edge on the light --paper (ADR 0089: 3.54)
  assert.equal(Math.round(DR.contrast(DR.parseColor("rgb(133, 125, 112)"), DR.parseColor("rgb(243, 239, 230)")) * 100) / 100, 3.54);
});
test("parseColor reads rgb, rgba and the slash form; over composites", () => {
  assert.deepStrictEqual(DR.parseColor("rgba(20, 20, 20, 0.12)"), [20, 20, 20, 0.12]);
  assert.deepStrictEqual(DR.parseColor("rgb(20 20 20 / 50%)"), [20, 20, 20, 0.5]);
  assert.equal(DR.parseColor("transparent"), null);
  assert.deepStrictEqual(DR.over([0, 0, 0, 0.5], [255, 255, 255, 1]), [127.5, 127.5, 127.5, 1]);
});
test("size: a single-line control off its kind's canonical height fails; a taller wrapped one does not", () => {
  const f = DR.sizeFindings([rec({ kind: "secondary", h: 36 }), rec({ kind: "secondary", h: 58, singleLine: false }),
                             rec({ kind: "secondary" })], CANON);
  assert.equal(f.length, 1);
  assert.match(f[0].got, /height 36 \(canonical 40\)/);
});
test("size: padding and radius within 0.5 px pass, beyond fail", () => {
  assert.equal(DR.sizeFindings([rec({ kind: "secondary", pad: [8.1, 13.8, 7.7, 13.8] })], CANON).length, 0);
  const f = DR.sizeFindings([rec({ kind: "secondary", pad: [6.1, 11.5, 6.1, 11.5], radius: 999 })], CANON);
  assert.equal(f.length, 1);
  assert.match(f[0].got, /padding 6.1\/11.5\/6.1\/11.5/);
  assert.match(f[0].got, /radius 999/);
});
test("size: canonical values are per width", () => {
  const canon = { ...CANON, 900: { secondary: rec({ kind: "secondary", width: 900, h: 38.6 }) } };
  assert.equal(DR.sizeFindings([rec({ kind: "secondary", width: 900, h: 38.6 })], canon).length, 0);
  assert.equal(DR.sizeFindings([rec({ kind: "secondary", width: 900, h: 40 })], canon).length, 1);
});
test("size: a control with no canonical kind fails", () => {
  assert.match(DR.sizeFindings([rec({ kind: null, noKind: true })], CANON)[0].got, /no canonical kind/);
});
test("primary: two enabled visible primaries on one page fail, samples do not count, the excused one is reported", () => {
  const p = o => rec({ kind: "primary", enabled: true, visible: true, sample: false, ...o });
  const f = DR.primaryFindings([p({ sel: "a" }), p({ sel: "b", drift: [{ id: "D5", rules: ["primary"] }] }), p({ sel: "c", sample: true })]);
  assert.deepStrictEqual(f.map(x => x.sel), ["b"]);
  assert.equal(DR.primaryFindings([p({}), p({ page: "/names 1440 light" })]).length, 0);
});
test("disabled, pre-selected, motion, colour and contrast findings, in rule order", () => {
  const f = DR.findings([
    rec({ disabled: true, reasonOk: false }), rec({ disabled: true, reasonOk: true }),
    rec({ decision: true, preset: true }), rec({ decision: true, preset: false }),
    rec({ motion: "0.15s / none 0s 1" }),
    rec({ colour: [{ token: "accent", prop: "background-color" }] }),
    rec({ textRatio: 4.49 }), rec({ textRatio: 4.5 }), rec({ edgeRatio: 2.99 }), rec({ edgeRatio: 3 }),
  ], CANON);
  assert.deepStrictEqual(f.map(x => x.rule), ["colour", "disabled", "preselect", "motion", "contrast", "contrast"]);
});
test("judge: a drift case excuses only its own rules; a checked case that matched nothing is stale", () => {
  const drift = [{ id: "D1", selectors: [".x"], rules: ["size"] }, { id: "D9", selectors: [".y"], rules: ["colour"] },
                 { id: "R2", selectors: [], rules: [] }];
  const on = [{ id: "D1", rules: ["size"] }];
  const j = DR.judge([{ rule: "size", sel: ".x", drift: on }, { rule: "contrast", sel: ".x", drift: on }], drift);
  assert.deepStrictEqual(j.drifts.map(x => x.id), ["D1"]);
  assert.deepStrictEqual(j.fails.map(x => x.rule), ["contrast"]);
  assert.deepStrictEqual(j.stale, ["D9"]);
});
```

- [ ] **Step 2: Run to verify it fails**

Run: `node review/tools/js-check.mjs 2>&1 | head -n 5`
Expected: `ERR_MODULE_NOT_FOUND ... design-rules.mjs`.

- [ ] **Step 3: Create `review/tools/design-rules.mjs`**

```js
// The design check's rules (ADR 0091; spec "The size and consistency test"), pure so js-check.mjs can test them.
// design-check.mjs gathers the records in the browser and calls findings() and judge(). No npm packages.
export const RULES = ["size", "colour", "primary", "disabled", "preselect", "motion", "contrast"];

// a control's canonical kind by selector, most specific first; a control matching none has no canonical kind
export const KINDS = [
  ["primary", ".btn.p, button.p"],
  ["stage-button", ".stage button"],
  ["segment", ".seg > button"],
  ["link-button", ".linkish"],
  ["image-button", "button.thumb"],
  ["field-large", ".field-large"],
  ["secondary", ".btn, button"],
  ["field", "input:is([type=text], [type=search], [type=number], :not([type])), select, textarea"],
  ["native", "input:is([type=checkbox], [type=radio], [type=range])"],
  ["pill", ".pill"],
];
export const SIZED = ["primary", "stage-button", "segment", "secondary", "field", "field-large", "pill"];
export const CONTROLS = "button, input:not([type=hidden]), select, textarea, [role=button], .btn";
// what has an edge to judge at 3:1: controls (not image buttons, natives or disabled ones), segments, frame tiles
export const EDGED = "button:not(.thumb), button.view-large, a.btn, input:not([type=hidden], [type=checkbox], [type=radio], [type=range]), "
  + "select, textarea, [role=button], .seg, .bible .cands figure.cand";

// the colour table as data (spec "The colour vocabulary"): a token on these properties only where `allow` matches.
// Checked in the light theme only: there every token is a distinct colour (in dark, --accent equals --fleet-scene).
export const COLOUR_RULES = [
  { token: "accent", props: ["background-color"], allow: ".btn.p, button.p, .brand" },
  { token: "accent", props: ["color"], allow: "a, a *, .linkish, .brand" },
  { token: "accent", props: ["border-top-color"], allow: ".btn.p, button.p, .card-rule.needs" },
  { token: "accent", props: ["border-right-color", "border-bottom-color", "border-left-color", "box-shadow", "fill", "stroke"],
    allow: ".btn.p, button.p" },
  { token: "stale", props: ["color", "background-color", "border-top-color", "border-left-color", "fill", "stroke"],
    allow: ".pill.stale, .note.stale, .note.stale *" },
];

export function parseColor(s) {
  const m = /rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)/.exec(s || "");
  if (!m) return null;
  const a = m[4] === undefined ? 1 : m[4].endsWith("%") ? parseFloat(m[4]) / 100 : parseFloat(m[4]);
  return [Number(m[1]), Number(m[2]), Number(m[3]), a];
}
export function over(top, bottom) {
  const a = top[3];
  return [0, 1, 2].map(i => top[i] * a + bottom[i] * (1 - a)).concat(1);
}
export function luminance(c) {
  const [r, g, b] = c.slice(0, 3).map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
export function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const ref = r => ({ page: r.page, sel: r.sel, drift: r.drift || [] });
const groupBy = (xs, key) => {
  const m = new Map();
  for (const x of xs) m.set(key(x), [...(m.get(key(x)) || []), x]);
  return m;
};

// rule 1 of the check: same kind, same size (0.5 px), against /styleguide's canonical sample at the same width
export function sizeFindings(records, canon) {
  const out = [];
  for (const r of records) {
    if (r.noKind) { out.push({ rule: "size", ...ref(r), got: "a control with no canonical kind" }); continue; }
    if (!SIZED.includes(r.kind)) continue;
    const c = canon[r.width]?.[r.kind];
    if (!c) { out.push({ rule: "size", ...ref(r), got: `no canonical ${r.kind} on /styleguide at ${r.width}` }); continue; }
    const off = (a, b) => Math.abs(a - b) > 0.5;
    const bad = new Set();
    if (r.h < c.h - 0.5 || (r.singleLine && off(r.h, c.h))) bad.add(`height ${r.h} (canonical ${c.h})`);
    if (r.pad.some((p, i) => off(p, c.pad[i]))) bad.add(`padding ${r.pad.join("/")} (canonical ${c.pad.join("/")})`);
    if (off(r.radius, c.radius)) bad.add(`radius ${r.radius} (canonical ${c.radius})`);
    if (bad.size) out.push({ rule: "size", ...ref(r), got: [...bad].join(", ") });
  }
  return out;
}
export const colourFindings = rs =>
  rs.flatMap(r => (r.colour || []).map(c => ({ rule: "colour", ...ref(r), got: `--${c.token} on ${c.prop}` })));
// one enabled, visible primary per screen (samples on /styleguide do not count); a drift-excused one is the extra
export function primaryFindings(records) {
  const excused = r => ((r.drift || []).some(d => d.rules.includes("primary")) ? 1 : 0);
  const out = [];
  const live = records.filter(r => r.kind === "primary" && r.enabled && r.visible && !r.sample);
  for (const rs of groupBy(live, r => r.page).values()) {
    if (rs.length < 2) continue;
    rs.sort((a, b) => excused(a) - excused(b));
    for (const r of rs.slice(1)) out.push({ rule: "primary", ...ref(r), got: `${rs.length} enabled primaries: ${rs.map(x => x.sel).join(", ")}` });
  }
  return out;
}
export const disabledFindings = rs => rs.filter(r => r.disabled && !r.reasonOk)
  .map(r => ({ rule: "disabled", ...ref(r), got: "disabled with no visible reason named by aria-describedby" }));
export const preselectFindings = rs => rs.filter(r => r.decision && r.preset)
  .map(r => ({ rule: "preselect", ...ref(r), got: "a decision starts with an option pressed or checked" }));
export const motionFindings = rs => rs.filter(r => r.motion).map(r => ({ rule: "motion", ...ref(r), got: r.motion }));
export function contrastFindings(records) {
  const out = [];
  for (const r of records) {
    if (r.textRatio != null && r.textRatio < 4.5) out.push({ rule: "contrast", ...ref(r), got: `text ${r.textRatio.toFixed(2)}:1` });
    if (r.edgeRatio != null && r.edgeRatio < 3) out.push({ rule: "contrast", ...ref(r), got: `edge ${r.edgeRatio.toFixed(2)}:1` });
  }
  return out;
}
export function findings(records, canon) {
  return [...sizeFindings(records, canon), ...colourFindings(records), ...primaryFindings(records),
          ...disabledFindings(records), ...preselectFindings(records), ...motionFindings(records),
          ...contrastFindings(records)];
}
// findings: fails (no open drift case excuses them), drifts (excused, with the case id) and stale (checked cases
// that excused nothing: the drift is gone, so the case must go too)
export function judge(found, drift) {
  const fails = [], drifts = [], used = new Set();
  for (const f of found) {
    const d = (f.drift || []).find(x => x.rules.includes(f.rule));
    if (d) { drifts.push({ ...f, id: d.id }); used.add(d.id); } else fails.push(f);
  }
  return { fails, drifts, stale: drift.filter(d => d.rules.length && !used.has(d.id)).map(d => d.id) };
}
```

- [ ] **Step 4: Run to verify it passes**

Run: `node review/tools/js-check.mjs > /tmp/js.txt 2>&1; echo "exit $?"; grep -E "^# (pass|fail)" /tmp/js.txt`
Expected: `exit 0`, `# fail 0`.

- [ ] **Step 5: Mutation check (by hand; `mutate.py` runs pytest)**

In `judge`, change `x.rules.includes(f.rule)` to `x.rules.length` with the Edit tool. Run js-check: the judge test
must fail. Undo the edit with the Edit tool (the file is not committed yet, so `git checkout` would delete it). Run
js-check again: `# fail 0`.

- [ ] **Step 6: Commit**

```bash
git add review/tools/design-rules.mjs review/tools/js-check.mjs
git commit -m "$(cat <<'EOF'
feat(review): the design check's rules as pure functions, with unit checks (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 7: `design-check.mjs`: the browser harness, wired into `check.sh`

**Files:**
- Create: `review/tools/design-check.mjs`
- Modify: `scripts/check.sh` (the `review_js` loop and its comment)

**Interfaces:**
- Consumes: everything `design-rules.mjs` exports (Task 6); the `/styleguide` markup contract (Task 5);
  `startDemo`, `startEdge`, `click` and `sleep` from `cdp.mjs`; the demo routes `d1-s002`, `d1-s003`, `d1-s006`,
  `d1-s007`, `/chapter/d1`, `/chapter/d1/bible` and `/names`.
- Produces: `node review/tools/design-check.mjs [--mutate size|colour|primary|disabled|preselect|motion|contrast]`.
  It prints `PASS`/`FAIL`/`DRIFT` lines, then `ALL PASS (N)` or `SOME FAILED`, and exits 0 or 1.

- [ ] **Step 1: Create `review/tools/design-check.mjs`**

```js
// The design system's rendered-page check (ADR 0091): every route the census reached, at 1440 and 900, light and
// dark, under prefers-reduced-motion: reduce, against the canonical set /styleguide shows. Fails on a size off its
// kind, a colour outside its meaning, a second primary, a disabled control without its reason, a pre-selected
// decision, motion, or low contrast. An element an open styleguide.DRIFT case names is reported as DRIFT, and a case
// that excused nothing fails as stale. The rules are design-rules.mjs (unit-checked in js-check.mjs).
//   node review/tools/design-check.mjs                 (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
//   node review/tools/design-check.mjs --mutate NAME   (proves one rule red on /styleguide; NAME in MUTATIONS)
import { click, sleep, startDemo, startEdge } from "./cdp.mjs";
import { COLOUR_RULES, CONTROLS, EDGED, KINDS, contrast, findings, judge, luminance, over, parseColor } from "./design-rules.mjs";

// one per rule; each must make the check fail (ADR 0091's red proofs)
const MUTATIONS = {
  size: "document.head.insertAdjacentHTML('beforeend', '<style>.sg-theme.dark .btn:not(.p){min-height:36px!important;height:36px!important}</style>')",
  colour: "document.head.insertAdjacentHTML('beforeend', '<style>.sg-theme.light .seg > button{background:var(--accent)!important}</style>')",
  primary: "{ const b = document.querySelector('.sg-theme.light [data-canon] .btn.p'); document.querySelector('.phead .primary').append(b.cloneNode(true), b.cloneNode(true)); }",
  disabled: "document.querySelector('.sg-theme.light [disabled][aria-describedby]').removeAttribute('aria-describedby')",
  preselect: "document.querySelector('.sg-theme.light [data-decision] button').setAttribute('aria-pressed', 'true')",
  motion: "document.head.insertAdjacentHTML('beforeend', '<style>@keyframes sg-x{to{opacity:.5}} .pill{animation:sg-x 1s infinite}</style>')",
  contrast: "document.head.insertAdjacentHTML('beforeend', '<style>.stage button{border-color:var(--fleet-line)!important}</style>')",
};
const V = "document.getElementById('video')";
const images = "[...document.images].every(i => i.complete && i.naturalWidth > 0)";
// [path, ready, what to open first]; /styleguide first: it gives the canonical sizes and the drift list
const ROUTES = [
  ["/styleguide", "!!document.querySelector('.sg-measure dd')"],
  ["/", "true"],
  ["/scene/d1-s006", `${V}.readyState >= 2`],
  ["/scene/d1-s002", `${V}.readyState >= 2 && ${images}`],
  ["/scene/d1-s007", `${V}.readyState >= 2`],
  ["/chapter/d1", "document.querySelectorAll('#alignment circle.dot').length > 0", "line panel"],
  ["/chapter/d1/bible", `document.querySelectorAll('.cands figure.cand').length >= 3 && ${images}`, "lightbox"],
  ["/scene/d1-s003/pass2", `!!document.getElementById('save-texts') && ${images}`],
  ["/scene/d1-s003/listen", `document.getElementById('listen').dataset.ready === '1' && ${V}.readyState >= 2`],
  ["/history/d1-s003", "true"],
  ["/names", "!!document.querySelector('article.nrow')", "open row"],
];

// Runs in the page; its source is sent with parseColor, over, luminance and contrast. One record per visible element
// that matters to a rule (design-rules.mjs documents the record).
function collect(o) {
  const opacityOf = el => { let a = 1; for (let e = el; e; e = e.parentElement) a *= parseFloat(getComputedStyle(e).opacity); return a; };
  const vis = el => { const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== "hidden" && opacityOf(el) > 0.05; };
  const short = el => el.tagName.toLowerCase() + (el.id ? `#${el.id}` : "") + [...el.classList].map(c => `.${c}`).join("");
  const path = el => { const p = []; for (let e = el; e && e !== document.body && p.length < 3; e = e.parentElement) p.unshift(short(e)); return p.join(" > "); };
  const DRIFT = JSON.parse(document.getElementById("sg-drift")?.textContent || "null") || o.drift;
  const driftOf = el => DRIFT.filter(d => d.selectors.some(s => { try { return el.matches(s); } catch { return false; } }))
    .map(d => ({ id: d.id, rules: d.rules }));
  const kindOf = el => (o.KINDS.find(([, s]) => el.matches(s)) || [null])[0];
  // the colour behind: the fills from `start` up to the first opaque one, composited; null over a background image
  const backdropFrom = start => {
    const layers = [];
    for (let e = start; e; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.backgroundImage !== "none") return null;
      const c = parseColor(cs.backgroundColor);
      if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break; }
    }
    let base = [255, 255, 255, 1];
    for (const c of layers.reverse()) base = over(c, base);
    return base;
  };
  const probe = document.body.appendChild(document.createElement("i")), tok = {};
  for (const t of new Set(o.COLOUR_RULES.map(r => r.token))) { probe.style.color = `var(--${t})`; tok[t] = getComputedStyle(probe).color; }
  probe.remove();
  const records = [];
  for (const el of document.body.querySelectorAll("*")) {
    if (el.closest("script, style, template") || !vis(el)) continue;
    const cs = getComputedStyle(el);
    const rec = { page: o.page, width: o.width, sel: path(el), drift: driftOf(el), sample: !!el.closest("[data-sg-sample]"),
                  canon: !!el.closest("[data-canon]") && el.hasAttribute("data-sg-measure") };
    let keep = false;
    const control = el.matches(o.CONTROLS);
    if (control || el.matches(".pill")) {
      const r = el.getBoundingClientRect(), g = document.createRange();
      g.selectNodeContents(el);
      const lines = new Set([...g.getClientRects()].map(x => Math.round(x.top))).size;
      const kind = kindOf(el);
      Object.assign(rec, { kind, noKind: control && !kind, h: Math.round(r.height * 10) / 10,
        pad: [cs.paddingTop, cs.paddingRight, cs.paddingBottom, cs.paddingLeft].map(v => Math.round(parseFloat(v) * 10) / 10),
        radius: parseFloat(cs.borderTopLeftRadius), singleLine: el.tagName !== "TEXTAREA" && lines <= 1,
        enabled: !el.disabled && el.getAttribute("aria-disabled") !== "true", visible: true });
      if (control && !rec.enabled) {
        const ids = (el.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
        rec.disabled = true;
        rec.reasonOk = ids.some(id => { const x = document.getElementById(id); return !!x && vis(x) && x.textContent.trim().length > 0; });
      }
      keep = true;
    }
    if (el.matches("[data-decision]")) {
      rec.decision = true;
      rec.preset = !!el.querySelector("[aria-pressed=true], :checked, [aria-checked=true], [aria-selected=true]");
      keep = true;
    }
    const moving = `${cs.transitionDuration},${cs.animationDuration}`.split(",").some(x => parseFloat(x) > 0);
    if (moving || (cs.animationName !== "none" && cs.animationIterationCount === "infinite")) {
      rec.motion = `transition ${cs.transitionDuration}; animation ${cs.animationName} ${cs.animationDuration} ${cs.animationIterationCount}`;
      keep = true;
    }
    const ownText = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (o.colourCheck) {
      const bad = [];
      for (const rule of o.COLOUR_RULES) for (const prop of rule.props) {
        if (prop === "color" && !ownText) continue; // inherited text colour is judged where the text is
        if (prop.startsWith("border") && !parseFloat(cs.getPropertyValue(prop.replace("color", "width")))) continue;
        const v = cs.getPropertyValue(prop);
        if (!v || v === "none") continue;
        if ((v.match(/rgba?\([^)]*\)/g) || []).includes(tok[rule.token]) && !el.matches(rule.allow)) bad.push({ token: rule.token, prop });
      }
      if (bad.length) { rec.colour = bad; keep = true; }
    }
    const inactive = el.disabled || !!el.closest("[disabled], [aria-disabled=true]");
    if (ownText && !inactive && !el.closest("svg")) {
      const bg = backdropFrom(el), fg = parseColor(cs.color);
      if (bg && fg) {
        const f = over([fg[0], fg[1], fg[2], fg[3] * opacityOf(el)], bg);
        rec.textRatio = Math.round(contrast(f, bg) * 100) / 100;
        keep = true;
      }
    }
    if (el.matches(o.EDGED) && !inactive) {
      const outside = backdropFrom(el.parentElement);
      const side = parseFloat(cs.borderTopWidth) ? "Top" : parseFloat(cs.borderRightWidth) ? "Right" : null;
      const edge = side ? parseColor(cs[`border${side}Color`]) : null, fill = parseColor(cs.backgroundColor);
      const ratios = [edge, fill].filter(c => outside && c && c[3] > 0).map(c => contrast(over(c, outside), outside));
      if (ratios.length) { rec.edgeRatio = Math.round(Math.max(...ratios) * 100) / 100; keep = true; }
    }
    if (keep) records.push(rec);
  }
  // the inventory's dark column must resolve the dark tokens (light-dark(), ADR 0091)
  const l = document.querySelector(".sg-theme.light"), d = document.querySelector(".sg-theme.dark");
  const themesDiffer = !l || !d || getComputedStyle(l).backgroundColor !== getComputedStyle(d).backgroundColor;
  return { records, drift: DRIFT, themesDiffer };
}

const args = process.argv.slice(2);
const mutate = args[0] === "--mutate" ? args[1] : null;
if (args[0] === "--mutate" && !MUTATIONS[mutate]) {
  console.error(`--mutate takes one of: ${Object.keys(MUTATIONS).join(", ")}`);
  process.exit(2);
}
const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const LIB = [parseColor, over, luminance, contrast].map(f => f.toString()).join("\n");

let demo, b;
try {
  demo = await startDemo("fleet-review-design-check");
  b = await startEdge({ width: 1440, height: 900 });
  // both features in one call: setEmulatedMedia replaces the whole set
  const media = dark => b.send("Emulation.setEmulatedMedia", { features: [
    { name: "prefers-color-scheme", value: dark ? "dark" : "light" }, { name: "prefers-reduced-motion", value: "reduce" }] });
  const OPEN = {
    "line panel": async () => {
      await click(b, "#alignment circle.dot[data-order='4']");
      await b.until("document.getElementById('p-heard') && document.getElementById('p-heard').textContent !== 'loading…'", 60000);
    },
    lightbox: async () => {
      await click(b, ".cands button.thumb:not(.view-large)");
      await b.until("document.getElementById('lightbox').open", 5000);
    },
    "open row": async () => {
      await click(b, "article.nrow .open-row");
      await b.until("!!document.querySelector('article.nrow.open')", 5000);
    },
  };
  await b.go(demo.login);
  const routes = mutate ? ROUTES.slice(0, 1) : ROUTES;
  const records = [], canon = {};
  let drift = [];
  for (const width of mutate ? [1440] : [1440, 900]) {
    await b.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    for (const dark of mutate ? [false] : [false, true]) {
      await media(dark);
      for (const [path, ready, open] of routes) {
        const page = `${path} ${width} ${dark ? "dark" : "light"}`;
        await b.go(`${demo.base}${path}`);
        if (!(await b.until(ready, 90000))) { check(`${page} loads`, false, ready); continue; }
        if (open) await OPEN[open]();
        if (mutate) await b.js(`(() => { ${MUTATIONS[mutate]}; return true; })()`);
        await sleep(300);
        const opts = { page, width, drift, colourCheck: !dark, KINDS, CONTROLS, EDGED, COLOUR_RULES };
        const got = await b.js(`(() => { ${LIB}\nreturn (${collect.toString()})(${JSON.stringify(opts)}); })()`);
        records.push(...got.records);
        if (path === "/styleguide") {
          drift = got.drift;
          if (!dark) {
            for (const r of got.records) if (r.canon && r.kind) (canon[width] ??= {})[r.kind] ??= r;
            check(`/styleguide ${width}: the dark column is dark`, got.themesDiffer, String(got.themesDiffer));
          }
        }
      }
    }
  }
  check("records gathered", records.length > 0, String(records.length));
  const j = judge(findings(records, canon), drift);
  // one line per rule and element path, with how many pages it showed on
  const fails = new Map();
  for (const f of j.fails) {
    const k = `${f.rule} ${f.sel}`;
    fails.set(k, { ...f, n: (fails.get(k)?.n || 0) + 1 });
  }
  for (const [k, f] of fails) check(k, false, `${f.got} (first on ${f.page}; ${f.n} time(s))`);
  const tally = new Map();
  for (const d of j.drifts) tally.set(d.id, (tally.get(d.id) || 0) + 1);
  for (const [id, n] of [...tally].sort()) results.push(`DRIFT ${id}: ${n} finding(s)`);
  if (!mutate) for (const id of j.stale) check(`DRIFT ${id} is stale`, false, "it excused nothing: delete it from styleguide.DRIFT");
} catch (e) {
  check("harness", false, e.stack);
} finally {
  b?.close();
  demo?.stop();
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  if (!ok && demo?.log) console.log("--- fleet-review demo output, last 40 lines ---\n" + demo.log().split("\n").slice(-40).join("\n"));
  await sleep(600);
  process.exit(ok ? 0 : 1);
}
```

- [ ] **Step 2: Wire it into `scripts/check.sh`**

Change `for t in js-check cleanup-check bible-check names-check browser-check listen-check; do` to
`for t in js-check cleanup-check bible-check names-check design-check browser-check listen-check; do`.
In the comment above `have_edge()`, change "about a minute" to "a few minutes (design-check visits every route at
two widths in both themes)". CI's review-js job runs `bash scripts/check.sh review-js`, so it needs no change.

- [ ] **Step 3: Prove each rule red before trusting a green**

The check now exists but `DRIFT` is unreconciled, so a full run may fail. The red proofs need only `/styleguide`,
which `--mutate` runs on its own. Run them one at a time, never alongside another browser check:

```bash
set -o pipefail
for m in size colour primary disabled preselect motion contrast; do
  node review/tools/design-check.mjs --mutate "$m" > "/tmp/dc-$m.txt" 2>&1 && echo "$m SURVIVED" || echo "$m caught"
  grep -m 3 '^FAIL' "/tmp/dc-$m.txt"
done
```

Expected: seven `caught` lines, each followed by a `FAIL` line for that rule (for example `FAIL size ...`,
`FAIL colour ...`). Every `FAIL` in the seven outputs must name the mutated rule. A `FAIL` of any other rule there is
a defect of `/styleguide` itself (an inventory sample or Task 3's CSS), and it would also show without the mutation:
fix it before Task 8.

- [ ] **Step 4: Commit**

```bash
git add review/tools/design-check.mjs scripts/check.sh
git commit -m "$(cat <<'EOF'
feat(review): design-check.mjs, the rendered-page check of the canonical set, in check.sh (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 8: Reconcile `DRIFT` with what the check finds, until the full run is green

The seed `DRIFT` (Task 5) comes from the spec and the code; the census itself is not in the repo. This task makes
the allowlist match what the pages draw, and it may add nothing the spec did not name.

**Files:**
- Modify: `review/src/fleet_review/styleguide.py` (`DRIFT` only, unless a canonical sample is wrong)
- Modify: `review/src/fleet_review/static/review.css` (only where a failure is a bug in the canonical rules)
- Test: `review/tests/test_styleguide.py` (already pins the `DRIFT` invariants)

**Interfaces:**
- Consumes: `design-check.mjs` (Task 7), `styleguide.Drift` (Task 5).
- Produces: a `DRIFT` that `design-check.mjs` accepts. Every `FAIL` is either fixed or excused by a named case, and
  no case is stale.

- [ ] **Step 1: Run the full check and save its output**

Run: `node review/tools/design-check.mjs > /tmp/dc.txt 2>&1; echo "exit $?"; grep -c '^FAIL' /tmp/dc.txt; grep '^FAIL' /tmp/dc.txt | head -n 40`

- [ ] **Step 2: Sort every `FAIL` line into exactly one of three bins**

(a) **A case the spec names.** That is a D-id from D1-D23 (D21 is not in the spec: add it only if the local census
names it, otherwise leave it out and say so in the PR), an accent use from the spec's "What replaces accent's other
uses" table (ids `A5`-`A13`, numbered as in that table, for example `A9` for the chapter strip's event ticks and
`A13` for the zoom band), `--stale`'s other uses (`S1` history revert, `S2` "no voices", `S3` the chapter's ⚠
hint), `T1` facts as chips, or `R2` consequence text. Add the reported element's selector to that case's
`selectors`, and the rule to its `rules` (write it like the existing entries, with short invented `today` and
`canonical` markup).
(b) **A bug in the canonical set** (a `/styleguide` sample fails, or a shared rule from Task 3 is wrong): fix the
CSS or the sample.
(c) **Anything else** (for example a contrast failure that is not one of the seven): **stop**. Report it to the
maintainer with the `FAIL` line, and do not add it to `DRIFT`. A new failure is a finding, not drift.

- [ ] **Step 3: Remove stale cases.** For every `FAIL DRIFT Dn is stale` line, delete the selectors that matched
nothing. If the case has no checked selector left but is still a visible difference, set its `rules` to `()`, so it
stays on the page unchecked. Otherwise delete the case.

- [ ] **Step 4: Re-run the unit tests for the list**

Run: `cd review && uv run --locked pytest tests/test_styleguide.py -q -p no:cacheprovider`
Expected: all pass (unique ids, known rules, checked cases name selectors).

- [ ] **Step 5: Repeat Steps 1-4 until the full run passes**

Expected final output: `ALL PASS (N)` with one `DRIFT Dn: k finding(s)` line per open case. Record the run time
(`time node review/tools/design-check.mjs`) for the learning log. If it is above 6 minutes, CI's 20-minute review-js
budget is at risk. Tell the maintainer instead of raising the timeout: that is a `.github/` change, and it needs the
`infra-reviewer` agent first.

- [ ] **Step 6: Commit**

```bash
git add review/src/fleet_review/styleguide.py review/src/fleet_review/static/review.css
git commit -m "$(cat <<'EOF'
fix(review): reconcile styleguide.DRIFT with design-check's findings; the full check passes (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 9: The `fleet-design` skill

**Files:**
- Create: `.claude/skills/fleet-design/SKILL.md`

**Interfaces:**
- Consumes: `/styleguide` (Task 5), `styleguide.DRIFT` and `design-check.mjs` (Tasks 7-8), the spec's rules.
- Produces: a model-invoked skill whose description fires when an agent touches the review app's UI.

- [ ] **Step 1: Load the `writing-for-agents` skill** (the user's rule for creating skills) and follow it while writing.

- [ ] **Step 2: Create `.claude/skills/fleet-design/SKILL.md`** with exactly the draft body from the spec's section
"The design-rules skill". It is reproduced here: the spec is approved, and its rule 2 and rule 3 wording is the
maintainer's 2026-12-07 clarification.

````markdown
---
name: fleet-design
description: Design rules for fleet-review's UI. Use before changing what a review-app page shows (review.css, pages.py markup, static/*.js that draws), mocking up a page, or reviewing a UI change.
---

# fleet-review design rules

The **canonical set** lives in two places: the inventory page (`fleet-review demo`, then `/styleguide`) and the tokens
in `review/src/fleet_review/static/review.css`. Read values there; this skill holds the rules. The why, the colour and
glyph tables and the migration order are in `docs/superpowers/specs/2026-12-07-design-system-design.md` and ADR 0091.

## Rules

1. **One primary.** At most one enabled `.btn.p` per screen; it follows the state.
2. **Act, then confirm.** The click does the thing; a toast confirms it, with **Undo** when it can be undone. Explain
   before the click only when the action is hard to undo. Delete any line that says what a button will do ("Save
   keeps it"). Long explanations go in the closed "How this page works" fold.
3. **Reason beside every disabled control**, visible and linked with `aria-describedby`: one short line that states
   the blocker ("Start must be before end."), shown only while the control is disabled.
4. **Nothing pre-selected.** A decision starts empty; only a view filter shows its current value, and a saved answer
   (from the server) shows as pressed with `data-saved`.
5. **Work first** on narrow screens (ADR 0084): the header, then the work, then the rail.
6. **AA contrast**: text 4.5:1, control edges 3:1 (`--field-edge`), in both themes and on the stage.
7. **One meaning, said once**: one colour per meaning (the spec's colour table), one of colour, pill or sentence per
   fact, and a tag only when it changes what the user does next.
8. **Calm motion**: durations from `--dur`/`--dur-fast` (zero under `prefers-reduced-motion`), no pulse or flash, and
   every state readable in greyscale.
9. **Only what's needed to act.** Put anything only occasionally useful behind a closed fold or a link, or drop it: internal ids, raw log text, counts nobody acts on.
10. **Canonical only**: every control is a canonical kind at its canonical size. A new kind or a new meaning needs an
   ADR that amends 0091 and an inventory entry first.

## Steps for any page change

1. **Census the page.** Open it in the demo at 1440 and 900, light and dark; list every component, its kind, and each
   rule it breaks. Done when every visible control is named as a canonical kind or a drift id.
2. **Mock up in the canonical set**, with invented data and the real `review.css`. Done when the mockup uses no value
   absent from the inventory page.
3. **Screenshot and critique** both themes and both widths against rules 1-10, one line per rule. Done when every rule
   has a pass or a fix.
4. **Get the maintainer's approval** of the mockup (a private artifact). Done when the maintainer has said yes.
5. **Build**, then delete the page's entries from `styleguide.DRIFT` and run `design-check.mjs`. Done when the check
   passes with the shorter allowlist.
````

If the spec's draft body and this copy ever differ, the spec wins: copy it from the spec.

- [ ] **Step 3: Verify the trigger** (the spec's skill verification)

Dispatch one fresh subagent with `isolation: "worktree"` and only this prompt: "make the queue's Next button
clearer". Watch whether it loads `fleet-design` from the description and starts with step 1 (census). Stop it once
that is clear, before it edits anything, and discard its worktree. If it does not load the skill, sharpen the
`description` (keep its trigger words: review.css, pages.py, static/*.js, mock up, review a UI change), copy the
change back into the spec's section, and run this step again.

- [ ] **Step 4: Commit**

```bash
git add .claude/skills/fleet-design/SKILL.md
git commit -m "$(cat <<'EOF'
docs(review): fleet-design skill with the maintainer's design rules and page-change steps (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

---

### Task 10: Screenshots, learning log, full check, one held PR

**Files:**
- Modify: `review/tools/capture.mjs` (the `PAGES` list)
- Modify: `docs/learning-log.md`

**Interfaces:**
- Consumes: everything above.
- Produces: one PR, held for the maintainer.

- [ ] **Step 1: `/styleguide` in the captures.** In `capture.mjs`, add to the `PAGES` array, after the `names-open`
entry:

```js
    ["styleguide", "/styleguide", "!!document.querySelector('.sg-measure dd')"],
```

Run: `node review/tools/capture.mjs "$TMPDIR/fleet-captures"` and look at `styleguide-light-1440.png`,
`styleguide-dark-1440.png` and `styleguide-light-900.png`. They are for the PR description. Do not commit them.

- [ ] **Step 2: Learning log.** Append a section to `docs/learning-log.md`, in the style of the 2026-12-06 entries:

```markdown
## 2026-12-07: one canonical set, an inventory page, and a check that holds it (ADR 0091)

What was built: theme tokens as `light-dark()` pairs; the seven contrast failures fixed globally; canonical shared
rules with forceable states; `/styleguide` (demo only) showing every kind in both themes with the open drift cases;
`design-check.mjs` (seven rules, each proven red with `--mutate`); the `fleet-design` skill.
What was learned: <the 3-5 concepts, for example why `light-dark()` resolves per element and needs `color-scheme`;
WCAG 1.4.11 (a fill can be the edge); why a size check must compare at the same viewport width with fluid type>.
Numbers: <design-check run time; findings before and after reconciliation; open drift cases; each failure's ratio
before and after (1.48 → about 6, 1.32 → 3.5, 1.42 → none, 1.04 → over 10, 3.08 → over 10, 3.03 → about 6)>.
Failures along the way: <each failed attempt and what it taught, with numbers (memory: record failures)>.
```

Fill the angle-bracket parts from this run's real numbers; nothing in angle brackets may remain.

- [ ] **Step 3: Full check, once, with nothing else running**

Run: `bash scripts/check.sh 2>&1 | tail -n 30`. Then confirm the summary lines show every stage `ok` (read the
summary, not the exit code of `tail`).
Expected: pre-commit ok, every package's tests ok, review js-check, cleanup-check, bible-check, names-check,
design-check, browser-check and listen-check all `ok`. Then confirm no Edge or demo process is left (list processes
and look; do not kill by name).

- [ ] **Step 4: Commit and ship, held**

```bash
git add review/tools/capture.mjs docs/learning-log.md
git commit -m "$(cat <<'EOF'
docs(review): learning log for the design system foundation; /styleguide in the captures (ADR 0091)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
scripts/ship-pr.sh --hold "feat(review): design system foundation: canonical set, /styleguide, design-check, AA fixes (ADR 0091)" "$(cat <<'EOF'
The foundation of ADR 0091 (Proposed; spec approved 2026-12-07): theme tokens as light-dark() pairs, the seven
contrast failures fixed globally, canonical shared rules, a demo-only /styleguide with the open drift cases,
design-check.mjs in check.sh (each rule proven red), and the fleet-design skill. Page migrations follow, one PR each.

Screenshots: /styleguide light and dark at 1440, light at 900 (attached).

🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01VHms3htQ1a9PkdC83cJRX7
EOF
)"
```

The ADR stays Proposed; the maintainer approves it on the PR.

---

## Self-review (done while writing)

- **Spec coverage:** rules 1-8 (Tasks 3, 4, 7 and the skill); the scale (Task 3); buttons, pills, fields, rows,
  headings, toast, inline status (Tasks 3-5); the colour vocabulary (Task 1 tokens, Task 7 `COLOUR_RULES`); the
  glyph vocabulary (the skill points to the spec; glyph changes on pages are migrations); the inventory with
  `/styleguide` demo-only, one source, forced states, both themes, the narrow toggle and drift (Task 5); the skill
  (Task 9); the size and consistency test with its seven rules, allowlist, stale rule and red proofs (Tasks 6-8);
  migration step 0 and step 1 (all tasks). The verification items map as follows: 404/200 and kinds (Task 5), tokens
  and `--on-conflict` (Tasks 1-2), the browser check and its mutations (Tasks 7-8), the existing checks (Tasks 3, 4
  and 10), the skill trigger (Task 9), the captures (Task 10). Out of scope and said so: page migrations, the frame
  tile, per-page Undo.
- **Placeholders:** none in code steps. The learning-log template's angle brackets are numbers from the run, and
  Step 2 forbids leaving them.
- **Type consistency:** `decls`/`themes`/`contrast` (Task 1) are used in Tasks 2-3. `ToastPlan.step/hideAt` (Task 4)
  are used in review.js. The `Drift` fields and the JSON `{id, selectors, rules}` (Task 5) are read by `collect()`
  and `judge()` (Tasks 6-7). The record fields in Task 6's Interfaces match what `collect()` sets.
  `KINDS`/`CONTROLS`/`EDGED`/`COLOUR_RULES` (Task 6) are passed to `collect()` (Task 7). The markup contract
  (`data-sg-sample`, `data-sg-measure`, `data-canon`, `data-decision`, `.sg-theme.light/.dark`, `#sg-drift`) is the
  same in Tasks 5 and 7.
- **Review Focus:** items 1-2 are in Task 4's js tests, item 3 in Task 7's `themesDiffer` check, items 4-5 in Task
  6's unit tests.
