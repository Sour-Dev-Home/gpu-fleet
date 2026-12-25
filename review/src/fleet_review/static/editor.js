// The scene editor (ADR 0100): one draft per movie or in-engine scene, checked as you type with pass 2's own rules
// (editor-plan.js), saved with a hash guard, and made the scene's pass 2 with Use. Every action confirms with a
// toast; all but Start and Save carry Undo (design rule 2). The server's check on Save and on Use decides, and Use
// asks when the scene changed since the draft (ADR 0147).
(function () {
  "use strict";
  const E = EditorPlan, $ = id => document.getElementById(id);
  const root = $("edit");
  if (!root) return;
  const url = `/api/scene/${root.dataset.scene}/edit`;
  const start = parseFloat(root.dataset.start), end = parseFloat(root.dataset.end);
  const clipStart = parseFloat(root.dataset.clipStart), dur = end - start;
  const video = $("video"), list = $("entries");
  let data = null, answers = [], saved = [], busy = false, stopAt = null, current = -1, opened = null;

  const el = (tag, cls, text) => {
    const x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined) x.textContent = text;
    return x;
  };
  const button = (text, cls) => { const b = el("button", cls, text); b.type = "button"; return b; };
  const clone = x => JSON.parse(JSON.stringify(x));
  const describe = (btn, why, on) => (on ? btn.setAttribute("aria-describedby", why) : btn.removeAttribute("aria-describedby"));
  const dirty = () => JSON.stringify(answers) !== JSON.stringify(saved);
  const problems = () => (data.draft ? E.byEntry(E.check(data, answers), answers) : new Map());
  const stateOf = probs => E.stateOf(probs, data.soft || undefined); // the server's soft codes
  const statesOf = probs => data.draft.entries.map(e => stateOf(probs.get(e.id) || []));
  const spanAt = i => E.spanOf(data.draft.entries[i], data.draft.firstLineAt, dur);

  // keep(stored): the texts the page goes on with; without it, the saved draft's (a load or a start)
  function take(p, keep = null) {
    data = { ...p, context: p.context || (data && data.context) || { shots: [], lines: [], stand_ins: {}, bible: "" } };
    saved = data.draft ? E.answersOf(data.draft) : [];
    answers = keep && data.draft ? keep(saved) : clone(saved);
  }
  const sameIds = (a, b) => a.length === b.length && a.every((x, i) => x.id === b[i].id);
  // use, undo-use, stop and undo-stop leave the draft as it is: unsaved texts stay on the page (final review I1)
  const keepMine = stored => (sameIds(stored, answers) ? answers : clone(stored));
  async function load() {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(`could not load the scene's draft (${r.status})`);
    take(await r.json());
  }

  // ---- drawing ----
  function draw() {
    const has = !!data.draft;
    $("start").hidden = has;
    list.hidden = !has;
    if (!has) { list.replaceChildren(); drawStart(); sync(); return; }
    const probs = problems();
    list.replaceChildren(...data.draft.entries.map((e, i) => row(e, i, probs.get(e.id) || [])));
    opened = new Set(data.draft.entries.filter((e, i) => !$(`ed-${i}`).hidden).map(e => e.id));
    sync(probs);
  }
  function drawStart() {
    const s = data.sources || {}, note = $("start-note");
    $("start-model").hidden = !s.model;
    $("start-failed").hidden = !s.failed;
    note.hidden = !data.draft_error;
    note.textContent = data.draft_error || "";
    for (const id of ["start-model", "start-failed", "start-blank"]) {
      $(id).disabled = !!data.draft_error || busy;
      describe($(id), "start-note", !!data.draft_error);
    }
  }
  function row(e, i, probs) {
    const li = el("li", "lrow text"), b = button("", "rowbtn"), ed = el("div", "editor");
    li.id = `entry-${i}`;
    li.dataset.id = e.id;
    ed.id = `ed-${i}`;
    b.setAttribute("aria-controls", ed.id);
    b.append(el("span", "k", E.labelOf(i)), el("span", "txt"), el("span", "st"));
    b.addEventListener("click", () => toggle(i));
    const open = opened ? opened.has(e.id) : stateOf(probs) !== "clean";
    b.setAttribute("aria-expanded", String(open));
    ed.hidden = !open;
    ed.append(el("div", "notes"), ...fields(e, i), ...importance(e, i), buttons(i), context(e, i));
    li.append(b, ed);
    paint(li, i, probs);
    return li;
  }
  function fields(e, i) {
    const [bcap, fcap] = E.capsOf(e.type, data.config);
    return [["brief", "Brief", bcap, 2], ["full", "Full", fcap, 4]].map(([field, label, cap, rows]) => {
      const f = el("div", "field"), lab = el("div", "lab"), l = el("label", "", label), count = el("span", "count num");
      const ta = document.createElement("textarea");
      ta.id = `ta-${i}-${field}`;
      l.htmlFor = ta.id;
      ta.rows = rows;
      ta.value = answers[i][field];
      ta.dataset.field = field;
      count.id = `${ta.id}-n`;
      ta.setAttribute("aria-describedby", count.id);
      count.dataset.cap = String(cap);
      ta.addEventListener("input", () => { answers[i][field] = ta.value; current = i; refresh(); });
      lab.append(l, count);
      f.append(lab, ta);
      return f;
    });
  }
  function importance(e, i) {
    if (!E.PROPOSES.includes(e.type)) return [];
    const wrap = el("div", "imp"), lab = el("span", "", "Importance"), seg = el("span", "seg");
    lab.id = `imp-${i}`;
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-labelledby", lab.id);
    for (const v of ["essential", "detail"]) {
      const b = button(v);
      b.dataset.imp = v;
      b.addEventListener("click", () => {
        answers[i].importance = answers[i].importance === v ? null : v; // pressing the pressed value clears it
        current = i;
        refresh();
      });
      seg.appendChild(b);
    }
    wrap.append(lab, seg);
    return [wrap];
  }
  function buttons(i) {
    const [a, b] = spanAt(i), btns = el("div", "btns");
    const play = button(`Play span ${E.mss(a)}–${E.mss(b)}`), clear = button("Clear", "linkish");
    play.dataset.act = "play";
    clear.dataset.act = "clear";
    play.addEventListener("click", () => playSpan(i));
    clear.addEventListener("click", () => clearEntry(i));
    btns.append(play, clear);
    return btns;
  }
  function lineItem(l) {
    const li = el("li");
    li.append(el("b", "", l.who || "Someone"), " ", l.text ? `“${l.text}”` : el("span", "dim", "(script table not loaded)"));
    return li;
  }
  function context(e, i) {
    const c = E.contextOf(e, spanAt(i), data.context.shots, data.context.lines);
    const panel = el("div", "ref-panel ctx2"), shots = el("div"), lines = el("div");
    const sl = el("ul", "rail-links"), ll = el("ul", "rail-links");
    const notes = E.shotNotes(c.shots);
    c.shots.forEach((s, k) => {
      const li = el("li"), note = notes[k];
      li.append(el("b", "", `Shot ${s.shot}`), " ", el("span", "dim", E.mss(s.t)));
      if (note) li.append(el("br"), note);
      sl.appendChild(li);
    });
    if (!c.shots.length) sl.appendChild(el("li", "dim", "No shots in this span."));
    for (const l of c.lines) ll.appendChild(lineItem(l));
    if (c.before) { const li = lineItem(c.before); li.prepend(el("span", "dim", "Just before: ")); ll.appendChild(li); }
    if (!c.lines.length && !c.before) ll.appendChild(el("li", "dim", "No lines in this span."));
    if (e.type === "recap" && c.shots.length) { // its span is the whole scene: the list folds closed
      const d = el("details", "how");
      d.append(el("summary", "", `Shots (${c.shots.length})`), sl);
      shots.append(d);
    } else shots.append(el("p", "sect", "Shots"), sl);
    lines.append(el("p", "sect", "Lines in this span"), ll);
    panel.append(shots, lines);
    return panel;
  }
  function helper(name) {
    const si = data.context.stand_ins[name.toLowerCase()], n = el("p", "note plain");
    if (si && si.stand_in) { n.append(el("b", "", "Refer to them as"), " ", si.stand_in); return n; }
    const a = el("a", "", `${name} on the bible page`);
    a.href = (si && si.href) || data.context.bible;
    n.append(el("b", "", "No stand-in yet."), " ", a);
    return n;
  }
  function notes(li, probs) {
    const seen = new Set(), out = [];
    for (const p of probs) {
      const text = E.noteOf(p, data.draft.kind);
      if (!text || seen.has(text)) continue;
      seen.add(text);
      const n = el("p", "note conflict");
      n.append(el("b", "", "Problem"), " ", text);
      out.push(n);
      if (p.code === "name") for (const name of p.names) out.push(helper(name));
    }
    li.querySelector(".notes").replaceChildren(...out);
  }
  // one entry's row, counters, importance and notes, from the answers as typed
  function paint(li, i, probs) {
    const a = answers[i], txt = li.querySelector(".txt"), st = li.querySelector(".st"), state = stateOf(probs);
    txt.textContent = a.brief.trim() || "(empty)";
    txt.classList.toggle("dim", !a.brief.trim());
    st.replaceChildren(...(state === "problem" ? [el("span", "pill bad", "problem")]
      : state === "over" ? [el("span", "pill todo", "over its cap")] : []));
    li.dataset.state = state;
    for (const ta of li.querySelectorAll("textarea")) {
      if (ta.value !== a[ta.dataset.field]) ta.value = a[ta.dataset.field];
      const count = ta.closest(".field").querySelector(".count"), c = E.counter(ta.value, Number(count.dataset.cap));
      count.textContent = c.text;
      count.classList.toggle("over", c.over);
    }
    li.querySelectorAll("[data-imp]").forEach(b => {
      const on = a.importance === b.dataset.imp;
      b.setAttribute("aria-pressed", String(on));
      b.toggleAttribute("data-saved", on && saved[i].importance === b.dataset.imp); // a saved answer, rule 4
    });
    notes(li, probs);
  }
  function refresh() {
    const probs = problems();
    data.draft.entries.forEach((e, i) => paint($(`entry-${i}`), i, probs.get(e.id) || []));
    sync(probs);
  }

  // ---- the header, the dirty line, Next problem and This scene follow the state ----
  function sync(probs = data.draft ? problems() : new Map()) {
    const has = !!data.draft, states = has ? statesOf(probs) : [];
    const d = has && dirty(), hard = states.filter(s => s === "problem").length;
    const blocked = d ? E.saveBlocks(data, answers).length : 0; // Save checks as a draft: only shape refuses
    const pill = document.querySelector(".phead .pstat .pill"), origin = document.querySelector(".phead .pstat .dim");
    pill.className = `pill ${data.in_use ? "ok" : "todo"}`;
    pill.textContent = data.in_use ? "in use" : "not in use";
    origin.textContent = !has ? "No draft yet" : data.changed ? E.changedFact(data) : E.originText(data.draft.started_from);
    const s = E.primaryState({ dirty: d, hard, inUse: data.in_use, blocked, noScript: !!data.no_script,
      changed: !!data.changed, file: !!data.again, againWhy: (data.again && data.again.why) || "" });
    for (const [id, b] of [["primary", s], ["anyway", s.second]]) {
      const btn = $(id), why = $(`${id}-why`);
      btn.hidden = !has || !b;
      if (b) btn.textContent = b.label;
      btn.disabled = !b || b.disabled || busy;
      why.textContent = b ? b.why : "";
      why.hidden = !has || !b || !b.why;
      describe(btn, `${id}-why`, !why.hidden);
    }
    $("primary").dataset.act = s.act;
    drawVersions();
    $("dirty").textContent = d ? "Not saved" : "";
    const next = has ? E.nextProblem(states, current) : -1;
    $("next-problem").hidden = !has;
    $("next-problem").disabled = next < 0;
    $("next-why").hidden = !has || next >= 0;
    describe($("next-problem"), "next-why", has && next < 0);
    $("fact-counts").textContent = has ? E.factCounts(states) : "no draft yet";
    $("stop-using").hidden = !data.hand;
    $("stop-using").disabled = busy;
  }
  function clock(i) {
    const [a, b] = spanAt(i);
    $("clock").textContent = `${E.labelOf(i)} · ${E.mss(a)}–${E.mss(b)}`;
  }
  function toggle(i, force) {
    const li = $(`entry-${i}`), b = li.querySelector(".rowbtn"), ed = $(`ed-${i}`);
    const open = force ?? ed.hidden;
    ed.hidden = !open;
    b.setAttribute("aria-expanded", String(open));
    if (open) opened.add(data.draft.entries[i].id); else opened.delete(data.draft.entries[i].id);
    if (open) { current = i; clock(i); }
    sync();
  }

  // ---- Play span: exactly the entry's range, then pause ----
  function watch() {
    if (stopAt === null) return;
    if (video.currentTime >= stopAt || video.ended) { stopAt = null; video.pause(); return; }
    requestAnimationFrame(watch);
  }
  function playSpan(i) {
    const [a, b] = spanAt(i);
    current = i;
    clock(i);
    stopAt = start - clipStart + b;
    video.currentTime = start - clipStart + a;
    video.play().then(() => requestAnimationFrame(watch)).catch(() => { stopAt = null; });
  }
  video.addEventListener("timeupdate", () => { if (stopAt !== null && video.currentTime >= stopAt) watch(); });
  // a pause by hand before the end drops the stop (the stop's own pause clears stopAt first)
  video.addEventListener("pause", () => { stopAt = null; });

  // ---- actions ----
  function clearEntry(i) {
    const before = clone(answers[i]);
    answers[i] = { ...answers[i], brief: "", full: "" };
    current = i;
    refresh();
    $(`ta-${i}-brief`).focus();
    toast(`Cleared entry ${i + 1}`, false, () => { answers[i] = before; refresh(); });
  }
  async function request(body, said, undo, keep = keepMine) {
    if (busy) return;
    busy = true;
    toastDismiss(); // an older Undo must not stay live under a new request
    sync();
    try {
      const r = await post(url, body);
      if (!r.draft && r.draft_error && data && data.draft) {
        // the action is done, but the server could not read the scene back: keep this view (the start screen would
        // invite a new draft over the one that exists) and say so
        toast("Done. The page could not reload the scene: reload to see it.", true);
        return;
      }
      const rows = [...list.children].map(li => ({ id: li.dataset.id }));
      take(r, keep);
      // another draft: drawn anew, its entries open where they have problems (only now: a refusal keeps the rows)
      if (!keep) opened = null;
      // the same entries: repaint in place, so a text being typed keeps its focus; otherwise, or for another draft
      // (keep null: its shots and times may differ), draw them anew
      if (keep && data.draft && !list.hidden && sameIds(rows, data.draft.entries)) refresh(); else draw();
      toast(said, false, undo ? () => undo(r.result) : null);
    } catch (e) {
      toast(e.message, true);
    } finally {
      busy = false;
      if (data.draft) sync(); else drawStart();
    }
  }
  // every Undo sends back what the action returned; the server refuses it if the scene changed since
  const undoing = (action, res, keep = keepMine) => request({ action, ...res }, "Undone.", null, keep);
  // anyway: the state this page shows, so the yes covers only what was seen (ADR 0147)
  const useDraft = anyway => request({ action: "use", base: data.draft_sha, ...(anyway ? { anyway: data.state } : {}) },
    "This draft is now the scene's pass 2", res => undoing("undo-use", res));
  function startAgain() {
    // the Undo brings the old draft back, which would drop texts typed on this one; saving them would refuse it, so
    // only taking them back works, and the Undo stays on the message (an error toast stays until the next one)
    const undo = res => (dirty() ? toast("Nothing undone: your unsaved changes would be lost. Take them back, then press Undo.",
      true, () => undo(res)) : undoing("undo-again", res, null));
    request({ action: "again", base: data.draft_sha }, "Started again from the scene's pass 2", undo, null);
  }
  $("primary").addEventListener("click", () => {
    if (busy || $("primary").disabled) return;
    const act = $("primary").dataset.act;
    if (act === "save") {
      const sent = clone(answers); // texts typed while the Save is on its way stay, unsaved (E.rebase)
      request({ action: "save", base: data.draft_sha, entries: sent }, "Saved", null,
        stored => (sameIds(stored, answers) ? E.rebase(answers, sent, stored) : clone(stored)));
    } else if (act === "again") startAgain();
    else useDraft(act === "anyway");
  });
  $("anyway").addEventListener("click", () => { if (!busy && !$("anyway").disabled) useDraft(true); });
  $("stop-using").addEventListener("click", () =>
    request({ action: "stop" }, "Stopped using this draft as the scene's pass 2",
      res => undoing("undo-stop", res)));
  function drawVersions() {
    const kept = data.versions || [];
    $("versions").hidden = !kept.length;
    $("version-list").replaceChildren(...kept.map(v => {
      const li = el("li"), back = button("Put back");
      back.disabled = busy || !v.readable;
      back.addEventListener("click", () => request({ action: "put-back", name: v.name, state: data.state },
        "Put back as the scene's pass 2", res => undoing("undo-put-back", res)));
      const whose = !v.readable ? "Unreadable" : v.hand ? "Hand-made" : "The model's";
      li.append(el("span", "", `${whose}, set aside ${v.date} `), back);
      if (!v.readable) {
        const why = el("span", "reason", "It cannot be read.");
        why.id = `why-${v.name}`;
        back.setAttribute("aria-describedby", why.id);
        li.append(" ", why);
      }
      if (v.hidden) li.append(el("div", "dim", "Its page corrections are now only in History."));
      return li;
    }));
  }
  for (const [id, from] of [["start-model", "model"], ["start-failed", "failed"], ["start-blank", "blank"]])
    $(id).addEventListener("click", () => request({ action: "start", from }, "Draft started.", null, null));
  $("next-problem").addEventListener("click", () => {
    const i = E.nextProblem(statesOf(problems()), current);
    if (i < 0) return;
    toggle(i, true);
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    $(`entry-${i}`).scrollIntoView({ block: "center", behavior: reduce ? "auto" : "smooth" });
    $(`ta-${i}-brief`).focus({ preventScroll: true });
  });

  // leaving the page (the room and bible links, a reload) with unsaved texts asks first (final review T9-6)
  addEventListener("beforeunload", ev => {
    if (data && data.draft && dirty()) { ev.preventDefault(); ev.returnValue = ""; }
  });

  window.SceneEditor = { get data() { return data; }, get answers() { return answers; } };
  load().then(draw).catch(e => toast(e.message, true)).finally(() => { root.dataset.ready = "1"; });
})();
