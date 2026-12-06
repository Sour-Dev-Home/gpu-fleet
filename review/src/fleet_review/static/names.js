// The names page (ADR 0070): the DOM only. Every rule (filters, labels, bodies, where to go next, what an answer
// means) is in names-plan.js, tested in Node. Every string from the server reaches the page through textContent.
"use strict";
(function () {
  if (!document.getElementById("names-list")) return;
  const P = window.NamesPlan, B = window.BiblePlan;
  const $ = (s, n = document) => n.querySelector(s);
  const list = $("#names-list");
  const articles = () => [...list.querySelectorAll("article.nrow")];
  const rowOf = a => ({ id: a.id, speaker: a.dataset.speaker, forms: a.dataset.search.split("\n"), group: a.dataset.group,
                        chapters: a.dataset.chapters ? a.dataset.chapters.split(" ") : [], captured: a.dataset.captured === "1",
                        revealIn: a.dataset.reveal || "", unset: a.dataset.unset === "1" });
  const NOTE = "fleet-names-note", PER = "fleet-names-per", HIDE = "fleet-names-hide";

  // ---- after a save the page reloads on the row to show next; a note set before the reload is shown after it ----
  // The page puts the reopened row in view itself: the browser's own restoration would scroll elsewhere (review M2).
  history.scrollRestoration = "manual";
  function reloadAt(id, note) {
    if (note) sessionStorage.setItem(NOTE, note);
    history.replaceState(null, "", `${location.pathname}${location.search}${id ? "#" + id : ""}`);
    location.reload();
  }
  const problem = $("#names-problem"), rewrite = $("#names-rewrite");
  // what: "undo" for the rail's Undo; undoControl puts back a control flipped for a change that was refused
  function answer(status, json, row, ok, what, undoControl) {
    const r = P.onAnswer(status, json, what, row ? row.id : null);
    if (r.do === "go") return ok();
    if (r.do === "refresh") return reloadAt(row ? row.id : null, r.note);
    if (r.do === "reload") return reloadAt(r.rowId, r.note); // maybe stored: show the server's state (re-review N4)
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
  async function send(row, action, extra, undoControl) {
    const body = P.body(action, row ? row.dataset.speaker : null, { basedOn: list.dataset.basedOn, ...extra });
    const [status, json] = await call("/api/names", body);
    answer(status, json, row, () => {
      if (!row) return reloadAt(null, P.NOTES.saved);
      const shown = articles().filter(a => !a.hidden || a === row).map(rowOf);
      reloadAt(P.afterSave(action, shown, row.id), P.NOTES.saved);
    }, "save", undoControl);
  }
  rewrite.addEventListener("click", async () => {
    const [status, json] = await call("/api/names", P.body("rewrite", null, { basedOn: rewrite.dataset.basedOn }));
    answer(status, json, null, () => reloadAt(rewrite.dataset.row || null, P.NOTES.rewritten));
  });

  // ---- filters: search, the group buttons, the chapter, and the "hide not captured" setting ----
  const params = new URLSearchParams(location.search);
  const search = $("#names-search"), chapter = $("#names-chapter"), none = $("#names-none");
  const hide = $("#hide-uncaptured"), per = $("#per-kind");
  const segs = [...document.querySelectorAll(".seg button[data-filter]")];
  let filter = segs.some(b => b.dataset.filter === params.get("filter")) ? params.get("filter") : "all";
  search.value = params.get("q") || "";
  if ([...chapter.options].some(o => o.value === params.get("chapter"))) chapter.value = params.get("chapter");
  hide.checked = localStorage.getItem(HIDE) === "1";
  per.value = localStorage.getItem(PER) === "5" ? "5" : "3";
  function applyFilters() {
    const shown = new Set(P.filterRows(articles().map(rowOf),
      { query: search.value, filter, chapter: chapter.value, hideUncaptured: hide.checked }));
    for (const a of articles()) a.hidden = !shown.has(a.id) && !a.classList.contains("open");
    for (const g of list.querySelectorAll(".grp")) { // a group header goes with its rows
      let n = g.nextElementSibling, any = false;
      for (; n && !n.classList.contains("grp"); n = n.nextElementSibling) any = any || !n.hidden;
      g.hidden = !any;
    }
    none.hidden = articles().some(a => !a.hidden);
    for (const b of segs) b.setAttribute("aria-pressed", String(b.dataset.filter === filter));
    const p = new URLSearchParams(); // the URL keeps the filters, so a save comes back to the same list
    if (search.value) p.set("q", search.value);
    if (filter !== "all") p.set("filter", filter);
    if (chapter.value) p.set("chapter", chapter.value);
    const q = p.toString();
    history.replaceState(null, "", `${location.pathname}${q ? "?" + q : ""}${location.hash}`);
  }
  search.addEventListener("input", applyFilters);
  chapter.addEventListener("change", applyFilters);
  hide.addEventListener("change", () => { localStorage.setItem(HIDE, hide.checked ? "1" : "0"); applyFilters(); });
  for (const b of segs) b.addEventListener("click", () => { filter = b.dataset.filter; applyFilters(); });

  // ---- the "Candidates per kind" setting ----
  const candOf = i => ({ kind: i.dataset.kind, index: Number(i.dataset.index), event: i.dataset.event,
                         order: Number(i.dataset.order), approximate: i.dataset.approximate === "true",
                         chapter: i.dataset.chapter });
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
  const nameOf = a => $(".nm", a).firstChild.textContent;
  function closeRow(a) {
    a.classList.remove("open");
    $(".detail", a).hidden = true;
    const b = $(".open-row", a);
    b.setAttribute("aria-expanded", "false");
    b.setAttribute("aria-label", `Open ${nameOf(a)}`);
    b.textContent = "›";
  }
  function openRow(a, focus) {
    for (const o of articles()) if (o !== a && o.classList.contains("open")) closeRow(o);
    if (a.hidden) { filter = "all"; search.value = ""; chapter.value = ""; hide.checked = false; }
    a.classList.add("open");
    $(".detail", a).hidden = false;
    const b = $(".open-row", a);
    b.setAttribute("aria-expanded", "true");
    b.setAttribute("aria-label", `Close ${nameOf(a)}`);
    b.textContent = "Close";
    applyFilters();
    history.replaceState(null, "", `${location.pathname}${location.search}#${a.id}`);
    a.scrollIntoView({ block: "start" });
    if (focus) ($(".cand input:checked", a) || $(".decide button:not([disabled])", a) || b).focus({ preventScroll: true });
  }
  const toggle = a => a.classList.contains("open") ? (closeRow(a), applyFilters()) : openRow(a, true);
  function openHash(focus) {
    const id = P.hashId(location.hash);
    const a = id && document.getElementById(id);
    if (a && a.matches("article.nrow")) openRow(a, !!focus);
  }
  window.addEventListener("hashchange", () => openHash(true)); // a To do link: the row it names takes the focus
  const next = $("#next-undecided");
  if (next) next.addEventListener("click", () => {
    const cur = articles().find(a => a.classList.contains("open"));
    const after = cur ? cur.id : null;
    const id = P.nextUndecided(articles().filter(a => !a.hidden).map(rowOf), after)
      || P.nextUndecided(articles().map(rowOf), after)
      || (cur && cur.dataset.unset === "1" ? cur.id : null);
    if (id) openRow(document.getElementById(id), true);
  });

  // ---- a row's controls ----
  const exactBox = a => $("input.exact-case", a);
  const fields = a => ({ box: $("input.box", a).value, formsText: $("textarea.forms", a).value,
                         exactCase: exactBox(a) ? exactBox(a).checked : undefined });
  function updateSave(a) {
    const box = $("input.box", a), forms = $("textarea.forms", a), ex = exactBox(a);
    const st = P.editState({ box: box.defaultValue, forms: P.parseForms(forms.defaultValue), exactCase: !!ex && ex.defaultChecked },
                           { box: box.value, forms: P.parseForms(forms.value), exactCase: !!ex && ex.checked });
    const later = $("button.save-later", a); // an undecided row's Save, decide later (ADR 0087): its label stays
    if (later) later.disabled = !st.changed;
    const btn = $("button.save-edit", a);
    if (!btn) return;
    btn.disabled = !st.changed;
    btn.classList.toggle("p", st.changed);
    btn.textContent = st.label;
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
      const k = $("button.known.p", a); // an undecided row's button names the moment; "Move the moment here" stays
      if (k) k.textContent = P.knownLabel(candOf(t));
    } else if (t.matches("input.shared-ok")) {
      send(a, "shared", { form: t.dataset.form, on: t.checked }, () => { t.checked = !t.checked; });
    } else if (t.matches("select.kind")) {
      const saved = [...t.options].find(o => o.defaultSelected); // what the server holds
      send(a, "kind", { kind: t.value }, () => { if (saved) t.value = saved.value; });
    }
  });
  list.addEventListener("click", e => {
    const a = e.target.closest("article.nrow");
    if (!a) return;
    const b = e.target.closest("button");
    if (!b) { if (e.target.closest(".rsum")) toggle(a); return; }
    const undecided = a.dataset.group === "undecided" || a.dataset.group === "role?";
    if (b.matches(".open-row")) toggle(a);
    else if (b.matches(".play")) { e.preventDefault(); play(b); }
    else if (b.matches("button.known")) {
      const r = $(".cand input:checked", a);
      if (!r) { toast("Pick a moment first", true); return; }
      send(a, "decide", { cand: candOf(r), ...fields(a) });
    }
    else if (b.matches("button.never")) send(a, "never", undecided ? fields(a) : {});
    else if (b.matches("button.save-edit, button.save-later")) send(a, "edit", fields(a));
    else if (b.matches("button.keep-moment")) send(a, "keep", { known: JSON.parse(a.dataset.known) });
    else if (b.matches("button.confirm-role")) send(a, "kind", { kind: "role" });
    else if (b.matches("button.keep-name")) {
      const asName = $(".as-name", a);
      if (b.dataset.unset === "1" && asName) { asName.hidden = false; b.disabled = true; $("button.known", asName).focus(); }
      else send(a, "kind", { kind: "name" });
    }
  });

  // ---- Undo the last change (the rail) ----
  const undo = $("#names-undo");
  if (undo) undo.addEventListener("click", async () => {
    const [status, json] = await call(`/api/correction/${encodeURIComponent(undo.dataset.id)}/revert`);
    answer(status, json, null, () => reloadAt(null, P.NOTES.undone), "undo");
  });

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
  const load = P.onLoad(sessionStorage.getItem(NOTE));
  sessionStorage.removeItem(NOTE);
  openHash(load.focus); // after a save's reload the reopened row takes the focus (review M2)
  if (load.note) toast(load.note, load.error);
})();
