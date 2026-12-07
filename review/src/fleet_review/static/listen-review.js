// The listening room's page rules (ADR 0093): the script's order and its words, what counts as heard, the header
// primary's state, the editor's counter and fit, and the answers with their dirty count. Pure, so
// review/tools/js-check.mjs tests them in Node; listen.js and listen-panel.js do the DOM. Needs ListenPlan and Pass2Plan.
"use strict";
(function (root) {
  const P = () => root.ListenPlan;
  const PROPOSES = new Set(["box", "silent"]); // the types whose importance the maintainer answers
  const SPEAKS = new Set(["summary", "describe", "gap"]);
  const FIELDS = ["brief", "full", "importance"];

  // m:ss, whole seconds rounded down: a clock never shows 0:60
  function mss(t) {
    const s = Math.max(0, Math.floor(Number(t) || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }
  const orderOf = key => String(key).split(":").pop();
  const lineOf = (room, key) => room.lines.find(l => P().keyOf(l) === key) || null;

  // a column's texts as the script lists them: pass2-v2 entries (with their line key) or a v1 summary and lines
  function itemsOf(doc) {
    if (P().isV2(doc))
      return P().historyOf(doc.entries).map(e => ({ ...e, key: e.event !== undefined ? `${e.event}:${e.order}` : undefined }));
    return [{ id: "summary" }, ...doc.lines.map(e => ({ ...e, id: P().keyOf(e) }))];
  }

  // where a text sits, in words (no ids): "Scene opening", "At Bram's line", "Quiet moment after line 3"
  function placeOf(it, room) {
    if (it.id === "summary" || it.type === "orientation") return "Scene opening";
    if (it.type === "card") return "Before playback";
    if (it.type === "recap") return "After the movie";
    if (it.type === "silent") {
      if (it.after) return `Quiet moment after line ${orderOf(it.after)}`;
      if (it.at !== undefined) return `Quiet moment at ${mss(P().clipOf(room, room.start) + it.at)}`;
      return "Quiet moment before line 1";
    }
    if (!it.type && it.at !== undefined) return `Quiet moment after line ${it.order}`; // a v1 movie gap
    const key = it.key || `${it.event}:${it.order}`, l = lineOf(room, key), what = it.type === "choice" ? "choice" : "line";
    if (l && l.speaker) return `At ${l.speaker}'s ${what}`;
    return what === "choice" ? `At the choice at line ${orderOf(key)}` : `At line ${orderOf(key)}`;
  }

  // the placed lines and the texts in time order (clip seconds): a text after the line it belongs to
  function scriptRows(room, items) {
    const c = abs => P().clipOf(room, abs), zero = c(room.start), rows = [];
    const lines = P().byTime(room.lines), byKey = new Map(lines.map(l => [P().keyOf(l), l]));
    lines.forEach(l => rows.push({ kind: "line", key: P().keyOf(l), t: c(l.t), rank: 0, seq: 0, line: l }));
    items.forEach((it, i) => {
      let t;
      if (it.id === "summary" || it.type === "orientation" || it.type === "card") t = -Infinity;
      else if (it.type === "recap") t = Infinity;
      else if (it.type === "silent")
        t = it.after && byKey.has(it.after) ? c(byKey.get(it.after).end) + (it.offset || 0)
          : it.at !== undefined ? zero + it.at : zero + (it.offset || 0);
      else if (it.at !== undefined) t = zero + it.at; // a v1 movie gap
      else { const l = byKey.get(it.key || `${it.event}:${it.order}`); t = l ? c(l.t) : c(room.end); }
      rows.push({ kind: "text", id: it.id, t, rank: 1, seq: i, item: it });
    });
    const cmp = (a, b) => (a.t === b.t ? 0 : a.t < b.t ? -1 : 1);
    return rows.sort((a, b) => cmp(a, b) || a.rank - b.rank || a.seq - b.seq);
  }

  // ---- heard (ADR 0093): a text's speech event fired in place; Speak and Play from here never count ----
  const idOf = (entries, key) => (P().entryOf(entries, key) || {}).id || key;
  function heardIdOf(ev, entries) {
    if (SPEAKS.has(ev.kind)) return ev.key;
    if (ev.kind === "open" && ev.entry) return idOf(entries, ev.key); // a detail box: its cue is its in-place speech
    return null;
  }
  // the texts the mod says in place at these switches, each at its first event; one it never says is not counted
  function hearable(room, entries, sw) {
    const ev = entries.typed ? P().scheduleTyped(room, entries.typed, sw) : P().schedule(room, entries, sw);
    const at = new Map();
    for (const e of ev) { const id = heardIdOf(e, entries); if (id && !at.has(id)) at.set(id, e.at); }
    return at;
  }
  function firstUnheardAt(hear, heard) {
    let t = null;
    for (const [id, at] of hear) if (!heard.has(id) && (t === null || at < t)) t = at;
    return t;
  }
  const heardCount = (hear, heard) => [...hear.keys()].filter(id => heard.has(id)).length;
  const heardStoreKey = (scene, sha) => `fleet-listen-heard:${scene}:${sha || "none"}`;

  // ---- the header's one primary: listen first, then mark ----
  const missingWhy = n => `${n} ${n === 1 ? "text needs" : "texts need"} an importance`;
  function primaryState(s) {
    if (!s.hasV2) return { label: "Play from start", act: "play", disabled: false, why: "" };
    if (s.heard < s.total)
      return { label: s.heard ? "Keep listening" : "Play from start", act: s.heard ? "keep" : "play", disabled: false,
               why: `${s.heard} of ${s.total} texts heard` };
    const mark = why => ({ label: "Mark texts reviewed", act: "mark", disabled: !!why, why });
    if (s.dirty) return mark("Save your edits first");
    if (s.missing) return mark(missingWhy(s.missing));
    if (s.reviewed) return mark("Reviewed on this pass 2 draft");
    return mark("");
  }

  // ---- the editor ----
  const counter = root.Pass2Plan.counter; // pass 2's words and thresholds, shared
  function fitFact(it, cps) {
    if (it.type === "silent" && Number.isFinite(it.fits_chars)) return `The quiet moment fits about ${it.fits_chars} characters`;
    if (!it.type && it.at !== undefined && Number.isFinite(it.gap) && cps > 0)
      return `The quiet moment fits about ${Math.floor(it.gap * cps)} characters`;
    return "";
  }
  const capKind = it => it.type || (it.id === "summary" ? "summary" : "line");
  const capsOf = (it, cfg) => [cfg[`${capKind(it)}_brief_cap`], cfg[`${capKind(it)}_full_cap`]];

  // ---- answers: what each column's fields hold, compared with the saved copy ----
  // pass 2's: from your correction on this draft, importance only when you gave it (the model's is a suggestion);
  // the draft's: as written (a hand draft's importance is the maintainer's own)
  function answersOf(doc, corrected, col) {
    const out = {};
    if (!P().isV2(doc)) {
      const t = corrected || doc, by = new Map(t.lines.map(e => [P().keyOf(e), e]));
      out.summary = { brief: t.summary.brief, full: t.summary.full };
      for (const e of doc.lines) { const x = by.get(P().keyOf(e)) || e; out[P().keyOf(e)] = { brief: x.brief, full: x.full }; }
      return out;
    }
    const by = new Map(((corrected && corrected.entries) || []).map(e => [e.id, e]));
    for (const e of doc.entries) {
      const mine = by.get(e.id), x = mine || e, a = { brief: x.brief, full: x.full };
      if (PROPOSES.has(e.type)) a.importance = col === "machine" ? (mine && mine.importance) || null : e.importance || null;
      out[e.id] = a;
    }
    return out;
  }
  function suggestionsOf(doc) {
    const out = {};
    for (const e of doc.entries || []) if (PROPOSES.has(e.type) && e.importance) out[e.id] = e.importance;
    return out;
  }
  const missing = (answers, doc) => (doc.entries || []).filter(e => PROPOSES.has(e.type) && !answers[e.id].importance).length;
  function useSuggested(answers, doc) {
    const sug = suggestionsOf(doc), out = {};
    let n = 0;
    for (const [id, a] of Object.entries(answers)) {
      out[id] = { ...a };
      if ("importance" in a && !a.importance && sug[id]) { out[id].importance = sug[id]; n++; }
    }
    return { answers: out, n };
  }
  function dirtyCount(a, b, fields = FIELDS) {
    let n = 0;
    for (const id of Object.keys(a)) for (const k of fields) if ((a[id] || {})[k] !== (b[id] || {})[k]) n++;
    return n;
  }
  // the routes' body: {entries} for pass2-v2 (importance on box and quiet-moment texts), {summary, lines} for v1
  function bodyOf(doc, answers) {
    if (!P().isV2(doc))
      return { summary: { brief: answers.summary.brief, full: answers.summary.full },
               lines: doc.lines.map(e => { const a = answers[P().keyOf(e)]; return { event: e.event, order: e.order, brief: a.brief, full: a.full }; }) };
    return { entries: doc.entries.map(e => {
      const a = answers[e.id], o = { id: e.id, brief: a.brief, full: a.full };
      if (PROPOSES.has(e.type)) o.importance = a.importance;
      return o;
    }) };
  }
  const saveMessage = cols => (cols.length === 2 ? "Draft and pass 2 edits saved."
    : cols[0] === "draft" ? "Draft saved." : "Pass 2 edits saved.");
  const overVoiceIds = spans => new Set(spans.filter(s => s.overVoice && s.key).map(s => s.key));

  root.ListenReview = {
    mss, itemsOf, placeOf, scriptRows, idOf, heardIdOf, hearable, firstUnheardAt, heardCount, heardStoreKey,
    primaryState, missingWhy, counter, fitFact, capsOf, answersOf, suggestionsOf, missing, useSuggested, dirtyCount,
    bodyOf, saveMessage, overVoiceIds,
  };
})(globalThis);
