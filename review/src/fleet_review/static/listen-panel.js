// The entries panel (ADR 0054): the summary and each line entry, brief and full, editable, with the caps counted as
// you type; the hand draft and pass 2's output side by side; the T slider's preview of pass 2's join; the speech rate;
// copy settings. Saves: the draft file (POST .../draft) or the corrections log (POST .../pass2). Every string goes in
// with textContent.
"use strict";

function listenPanel(room) {
  const P = window.ListenPlan, J = window.Pass2Join, data = room.data;
  const $ = id => document.getElementById(id);
  const el = (tag, cls, text) => {
    const x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined) x.textContent = text;
    return x;
  };
  const capOf = (kind, which) => data.config[`${kind}_${which}_cap`]; // e.g. line_brief_cap
  const byKey = new Map(data.lines.map(l => [J.keyOf(l), l]));
  const LABEL = { draft: "Draft", machine: "Pass 2" };
  const docOf = col => (col === "draft" ? data.draft : data.machine);
  const cols = () => ["draft", "machine"].filter(c => docOf(c));

  // the texts in a column's fields, in the shape the routes and the plan take
  function textsOf(col) {
    const f = (key, field) => document.querySelector(
      `textarea[data-col="${col}"][data-key="${CSS.escape(key)}"][data-field="${field}"]`).value;
    return {
      summary: { brief: f("summary", "brief"), full: f("summary", "full") },
      lines: docOf(col).lines.map(e => ({ event: e.event, order: e.order,
        brief: f(J.keyOf(e), "brief"), full: f(J.keyOf(e), "full") })),
    };
  }
  const PROPOSES = new Set(["box", "silent"]); // the types whose importance the maintainer sets
  const input = (col, key, which) => document.querySelector(
    `[data-col="${col}"][data-key="${CSS.escape(key)}"][data-field="${which}"]`);
  // a pass2-v2 column: the answer {entries: [{id, brief, full, importance?}]} the routes take
  function entryAnswer(col) {
    return docOf(col).entries.map(e => {
      const o = { id: e.id, brief: input(col, e.id, "brief").value, full: input(col, e.id, "full").value };
      if (PROPOSES.has(e.type)) o.importance = input(col, e.id, "importance").value || null;
      return o;
    });
  }
  // unsaved text edits, per column; room.dirty is true while any column has one (Mark texts reviewed waits for a save)
  const unsaved = new Set();
  room.dirty = false;
  const touched = (col, on) => {
    if (on) unsaved.add(col); else unsaved.delete(col);
    room.dirty = unsaved.size > 0;
    syncMark();
  };
  const entriesFromForm = col => (P.isV2(docOf(col))
    ? P.entriesFromTyped(P.typedOf(docOf(col), { entries: entryAnswer(col) }))
    : P.entriesOf(docOf(col), textsOf(col)));

  function gapInfo(col, e) {
    const span = el("span", "gapinfo");
    const update = brief => {
      const need = J.chars(brief) / room.cps();
      const at = P.clipOf(data, data.start) + e.at; // at counts from the scene's start; the page shows clip seconds
      span.textContent = `at ${at.toFixed(2)} s · gap ${e.gap.toFixed(2)} s · the brief needs ${need.toFixed(1)} s`;
      span.classList.toggle("over", !!brief && J.overflows(brief, e.gap, room.cps(), data.config.gap_margin));
    };
    return [span, update];
  }

  function field(col, key, which, value, cap, entry, spoken) {
    const wrap = el("label", "field");
    const tools = el("span", "field-tools");
    const name = el("span", "", which === "brief" ? "Brief" : "Full");
    const counter = el("span", "counter");
    const ta = document.createElement("textarea");
    ta.rows = which === "brief" ? 2 : 3;
    ta.value = value;
    Object.assign(ta.dataset, { col, key, field: which });
    // a name that holds still: the visible label's counter changes as you type
    ta.setAttribute("aria-label", `${spoken || (key === "summary" ? "summary" : `line ${key.split(":").pop()}`)}, ${LABEL[col]}, ${which}`);
    const extra = entry && entry.at !== undefined && which === "brief" ? gapInfo(col, entry) : null;
    const count = () => {
      const n = J.chars(ta.value);
      counter.textContent = `${n} / ${cap}`;
      counter.classList.toggle("over", n > cap);
      extra?.[1](ta.value);
    };
    ta.addEventListener("input", () => { count(); touched(col, true); room.setSource(col, entriesFromForm(col)); });
    count();
    tools.append(name, counter);
    wrap.append(tools, ta);
    if (extra) wrap.appendChild(extra[0]);
    return wrap;
  }

  // essential plays by itself at verbosity essential; detail waits for F (ADR 0066). Unset only in a hand draft.
  function importanceToggle(col, key, entry) {
    const wrap = el("label", "field importance");
    const sel = document.createElement("select");
    for (const [v, t] of [["", "not set"], ["essential", "essential"], ["detail", "detail"]]) {
      const o = el("option", "", t);
      o.value = v;
      sel.appendChild(o);
    }
    sel.value = entry.importance || "";
    Object.assign(sel.dataset, { col, key, field: "importance" });
    sel.setAttribute("aria-label", `${nameOf(entry)}, ${LABEL[col]}, importance`);
    sel.addEventListener("change", () => { touched(col, true); room.setSource(col, entriesFromForm(col)); });
    wrap.append(el("span", "", "Importance "), sel);
    return wrap;
  }
  // one typed entry's name for a screen reader: "box, line 3", "silent 2", "orientation"
  const nameOf = e => (e.event !== undefined ? `${e.type}, line ${e.order}` : e.id.replace(":", " "));

  function cell(col, key, texts, kind, entry) {
    const c = el("div", "entry-cell");
    const name = P.isV2(docOf(col)) ? nameOf(entry) : undefined;
    c.append(field(col, key, "brief", texts.brief, capOf(kind, "brief"), entry, name),
             field(col, key, "full", texts.full, capOf(kind, "full"), entry, name));
    if (PROPOSES.has(entry.type)) c.appendChild(importanceToggle(col, key, entry));
    const speak = el("button", "speak", "Speak");
    Object.assign(speak.dataset, { col, key });
    speak.addEventListener("click", () => {
      const e = key === "summary" ? entriesFromForm(col).summary : P.entryOf(entriesFromForm(col), key);
      room.cut(P.ALL);
      for (const t of [e.brief, e.full]) room.say(t, "description", key);
    });
    c.appendChild(speak);
    if (col === "machine" && data.draft && (key === "summary" || P.entryOf(room.sources.draft, key))) {
      const use = el("button", "use-draft", "Use the draft's text");
      use.dataset.key = key;
      use.addEventListener("click", () => {
        for (const which of ["brief", "full"]) {
          const from = document.querySelector(
            `textarea[data-col="draft"][data-key="${CSS.escape(key)}"][data-field="${which}"]`);
          const to = c.querySelector(`textarea[data-field="${which}"]`);
          to.value = from.value;
          to.dispatchEvent(new Event("input"));
        }
      });
      c.appendChild(use);
    }
    return c;
  }

  // a typed row's label: its place in the history (seq), its type, and where it is anchored
  function typedLabel(e) {
    const box = el("div", "entry-label");
    box.appendChild(el("strong", "", e.event !== undefined ? `${e.seq}. ${e.type}, line ${e.order}` : `${e.seq}. ${e.type}`));
    const l = e.event !== undefined ? byKey.get(`${e.event}:${e.order}`) : null;
    if (l) { // as a v1 row: the box's time in clip seconds, then who speaks
      box.appendChild(el("div", "dim", `${P.clipOf(data, l.t).toFixed(2)} s${l.speaker ? ` · ${l.speaker}` : ""}`));
    } else if (e.type === "silent") {
      const after = e.after ? `after line ${e.after.split(":").pop()}` : "before line 1";
      box.appendChild(el("div", "dim", `${e.at !== undefined ? `at ${e.at.toFixed(2)} s from the start` : after} · room ${Number(e.room).toFixed(1)} s`));
    }
    if (l) {
      const play = el("button", "play", "Play from here");
      play.dataset.key = e.id;
      play.addEventListener("click", () => {
        room.cut(P.ALL);
        const v = $("video");
        v.currentTime = Math.max(0, P.clipOf(data, l.t) - data.model.next_line_lead_s.value);
        v.play();
      });
      box.appendChild(play);
    }
    box.appendChild(el("p", "moves"));
    return box;
  }

  // pass2-v2 documents: one row per typed entry, in seq order (the history); a v1 column beside them is left out
  function renderTyped(have) {
    const body = $("entries-body");
    const typed = have.filter(c => P.isV2(docOf(c)));
    const grid = el("div", `entry-grid${typed.length === 2 ? " cols-2" : ""}`);
    const head = el("div", "entry-row head");
    head.appendChild(el("span", "", "Entry"));
    for (const col of typed) {
      const h = el("label", "col-head check");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "speak";
      radio.id = `speak-${col}`;
      radio.checked = room.speaking() === col;
      radio.addEventListener("change", () => room.speakFrom(col));
      h.append(radio, ` Speak the ${LABEL[col].toLowerCase()} · ${LABEL[col]}`);
      head.appendChild(h);
    }
    grid.appendChild(head);
    const notes = have.filter(c => !P.isV2(docOf(c))).map(c =>
      el("p", "note stale", `The ${LABEL[c].toLowerCase()} is a v1 document and is not shown here: run fleet-review migrate-drafts`));
    const first = docOf(typed[0]);
    for (const e of P.historyOf(first.entries)) {
      const row = el("div", "entry-row");
      row.dataset.key = e.id;
      if (e.event !== undefined) row.dataset.line = `${e.event}:${e.order}`;
      row.appendChild(typedLabel(e));
      for (const col of typed) {
        const x = P.entryOf(room.sources[col], e.id);
        row.appendChild(x ? cell(col, e.id, x, e.type, x) : el("div", "entry-cell dim", "no entry"));
      }
      grid.appendChild(row);
    }
    const actions = el("div", "actions");
    const url = `/api/scene/${encodeURIComponent(data.scene)}`;
    if (typed.includes("draft")) actions.appendChild(saveButton("draft-save", "Save the draft", () =>
      post(`${url}/draft`, { action: "save", entries: entryAnswer("draft") })
        .then(r => { data.draft = r.draft; room.setSource("draft", P.sourceOf(r.draft, null)); touched("draft", false); toast("Draft saved"); })));
    if (typed.includes("machine")) actions.appendChild(saveButton("pass2-save", "Save pass 2 edits", () => {
      const entries = entryAnswer("machine");
      return post(`${url}/pass2`, { action: "save", entries })
        .then(() => { data.corrected = { entries }; touched("machine", false); toast("Pass 2 edit recorded in the corrections log"); });
    }));
    body.replaceChildren(...notes, grid, actions);
    preview();
  }

  function rowLabel(key) {
    const box = el("div", "entry-label");
    if (key === "summary") {
      box.appendChild(el("strong", "", "Summary"));
    } else {
      const l = byKey.get(key);
      const order = key.split(":").pop();
      box.appendChild(el("strong", "", `line ${order}`));
      if (l) {
        box.appendChild(el("div", "dim", `${P.clipOf(data, l.t).toFixed(2)} s${l.speaker ? ` · ${l.speaker}` : ""}`));
        const play = el("button", "play", "Play from here");
        play.dataset.key = key;
        play.addEventListener("click", () => {
          room.cut(P.ALL);
          const v = $("video");
          v.currentTime = Math.max(0, P.clipOf(data, l.t) - data.model.next_line_lead_s.value);
          v.play();
        });
        box.appendChild(play);
      }
    }
    box.appendChild(el("p", "moves"));
    return box;
  }

  function render() {
    const body = $("entries-body");
    const have = cols();
    if (!have.length) {
      const why = el("p", "dim", "No draft and no pass 2 output for this scene yet.");
      const make = el("button", "", "Start a draft");
      make.id = "draft-create";
      make.addEventListener("click", () =>
        post(`/api/scene/${encodeURIComponent(data.scene)}/draft`, { action: "create" })
          .then(r => {
            data.draft = r.draft;
            room.setSource("draft", P.sourceOf(r.draft, null));
            room.speakFrom("draft");
            toast("Draft started");
            render();
          })
          .catch(e => toast(e.message, true)));
      body.replaceChildren(why, make);
      preview();
      return;
    }
    if (have.some(c => P.isV2(docOf(c)))) { renderTyped(have); return; }
    const grid = el("div", `entry-grid${have.length === 2 ? " cols-2" : ""}`);
    const head = el("div", "entry-row head");
    head.appendChild(el("span", "", "Entry"));
    for (const col of have) {
      const h = el("label", "col-head check");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "speak";
      radio.id = `speak-${col}`;
      radio.checked = room.speaking() === col;
      radio.addEventListener("change", () => room.speakFrom(col));
      h.append(radio, ` Speak the ${LABEL[col].toLowerCase()} · ${LABEL[col]}`);
      head.appendChild(h);
    }
    grid.appendChild(head);
    const keys = ["summary"];
    for (const col of have) for (const e of docOf(col).lines) if (!keys.includes(J.keyOf(e))) keys.push(J.keyOf(e));
    keys.sort((a, b) => (a === "summary" ? -1 : b === "summary" ? 1 : byKeyTime(a) - byKeyTime(b)));
    for (const key of keys) {
      const row = el("div", "entry-row");
      row.dataset.key = key;
      row.appendChild(rowLabel(key));
      for (const col of have) {
        const texts = room.sources[col];
        const e = key === "summary" ? texts.summary : P.entryOf(texts, key);
        row.appendChild(e ? cell(col, key, e, key === "summary" ? "summary" : "line", e) : el("div", "entry-cell dim", "no entry"));
      }
      grid.appendChild(row);
    }
    const actions = el("div", "actions");
    if (data.draft) actions.appendChild(saveButton("draft-save", "Save the draft", () =>
      post(`/api/scene/${encodeURIComponent(data.scene)}/draft`, { action: "save", ...textsOf("draft") })
        .then(r => { data.draft = r.draft; room.setSource("draft", P.sourceOf(r.draft, null)); touched("draft", false); toast("Draft saved"); })));
    if (data.machine) actions.appendChild(saveButton("pass2-save", "Save pass 2 edits", () => {
      const texts = textsOf("machine");
      return post(`/api/scene/${encodeURIComponent(data.scene)}/pass2`, { action: "save", ...texts })
        .then(() => { data.corrected = texts; touched("machine", false); toast("Pass 2 edit recorded in the corrections log"); });
    }));
    body.replaceChildren(grid, actions);
    preview();
  }
  const byKeyTime = key => byKey.get(key)?.t ?? Infinity;
  function saveButton(id, text, run) {
    const b = el("button", "", text);
    b.id = id;
    b.addEventListener("click", () => run().catch(e => toast(e.message, true)));
    return b;
  }

  // the open box's entry is highlighted
  let lastOpen = null;
  room.on("tick", () => {
    const open = room.openLine();
    const key = open ? J.keyOf(open) : null;
    if (key === lastOpen) return;
    lastOpen = key;
    document.querySelectorAll(".entry-row[data-key]").forEach(r =>
      r.classList.toggle("open", (r.dataset.line ?? r.dataset.key) === key));
  });

  // T: pass 2's join again at the slider's value; entries keep their shots until pass 2 runs again
  const slider = $("t-slider");
  slider.value = data.config.snap_t;
  function preview() {
    const T = Number(slider.value);
    $("t-out").textContent = `${T.toFixed(2)} s`;
    document.querySelectorAll(".entry-row").forEach(r => r.classList.remove("moving"));
    document.querySelectorAll(".entry-row .moves").forEach(p => { p.textContent = ""; });
    const doc = data.draft || data.machine;
    if (data.kind !== "evt" || !data.shots || !data.lines.length || !doc || P.isV2(doc)) {
      slider.disabled = true;
      $("save-t").disabled = true;
      $("save-t").setAttribute("aria-describedby", "t-new"); // the reason is linked only while Save T is disabled
      $("t-new").textContent = P.isV2(doc)
        ? "The T preview does not read pass2-v2 entries yet: code builds their skeleton (change T in pass2-config)."
        : "The T preview needs an in-engine scene with shots, lines and a draft or pass 2 output.";
      return;
    }
    $("save-t").removeAttribute("aria-describedby"); // enabled: the preview line says what Save would do, so no link
    const now = new Map(), later = new Map();
    for (const e of doc.lines) for (const s of e.shots || []) now.set(s, J.keyOf(e));
    const j = J.join(data.kind, data.start, data.end, data.lines, data.shots, { ...data.config, snap_t: T });
    for (const g of j.lines) for (const s of g.shots) later.set(s, J.keyOf(g));
    const moves = new Map(); // row key -> texts
    for (const s of data.shots.map(x => x.shot)) {
      const a = now.get(s) || "summary", b = later.get(s) || "summary";
      if (a === b) continue;
      const to = b === "summary" ? "to the summary" : `to line ${b.split(":").pop()}`;
      if (!moves.has(a)) moves.set(a, []);
      moves.get(a).push(`shot ${s} moves ${to} at T = ${T.toFixed(2)} s`);
    }
    for (const [key, texts] of moves) {
      const row = document.querySelector(`.entry-row[data-key="${CSS.escape(key)}"]`);
      if (!row) continue;
      row.classList.add("moving");
      row.querySelector(".moves").textContent = texts.join("; ");
    }
    const had = new Set(doc.lines.map(J.keyOf)), will = new Set(j.lines.map(J.keyOf));
    const order = k => `line ${k.split(":").pop()}`;
    const gain = [...will].filter(k => !had.has(k)).map(order), lose = [...had].filter(k => !will.has(k)).map(order);
    const parts = [];
    if (gain.length) parts.push(`would get an entry: ${gain.join(", ")}`);
    if (lose.length) parts.push(`would lose its entry: ${lose.join(", ")}`);
    $("t-new").textContent = parts.length ? `At T = ${T.toFixed(2)} s, ${parts.join("; ")}` : "";
  }
  slider.addEventListener("input", preview);
  $("save-t").addEventListener("click", () =>
    post("/api/pass2-config", { snap_t: Number(slider.value) })
      .then(cfg => { data.config = cfg; toast(`T saved: ${cfg.snap_t.toFixed(2)} s; pass 2 reads it on its next run`); })
      .catch(e => toast(e.message, true)));

  // the speech rate: measured from what was spoken, saved for pass 2's gap check
  function rateText() {
    const n = room.samples().length, cps = P.rateOf(room.samples());
    const saved = data.rate ? `Saved: ${data.rate.chars_per_s} characters a second (${data.rate.voice}).` :
      `Not saved: pass 2 uses ${data.config.fallback_cps} characters a second.`;
    const now = cps ? `Measured: ${cps.toFixed(1)} characters a second over ${n} utterances.` :
      "Not measured yet: play the scene with a voice.";
    $("rate-out").textContent = `${now} ${saved}`;
    const off = !cps || !room.hasVoices();
    $("save-rate").disabled = off;
    // the reasons are linked only while disabled; #no-voices only when there are no voices
    if (!off) $("save-rate").removeAttribute("aria-describedby");
    else $("save-rate").setAttribute("aria-describedby", room.hasVoices() ? "rate-out" : "rate-out no-voices");
  }
  room.on("pass", rateText);
  setInterval(rateText, 1000);
  rateText();
  $("save-rate").addEventListener("click", () => {
    const samples = room.samples().slice(-500).map(s => ({ chars: s.chars, seconds: Math.max(0.001, s.seconds) }));
    post("/api/speech-rate", { voice: room.voiceName(), rate_setting: room.rate(), samples })
      .then(r => { data.rate = r; rateText(); toast(`Speech rate saved: ${r.chars_per_s} characters a second`); })
      .catch(e => toast(e.message, true));
  });

  // copy settings: one paragraph for the Metaphor session
  $("copy-settings").addEventListener("click", () => {
    const cps = P.rateOf(room.samples());
    const text = P.settingsText(data.model, room.sw, {
      pacing: room.pacing(), voice: room.voiceName(), rate: room.rate(),
      measured: cps ? `measured ${cps.toFixed(1)} characters a second` : "not measured",
    });
    $("settings-text").textContent = text;
    (navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject(new Error("no clipboard")))
      .then(() => toast("Settings copied"), () => toast("Copy failed: select the text below and copy it", true));
  });

  // Play from start: the clip's first frame, then play
  $("play-start").addEventListener("click", () => {
    const v = $("video");
    room.cut(P.ALL);
    v.currentTime = 0;
    v.play().catch(() => {}); // a refused play (no gesture, a failed load) leaves the clip paused at 0
  });

  // the header's status line: the event, how many texts, the lines with no time, and whether the voice was measured
  const info = document.querySelector(".phead .pstat span:not(.pill)");
  const event = info.textContent.split(" · ")[0];
  const texts = (P.isV2(data.machine) ? data.machine : P.isV2(data.draft) ? data.draft : null)?.entries.length;
  function statLine() {
    const n = data.unplaced.length, measured = P.rateOf(room.samples()) !== null;
    info.textContent = [event, texts !== undefined ? `${texts} texts` : null,
      `${n} ${n === 1 ? "line" : "lines"} not placed`, measured ? "voice measured" : "voice not measured yet"]
      .filter(Boolean).join(" · ");
  }
  room.on("pass", statLine);
  statLine();

  // Mark texts reviewed (ADR 0083): the room's current pass 2 texts, sent as the pass 2 page's Save texts sends them
  const mark = $("mark-reviewed"), why = document.querySelector(".phead .why");
  const whyText = why.textContent;
  const hasV2 = document.getElementById("listen").dataset.hasV2 === "1";
  const marker = P.isV2(data.machine) && hasV2;
  function syncMark() {
    // final review M2: the server saw a pass 2 draft but the room's own load has none to send (load_machine and
    // load_v2 disagree): say so, instead of a click that fails half way and leaves the button dead
    if (hasV2 && !marker) {
      mark.disabled = true;
      why.textContent = "The room could not load this scene's pass 2 texts: reload the page.";
      return;
    }
    if (!marker) return; // no pass 2 draft: the server's reason stays
    mark.disabled = room.dirty;
    why.textContent = room.dirty ? "Save your text edits first." : whyText;
  }
  mark.addEventListener("click", () => {
    if (mark.disabled || !marker) return;
    mark.disabled = true;
    // inside the promise: anything the answer throws ends in the toast and syncMark, never a stuck button
    Promise.resolve().then(() => post(`/api/scene/${encodeURIComponent(data.scene)}/pass2v2`, {
      action: "texts",
      entries: entryAnswer("machine").map(e => (e.importance ? e : { id: e.id, brief: e.brief, full: e.full })),
    }))
      .then(() => {
        const pill = document.querySelector(".phead .pstat .pill");
        pill.className = "pill ok";
        pill.textContent = "texts reviewed"; // the pass 2 page's words (final review M5)
        toast("Texts marked reviewed");
      })
      .catch(e => toast(e.message, true))
      .finally(syncMark);
  });
  syncMark();

  render();
}

if (window.ListenRoom) listenPanel(window.ListenRoom);
else document.addEventListener("listen-ready", () => listenPanel(window.ListenRoom), { once: true });
