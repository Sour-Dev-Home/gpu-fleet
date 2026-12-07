// The toast's timing (ADR 0091; WCAG 2.2.1), pure so review/tools/js-check.mjs can test it; review.js does the DOM.
// A plain notice hides after 2.6 s and an error stays until the next one (as before). A notice with Undo stays until
// the next action or 10 s after the pointer and focus have both left it, whichever is later: a person who is reading
// it, or about to press Undo, never loses it.
"use strict";
(function (root) {
  const PLAIN_MS = 2600, UNDO_MS = 10000;
  // the state after `event` at `now` (ms): { kind, shownAt, pointer, focus, leftAt, actedAt }
  function step(s, event, now) {
    switch (event) {
      case "plain": case "error": case "undo":
        return { kind: event, shownAt: now, pointer: false, focus: false, leftAt: now, actedAt: null };
      case "pointerin": return { ...s, pointer: true };
      case "pointerout": return { ...s, pointer: false, leftAt: s.focus ? s.leftAt : now };
      case "focusin": return { ...s, focus: true };
      case "focusout": return { ...s, focus: false, leftAt: s.pointer ? s.leftAt : now };
      case "act": return s.actedAt === null ? { ...s, actedAt: now } : s;
      default: return s;
    }
  }
  // when to hide (ms), or null: not by itself (an error, or an Undo notice not yet due)
  function hideAt(s) {
    if (!s || s.kind === "error") return null;
    if (s.kind === "plain") return s.shownAt + PLAIN_MS;
    if (s.pointer || s.focus || s.actedAt === null) return null;
    return Math.max(s.actedAt, s.leftAt + UNDO_MS);
  }
  // whether a keydown is the next action: not Tab (how a keyboard user reaches Undo), not a modifier alone, not a
  // held key's repeats
  const NOT_ACT = new Set(["Tab", "Shift", "Control", "Alt", "Meta"]);
  const isAct = (key, repeat) => !repeat && !NOT_ACT.has(key);
  root.ToastPlan = { step, hideAt, isAct, PLAIN_MS, UNDO_MS };
})(globalThis);
