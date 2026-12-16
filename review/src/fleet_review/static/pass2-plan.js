// The pass 2 page's pure rules (ADR 0093, 0107), so review/tools/js-check.mjs can test them; pass2.js does the DOM.
// pass2page.py mirrors missingOf, counter and progressLine for the first paint.
"use strict";
(function (root) {
  const VERDICTS = ["correct", "wrong", "unsure"];
  const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
  // the next text after i that still misses something, wrapping to the first; i itself when no other does
  function nextOpen(missing, i) {
    for (let k = 1; k < missing.length; k++) {
      const j = (i + k) % missing.length;
      if (missing[j]) return j;
    }
    return i;
  }
  const toggle = (now, v) => (now === v ? null : v);
  function counter(n, cap) {
    if (n > cap) return { text: `${n - cap} over`, over: true };
    if (n >= cap * 0.8) return { text: `${cap - n} left`, over: false };
    return { text: "", over: false };
  }
  // pass2review.py too_long: fits is the room in characters, null for a text without one
  const tooLong = (brief, fits) => fits !== null && brief.length > fits;
  const over = (t, cur) => cur.texts[t.id].brief.length > t.bcap || cur.texts[t.id].full.length > t.fcap;
  // a Wrong anywhere in the chapter makes every text ask for a verdict; else only the sampled ones (pass2review.py)
  const everyone = (texts, cur, elsewhere) => elsewhere || texts.some(t => cur.ver[t.id] === "wrong");
  // what a text still misses, the first of: over a cap, an importance, a verdict. Unsure still needs a decision
  function missingOf(t, cur, all) {
    if (over(t, cur)) return "over";
    if (t.proposes && !cur.imp[t.id]) return "importance";
    return (all || t.sampled) && cur.ver[t.id] !== "correct" ? "verdict" : "";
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
  // whether the texts can be sent as the finished review (the verdicts are counted apart)
  const complete = (texts, cur) => texts.every(t => !over(t, cur) && (!t.proposes || !!cur.imp[t.id]));
  // st: { reviewed, draft } as saved. Save is off only when it would change nothing
  function primaryState(texts, cur, saved, st) {
    if (texts.length && (changes(texts, cur, saved).n || (complete(texts, cur) && (!st.reviewed || st.draft))))
      return { disabled: false, why: "" };
    const begun = st.reviewed || st.draft || texts.some(t => saved.ver[t.id]);
    return { disabled: true, why: begun ? "Saved; nothing new" : "Nothing to save yet" };
  }
  function restAnswers(texts, cur) {
    const out = {};
    for (const x of texts) if (x.proposes && !cur.imp[x.id] && x.suggested) out[x.id] = x.suggested;
    return out;
  }
  // action "review" or "draft": every text; the verdicts when one changed, as the whole map. A review also sends the
  // importance when one changed or a draft holds it: a draft's importance is not confirmed until a review says so
  function saveBody(action, texts, cur, saved, st) {
    const body = { action, base: st.base, texts: texts.map(x => ({ id: x.id, brief: cur.texts[x.id].brief,
      full: cur.texts[x.id].full, ...(x.proposes ? { importance: cur.imp[x.id] ?? null } : {}) })) };
    const c = changes(texts, cur, saved);
    if (action === "review" && (c.i || st.draft))
      body.importance = Object.fromEntries(texts.filter(x => x.proposes).map(x => [x.id, cur.imp[x.id]]));
    if (c.v) body.verdicts = Object.fromEntries(texts.filter(x => cur.ver[x.id]).map(x => [x.id, cur.ver[x.id]]));
    return body;
  }
  // the page was opened on `saved`; the server now holds `fresh`. What the reviewer changed stays, the rest is taken over
  function merge(cur, saved, fresh) {
    const pick = (a, b, c) => (a === b ? c : a), out = { texts: {}, imp: {}, ver: {} };
    for (const id of Object.keys(fresh.texts)) {
      out.texts[id] = Object.fromEntries(["brief", "full"].map(k => [k, pick(cur.texts[id][k], saved.texts[id][k], fresh.texts[id][k])]));
      out.imp[id] = pick(cur.imp[id] ?? null, saved.imp[id] ?? null, fresh.imp[id] ?? null);
      // an unsaved verdict was given to the words on screen then: other words now, and it is asked again
      const same = ["brief", "full"].every(k => out.texts[id][k] === cur.texts[id][k]);
      out.ver[id] = same ? pick(cur.ver[id] ?? null, saved.ver[id] ?? null, fresh.ver[id] ?? null) : fresh.ver[id] ?? null;
    }
    return out;
  }
  function savedMessage(c, word = "Review saved") {
    const parts = [c.t && plural(c.t, "text", "texts"), c.i && `${c.i} importance`,
                   c.v && plural(c.v, "verdict", "verdicts")].filter(Boolean);
    return parts.length ? `${word}: ${parts.join(", ")}.` : `${word}.`;
  }
  function progressLine(texts, cur, all) {
    if (!texts.length) return "No texts in this draft.";
    const o = texts.filter(t => over(t, cur)).length, i = texts.filter(t => t.proposes && !cur.imp[t.id]).length;
    const v = texts.filter(t => (all || t.sampled) && cur.ver[t.id] !== "correct").length;
    const parts = [o && plural(o, "is too long", "are too long"), i && plural(i, "needs an importance", "need an importance"),
                   v && plural(v, "needs a verdict", "need a verdict")].filter(Boolean);
    return parts.length ? `${parts.join(", ")}.` : "Nothing left to check.";
  }
  function keyAction(key, { typing, mods, proposes, asks }) {
    if (typing || mods || typeof key !== "string" || key.length !== 1) return null;
    const k = key.toLowerCase();
    if (k === "j") return "next";
    if (k === "k") return "prev";
    if (k === "u") return "undo";
    if (k >= "1" && k <= "3" && asks) return `verdict:${VERDICTS[Number(k) - 1]}`;
    if ((k === "e" || k === "d") && proposes) return `importance:${k === "e" ? "essential" : "detail"}`;
    return null;
  }
  root.Pass2Plan = { VERDICTS, nextOpen, toggle, counter, tooLong, everyone, missingOf, changes, complete, primaryState,
                     restAnswers, saveBody, merge, savedMessage, progressLine, keyAction };
})(typeof window !== "undefined" ? window : globalThis);
