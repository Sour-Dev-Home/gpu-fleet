// The design system's rendered-page check (ADR 0091): every route the census reached, at 1440 and 900, light and
// dark, under prefers-reduced-motion: reduce, against the canonical set /styleguide shows. Fails on a size off its
// kind, a colour outside its meaning, a second primary, a disabled control without its reason, a pre-selected
// decision, motion, low contrast, or a Keep circle off --fleet-head/--fleet-stage or not instant. An element an open
// styleguide.DRIFT case names is reported as DRIFT, and a case whose selectors match nothing on any page, or that
// excused nothing, fails as stale. The rules are design-rules.mjs (unit-checked in js-check.mjs).
//   node review/tools/design-check.mjs                 (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
//   node review/tools/design-check.mjs --mutate NAME   (proves one rule red on /styleguide; NAME in MUTATIONS)
import { existsSync, readFileSync, unlinkSync } from "node:fs";
import { join } from "node:path";
import { click, demoFolder, sleep, startDemo, startEdge } from "./cdp.mjs";
import { LONG, writeLongScene } from "./long-scene.mjs";
import { CIRCLE, COLOUR_RULES, CONTROLS, EDGED, KINDS, contrast, findings, judge, luminance, over, parseColor, stripUserAction }
  from "./design-rules.mjs";

// one per rule; each must make the check fail (ADR 0091's red proofs)
const MUTATIONS = {
  size: "document.head.insertAdjacentHTML('beforeend', '<style>.sg-theme.dark .btn:not(.p){min-height:36px!important;height:36px!important}</style>')",
  colour: "document.head.insertAdjacentHTML('beforeend', '<style>.sg-theme.light .seg > button{background:var(--accent)!important}</style>')",
  primary: "{ const b = document.querySelector('.sg-theme.light [data-canon] .btn.p'); document.querySelector('.phead .primary').append(b.cloneNode(true), b.cloneNode(true)); }",
  disabled: "document.querySelector('.sg-theme.light [disabled][aria-describedby]').removeAttribute('aria-describedby')",
  preselect: "document.querySelector('.sg-theme.light [data-decision] button').setAttribute('aria-pressed', 'true')",
  motion: "document.head.insertAdjacentHTML('beforeend', '<style>@keyframes sg-x{to{opacity:.5}} .pill{animation:sg-x 1s infinite}</style>')",
  contrast: "document.head.insertAdjacentHTML('beforeend', '<style>.stage button{border-color:var(--fleet-line)!important}</style>')",
  themes: "document.head.insertAdjacentHTML('beforeend', '<style>.sg-theme.dark{color-scheme:light!important}</style>')",
  circle: "document.head.insertAdjacentHTML('beforeend', '<style>.gp-ink{stroke:var(--accent)!important}</style>')",
};
const V = "document.getElementById('video')";
// not waited for: a loading=lazy image below the viewport (it never loads without scrolling) and one with no src yet
// (the lightbox's image, filled when it opens)
const images = "[...document.images].every(i => !i.offsetParent || (i.loading === 'lazy' && i.getBoundingClientRect().top >= innerHeight) || !i.currentSrc || (i.complete && i.naturalWidth > 0))";
// [path, ready, what to open first]; /styleguide first: it gives the canonical sizes and the drift list
const ROUTES = [
  ["/styleguide", "!!document.querySelector('.sg-measure dd')"],
  ["/", "true"],
  ["/?view=all", "!!document.querySelector('.qlist')"],
  ["/scene/d1-s006", `${V}.readyState >= 2`],
  ["/scene/d1-s002", `${V}.readyState >= 2 && ${images}`],
  ["/scene/d1-s007", `${V}.readyState >= 2`],
  ["/chapter/d1", "!!document.querySelector('#scene-list li.srow') && !!document.getElementById('p-title')", "line panel"],
  ["/chapter/d1/bible", `document.querySelectorAll('figure.tile').length >= 1 && ${images}`, "lightbox"],
  ["/scene/d1-s003/pass2", `!!document.getElementById('save-review') && ${images}`],
  [`/scene/${LONG}/pass2`, `!!document.getElementById('save-review') && ${V}.readyState >= 2 && ${images}`],
  ["/scene/d1-s003/listen", `document.getElementById('listen').dataset.ready === '1' && ${V}.readyState >= 2`],
  ["/scene/d1-s001/edit", `document.getElementById('edit')?.dataset.ready === '1' && ${V}.readyState >= 2`, "editor draft"],
  ["/history/d1-s003", "true"],
  ["/leftover/d1/128.000-136.000", `${V}.readyState >= 2`],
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
  const driftSample = el => !!el.closest("[data-sg-sample]") && !el.closest(".sg-theme");
  // the cases whose selectors, without their user-action states, match any element here (stale detection, judge())
  const matched = DRIFT.filter(d => d.selectors.some(s => {
    try { return [...document.querySelectorAll(stripUserAction(s))].some(el => !driftSample(el)); } catch { return false; }
  })).map(d => d.id);
  const driftOf = el => DRIFT.filter(d => d.selectors.some(s => { try { return el.matches(s); } catch { return false; } }))
    .map(d => ({ id: d.id, rules: d.rules }));
  const kindOf = el => (o.KINDS.find(([, s]) => el.matches(s)) || [null])[0];
  // the colour behind: the fills from `start` up to the first opaque one, composited; null over a background image
  // colours parseColor cannot read (color(srgb ...), color-mix) skip their contrast check; count them so that shows
  const unparsed = { n: 0, examples: [] };
  const pc = s => {
    const c = parseColor(s);
    if (!c && s) { unparsed.n++; if (unparsed.examples.length < 3 && !unparsed.examples.includes(s)) unparsed.examples.push(s); }
    return c;
  };
  const backdropFrom = start => {
    const layers = [];
    for (let e = start; e; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.backgroundImage !== "none") return null;
      const c = pc(cs.backgroundColor);
      if (c && c[3] > 0) { layers.push(c); if (c[3] >= 1) break; }
    }
    let base = [255, 255, 255, 1];
    for (const c of layers.reverse()) base = over(c, base);
    return base;
  };
  const probe = document.body.appendChild(document.createElement("i")), tok = {};
  for (const t of new Set([...o.COLOUR_RULES.map(r => r.token), ...Object.values(o.CIRCLE.tokens)])) {
    probe.style.color = `var(--${t})`; tok[t] = getComputedStyle(probe).color;
  }
  probe.remove();
  const records = [];
  for (const el of document.body.querySelectorAll("*")) {
    if (el.closest("script, style, template") || !vis(el)) continue;
    // the drift section's samples sit outside any .sg-theme: today's markup is non-canonical on purpose, and judging it would keep a case from ever going stale
    if (driftSample(el)) continue;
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
      // a saved answer from the server (data-saved) is not a pre-selection
      rec.preset = !!el.querySelector(":is([aria-pressed=true], :checked, [aria-checked=true], [aria-selected=true]):not([data-saved])");
      keep = true;
    }
    const moving = `${cs.transitionDuration},${cs.animationDuration}`.split(",").some(x => parseFloat(x) > 0);
    if (moving || (cs.animationName !== "none" && cs.animationIterationCount === "infinite")) {
      rec.motion = `transition ${cs.transitionDuration}; animation ${cs.animationName} ${cs.animationDuration} ${cs.animationIterationCount}`;
      keep = true;
    }
    if (el.matches(`${o.CIRCLE.sel} ${o.CIRCLE.ink}`)) { // the Keep circle, drawn (an undrawn one is not visible)
      const halo = el.parentElement.querySelector(o.CIRCLE.halo);
      rec.circle = { ink: cs.stroke, halo: halo ? getComputedStyle(halo).stroke : "none", dur: cs.transitionDuration,
                     want: { ink: tok[o.CIRCLE.tokens.ink], halo: tok[o.CIRCLE.tokens.halo] } };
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
      const bg = backdropFrom(el), fg = pc(cs.color);
      if (bg && fg) {
        const f = over([fg[0], fg[1], fg[2], fg[3] * opacityOf(el)], bg);
        rec.textRatio = Math.round(contrast(f, bg) * 100) / 100;
        keep = true;
      }
    }
    if (el.matches(o.EDGED) && !inactive) {
      const outside = backdropFrom(el.parentElement);
      const side = parseFloat(cs.borderTopWidth) ? "Top" : parseFloat(cs.borderRightWidth) ? "Right" : null;
      const edge = side ? pc(cs[`border${side}Color`]) : null, fill = pc(cs.backgroundColor);
      const ratios = [edge, fill].filter(c => outside && c && c[3] > 0).map(c => contrast(over(c, outside), outside));
      if (ratios.length) { rec.edgeRatio = Math.round(Math.max(...ratios) * 100) / 100; keep = true; }
    }
    if (keep) records.push(rec);
  }
  // the inventory's dark column must resolve the dark tokens (light-dark(), ADR 0091)
  const l = document.querySelector(".sg-theme.light"), d = document.querySelector(".sg-theme.dark");
  const themesDiffer = !!l && !!d && getComputedStyle(l).backgroundColor !== getComputedStyle(d).backgroundColor;
  return { records, drift: DRIFT, matched, themesDiffer, unparsed };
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
// A JSON literal safe to splice into page code: escapes characters that could end a script or a line.
const ESC = { "<": "\\u003C", ">": "\\u003E", "/": "\\u002F", "\u{2028}": "\\u2028", "\u{2029}": "\\u2029" };
const lit = s => JSON.stringify(s).replace(/[<>/\u{2028}\u{2029}]/gu, c => ESC[c]);
const LIB = [parseColor, over, luminance, contrast, stripUserAction].map(f => f.toString()).join("\n");

let demo, b;
try {
  demo = await startDemo("fleet-review-design-check");
  const v1 = join(demoFolder("fleet-review-design-check"), "d1-s001", "pass2-draft.json");
  if (existsSync(v1) && !JSON.parse(readFileSync(v1, "utf8")).schema) unlinkSync(v1); // the editor opens v2 only
  writeLongScene(demoFolder("fleet-review-design-check")); // 30 texts, one with 16 shots (ADR 0107)
  b = await startEdge({ width: 1440, height: 900 });
  // both features in one call: setEmulatedMedia replaces the whole set
  const media = dark => b.send("Emulation.setEmulatedMedia", { features: [
    { name: "prefers-color-scheme", value: dark ? "dark" : "light" }, { name: "prefers-reduced-motion", value: "reduce" }] });
  const OPEN = {
    "line panel": async () => { // the plot draws when its closed Timing details fold opens (ADR 0093)
      await click(b, "#timing > summary");
      await b.until("document.querySelectorAll('#alignment circle.dot').length > 0", 5000);
      await click(b, "#alignment circle.dot[data-order='4']");
      await b.until("document.getElementById('p-heard') && document.getElementById('p-heard').textContent !== 'loading…'", 60000);
    },
    lightbox: async () => {
      await click(b, "figure.tile button.thumb");
      await b.until("document.getElementById('lightbox').open", 5000);
    },
    "editor draft": async () => { // the editor on d1-s001: the first visit starts a draft from the failed answer
      if (await b.js("!document.getElementById('start').hidden")) {
        await click(b, "#start-failed");
        await b.until("document.querySelectorAll('#entries > li').length === 4", 10000);
      }
    },
    "open row": async () => {
      await click(b, "article.nrow .open-row");
      await b.until("!!document.querySelector('article.nrow.open')", 5000);
    },
  };
  await b.go(demo.login);
  const routes = mutate ? ROUTES.slice(0, 1) : ROUTES;
  const records = [], canon = {};
  const unparsed = { n: 0, examples: [] }, matched = new Set();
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
        const opts = { page, width, drift, colourCheck: !dark, KINDS, CONTROLS, EDGED, COLOUR_RULES, CIRCLE };
        const got = await b.js(`(() => { ${LIB}\nreturn (${collect.toString()})(${lit(opts)}); })()`);
        records.push(...got.records);
        for (const id of got.matched) matched.add(id);
        unparsed.n += got.unparsed.n;
        for (const x of got.unparsed.examples) if (unparsed.examples.length < 3 && !unparsed.examples.includes(x)) unparsed.examples.push(x);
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
  const j = judge(findings(records, canon), drift, matched);
  // one line per rule and element path, with the first page it showed on and how many it showed on
  const fails = new Map();
  for (const f of j.fails) {
    const k = `${f.rule} ${f.sel}`;
    fails.set(k, { ...(fails.get(k) || f), n: (fails.get(k)?.n || 0) + 1 });
  }
  for (const [k, f] of fails) check(k, false, `${f.got} (first on ${f.page}; ${f.n} time(s))`);
  const tally = new Map();
  for (const d of j.drifts) tally.set(d.id, (tally.get(d.id) || 0) + 1);
  for (const [id, n] of [...tally].sort()) results.push(`DRIFT ${id}: ${n} finding(s)`);
  if (!mutate) for (const s of j.stale) check(`DRIFT ${s.id} is stale`, false, `${s.why}: delete it from styleguide.DRIFT`);
  if (unparsed.n) results.push(`NOTE ${unparsed.n} colours not parsed (their contrast check was skipped), e.g. ${unparsed.examples.join(" | ")}`);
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
