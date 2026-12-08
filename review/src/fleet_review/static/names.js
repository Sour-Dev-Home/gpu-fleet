// The names page (ADR 0070, ADR 0088): the DOM only. Every rule (filters, bodies, the card's steps, an open row's
// changes, what an answer means) is in names-plan.js, tested in Node. Every string from the server reaches the page
// through textContent.
"use strict";
(function () {
  if (!document.getElementById("names-list")) return;
  const P = window.NamesPlan, B = window.BiblePlan;
  const $ = (s, n = document) => n.querySelector(s);
  const list = $("#names-list");
  const articles = () => [...list.querySelectorAll("article.nrow")];
  const rowOf = a => ({ id: a.id, speaker: a.dataset.speaker, forms: a.dataset.search.split("\n"), group: a.dataset.group,
                        kind: a.dataset.kind, chapters: a.dataset.chapters ? a.dataset.chapters.split(" ") : [],
                        captured: a.dataset.captured === "1", revealIn: a.dataset.reveal || "", unset: a.dataset.unset === "1" });
  const candOf = i => ({ kind: i.dataset.kind, index: Number(i.dataset.index), event: i.dataset.event,
                         order: Number(i.dataset.order), approximate: i.dataset.approximate === "true",
                         chapter: i.dataset.chapter });
  const NOTE = "fleet-names-note", CARD = "fleet-names-card", PER = "fleet-names-per", HIDE = "fleet-names-hide";

  // ---- after a save the page reloads on the row or the card; a note set before the reload is shown after it ----
  // The page puts the reopened row in view itself: the browser's own restoration would scroll elsewhere (review M2).
  history.scrollRestoration = "manual";
  // pin (card saves only): a name's id keeps the card on that name through the reload, null lets it move on
  function reloadAt(id, note, pin) {
    if (note) sessionStorage.setItem(NOTE, note);
    const search = pin === undefined ? location.search : P.cardSearch(location.search, pin);
    history.replaceState(null, "", `${location.pathname}${search}${id ? "#" + id : ""}`);
    location.reload();
  }
  const problem = $("#names-problem"), rewrite = $("#names-rewrite");
  // rowId: the row (or "card") to come back to; undoControl puts back a control flipped for a refused change
  // Returns true when the page is about to reload (P.reloads), so the caller keeps its buttons blocked.
  function answer(status, json, rowId, ok, what, undoControl) {
    const r = P.onAnswer(status, json, what, rowId);
    if (r.do === "go") { ok(); return true; }
    if (rowId === "card") sessionStorage.removeItem(CARD); // not saved, or not known: the card starts again
    if (r.do === "refresh") { reloadAt(rowId, r.note); return true; }
    if (r.do === "reload") { reloadAt(r.rowId, r.note); return true; } // maybe stored: show the server's state (re-review N4)
    if (r.undoControl && undoControl) undoControl();
    toast(r.message, true);
    if (r.do === "rewrite") { // the change is in the log; a file was not rewritten: offer the one action that heals it
      problem.querySelector("p").textContent = r.message;
      rewrite.dataset.basedOn = r.basedOn;
      rewrite.dataset.row = r.rowId || ""; // Rewrite comes back to this row (review M5)
      rewrite.hidden = false;
      problem.hidden = false;
      problem.scrollIntoView({ block: "nearest" });
    }
    return false;
  }
  // One save at a time: while one is in flight the card's answer buttons and the table Save are blocked (a double click
  // or a held Enter would send it twice, and the second post meets a 409 for a save that worked). A save that ends in
  // a reload keeps them blocked until the new page replaces this one; a refused one lets them go again, each in the
  // state the page says now (a box emptied or a row put back to clean during the flight stays off), never a saved one.
  let busy = false;
  let settleCard = () => {}; // set by the card: Keep follows its box
  const settleRow = a => { if (a) updateSave(a); };
  const BLOCKS = "#card button.ans, #names-list button.save-edit";
  async function guarded(fn) {
    if (busy) return;
    busy = true;
    for (const b of document.querySelectorAll(BLOCKS)) if (!b.disabled) { b.disabled = true; b.dataset.busy = "1"; }
    let reloading = false;
    try { reloading = await fn(); } finally {
      if (!reloading) {
        busy = false;
        const locked = [...document.querySelectorAll("[data-busy]")];
        for (const b of locked) { b.disabled = false; delete b.dataset.busy; }
        settleCard(); // then the rules decide again, from the page as it is now
        // every row, not only the ones whose Save was locked: a clean row's Save was never locked, and an edit made
        // during the flight was skipped by the input handler (it waits while busy)
        for (const a of articles()) settleRow(a);
      }
    }
  }
  async function call(url, body) {
    try {
      const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body || {}) });
      let json = null;
      try { json = await r.json(); } catch { /* not JSON: onAnswer words it */ }
      return [r.status, json];
    } catch (e) {
      return [0, { detail: `the server did not answer (${e.message})` }];
    }
  }
  const send = (a, action, extra, undoControl) => {
    if (busy && undoControl) undoControl(); // a checkbox flipped while a save is in flight: not sent, so put it back
    return guarded(() => sendNow(a, action, extra, undoControl));
  };
  const sendNow = async (a, action, extra, undoControl) => {
    const body = P.body(action, a.dataset.speaker, { basedOn: list.dataset.basedOn, ...extra });
    const [status, json] = await call("/api/names", body);
    return answer(status, json, a.id, () => reloadAt(a.id, P.NOTES.saved), "save", undoControl);
  };
  rewrite.addEventListener("click", async () => {
    const [status, json] = await call("/api/names", P.body("rewrite", null, { basedOn: rewrite.dataset.basedOn }));
    answer(status, json, null, () => reloadAt(rewrite.dataset.row || null, P.NOTES.rewritten));
  });

  // ---- the card (ADR 0088): the next name, one step shown at a time; Back is the page's own ----
  const card = $("#card[data-steps]");
  let focusCard = () => {};
  if (card) {
    const steps = card.dataset.steps.split(" ");
    const cur = { box: card.dataset.box, forms: JSON.parse(card.dataset.forms), exact: card.dataset.exact === "1",
                  kind: card.dataset.kind };
    const stepEl = s => $(`.step[data-step='${s}']`, card);
    const state = P.cardResume(sessionStorage.getItem(CARD), card.dataset.id, steps);
    sessionStorage.removeItem(CARD);
    const show = (step, focus) => {
      state.step = step;
      for (const s of steps) stepEl(s).hidden = s !== step;
      for (const li of card.querySelectorAll(".steps li")) {
        li.classList.toggle("done", state.done.includes(li.dataset.step));
        if (li.dataset.step === step) li.setAttribute("aria-current", "step"); else li.removeAttribute("aria-current");
      }
      if (focus) $(".q", stepEl(step)).focus();
    };
    focusCard = () => show(state.step, true);
    const markDone = step => { state.done = [...state.done.filter(d => d !== step), step]; };
    // the step a save's reload comes back to, for this name only (NamesPlan.cardResume)
    const keep = step => sessionStorage.setItem(CARD, JSON.stringify({ id: card.dataset.id, step, done: state.done }));
    const post = (step, r) => guarded(async () => {
      const [action, x] = r.post;
      const [status, json] = await call("/api/names", P.body(action, card.dataset.cardSpeaker, x));
      return answer(status, json, "card", () => {
        if (r.last) sessionStorage.removeItem(CARD);
        else if (r.stay) keep(step);
        else { markDone(step); keep(P.nextStep(steps, step)); }
        reloadAt("card", action === "wait" ? P.NOTES.waited : P.NOTES.saved, r.last ? null : card.dataset.id);
      }, "save");
    });
    card.addEventListener("click", e => {
      const b = e.target.closest("button");
      if (!b) return;
      const step = b.closest(".step")?.dataset.step;
      if (b.matches(".play")) { e.preventDefault(); play(b); return; }
      if (b.matches(".back")) { // the step before, with its saved answer lit (the server rendered it)
        const prev = state.done.at(-1) || steps[steps.indexOf(state.step) - 1];
        if (prev) { state.done = state.done.filter(d => d !== prev); show(prev, true); }
        return;
      }
      if (b.matches("[data-open]")) {
        const panel = document.getElementById(b.dataset.open);
        panel.hidden = !panel.hidden;
        b.setAttribute("aria-expanded", String(!panel.hidden));
        if (!panel.hidden) $("textarea", panel).focus();
        return;
      }
      if (!b.matches("button.ans") || b.disabled) return;
      const picked = $(".cand input:checked", card), field = $("#card-box"), spell = $("#card-forms-t");
      const r = P.cardAnswer(step, b.dataset.answer, cur, { basedOn: list.dataset.basedOn,
        box: field ? field.value : cur.box, formsText: spell ? spell.value : "", cand: picked ? candOf(picked) : null });
      if (r.refuse) return; // a blank box: the button is disabled with its reason, this is only a backstop
      if (r.post) { post(step, r); return; }
      markDone(step);
      const next = P.nextStep(steps, step);
      if (next) show(next, true);
    });
    card.addEventListener("change", async e => {
      const t = e.target;
      if (t.matches(".cand input[type=radio]")) {
        for (const lab of card.querySelectorAll("label.cand")) lab.classList.toggle("sel", lab.contains(t));
        const from = $("button.ans.from", card);
        from.disabled = false;
        from.nextElementSibling.textContent = `Usable from ${P.lineLabel(candOf(t))}`;
      } else if (t.matches("input.shared-ok")) {
        if (busy) { t.checked = !t.checked; return; } // a second click while a save is in flight: not sent, put it back
        const undoBox = () => { t.checked = !t.checked; };
        await guarded(async () => {
          const [status, json] = await call("/api/names", P.body("shared", null,
            { basedOn: list.dataset.basedOn, form: t.dataset.form, on: t.checked }));
          return answer(status, json, "card", () => { keep(state.step); reloadAt("card", P.NOTES.saved, card.dataset.id); }, "save",
                        undoBox);
        });
      }
    });
    const field = $("#card-box");
    if (field) {
      const keepBtn = $("button.ans[data-answer=box]", card); // its label follows the field
      const hint = $("#card-box-why", card);
      settleCard = () => { keepBtn.disabled = P.boxBlank(field.value); };
      field.addEventListener("input", () => {
        keepBtn.textContent = `Keep “${field.value.trim()}”`;
        const blank = P.boxBlank(field.value);
        if (!busy) keepBtn.disabled = blank; // a save in flight keeps it blocked itself
        hint.textContent = blank ? P.BOX_REASON : "";
        hint.hidden = !blank;
        if (blank) keepBtn.setAttribute("aria-describedby", "card-box-why"); else keepBtn.removeAttribute("aria-describedby");
      });
      // a held key repeats Enter: only the first press answers
      field.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); if (!e.repeat) keepBtn.click(); } });
      if (P.boxBlank(field.value)) field.dispatchEvent(new Event("input"));
    }
    show(state.step, false);
  }

  // ---- filters: search, the filter buttons, the chapter, and the "hide not captured" setting ----
  const params = new URLSearchParams(location.search);
  const search = $("#names-search"), chapter = $("#names-chapter"), none = $("#names-none");
  const hide = $("#hide-uncaptured"), per = $("#per-kind");
  const segs = [...document.querySelectorAll(".seg button[data-filter]")];
  const asked = params.get("filter"); // "undecided" has no button: the queue's names item links to it
  let filter = segs.some(b => b.dataset.filter === asked) || asked === "undecided" ? asked : "all";
  search.value = params.get("q") || "";
  if ([...chapter.options].some(o => o.value === params.get("chapter"))) chapter.value = params.get("chapter");
  hide.checked = localStorage.getItem(HIDE) === "1";
  per.value = localStorage.getItem(PER) === "5" ? "5" : "3";
  function applyFilters() {
    const shown = new Set(P.filterRows(articles().map(rowOf),
      { query: search.value, filter, chapter: chapter.value, hideUncaptured: hide.checked }));
    for (const a of articles()) a.hidden = !shown.has(a.id) && !a.classList.contains("open");
    none.hidden = articles().some(a => !a.hidden);
    for (const b of segs) b.setAttribute("aria-pressed", String(b.dataset.filter === filter));
    const p = new URLSearchParams(); // the URL keeps the filters, so a save comes back to the same list
    if (search.value) p.set("q", search.value);
    if (filter !== "all") p.set("filter", filter);
    if (chapter.value) p.set("chapter", chapter.value);
    const q = P.cardSearch(p.toString(), P.decideOf(location.search)).replace(/^\?/, ""); // the card's pin stays (ADR 0088)
    history.replaceState(null, "", `${location.pathname}${q ? "?" + q : ""}${location.hash}`);
  }
  search.addEventListener("input", applyFilters);
  chapter.addEventListener("change", applyFilters);
  hide.addEventListener("change", () => { localStorage.setItem(HIDE, hide.checked ? "1" : "0"); applyFilters(); });
  for (const b of segs) b.addEventListener("click", () => { filter = b.dataset.filter; applyFilters(); });

  // ---- the "Candidates per kind" setting ----
  function applyPer() {
    const n = Number(per.value);
    for (const a of articles()) {
      let hidden = 0;
      for (const lab of a.querySelectorAll("label.cand")) {
        const i = lab.querySelector("input");
        lab.hidden = !P.candVisible({ ...candOf(i), checked: i.checked }, n);
        if (lab.hidden) hidden += 1;
      }
      const more = a.querySelector("p.more");
      if (more) { more.textContent = P.moreText(Number(more.dataset.more), hidden); more.hidden = !more.textContent; }
    }
  }
  per.addEventListener("change", () => { localStorage.setItem(PER, per.value); applyPer(); });

  // ---- one row open at a time: its detail, the URL hash, the focus ----
  function closeRow(a) {
    a.classList.remove("open");
    $(".detail", a).hidden = true;
    $(".open-row", a).setAttribute("aria-expanded", "false");
    syncPrimary();
  }
  function openRow(a, focus) {
    for (const o of articles()) if (o !== a && o.classList.contains("open")) closeRow(o);
    if (a.hidden) { filter = "all"; search.value = ""; chapter.value = ""; hide.checked = false; }
    a.classList.add("open");
    $(".detail", a).hidden = false;
    $(".open-row", a).setAttribute("aria-expanded", "true");
    applyFilters();
    history.replaceState(null, "", `${location.pathname}${location.search}#${a.id}`);
    a.scrollIntoView({ block: "start" });
    if (focus) $(".open-row", a).focus({ preventScroll: true });
    syncPrimary();
  }
  const toggle = a => a.classList.contains("open") ? (closeRow(a), applyFilters()) : openRow(a, true);
  // one primary (ADR 0093 Names 1-2): while a table row is open its Save changes is the page's one accent fill, so the
  // card's lit buttons (Keep, From this line, Not in the lines loaded yet) step down, and take it back on close
  const cardPrimaries = card ? [...card.querySelectorAll("button.p")] : [];
  const syncPrimary = () => {
    const open = !!list.querySelector("article.nrow.open");
    for (const b of cardPrimaries) b.classList.toggle("p", !open);
  };
  function openHash(focus) {
    const id = P.hashId(location.hash);
    if (id === "card") { if (focus) focusCard(); return; }
    const a = id && document.getElementById(id);
    if (a && a.matches("article.nrow")) openRow(a, !!focus);
  }
  window.addEventListener("hashchange", () => openHash(true)); // a To do link: what it names takes the focus

  // ---- an open row: its fields, its one Save and the count of unsaved changes (ADR 0088) ----
  const pending = new Map(); // row id -> the chosen line, or "unset" for back to undecided
  const exactBox = a => $("input.exact-case", a);
  const now = a => ({ box: $("input.box", a).value, forms: P.parseForms($("textarea.forms", a).value),
                      exactCase: !!exactBox(a) && exactBox(a).checked, moment: pending.get(a.id) ?? null });
  const held = a => ({ box: $("input.box", a).defaultValue, forms: P.parseForms($("textarea.forms", a).defaultValue),
                       exactCase: !!exactBox(a) && exactBox(a).defaultChecked });
  function updateSave(a) {
    const n = P.dirtyCount(held(a), now(a));
    const box = $("input.box", a), blank = P.boxBlank(box.value), was = $("p.changed", a);
    const save = $("button.save-edit", a), why = $(".decide .reason", a), dirty = $(".decide .dirty", a);
    if (!busy) save.disabled = P.saveBlocked(n, blank);
    const line = P.saveLine(n, blank);
    // rule 3 (ADR 0091): a reason only while Save is disabled; "Not saved" only when it is true (ADR 0093 Names 4)
    why.textContent = line.reason || "";
    why.hidden = !save.disabled || !line.reason;
    dirty.hidden = !line.dirty;
    if (save.disabled && line.reason) save.setAttribute("aria-describedby", why.id); else save.removeAttribute("aria-describedby");
    was.textContent = `Changed from “${box.defaultValue}”.`;
    was.hidden = box.value.trim() === box.defaultValue.trim();
  }
  list.addEventListener("input", e => {
    const a = e.target.closest("article.nrow");
    if (a && e.target.matches("input.box, textarea.forms, input.exact-case")) updateSave(a);
  });
  list.addEventListener("change", e => {
    const t = e.target, a = t.closest("article.nrow");
    if (!a) return;
    if (t.matches(".cand input[type=radio]")) {
      for (const lab of a.querySelectorAll("label.cand")) lab.classList.toggle("sel", lab.contains(t));
      pending.set(a.id, candOf(t));
      const u = $("button.undecide", a);
      if (u) u.setAttribute("aria-pressed", "false");
      updateSave(a);
    } else if (t.matches("input.shared-ok")) {
      send(a, "shared", { form: t.dataset.form, on: t.checked }, () => { t.checked = !t.checked; });
    } else if (t.matches("input.exact-case")) updateSave(a);
  });
  list.addEventListener("click", e => {
    const a = e.target.closest("article.nrow");
    if (!a) return;
    const b = e.target.closest("button");
    if (!b) { if (e.target.closest(".rsum") && !e.target.closest("a")) toggle(a); return; }
    if (b.matches(".open-row")) toggle(a);
    else if (b.matches(".play")) { e.preventDefault(); play(b); }
    else if (b.matches("button.choose")) {
      const c = document.getElementById(b.getAttribute("aria-controls"));
      c.hidden = !c.hidden;
      b.setAttribute("aria-expanded", String(!c.hidden));
    } else if (b.matches("button.undecide")) {
      const on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      for (const i of a.querySelectorAll(".cand input:checked")) i.checked = false;
      for (const lab of a.querySelectorAll("label.cand")) lab.classList.remove("sel");
      if (on) pending.set(a.id, "unset"); else pending.delete(a.id);
      updateSave(a);
    } else if (b.matches("button.save-edit")) {
      const m = pending.get(a.id) ?? null, ex = exactBox(a);
      send(a, P.saveAction(m), { box: $("input.box", a).value, formsText: $("textarea.forms", a).value,
        exactCase: ex ? ex.checked : undefined, ...(m && m !== "unset" ? { cand: m } : {}) });
    } else if (b.matches("button.to-kind")) send(a, "kind", { kind: b.dataset.kind });
    else if (b.matches("button.unwait")) send(a, "unwait", {});
    else if (b.matches("button.keep-moment")) send(a, "keep", { known: JSON.parse(a.dataset.known) });
  });

  // ---- Undo the last change (the rail) ----
  const undo = $("#names-undo");
  async function runUndo() {
    const [status, json] = await call(`/api/correction/${encodeURIComponent(undo.dataset.id)}/revert`);
    answer(status, json, null, () => reloadAt(null, P.NOTES.undone), "undo");
  }
  if (undo) undo.addEventListener("click", runUndo);

  // ---- Play: the line's clip in the lightbox, fetched only on click (preload=none) ----
  const box = $("#lightbox"), video = $("video", box), cap = $("p.dim", box);
  let clip = null;
  function play(b) {
    const t = Number(b.dataset.t), end = b.dataset.end === "" ? null : Number(b.dataset.end);
    clip = { scene: b.dataset.scene, ...B.clipOf(t, end, B.LINE_LEAD) };
    cap.textContent = b.getAttribute("aria-label") || "";
    video.src = B.clipUrl(clip.scene, clip);
    if (!box.open) box.showModal();
    video.play().catch(() => {});
  }
  $("button.close", box).addEventListener("click", () => box.close());
  box.addEventListener("close", () => { video.pause(); video.removeAttribute("src"); video.load(); });
  video.addEventListener("timeupdate", () => { if (clip && video.currentTime >= clip.to - clip.from) video.pause(); });

  // ---- on load ----
  applyFilters();
  applyPer();
  const note = sessionStorage.getItem(NOTE);
  sessionStorage.removeItem(NOTE);
  const load = P.onLoad(note);
  openHash(load.focus); // after a save's reload the reopened row, or the card's question, takes the focus (review M2)
  const said = P.loadToast(note, undo ? undo.dataset.said : "");
  if (said) toast(said.message, said.error, said.undo && undo ? runUndo : null);
})();
