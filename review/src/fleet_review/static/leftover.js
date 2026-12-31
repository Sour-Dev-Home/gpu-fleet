// The leftover page (ADR 0090): its four choices and the neighbours' quotes. review.js's borders() runs the stage and
// keeps the sliders inside the leftover (data-mode=leftover); this file is loaded after it (post, toast). A choice is
// confirmed on the queue: the toast with Undo is left in sessionStorage for queue.js. Text is set with textContent.
"use strict";
(() => {
  const sec = document.getElementById("borders");
  if (!sec || sec.dataset.mode !== "leftover") return;
  const TOAST = "fleet-toast";
  const url = `/api/leftover/${encodeURIComponent(sec.dataset.chapter)}/${encodeURIComponent(sec.dataset.address)}`;
  const start = document.getElementById("start"), end = document.getElementById("end");
  const choices = [...document.querySelectorAll("[data-choice]")];
  const make = choices.find(b => b.dataset.choice === "scene");
  const bad = () => +start.value >= +end.value;
  let busy = false; // one request at a time: a second click must not meet the first one's 409

  // Make it a scene needs the start before the end; #dirty (review.js) says so while it is disabled (rule 3)
  const acts = choices[0]?.closest(".acts");
  const settle = () => {
    for (const b of choices) b.disabled = busy || ((b === make || "primary" in b.dataset) && bad());
    // in flight the choices are disabled with no reason line: aria-busy says why (fix wave 2)
    if (busy) acts?.setAttribute("aria-busy", "true"); else acts?.removeAttribute("aria-busy");
    if (make && !busy && bad()) make.setAttribute("aria-describedby", "dirty");
    else make?.removeAttribute("aria-describedby");
  };
  sec.addEventListener("trim", () => { if (!busy) settle(); }); // review.js, after every slider change

  for (const b of choices)
    b.addEventListener("click", async () => {
      if (busy) return;
      busy = true;
      settle();
      const body = { action: b.dataset.choice };
      if (body.action === "scene") Object.assign(body, { start: +start.value, end: +end.value });
      // a missed scene (ADR 0153): the page's primary sends the sliders, another one its own place
      if (body.action === "found")
        Object.assign(body, { event: b.dataset.event, start: +(b.dataset.start ?? start.value),
                              end: +(b.dataset.end ?? end.value) });
      const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json" },
                                   body: JSON.stringify(body) }).catch(() => null);
      if (r && r.ok) {
        try {
          const got = await r.json();
          sessionStorage.setItem(TOAST, JSON.stringify({ said: got.said, recorded: got.recorded }));
        } catch { /* recorded, but the answer was unreadable: the queue shows no toast */ }
        location.href = "/";
        return;
      }
      if (r && r.status === 409) {
        toast("This stretch changed", true);
        setTimeout(() => location.reload(), 1500);
        return;
      }
      let detail = r ? `${r.status}` : "the app did not answer";
      if (r) try { detail = (await r.json()).detail ?? detail; } catch { /* not JSON */ }
      toast(typeof detail === "string" ? detail : JSON.stringify(detail), true);
      busy = false;
      settle();
    });
  settle();

  // the neighbours' quotes, one line per request (the page carries no script text)
  for (const q of document.querySelectorAll(".decision q[data-event]"))
    fetch(`/api/chapter/${encodeURIComponent(sec.dataset.chapter)}/line/${encodeURIComponent(q.dataset.event)}/${encodeURIComponent(q.dataset.order)}`)
      .then(r => (r.ok ? r.json() : null))
      .then(d => { if (d && typeof d.script === "string" && d.script) { q.textContent = d.script; q.hidden = false; } })
      .catch(() => {});

  document.getElementById("video")?.focus();
})();
