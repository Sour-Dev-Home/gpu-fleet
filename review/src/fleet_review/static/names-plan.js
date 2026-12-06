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
  // Undecided means no reveal decided (known_from "unset"), whatever the row's group: a speaker proposed as a role
  // is listed under Roles to confirm and is still undecided (review I1). One meaning for the filter, Next undecided,
  // the header's pill and the chapter files' "waits for N".
  const isUndecided = r => r.group === "undecided" || !!r.unset;
  const inGroup = (r, group) => !group || (group === "undecided" ? isUndecided(r) : r.group === group);
  function filterRows(rows, { query, filter, chapter, hideUncaptured }) {
    const q = (query || "").trim().toLowerCase();
    const group = GROUP[filter]; // "all", none or an unknown word: every group
    return rows.filter(r =>
      (!q || [r.speaker, ...r.forms].some(s => s.toLowerCase().includes(q))) &&
      inGroup(r, group) &&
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
    const changed = orig.box.trim() !== cur.box.trim() || JSON.stringify(orig.forms) !== JSON.stringify(cur.forms)
      || !!orig.exactCase !== !!cur.exactCase; // ADR 0086's "also an ordinary word" box
    return { changed, label: changed ? "Save" : "Saved" };
  }
  // The undecided row after afterId: captured chapters first (their names.json waits), then the rest, each with the
  // Undecided group before proposed roles; wraps.
  function nextUndecided(rows, afterId) {
    const und = rows.filter(isUndecided);
    const rank = r => (r.captured ? 0 : 2) + (r.group === "undecided" ? 0 : 1);
    const ranked = und.map((r, i) => [rank(r), i, r]).sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(x => x[2]);
    if (!ranked.length) return null;
    const next = ranked[(ranked.findIndex(r => r.id === afterId) + 1) % ranked.length].id;
    return next === afterId ? null : next;
  }
  // Where the page goes after a save: a decision on an undecided row moves on to the next one; an edit, a kind, or a
  // change to a row that was already decided stays on that row.
  function afterSave(action, rows, id) {
    const row = rows.find(r => r.id === id);
    if ((action === "decide" || action === "never") && row && isUndecided(row))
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
      if (x.exactCase !== undefined) b.exact_case = x.exactCase;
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
  // The notes a reload shows (sessionStorage carries them over it).
  const NOTES = {
    stale: "The names changed in another tab, so nothing was saved. The page now shows the saved names: " +
           "check this row and decide again.",
    staleUndo: "The names changed in another tab, so nothing was undone.",
    saved: "Saved",
    undone: "Undone",
    rewritten: "The record file and the chapter files were rewritten from the log",
    unsure: "The server did not say whether the change was stored, so the page now shows the saved names: " +
            "check this row.",
  };
  // What the page does with an answer of POST /api/names or the names Undo (`what` "undo"): go on (2xx), reload
  // with a note (409: another tab changed the names), offer Rewrite (a JSON 500: the change is logged but a file
  // was not rewritten; Rewrite comes back to `rowId`), reload the row from the server (no answer, or another 5xx:
  // the change may have been stored before the failure, so the page shows the stored truth, re-review N4), or say
  // the server's sentence (a 4xx). `undoControl`: a control flipped for this change (a checkbox, the kind) goes
  // back, which only a 4xx allows, as it stored nothing. names.js shows `message` with textContent only.
  function onAnswer(status, json, what, rowId) {
    if (status >= 200 && status < 300) return { do: "go", undoControl: false };
    const d = json && json.detail;
    const message = d == null ? `the server failed (${status})` : typeof d === "string" ? d : JSON.stringify(d);
    if (status === 409)
      return { do: "refresh", message, note: what === "undo" ? NOTES.staleUndo : NOTES.stale, undoControl: false };
    if (status === 500 && json && typeof json.record_sha === "string" && /rewrite/i.test(message))
      return { do: "rewrite", message, basedOn: json.record_sha, rowId: rowId || null, undoControl: false };
    if (status === 0 || status >= 500)
      return { do: "reload", message, note: `${NOTES.unsure} (${message})`, rowId: rowId || null, undoControl: false };
    return { do: "say", message, undoControl: true };
  }
  // The row id in a URL hash; a malformed escape ("#%E0") is read as it is rather than stopping the page.
  function hashId(hash) {
    const raw = String(hash || "").replace(/^#/, "");
    try { return decodeURIComponent(raw); } catch { return raw; }
  }
  // On load: a note means a save (or a refused one) reloaded the page, so the reopened row takes the focus.
  const onLoad = note => ({ focus: !!note, note: note || null,
                            error: note === NOTES.stale || note === NOTES.staleUndo ||
                                   (typeof note === "string" && note.startsWith(NOTES.unsure)) });
  root.NamesPlan = { filterRows, knownLabel, parseForms, editState, nextUndecided, afterSave, body, candVisible,
                     moreText, onAnswer, hashId, onLoad, NOTES };
})(globalThis);
