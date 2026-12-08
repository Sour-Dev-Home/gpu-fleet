// The design check's rules (ADR 0091; spec "The size and consistency test"), pure so js-check.mjs can test them.
// design-check.mjs gathers the records in the browser and calls findings() and judge(). No npm packages.
export const RULES = ["size", "colour", "primary", "disabled", "preselect", "motion", "contrast"];

// a control's canonical kind by selector, most specific first; a control matching none has no canonical kind
export const KINDS = [
  ["primary", ".btn.p, button.p"],
  ["segment", ".seg > button"], // before stage-button: a segmented control on the stage is still a segment
  ["image-button", "button.thumb"], // before stage-button: a frame tile's image sits on the stage
  ["stage-button", ".stage button"],
  ["link-button", ".linkish"],
  ["field-large", ".field-large"],
  ["row-button", ".rowbtn"], // a whole list row as one 44px target (ADR 0093 amends 0091 rule 10)
  ["strip-block", ".cstrip .sb"], // a chart mark on the chapter strip: judged on colour and edge, not sized (ADR 0093)
  ["secondary", ".btn, button"],
  ["field", "input:is([type=text], [type=search], [type=number], :not([type])), select, textarea"],
  ["native", "input:is([type=checkbox], [type=radio], [type=range])"],
  ["pill", ".pill"],
  ["keep-circle", ".gp"], // not a control: judged on colour and motion (circleFindings), so not in SIZED
];
export const SIZED = ["primary", "stage-button", "segment", "row-button", "secondary", "field", "field-large", "pill"];
export const CONTROLS = "button, input:not([type=hidden]), select, textarea, [role=button], .btn";
// what has an edge to judge at 3:1: controls (not image buttons, natives or disabled ones), segments, a frame tile's
// frame (a kept one has no edge: the circle is its cue)
export const EDGED = "button:not(.thumb), button.view-large, a.btn, input:not([type=hidden], [type=checkbox], [type=radio], [type=range]), "
  + "select, textarea, [role=button], .seg, figure.tile .tframe";
// the Keep circle (ADR 0092): ink --fleet-head over a --fleet-stage halo, drawn in --dur
export const CIRCLE = { sel: ".gp", ink: ".gp-ink", halo: ".gp-halo", tokens: { ink: "fleet-head", halo: "fleet-stage" } };

// the colour table as data (spec "The colour vocabulary"): a token on these properties only where `allow` matches.
// Checked in the light theme only: there every token is a distinct colour (in dark, --accent equals --fleet-scene).
export const COLOUR_RULES = [
  { token: "accent", props: ["background-color"], allow: ".btn.p, button.p, .brand" },
  { token: "accent", props: ["color"], allow: "a, a *, .linkish, .brand" },
  // the work card that holds the next action: a card marked `needs`, the names card while no table row is open, else
  // the open row still to decide (ADR 0093 Names 2)
  { token: "accent", props: ["border-top-color"], allow: ".btn.p, button.p, .card-rule.needs, .work:not(:has(.nrow.open)) > .ncard, .nrow.open[data-group='card']" },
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
// the Keep circle: collect() records `circle: { ink, halo, dur, want: { ink, halo } }` for each visible ink path
// (computed colours; `want` the CIRCLE tokens resolved there). The check runs under reduced motion, so any drawing
// time is motion.
export function circleFindings(records) {
  const out = [];
  for (const r of records) {
    const c = r.circle;
    if (!c) continue;
    if (c.ink !== c.want.ink) out.push({ rule: "colour", ...ref(r), got: `keep circle ink ${c.ink} (want --fleet-head, ${c.want.ink})` });
    if (c.halo !== c.want.halo) out.push({ rule: "colour", ...ref(r), got: `keep circle halo ${c.halo} (want --fleet-stage, ${c.want.halo})` });
    if (String(c.dur).split(",").some(x => parseFloat(x) > 0)) out.push({ rule: "motion", ...ref(r), got: `keep circle draws in ${c.dur}` });
  }
  return out;
}
export function findings(records, canon) {
  return [...sizeFindings(records, canon), ...colourFindings(records), ...primaryFindings(records),
          ...disabledFindings(records), ...preselectFindings(records), ...motionFindings(records),
          ...contrastFindings(records), ...circleFindings(records)];
}
// A selector without its user-action states (:hover, :focus, :focus-visible, :active), so a drift case written for
// a hover still finds the element it styles; a bare state becomes `*`. Sent into the page with collect().
export function stripUserAction(sel) {
  return sel.replace(/:(?:hover|focus-visible|focus|active)(?![\w-])/g, (m, i, s) => (i === 0 || /[\s>+~(,]/.test(s[i - 1]) ? "*" : ""));
}
// findings: fails (no open drift case excuses them), drifts (excused, with the case id) and stale, { id, why }: a case
// with selectors none of which matched an element on any page (`matched`: the ids that did), or a checked case that
// excused nothing. Either way the drift is gone, so the case must go too. A case with no selectors is never stale.
export function judge(found, drift, matched) {
  const fails = [], drifts = [], used = new Set(), hit = new Set(matched);
  for (const f of found) {
    const d = (f.drift || []).find(x => x.rules.includes(f.rule));
    if (d) { drifts.push({ ...f, id: d.id }); used.add(d.id); } else fails.push(f);
  }
  const stale = [];
  for (const d of drift) {
    if (d.selectors.length && !hit.has(d.id)) stale.push({ id: d.id, why: "its selectors matched nothing on any page" });
    else if (d.rules.length && !used.has(d.id)) stale.push({ id: d.id, why: "it excused nothing" });
  }
  return { fails, drifts, stale };
}
