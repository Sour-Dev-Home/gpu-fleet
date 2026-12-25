// The scene editor's rules and choices, pure (ADR 0100). validateAnswer mirrors fleet_review/pass2rules.py's
// validate_answer (without its skeleton check: the server built the skeleton) and is checked on the golden files the
// worker and the review app share (review/tools/js-check.mjs). The page's verdict is a convenience: the server's
// check on Save and on Use decides. Loads after listen-plan.js (ListenPlan.guard).
(function (root) {
  "use strict";
  const W = "\\p{L}\\p{N}_"; // Python's \w, near enough for words and names
  const PROPOSES = ["box", "silent"];
  const IMPORTANCE = ["essential", "detail"];
  const SOFT = new Set(["cap"]);
  const USE = "Use as the scene's pass 2";
  const AGAIN = "Start again from the scene's pass 2", ANYWAY = "Use this draft anyway";
  const CHANGED_FACT = "This scene changed since this draft";
  const MISSING_FACT = "This draft may be missing changes made to this scene";
  const SAME_FACT = "This draft has the same texts as the scene's pass 2";
  // only a record for this very draft can say the scene changed since it (payload.seen_draft, ADR 0147); a file in
  // place with nothing to start again from (payload.again null) holds what the draft holds
  const changedFact = data => (data.file && data.again === null ? SAME_FACT : data.seen_draft ? CHANGED_FACT : MISSING_FACT);
  const chars = s => [...String(s)].length; // code points, as Python's len
  const esc = s => String(s).replace(/[\\^$.*+?()[\]{}|/]/g, "\\$&"); // never "-": an invalid escape under u

  // ADR 0115: a run of . ! ? or … plus closing quotes or brackets, then whitespace, ends a sentence; a mark at the very end
  // starts none. Not counted: an ellipsis before a lowercase word, the dot of Mr, Mrs, Ms, Dr or St. Same as the Python rule.
  function sentenceCount(text) {
    const t = String(text).trim();
    let n = 1;
    for (const m of t.matchAll(/(?<![.!?\u2026])([.!?\u2026]+)["'\u201d\u2019\u00bb)\]}]*(?=\s)/gu)) {
      const run = m[1], after = t.slice(m.index + m[0].length).trimStart();
      if (/^\u2026+$/u.test(run) || /^\.{3,}$/u.test(run)) { if (/^\p{Ll}/u.test(after)) continue; }
      else if (run === "." && /\b(?:Mr|Mrs|Ms|Dr|St)$/u.test(t.slice(0, m.index))) continue;
      n++;
    }
    return n;
  }
  function sentencesOf(text) {
    const t = String(text).trim(), out = [];
    let start = 0;
    for (const m of t.matchAll(/(?<![.!?\u2026])([.!?\u2026]+)["'\u201d\u2019\u00bb)\]}]*(?=\s)/gu)) {
      const run = m[1], end = m.index + m[0].length, after = t.slice(end).trimStart();
      if (/^\u2026+$/u.test(run) || /^\.{3,}$/u.test(run)) { if (/^\p{Ll}/u.test(after)) continue; }
      else if (run === "." && /\b(?:Mr|Mrs|Ms|Dr|St)$/u.test(t.slice(0, m.index))) continue;
      out.push(t.slice(start, end).trim());
      start = end;
    }
    out.push(t.slice(start).trim());
    return out;
  }
  function words(text) {
    const flat = String(text).toLowerCase().replace(/['‘’]/g, "");
    return flat.replace(new RegExp(`[^${W}\\s]`, "gu"), " ").split(/\s+/u).filter(Boolean);
  }
  function runsOf(script, n) {
    const stream = script.flatMap(words), out = new Set();
    for (let i = 0; i + n <= stream.length; i++) out.add(stream.slice(i, i + n).join(" "));
    return out;
  }
  function runIn(text, runs, n) {
    const w = words(text);
    for (let i = 0; i + n <= w.length; i++) {
      const r = w.slice(i, i + n);
      if (runs.has(r.join(" "))) return r;
    }
    return null;
  }
  const namesIn = (text, names, exact = []) => names.filter(n =>
    new RegExp(`(?<![${W}])${esc(n)}(?![${W}])`, exact.includes(n) ? "u" : "iu").test(text));
  function scaffoldHits(text, literals, marks, scaf) {
    let s = String(text);
    for (const tok of scaf.allowed || []) s = s.split(tok).join(" ");
    const hits = new Set(), low = s.toLowerCase();
    for (const lit of literals)
      if (lit && new RegExp(`(?<![${W}-])${esc(lit.toLowerCase())}(?![${W}-])`, "u").test(low)) hits.add("literal");
    for (const c of root.ListenPlan.guard(s, scaf.patterns, marks, [])) hits.add(c);
    return [...hits].sort();
  }
  const problem = (path, code, message, extra = {}) => ({ path, code, message, ...extra });
  const isObject = x => !!x && typeof x === "object" && !Array.isArray(x);

  function validateAnswer(answer, kind, skeleton, checks, cfg, scaf, draft = false) {
    if (!(isObject(answer) && Object.keys(answer).length === 1 && Array.isArray(answer.entries)))
      return [problem("$", "schema", "the answer is {entries: [...]}")];
    const types = new Map(skeleton.map(e => [e.id, e.type]));
    const out = [], seen = new Set(), items = [];
    answer.entries.forEach((e, i) => {
      const at = `$.entries[${i}]`;
      if (!isObject(e) || typeof e.id !== "string") { out.push(problem(at, "schema", "an entry is an object with a text id")); return; }
      const id = e.id;
      if (!types.has(id)) { out.push(problem(at, "extra", "an id the skeleton does not hold")); return; }
      if (seen.has(id)) { out.push(problem(at, "duplicate", `${id} is given twice`)); return; }
      seen.add(id);
      const t = types.get(id), proposes = PROPOSES.includes(t);
      const allowed = new Set(["id", "brief", "full", ...(proposes ? ["importance"] : [])]);
      if (Object.keys(e).some(k => !allowed.has(k)) || !["id", "brief", "full"].every(k => k in e)
          || typeof e.brief !== "string" || typeof e.full !== "string") {
        out.push(problem(at, "field", `${id}: the fields are id, brief, full${proposes ? ", importance" : ""}`));
        return;
      }
      if (proposes && !IMPORTANCE.includes(e.importance) && !(draft && (e.importance === null || e.importance === undefined)))
        out.push(problem(`${at}.importance`, "importance", `${id}: importance is essential or detail`));
      items.push([at, id, t, e]);
    });
    for (const id of types.keys()) if (!seen.has(id)) out.push(problem(`$.entries[id=${id}]`, "missing", `${id} has no text`));
    const n = Number(cfg.script_run_words), runs = runsOf(checks.script, n);
    for (const [at, id, t, e] of items) {
      const caps = { brief: Number(cfg[`${t}_brief_cap`]), full: Number(cfg[`${t}_full_cap`]) };
      const texts = { brief: e.brief.trim(), full: e.full.trim() };
      for (const k of ["brief", "full"]) {
        const text = texts[k], path = `${at}.${k}`;
        if (!text) { if (!draft) out.push(problem(path, "empty", `${id} ${k} is empty`)); continue; }
        // ADR 0114/0115: a movie cue is one or two full sentences, each at least 4 words, the last ending with . ! or ?
        if (kind === "movie" && t === "silent" && k === "brief") {
          if (!sentencesOf(text).every(x => words(x).length >= 4 && /[.!?…]["'”’»)\]}]*$/u.test(x)))
            out.push(problem(path, "fragment", `${id} brief must be full sentences: each at least 4 words, ending with . ! or ?`));
          if (sentenceCount(text) > 2)
            out.push(problem(path, "cue-sentences", `${id} brief is ${sentenceCount(text)} sentences; at most 2`));
        }
        // ADR 0115: a card's or an orientation's full is the setup only, at most two sentences
        if ((t === "card" || t === "orientation") && k === "full" && sentenceCount(text) > 2)
          out.push(problem(path, "setup", `${id} full is ${sentenceCount(text)} sentences; at most 2`));
        if (chars(text) > caps[k]) out.push(problem(path, "cap", `${id} ${k} is ${chars(text)} characters; the cap is ${caps[k]}`));
        const ok = new Set((checks.shown[id] || []).map(x => x.toLowerCase()));
        const bad = [...new Set(namesIn(text, checks.guarded, checks.exact || []).filter(x => !ok.has(x.toLowerCase())))].sort();
        if (bad.length) out.push(problem(path, "name", `${id} ${k} names ${bad.join(", ")}, who the game has not shown yet`, { names: bad }));
        const run = runIn(text, runs, n);
        if (run) out.push(problem(path, "script-run", `${id} ${k} repeats ${n} or more script words in a row`, { run }));
        if (scaffoldHits(text, checks.literals, checks.marks || [], scaf).length) out.push(problem(path, "scaffold", `${id} ${k} holds scaffolding`));
      }
      if (texts.brief && texts.full && chars(texts.brief) > chars(texts.full))
        out.push(problem(`${at}.brief`, "brief-longer", `${id}: brief is longer than full`));
    }
    return out;
  }

  const skeletonOf = draft => draft.entries.map(e => Object.fromEntries(Object.entries(e).filter(([k]) =>
    k !== "brief" && k !== "full" && !(k === "importance" && PROPOSES.includes(e.type)))));
  const answersOf = draft => draft.entries.map(e => ({ id: e.id, brief: e.brief, full: e.full,
    ...(PROPOSES.includes(e.type) ? { importance: e.importance ?? null } : {}) }));
  // checked as Use checks it (draft=false): an empty text or a missing importance is a problem to show
  const check = (data, answers) => validateAnswer({ entries: answers }, data.draft.kind, skeletonOf(data.draft),
    data.checks, data.config, data.scaffolding, false);
  // checked as Save checks it (draft=true): only an answer that does not fit the draft's entries, or an importance
  // that is neither value nor unset, stops a Save; the rest are kept and shown. The codes are the server's
  // (payload.save_refuses, editor.py's SAVE_REFUSES); this default is for a caller without a payload (js-check)
  const SAVE_REFUSES = ["schema", "extra", "duplicate", "field", "missing", "importance"];
  const SAVE_BLOCKED = "These texts do not fit the draft's entries: reload the page.";
  // pass2rules.NO_SCRIPT, as a sentence: the server's refusal and the page's reason say the same thing
  const NO_SCRIPT = "The script-run check needs the script table: start fleet-review with --table.";
  function saveBlocks(data, answers) {
    const refuses = new Set(data.save_refuses || SAVE_REFUSES);
    return validateAnswer({ entries: answers }, data.draft.kind, skeletonOf(data.draft), data.checks, data.config,
      data.scaffolding, true).filter(p => refuses.has(p.code));
  }
  // after a Save: the stored texts, except a field typed again while the Save was on its way (sent: what it sent)
  const rebase = (now, sent, stored) => stored.map((s, i) => {
    const out = { ...s };
    for (const k of Object.keys(now[i] || {})) if (k !== "id" && now[i][k] !== (sent[i] || {})[k]) out[k] = now[i][k];
    return out;
  });
  const AT = /^\$\.entries\[(?:id=([^\]]+)|(\d+))\](?:\.(\w+))?$/;
  function byEntry(problems, answers) {
    const out = new Map();
    for (const p of problems) {
      const m = AT.exec(p.path);
      if (!m) continue;
      const id = m[1] ?? (answers[Number(m[2])] || {}).id;
      if (typeof id !== "string") continue;
      if (!out.has(id)) out.set(id, []);
      out.get(id).push({ ...p, field: m[3] || null });
    }
    return out;
  }
  // soft: the codes that flag without refusing (payload.soft, editor.py's SOFT); the default is for js-check
  function stateOf(probs, soft = SOFT) {
    const s = new Set(soft);
    return probs.some(p => !s.has(p.code)) ? "problem" : probs.length ? "over" : "clean";
  }
  const capsOf = (type, cfg) => [Number(cfg[`${type}_brief_cap`]), Number(cfg[`${type}_full_cap`])];
  function counter(text, cap) {
    const n = chars(String(text).trim());
    return { text: n > cap ? `${n} / ${cap} · ${n - cap} over` : `${n} / ${cap}`, over: n > cap };
  }
  function factCounts(states) {
    const n = k => states.filter(s => s === k).length, p = n("problem"), o = n("over"), c = n("clean");
    const parts = [];
    if (p) parts.push(p === 1 ? "1 with a problem" : `${p} with problems`);
    if (o) parts.push(o === 1 ? "1 over its cap" : `${o} over their caps`);
    if (c) parts.push(`${c} clean`);
    return `${states.length} ${states.length === 1 ? "entry" : "entries"}: ${parts.join(", ")}`;
  }
  // why Use is off, "" when the draft may be used
  function useWhy(hard, noScript) {
    if (hard) return hard === 1 ? "1 entry still has problems." : `${hard} entries still have problems.`;
    return noScript ? NO_SCRIPT : "";
  }
  // changed: the scene is not as this draft saw it (ADR 0147), so Start again comes first and Use is a second, plain
  // button. file: there is something to start again from (a pass 2 in place that would not make this same draft);
  // without it Use is the one button. second: that button, when there is one
  function primaryState({ dirty, hard, inUse, blocked = 0, noScript = false, changed = false, file = false,
    againWhy = "" }) {
    if (dirty) return { act: "save", label: "Save", disabled: !!blocked, why: blocked ? SAVE_BLOCKED : "" };
    const why = useWhy(hard, noScript && !inUse);
    if (changed) {
      const anyway = { label: ANYWAY, disabled: !!why, why };
      return file ? { act: "again", label: AGAIN, disabled: !!againWhy, why: againWhy, second: anyway }
        : { act: "anyway", ...anyway };
    }
    if (why) return { act: "use", label: USE, disabled: true, why };
    if (inUse) return { act: "use", label: USE, disabled: true, why: "This draft is the scene's pass 2." };
    return { act: "use", label: USE, disabled: false, why: "" };
  }
  function nextProblem(states, from) {
    const base = from < 0 ? -1 : from;
    for (let k = 1; k <= states.length; k++) {
      const i = (base + k) % states.length;
      if (states[i] !== "clean") return i;
    }
    return -1;
  }
  const labelOf = i => `Entry ${i + 1}`;
  const r3 = x => Math.round(x * 1000) / 1000;
  // seconds from the scene's start: a quiet moment its gap; the card the scene's head, up to the first line; the
  // recap the whole scene it sums up
  function spanOf(e, firstLineAt, dur) {
    // an in-engine quiet moment has no time of its own (ADR 0136: only a room and an offset from its box): it plays the scene
    if (e.type === "silent" && typeof e.at === "number") return [r3(e.at), r3(e.at + (e.silence_after ?? e.gap ?? e.room))];  // ADR 0115: a cue's silence_after
    if (e.type === "card") return [0, r3(firstLineAt ?? dur)];
    return [0, r3(dur)];
  }
  const mss = s => { const t = Math.max(0, Math.round(s)); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
  function contextOf(e, span, shots, lines) {
    const [a, b] = span;
    const sh = e.shots && e.shots.length ? shots.filter(s => e.shots.includes(s.shot)) : shots.filter(s => s.t < b && s.end > a);
    const ls = lines.filter(l => l.t < b && l.end > a);
    const before = e.after && !ls.some(l => l.key === e.after) ? lines.find(l => l.key === e.after) || null : null;
    return { shots: sh, lines: ls, before };
  }
  const shotNote = s => [s.setting, (s.people || []).join(", "), (s.actions || []).join(", ")].filter(Boolean).join("; ");
  // Pass 1 describes every shot alone, so each note repeats a person's appearance. A person is "seen" when their
  // appearance (stop words dropped) shares at least 60% of the words of the shorter one with an earlier appearance in
  // the list. An appearance under 3 content words is never matched: too little to tell people apart, so it shows.
  const STOP = new Set(["a", "an", "the", "in", "on", "of", "with", "and", "at", "to"]);
  const lookWords = t => new Set((t.toLowerCase().match(/[a-z0-9']+/g) || []).filter(w => !STOP.has(w)));
  function sameLook(a, b) {
    if (a.size < 3 || b.size < 3) return false;
    let n = 0;
    for (const w of a) if (b.has(w)) n++;
    return n / Math.min(a.size, b.size) >= 0.6;
  }
  // one note per shot: setting; people (a repeat shows only what they do); actions
  function shotNotes(shots) {
    const seen = [];
    return shots.map(s => {
      const people = [];
      for (const p of s.people || []) {
        const m = /^(.*\S)\s*\(([^()]*)\)$/.exec(p), look = m ? m[1] : p, doing = m ? m[2] : "", w = lookWords(look);
        if (seen.some(x => sameLook(x, w))) { if (doing) people.push(doing); continue; }
        seen.push(w);
        people.push(p);
      }
      return [s.setting, people.join(", "), (s.actions || []).join(", ")].filter(Boolean).join("; ");
    });
  }
  function noteOf(p, kind) {
    if (p.code === "name") return `names someone not shown yet: ${p.names.join(", ")}.`;
    if (p.code === "script-run") return `repeats ${p.run.length} or more script words: “${p.run.join(" ")}”.`;
    if (p.code === "brief-longer") return "brief longer than full.";
    if (p.code === "fragment") return "brief must be full sentences: each at least 4 words, ending with . ! or ?";
    if (p.code === "cue-sentences") return "brief is one or two short sentences: at most two.";
    if (p.code === "setup") return "full is the setup only: at most two sentences." + (kind === "evt" ? "" : " Move the rest to the recap.");  // an in-engine scene has no recap
    if (p.code === "scaffold") return `${p.field} holds scaffolding: an id, a key or a placeholder.`;
    if (p.code === "empty") return `${p.field} is empty.`;
    if (p.code === "importance") return "needs an importance: essential or detail.";
    return null; // cap: the counter says it
  }
  const ORIGIN = { model: "Started from the model's answer", failed: "Started from the failed answer", blank: "Started blank",
    pass2: "Started from the scene's pass 2" };
  const originText = s => ORIGIN[s] || ORIGIN.blank;

  root.EditorPlan = {
    PROPOSES, USE, SAVE_BLOCKED, NO_SCRIPT, words, sentenceCount, sentencesOf, runsOf, runIn, namesIn, scaffoldHits, validateAnswer, skeletonOf,
    answersOf, check, saveBlocks, rebase, byEntry,
    stateOf, capsOf, counter, factCounts, primaryState, nextProblem, labelOf, spanOf, mss, contextOf, shotNote, shotNotes, noteOf,
    originText, CHANGED_FACT, changedFact,
  };
})(globalThis);
