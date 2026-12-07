// The listening room's script (ADR 0093): the placed lines and the texts in time order beside the player, each
// text with ✓ heard and an editor that opens in place; the Hearing segment; Save edits; importance; the header's
// one primary and its pill; Use this rate; the Timing and settings fold. The rules are listen-review.js's; this
// file does the DOM. Every string goes in with textContent.
"use strict";

function listenPanel(room) {
  const P = window.ListenPlan, J = window.Pass2Join, R = window.ListenReview, data = room.data;
  const $ = id => document.getElementById(id);
  const el = (tag, cls, text) => {
    const x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined) x.textContent = text;
    return x;
  };
  const button = (text, on, act) => {
    const b = el("button", "", text);
    b.type = "button";
    if (act) b.dataset.act = act;
    b.addEventListener("click", on);
    return b;
  };
  // a disabled control's reason is linked only while it holds one (ADR 0091)
  const describe = (x, id, on) => (on ? x.setAttribute("aria-describedby", id) : x.removeAttribute("aria-describedby"));
  const clone = x => JSON.parse(JSON.stringify(x));
  const sec = $("listen"), list = $("script"), url = `/api/scene/${encodeURIComponent(data.scene)}`;
  const LABEL = { machine: "Pass 2", draft: "Draft" };
  const TEXT = ["brief", "full"];
  const LOST = "The room could not load this scene's pass 2 texts: reload the page.";
  const docOf = col => (col === "draft" ? data.draft : data.machine);
  const serverV2 = sec.dataset.hasV2 === "1";
  const hasV2 = serverV2 && P.isV2(data.machine);
  const lost = serverV2 && !hasV2; // final review M2: the server saw a pass 2 draft the room's own load lacks
  const suggestions = hasV2 ? R.suggestionsOf(data.machine) : {};
  const revert = async ids => { for (const id of [...ids].reverse()) await post(`/api/correction/${encodeURIComponent(id)}/revert`); };

  // ---- state: each column's answers and the saved copy they are compared with ----
  let cols = [], answers = {}, saved = {}, open = null, busy = false, lastLine = null, seq = 0, rateSaved = false;
  let hear = new Map(), over = new Set();
  let reviewed = !!document.querySelector(".phead .pstat .pill.ok");
  const savedOf = col => R.answersOf(docOf(col), col === "machine" ? data.corrected : null, col);
  const count = (col, fields) => (answers[col] ? R.dirtyCount(answers[col], saved[col], fields) : 0);
  const feed = col => room.setSource(col, P.sourceOf(docOf(col), R.bodyOf(docOf(col), answers[col])));
  const itemsOf = col => R.itemsOf(docOf(col));
  const rowOf = id => [...list.querySelectorAll("li.text")].find(li => li.dataset.id === id) || null;

  const both = ["machine", "draft"].filter(c => docOf(c));
  if (both.some(c => P.isV2(docOf(c))))
    for (const c of both.filter(c => !P.isV2(docOf(c))))
      $("notes").appendChild(el("p", "note", `The ${LABEL[c].toLowerCase()} is a v1 document and is not shown here: run fleet-review migrate-drafts`));

  function setup() {
    const all = ["machine", "draft"].filter(c => docOf(c)), typed = all.filter(c => P.isV2(docOf(c)));
    cols = typed.length ? typed : all;
    saved = {};
    answers = {};
    for (const c of cols) { saved[c] = savedOf(c); answers[c] = clone(saved[c]); }
    room.setCountCol(cols.includes("machine") ? "machine" : cols[0] || null);
    if (cols.length && !cols.includes(room.speaking())) room.speakFrom(cols[0]);
    $("hearing").hidden = cols.length < 2;
    $("hear-seg").replaceChildren(...cols.map(c => { const b = button(LABEL[c], () => room.speakFrom(c)); b.dataset.col = c; return b; }));
    $("script-empty").hidden = cols.length > 0;
    recount();
    overlaps();
    paintHearing();
    draw();
    sync();
  }

  // ---- the script ----
  function draw() {
    const col = room.speaking();
    lastLine = null;
    if (!col || !cols.includes(col)) { list.replaceChildren(); return; }
    list.replaceChildren(...R.scriptRows(data, itemsOf(col)).map(r => (r.kind === "line" ? lineRow(r) : textRow(col, r))));
    marks();
    const keep = open;
    open = null;
    const li = keep && rowOf(keep);
    if (li) openEditor(li);
  }
  function lineRow(r) {
    const li = el("li", "lrow line");
    li.dataset.line = r.key;
    li.append(el("span", "t num", R.mss(r.t)), el("span", "", r.line.speaker || `line ${r.line.order}`));
    return li;
  }
  function textRow(col, r) {
    const li = el("li", "lrow text");
    const b = button("", () => (open === r.id ? closeEditor(true) : openEditor(li)));
    b.className = "rowbtn"; // the design check's row-button kind (44px min), shared with pass 2 and chapter
    li.dataset.id = r.id;
    b.setAttribute("aria-expanded", "false");
    const brief = answers[col][r.id].brief;
    b.append(el("span", "k", R.placeOf(r.item, data)), el("span", brief ? "txt" : "txt dim", brief || "No text yet"), el("span", "st"));
    li.appendChild(b);
    return li;
  }
  // a row's state at its end: over a voice (the plan says so), else ✓ heard, else nothing
  function marks() {
    const heard = room.heard();
    for (const li of list.querySelectorAll("li.text")) {
      const st = li.querySelector(".st"), id = li.dataset.id;
      st.replaceChildren();
      st.className = "st";
      if (over.has(id)) st.appendChild(el("span", "pill bad", "over a voice"));
      else if (heard.has(id)) { st.classList.add("heard"); st.textContent = "✓ heard"; }
    }
  }
  function recount() {
    const c = room.countCol();
    hear = c && room.sources[c] ? R.hearable(data, room.sources[c], room.sw) : new Map();
  }
  function overlaps() {
    if (!room.speaking()) { over = new Set(); return; }
    const measured = room.passDone() && room.spans().length > 0;
    const spans = measured ? P.warn(room.spans(), P.voiceSpans(data)) : P.simulate(data, room.entries(), room.sw, room.cps());
    over = R.overVoiceIds(spans);
  }
  const paintHearing = () => $("hear-seg").querySelectorAll("button").forEach(b =>
    b.setAttribute("aria-pressed", String(b.dataset.col === room.speaking())));

  // ---- the editor: one open at a time, under its row ----
  function closeEditor(focusRow) {
    const li = open ? rowOf(open) : null;
    open = null;
    list.querySelectorAll(".editor").forEach(x => x.remove());
    list.querySelectorAll("li.text > button").forEach(x => { x.setAttribute("aria-expanded", "false"); x.removeAttribute("aria-controls"); });
    if (focusRow && li) li.querySelector("button").focus();
  }
  function openEditor(li) {
    closeEditor(false);
    open = li.dataset.id;
    const ed = editor(room.speaking(), open), b = li.querySelector("button");
    ed.id = `editor-${++seq}`;
    b.setAttribute("aria-expanded", "true");
    b.setAttribute("aria-controls", ed.id);
    li.appendChild(ed);
  }
  function editor(col, id) {
    const item = itemsOf(col).find(x => x.id === id), ed = el("div", "editor"), n = ++seq;
    const [bcap, fcap] = R.capsOf(item, data.config);
    for (const [field, label, cap] of [["brief", "Brief", bcap], ["full", "Full", fcap]]) {
      const f = el("div", "field"), lab = el("label", "lab"), shown = el("span", "count");
      const ta = document.createElement("textarea");
      ta.id = `ta-${n}-${field}`;
      lab.htmlFor = ta.id;
      lab.append(el("span", "", label), shown);
      ta.rows = field === "brief" ? 2 : 3;
      ta.value = answers[col][id][field];
      Object.assign(ta.dataset, { col, key: id, field });
      const show = () => { const c = R.counter(J.chars(ta.value), cap); shown.textContent = c.text; shown.classList.toggle("over", c.over); };
      ta.addEventListener("input", () => {
        edited();
        answers[col][id][field] = ta.value;
        show();
        const t = field === "brief" ? rowOf(id)?.querySelector(".txt") : null;
        if (t) { t.textContent = ta.value || "No text yet"; t.classList.toggle("dim", !ta.value); }
        feed(col);
      });
      show();
      f.append(lab, ta);
      ed.appendChild(f);
    }
    const fit = R.fitFact(item, room.cps());
    if (fit) ed.appendChild(el("p", "dim", fit));
    if ("importance" in answers[col][id]) ed.appendChild(importance(col, id));
    const btns = el("div", "btns");
    btns.appendChild(button("Speak", () => {
      room.cut(P.ALL);
      const a = answers[col][id];
      for (const t of [a.brief, a.full]) room.say(t, "description", id);
    }, "speak"));
    const key = item.key || (item.event !== undefined ? P.keyOf(item) : null);
    const line = key && data.lines.find(l => P.keyOf(l) === key);
    if (line) btns.appendChild(button("Play from here", () => {
      room.cut(P.ALL);
      const v = $("video");
      v.currentTime = Math.max(0, P.clipOf(data, line.t) - data.model.next_line_lead_s.value);
      v.play().catch(() => {});
    }, "from"));
    ed.appendChild(btns);
    const d = col === "machine" && answers.draft ? answers.draft[id] : null, m = answers[col][id];
    if (d && (d.brief !== m.brief || d.full !== m.full)) {
      btns.appendChild(button("Use the draft's text", () => useDraft(id), "use"));
      ed.appendChild(el("p", "dim draftsays", `Draft: “${d.full !== m.full ? d.full : d.brief}”`));
    }
    return ed;
  }
  function importance(col, id) {
    const wrap = el("div", "imp"), lab = el("span", "", "Importance"), seg = el("span", "seg");
    lab.id = `imp-${++seq}`;
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-labelledby", lab.id);
    seg.dataset.decision = "";
    const paint = () => seg.querySelectorAll("button").forEach(b => {
      const on = answers[col][id].importance === b.dataset.imp;
      b.setAttribute("aria-pressed", String(on));
      b.toggleAttribute("data-saved", on && saved[col][id].importance === b.dataset.imp); // a saved answer, never the model's
    });
    for (const v of ["essential", "detail"]) {
      const b = button(v, () => {
        edited();
        answers[col][id].importance = answers[col][id].importance === v ? null : v; // pressing the pressed value clears it
        paint();
        feed(col);
      });
      b.dataset.imp = v;
      seg.appendChild(b);
    }
    paint();
    wrap.append(lab, seg);
    if (col === "machine" && suggestions[id]) wrap.appendChild(el("span", "dim", `Suggested: ${suggestions[id]}`));
    return wrap;
  }

  // ---- toasts with Undo: one Undo at a time (a second click would revert a revert); Undo answers "Undone." ----
  // A save or a mark dismisses the live Undo when it starts (as pass 2's page does), so U during a save finds none;
  // any other Undo waits for a save in flight (it never swaps the answers under a request) and holds `busy` while it
  // runs. An Undo that puts answers back (`answers`: true) is dismissed once the answers change after its action: it
  // would restore a snapshot (or the server's state) and silently lose the later edit.
  let answerUndo = null; // the toast's Undo button of the live answer-restoring Undo
  const idle = () => new Promise(r => { const t = () => (busy ? setTimeout(t, 50) : r()); t(); });
  function edited() {
    if (answerUndo?.isConnected) toastDismiss();
    answerUndo = null;
  }
  function undoable(message, undo, { error = false, answers: restores = true } = {}) {
    let undoing = false;
    toast(message, error, async () => {
      if (undoing) return;
      undoing = true;
      await idle();
      busy = true;
      sync();
      try { await undo(); toast("Undone."); } catch (e) { toast(e.message, true); } finally { busy = false; sync(); }
    });
    answerUndo = restores ? document.querySelector("#toast .undo") : null;
  }
  function useDraft(id) {
    const before = clone(answers.machine), d = answers.draft[id];
    answers.machine[id] = { ...answers.machine[id], brief: d.brief, full: d.full };
    feed("machine");
    draw();
    rowOf(id)?.querySelector("textarea[data-field=brief]")?.focus(); // the clicked button left with the old editor
    undoable("Draft's text copied in.", () => { answers.machine = before; feed("machine"); draw(); });
  }
  // the server's state after a save or an Undo (ADR 0093: the pill tells the server's truth); `reset`: the columns
  // whose fields go back to what the server holds
  async function refresh(reset = []) {
    const r = await fetch(`${url}/listen`);
    if (!r.ok) throw new Error(`could not reload the room's texts (${r.status})`);
    const p = await r.json();
    Object.assign(data, { corrected: p.corrected, draft: p.draft, rate: p.rate });
    for (const c of cols) {
      saved[c] = savedOf(c);
      if (reset.includes(c)) { answers[c] = clone(saved[c]); feed(c); }
    }
    reviewed = hasV2 && !!data.corrected;
    const pill = document.querySelector(".phead .pstat .pill");
    if (pill && hasV2) { pill.className = `pill ${reviewed ? "ok" : "todo"}`; pill.textContent = reviewed ? "texts reviewed" : "not reviewed"; }
    if (reset.length) draw();
    sync();
  }

  // ---- the header, the dirty line and the script head's buttons follow the state ----
  function sync() {
    const all = cols.reduce((k, c) => k + count(c), 0);
    // what blocks marking: text edits, and the draft's importance (pass 2's importance answers go with the mark)
    const blocking = cols.reduce((k, c) => k + count(c, c === "machine" ? TEXT : undefined), 0);
    const miss = hasV2 ? R.missing(answers.machine, data.machine) : 0;
    $("dirty").textContent = all ? `${all} ${all === 1 ? "change" : "changes"} not saved` : "";
    const save = $("save-edits"), why = $("save-why"), blocked = count("machine") > 0 && miss > 0;
    save.hidden = !all;
    save.disabled = busy || blocked;
    why.textContent = blocked ? R.missingWhy(miss) : "";
    why.hidden = !blocked || !all;
    describe(save, "save-why", blocked);
    const use = $("use-suggested");
    use.hidden = !(hasV2 && room.speaking() === "machine" && miss > 0);
    use.textContent = `Use suggested for the rest (${miss})`;
    const s = lost ? { label: "Mark texts reviewed", act: "none", disabled: true, why: LOST }
      : R.primaryState({ hasV2, total: hear.size, heard: R.heardCount(hear, room.heard()), dirty: blocking, missing: miss, reviewed });
    const btn = $("primary");
    btn.textContent = s.label;
    btn.dataset.act = s.act;
    btn.disabled = s.disabled || busy;
    $("primary-why").textContent = s.why;
    describe(btn, "primary-why", !!s.why);
  }

  $("primary").addEventListener("click", () => {
    const btn = $("primary");
    if (btn.disabled || busy || btn.dataset.act === "none") return;
    if (btn.dataset.act === "mark") { markReviewed(); return; }
    const c = room.countCol();
    // heard counts on the texts the primary marks; with no pass 2 draft nothing is counted, so Hearing stays as picked
    if (hasV2 && c && room.speaking() !== c) room.speakFrom(c);
    const at = btn.dataset.act === "keep" ? R.firstUnheardAt(hear, room.heard()) : null;
    const v = $("video");
    room.cut(P.ALL);
    v.currentTime = at === null ? 0 : Math.max(0, at - data.model.next_line_lead_s.value);
    v.play().catch(() => {}); // a refused play (no gesture, a failed load) leaves the clip paused
  });
  async function markReviewed() {
    busy = true;
    toastDismiss(); // an older Undo must not stay live: U undoes the newest action, never one under a request
    sync();
    let r = null;
    try { r = await post(`${url}/pass2v2`, { action: "texts", ...R.bodyOf(data.machine, answers.machine) }); }
    catch (e) { toast(e.message, true); }
    if (r) await refresh(["machine"]).catch(() => {}); // a failed reload leaves the mark made: its toast keeps its Undo
    busy = false;
    sync();
    if (r) undoable("Texts marked reviewed.", async () => { await revert(r.recorded); await refresh(["machine"]); });
  }
  $("save-edits").addEventListener("click", async () => {
    const todo = cols.filter(c => count(c) > 0);
    if (!todo.length || busy) return;
    busy = true;
    toastDismiss(); // an older Undo must not stay live: U undoes the newest action, never one under a request
    sync();
    const done = [], undos = [];
    const undoAll = async () => { for (const u of [...undos].reverse()) await u(); await refresh(done); };
    let failed = null; // a refused save; a failed reload after the saves is not one (the toast says what saved)
    try {
      if (todo.includes("draft")) {
        const before = R.bodyOf(data.draft, saved.draft), sent = clone(answers.draft);
        const r = await post(`${url}/draft`, { action: "save", ...R.bodyOf(data.draft, sent) });
        data.draft = r.draft;
        saved.draft = sent; // until the reload below says otherwise: what the server took
        done.push("draft");
        undos.push(() => post(`${url}/draft`, { action: "save", ...before }));
      }
      if (todo.includes("machine")) {
        const sent = clone(answers.machine);
        const r = await post(`${url}/pass2`, { action: "save", ...R.bodyOf(data.machine, sent) });
        saved.machine = sent;
        done.push("machine");
        undos.push(() => revert(r.recorded));
      }
    } catch (e) { failed = e; }
    // the reload is not part of the save: a failed reload still leaves the saves made (their toast keeps its Undo;
    // the dirty count already follows what was sent)
    await refresh().catch(() => {});
    busy = false;
    sync();
    if (!done.length) toast(failed.message, true);
    else if (!failed) undoable(R.saveMessage(done), undoAll);
    // two requests, not atomic (ADR 0093): the draft saves first, so a half save is always the draft without pass 2
    else undoable(`Draft saved; pass 2 edits not saved: ${failed.message}`, undoAll, { error: true });
  });
  $("use-suggested").addEventListener("click", () => {
    const before = clone(answers.machine), r = R.useSuggested(answers.machine, data.machine);
    if (!r.n) return;
    answers.machine = r.answers;
    feed("machine");
    draw();
    undoable(`Suggested importance used for ${r.n} ${r.n === 1 ? "text" : "texts"}.`, () => { answers.machine = before; feed("machine"); draw(); });
  });
  $("draft-create").addEventListener("click", () =>
    post(`${url}/draft`, { action: "create" })
      .then(r => { data.draft = r.draft; room.setSource("draft", P.sourceOf(r.draft, null)); room.speakFrom("draft"); setup(); toast("Draft started."); })
      .catch(e => toast(e.message, true)));

  // ---- Esc closes the open text; a speech block in the strip opens its text ----
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape" || !open || e.ctrlKey || e.altKey || e.metaKey) return;
    e.preventDefault();
    closeEditor(true);
  });
  $("strip").addEventListener("click", e => {
    const r = e.target.closest("[data-key]");
    const li = r && rowOf(R.idOf(room.entries(), r.dataset.key));
    if (!li) return;
    if (open !== li.dataset.id) openEditor(li);
    li.scrollIntoView({ block: "nearest" });
  });

  // ---- the room's events ----
  room.on("change", () => { recount(); overlaps(); marks(); sync(); });
  room.on("pass", () => { overlaps(); marks(); rateSaved = false; syncRate(); });
  room.on("heard", () => { marks(); sync(); });
  room.on("hearing", () => { paintHearing(); draw(); sync(); });
  room.on("speak", key => {
    const id = key ? R.idOf(room.entries(), key) : null;
    for (const li of list.querySelectorAll("li.text")) {
      if (li.dataset.id === id) li.setAttribute("aria-current", "true"); else li.removeAttribute("aria-current");
    }
  });
  room.on("tick", () => {
    const l = room.openLine(), key = l ? P.keyOf(l) : null;
    if (key === lastLine) return;
    lastLine = key;
    for (const li of list.querySelectorAll("li.line")) li.classList.toggle("on", li.dataset.line === key);
  });

  // ---- the speech rate: nothing saves by itself; Use this rate after a full play with a voice, with Undo ----
  const useRate = $("use-rate");
  // shown or hidden on the room's events: a full play ends (`pass`), a sample, a voice or a rate change (`rate`)
  function syncRate() { useRate.hidden = rateSaved || !(room.passDone() && room.hasVoices() && room.samples().length > 0); }
  room.on("rate", syncRate);
  syncRate();
  useRate.addEventListener("click", () => {
    if (rateSaved) return; // a second click while the first is saving
    const samples = room.samples().slice(-500).map(s => ({ chars: s.chars, seconds: Math.max(0.001, s.seconds) }));
    rateSaved = true;
    syncRate();
    post("/api/speech-rate", { voice: room.voiceName(), rate_setting: room.rate(), samples })
      .then(r => {
        data.rate = r;
        undoable(`Speech rate saved: ${Number(r.chars_per_s).toFixed(1)} characters a second.`, () =>
          post("/api/speech-rate/undo").then(u => { data.rate = u.rate; rateSaved = false; syncRate(); }), { answers: false });
      })
      .catch(e => { rateSaved = false; syncRate(); toast(e.message, true); });
  });

  // ---- Timing and settings: T's preview in one sentence; Save T with Undo; copy settings ----
  const slider = $("t-slider");
  slider.value = data.config.snap_t;
  function preview() {
    const T = Number(slider.value), same = Math.abs(T - data.config.snap_t) < 1e-9, save = $("save-t");
    $("t-out").textContent = `${T.toFixed(2)} s`;
    save.disabled = same;
    $("t-why").hidden = !same;
    describe(save, "t-why", same);
    const doc = data.draft || data.machine;
    if (data.kind !== "evt" || !data.shots || !data.lines.length || !doc || P.isV2(doc)) {
      slider.disabled = true;
      $("t-new").textContent = P.isV2(doc)
        ? "The T preview does not read pass2-v2 entries yet: code builds their skeleton (change T in pass2-config)."
        : "The T preview needs an in-engine scene with shots, lines and a draft or pass 2 output.";
      return;
    }
    const now = new Map(), later = new Map(), parts = [];
    for (const e of doc.lines) for (const s of e.shots || []) now.set(s, J.keyOf(e));
    const j = J.join(data.kind, data.start, data.end, data.lines, data.shots, { ...data.config, snap_t: T });
    for (const g of j.lines) for (const s of g.shots) later.set(s, J.keyOf(g));
    for (const s of data.shots.map(x => x.shot)) {
      const a = now.get(s) || "summary", b = later.get(s) || "summary";
      if (a !== b) parts.push(`shot ${s} moves ${b === "summary" ? "to the summary" : `to line ${b.split(":").pop()}`}`);
    }
    const had = new Set(doc.lines.map(J.keyOf)), will = new Set(j.lines.map(J.keyOf)), order = k => `line ${k.split(":").pop()}`;
    const gain = [...will].filter(k => !had.has(k)).map(order), lose = [...had].filter(k => !will.has(k)).map(order);
    if (gain.length) parts.push(`would get an entry: ${gain.join(", ")}`);
    if (lose.length) parts.push(`would lose its entry: ${lose.join(", ")}`);
    $("t-new").textContent = parts.length ? `At T = ${T.toFixed(2)} s, ${parts.join("; ")}` : "";
  }
  slider.addEventListener("input", preview);
  $("save-t").addEventListener("click", () => {
    const prev = data.config.snap_t;
    post("/api/pass2-config", { snap_t: Number(slider.value) })
      .then(cfg => {
        data.config = cfg;
        preview();
        undoable(`T saved: ${cfg.snap_t.toFixed(2)} s.`, () =>
          post("/api/pass2-config", { snap_t: prev }).then(c => { data.config = c; slider.value = c.snap_t; preview(); }), { answers: false });
      })
      .catch(e => toast(e.message, true));
  });
  $("copy-settings").addEventListener("click", () => {
    const cps = P.rateOf(room.samples());
    const text = P.settingsText(data.model, room.sw, {
      pacing: room.pacing(), voice: room.voiceName(), rate: room.rate(),
      measured: cps ? `measured ${cps.toFixed(1)} characters a second` : "not measured",
    });
    $("settings-text").textContent = text;
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject(new Error("no clipboard")))
      .then(() => toast("Settings copied."), () => toast("Copy failed: select the text below and copy it", true));
  });

  setup();
  preview();
  syncRate();
}

if (window.ListenRoom) listenPanel(window.ListenRoom);
else document.addEventListener("listen-ready", () => listenPanel(window.ListenRoom), { once: true });
