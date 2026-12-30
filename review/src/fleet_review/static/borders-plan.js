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
  // Lost lines (ADR 0151): `lines` are [scene, t, end, key] pieces of the strong lines. Against the borders shown,
  // what `now` cuts off this scene and takes in of others, others first: {scene, own, at: [a time per line]}.
  const EPS = 0.0005; // fleet_review.state.EPS
  function lost(lines, scene, shown, now) {
    const inside = (t, end, b) => t >= b.start - EPS && end <= b.end + EPS; // on a border is inside
    const overlaps = (t, end, b) => t < b.end - EPS && end > b.start + EPS;
    const found = new Map(); // scene -> Map(line key -> earliest piece time)
    for (const [of, t, end, key] of lines) {
      const hit = of === scene ? inside(t, end, shown) && !inside(t, end, now)
        : overlaps(t, end, now) && !overlaps(t, end, shown);
      if (!hit) continue;
      const keys = found.get(of) || found.set(of, new Map()).get(of);
      keys.set(key, Math.min(t, keys.get(key) ?? t));
    }
    return [...found].map(([of, keys]) => ({ scene: of, own: of === scene, at: [...keys.values()].sort((a, b) => a - b) }))
      .sort((a, b) => a.own - b.own || a.scene.localeCompare(b.scene));
  }
  // With nothing moved: this scene's own lines already outside the borders shown, in the same shape, `stays` set.
  function outside(lines, scene, shown) {
    return lost(lines.filter(([of]) => of === scene), scene, { start: -Infinity, end: Infinity }, shown)
      .map(f => ({ ...f, stays: true }));
  }
  // [the bold part, the rest before the times]
  function lostSays({ scene, own, stays, at }) {
    const one = at.length === 1, is = one ? "is" : "are";
    return [`${at.length} line${one ? "" : "s"} of ${own ? "this scene" : scene}`,
      stays ? ` ${is} outside these borders, at ` : own ? ` ${is} cut off, at ` : ` ${is} inside these borders, at `];
  }
  root.BordersPlan = { clock, moved, state, lost, outside, lostSays };
})(typeof window !== "undefined" ? window : globalThis);
