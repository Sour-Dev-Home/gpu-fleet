// The names page's choices (ADR 0070, ADR 0088), pure over the rows' and the card's data attributes; names.js does
// the DOM and review/tools/js-check.mjs tests these in Node.
"use strict";
(function (root) {
  // The table's filters (ADR 0088). "undecided" has no button: the queue's "names undecided" item and the chapter
  // files' "waits for N" link to it, and it means what they count (no reveal decided, waiting or not).
  // A switch, not a lookup table: the filter word comes from the URL, so no table entry is ever called by name.
  function inFilter(r, filter) {
    switch (filter) {
      case "names": return r.kind === "name";
      case "labels": return r.kind === "role";
      case "waiting": return r.group === "waiting";
      case "look": return r.group === "check";
      case "undecided": return !!r.unset;
      default: return true; // "all", none or an unknown word: every row
    }
  }
  // The chapter list holds "chN" (talks there) and "reveal:chN" (the name is revealed there, spec 5).
  const REVEAL = "reveal:";
  const inChapter = (r, ch) => !ch
    || (ch.startsWith(REVEAL) ? r.revealIn === ch.slice(REVEAL.length) : r.chapters.includes(ch));
  function filterRows(rows, { query, filter, chapter, hideUncaptured }) {
    const q = (query || "").trim().toLowerCase();
    return rows.filter(r =>
      (!q || [r.speaker, ...r.forms].some(s => s.toLowerCase().includes(q))) &&
      inFilter(r, filter) && inChapter(r, chapter) && (!hideUncaptured || r.captured)).map(r => r.id);
  }
  // A candidate line in one phrase: the reason beside "From this line" once a line is picked.
  const lineLabel = c => `${c.chapter || "no chapter"} · ${c.event} · ${c.order}${c.approximate ? " (approximate)" : ""}`;
  // One form per line, trimmed, no blanks, no repeats ignoring case (the server's rule, names._forms).
  function parseForms(text) {
    const seen = new Set(), out = [];
    for (const f of String(text).split(/\r?\n/).map(s => s.trim()).filter(Boolean))
      if (!seen.has(f.toLowerCase())) { seen.add(f.toLowerCase()); out.push(f); }
    return out;
  }
  // An open row (ADR 0088): how many fields differ from what the server holds. `moment` is a chosen line, "unset"
  // for back to undecided, or null for no change.
  function dirtyCount(orig, cur) {
    let n = 0;
    if (orig.box.trim() !== cur.box.trim()) n += 1;
    if (JSON.stringify(orig.forms) !== JSON.stringify(cur.forms)) n += 1;
    if (!!orig.exactCase !== !!cur.exactCase) n += 1;
    if (cur.moment != null) n += 1;
    return n;
  }
  // The one Save of an open row: a chosen line decides, back to undecided undecides, anything else is an edit; the
  // box, the forms and the exact-case box go with it.
  const saveAction = moment => moment === "unset" ? "undecide" : moment ? "decide" : "edit";
  // The POST /api/names body. The pick is exactly {kind, index, event, order, approximate} (names._pick). wait and
  // unwait carry the speaker only: the server counts the said-as-name lines itself (ADR 0088).
  function body(action, speaker, x) {
    if (action === "shared") return { action, based_on: x.basedOn, form: x.form, on: x.on };
    if (action === "rewrite") return { action, based_on: x.basedOn };
    if (action === "wait" || action === "unwait") return { action, speaker, based_on: x.basedOn };
    const plainAction = action === "never" || action === "keep" ? "decide" : action;
    const b = { action: plainAction, speaker, based_on: x.basedOn };
    if (action === "never") b.known_from = null;
    if (action === "keep") b.known_from = x.known ? { event: x.known.event, order: x.known.order } : null;
    if (action === "decide") {
      const c = x.cand;
      b.known_from = { event: c.event, order: c.order };
      b.pick = { kind: c.kind, index: c.index, event: c.event, order: c.order, approximate: c.approximate };
    }
    if (["decide", "never", "edit", "undecide"].includes(action)) {
      if (x.box !== undefined) b.box = x.box;
      if (x.formsText !== undefined) b.forms = parseForms(x.formsText);
      if (x.exactCase !== undefined) b.exact_case = x.exactCase;
    }
    if (action === "kind") b.kind = x.kind;
    return b;
  }
  // ---- the card (ADR 0088) ----
  // The step after `step`, or null after the last (or for a step the name does not have).
  function nextStep(steps, step) {
    const i = steps.indexOf(step);
    return i >= 0 && i + 1 < steps.length ? steps[i + 1] : null;
  }
  // The page's query string with the card pinned to one name (?decide=id), or unpinned (id null): a redraw in the
  // middle of a name's walk stays on that name; only its last answer lets the card move on (ADR 0088).
  function cardSearch(search, id) {
    const parts = String(search).replace(/^\?/, "").split("&").filter(x => x && x.split("=")[0] !== "decide");
    if (id) parts.push(`decide=${encodeURIComponent(id).replace(/%20/g, "+")}`);
    return parts.length ? `?${parts.join("&")}` : "";
  }
  // The name the URL pins ("" when none): applyFilters rewrites the URL's filters and carries this over, so the pin
  // lasts while the URL carries it (a plain reload, a table save, a 409 refresh) until a last answer clears it.
  function decideOf(search) {
    const p = String(search).replace(/^\?/, "").split("&").find(x => x.split("=")[0] === "decide");
    if (!p) return "";
    try { return decodeURIComponent(p.slice(p.indexOf("=") + 1).replace(/\+/g, " ")); } catch { return ""; }
  }
  // A box with nothing in it is never the true answer to "what does the text box call them".
  const boxBlank = text => !String(text).trim();
  // The table Save is off for a row with no change and for a blank box (the card's Keep is boxBlank alone).
  const saveBlocked = (dirty, blank) => dirty === 0 || blank;
  const BOX_REASON = "Type what the text box shows";
  // An open row's line beside Save (ADR 0093 Names 4): the disabled Save's reason ("No changes", or the blank box),
  // and "Not saved" only while something differs from the server.
  const saveLine = (n, blank) => ({ reason: blank ? BOX_REASON : n === 0 ? "No changes" : null, dirty: n > 0 });
  // Where the card opens: the step a save's reload stored for this same name, else its first step. A stored step for
  // another name, or a step this name does not have, is ignored.
  function cardResume(saved, id, steps) {
    let s = null;
    try { s = saved ? JSON.parse(saved) : null; } catch { s = null; }
    if (!s || s.id !== id || !steps.includes(s.step)) return { step: steps[0], done: [] };
    const done = (Array.isArray(s.done) ? s.done : []).filter(d => steps.includes(d) && d !== s.step);
    return { step: s.step, done };
  }
  // What one answer does: `post` is [action, body fields] (null when the answer is the row's value already: nothing to
  // save, the card moves on); `last` when the name leaves the card; `stay` when the card stays on this step.
  // cur: the card's data (box, forms, exact, kind); x: basedOn and what the step's fields hold.
  function cardAnswer(step, answer, cur, x) {
    const base = { basedOn: x.basedOn };
    const formsText = cur.forms.join("\n");
    if (step === "kind")
      return answer === cur.kind ? { post: null, last: false }
        : { post: ["kind", { ...base, kind: answer }], last: answer === "role" };
    if (step === "case") {
      const want = answer === "yes";
      return want === cur.exact ? { post: null, last: false }
        : { post: ["edit", { ...base, box: cur.box, formsText, exactCase: want }], last: false };
    }
    if (step === "box")
      return boxBlank(x.box) ? { post: null, last: false, refuse: true } : x.box.trim() === cur.box.trim() ? { post: null, last: false }
        : { post: ["edit", { ...base, box: x.box, formsText }], last: false };
    if (answer === "forms") return { post: ["edit", { ...base, box: cur.box, formsText: x.formsText }], last: false, stay: true };
    if (answer === "pick") return { post: ["decide", { ...base, cand: x.cand }], last: true };
    if (answer === "wait") return { post: ["wait", base], last: true };
    if (answer === "never") return { post: ["never", base], last: true };
    return { post: null, last: false };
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
    waited: "Waiting for later lines: it comes back to the card when a newly loaded script says the name.",
    undone: "Undone",
    rewritten: "The record file and the chapter files were rewritten from the log",
    unsure: "The server did not say whether the change was stored, so the page now shows the saved names: " +
            "check this row.",
  };
  // What the page does with an answer of POST /api/names or the names Undo (`what` "undo"): go on (2xx), reload
  // with a note (409: another tab changed the names), offer Rewrite (a JSON 500: the change is logged but a file
  // was not rewritten; Rewrite comes back to `rowId`), reload the row from the server (no answer, or another 5xx:
  // the change may have been stored before the failure, so the page shows the stored truth, re-review N4), or say
  // the server's sentence (a 4xx). `undoControl`: a control flipped for this change (a checkbox) goes back, which
  // only a 4xx allows, as it stored nothing. names.js shows `message` with textContent only.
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
  // Does this answer end in a page reload? Then the save's buttons stay blocked until the new page replaces this one;
  // otherwise (a refused change, Rewrite offered) names.js lets them go again.
  const reloads = r => r.do === "go" || r.do === "refresh" || r.do === "reload";
  // The row id in a URL hash; a malformed escape ("#%E0") is read as it is rather than stopping the page.
  function hashId(hash) {
    const raw = String(hash || "").replace(/^#/, "");
    try { return decodeURIComponent(raw); } catch { return raw; }
  }
  // On load: a note means a save (or a refused one) reloaded the page, so the row or the card takes the focus.
  const onLoad = note => ({ focus: !!note, note: note || null,
                            error: note === NOTES.stale || note === NOTES.staleUndo ||
                                   (typeof note === "string" && note.startsWith(NOTES.unsure)) });
  // The toast after a reload (ADR 0093): a save says what it saved, from the rail's Last change, with Undo (the rail's
  // revert). A refused, unsure, undone or rewritten reload never carries Undo: it would revert some other change.
  function loadToast(note, said) {
    const l = onLoad(note);
    if (!l.note) return null;
    if (l.error) return { message: l.note, error: true, undo: false };
    const undoable = (l.note === NOTES.saved || l.note === NOTES.waited) && !!said;
    const message = undoable && l.note === NOTES.saved ? `Saved. ${said}` : l.note;
    return { message, error: false, undo: undoable };
  }
  root.NamesPlan = { filterRows, lineLabel, parseForms, dirtyCount, saveLine, loadToast, saveAction, body, nextStep, cardResume, cardSearch,
                     decideOf, boxBlank, saveBlocked, BOX_REASON, reloads, cardAnswer, candVisible, moreText, onAnswer, hashId, onLoad, NOTES };
})(globalThis);
