// The story-bible page (ADR 0092): one character at a time. Every card is server-rendered and all but one hidden;
// only the shown card's tiles (and images) are in the DOM. Keep | Drop answers one frame (the grease-pencil circle
// is the feedback, no toast); every action is one POST and the server checks and logs it. post() and toast() are
// review.js's; the choices are bible-plan.js's (tested in Node); this file reads and writes the DOM, every string
// through textContent.
"use strict";
(function () {
  const root = document.querySelector("div.bible");
  if (!root) return;
  const P = window.BiblePlan;
  const url = `/api/chapter/${root.dataset.chapter}/bible`;
  const entities = JSON.parse(root.dataset.entities || "[]");
  const byId = id => entities.find(e => e.id === id) || null;
  const cardOf = id => root.querySelector(`article.entity[data-id="${CSS.escape(id)}"]`);
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const SVG = "http://www.w3.org/2000/svg";
  const GP = "M40 10C78 0 140 4 152 36C162 70 104 92 52 86C14 82 2 58 12 34C20 18 40 10 66 8"; // styleguide._GP

  // Typed text lives only in its (hidden) article until Save, so it survives navigation.
  const valuesOf = card => ({ label: card.querySelector("input.label").value, full: card.querySelector(".full").value,
                              speaker: card.querySelector("select.speaker").value });
  const unsaved = card => P.unsavedFields(card._saved || {}, valuesOf(card));
  const dirty = id => { const c = cardOf(id); return !!c && unsaved(c).length > 0; };
  const nameOf = id => { const c = cardOf(id); return (c && c.querySelector(".cname").textContent) || id; };

  let cur = null; // the shown character's id
  const opened = new Set(); // ids whose "Show N more" was pressed this session
  const splits = new Map(); // id -> Set of scenes marked "Splits off"
  const pending = new Map(); // "id|key" -> {answer, seq}: an answer posted, not yet acknowledged
  let seq = 0;
  const ticked = id => { if (!splits.has(id)) splits.set(id, new Set()); return splits.get(id); };
  // a tick on a scene whose last pick was dropped could never be taken off (its toggle is hidden): it goes, before
  // the tiles repaint
  const pruneTicks = e => { if (splits.has(e.id)) splits.set(e.id, new Set(P.liveTicks(splits.get(e.id), e.picked))); };

  // ---- whole-page actions (split, merge, confirm) reload; refused while any card has unsaved fields ----
  async function sendPage(body, landOn) {
    const problem = P.reloadProblem(entities.filter(e => dirty(e.id)).map(e => nameOf(e.id)));
    if (problem) { toast(problem, true); return; }
    try {
      await post(url, body);
      history.replaceState(null, "", "#c=" + encodeURIComponent(landOn || cur));
      location.reload();
    } catch (e) { toast(String(e.message || e), true); }
  }
  // Fresh data for one entity from the server's page (after an Undo, a Save or a place click).
  // `done` is what happened ("saved", "undone", "placed"), for the sentence when the refresh itself fails.
  async function refreshEntity(id, done) {
    const r = await fetch(location.pathname, { credentials: "same-origin" });
    if (!r.ok) throw new Error(`${done}, but the page could not refresh (${r.status}): reload it`);
    const doc = new DOMParser().parseFromString(await r.text(), "text/html");
    const fresh = JSON.parse(doc.querySelector("div.bible")?.dataset.entities || "[]").find(x => x.id === id);
    const e = byId(id);
    if (!fresh || !e) { location.reload(); return null; }
    const redraw = P.redrawNeeded(e, fresh); // a place click moves the marker, which only tile() draws
    Object.keys(e).forEach(k => delete e[k]);
    Object.assign(e, fresh);
    pruneTicks(e);
    paintSeen(id);
    if (id === cur) { if (redraw) drawTiles(id); else paintAll(); }
    update();
    return e;
  }

  // ---- the lightbox: one at a time, video only on click (preload=none), Esc or Close stops it ----
  const box = document.getElementById("lightbox");
  const big = box.querySelector("img"), video = box.querySelector("video"), cap = box.querySelector("p.dim");
  const play = box.querySelector("button.play");
  let clip = null;
  function stop() {
    video.pause();
    video.removeAttribute("src");
    video.load(); // drops the buffered file, so nothing keeps playing or downloading
    video.hidden = true;
    big.hidden = false;
  }
  function start() {
    if (!clip) return;
    big.hidden = true;
    video.hidden = false;
    video.src = P.clipUrl(clip.scene, clip);
    video.currentTime = 0;
    video.play().catch(() => {});
  }
  function open(thumb, autoplay) {
    stop();
    const d = thumb.dataset, t = Number(d.t);
    big.src = d.src;
    big.alt = d.alt;
    cap.textContent = d.alt;
    clip = { scene: d.scene, ...P.clipOf(t, d.end === "" ? null : Number(d.end), d.kind === "line" ? P.LINE_LEAD : 0) };
    play.textContent = d.kind === "line" ? "Play the line with sound" : "Play the shot with sound";
    if (!box.open) box.showModal();
    if (autoplay) start();
  }
  play.addEventListener("click", start);
  box.querySelector("button.close").addEventListener("click", () => box.close());
  box.addEventListener("close", stop); // Esc closes a modal dialog too
  video.addEventListener("timeupdate", () => { if (clip && video.currentTime >= clip.to - clip.from) video.pause(); });
  document.addEventListener("click", e => {
    const thumb = e.target.closest("button.thumb, button.view-large");
    if (thumb && !box.contains(thumb)) open(thumb, thumb.dataset.kind === "line"); // a speaker's line plays at once
  });

  // ---- merge: the other entities as thumbnail + label choices ----
  function showMerge(card, btn) {
    const panel = card.querySelector(".merge-choices");
    const opening = panel.hidden;
    panel.hidden = !opening;
    btn.setAttribute("aria-expanded", String(opening));
    if (!opening) return;
    panel.replaceChildren(el("p", "dim", `Merge ${nameOf(card.dataset.id)} into:`));
    const choices = P.mergeChoices(entities, card.dataset.id);
    if (!choices.length) panel.append(el("p", "dim", "No other entity of this kind."));
    for (const c of choices) {
      const b = el("button", "merge-choice");
      b.type = "button";
      b.dataset.keep = c.id;
      if (c.thumb) {
        const img = el("img");
        Object.assign(img, { loading: "lazy", src: c.thumb, alt: "", width: 96, height: 54 });
        b.append(img);
      }
      b.append(el("span", null, nameOf(c.id)));
      panel.append(b);
    }
  }

  // ---- the label follows "Name in the script": the protagonist locks it, a role box fills it while untouched ----
  const labels = JSON.parse(root.dataset.labels || "{}");
  function applyLabel(card, st) {
    const input = card.querySelector("input.label"), sel = card.querySelector("select.speaker");
    const draft = (byId(card.dataset.id) || {}).draft ?? null;
    const r = P.labelChoice(labels[sel.value] || null, input.value, draft, st.last, st.kept);
    input.value = r.label;
    input.readOnly = r.readOnly;
    input.title = r.readOnly ? "Set by the link: unlink to edit the label." : "";
    card.querySelector("header.chead").dataset.label = r.label;
    return r;
  }
  // The title is who the card is once linked, else its label, else its id (pages.bible_page's name_of).
  function retitle(card) {
    const sel = card.querySelector("select.speaker");
    const label = card.querySelector("input.label").value.trim();
    card.querySelector(".cname").textContent = sel.value ? sel.selectedOptions[0].textContent : label || card.dataset.id;
  }

  // ADR 0080: the description fleet-pass2 bible --placed wrote for this card goes into its empty boxes, unsaved:
  // the reviewer reads it where it will live and keeps it with the ordinary Save ("Not saved" says the rest).
  function fillPlaced(card) {
    const e = byId(card.dataset.id);
    const got = e ? P.placedOffer(e) : null, fill = P.placedFill(got, valuesOf(card));
    if (!got) return;
    for (const [sel, text] of [["input.label", fill.label], [".full", fill.full]]) {
      if (text == null) continue;
      const input = card.querySelector(sel);
      input.value = text;
      input.classList.add("filled");
    }
  }

  // ---- tiles: exactly the /styleguide "Frame tile" markup ----
  const frameOf = (e, key) => (e.frames || []).find(f => P.key(f.scene, f.shot) === key);
  function lightboxData(n, f, alt) {
    Object.assign(n.dataset, { scene: f.scene, t: Number(f.t).toFixed(3), end: f.end == null ? "" : Number(f.end).toFixed(3),
                               kind: "shot", src: f.src, alt });
  }
  function tile(e, f) {
    const key = P.key(f.scene, f.shot), alt = `${f.scene} shot ${f.shot}`, place = !!e.needs_place;
    const fig = el("figure", "tile");
    fig.dataset.key = key;
    fig.dataset.m = "";
    const frame = el("div", "tframe");
    if (place && f.src) { // ADR 0080: click the speaker in the frame; the marker shows the click
      const img = el("img", "place-target");
      Object.assign(img, { loading: "lazy", src: f.src, alt: `${alt}: click the speaker`, width: 320, height: 180 });
      Object.assign(img.dataset, { scene: f.scene, shot: String(f.shot) });
      frame.append(img);
      const at = P.markerAt(e.place, f.scene, f.shot);
      if (at) { const m = el("span", "place-marker"); Object.assign(m.style, at); frame.append(m); }
    } else if (f.src) {
      const b = el("button", "thumb");
      b.type = "button";
      b.setAttribute("aria-label", `Show ${alt} large`);
      lightboxData(b, f, alt);
      const img = el("img");
      Object.assign(img, { loading: "lazy", src: f.src, alt, width: 320, height: 180 });
      b.append(img);
      frame.append(b);
    } else frame.append(el("span", "thumb none", "no frame"));
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("class", "gp");
    svg.setAttribute("viewBox", "0 0 160 90");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    for (const cls of ["gp-halo", "gp-ink"]) {
      const p = document.createElementNS(SVG, "path");
      p.setAttribute("class", cls);
      p.setAttribute("pathLength", "1");
      p.setAttribute("d", GP);
      svg.append(p);
    }
    frame.append(svg, el("span", "pill stale tsplit", "Splits off"));
    const caption = el("figcaption"), where = el("a", null, alt);
    where.href = `/scene/${encodeURIComponent(f.scene)}/listen`;
    caption.append(where);
    if (f.text) caption.append(el("span", "line", ` · “${f.text}”`));
    caption.title = f.text ? `${alt} · “${f.text}”` : alt;
    const row = el("div", "trow");
    if (place && f.src) { // ruling B9: the left cell opens the lightbox instead of "Suggested: …"
      const v = el("button", "view-large", "View large");
      v.type = "button";
      lightboxData(v, f, alt);
      row.append(v);
    } else row.append(el("span", "tsug"));
    const seg = el("div", "seg");
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", alt);
    seg.dataset.decision = "";
    for (const a of ["keep", "drop"]) {
      const b = el("button", null, a === "keep" ? "Keep" : "Drop");
      b.type = "button";
      b.dataset.answer = a;
      b.setAttribute("aria-pressed", "false");
      seg.append(b);
    }
    row.append(seg);
    const toggle = el("button", "tsplit-toggle", "Splits off");
    toggle.type = "button";
    toggle.setAttribute("aria-pressed", "false");
    fig.append(frame, caption, row, toggle);
    return fig;
  }
  // The answer a tile shows: the one in flight, else the server's.
  function answerOf(e, key) {
    const p = pending.get(`${e.id}|${key}`);
    return p ? { mark: p.answer, saved: false } : { mark: (e.marks || {})[key] || null, saved: key in (e.marks || {}) };
  }
  function paint(fig) {
    const e = byId(cur), key = fig.dataset.key, f = e && frameOf(e, key);
    if (!f) return;
    const a = answerOf(e, key), s = P.tileState(f, a.mark, ticked(e.id).has(f.scene));
    fig.dataset.m = s.m;
    for (const b of fig.querySelectorAll(".seg button")) {
      const on = b.dataset.answer === s.pressed;
      b.setAttribute("aria-pressed", String(on));
      b.toggleAttribute("data-saved", on && a.saved);
    }
    const sug = fig.querySelector(".tsug");
    if (sug) { // answered: the text stays, unseen, so Keep | Drop keep their place
      sug.textContent = s.hint;
      sug.classList.toggle("quiet", !s.suggested);
    }
    fig.toggleAttribute("data-split", s.split);
    const t = fig.querySelector(".tsplit-toggle");
    t.setAttribute("aria-pressed", String(s.split));
    t.hidden = !s.canSplit;
  }
  const gridOf = id => cardOf(id).querySelector(".tgrid");
  const paintAll = () => { if (cur) for (const t of gridOf(cur).querySelectorAll("figure.tile")) paint(t); };
  function drawTiles(id) {
    const e = byId(id), grid = gridOf(id);
    const all = opened.has(id) ? e.frames || [] : (e.frames || []).filter(f => f.shown);
    grid.classList.add("still"); // circles already kept show drawn, without the stroke animation
    grid.replaceChildren(...all.map(f => tile(e, f)));
    for (const t of grid.children) paint(t);
    requestAnimationFrame(() => requestAnimationFrame(() => grid.classList.remove("still")));
  }
  const hiddenCount = e => opened.has(e.id) ? 0 : (e.frames || []).filter(f => !f.shown).length;

  // ---- navigation ----
  const ids = entities.map(e => e.id);
  const clist = document.getElementById("clist");
  if (!clist) return; // no characters: only the lightbox (speaker cards) is live
  function show(id, opts = {}) {
    if (!byId(id) || !cardOf(id)) return;
    closeList(false);
    for (const c of root.querySelectorAll("article.entity")) {
      const on = c.dataset.id === id;
      c.hidden = !on;
      c.classList.toggle("needs", on);
      if (!on) c.querySelector(".tgrid").replaceChildren(); // only the shown card's images are in the DOM
    }
    cur = id;
    drawTiles(id);
    history.replaceState(null, "", "#c=" + encodeURIComponent(id));
    update();
    if (opts.focus !== false) {
      const h = cardOf(id).querySelector("h2");
      h.focus({ preventScroll: true });
      if (h.getBoundingClientRect().top < 0) cardOf(id).scrollIntoView({ block: "start" });
    }
  }
  const step = d => { const i = ids.indexOf(cur) + d; if (i >= 0 && i < ids.length) show(ids[i]); }; // never wraps
  const fromHash = () => P.hashId(location.hash); // a malformed escape is no hash, never a dead page
  window.addEventListener("hashchange", () => { const id = fromHash(); if (id && id !== cur) show(id); });

  // ---- the character list ("All characters"): in place under the shown card's header ----
  const q = clist.querySelector("#clist-q");
  function renderList() {
    const s = q.value;
    const row = e => {
      const li = el("li", "lrow"), b = el("button");
      b.type = "button";
      b.dataset.id = e.id;
      b.append(nameOf(e.id));
      const why = P.rowReason(e, e.marks, dirty(e.id));
      if (why) b.append(" ", el("span", "dim", why));
      li.append(b);
      if (e.id === cur) li.setAttribute("aria-current", "true");
      li.hidden = !P.matches({ shown: nameOf(e.id), label: e.label }, s);
      return li;
    };
    const todo = entities.filter(e => !e.done), ok = entities.filter(e => e.done);
    const todoRows = todo.map(row), okRows = ok.map(row);
    clist.querySelector(".clist-todo ul").replaceChildren(...todoRows);
    clist.querySelector(".clist-todo .sect").textContent = `To mark (${todo.length})`;
    const done = clist.querySelector("details.clist-done");
    done.querySelector("ul").replaceChildren(...okRows);
    done.querySelector("summary").textContent = `Done (${ok.length})`;
    const seenTodo = todoRows.some(li => !li.hidden), seenOk = okRows.some(li => !li.hidden);
    if (s.trim()) done.open = seenOk && !seenTodo;
    clist.querySelector("p.empty").hidden = seenTodo || seenOk;
  }
  function openList() {
    const card = cardOf(cur);
    card.querySelector("header.chead").after(clist);
    clist.hidden = false;
    card.querySelector("button.all").setAttribute("aria-expanded", "true");
    q.value = "";
    clist.querySelector("details.clist-done").open = false;
    renderList();
    q.focus();
  }
  function closeList(refocus) {
    if (clist.hidden) return;
    clist.hidden = true;
    for (const b of root.querySelectorAll("button.all")) b.setAttribute("aria-expanded", "false");
    if (refocus && cur) cardOf(cur).querySelector("button.all").focus();
  }
  q.addEventListener("input", renderList);
  clist.addEventListener("keydown", e => { if (e.key === "Escape") { e.preventDefault(); closeList(true); } });
  clist.addEventListener("click", e => {
    const b = e.target.closest("button[data-id]");
    if (b) { closeList(false); show(b.dataset.id); }
  });

  // ---- the header, progress, list and Confirm follow every change ----
  const confirmBtn = document.getElementById("confirm"), confirmWhy = document.getElementById("confirm-why");
  const nextTodo = root.querySelector("a.next-todo");
  const line = document.querySelector(".progress-line"), bar = document.querySelector(".progress-bar");
  for (const e of entities) e.done = P.doneOf(e, e.marks, false);
  // The server's own blocker (no script table) stays; "N characters still to mark" is the page's to recompute.
  const notDone0 = entities.filter(e => !e.done).length;
  const rendered = { disabled: !!(confirmBtn && confirmBtn.disabled), why: confirmWhy ? confirmWhy.textContent : "" };
  const server = rendered.disabled && rendered.why === P.confirmState({ disabled: false }, notDone0).why
    ? { disabled: false, why: "" } : rendered;
  const ack = document.getElementById("ack-skipped"); // present only when the draft skipped scenes
  if (ack) ack.addEventListener("change", () => update());
  function update() {
    for (const e of entities) e.done = P.doneOf(e, e.marks, dirty(e.id));
    const done = entities.filter(e => e.done).length, total = entities.length;
    if (line) line.textContent = P.progressLine(done, total);
    if (bar) {
      bar.setAttribute("aria-valuenow", String(done));
      bar.setAttribute("aria-label", P.progressLine(done, total));
      bar.querySelector("i").style.width = `${total ? (100 * done) / total : 0}%`;
    }
    const c = P.confirmState(server, total - done, !!ack && !ack.checked);
    if (confirmBtn) {
      confirmBtn.disabled = c.disabled;
      // the reason is linked only while Confirm is disabled; enabled, it would read as what Confirm does
      if (c.disabled) confirmBtn.setAttribute("aria-describedby", "confirm-why");
      else confirmBtn.removeAttribute("aria-describedby");
    }
    if (confirmWhy) { confirmWhy.textContent = c.why; confirmWhy.hidden = !c.disabled; }
    if (nextTodo) {
      const to = entities.find(e => !e.done && e.id !== cur);
      if (to) nextTodo.href = "#c=" + encodeURIComponent(to.id); else nextTodo.removeAttribute("href");
      nextTodo.hidden = !c.disabled || !to;
    }
    for (const e of entities) {
      const card = cardOf(e.id);
      if (!card) continue;
      const d = dirty(e.id), s = P.cardState(e, e.marks, d), pill = card.querySelector(".state .pill");
      pill.className = `pill ${s.kind}`;
      pill.textContent = s.text;
      card.querySelector("span.dirty").hidden = !d;
      card.querySelector(".cmeta").textContent = P.metaLine(e.kind, e.picked); // a Keep or Drop can change the pick
    }
    if (cur) updateCard(byId(cur));
    if (!clist.hidden) renderList();
  }
  // The shown card's own controls: Show more, Keep the rest, Split off.
  function updateCard(e) {
    const card = cardOf(e.id);
    const more = card.querySelector("button.more"), n = hiddenCount(e);
    more.textContent = P.moreLabel(n);
    more.hidden = n === 0;
    // N counts what the click would post: a frame whose answer is in flight is left out, as restAnswers does
    const rest = card.querySelector("button.rest"), left = P.restCount(e, e.marks, busyKeys(e.id));
    rest.textContent = P.restLabel(left);
    rest.hidden = left === 0;
    rest.disabled = restBusy.has(e.id);
    const placed = [...new Set((e.picked || []).map(p => p[0]))];
    const marked = placed.filter(s => ticked(e.id).has(s));
    const split = card.querySelector("button.split"), why = card.querySelector(".actions .why");
    const problem = P.splitProblem(marked, placed.length);
    split.textContent = P.splitLabel(marked.length);
    split.disabled = !!problem;
    if (problem) split.setAttribute("aria-describedby", why.id); else split.removeAttribute("aria-describedby");
    why.textContent = problem || "";
    why.hidden = !problem;
  }

  // ---- answers: Keep | Drop on one frame, Keep the rest with Undo ----
  function applyReply(e, r) {
    e.marks = r.marks;
    e.picked = r.picked;
    const on = new Set(r.picked.map(([s, n]) => P.key(s, n)));
    for (const f of e.frames || []) f.picked = on.has(P.key(f.scene, f.shot));
    pruneTicks(e);
  }
  // Each entity's mark posts run one after another (P.serial): every reply is the whole marks map, so replies must
  // apply in click order.
  const queues = new Map();
  const queueOf = id => { if (!queues.has(id)) queues.set(id, P.serial()); return queues.get(id); };
  const busyKeys = id => [...pending.keys()].filter(s => s.startsWith(id + "|")).map(s => s.slice(id.length + 1));
  const restBusy = new Set(); // ids whose "Keep the rest" post is in flight: a double click sends one
  async function answer(fig, ans) {
    const e = byId(cur), key = fig.dataset.key;
    if (answerOf(e, key).mark === ans) return; // pressing the pressed one does nothing
    const slot = `${e.id}|${key}`, mine = ++seq;
    pending.set(slot, { answer: ans, seq: mine });
    paint(fig); // optimistic: the circle draws at once; nothing else on the page moves
    update(); // "Keep the rest"'s N leaves this frame out while its answer is in flight
    try {
      const r = await queueOf(e.id)(() => post(url, { action: "mark", id: e.id, marks: { [key]: ans } }));
      applyReply(e, r);
    } catch (err) {
      toast(String(err.message || err), true);
    } finally {
      if (pending.get(slot)?.seq === mine) pending.delete(slot);
      if (cur === e.id) paintAll();
      update();
    }
  }
  async function keepRest(e) {
    if (restBusy.has(e.id)) return;
    restBusy.add(e.id);
    update();
    let r, n = 0;
    try {
      // after every earlier answer has landed; an answer clicked meanwhile (still in flight) is left to itself
      r = await queueOf(e.id)(() => {
        const marks = P.restAnswers(e, e.marks, busyKeys(e.id));
        n = Object.keys(marks).length;
        return n ? post(url, { action: "mark", id: e.id, marks }) : null;
      });
    } catch (err) {
      toast(String(err.message || err), true);
      return;
    } finally {
      restBusy.delete(e.id);
      update();
    }
    if (!r) return;
    applyReply(e, r);
    if (cur === e.id) paintAll();
    update();
    if (!P.undoable(r)) { toast(`Kept the rest as suggested (${n}).`); return; } // the stored answers: nothing to undo
    // one Undo at a time (a second click would revert a revert); a failed revert reloads, since earlier ones may
    // have landed
    let undoing = false;
    toast(`Kept the rest as suggested (${n}).`, false, async () => {
      if (undoing) return;
      undoing = true;
      try {
        for (const id of [...r.recorded].reverse()) await post(`/api/correction/${encodeURIComponent(id)}/revert`);
        await refreshEntity(e.id, "undone");
      } catch (err) {
        toast(String(err.message || err), true);
        setTimeout(() => location.reload(), 1500);
      }
    });
    // The Undo reverts exactly these rows, so it only stands while they are the newest action: the reviewer's next
    // click anywhere but the toast takes it away (a later answer's row would otherwise be undone underneath it).
    const note = document.getElementById("toast"), undoBtn = note && note.querySelector(".undo");
    if (!undoBtn) return;
    document.addEventListener("click", function withdraw(ev) {
      if (undoBtn.isConnected && note.contains(ev.target)) return;
      document.removeEventListener("click", withdraw, true);
      if (undoBtn.isConnected) toastDismiss();
    }, true);
  }

  // ---- ADR 0097: seen without speaking, one answer per suggested scene, with Undo ----
  function paintSeen(id) {
    const card = cardOf(id), e = byId(id);
    if (!card || !e) return;
    for (const li of card.querySelectorAll("li.seen-sug")) {
      const row = (e.seen || []).find(s => s.scene === li.dataset.scene);
      const pressed = P.seenPressed(row ? row.answer : null);
      for (const b of li.querySelectorAll("button[data-seen]")) {
        const on = b.dataset.seen === pressed;
        b.setAttribute("aria-pressed", String(on));
        b.toggleAttribute("data-saved", on);
      }
    }
  }
  const seenBusy = new Set(); // "id|scene" with a post in flight: a double click sends one
  async function answerSeen(id, scene, value) {
    const e = byId(id), row = (e.seen || []).find(s => s.scene === scene), body = P.seenBody(id, scene, value);
    const slot = `${id}|${scene}`;
    if (!row || !body || seenBusy.has(slot) || P.seenPressed(row.answer) === value) return;
    seenBusy.add(slot);
    let r;
    try { r = await post(url, body); } catch (err) { toast(String(err.message || err), true); return; } finally { seenBusy.delete(slot); }
    row.answer = body.accept;
    paintSeen(id);
    let undoing = false;
    toast(P.seenToast(nameOf(id), scene, body.accept), false, async () => {
      if (undoing) return;
      undoing = true;
      try {
        await post(`/api/correction/${encodeURIComponent(r.recorded[0])}/revert`);
        await refreshEntity(id, "undone");
      } catch (err) { toast(String(err.message || err), true); }
    });
  }

  // ---- each card: fields, actions, tiles ----
  for (const card of root.querySelectorAll("article.entity")) wire(card);
  function wire(card) {
    const id = card.dataset.id;
    card.querySelector("h2").tabIndex = -1;
    const sp = card.querySelector("select.speaker");
    const lock = P.speakerLock(root.dataset.method, (byId(id) || {}).speaker);
    sp.disabled = lock.disabled;
    card.querySelector("span.speaker-note").textContent = lock.note;
    const info0 = labels[sp.value] || null, label0 = card.querySelector("input.label").value;
    // on load only a lock applies; a label equal to the linked role's suggestion still counts as untouched
    let st = { last: info0 && info0.suggest === label0 ? label0 : null, kept: null };
    if (info0 && info0.locked) st = applyLabel(card, st);
    card._saved = valuesOf(card); // what the server rendered (after a lock's label): the base for "unsaved"
    fillPlaced(card); // after the snapshot, so a filled-in description counts as unsaved until Save
    card.addEventListener("input", e => { if (e.target.closest(".fields")) update(); });
    sp.addEventListener("change", () => {
      st = applyLabel(card, st);
      retitle(card);
      update();
    });
    card.addEventListener("click", async ev => {
      const t = ev.target;
      if (t.closest("button.prev")) step(-1);
      else if (t.closest("button.next")) step(1);
      else if (t.closest("button.all")) { if (clist.hidden) openList(); else closeList(true); }
      else if (t.closest("li.seen-sug button[data-seen]")) {
        answerSeen(id, t.closest("li.seen-sug").dataset.scene, t.closest("button").dataset.seen);
      } else if (t.closest(".seg button[data-answer]")) answer(t.closest("figure.tile"), t.closest("button").dataset.answer);
      else if (t.closest("button.tsplit-toggle")) {
        const scene = frameOf(byId(id), t.closest("figure.tile").dataset.key).scene, set = ticked(id);
        if (set.has(scene)) set.delete(scene); else set.add(scene);
        paintAll(); // every tile of that scene follows
        update();
      } else if (t.closest("button.more")) {
        const e = byId(id), grid = gridOf(id), add = (e.frames || []).filter(f => !f.shown);
        opened.add(id);
        const tiles = add.map(f => tile(e, f));
        grid.append(...tiles);
        tiles.forEach(paint);
        update();
        tiles[0]?.querySelector(".seg button[data-answer=keep]").focus();
      } else if (t.closest("button.rest")) keepRest(byId(id));
      else if (t.closest("button.save")) save(card);
      else if (t.closest("img.place-target")) {
        const img = t.closest("img.place-target"), at = P.placeFromClick(img.getBoundingClientRect(), ev.clientX, ev.clientY);
        if (!at) return;
        try {
          await post(url, { action: "place", id, scene: img.dataset.scene, shot: Number(img.dataset.shot), ...at });
          await refreshEntity(id, "placed");
        } catch (err) { toast(String(err.message || err), true); }
      } else if (t.closest("button.split")) {
        const e = byId(id), placed = [...new Set((e.picked || []).map(p => p[0]))];
        const scenes = placed.filter(s => ticked(id).has(s)), problem = P.splitProblem(scenes, placed.length);
        if (problem) toast(problem, true); else sendPage({ action: "split", id, scenes }, id);
      } else if (t.closest("button.merge")) showMerge(card, t.closest("button.merge"));
      else if (t.closest("button.merge-choice")) {
        const keep = t.closest("button.merge-choice").dataset.keep;
        sendPage({ action: "merge", keep, drop: id }, keep);
      }
    });
  }
  async function save(card) {
    const id = card.dataset.id, v = valuesOf(card);
    try {
      await post(url, { action: "edit", id, label: v.label, full: v.full, speaker: v.speaker || null });
    } catch (err) { toast(String(err.message || err), true); return; }
    card._saved = v;
    for (const f of card.querySelectorAll(".filled")) f.classList.remove("filled");
    card.querySelector("header.chead").dataset.label = v.label;
    retitle(card);
    try { await refreshEntity(id, "saved"); } catch (err) { toast(String(err.message || err), true); return; }
    update();
    toast(`Saved ${nameOf(id)}.`);
  }

  if (confirmBtn) confirmBtn.addEventListener("click", () => {
    sendPage({ action: "confirm", ack_skipped: ack ? ack.checked : false });
  });

  // ---- keys on the document ----
  const inField = n => !!(n && n.closest && n.closest("input, textarea, select"));
  document.addEventListener("keydown", e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { // saves the shown card, not the page
      e.preventDefault();
      if (cur) cardOf(cur).querySelector("button.save").click();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || inField(e.target) || document.querySelector("dialog[open]")) return;
    const onImage = !!e.target.closest?.("button.thumb, img.place-target");
    if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && !onImage) {
      e.preventDefault();
      step(e.key === "ArrowLeft" ? -1 : 1);
    } else if (e.key === "[" || e.key === "]") {
      e.preventDefault();
      step(e.key === "[" ? -1 : 1);
    } else if (e.key === "/") {
      e.preventDefault();
      openList();
    }
  });

  const first = fromHash();
  show(first && byId(first) ? first : root.dataset.open || ids[0], { focus: false });
})();
