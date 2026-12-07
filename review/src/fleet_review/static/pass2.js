// The pass 2 page, one text at a time (ADR 0093): a list beside one large text; a verdict moves on to the next text
// without one; keys J K, 1 2 3, E D, U, Esc; one Save review posts texts, importance and verdicts in one request.
// The rules are in pass2-plan.js; this file reads the server's markup and draws.
"use strict";
(function () {
  const root = document.querySelector("main .p2[data-pass2]");
  if (!root) return;
  const P = Pass2Plan;
  const url = `/api/scene/${encodeURIComponent(root.dataset.pass2)}/pass2v2`;
  const sections = [...root.querySelectorAll("section.p2-text")];
  const rows = [...root.querySelectorAll(".p2-list .lrow")];
  const texts = sections.map(s => ({ id: s.dataset.id, place: s.dataset.place, proposes: s.dataset.proposes === "1",
    suggested: s.dataset.suggested || null, bcap: Number(s.dataset.bcap), fcap: Number(s.dataset.fcap) }));
  const ids = texts.map(t => t.id);
  const pressed = (s, d) => s.querySelector(`[data-decision=${d}] button[aria-pressed=true]`)?.dataset.v ?? null;
  const copy = o => JSON.parse(JSON.stringify(o));
  let cur = {
    texts: Object.fromEntries(sections.map(s => [s.dataset.id,
      { brief: s.querySelector("textarea.brief").value, full: s.querySelector("textarea.full").value }])),
    imp: Object.fromEntries(sections.map(s => [s.dataset.id, pressed(s, "importance")])),
    ver: Object.fromEntries(sections.map(s => [s.dataset.id, pressed(s, "verdict")])),
  };
  let saved = copy(cur), reviewed = root.dataset.reviewed === "1", at = 0, busy = false;
  const save = document.getElementById("save-review"), why = document.getElementById("save-why");
  const pill = document.querySelector(".phead .pstat .pill");
  const summary = document.querySelector(".phead .pstat span:not(.pill)");
  const dirty = document.getElementById("p2-dirty");

  function paintSeg(s, d, value, was) {
    for (const b of s.querySelectorAll(`[data-decision=${d}] button`)) {
      b.setAttribute("aria-pressed", String(b.dataset.v === value));
      b.toggleAttribute("data-saved", b.dataset.v === value && value === was); // a saved answer, never a proposal
    }
  }
  function update() {
    texts.forEach((t, k) => {
      const s = sections[k];
      paintSeg(s, "importance", cur.imp[t.id], saved.imp[t.id]);
      paintSeg(s, "verdict", cur.ver[t.id], saved.ver[t.id]);
      for (const [f, cap] of [["brief", t.bcap], ["full", t.fcap]]) {
        const c = P.counter(cur.texts[t.id][f].length, cap), el = s.querySelector(`.counter[data-for=${f}]`);
        el.textContent = c.text;
        el.classList.toggle("over", c.over);
      }
      const st = P.rowStatus(t, cur), mark = rows[k].querySelector(".st");
      mark.className = st === "judged" ? "st ok" : st === "over" ? "st pill bad" : "st";
      mark.textContent = st === "judged" ? "✓ judged" : st === "over" ? "too long" : "to check";
    });
    const rest = Object.keys(P.restAnswers(texts, cur)).length;
    for (const b of root.querySelectorAll(".p2-rest")) {
      b.hidden = rest === 0;
      b.querySelector(".n").textContent = String(rest);
    }
    const p = P.primaryState(texts, cur, saved, reviewed);
    save.disabled = p.disabled || busy;
    why.textContent = busy ? "Saving" : p.why;
    why.hidden = !why.textContent;
    const n = P.changes(texts, cur, saved).n;
    dirty.textContent = n ? `${n} ${n === 1 ? "change" : "changes"} not saved` : "";
    summary.textContent = P.progressLine(texts, cur.ver);
    pill.className = `pill ${reviewed ? "ok" : "todo"}`;
    pill.textContent = reviewed ? "texts reviewed" : "not reviewed";
  }
  function show(k) {
    if (!sections.length) return;
    const old = sections[at], focused = document.activeElement;
    const moving = old && focused && focused !== old && old.contains(focused);
    at = Math.max(0, Math.min(sections.length - 1, k));
    sections.forEach((s, j) => { s.hidden = j !== at; });
    rows.forEach((r, j) => r.setAttribute("aria-current", String(j === at)));
    const s = sections[at];
    s.querySelector(".p2-prev").hidden = at === 0;
    s.querySelector(".p2-next").hidden = at === sections.length - 1;
    if (moving && s !== old) refocus(focused, s);
  }
  // the focused control was in the text just hidden: focus the same kind of control in the text shown, else its heading
  function refocus(was, s) {
    const step = [".p2-next", ".p2-prev"].find(c => was.matches(c));
    const d = was.closest("[data-decision]")?.dataset.decision;
    let to = step ? [step, ".p2-next", ".p2-prev"].map(c => s.querySelector(c)).find(x => x && !x.hidden) : null;
    if (d) to = s.querySelector(`[data-decision=${d}] button[aria-pressed=true]`)
      || s.querySelector(`[data-decision=${d}] button`);
    if (!to) {
      to = s.querySelector(".p2-head h2");
      to.tabIndex = -1;
    }
    to.focus();
  }
  // a verdict moves on to the next text without one; clearing one (the pressed value again) stays
  function answer(k, kind, value) {
    const id = ids[k];
    cur[kind][id] = P.toggle(cur[kind][id], value);
    update();
    if (kind === "ver" && cur.ver[id]) show(P.nextOpen(ids, cur.ver, k));
  }
  function useRest() {
    const add = P.restAnswers(texts, cur), n = Object.keys(add).length;
    if (!n) return;
    Object.assign(cur.imp, add);
    update();
    toast(`Used the suggestion for ${n} ${n === 1 ? "text" : "texts"}.`, false, () => {
      for (const [id, v] of Object.entries(add)) if (cur.imp[id] === v) cur.imp[id] = null;
      update();
      toast("Undone.");
    });
  }
  async function saveReview() {
    if (busy || save.disabled) return;
    // what is sent is what becomes saved: an answer changed while the request is out stays unsaved
    const c = P.changes(texts, cur, saved), body = P.reviewBody(texts, cur, saved), sent = copy(cur);
    const hadFocus = document.activeElement === save;
    // a disabled button drops focus to <body>: put it on the shown text's heading instead
    const keepFocus = () => {
      if (!hadFocus || !save.disabled) return;
      const h = sections[at].querySelector(".p2-head h2");
      h.tabIndex = -1;
      h.focus();
    };
    busy = true;
    toastDismiss(); // an older Undo (the rest button's) must not stay live: U undoes the newest action
    update();
    let r;
    try {
      r = await post(url, body);
    } catch (err) {
      toast(String(err.message || err), true);
      return;
    } finally {
      busy = false;
      update();
      keepFocus();
    }
    const before = { saved, reviewed };
    saved = sent;
    reviewed = true;
    update();
    keepFocus();
    let undoing = false;
    toast(P.savedMessage(c), false, async () => {
      if (undoing) return;
      undoing = true;
      busy = true; // Save stays off while the reverts land
      update();
      try {
        for (const id of [...r.recorded].reverse()) await post(`/api/correction/${encodeURIComponent(id)}/revert`);
        ({ saved, reviewed } = before);
        busy = false;
        update();
        toast("Undone.");
      } catch (err) { // some reverts may have landed: the server's state is the truth
        toast(String(err.message || err), true);
        setTimeout(() => location.reload(), 1500);
      } finally {
        busy = false;
        update();
      }
    });
  }

  root.addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b || !root.contains(b)) return;
    const seg = b.closest("[data-decision]");
    if (seg) answer(sections.indexOf(b.closest("section.p2-text")), seg.dataset.decision === "verdict" ? "ver" : "imp", b.dataset.v);
    else if (b.matches(".lrow")) show(rows.indexOf(b));
    else if (b.matches(".p2-prev")) show(at - 1);
    else if (b.matches(".p2-next")) show(at + 1);
    else if (b.matches(".p2-rest")) useRest();
  });
  root.addEventListener("input", e => {
    const ta = e.target.closest("textarea");
    if (!ta) return;
    cur.texts[ta.closest("section.p2-text").dataset.id][ta.classList.contains("brief") ? "brief" : "full"] = ta.value;
    update();
  });
  save.addEventListener("click", saveReview);
  const typing = t => t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement
    || t instanceof HTMLSelectElement || (t instanceof HTMLElement && t.isContentEditable);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && typing(e.target)) { e.target.blur(); return; } // Esc leaves a field: the keys work again
    if (e.repeat) return;
    const a = P.keyAction(e.key, { typing: typing(e.target), mods: e.ctrlKey || e.altKey || e.metaKey,
                                   proposes: !!texts[at]?.proposes });
    if (!a) return;
    e.preventDefault();
    if (a === "next") show(at + 1);
    else if (a === "prev") show(at - 1);
    else if (a === "undo") document.querySelector("#toast.show .undo")?.click();
    else if (sections.length) {
      const [kind, v] = a.split(":");
      answer(at, kind === "verdict" ? "ver" : "imp", v);
    }
  });
  const first = ids.findIndex(id => !cur.ver[id]);
  show(first < 0 ? 0 : first);
  update();
})();
