// The chapter view's pure part (ADR 0093): words, time ranges, the acceptance note, story order, the URL hash and
// where the narrow panel goes. chapter.js does the DOM; review/tools/js-check.mjs tests this file in Node.
"use strict";
(function (root) {
  const FPS = 60; // the longplay's frame rate (review.js FPS)
  const clock = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
  const range = (a, b) => `${clock(a)} to ${clock(b)}`;
  const WORDS = { conflict: ["bad", "problem"], new: ["todo", "to review"], low: ["todo", "to review"],
                  neighbour: ["todo", "neighbour changed"], stale: ["stale", "stale"], leftover: ["todo", "to review"] };
  const word = state => WORDS[state] || null;
  const s2 = f => (Math.abs(f) / FPS).toFixed(2);
  function acceptanceNote(row) {
    if (!row) return null;
    const parts = [];
    if (row.start_out) parts.push(`the start ${s2(row.start_frames)} s`);
    if (row.end_out) parts.push(`the end ${s2(row.end_frames)} s`);
    return parts.length ? `The run moved ${parts.join(" and ")} from your border.` : null;
  }
  const address = url => url.slice(url.lastIndexOf("/") + 1);
  function items(data) {
    return [
      ...data.leftovers.map(r => ({ kind: "leftover", key: address(r.url), start: r.start, end: r.end, ref: r, k: 0 })),
      ...data.skipped.map(r => ({ kind: "skipped", key: r.id, start: r.start, end: r.end, ref: r, k: 1 })),
      ...data.scenes.map(r => ({ kind: "scene", key: r.scene, start: r.start, end: r.end, ref: r, k: 2 })),
    ].sort((p, q) => p.start - q.start || p.k - q.k);
  }
  function parseHash(hash) {
    const m = /^#([slx])=(.+)$/.exec(hash || "");
    if (!m) return null;
    try { return { kind: m[1], value: decodeURIComponent(m[2]) }; } catch { return null; }
  }
  const formatHash = sel => `#${sel.kind}=${encodeURIComponent(sel.value)}`;
  const selOf = it => ({ kind: it.kind === "leftover" ? "x" : "s", value: it.key });
  function resolve(sel, list, lines, next) {
    if (!list.length) return null;
    if (sel && sel.kind === "l" && lines.some(l => `${l.event}:${l.order}` === sel.value)) return sel;
    if (sel && sel.kind !== "l") {
      const hit = list.find(i => i.key === sel.value && (sel.kind === "x") === (i.kind === "leftover"));
      if (hit) return selOf(hit);
      if (sel.kind === "x") {
        const [a, b] = sel.value.split("-").map(Number);
        const mid = (a + b) / 2;
        const cover = Number.isFinite(mid) && list.find(i => i.start <= mid && mid < i.end);
        if (cover) return selOf(cover);
      }
    }
    if (next && list.some(i => i.kind === "scene" && i.key === next)) return { kind: "s", value: next };
    return selOf(list[0]);
  }
  function anchorOf(list, key) {
    const i = list.findIndex(x => x.key === key);
    for (let j = i; j >= 0; j--) if (list[j].kind !== "skipped") return list[j].key;
    return null;
  }
  const parseKeys = text => [...new Set(text.split(",").map(s => s.trim()).filter(Boolean))];
  function choiceFact(m) {
    if (m.none) return "No choices";
    const n = m.keys.length;
    return n ? `${n} choice line${n === 1 ? "" : "s"}` : "";
  }
  root.ChapterPlan = { clock, range, word, acceptanceNote, address, items, parseHash, formatHash, resolve, anchorOf,
                       parseKeys, choiceFact };
})(globalThis);
