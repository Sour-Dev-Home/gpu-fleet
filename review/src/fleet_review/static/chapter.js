// fleet-review's chapter view (ADR 0051): the scenes, the acceptance check and every matched line on one time axis,
// drawn as SVG by hand (no library). The payload has no text; a line's script and heard text are fetched one line at
// a time when its panel opens, and every string is set with textContent, never parsed as markup.
"use strict";
const SVG_NS = "http://www.w3.org/2000/svg";
const GOOD = 0.6;
const BAND = 2;
// GOOD is fleet_segment.align.GOOD (a line counts as aligned at or above it); BAND is fleet_review.chapter.BAND
// (frames either way). test_pages.py keeps both equal to their Python sources.
const PAD = 10; // px at both ends of every row, so a border at 0 s is not cut in half
const HEIGHT = { strip: 64, acceptance: 96, alignment: 280, axis: 24 };
const STATE_WORDS = {
  conflict: "conflict", neighbour: "neighbour changed", stale: "stale", low: "low confidence",
  new: "not reviewed", done: "confirmed", muted: "movie, described by hand",
};
const secs = x => x.toFixed(1).replace(/\.0$/, ""); // leftovers.secs
const clock = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;

function svgEl(name, attrs = {}, parent = null) {
  const e = document.createElementNS(SVG_NS, name);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (parent) parent.appendChild(e);
  return e;
}

function titled(e, text) {
  svgEl("title", {}, e).textContent = text; // a tooltip
  return e;
}

// A row's drawing surface: the old SVG and any "nothing here" line go; a new SVG as wide as the row, in px.
function surface(id) {
  const box = document.getElementById(id);
  box.querySelectorAll(":scope > svg, :scope > .row-empty").forEach(n => n.remove());
  const w = Math.max(box.clientWidth, 2 * PAD + 1), h = HEIGHT[id];
  const svg = svgEl("svg", { width: w, height: h, viewBox: `0 0 ${w} ${h}` });
  box.prepend(svg);
  return { svg, w, h };
}

function empty(id, text) {
  const box = document.getElementById(id);
  box.querySelectorAll(":scope > svg, :scope > .row-empty").forEach(n => n.remove());
  const p = document.createElement("p");
  p.className = "row-empty dim"; p.textContent = text;
  box.appendChild(p);
}

async function chapterView() {
  const sec = document.getElementById("chapter");
  if (!sec) return;
  const chapter = encodeURIComponent(sec.dataset.chapter);
  let data;
  try { // a failed request or a body that is not JSON says so, rather than leaving the rows blank
    const r = await fetch(`/api/chapter/${chapter}`);
    if (!r.ok) throw new Error(String(r.status));
    data = await r.json();
  } catch (e) {
    toast(`could not load the chapter: ${e.message}`, true);
    return;
  }
  // The run dots (ADR 0069): one per job type on each scene block (run-plan.js). Without them the strip is drawn
  // as before.
  let runs = { types: [], scenes: {} };
  try {
    const rr = await fetch(`/api/chapter/${chapter}/runs`);
    if (rr.ok) runs = await rr.json();
  } catch { /* no dots */ }
  const full = [0, Math.max(data.duration, 1)]; // never a zero span, even for an empty chapter
  let view = full.slice();
  let w = 1; // the rows' width in px, set by each draw
  const x = t => PAD + (t - view[0]) / (view[1] - view[0]) * (w - 2 * PAD);
  const clampX = px => Math.min(Math.max(px, PAD), w - PAD);
  const inView = (a, b) => b >= view[0] && a <= view[1];
  const byTime = data.lines.slice().sort((a, b) => a.t - b.t || a.order - b.order);
  let visible = [], selectedKey = null, panelKey = null;
  const keyOf = l => `${l.event}:${l.order}`; // a line is its game event plus its order (order may repeat)

  const notes = document.getElementById("notes");
  for (const n of data.notes) {
    const p = document.createElement("p");
    p.className = "note"; p.textContent = n;
    notes.appendChild(p);
  }

  // Choice marks (spec open question 1): per scene, the lines that lead to a choice (typed event:order keys, so an
  // unvoiced line with no dot can be listed) or that the scene has none; clearing both makes it unmarked again.
  // Each change posts the scene's whole mark. `refreshers` redraw every control that shows a scene's mark.
  const markOf = scene => data.choices[scene] || { keys: [], none: false };
  const refreshers = new Map();
  async function saveChoice(scene, keys, none) {
    try {
      await post(`/api/chapter/${chapter}/choices`, { scene, keys, none });
      data.choices[scene] = { keys: [...new Set(keys)].sort(), none };
      toast("choice marks saved");
    } catch (e) { toast(`could not save the choice marks: ${e.message}`, true); }
    refreshers.get(scene)?.();
    if (choiceLine && choiceLine.scene === scene) showChoice();
  }
  function sceneChoiceControls(sc) {
    const wrap = document.createElement("span");
    wrap.className = "choice-marks";
    const noneBox = document.createElement("input");
    noneBox.type = "checkbox";
    const noneLabel = document.createElement("label");
    noneLabel.append(noneBox, " No choices");
    const keysIn = document.createElement("input");
    keysIn.type = "text";
    keysIn.setAttribute("aria-label", `Choice lines of ${sc.scene} (event:order, comma separated)`);
    keysIn.placeholder = "choice lines: event:order, …";
    const save = document.createElement("button");
    save.type = "button"; save.textContent = "Save choice lines";
    wrap.append(noneLabel, keysIn, save);
    const show = () => {
      const m = markOf(sc.scene);
      noneBox.checked = m.none; keysIn.disabled = m.none; save.disabled = m.none;
      keysIn.value = m.keys.join(", ");
    };
    refreshers.set(sc.scene, show);
    show();
    noneBox.addEventListener("change", () => saveChoice(sc.scene, [], noneBox.checked));
    save.addEventListener("click", () =>
      saveChoice(sc.scene, keysIn.value.split(",").map(s => s.trim()).filter(Boolean), false));
    return wrap;
  }

  // One text row per scene (the strip's blocks are small): its review page, its listening room, its choice marks.
  const list = document.getElementById("scene-list");
  for (const sc of data.scenes) {
    const li = document.createElement("li"), name = encodeURIComponent(sc.scene);
    const open = document.createElement("a"), listen = document.createElement("a");
    open.href = `/scene/${name}`; open.textContent = sc.scene;
    listen.href = `/scene/${name}/listen`; listen.textContent = "Listen";
    listen.setAttribute("aria-label", `Listen to ${sc.scene}`);
    // the pills every page uses (final review M5): stale borders need the maintainer, as their own kind
    const kind = sc.state === "done" || sc.state === "muted" ? "ok" : sc.state === "conflict" ? "bad"
      : sc.state === "stale" ? "stale" : "todo";
    const pill = document.createElement("span");
    pill.className = `pill ${kind}`; pill.textContent = STATE_WORDS[sc.state] || sc.state;
    const choices = document.createElement("span");
    choices.className = "choices-cell";
    const m = markOf(sc.scene);
    const marked = m.none || m.keys.length > 0;
    const opener = document.createElement("button");
    opener.type = "button"; opener.className = "btn";
    if (marked) {
      choices.textContent = m.none ? "none " : `${m.keys.length} choice${m.keys.length === 1 ? "" : "s"} `;
      opener.textContent = "Edit";
      opener.setAttribute("aria-label", `Edit the choice marks of ${sc.scene}`);
    } else opener.textContent = "Mark choices";
    // the same inputs as before, inline in this row; a marked row keeps its way back in
    opener.addEventListener("click", () => choices.replaceChildren(sceneChoiceControls(sc)));
    choices.append(opener);
    const lineCount = document.createElement("span");
    lineCount.className = "num";
    lineCount.textContent = String(data.lines.filter(l => l.scene === sc.scene).length);
    const history = document.createElement("a");
    history.href = `/history/${name}`; history.textContent = "History";
    history.setAttribute("aria-label", `History of ${sc.scene}`);
    const links = document.createElement("span");
    links.className = "row-links";
    links.append(listen, history);
    li.append(open, pill, lineCount, choices, links);
    list.appendChild(li);
  }

  function drawStrip() {
    const s = surface("strip"); w = s.w;
    // a leftover is hatched (the pattern's strokes come from CSS tokens); a skipped stretch is a muted block
    const hatch = svgEl("pattern", { id: "leftover-hatch", width: 6, height: 6, patternUnits: "userSpaceOnUse",
                                     patternTransform: "rotate(45)" }, svgEl("defs", {}, s.svg));
    svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 6 }, hatch);
    // every block in story order (fix wave 7): the links are tabbed through in the order they are drawn
    const blocks = [...data.leftovers.map(lo => ({ t: lo.start, k: 0, draw: () => drawLeftover(lo) })),
                    ...data.skipped.map(sk => ({ t: sk.start, k: 1, draw: () => drawSkipped(sk) })),
                    ...data.scenes.map(sc => ({ t: sc.start, k: 2, draw: () => drawScene(sc) }))]
      .sort((p, q) => p.t - q.t || p.k - q.k);
    for (const blk of blocks) blk.draw();
    function drawLeftover(lo) {
      if (!inView(lo.start, lo.end)) return;
      const a = svgEl("a", { href: lo.url, class: "block",
                             "aria-label": `leftover, ${secs(lo.end - lo.start)} s in no scene` }, s.svg);
      const x0 = clampX(x(lo.start)), x1 = clampX(x(lo.end));
      titled(svgEl("rect", { class: "fill leftover", x: x0 + 1.5, y: 4, width: Math.max(x1 - x0 - 4, 1),
                             height: 34, rx: 3 }, a), `leftover · ${secs(lo.end - lo.start)} s in no scene`);
    }
    function drawSkipped(sk) {
      if (!inView(sk.start, sk.end)) return;
      const a = svgEl("a", { href: `/history/${encodeURIComponent(sk.id)}`, class: "block",
                             "aria-label": `${sk.id}: skipped, nothing to describe` }, s.svg);
      const x0 = clampX(x(sk.start)), x1 = clampX(x(sk.end));
      titled(svgEl("rect", { class: "fill skipped", x: x0 + 1.5, y: 4, width: Math.max(x1 - x0 - 4, 1),
                             height: 34, rx: 3 }, a), `${sk.id} · skipped, nothing to describe`);
    }
    function drawScene(sc) {
      if (!inView(sc.start, sc.end)) return;
      const a = svgEl("a", { href: `/scene/${encodeURIComponent(sc.scene)}`, class: "block",
                             "aria-label": `${sc.scene}: ${STATE_WORDS[sc.state] || sc.state}` }, s.svg);
      const x0 = clampX(x(sc.start)), x1 = clampX(x(sc.end));
      // inset by half the widest stroke (a problem's 2 px) on each side, so two outlines never touch (UI review M-8)
      titled(svgEl("rect", { class: `fill ${sc.state}`, x: x0 + 1.5, y: 4, width: Math.max(x1 - x0 - 4, 1),
                             height: 34, rx: 3 }, a), `${sc.scene} · ${sc.reason}`);
      for (const d of RunPlan.dots(runs, sc.scene))
        titled(svgEl("circle", { class: d.cls, cx: x0 + 8 + 9 * d.k, cy: 13, r: 3.5 }, a), d.title);
      // the scene the page's primary opens next gets the accent focus ring (ADR 0083)
      if (sc.scene === sec.dataset.next)
        svgEl("rect", { class: "ring", x: x0 - 2, y: 2, width: Math.max(x1 - x0 + 3, 3), height: 38, rx: 5 }, s.svg);
      for (const c of sc.cuts) if (c >= view[0] && c <= view[1])
        titled(svgEl("line", { class: "tick-cut", x1: x(c), x2: x(c), y1: 42, y2: 52 }, s.svg), "cut");
      for (const ev of sc.events) if (ev.t >= view[0] && ev.t <= view[1])
        titled(svgEl("line", { class: "tick-evt", x1: x(ev.t), x2: x(ev.t), y1: 42, y2: 60 }, s.svg),
               `game event ${ev.code}`);
    }
  }

  function drawAcceptance() {
    if (data.acceptance === null) {
      empty("acceptance", "No report.json from a segmenter run on this video yet.");
      return;
    }
    const s = surface("acceptance"), mid = s.h / 2; w = s.w;
    const most = Math.max(BAND * 3,
      ...data.acceptance.flatMap(a => [Math.abs(a.start_frames), Math.abs(a.end_frames)]));
    const k = (mid - 6) / most; // px per frame
    titled(svgEl("rect", { class: "band", x: PAD, y: mid - BAND * k, width: w - 2 * PAD, height: 2 * BAND * k }, s.svg),
           `±${BAND} frames: the acceptance band`);
    svgEl("line", { class: "zero", x1: PAD, x2: w - PAD, y1: mid, y2: mid }, s.svg);
    const scenes = new Map(data.scenes.map(sc => [sc.scene, sc]));
    for (const a of data.acceptance) {
      const sc = scenes.get(a.scene);
      if (!sc) continue;
      for (const [which, t, f, out] of [["start", sc.start, a.start_frames, a.start_out],
                                        ["end", sc.end, a.end_frames, a.end_out]]) {
        if (t < view[0] || t > view[1]) continue;
        const hgt = Math.max(Math.abs(f) * k, 2);
        titled(svgEl("rect", { class: out ? "mark out" : "mark", "data-scene": a.scene, "data-which": which,
                               x: x(t) - 3, y: f > 0 ? mid - hgt : (f < 0 ? mid : mid - 1), width: 6, height: hgt },
                     s.svg),
               `${a.scene} ${which}: ${f > 0 ? "+" : ""}${f} frames`);
      }
    }
  }

  function drawAlignment() {
    if (!data.lines.length) {
      visible = [];
      empty("alignment", "No matched lines from a segmenter run yet.");
      return;
    }
    const s = surface("alignment"); w = s.w;
    const orders = data.lines.map(l => l.order);
    const lo = Math.min(...orders), hi = Math.max(...orders);
    const y = o => s.h - PAD - (hi === lo ? 0.5 : (o - lo) / (hi - lo)) * (s.h - 2 * PAD);
    for (const sc of data.scenes) if (inView(sc.start, sc.end)) {
      const x0 = clampX(x(sc.start)), x1 = clampX(x(sc.end));
      svgEl("rect", { class: "scene-band", x: x0, y: PAD / 2, width: Math.max(x1 - x0 - 1, 1), height: s.h - PAD },
            s.svg);
    }
    visible = byTime.filter(l => l.t >= view[0] && l.t <= view[1]);
    visible.forEach((l, i) => titled(svgEl("circle", {
      class: `dot ${l.score >= GOOD ? "good" : "weak"}${keyOf(l) === selectedKey ? " sel" : ""}`,
      cx: x(l.t), cy: y(l.order), r: 5, "data-order": l.order, "data-i": i }, s.svg),
      `line ${l.order} · ${l.scene} · score ${l.score.toFixed(2)}`));
  }

  function drawAxis() {
    const s = surface("axis"); w = s.w;
    const span = view[1] - view[0], fmt = span < 60 ? (t => `${t.toFixed(1)} s`) : clock;
    for (let i = 0; i <= 5; i++) {
      const t = view[0] + span * i / 5;
      svgEl("text", { x: x(t), y: 16, "text-anchor": i === 0 ? "start" : i === 5 ? "end" : "middle" }, s.svg)
        .textContent = fmt(t);
    }
    document.getElementById("axis-range").textContent = `${clock(view[0])} – ${clock(view[1])}`;
    const whole = document.getElementById("whole"), why = document.getElementById("whole-why");
    whole.disabled = view[0] === full[0] && view[1] === full[1];
    // rule 3 (ADR 0091): the reason only while disabled (emptied too: a hidden line still describes)
    why.hidden = !whole.disabled;
    why.textContent = whole.disabled ? "Not zoomed" : "";
  }

  function draw() { drawStrip(); drawAcceptance(); drawAlignment(); drawAxis(); }

  // The side panel: numbers from the payload at once, the two texts from one request for this line only.
  const panel = document.getElementById("panel");
  const set = (id, text) => { document.getElementById(id).textContent = text; };
  // The panel's per-line choice checkbox; the scene-level marks live in the scene list (sceneChoiceControls).
  const lineBox = document.createElement("input");
  lineBox.type = "checkbox"; lineBox.id = "p-choice-line";
  const lineLabel = document.createElement("label");
  lineLabel.append(lineBox, " This line leads to a choice");
  panel.appendChild(lineLabel);
  let choiceLine = null;
  function showChoice() {
    const m = markOf(choiceLine.scene);
    lineBox.checked = m.keys.includes(keyOf(choiceLine));
    lineBox.disabled = m.none;
  }
  lineBox.addEventListener("change", () => {
    const k = keyOf(choiceLine), keys = markOf(choiceLine.scene).keys.filter(x => x !== k);
    saveChoice(choiceLine.scene, lineBox.checked ? [...keys, k] : keys, false);
  });

  async function openPanel(l) {
    panelKey = keyOf(l);
    panel.hidden = false;
    choiceLine = l; showChoice();
    set("p-order", String(l.order)); set("p-scene", l.scene); set("p-score", l.score.toFixed(2));
    set("p-time", `${l.t.toFixed(3)} s (${clock(l.t)})`);
    set("p-script", "loading…"); set("p-heard", "loading…");
    const img = document.getElementById("p-frame");
    img.src = `/media/${encodeURIComponent(l.scene)}/frame?t=${l.t.toFixed(3)}`;
    img.alt = `frame at ${l.t.toFixed(1)} s`;
    document.getElementById("p-open").href = `/scene/${encodeURIComponent(l.scene)}?at=${l.t.toFixed(3)}`;
    document.getElementById("p-listen").href = `/scene/${encodeURIComponent(l.scene)}/listen`;
    let d;
    try {
      const res = await fetch(`/api/chapter/${chapter}/line/${encodeURIComponent(l.event)}/${l.order}`);
      if (!res.ok) throw new Error(String(res.status));
      d = await res.json();
    } catch (e) {
      if (panelKey === keyOf(l)) { set("p-script", `could not load the line (${e.message})`); set("p-heard", ""); }
      return;
    }
    if (panelKey !== keyOf(l)) return; // a later click won
    set("p-script", d.script ?? (sec.dataset.table === "1" ? "not in the script table"
                                                           : "start fleet-review with --table to see the script line"));
    set("p-heard", d.heard ?? "no heard text for this line (heard.json is missing or from another video)");
  }

  // The plot is one tab stop; the arrow keys move between the visible dots in time order, Enter opens one.
  const plot = document.getElementById("alignment"), say = document.getElementById("selection");
  const current = () => visible.findIndex(l => keyOf(l) === selectedKey);
  function select(i, open) {
    if (!visible.length) return;
    const l = visible[Math.min(Math.max(i, 0), visible.length - 1)];
    selectedKey = keyOf(l);
    plot.querySelectorAll("circle.dot").forEach(c => c.classList.toggle("sel", +c.dataset.i === visible.indexOf(l)));
    say.textContent = `line ${l.order}, scene ${l.scene}, score ${l.score.toFixed(2)}, at ${clock(l.t)}`;
    if (open) openPanel(l);
  }
  plot.addEventListener("focus", () => { if (current() < 0) select(0, false); });
  plot.addEventListener("keydown", e => {
    const i = current();
    if (e.key === "ArrowRight") select(i + 1, false);
    else if (e.key === "ArrowLeft") select(i - 1, false);
    else if (e.key === "Enter" && i >= 0) openPanel(visible[i]);
    else return;
    e.preventDefault();
  });
  plot.addEventListener("click", e => {
    const c = e.target.closest("circle.dot");
    if (!c) return;
    plot.focus({ preventScroll: true });
    select(+c.dataset.i, true);
  });

  // Drag across the strip to zoom every row; a press without a drag is a click on the block's link.
  const strip = document.getElementById("strip"), zoomBand = document.getElementById("zoom-band");
  let drag = null, swallowClick = false;
  strip.addEventListener("dragstart", e => e.preventDefault()); // blocks are links: never drag a link
  strip.addEventListener("mousedown", e => {
    if (e.button !== 0) return;
    e.preventDefault(); // no text selection while dragging
    drag = { x0: e.clientX, left: strip.getBoundingClientRect().left };
  });
  window.addEventListener("mousemove", e => {
    if (!drag) return;
    const a = clampX(Math.min(drag.x0, e.clientX) - drag.left), b = clampX(Math.max(drag.x0, e.clientX) - drag.left);
    zoomBand.hidden = false;
    zoomBand.style.left = `${a}px`; zoomBand.style.width = `${b - a}px`;
  });
  window.addEventListener("mouseup", e => {
    if (!drag) return;
    const { x0, left } = drag;
    drag = null; zoomBand.hidden = true;
    if (Math.abs(e.clientX - x0) < 5) return;
    swallowClick = true; setTimeout(() => { swallowClick = false; }, 0);
    const t = px => view[0] + (clampX(px - left) - PAD) / (w - 2 * PAD) * (view[1] - view[0]);
    const a = t(Math.min(x0, e.clientX)), b = t(Math.max(x0, e.clientX));
    if (b - a >= 0.5) { view = [a, b]; draw(); }
  });
  strip.addEventListener("click", e => { if (swallowClick) e.preventDefault(); }, true);
  document.getElementById("whole").addEventListener("click", () => { view = full.slice(); draw(); });
  draw();
  // Redraw when the rows change width: a window resize, or the panel opening and taking its grid column (the SVGs
  // are drawn in px, so they would otherwise run under the panel).
  let drawnFor = strip.clientWidth;
  new ResizeObserver(() => {
    if (strip.clientWidth !== drawnFor) { drawnFor = strip.clientWidth; draw(); }
  }).observe(strip);
}

chapterView();
