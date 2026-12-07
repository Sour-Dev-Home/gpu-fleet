// The border editor's pure rules (ADR 0093), so review/tools/js-check.mjs can test them; review.js does the DOM.
"use strict";
(function (root) {
  const HALF_FRAME = 1 / 120; // the previews are 60 fps
  // m:ss.ss from rounded centiseconds, so 59.999 s reads 1:00.00, not 0:60.00
  function clock(t) {
    const cs = Math.round(t * 100), m = Math.floor(cs / 6000), rest = cs - m * 6000;
    return `${m}:${String(Math.floor(rest / 100)).padStart(2, "0")}.${String(rest % 100).padStart(2, "0")}`;
  }
  function moved(delta) {
    return Math.abs(delta) < HALF_FRAME ? "" : `${Math.abs(delta).toFixed(2)} s ${delta < 0 ? "earlier" : "later"}`;
  }
  // last: the border moved last ("start" or "end"); the error sits on its row
  function state({ start, end, savedStart, savedEnd, last }) {
    const bad = start >= end;
    const dirty = Math.abs(start - savedStart) >= HALF_FRAME || Math.abs(end - savedEnd) >= HALF_FRAME;
    const why = bad ? `Fix the ${last} first` : dirty ? "" : "No border moved";
    const error = bad ? { row: last, text: last === "end" ? "Before the start" : "After the end" } : null;
    return { bad, dirty, why, error };
  }
  root.BordersPlan = { clock, moved, state };
})(typeof window !== "undefined" ? window : globalThis);
