// fleet-review's browser side: sliders over the preview, frame steps, and calls to the JSON API.
// Writes are same-origin POSTs; the HttpOnly cookie carries the token (security.py).
"use strict";
const FPS = 60; // the Metaphor longplay and its previews are 60 fps (ffprobe, 2026-12-03)
const FRAME = 1 / FPS;
const frameOf = sec => Math.round(sec * FPS); // a source frame number from source seconds

async function post(url, body) {
  const r = await fetch(url, {method: "POST", headers: {"content-type": "application/json"},
                              body: JSON.stringify(body || {})});
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}

function borders() {
  const sec = document.getElementById("borders");
  if (!sec) return;
  const from = +sec.dataset.from, to = +sec.dataset.to, ticks = JSON.parse(sec.dataset.ticks);
  const video = document.getElementById("video");
  const sliders = {start: document.getElementById("start"), end: document.getElementById("end")};
  for (const [name, el] of Object.entries(sliders)) {
    Object.assign(el, {min: from, max: to, step: 0.001, value: sec.dataset[name]});
    el.addEventListener("input", () => {
      if (document.getElementById("snap").checked) {
        const near = ticks.map(t => t.t).concat([+sec.dataset[name]])
          .reduce((a, b) => Math.abs(b - el.value) < Math.abs(a - el.value) ? b : a);
        if (Math.abs(near - el.value) < (to - from) / 200) el.value = near;
      }
      show(); video.currentTime = el.value - from;
    });
  }
  const box = document.getElementById("ticks");
  for (const t of ticks) {
    const d = document.createElement("div");
    d.className = "tick" + (t.kind === "cut" ? "" : " evt");
    d.title = t.kind + " " + t.t.toFixed(3) + " s";
    d.style.left = (100 * (t.t - from) / (to - from)) + "%";
    box.appendChild(d);
  }
  function show() {
    for (const n of ["start", "end"]) {
      const t = +sliders[n].value;
      document.getElementById(n + "-label").textContent = `frame ${frameOf(t)} (${t.toFixed(3)} s)`;
    }
  }
  const playhead = document.getElementById("playhead");
  const showPlayhead = () => {
    const t = from + video.currentTime;
    playhead.textContent = `frame ${frameOf(t)} · ${t.toFixed(3)} s`;
  };
  for (const ev of ["timeupdate", "seeked", "loadedmetadata"]) video.addEventListener(ev, showPlayhead);
  // Play from the saved start / up to the saved end (3 s), then park on the border frame.
  // The saved border, not an unsaved drag (maintainer's choice, 2026-12-03).
  let parkTimer;
  document.querySelectorAll("[data-play]").forEach(b => b.addEventListener("click", () => {
    const name = b.dataset.play, at = +sec.dataset[name] - from;
    clearTimeout(parkTimer);
    video.currentTime = name === "start" ? at : Math.max(0, at - 3);
    video.play();
    parkTimer = setTimeout(() => { video.pause(); video.currentTime = at; }, 3000);
  }));
  // A border takes the video's current time (in source seconds), clamped to the window.
  const setHere = name => {
    const t = Math.min(to, Math.max(from, from + video.currentTime));
    sliders[name].value = t.toFixed(3);
    show();
  };
  document.querySelectorAll("[data-set]").forEach(b =>
    b.addEventListener("click", () => setHere(b.dataset.set)));
  // `,`/`.` step the video one frame from where it is, like an editor; the "Set ... here" buttons put a border there.
  // Capture phase: runs before a focused <video> or range slider can consume the key.
  window.addEventListener("keydown", e => {
    if (e.target.tagName === "TEXTAREA" || e.target.tagName === "INPUT" && e.target.type === "text") return;
    if (e.key === "," || e.key === ".") {
      e.preventDefault();
      video.pause();
      const t = video.currentTime + (e.key === "." ? FRAME : -FRAME);
      video.currentTime = Math.min(to - from, Math.max(0, t));
    }
  }, true);
  const status = document.getElementById("status");
  const send = action => post(`/api/scene/${sec.dataset.scene}/borders`,
                              {action, start: +sliders.start.value, end: +sliders.end.value})
    .then(r => {
      sec.dataset.start = sliders.start.value; sec.dataset.end = sliders.end.value; // now saved
      status.textContent = "saved"; if (r.next) location.href = r.next;
    })
    .catch(e => { status.textContent = e.message; });
  document.getElementById("confirm").addEventListener("click", () => send("confirm"));
  document.getElementById("save").addEventListener("click", () => send("save"));
  show();
}

function card() {
  const sec = document.getElementById("card");
  if (!sec || !document.getElementById("setting")) return;
  const status = document.getElementById("card-status");
  const value = () => ({
    time_of_day: document.getElementById("time_of_day").value,
    setting: document.getElementById("setting").value,
    lighting: document.getElementById("lighting").value,
    recurring_people: [...document.querySelectorAll(".person")]
      .map(t => ({appearance: t.value})).filter(p => p.appearance.trim()),
    recurring_objects: document.getElementById("objects").value.split("\n").filter(s => s.trim()),
  });
  const send = action => post(`/api/scene/${sec.dataset.scene}/card`, {action, card: value()})
    .then(r => { status.textContent = "saved"; if (r.next) location.href = r.next; })
    .catch(e => { status.textContent = e.message; });
  document.getElementById("add-person").addEventListener("click", () => {
    const row = document.createElement("div");
    row.className = "row";
    row.innerHTML = "<b>new</b><textarea class=person rows=2></textarea>";
    document.getElementById("people").appendChild(row);
  });
  document.getElementById("card-accept").addEventListener("click", () => send("accept"));
  document.getElementById("card-save").addEventListener("click", () => send("save"));
}

function history() {
  document.querySelectorAll("[data-revert]").forEach(b => b.addEventListener("click", () =>
    post(`/api/correction/${b.dataset.revert}/revert`).then(() => location.reload())
      .catch(e => alert(e.message))));
}

borders(); card(); history();
