// The names page's choices (ADR 0070), pure over the rows' data attributes; names.js does the DOM and
// review/tools/js-check.mjs tests these in Node.
"use strict";
(function (root) {
  const GROUP = { undecided: "undecided", roles: "role?", check: "check", decided: "decided" };

  // The rows a search, a filter button, the chapter and the "hide not captured" setting leave on screen. The chapter
  // list holds "chN" (talks there) and "reveal:chN" (the name is revealed there, spec 5).
  const REVEAL = "reveal:";
  const inChapter = (r, ch) => !ch
    || (ch.startsWith(REVEAL) ? r.revealIn === ch.slice(REVEAL.length) : r.chapters.includes(ch));
  function filterRows(rows, { query, filter, chapter, hideUncaptured }) {
    const q = (query || "").trim().toLowerCase();
    const group = GROUP[filter]; // "all", none or an unknown word: every group
    return rows.filter(r =>
      (!q || [r.speaker, ...r.forms].some(s => s.toLowerCase().includes(q))) &&
      (!group || r.group === group) &&
      inChapter(r, chapter) &&
      (!hideUncaptured || r.captured)).map(r => r.id);
  }
  // The same label pages.known_label renders before the page is live.
  const knownLabel = c =>
    `Known from here: ${c.chapter || "no chapter"} · ${c.event} · ${c.order}${c.approximate ? " (approximate)" : ""}`;
  // One form per line, trimmed, no blanks, no repeats ignoring case (the server's rule, names._forms).
  function parseForms(text) {
    const seen = new Set(), out = [];
    for (const f of String(text).split(/\r?\n/).map(s => s.trim()).filter(Boolean))
      if (!seen.has(f.toLowerCase())) { seen.add(f.toLowerCase()); out.push(f); }
    return out;
  }
  // A decided row's Save: accent only when the box (as the server trims it) or the forms changed.
  function editState(orig, cur) {
    const changed = orig.box.trim() !== cur.box.trim() || JSON.stringify(orig.forms) !== JSON.stringify(cur.forms);
    return { changed, label: changed ? "Save" : "Saved" };
  }
  // The undecided row after afterId: captured chapters first (their names.json waits), then the rest; wraps.
  function nextUndecided(rows, afterId) {
    const und = rows.filter(r => r.group === "undecided");
    const ranked = [...und.filter(r => r.captured), ...und.filter(r => !r.captured)];
    if (!ranked.length) return null;
    const next = ranked[(ranked.findIndex(r => r.id === afterId) + 1) % ranked.length].id;
    return next === afterId ? null : next;
  }
  // Where the page goes after a save: a decision on an undecided row moves on to the next one; an edit, a kind, or a
  // change to a row that was already decided stays on that row.
  function afterSave(action, rows, id) {
    const row = rows.find(r => r.id === id);
    if ((action === "decide" || action === "never") && row && row.group === "undecided")
      return nextUndecided(rows, id) || id;
    return id;
  }
  // The POST /api/names body. The pick is exactly {kind, index, event, order, approximate} (names._pick).
  function body(action, speaker, x) {
    if (action === "shared") return { action, based_on: x.basedOn, form: x.form, on: x.on };
    if (action === "rewrite") return { action, based_on: x.basedOn };
    const plainAction = action === "never" || action === "keep" ? "decide" : action;
    const b = { action: plainAction, speaker, based_on: x.basedOn };
    if (action === "never") b.known_from = null;
    if (action === "keep") b.known_from = x.known ? { event: x.known.event, order: x.known.order } : null;
    if (action === "decide") {
      const c = x.cand;
      b.known_from = { event: c.event, order: c.order };
      b.pick = { kind: c.kind, index: c.index, event: c.event, order: c.order, approximate: c.approximate };
    }
    if (action === "decide" || action === "never" || action === "edit") {
      if (x.box !== undefined) b.box = x.box;
      if (x.formsText !== undefined) b.forms = parseForms(x.formsText);
    }
    if (action === "kind") b.kind = x.kind;
    return b;
  }
  // The "Candidates per kind" setting: later "someone says it" moments fold away; the checked one and a first line
  // always stay.
  const candVisible = (c, per) => c.kind !== "said" || c.index < per || !!c.checked;
  const moreText = (serverMore, hidden) => {
    const n = serverMore + hidden;
    return n ? `${n} more moment${n === 1 ? "" : "s"} where the name is said` : "";
  };
  // What the page does with an answer of POST /api/names or the names Undo: go on (2xx), refresh the list (409:
  // another tab changed the names), offer Rewrite (a JSON 500: the change is logged but a file was not rewritten),
  // or say the server's sentence (anything else). names.js shows `message` with textContent only.
  function onAnswer(status, json) {
    if (status >= 200 && status < 300) return { do: "go" };
    const d = json && json.detail;
    const message = d == null ? `the server failed (${status})` : typeof d === "string" ? d : JSON.stringify(d);
    if (status === 409) return { do: "refresh", message };
    if (status === 500 && json && typeof json.record_sha === "string" && /rewrite/i.test(message))
      return { do: "rewrite", message, basedOn: json.record_sha };
    return { do: "say", message };
  }
  root.NamesPlan = { filterRows, knownLabel, parseForms, editState, nextUndecided, afterSave, body, candVisible,
                     moreText, onAnswer };
})(globalThis);
