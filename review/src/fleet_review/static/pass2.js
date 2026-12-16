// The pass 2 page, one text at a time (ADR 0093, 0107): the scene's video and the shown text's shots, the list, and
// one text. The answer that leaves a text complete moves on to the next one that misses something; keys J K, 1 2 3,
// E D, U, Esc; one Save: a finished review, else a draft. The rules are in pass2-plan.js.
"use strict";
(function () {
  const root = document.querySelector("main .p2[data-pass2]");
  if (!root) return;
  const P = Pass2Plan;
  const url = `/api/scene/${encodeURIComponent(root.dataset.pass2)}/pass2v2`;
  const sections = [...root.querySelectorAll("section.p2-text")];
  const rows = [...root.querySelectorAll(".p2-list .lrow")];
  const texts = sections.map(s => ({ id: s.dataset.id, sampled: s.dataset.sampled === "1", proposes: s.dataset.proposes === "1",
    suggested: s.dataset.suggested || null, bcap: Number(s.dataset.bcap), fcap: Number(s.dataset.fcap),
    fits: s.dataset.fits === undefined ? null : Number(s.dataset.fits) }));
  const ids = texts.map(t => t.id);
  const pressed = (s, d) => s.querySelector(`[data-decision=${d}] button[aria-pressed=true]`)?.dataset.v ?? null;
  const copy = o => JSON.parse(JSON.stringify(o));
  // the answers a page carries as the server wrote them: defaultValue, not value, which a browser may restore on Back
  const read = list => ({
    texts: Object.fromEntries(list.map(s => [s.dataset.id,
      { brief: s.querySelector("textarea.brief").defaultValue, full: s.querySelector("textarea.full").defaultValue }])),
    imp: Object.fromEntries(list.map(s => [s.dataset.id, pressed(s, "importance")])),
    ver: Object.fromEntries(list.map(s => [s.dataset.id, pressed(s, "verdict")])),
  });
  const stateOf = d => ({ reviewed: d.reviewed === "1", draft: d.draft === "1", base: d.base });
  let elsewhere = root.dataset.wrongElsewhere === "1", saved = read(sections), state = stateOf(root.dataset);
  // `saved` without the draft's fields: after another pass 2 run the draft no longer applies, so it counts as typed here
  const beneath = (list, all) => {
    const out = copy(all);
    for (const s of list) {
      const { imp, ...text } = JSON.parse(s.dataset.was), id = s.dataset.id;
      Object.assign(out.texts[id], text);
      if (imp !== undefined) out.imp[id] = imp;
    }
    return out;
  };
  let under = beneath(sections, saved);
  const fileOf = st => st.base.split("-")[0]; // the pass2.json the page was opened on
  let cur = copy(saved);
  for (const s of sections) for (const k of ["brief", "full"]) cur.texts[s.dataset.id][k] = s.querySelector(`textarea.${k}`).value;
  let at = 0, busy = false, filter = "all", stopAt = null, drawn = false;
  const video = document.getElementById("video"), play = document.getElementById("p2-play");
  const strips = [...root.querySelectorAll(".p2-strip")], nav = root.querySelector(".p2-nav");
  const list = root.querySelector(".p2-list"), use = root.querySelector(".p2-rest");
  const everyone = () => P.everyone(texts, cur, elsewhere);
  const missing = () => { const all = everyone(); return texts.map(t => P.missingOf(t, cur, all)); };
  const save = document.getElementById("save-review"), why = document.getElementById("save-why");
  const pill = document.querySelector(".phead .pstat .pill");
  const summary = document.querySelector(".phead .pstat span:not(.pill)");
  const dirty = document.getElementById("p2-dirty");

  function paintSeg(s, d, value, was) {
    for (const b of s.querySelectorAll(`[data-decision=${d}] button`)) {
      b.setAttribute("aria-pressed", String(b.dataset.v === value));
      b.toggleAttribute("data-saved", b.dataset.v === value && value === was); // a saved answer, never a proposal
    }
  }
  const WORDS = { over: "too long", importance: "importance", verdict: "verdict", "": "✓ done" };
  function drawList() {
    const miss = missing();
    rows.forEach((r, k) => {
      const mark = r.querySelector(".st"), m = miss[k];
      mark.className = m === "over" ? "st pill bad" : m ? "st" : "st ok";
      mark.textContent = WORDS[m];
      r.querySelector(".words").textContent = cur.texts[ids[k]].brief || "(empty)";
      r.parentElement.hidden = filter === "check" && !m && k !== at;
      r.setAttribute("aria-current", String(k === at));
    });
    for (const b of root.querySelectorAll("[data-show]")) b.setAttribute("aria-pressed", String(b.dataset.show === filter));
    root.querySelector("[data-show=check] .n").textContent = String(miss.filter(Boolean).length);
    const rest = Object.keys(P.restAnswers(texts, cur)).length;
    use.hidden = rest === 0;
    use.querySelector(".n").textContent = String(rest);
    return miss;
  }
  function update() {
    const all = everyone();
    texts.forEach((t, k) => {
      const s = sections[k];
      paintSeg(s, "importance", cur.imp[t.id], saved.imp[t.id]);
      paintSeg(s, "verdict", cur.ver[t.id], saved.ver[t.id]);
      // a text outside the sample keeps the question while it holds a verdict, so the verdict can be cleared
      s.querySelector(".p2-ver").hidden = !(all || t.sampled || cur.ver[t.id] || saved.ver[t.id]);
      for (const [f, cap] of [["brief", t.bcap], ["full", t.fcap]]) {
        const c = P.counter(cur.texts[t.id][f].length, cap), el = s.querySelector(`.counter[data-for=${f}]`);
        el.textContent = c.text;
        el.classList.toggle("over", c.over);
      }
      const note = s.querySelector(".p2-room");
      if (note) note.hidden = !P.tooLong(cur.texts[t.id].brief, t.fits);
    });
    const miss = drawList();
    const p = P.primaryState(texts, cur, saved, state);
    save.disabled = p.disabled || busy;
    why.textContent = busy ? "Saving" : p.why;
    why.hidden = !why.textContent;
    const n = P.changes(texts, cur, saved).n;
    dirty.textContent = n ? `${n} ${n === 1 ? "change" : "changes"} not saved` : "";
    summary.textContent = P.progressLine(texts, cur, all);
    const done = state.reviewed && !state.draft && !n && !miss.some(Boolean);
    const begun = state.reviewed || state.draft || Object.values(saved.ver).some(Boolean);
    pill.className = `pill ${done ? "ok" : "todo"}`;
    pill.textContent = done ? "texts reviewed" : begun ? "in progress" : "not reviewed";
  }
  // ---- the video: the shown text's own moment ----
  function watch() {
    if (stopAt === null) return;
    if (video.currentTime >= stopAt || video.ended) { stopAt = null; video.pause(); return; }
    requestAnimationFrame(watch);
  }
  function playText() {
    const s = sections[at];
    stopAt = Number(s.dataset.to);
    video.currentTime = Number(s.dataset.from);
    video.play().then(() => requestAnimationFrame(watch)).catch(() => { stopAt = null; });
  }
  function seek(t) {
    stopAt = null;
    video.pause();
    video.currentTime = t;
  }
  function markShot() {
    const shots = [...strips[at]?.children ?? []];
    const now = shots.findLast(x => Number(x.dataset.at) <= video.currentTime + 0.02) ?? shots[0];
    for (const x of shots) x.setAttribute("aria-current", String(x === now));
  }
  video.addEventListener("timeupdate", () => {
    if (stopAt !== null && video.currentTime >= stopAt) watch();
    markShot();
  });
  video.addEventListener("seeking", markShot);
  video.addEventListener("pause", () => { stopAt = null; }); // a pause by hand drops the stop
  function drawStage() {
    const s = sections[at], shots = strips[at].children.length;
    strips.forEach((x, j) => { x.hidden = j !== at || shots < 2; });
    play.hidden = !s.dataset.to;
    document.getElementById("p2-clock").textContent = s.dataset.clock
      ? `${s.dataset.clock} · ${shots} ${shots === 1 ? "shot" : "shots"}` : "";
    if (s.dataset.from) seek(Number(s.dataset.from));
    markShot();
  }
  function show(k) {
    if (!sections.length) return;
    const old = sections[at], focused = document.activeElement;
    const moving = old && focused && focused !== old && old.contains(focused);
    at = Math.max(0, Math.min(sections.length - 1, k));
    sections.forEach((s, j) => { s.hidden = j !== at; });
    const s = sections[at];
    s.querySelector(".p2-prev").hidden = at === 0;
    s.querySelector(".p2-next").hidden = at === sections.length - 1;
    drawList();
    const r = rows[at].getBoundingClientRect(), box = list.getBoundingClientRect();
    if (r.top < box.top) list.scrollTop -= box.top - r.top; // inside the list only: the page must not jump
    else if (r.bottom > box.bottom) list.scrollTop += r.bottom - box.bottom;
    if (s !== old || !drawn) drawStage();
    drawn = true;
    if (moving && s !== old) refocus(focused, s);
  }
  // the focused control was in the text just hidden: focus the same kind of control in the text shown, else its heading
  function refocus(was, s) {
    const step = [".p2-next", ".p2-prev"].find(c => was.matches(c));
    const d = was.closest("[data-decision]")?.dataset.decision;
    let to = step ? [step, ".p2-next", ".p2-prev"].map(c => s.querySelector(c)).find(x => x && !x.hidden) : null;
    if (d) to = s.querySelector(`[data-decision=${d}] button[aria-pressed=true]`)
      || s.querySelector(`[data-decision=${d}] button`);
    if (!to) {
      to = s.querySelector(".p2-head h2");
      to.tabIndex = -1;
    }
    to.focus();
  }
  // the answer that leaves this text with nothing more to answer moves on; clearing one stays
  function answer(k, kind, value) {
    const id = ids[k];
    cur[kind][id] = P.toggle(cur[kind][id], value);
    update();
    const miss = missing();
    if (cur[kind][id] && (!miss[k] || (kind === "ver" && miss[k] === "verdict"))) show(P.nextOpen(miss, k));
  }
  function useRest() {
    const add = P.restAnswers(texts, cur), n = Object.keys(add).length;
    if (!n) return;
    Object.assign(cur.imp, add);
    update();
    toast(`Used the suggestion for ${n} ${n === 1 ? "text" : "texts"}.`, false, () => {
      for (const [id, v] of Object.entries(add)) if (cur.imp[id] === v) cur.imp[id] = null;
      update();
      toast("Undone.");
    });
  }
  // the scene changed under the open page (the listening room, another tab, pass 2 again): take what is new, keep what
  // was typed here, and let the reviewer look before the next Save
  async function catchUp() {
    const res = await fetch(location.pathname);
    if (!res.ok) throw new Error("This scene changed, and its new version could not be read. Your edits are still here.");
    const now = new DOMParser().parseFromString(await res.text(), "text/html").querySelector("main .p2[data-pass2]");
    const list = [...now?.querySelectorAll("section.p2-text") ?? []];
    if (list.map(s => s.dataset.id).join("\n") !== ids.join("\n"))
      throw new Error("Pass 2 wrote this scene again with other texts. Copy your edits, then reload the page.");
    const fresh = read(list);
    const next = stateOf(now.dataset), rerun = fileOf(next) !== fileOf(state);
    const had = cur, old = saved;
    cur = P.merge(cur, rerun ? { ...under, ver: saved.ver } : saved, fresh);
    saved = fresh;
    under = beneath(list, fresh);
    state = next;
    list.forEach((s, k) => { // the sample and the suggestions are drawn from the file
      texts[k].sampled = s.dataset.sampled === "1";
      texts[k].suggested = s.dataset.suggested || null;
      const said = sections[k].querySelector(".p2-answer .dim");
      if (said) said.textContent = texts[k].suggested ? `Suggested: ${texts[k].suggested}` : "";
    });
    elsewhere = now.dataset.wrongElsewhere === "1";
    sections.forEach((s, k) => {
      for (const f of ["brief", "full"]) s.querySelector(`textarea.${f}`).value = cur.texts[ids[k]][f];
    });
    const lost = ids.filter(i => had.ver[i] !== old.ver[i] && had.ver[i] !== cur.ver[i]).length;
    toast("This scene changed elsewhere. Your edits are kept: look through them, then Save again."
      + (lost ? ` ${lost === 1 ? "1 verdict was" : `${lost} verdicts were`} for words that changed: answer again.` : ""), true);
  }
  async function saveReview() {
    if (busy || save.disabled) return;
    // what is sent is what becomes saved: an answer changed while the request is out stays unsaved
    const c = P.changes(texts, cur, saved), sent = copy(cur), before = { saved, state, under, elsewhere };
    let action = P.complete(texts, cur) ? "review" : "draft", refused = "";
    const hadFocus = document.activeElement === save;
    // a disabled button drops focus to <body>: put it on the shown text's heading instead
    const keepFocus = () => {
      if (!hadFocus || !save.disabled) return;
      const h = sections[at].querySelector(".p2-head h2");
      h.tabIndex = -1;
      h.focus();
    };
    busy = true;
    toastDismiss(); // an older Undo (the rest button's) must not stay live: U undoes the newest action
    update();
    let r;
    try {
      try {
        r = await post(url, P.saveBody(action, texts, sent, saved, state));
      } catch (err) { // the rules refused the finished texts: keep the work as a draft and say why
        if (action === "draft" || err.status !== 400) throw err;
        refused = String(err.message || err);
        action = "draft";
        r = await post(url, P.saveBody(action, texts, sent, saved, state));
      }
    } catch (err) {
      try {
        if (err.status !== 409) throw err;
        await catchUp();
      } catch (e) { toast(String(e.message || e), true); }
      return;
    } finally {
      busy = false;
      update();
      keepFocus();
    }
    elsewhere = r.wrong_elsewhere;
    // the server's verdicts are the truth: a wording judged before takes its old answer back
    for (const id of ids) {
      const v = r.verdicts[id] ?? null;
      if (cur.ver[id] === sent.ver[id]) cur.ver[id] = v;
      sent.ver[id] = v;
    }
    saved = sent;
    if (action === "review") under = copy(saved);
    state = action === "review" ? { reviewed: true, draft: false, base: r.base }
      : { reviewed: state.reviewed, draft: true, base: r.base };
    update();
    keepFocus();
    let undoing = false;
    const said = refused ? `Saved as a draft. ${refused} ` : P.savedMessage(c, action === "review" ? "Review saved" : "Draft saved");
    toast(said, false, async () => {
      if (undoing) return;
      undoing = true;
      busy = true; // Save stays off while the reverts land
      update();
      try {
        for (const id of [...r.recorded].reverse()) await post(`/api/correction/${encodeURIComponent(id)}/revert`);
        ({ saved, state, under, elsewhere } = before);
        busy = false;
        update();
        toast("Undone.");
      } catch (err) { // some reverts may have landed: the server's state is the truth
        toast(String(err.message || err), true);
        setTimeout(() => location.reload(), 1500);
      } finally {
        busy = false;
        update();
      }
    });
  }

  root.addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b || !root.contains(b)) return;
    const seg = b.closest("[data-decision]");
    if (b === play) playText();
    else if (b.dataset.at) seek(Number(b.dataset.at));
    else if (b.dataset.show) { filter = b.dataset.show; drawList(); }
    else if (seg) answer(sections.indexOf(b.closest("section.p2-text")), seg.dataset.decision === "verdict" ? "ver" : "imp", b.dataset.v);
    else if (b.matches(".lrow")) show(rows.indexOf(b));
    else if (b.matches(".p2-prev")) show(at - 1);
    else if (b.matches(".p2-next")) show(at + 1);
    else if (b.matches(".p2-rest")) useRest();
  });
  root.addEventListener("input", e => {
    const ta = e.target.closest("textarea");
    if (!ta) return;
    cur.texts[ta.closest("section.p2-text").dataset.id][ta.classList.contains("brief") ? "brief" : "full"] = ta.value;
    update();
  });
  save.addEventListener("click", saveReview);
  const typing = t => t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement
    || t instanceof HTMLSelectElement || (t instanceof HTMLElement && t.isContentEditable);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && typing(e.target)) { e.target.blur(); return; } // Esc leaves a field: the keys work again
    if (e.repeat) return;
    const a = P.keyAction(e.key, { typing: typing(e.target), mods: e.ctrlKey || e.altKey || e.metaKey,
                                   proposes: !!texts[at]?.proposes,
                                   asks: !!sections.length && !sections[at].querySelector(".p2-ver").hidden });
    if (!a) return;
    e.preventDefault();
    if (a === "next") show(at + 1);
    else if (a === "prev") show(at - 1);
    else if (a === "undo") document.querySelector("#toast.show .undo")?.click();
    else if (sections.length) {
      const [kind, v] = a.split(":");
      answer(at, kind === "verdict" ? "ver" : "imp", v);
    }
  });
  addEventListener("beforeunload", e => { if (busy || P.changes(texts, cur, saved).n) e.preventDefault(); });
  // beside the stage the list is always open; under 62rem it is a fold below the text
  const wide = matchMedia("(min-width: 62rem)"), fit = () => { nav.open = wide.matches; };
  wide.addEventListener("change", fit);
  fit();
  const first = missing().findIndex(Boolean);
  filter = first < 0 ? "all" : "check";
  update();
  show(Math.max(0, first));
})();
