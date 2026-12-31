// fleet-review's chapter view (ADR 0051, 0093): the strip, the scenes in story order and one detail panel for the
// selection (a scene, a leftover, a skipped stretch or a line). chapter-plan.js holds the words, ranges, hash and
// anchors; this file does the DOM. The payload carries each line's script text (ADR 0093), never heard text: a line's
// view fetches its script and heard text one line at a time when it opens, and every string is set with textContent,
// never parsed as markup.
"use strict";
const GOOD = 0.6;
const BAND = 2;
// GOOD is fleet_segment.align.GOOD (a line counts as aligned at or above it; below it the panel says "weak match").
// BAND is fleet_review.chapter.BAND: the acceptance band in frames either way that sets a report row's start_out and
// end_out, which ChapterPlan.acceptanceNote words as the scene's note. test_pages.py keeps both equal to Python.

async function chapterView() {
  const sec = document.getElementById("chapter");
  if (!sec) return;
  const CP = ChapterPlan, range = CP.range, clock = CP.clock, enc = encodeURIComponent;
  const $ = id => document.getElementById(id);
  const chapter = enc(sec.dataset.chapter);
  // Bring back (ADR 0150): the server draws the Not described fold, so this works before the chapter loads
  for (const b of sec.querySelectorAll("[data-bring]"))
    b.addEventListener("click", () => {
      b.disabled = true;
      post(`/api/scene/${enc(b.dataset.bring)}/drop`, { on: false }).then(r => {
        keepToast({ said: r.said, unrevert: r.recorded[0] });
        location.reload();
      }).catch(e => { b.disabled = false; toast(e.message, true); });
    });
  let data;
  try { // a failed request or a body that is not JSON says so, rather than leaving the page blank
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

  // A leftover's choice reloads the page (the hash keeps the place) and leaves its toast for this load.
  const note = takeToast();
  if (note && typeof note.said === "string") {
    if (note.error) toast(note.said, true);
    else toast(note.said, false, undoFor(note, () => {
      // the choice moved the hash to the new scene; Undo goes back to the leftover it restores
      if (typeof note.back === "string" && note.back.startsWith("#")) history.replaceState(null, "", note.back);
      // say so on the reloaded page (and keep focus in the panel) unless a failed revert left its own message
      try { if (sessionStorage.getItem("fleet-toast") === null) keepToast({ said: "Undone." }); } catch { /* no storage */ }
      location.reload();
    }));
  }

  // ---- small builders: every string goes in as text ----
  const SVG_NS = "http://www.w3.org/2000/svg";
  function el(tag, cls = null, text = null) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== null) e.textContent = text;
    return e;
  }
  function svgEl(name, attrs = {}, parent = null) {
    const e = document.createElementNS(SVG_NS, name);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
    if (parent) parent.appendChild(e);
    return e;
  }
  function playIcon() { // the ▶ of "▶ Listen", drawn so it never renders as an emoji
    const s = svgEl("svg", { viewBox: "0 0 12 12", "aria-hidden": "true", class: "icon" });
    svgEl("path", { d: "M2.5 1.2v9.6L10.5 6z", fill: "currentColor" }, s);
    return s;
  }
  function checkIcon() {
    const s = svgEl("svg", { viewBox: "0 0 16 16", "aria-hidden": "true", class: "ok-mark" });
    svgEl("path", { d: "M3 8.5l3.2 3L13 4.5", fill: "none", stroke: "currentColor", "stroke-width": 2,
                    "stroke-linecap": "round", "stroke-linejoin": "round" }, s);
    return s;
  }
  function link(id, href, ...content) {
    const a = el("a", "btn");
    a.id = id;
    a.href = href;
    a.append(...content);
    return a;
  }
  const pill = w => el("span", `pill ${w[0]}`, w[1]);
  function swatch(kind) {
    const i = el("i", `sw ${kind}`);
    i.setAttribute("aria-hidden", "true");
    return i;
  }

  // ---- the model ----
  const items = ChapterPlan.items(data); // leftovers, skipped stretches and scenes in story order
  const keyOf = l => `${l.event}:${l.order}`; // a line is its game event plus its order (order may repeat)
  const lineByKey = new Map(data.lines.map(l => [keyOf(l), l]));
  const byTime = data.lines.slice().sort((a, b) => a.t - b.t || a.order - b.order);
  const sceneItem = key => items.find(i => i.kind === "scene" && i.key === key) || null;
  // the strip block and row a selection lights: a line lights its scene
  function itemOf(s) {
    if (!s) return null;
    if (s.kind === "l") return sceneItem(lineByKey.get(s.value)?.scene);
    return items.find(i => i.key === s.value && (s.kind === "x") === (i.kind === "leftover")) || null;
  }
  const markOf = scene => data.choices[scene] || { keys: [], none: false };
  const resolve = s => ChapterPlan.resolve(s, items, data.lines, sec.dataset.next);
  const full = [0, Math.max(data.duration, 1)]; // never a zero span, even for an empty chapter
  let view = full.slice();
  let sel = null, marksOpen = false, panelKey = null, cursor = null;
  const texts = new Map(); // a line's script and heard text, fetched once

  for (const n of data.notes) $("notes").append(el("p", "note", n));

  // ---- the strip: one button per item in view, positioned in % of the view ----
  const strip = $("strip"), ticks = $("cticks"), list = $("scene-list"), panel = $("panel");
  const pct = t => (t - view[0]) / (view[1] - view[0]) * 100;
  const inView = (a, b) => b > view[0] && a < view[1];
  function blockLabel(it) {
    const r = range(it.start, it.end);
    if (it.kind === "leftover") return `leftover ${r}, to review`;
    if (it.kind === "skipped") return `skipped ${r}`;
    const w = it.ref.state === "done" ? "confirmed" : CP.word(it.ref.state)?.[1];
    return w ? `${r}, ${w}` : r;
  }
  function drawStrip() {
    strip.querySelectorAll(":scope > .sb").forEach(b => b.remove());
    for (const it of items) {
      if (!inView(it.start, it.end)) continue;
      const b = el("button", `sb ${it.kind === "scene" ? it.ref.state : it.kind}`);
      b.type = "button";
      b.dataset.key = it.key;
      b.dataset.kind = it.kind;
      const l = Math.max(0, pct(it.start)), r = Math.min(100, pct(it.end));
      b.style.left = `calc(${l}% + 1px)`;
      b.style.width = `calc(${r - l}% - 2px)`;
      const label = blockLabel(it);
      b.setAttribute("aria-label", label);
      b.title = label;
      if (it.kind === "scene")
        for (const d of RunPlan.dots(runs, it.key)) {
          const dot = el("i", `rdot ${d.cls}`);
          dot.title = d.title;
          dot.style.left = `${4 + 9 * d.k}px`;
          b.append(dot);
        }
      strip.append(b);
    }
    const marks = [];
    const tick = (cls, t, title) => {
      const i = el("i", cls);
      i.style.left = `${pct(t)}%`;
      i.title = title;
      marks.push(i);
    };
    for (const it of items) {
      if (it.kind !== "scene" || !inView(it.start, it.end)) continue;
      for (const c of it.ref.cuts) if (c >= view[0] && c <= view[1]) tick("cut", c, "cut");
      for (const e of it.ref.events) if (e.t >= view[0] && e.t <= view[1]) tick("evt", e.t, "game event");
    }
    ticks.replaceChildren(...marks);
    const zoomed = view[0] !== full[0] || view[1] !== full[1];
    $("axis-range").textContent = zoomed ? range(view[0], view[1]) : "";
    const whole = $("whole"), why = $("whole-why");
    whole.disabled = !zoomed;
    // rule 3 (ADR 0091): the reason only while disabled (emptied too: a hidden line still describes)
    why.hidden = zoomed;
    why.textContent = zoomed ? "" : "Not zoomed";
    markCurrent();
  }
  function drawView() {
    drawStrip();
    if (timing.open) drawPlot();
  }

  // ---- the rows, in story order: scenes and leftovers (a skipped stretch is a strip block only) ----
  for (const it of items) {
    if (it.kind === "skipped") continue;
    const li = el("li", "srow");
    li.dataset.key = it.key;
    li.dataset.kind = it.kind;
    const open = el("button", "row-open rowbtn");
    open.type = "button";
    let mark;
    if (it.kind === "leftover") mark = swatch("leftover");
    else if (it.ref.state === "done") {
      mark = el("span", "mark");
      mark.append(checkIcon(), el("span", "sr-only", "confirmed"));
    } else mark = el("span");
    const w = CP.word(it.kind === "leftover" ? "leftover" : it.ref.state);
    const st = el("span", "st");
    if (w) st.append(pill(w));
    open.append(mark, el("span", "t", range(it.start, it.end)),
                el("span", "id", it.kind !== "leftover" ? it.key : it.ref.heard
                  ? `leftover, ${it.ref.heard.join(" and ")} heard here` : "leftover, in no scene yet"), st);
    open.addEventListener("click", () => choose(it, "click"));
    li.append(open);
    if (it.kind === "scene") {
      const a = el("a", "btn listen");
      a.href = `/scene/${enc(it.key)}/listen`;
      a.setAttribute("aria-label", `Listen to ${range(it.start, it.end)}`);
      a.append(playIcon(), " Listen");
      li.append(a);
    } else { // no Listen here, but the slot stays so every row's pill sits in the same column
      const ph = el("span", "btn listen row-slot");
      ph.setAttribute("aria-hidden", "true");
      ph.append(playIcon(), " Listen");
      li.append(ph);
    }
    list.append(li);
  }

  function markCurrent() {
    const cur = itemOf(sel);
    const is = n => !!cur && n.dataset.key === cur.key && n.dataset.kind === cur.kind;
    for (const b of strip.querySelectorAll(":scope > .sb")) b.setAttribute("aria-current", String(is(b)));
    for (const li of list.querySelectorAll(":scope > li.srow")) {
      li.classList.toggle("current-row", is(li));
      li.querySelector(".row-open").setAttribute("aria-current", String(is(li)));
    }
  }

  // ---- selection: the hash, the lit block and row, the panel and where it sits ----
  const said = s => {
    if (s.kind === "l") return `line ${lineByKey.get(s.value)?.order ?? ""} open`;
    const it = itemOf(s);
    if (!it) return "";
    return `${it.kind === "leftover" ? "leftover " : ""}${range(it.start, it.end)} selected`;
  };
  // `how`: "click" or "key" (from the strip, a row or the plot), "panel" (from inside the panel), null (load, hash)
  function select(next, how = null) {
    if (!next) return;
    const same = sel && sel.kind === next.kind && sel.value === next.value;
    sel = next;
    history.replaceState(null, "", CP.formatHash(sel));
    if (!same) {
      marksOpen = false;
      if (sel.kind === "l") cursor = sel.value;
      markCurrent();
      placePanel(); // before drawing: moving a panel that holds focus would drop it
      renderPanel();
      if (timing.open) drawPlot();
    }
    if (how) $("selection").textContent = said(sel);
    if ((how === "click" || how === "key") && sel.kind === "x") panel.querySelector("video")?.focus({ preventScroll: true });
  }
  const choose = (it, how) => select({ kind: it.kind === "leftover" ? "x" : "s", value: it.key }, how);
  function openLine(l, how) {
    select({ kind: "l", value: keyOf(l) }, how);
    if (how === "panel") $("p-title")?.focus();
  }

  // ---- the panel ----
  function heading(...parts) {
    const h = el("h2");
    h.id = "p-title";
    h.tabIndex = -1;
    h.append(...parts);
    return h;
  }
  function frameImg(scene, t, id = null) {
    const img = el("img", "pframe");
    if (id) img.id = id;
    img.src = `/media/${enc(scene)}/frame?t=${t.toFixed(3)}`;
    img.alt = `frame at ${clock(t)}`;
    return img;
  }
  const focusedIn = () => (panel.contains(document.activeElement) ? document.activeElement.id || "p-title" : null);
  function renderPanel(keep = null) {
    // a redraw keeps focus on the control that had it (or `keep`: the one a pending save disabled), else on the
    // heading (never lost to the page)
    const had = keep ?? focusedIn();
    panelKey = null;
    panel.replaceChildren();
    if (sel && sel.kind === "l") {
      const l = lineByKey.get(sel.value);
      if (l) lineView(l);
    } else {
      const it = itemOf(sel);
      if (it) ({ scene: sceneView, leftover: leftoverView, skipped: skippedView })[it.kind](it);
    }
    if (had) {
      const back = $(had);
      (back && panel.contains(back) && !back.disabled ? back : $("p-title"))?.focus({ preventScroll: true });
    }
  }

  function sceneView(it) {
    const sc = it.ref, w = CP.word(sc.state);
    panel.append(heading(range(sc.start, sc.end), ...(w ? [" ", pill(w)] : [])), el("p", "sub-id", sc.scene),
                 frameImg(sc.scene, (sc.start + sc.end) / 2));
    if (w && sc.reason)
      panel.append(el("p", `note ${sc.state === "conflict" ? "conflict" : sc.state === "stale" ? "stale" : "todo"}`,
                      sc.reason));
    const moved = CP.acceptanceNote(data.acceptance?.find(a => a.scene === sc.scene));
    if (moved) panel.append(el("p", "note conflict", moved));
    if (sc.state === "done") {
      const f = el("p", "fact");
      f.append(checkIcon(), "Confirmed");
      panel.append(f);
    }
    const m = markOf(sc.scene), marked = m.none || m.keys.length > 0;
    const markBtn = el("button", null, marked ? "Edit choices" : "Mark choices");
    markBtn.type = "button";
    markBtn.id = "p-mark";
    markBtn.setAttribute("aria-expanded", String(marksOpen));
    markBtn.setAttribute("aria-controls", "p-marks");
    markBtn.addEventListener("click", () => { marksOpen = !marksOpen; renderPanel(); });
    const acts = el("div", "acts");
    acts.append(link("p-open", `/scene/${enc(sc.scene)}`, "Open scene"),
                link("p-listen", `/scene/${enc(sc.scene)}/listen`, playIcon(), " Listen"), markBtn);
    panel.append(acts);
    if (marked) {
      const f = el("p", "fact", CP.choiceFact(m));
      f.id = "p-choices";
      panel.append(f);
    }
    panel.append(marksForm(sc, m));
    const mine = byTime.filter(l => l.scene === sc.scene);
    const h3 = el("h3", "sect plines-title");
    h3.id = "pl-title";
    h3.append("Lines ", el("span", "num", String(mine.length)));
    const ul = el("ul", "plines");
    ul.setAttribute("aria-labelledby", "pl-title");
    for (const l of mine) {
      const b = el("button", "rowbtn");
      b.type = "button";
      b.dataset.line = keyOf(l);
      const s = el("span", "s", l.text ?? `Line ${l.order}`);
      if (l.text) s.title = l.text; // the row cuts the text to one line: the full line on hover
      b.append(el("span", "num", clock(l.t)), s, el("span", "w", l.score < GOOD ? "weak match" : ""));
      b.addEventListener("click", () => openLine(l, "panel"));
      const li = el("li");
      li.append(b);
      ul.append(li);
    }
    panel.append(h3, ul);
  }

  // Mark choices: No choices saves on change; the field and Save are disabled, with their reason, while it is ticked.
  function marksForm(sc, m) {
    const form = el("div", "choice-marks");
    form.id = "p-marks";
    form.hidden = !marksOpen;
    const none = el("input");
    none.type = "checkbox";
    none.id = "p-none";
    none.checked = m.none;
    const noneLabel = el("label", "check");
    noneLabel.append(none, " No choices");
    const keys = el("input");
    keys.type = "text";
    keys.id = "p-keys";
    keys.placeholder = "event:order, comma separated";
    keys.value = m.keys.join(", ");
    const keysLabel = el("label", "f", "Choice lines");
    keysLabel.htmlFor = "p-keys";
    keysLabel.append(keys);
    const why = el("p", "reason");
    why.id = "p-why";
    const save = el("button", null, "Save choice lines");
    save.type = "button";
    save.id = "p-save";
    const sync = () => {
      const off = none.checked;
      none.disabled = saving;
      keys.disabled = off || saving;
      save.disabled = off || saving;
      why.hidden = !off;
      why.textContent = off ? "No choices is ticked" : "";
      for (const c of [keys, save])
        if (off) c.setAttribute("aria-describedby", "p-why"); else c.removeAttribute("aria-describedby");
    };
    sync();
    const r = range(sc.start, sc.end);
    none.addEventListener("change", () => {
      sync();
      saveMark(sc.scene, [], none.checked, none.checked ? `No choices in ${r}.` : `Choices cleared in ${r}.`);
    });
    save.addEventListener("click", () => {
      const k = CP.parseKeys(keys.value);
      saveMark(sc.scene, k, false, k.length ? `Saved ${k.length} choice line${k.length === 1 ? "" : "s"} in ${r}.`
                                            : `Choices cleared in ${r}.`);
    });
    form.append(noneLabel, keysLabel, why, save);
    return form;
  }

  // One choice save at a time (an Undo is a save too): while one is pending the form's controls and the line box are
  // disabled and the form is aria-busy; the redraw after it settles enables them again and gives focus back.
  let saving = false;
  async function postMark(scene, mark) {
    const keep = focusedIn();
    saving = true;
    for (const c of panel.querySelectorAll("#p-none, #p-keys, #p-save, #p-choice")) c.disabled = true;
    panel.querySelector("#p-marks")?.setAttribute("aria-busy", "true");
    try {
      await post(`/api/chapter/${chapter}/choices`, { scene, keys: mark.keys, none: mark.none });
    } finally {
      saving = false;
    }
    return keep;
  }
  // Each save posts the scene's whole mark; its Undo posts the mark captured before *this* save (review focus 2).
  async function saveMark(scene, keys, none, message) {
    if (saving) return;
    const before = markOf(scene), keep = focusedIn();
    try {
      await postMark(scene, { keys, none });
    } catch (e) {
      toast(`could not save the choice marks: ${e.message}`, true);
      renderPanel(keep); // the controls go back to the saved mark
      return;
    }
    data.choices[scene] = { keys: [...new Set(keys)].sort(), none };
    renderPanel(keep);
    toast(message, false, () => {
      if (saving) { toast("Wait for the save to finish.", true); return; }
      postMark(scene, before)
        .then(k => { data.choices[scene] = before; renderPanel(k); toast("Undone."); })
        .catch(e => { renderPanel(); toast(e.message, true); });
    });
  }

  function lineView(l) {
    const scIt = sceneItem(l.scene), k = keyOf(l);
    const r = scIt ? range(scIt.start, scIt.end) : l.scene;
    const order = el("span", "num", String(l.order));
    order.id = "p-order";
    panel.append(heading("Line ", order), el("p", "sub-id", scIt ? `${clock(l.t)} in ${r}` : clock(l.t)),
                 frameImg(l.scene, l.t, "p-frame"));
    const dl = el("dl", "meta"), script = el("dd", null, "loading…"), heard = el("dd", null, "loading…");
    script.id = "p-script";
    heard.id = "p-heard";
    dl.append(el("dt", null, "Script"), script, el("dt", null, "Heard"), heard);
    const m = markOf(l.scene);
    const box = el("input");
    box.type = "checkbox";
    box.id = "p-choice";
    box.checked = m.keys.includes(k);
    box.disabled = m.none || saving;
    const label = el("label", "check");
    label.append(box, " This line leads to a choice");
    const why = el("p", "reason", m.none ? "No choices is ticked for this scene" : "");
    why.id = "p-choice-why";
    why.hidden = !m.none;
    if (m.none) box.setAttribute("aria-describedby", "p-choice-why");
    box.addEventListener("change", () => {
      const rest = markOf(l.scene).keys.filter(x => x !== k);
      saveMark(l.scene, box.checked ? [...rest, k] : rest, false,
               box.checked ? `Line ${l.order} marked as a choice.` : `Line ${l.order} unmarked.`);
    });
    const acts = el("div", "acts");
    acts.append(link("p-at", `/scene/${enc(l.scene)}?at=${l.t.toFixed(3)}`, `Open at ${clock(l.t)}`),
                link("p-listen", `/scene/${enc(l.scene)}/listen`, playIcon(), " Listen"));
    const back = el("button", null, `← Back to ${r}`);
    back.type = "button";
    back.id = "p-back";
    back.addEventListener("click", () => {
      select(resolve({ kind: "s", value: l.scene }), "panel");
      $("p-title")?.focus();
    });
    const details = el("details");
    details.append(el("summary", null, "Match details"),
                   el("p", null, `Score ${l.score.toFixed(2)}${l.score < GOOD ? ", a weak match" : ""}.`));
    panel.append(dl, label, why, acts, back, details);
    // the two texts, from one request for this line only; a later selection wins (stale guard)
    const fill = d => {
      script.textContent = d.script ?? (sec.dataset.table === "1" ? "not in the script table"
                                                                  : "start fleet-review with --table to see the script line");
      heard.textContent = d.heard ?? "no heard text for this line (heard.json is missing or from another video)";
    };
    panelKey = k;
    if (texts.has(k)) { fill(texts.get(k)); return; }
    fetch(`/api/chapter/${chapter}/line/${enc(l.event)}/${l.order}`)
      .then(res => { if (!res.ok) throw new Error(String(res.status)); return res.json(); })
      .then(d => { texts.set(k, d); if (panelKey === k && script.isConnected) fill(d); })
      .catch(e => {
        if (panelKey === k && script.isConnected) { script.textContent = `could not load the line (${e.message})`; heard.textContent = ""; }
      });
  }

  // A leftover: the queue's own decision block and choices (a server-rendered template), then Open leftover.
  function leftoverView(it) {
    const r = range(it.start, it.end);
    panel.append(heading(swatch("leftover"), `Leftover ${r}`, " ", pill(CP.word("leftover"))),
                 el("p", "sub-id", "In no scene yet"));
    const tpl = sec.querySelector(`template.lo-tpl[data-address="${CSS.escape(it.key)}"]`);
    if (!tpl) { // a stale page: the leftover page still has its choices
      const p = el("p"), a = el("a", null, "Open leftover");
      a.href = it.ref.url;
      p.append(a);
      panel.append(p);
      return;
    }
    panel.append(tpl.content.cloneNode(true));
    // once per fresh clone: one request at a time, a 409 reloads; success reloads with its toast kept
    wireLeftover(panel, body => {
      keepToast({ said: body.said, recorded: body.recorded, back: CP.formatHash({ kind: "x", value: it.key }) });
      location.reload();
    });
    const key = JSON.parse(tpl.dataset.key), skip = "/api/queue/skip";
    const skipBtn = panel.querySelector("[data-skip]"), acts = skipBtn?.closest(".acts");
    if (!skipBtn || !acts) return;
    // Skip for now and the four choices share one lock, aria-busy on .acts: wireLeftover sets it while a choice is
    // in flight (and Skip follows it here); Skip in flight disables them all the same way
    new MutationObserver(() => { skipBtn.disabled = acts.getAttribute("aria-busy") === "true"; })
      .observe(acts, { attributes: true, attributeFilter: ["aria-busy"] });
    const lock = on => {
      for (const c of panel.querySelectorAll("[data-choice], [data-skip]")) c.disabled = on;
      if (on) acts.setAttribute("aria-busy", "true"); else acts.removeAttribute("aria-busy");
    };
    skipBtn.addEventListener("click", () => {
      if (acts.getAttribute("aria-busy") === "true") return;
      lock(true);
      post(skip, { key, on: true })
        .then(() => toast(`Skipped ${r} for now.`, false, () => {
          if (acts.getAttribute("aria-busy") === "true") { toast("Wait for the save to finish.", true); return; }
          post(skip, { key, on: false })
            .then(() => toast("Undone."))
            .catch(e => toast(e.message, true));
        }))
        .catch(e => toast(e.message, true))
        .finally(() => lock(false));
    });
  }

  function skippedView(it) {
    panel.append(heading(swatch("skipped"), range(it.start, it.end)), el("p", "sub-id", "Skipped"));
    if (sec.dataset.first) panel.append(frameImg(sec.dataset.first, (it.start + it.end) / 2));
    panel.append(el("p", "fact", "Nothing to describe."));
    const p = el("p"), a = el("a", null, "History");
    a.id = "p-history";
    a.href = `/history/${enc(it.key)}`;
    p.append(a);
    panel.append(p);
  }

  // ---- narrow: the panel opens under the selected row (ChapterPlan.anchorOf), else in its own column ----
  const narrow = matchMedia("(max-width: 60rem)"), col = $("panel-col");
  function placePanel() {
    const had = panel.contains(document.activeElement) ? document.activeElement : null;
    movePanel();
    if (had && document.activeElement !== had && panel.contains(had)) had.focus({ preventScroll: true });
  }
  function movePanel() {
    let host = list.querySelector(":scope > li.panel-host");
    if (!narrow.matches) {
      if (panel.parentElement !== col) col.append(panel);
      host?.remove();
      return;
    }
    const cur = itemOf(sel), anchor = cur ? CP.anchorOf(items, cur.key) : null;
    const row = anchor === null ? null
      : [...list.querySelectorAll(":scope > li.srow")].find(li => li.dataset.key === anchor) || null;
    if (!host) host = el("li", "panel-host");
    if (row ? row.nextElementSibling !== host : list.firstElementChild !== host) {
      if (row) row.after(host); else list.prepend(host);
    }
    if (panel.parentElement !== host) host.append(panel);
  }
  narrow.addEventListener("change", placePanel);

  // ---- Timing details: the alignment plot, drawn while its fold is open ----
  const timing = $("timing"), plot = $("alignment"), axis = $("axis");
  const PAD = 10, PLOT_H = 220, AXIS_H = 24; // PAD: px at both ends, so a line at 0 s is not cut in half
  let visible = [];
  function drawPlot() {
    plot.replaceChildren();
    axis.replaceChildren();
    if (!data.lines.length) {
      visible = [];
      plot.append(el("p", "row-empty", "No matched lines from a segmenter run yet."));
      return;
    }
    const w = Math.max(plot.clientWidth, 2 * PAD + 1);
    const x = t => PAD + (t - view[0]) / (view[1] - view[0]) * (w - 2 * PAD);
    const clampX = px => Math.min(Math.max(px, PAD), w - PAD);
    const orders = data.lines.map(l => l.order);
    const lo = Math.min(...orders), hi = Math.max(...orders);
    const y = o => PLOT_H - PAD - (hi === lo ? 0.5 : (o - lo) / (hi - lo)) * (PLOT_H - 2 * PAD);
    const svg = svgEl("svg", { width: w, height: PLOT_H, viewBox: `0 0 ${w} ${PLOT_H}` }, plot);
    for (const it of items) if (it.kind === "scene" && inView(it.start, it.end)) {
      const x0 = clampX(x(it.start)), x1 = clampX(x(it.end));
      svgEl("rect", { class: "scene-band", x: x0, y: PAD / 2, width: Math.max(x1 - x0 - 1, 1), height: PLOT_H - PAD }, svg);
    }
    visible = byTime.filter(l => l.t >= view[0] && l.t <= view[1]);
    // the ring: the keyboard cursor while the plot has focus, else the selected line (none for a scene or leftover)
    const ringed = document.activeElement === plot ? cursor : sel?.kind === "l" ? sel.value : null;
    visible.forEach((l, i) => {
      const c = svgEl("circle", { class: `dot ${l.score >= GOOD ? "good" : "weak"}`, cx: x(l.t), cy: y(l.order), r: 5,
                                  "data-order": l.order, "data-i": i }, svg);
      svgEl("title", {}, c).textContent = `line ${l.order} · ${l.scene} · score ${l.score.toFixed(2)}`;
      if (keyOf(l) === ringed) svgEl("circle", { class: "dot-ring", cx: x(l.t), cy: y(l.order), r: 9 }, svg);
    });
    const span = view[1] - view[0], fmt = span < 60 ? (t => `${t.toFixed(1)} s`) : clock;
    const ax = svgEl("svg", { width: w, height: AXIS_H, viewBox: `0 0 ${w} ${AXIS_H}` }, axis);
    for (let i = 0; i <= 5; i++) {
      const t = view[0] + span * i / 5;
      svgEl("text", { x: x(t), y: 16, "text-anchor": i === 0 ? "start" : i === 5 ? "end" : "middle" }, ax)
        .textContent = fmt(t);
    }
  }
  timing.addEventListener("toggle", () => { if (timing.open) drawPlot(); });
  let drawnFor = 0;
  new ResizeObserver(() => {
    if (timing.open && plot.clientWidth !== drawnFor) { drawnFor = plot.clientWidth; drawPlot(); }
  }).observe(plot);
  // the plot is one tab stop: ← → move between the visible lines in time order, Enter opens one
  const at = () => visible.findIndex(l => keyOf(l) === cursor);
  function moveCursor(i) {
    if (!visible.length) return;
    const l = visible[Math.min(Math.max(i, 0), visible.length - 1)];
    cursor = keyOf(l);
    drawPlot();
    $("selection").textContent = `line ${l.order} at ${clock(l.t)}`;
  }
  plot.addEventListener("focus", () => {
    // a pointer press focuses the plot too: redrawing then would replace the dot under the pointer before the
    // click lands on it; the ring only follows the keyboard (:focus-visible)
    if (!plot.matches(":focus-visible")) return;
    if (sel?.kind === "l" && visible.some(l => keyOf(l) === sel.value)) cursor = sel.value; // start at the open line
    if (at() < 0 && visible.length) moveCursor(0); else drawPlot();
  });
  plot.addEventListener("blur", () => { if (timing.open) drawPlot(); }); // the ring goes back to the selected line
  plot.addEventListener("keydown", e => {
    const i = at();
    if (e.key === "ArrowRight") moveCursor(i + 1);
    else if (e.key === "ArrowLeft") moveCursor(i - 1);
    else if (e.key === "Enter" && i >= 0) openLine(visible[i], "key");
    else return;
    e.preventDefault();
  });
  plot.addEventListener("click", e => {
    const c = e.target.closest("circle.dot");
    if (!c) return;
    plot.focus({ preventScroll: true });
    openLine(visible[+c.dataset.i], "click");
  });

  // ---- drag across the strip to zoom; a press without a drag is a click on a block ----
  const zoomBand = $("zoom-band");
  let drag = null, swallowClick = false;
  strip.addEventListener("mousedown", e => {
    if (e.button !== 0) return;
    e.preventDefault(); // no text selection while dragging
    const r = strip.getBoundingClientRect();
    drag = { x0: e.clientX, left: r.left, width: Math.max(r.width, 1) };
  });
  window.addEventListener("mousemove", e => {
    if (!drag) return;
    const c = px => Math.min(Math.max(px - drag.left, 0), drag.width);
    const a = c(Math.min(drag.x0, e.clientX)), b = c(Math.max(drag.x0, e.clientX));
    zoomBand.hidden = false;
    zoomBand.style.left = `${a}px`;
    zoomBand.style.width = `${b - a}px`;
  });
  window.addEventListener("mouseup", e => {
    if (!drag) return;
    const d = drag;
    drag = null;
    zoomBand.hidden = true;
    if (Math.abs(e.clientX - d.x0) < 5) return;
    swallowClick = true;
    setTimeout(() => { swallowClick = false; }, 0);
    const t = px => view[0] + Math.min(Math.max(px - d.left, 0), d.width) / d.width * (view[1] - view[0]);
    const a = t(Math.min(d.x0, e.clientX)), b = t(Math.max(d.x0, e.clientX));
    if (b - a >= 0.5) { view = [a, b]; drawView(); }
  });
  strip.addEventListener("click", e => {
    if (swallowClick) return; // the end of a drag, not a pick
    const b = e.target.closest("button.sb");
    const it = b && items.find(i => i.key === b.dataset.key && i.kind === b.dataset.kind);
    if (it) choose(it, "click");
  });
  $("whole").addEventListener("click", () => { view = full.slice(); drawView(); });

  // ---- keys: Esc in the panel goes back to the selected row; u is the toast's Undo ----
  panel.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    const cur = itemOf(sel);
    if (!cur) return;
    const q = `[data-kind="${cur.kind}"][data-key="${CSS.escape(cur.key)}"]`;
    const target = cur.kind === "skipped" ? strip.querySelector(`.sb${q}`) : list.querySelector(`li.srow${q} .row-open`);
    if (target) { e.preventDefault(); target.focus(); }
  });
  const typing = t => t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement
    || t instanceof HTMLSelectElement || (t instanceof HTMLElement && t.isContentEditable);
  document.addEventListener("keydown", e => {
    if (e.key !== "u" || e.ctrlKey || e.metaKey || e.altKey || e.repeat || typing(e.target)) return;
    const u = document.querySelector("#toast.show .undo");
    if (u) { e.preventDefault(); u.click(); }
  });
  addEventListener("hashchange", () => select(resolve(CP.parseHash(location.hash))));

  drawStrip();
  select(resolve(CP.parseHash(location.hash)));
  // a reload that restored a kept toast (a leftover choice or its Undo): keep keyboard users in the panel
  if (note && typeof note.said === "string") $("p-title")?.focus({ preventScroll: true });
}

chapterView();
