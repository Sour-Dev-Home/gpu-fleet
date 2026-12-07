// The pass 2 page's pure rules (ADR 0093), so review/tools/js-check.mjs can test them; pass2.js does the DOM.
// pass2page.py mirrors primaryState, counter and progressLine for the first paint.
"use strict";
(function (root) {
  const VERDICTS = ["correct", "wrong", "unsure"];
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  // the next text after i with no verdict, wrapping to the first; i itself when every other text has one
  function nextOpen(ids, ver, i) {
    for (let k = 1; k < ids.length; k++) {
      const j = (i + k) % ids.length;
      if (!ver[ids[j]]) return j;
    }
    return i;
  }
  const toggle = (now, v) => (now === v ? null : v);
  function counter(n, cap) {
    if (n > cap) return { text: `${n - cap} over`, over: true };
    if (n >= cap * 0.8) return { text: `${cap - n} left`, over: false };
    return { text: "", over: false };
  }
  function overOf(t, cur) {
    for (const [k, cap, word] of [["brief", t.bcap, "brief"], ["full", t.fcap, "full text"]]) {
      const n = cur.texts[t.id][k].length;
      if (n > cap) return `${t.place}: the ${word} is ${n - cap} over`;
    }
    return "";
  }
  function changes(texts, cur, saved) {
    let t = 0, i = 0, v = 0;
    for (const x of texts) {
      const a = cur.texts[x.id], b = saved.texts[x.id];
      if (a.brief !== b.brief || a.full !== b.full) t++;
      if ((cur.imp[x.id] ?? null) !== (saved.imp[x.id] ?? null)) i++;
      if ((cur.ver[x.id] ?? null) !== (saved.ver[x.id] ?? null)) v++;
    }
    return { t, i, v, n: t + i + v };
  }
  // Save review: a text over its cap, then a missing importance, then a saved review with nothing new
  function primaryState(texts, cur, saved, reviewed) {
    for (const x of texts) {
      const why = overOf(x, cur);
      if (why) return { disabled: true, why };
    }
    const missing = texts.filter(x => x.proposes && !cur.imp[x.id]).length;
    if (missing) return { disabled: true, why: `${plural(missing, "text needs", "texts need")} an importance` };
    if (reviewed && !changes(texts, cur, saved).n) return { disabled: true, why: "Saved; nothing new" };
    return { disabled: false, why: "" };
  }
  function restAnswers(texts, cur) {
    const out = {};
    for (const x of texts) if (x.proposes && !cur.imp[x.id] && x.suggested) out[x.id] = x.suggested;
    return out;
  }
  // the review action's body: every text; importance and verdicts only when an answer changed, each as the whole map
  function reviewBody(texts, cur, saved) {
    const body = { action: "review", texts: texts.map(x => ({ id: x.id, brief: cur.texts[x.id].brief,
      full: cur.texts[x.id].full, ...(x.proposes ? { importance: cur.imp[x.id] } : {}) })) };
    const c = changes(texts, cur, saved);
    if (c.i) body.importance = Object.fromEntries(texts.filter(x => x.proposes).map(x => [x.id, cur.imp[x.id]]));
    if (c.v) body.verdicts = Object.fromEntries(texts.filter(x => cur.ver[x.id]).map(x => [x.id, cur.ver[x.id]]));
    return body;
  }
  function savedMessage(c) {
    const parts = [c.t && plural(c.t, "text", "texts"), c.i && `${c.i} importance`,
                   c.v && plural(c.v, "verdict", "verdicts")].filter(Boolean);
    return parts.length ? `Review saved: ${parts.join(", ")}.` : "Review saved.";
  }
  function progressLine(texts, ver) {
    if (!texts.length) return "No texts in this draft.";
    const j = texts.filter(x => ver[x.id]).length;
    return j === texts.length ? "Every text has a verdict." : `${j} of ${texts.length} have a verdict.`;
  }
  const rowStatus = (x, cur) => (cur.ver[x.id] ? "judged" : overOf(x, cur) ? "over" : "todo");
  function keyAction(key, { typing, mods, proposes }) {
    if (typing || mods || typeof key !== "string" || key.length !== 1) return null;
    const k = key.toLowerCase();
    if (k === "j") return "next";
    if (k === "k") return "prev";
    if (k === "u") return "undo";
    if (k >= "1" && k <= "3") return `verdict:${VERDICTS[Number(k) - 1]}`;
    if ((k === "e" || k === "d") && proposes) return `importance:${k === "e" ? "essential" : "detail"}`;
    return null;
  }
  root.Pass2Plan = { VERDICTS, nextOpen, toggle, counter, overOf, changes, primaryState, restAnswers, reviewBody,
                     savedMessage, progressLine, rowStatus, keyAction };
})(typeof window !== "undefined" ? window : globalThis);
