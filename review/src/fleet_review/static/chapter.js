// fleet-review's chapter view (ADR 0051). This slice loads the chapter, shows its notes and the axis range; the
// rows are drawn in the next step.
"use strict";
const clock = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;

async function chapterView() {
  const sec = document.getElementById("chapter");
  if (!sec) return;
  const r = await fetch(`/api/chapter/${encodeURIComponent(sec.dataset.chapter)}`);
  if (!r.ok) { toast(`could not load the chapter: ${r.status}`, true); return; }
  const data = await r.json();
  const full = [0, Math.max(data.duration, 1)];
  let view = full.slice();
  const notes = document.getElementById("notes");
  for (const n of data.notes) {
    const p = document.createElement("p");
    p.className = "note"; p.textContent = n;
    notes.appendChild(p);
  }
  const whole = document.getElementById("whole");
  function draw() {
    document.getElementById("axis-range").textContent = `${clock(view[0])} – ${clock(view[1])}`;
    whole.disabled = view[0] === full[0] && view[1] === full[1];
  }
  whole.addEventListener("click", () => { view = full.slice(); draw(); });
  draw();
}

chapterView();
