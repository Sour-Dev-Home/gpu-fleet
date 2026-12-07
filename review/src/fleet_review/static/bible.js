// The bible page (spec 2026-12-04 section 3; task 13g): every action is one POST; the server checks and logs it.
// post() (review.js) throws the server's sentence on a non-2xx answer, which toast() shows. The choices are in
// bible-plan.js (tested in Node); this file only reads and writes the DOM, every string through textContent.
"use strict";
(function () {
  const root = document.querySelector("div.bible");
  if (!root) return;
  const P = window.BiblePlan;
  const url = `/api/chapter/${root.dataset.chapter}/bible`;
  const entities = JSON.parse(root.dataset.entities || "[]");
  // A one-card action (save, add, remove) refreshes only that card from the server's page: no reload, no scroll
  // jump. A multi-card action (split, merge, confirm) reloads, and comes back to where the reviewer was.
  const SCROLL = "fleet-bible-scroll";
  // Typed text lives only in the page until Save: a refresh carries it over, and a whole-page reload waits for it.
  const valuesOf = card => ({ label: card.querySelector("input.label").value, full: card.querySelector(".full").value,
                              speaker: card.querySelector("select.speaker").value });
  const unsaved = card => P.unsavedFields(card._saved || {}, valuesOf(card));
  const send = async (body, id, focus, done) => {
    if (!id) {
      const problem = P.reloadProblem([...document.querySelectorAll("article.entity")]
        .filter(c => unsaved(c).length).map(c => c.dataset.id));
      if (problem) { toast(problem, true); return; }
    }
    try {
      await post(url, body);
      // a save sends the card's fields, so nothing typed is left to carry over
      if (id) { await refreshCard(id, focus, body.action !== "edit"); if (done) toast(done); }
      else { sessionStorage.setItem(SCROLL, String(window.scrollY)); location.reload(); }
    } catch (e) { toast(String(e.message || e), true); }
  };
  const back = sessionStorage.getItem(SCROLL);
  if (back != null) { sessionStorage.removeItem(SCROLL); window.scrollTo(0, Number(back)); }
  const cardOf = (doc, id) => doc.querySelector(`article.entity[data-id="${CSS.escape(id)}"]`);
  async function refreshCard(id, focus, keepTyped) {
    const r = await fetch(location.href, { credentials: "same-origin" });
    if (!r.ok) throw new Error(`saved, but the page could not refresh (${r.status}): reload it`);
    const doc = new DOMParser().parseFromString(await r.text(), "text/html");
    const fresh = cardOf(doc, id), old = cardOf(document, id);
    if (!fresh || !old) { location.reload(); return; } // the card is gone (merged): show the whole page
    entities.splice(0, entities.length, ...JSON.parse(doc.querySelector("div.bible").dataset.entities || "[]"));
    syncRail(doc);
    const typed = keepTyped ? valuesOf(old) : null, fields = keepTyped ? unsaved(old) : [];
    // keep the clicked control where it was on screen: the card's header can reflow (a pill, a count) above it
    // When the control is gone from the refreshed card, the card itself is the anchor on both sides (final re-review
    // N1: mixing the old control's top with the new card's jumped the page by the control's offset in the card).
    const ctl = card => (focus && card.querySelector(focus)) || null;
    const top = n => n.getBoundingClientRect().top;
    const before = { ctl: ctl(old) && top(ctl(old)), card: top(old) };
    const node = document.adoptNode(fresh);
    old.replaceWith(node);
    wire(node);
    // the speaker first: changing it can refill an untouched label, which the typed label then overrides
    if (fields.includes("speaker")) {
      node.querySelector("select.speaker").value = typed.speaker;
      node.querySelector("select.speaker").dispatchEvent(new Event("change"));
    }
    if (fields.includes("label")) node.querySelector("input.label").value = typed.label;
    if (fields.includes("full")) node.querySelector(".full").value = typed.full;
    updateState(node);
    for (const c of document.querySelectorAll("article.entity")) updateState(c); // the fresh rail lost the unsaved rows
    const now = ctl(node);
    window.scrollBy(0, now && before.ctl != null ? top(now) - before.ctl : top(node) - before.card);
    const f = focus && node.querySelector(focus);
    if (f) f.focus({ preventScroll: true });
  }
  // After a card refresh the rail's To do, Confirm and its reason come from the same fetched page: a Save can finish
  // an item. The server's state is kept apart (`server`), and updatePage applies P.confirmState on top of it: unsaved
  // cards can only disable Confirm, never enable it past the server's rule.
  const whyEl = document.querySelector(".phead .why"), confirmBtn = document.getElementById("confirm");
  const server = { disabled: !!(confirmBtn && confirmBtn.disabled), why: whyEl ? whyEl.textContent : "" };
  function syncRail(doc) {
    const pick = d => d.querySelector("aside.rail ul.todo, aside.rail .todo-none");
    const old = pick(document), fresh = pick(doc);
    if (old && fresh) old.replaceWith(document.adoptNode(fresh));
    const theirs = doc.getElementById("confirm"), theirWhy = doc.querySelector(".phead .why");
    if (theirs) server.disabled = theirs.disabled;
    if (theirWhy) server.why = theirWhy.textContent;
  }
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };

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
    const thumb = e.target.closest("button.thumb");
    if (thumb && !box.contains(thumb)) open(thumb, thumb.dataset.kind === "line"); // a speaker's line plays at once
  });

  // ---- merge: the other entities as thumbnail + label choices ----
  function showMerge(card, btn) {
    const panel = card.querySelector(".merge-choices");
    const opening = panel.hidden;
    panel.hidden = !opening;
    btn.setAttribute("aria-expanded", String(opening));
    if (!opening) return;
    panel.replaceChildren(el("p", "dim", `Merge ${card.dataset.id} into:`));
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
      b.append(el("span", null, `${c.label} (${c.id})`));
      panel.append(b);
    }
  }

  // ---- the label follows "Who is this": the protagonist locks it, a role box fills it while untouched ----
  const labels = JSON.parse(root.dataset.labels || "{}");
  function applyLabel(card, st) {
    const input = card.querySelector("input.label"), sel = card.querySelector("select.speaker");
    const draft = (entities.find(e => e.id === card.dataset.id) || {}).draft ?? null;
    const r = P.labelChoice(labels[sel.value] || null, input.value, draft, st.last, st.kept);
    input.value = r.label;
    input.readOnly = r.readOnly;
    input.title = r.readOnly ? "Set by the link: unlink to edit the label." : "";
    card.querySelector("header h3").dataset.label = r.label;
    return r;
  }

  // ---- the card's one frames grid (spec 2026-12-05, Bible card): every candidate and placed shot, captioned with
  // its scene, shot and dialogue line; picked ones offer "remove", greyed ones "add"; "not this one" per scene ----
  // the frames this page removed from a card, by card id: kept in its grid with "add" (P.keepRemoved)
  const removedOf = new Map();
  function showCandidates(card) {
    const e = entities.find(x => x.id === card.dataset.id), panel = card.querySelector("div.cands");
    const list = e ? P.keepRemoved(P.candidateChoices(e), removedOf.get(card.dataset.id)) : [];
    panel._list = list; // what a remove records (removedOf)
    panel.replaceChildren();
    const place = !!(e && e.needs_place); // ADR 0080: code could not locate this speaker; the reviewer clicks them
    panel.classList.toggle("place", place);
    if (!list.length) return;
    if (place && e.place) panel.append(el("p", "place-note", P.placeNote(e.place)));
    const frames = el("div", "frames");
    const ticks = new Set(); // the scenes whose first picked frame carries "not this one"
    for (const c of list) {
      const fig = el("figure", c.picked ? "cand picked" : c.removed ? "cand removed" : "cand");
      fig.dataset.scene = c.scene;
      const alt = `${c.scene} shot ${c.shot}`;
      if (place && c.src) {
        const wrap = el("div", "place-frame");
        const img = el("img", "place-target");
        Object.assign(img, { loading: "lazy", src: c.src, alt: `${alt}: click the speaker`, width: 320, height: 180 });
        Object.assign(img.dataset, { scene: c.scene, shot: String(c.shot) });
        wrap.append(img);
        const at = P.markerAt(e.place, c.scene, c.shot);
        if (at) { const m = el("span", "place-marker"); Object.assign(m.style, at); wrap.append(m); }
        fig.append(wrap);
        const t = el("button", "thumb view-large", "view large"); // the lightbox, as on the other cards
        t.type = "button";
        Object.assign(t.dataset, { scene: c.scene, t: c.t.toFixed(3), end: c.end == null ? "" : c.end.toFixed(3), kind: "shot", src: c.src, alt });
        fig.append(t);
      } else if (c.src) {
        // the same lightbox as the strips: click to see it large and play the shot with sound
        const t = el("button", "thumb");
        t.type = "button";
        Object.assign(t.dataset, { scene: c.scene, t: c.t.toFixed(3), end: c.end == null ? "" : c.end.toFixed(3), kind: "shot", src: c.src, alt });
        t.setAttribute("aria-label", `Show ${alt} large`);
        const img = el("img");
        Object.assign(img, { loading: "lazy", src: c.src, alt, width: 320, height: 180 });
        t.append(img);
        fig.append(t);
      } else fig.append(el("span", "thumb none", "no frame"));
      const cap = el("figcaption"), where = el("a", null, alt);
      where.href = `/scene/${encodeURIComponent(c.scene)}/listen`;
      cap.append(where);
      if (c.text) cap.append(el("span", "line", ` · “${c.text}”`));
      const row = el("div", "row");
      row.append(el("span", null, place ? "click the speaker" : c.picked ? "kept" : c.removed ? "removed" : "not added"));
      if (!place && c.picked && !ticks.has(c.scene)) { // a split moves whole scenes: one tick per scene
        ticks.add(c.scene);
        const lab = el("label", "check"), box = el("input", "not-this");
        box.type = "checkbox";
        box.dataset.scene = c.scene;
        lab.append(box, " not this one");
        row.append(lab);
      }
      if (c.toggle) {
        const b = el("button", "cand-toggle", c.label);
        b.type = "button";
        Object.assign(b.dataset, { scene: c.scene, shot: String(c.shot), on: String(c.on) });
        row.append(b);
      }
      fig.append(cap, row);
      frames.append(fig);
    }
    panel.append(frames);
  }

  // ADR 0080: the description fleet-pass2 bible --placed wrote for this card goes into its empty boxes, unsaved:
  // the reviewer reads it where it will live and keeps it with the ordinary Save
  // (ADR 0083: the note sits under each filled box; the card's "filled in, not saved" To do row says the rest)
  function fillPlaced(card) {
    const e = entities.find(x => x.id === card.dataset.id);
    const got = e ? P.placedOffer(e) : null, fill = P.placedFill(got, valuesOf(card));
    if (!got) return;
    for (const [sel, text] of [["input.label", fill.label], [".full", fill.full]]) {
      if (text == null) continue;
      const box = card.querySelector(sel);
      box.value = text;
      box.classList.add("filled");
      box.after(el("p", "flag", "filled from your click, not saved"));
    }
  }

  // ---- the card's state (ADR 0083): unsaved cards say so, carry the accent, and are listed in To do ----
  function todoList() {
    const rail = document.querySelector("aside.rail");
    if (!rail) return null;
    let ul = rail.querySelector("ul.todo");
    if (!ul) {
      ul = el("ul", "todo");
      const none = rail.querySelector(".todo-none");
      if (none) none.replaceWith(ul); else return null;
    }
    return ul;
  }
  // The page's own row for a card: kind "filled" (a description filled from the click, not saved yet: it stands in
  // for the server's "needs placing" row, which is hidden meanwhile), "unsaved" (typed edits), or null for none.
  // Rows keep the spec's order among the server's (bible-plan.TODO_ORDER).
  const TEXT = { filled: "filled in, not saved", unsaved: "not saved" };
  function setTodoRow(id, name, kind) {
    const ul = todoList();
    if (!ul) return;
    const href = `#card-${id}`;
    for (const li of ul.querySelectorAll("li[data-kind=place]"))
      if (li.querySelector("a")?.getAttribute("href") === href) li.hidden = kind === "filled";
    let mine = [...ul.querySelectorAll("li[data-unsaved]")].find(li => li.dataset.unsaved === id);
    if (mine && mine.dataset.kind !== kind) { mine.remove(); mine = null; }
    if (kind && !mine) {
      const li = el("li"), a = el("a");
      li.dataset.unsaved = id;
      li.dataset.kind = kind;
      a.href = href;
      a.append(el("span", null, `${name}: ${TEXT[kind]}`), el("span", "n", "save"));
      li.append(a);
      const rows = [...ul.children];
      ul.insertBefore(li, rows[P.todoInsertAt(rows.map(r => r.dataset.kind || ""), kind)] || null);
    } else if (kind) mine.querySelector("span").textContent = `${name}: ${TEXT[kind]}`;
    if (!ul.children.length) ul.replaceWith(el("p", "todo-none", "Nothing left to do."));
  }
  // The header follows the cards: "N of M cards saved", and Confirm's reason names the unsaved ones
  const summary = document.querySelector(".phead .pstat span:not(.pill)");
  function updatePage() {
    const all = [...root.querySelectorAll("article.entity")];
    const dirty = all.filter(c => unsaved(c).length).length;
    const saved = all.filter(c => ["saved", "no shots"].includes(c.querySelector(".state .pill").textContent)).length;
    if (summary) summary.textContent = P.savedLine(saved, all.length, summary.textContent);
    const c = P.confirmState(server, dirty);
    if (confirmBtn) {
      confirmBtn.disabled = c.disabled;
      // the reason is linked only while Confirm is disabled; enabled, it would read as what Confirm does
      if (c.disabled) confirmBtn.setAttribute("aria-describedby", "confirm-why");
      else confirmBtn.removeAttribute("aria-describedby");
    }
    if (whyEl) whyEl.textContent = c.why;
  }
  function updateState(card) {
    const e = entities.find(x => x.id === card.dataset.id) || {};
    const dirty = unsaved(card).length > 0;
    const pill = card.querySelector(".state .pill"), save = card.querySelector("button.save");
    const s = P.cardState(e, dirty);
    card.classList.toggle("needs", dirty || !!e.needs_place);
    pill.className = `pill ${s.kind}`;
    pill.textContent = s.text;
    save.classList.toggle("p", dirty);
    save.disabled = !dirty;
    save.textContent = dirty ? "Save" : "Saved";
    // rule 3 (ADR 0091): the reason only while Save is disabled (emptied too: a hidden line still describes)
    const why = card.querySelector(".card-actions .reason");
    if (why) { why.hidden = dirty; why.textContent = dirty ? "" : "Nothing changed"; }
    const filled = dirty && card.querySelector(".filled") !== null;
    setTodoRow(card.dataset.id, card.querySelector("header h3").textContent, filled ? "filled" : dirty ? "unsaved" : null);
    updatePage();
  }

  for (const card of root.querySelectorAll("article.entity")) wire(card);

  function wire(card) {
    showCandidates(card);
    const sp = card.querySelector("select.speaker");
    const lock = P.speakerLock(root.dataset.method, (entities.find(x => x.id === card.dataset.id) || {}).speaker);
    sp.disabled = lock.disabled;
    card.querySelector("span.speaker-note").textContent = lock.note;
    const sel0 = card.querySelector("select.speaker"), info0 = labels[sel0.value] || null;
    const label0 = card.querySelector("input.label").value;
    // on load only a lock applies; a label equal to the linked role's suggestion still counts as untouched
    let st = { last: info0 && info0.suggest === label0 ? label0 : null, kept: null };
    if (info0 && info0.locked) st = applyLabel(card, st);
    card._saved = valuesOf(card); // what the server rendered (after a lock's label): the base for "unsaved"
    fillPlaced(card); // after the snapshot, so a filled-in description counts as unsaved until Save
    updateState(card);
    card.addEventListener("input", () => updateState(card));
    card.addEventListener("keydown", e => { // Ctrl+S (Cmd+S on a Mac) saves this card, not the page
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); card.querySelector("button.save").click(); }
    });
    card.addEventListener("change", e => { // "not this one" greys that scene's frames
      const box = e.target.closest("input.not-this");
      if (box) for (const f of card.querySelectorAll("figure.cand"))
        if (f.dataset.scene === box.dataset.scene) f.classList.toggle("ticked", box.checked);
    });
    card.querySelector("select.speaker").addEventListener("change", () => {
      st = applyLabel(card, st);
      // the card's title follows "Who is this"; unlinked, it shows the label again
      const sel = card.querySelector("select.speaker"), h = card.querySelector("header h3");
      h.textContent = sel.value ? sel.selectedOptions[0].textContent : h.dataset.label;
      updateState(card);
    });
    card.addEventListener("click", e => {
      const id = card.dataset.id;
      if (e.target.closest("button.save"))
        send({ action: "edit", id, label: card.querySelector(".label").value, full: card.querySelector(".full").value,
               speaker: card.querySelector(".speaker").value || null }, id, "button.save", "Saved");
      else if (e.target.closest("img.place-target")) {
        const img = e.target.closest("img.place-target"), at = P.placeFromClick(img.getBoundingClientRect(), e.clientX, e.clientY);
        if (at) send({ action: "place", id, scene: img.dataset.scene, shot: Number(img.dataset.shot), ...at }, id, "img.place-target");
      } else if (e.target.closest("button.cand-toggle")) {
        const d = e.target.closest("button.cand-toggle").dataset;
        const list = card.querySelector("div.cands")._list || [];
        const at = list.findIndex(c => c.scene === d.scene && String(c.shot) === d.shot);
        const kept = (removedOf.get(id) || []).filter(r => !(r.scene === d.scene && String(r.shot) === d.shot));
        if (d.on === "false" && at >= 0) kept.push({ ...list[at], at }); // a remove: keep it listed, with add
        removedOf.set(id, kept);
        send({ action: "shot", id, scene: d.scene, shot: Number(d.shot), on: d.on === "true" }, id,
             `button.cand-toggle[data-scene="${CSS.escape(d.scene)}"][data-shot="${CSS.escape(d.shot)}"]`);
      } else if (e.target.closest("button.split")) {
        const groups = [...card.querySelectorAll("input.not-this")] // one per scene the card is placed in
          .map(box => ({ scene: box.dataset.scene, ticked: box.checked }));
        const scenes = P.tickedScenes(groups), problem = P.splitProblem(scenes, groups.length);
        if (problem) toast(problem, true);
        else send({ action: "split", id, scenes });
      } else if (e.target.closest("button.merge")) showMerge(card, e.target.closest("button.merge"));
      else if (e.target.closest("button.merge-choice"))
        send({ action: "merge", keep: e.target.closest("button.merge-choice").dataset.keep, drop: id });
    });
  }

  document.getElementById("confirm").addEventListener("click", () => {
    const ack = document.getElementById("ack-skipped"); // present only when the draft skipped scenes
    send({ action: "confirm", ack_skipped: ack ? ack.checked : false });
  });
})();
