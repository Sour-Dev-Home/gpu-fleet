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
  const cards = JSON.parse(root.dataset.speakers || "null");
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
    const f = focus && node.querySelector(focus);
    if (f) f.focus({ preventScroll: true });
  }
  // After a card refresh the rail's To do, Confirm and its reason come from the same fetched page: a Save can finish
  // an item. Confirm only ever takes the server's state, so this never enables it past the server's rule.
  function syncRail(doc) {
    const pick = d => d.querySelector("aside.rail ul.todo, aside.rail .todo-none");
    const old = pick(document), fresh = pick(doc);
    if (old && fresh) old.replaceWith(document.adoptNode(fresh));
    const btn = document.getElementById("confirm"), theirs = doc.getElementById("confirm");
    if (btn && theirs) btn.disabled = theirs.disabled;
    const why = document.querySelector(".phead .why"), theirWhy = doc.querySelector(".phead .why");
    if (why && theirWhy) why.textContent = theirWhy.textContent;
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

  // ---- the speaker chosen on a card: its frames beside the entity's strip ----
  function thumbOf(f, alt) {
    const b = el("button", "thumb");
    b.type = "button";
    Object.assign(b.dataset, { scene: f.scene, t: f.t.toFixed(3), end: f.end == null ? "" : f.end.toFixed(3), kind: "line", src: f.src, alt });
    b.setAttribute("aria-label", `Play ${alt}`);
    const img = el("img");
    Object.assign(img, { loading: "lazy", src: f.src, alt, width: 160, height: 90 });
    b.append(img);
    return b;
  }
  function showSpeaker(card) {
    const aside = card.querySelector("aside.speaker-frames");
    const got = P.speakerFrames(cards, card.querySelector("select.speaker").value);
    aside.replaceChildren();
    aside.hidden = !got.title;
    if (!got.title) return;
    aside.append(el("h4", null, `Speaker: ${got.title}`));
    if (got.note) aside.append(el("p", "dim", got.note));
    for (const f of got.frames) {
      const fig = el("figure");
      const c = el("figcaption");
      c.append(el("span", "box-name", f.box || "(no box name)"), ` ${f.text} `);
      const a = el("a", null, `${f.scene}, ${f.t.toFixed(1)} s`);
      a.href = f.listen;
      c.append(a);
      fig.append(thumbOf(f, `${f.scene} at ${f.t.toFixed(1)} s`), c);
      aside.append(fig);
    }
  }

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

  // ---- speaker-first drafts: candidate shots greyed with "add", picked ones with "remove" ----
  function showCandidates(card) {
    const e = entities.find(x => x.id === card.dataset.id), panel = card.querySelector("div.cands");
    const list = e ? P.candidateChoices(e) : [];
    panel.replaceChildren();
    if (!list.length) return;
    const place = e.needs_place; // ADR 0080: code could not locate this speaker; the reviewer clicks them in a frame
    panel.append(el("p", "dim", place
      ? "Code could not find this speaker. Click them in one of the frames (the marker shows where); the " +
        "description is written afterwards by fleet-pass2 bible --placed."
      : "Shots at this speaker's lines: add the ones that show them."));
    if (place && e.place) panel.append(el("p", "place-note", P.placeNote(e.place)));
    const frames = el("div", "frames");
    for (const c of list) {
      const fig = el("figure", c.picked ? "cand picked" : "cand");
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
      const b = el("button", "cand-toggle", c.label);
      b.type = "button";
      Object.assign(b.dataset, { scene: c.scene, shot: String(c.shot), on: String(c.on) });
      fig.append(el("figcaption", null, `${c.scene} shot ${c.shot}`), b);
      frames.append(fig);
    }
    panel.append(frames);
  }

  // ADR 0080: the description fleet-pass2 bible --placed wrote for this card goes into its empty boxes, unsaved:
  // the reviewer reads it where it will live and keeps it with the ordinary Save
  function fillPlaced(card) {
    const e = entities.find(x => x.id === card.dataset.id), panel = card.querySelector("div.place-offer");
    const got = e ? P.placedOffer(e) : null, fill = P.placedFill(got, valuesOf(card));
    panel.replaceChildren();
    panel.hidden = true; // the note now sits under each filled box (ADR 0083)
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
  function setTodoRow(id, name, on) {
    const ul = todoList();
    if (!ul) return;
    const mine = [...ul.querySelectorAll("li[data-unsaved]")].find(li => li.dataset.unsaved === id);
    if (on && !mine) {
      const li = el("li"), a = el("a");
      li.dataset.unsaved = id;
      a.href = `#card-${id}`;
      a.append(el("span", null, `${name}: not saved`), el("span", "n", "save"));
      li.append(a);
      ul.append(li);
    } else if (on) mine.querySelector("span").textContent = `${name}: not saved`;
    else if (mine) mine.remove();
    if (!ul.children.length) ul.replaceWith(el("p", "todo-none", "Nothing left to do."));
  }
  function updateState(card) {
    const e = entities.find(x => x.id === card.dataset.id) || {};
    const dirty = unsaved(card).length > 0;
    const pill = card.querySelector(".state .pill"), save = card.querySelector("button.save");
    card.classList.toggle("needs", dirty || !!e.needs_place);
    pill.className = dirty ? "pill todo" : e.needs_place ? "pill todo" : "pill ok";
    pill.textContent = dirty ? "unsaved" : e.needs_place ? "needs placing" : "saved";
    save.classList.toggle("p", dirty);
    save.disabled = !dirty;
    save.textContent = dirty ? "Save" : "Saved";
    setTodoRow(card.dataset.id, card.querySelector("header h3").textContent, dirty);
  }

  for (const card of root.querySelectorAll("article.entity")) wire(card);

  function wire(card) {
    showSpeaker(card);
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
    card.querySelector("select.speaker").addEventListener("change", () => {
      showSpeaker(card);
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
        send({ action: "shot", id, scene: d.scene, shot: Number(d.shot), on: d.on === "true" }, id,
             `button.cand-toggle[data-scene="${CSS.escape(d.scene)}"][data-shot="${CSS.escape(d.shot)}"]`);
      } else if (e.target.closest("button.split")) {
        const groups = [...card.querySelectorAll("section.scene-group")]
          .map(g => ({ scene: g.dataset.scene, ticked: g.querySelector("input.not-this").checked }));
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
