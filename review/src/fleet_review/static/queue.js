// The review queue's card (ADR 0092): the toast a save left behind, the stage-change line, Skip for now, the leftover
// choices (ADR 0090), Run, and the neighbours' quotes. Loaded after review.js (post, toast); every string is set
// with textContent. QueuePlan is pure, so review/tools/js-check.mjs can test it.
"use strict";
(function (root) {
  const NAMES = { 1: "Disagree", 2: "Borders", 3: "Leftovers", 4: "Describe", 5: "Check" };
  const WORDS = { 1: ["disagreement", "disagreements"], 2: ["border", "borders"], 3: ["leftover", "leftovers"],
                  4: ["to describe", "to describe"], 5: ["to check", "to check"] };
  // The line for a stage that emptied since the last visit: "✓ Borders done · 2 leftovers appeared". prev and now map
  // a stage ("1".."5") to its open count; no prev (a first visit) or nothing emptied: "".
  function stageLine(prev, now) {
    if (!prev || !now) return "";
    const n = s => Number(now[s] || 0), p = s => Number(prev[s] || 0);
    const emptied = Object.keys(NAMES).filter(s => p(s) > 0 && n(s) === 0);
    if (!emptied.length) return "";
    const first = Math.min(...emptied.map(Number));
    const parts = emptied.map(s => `✓ ${NAMES[s]} done`);
    for (const s of Object.keys(NAMES))
      if (Number(s) > first && n(s) > p(s)) {
        const k = n(s) - p(s);
        parts.push(`${k} ${WORDS[s][k === 1 ? 0 : 1]} appeared`);
      }
    return parts.join(" · ");
  }
  root.QueuePlan = { stageLine };
})(globalThis);

if (typeof document !== "undefined") (() => {
  const TOAST = "fleet-toast";
  const card = document.querySelector("article.qcard");
  const stages = document.querySelector("p.stages");
  const moment = document.getElementById("moment");
  const reload = () => location.reload();
  const keep = note => sessionStorage.setItem(TOAST, JSON.stringify(note));

  // 2. the stage-change line: compare this chapter's open counts with the last visit's
  let line = "";
  if (stages) {
    const slot = "fleet-stages:" + stages.dataset.chapter;
    let prev = null;
    try { prev = JSON.parse(sessionStorage.getItem(slot)); } catch { prev = null; }
    const now = JSON.parse(stages.dataset.open);
    line = QueuePlan.stageLine(prev, now);
    sessionStorage.setItem(slot, JSON.stringify(now));
  }

  // 1. the toast a save or a choice left before the reload, with Undo where it can be undone
  let note = null;
  try { note = JSON.parse(sessionStorage.getItem(TOAST)); } catch { note = null; }
  sessionStorage.removeItem(TOAST);
  if (note && typeof note.said === "string") {
    let undo = null;
    if (note.kind === "skip" && Array.isArray(note.key))
      undo = () => post("/api/queue/skip", { key: note.key, on: false }).then(reload).catch(e => toast(e.message, true));
    else if (Array.isArray(note.recorded) && note.recorded.length)
      undo = async () => {
        try {
          for (const id of [...note.recorded].reverse()) await post(`/api/correction/${encodeURIComponent(id)}/revert`);
          reload();
        } catch (e) { toast(e.message, true); }
      };
    toast(line ? `${note.said} ${line}` : note.said, false, undo);
  } else if (line && moment) {
    const ok = document.createElement("span");
    ok.className = "ok";
    ok.textContent = line.slice(0, 1);
    moment.append(ok, document.createTextNode(line.slice(1)));
  }

  // 3. focus: the card's primary, else the leftover's player (a choice is never pre-selected)
  (card?.querySelector(".btn.p") || card?.querySelector(".decision video"))?.focus();

  // 4. Skip for now (`s`): to the end of its stage, with Undo; `u` presses the toast's Undo (the all-clear page too)
  const skip = () => {
    const key = JSON.parse(card.dataset.key), title = card.querySelector("h2").textContent;
    return post("/api/queue/skip", { key, on: true })
      .then(() => { keep({ said: `Skipped ${title} for now.`, kind: "skip", key }); reload(); })
      .catch(e => toast(e.message, true));
  };
  const typing = t => t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement
    || t instanceof HTMLSelectElement || (t instanceof HTMLElement && t.isContentEditable);
  document.addEventListener("keydown", e => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.repeat || typing(e.target)) return;
    if (e.key === "s" && card) { e.preventDefault(); skip(); }
    else if (e.key === "u") {
      const u = document.querySelector("#toast.show .undo");
      if (u) { e.preventDefault(); u.click(); }
    }
  });
  if (!card) return;
  card.querySelector("[data-skip]")?.addEventListener("click", skip);

  // 5. the leftover's choices: stay on the queue; a 409 means the stretch changed under us
  const block = card.querySelector(".decision");
  if (block) {
    const url = `/api/leftover/${encodeURIComponent(block.dataset.chapter)}/${encodeURIComponent(block.dataset.address)}`;
    for (const b of card.querySelectorAll("[data-choice]"))
      b.addEventListener("click", async () => {
        const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json" },
                                     body: JSON.stringify({ action: b.dataset.choice }) }).catch(() => null);
        if (r && r.ok) {
          const body = await r.json();
          keep({ said: body.said, recorded: body.recorded });
          reload();
        } else if (r && r.status === 409) {
          toast("This stretch changed", true);
          setTimeout(reload, 1500);
        } else {
          let detail = r ? `${r.status}` : "the app did not answer";
          if (r) try { detail = (await r.json()).detail ?? detail; } catch { /* not JSON */ }
          toast(typeof detail === "string" ? detail : JSON.stringify(detail), true);
        }
      });
    // 7. the neighbours' quotes, one line per request (the page carries no script text)
    for (const q of block.querySelectorAll("q[data-event]"))
      fetch(`/api/chapter/${encodeURIComponent(block.dataset.chapter)}/line/${encodeURIComponent(q.dataset.event)}/${encodeURIComponent(q.dataset.order)}`)
        .then(r => (r.ok ? r.json() : null))
        .then(d => { if (d && typeof d.script === "string" && d.script) { q.textContent = d.script; q.hidden = false; } })
        .catch(() => {});
  }

  // 6. Run: starts the job and stays on the queue; a started run cannot be undone
  for (const b of card.querySelectorAll("[data-run]"))
    b.addEventListener("click", () => post(`/api/run/${encodeURIComponent(b.dataset.run)}`, { type: b.dataset.type })
      .then(() => { keep({ said: `Started ${b.dataset.label} on ${b.dataset.run}.` }); reload(); })
      .catch(e => toast(e.message, true)));
})();
