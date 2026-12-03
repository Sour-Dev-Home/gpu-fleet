// fleet-review's browser side: sliders over the preview, frame steps, and calls to the JSON API.
// Writes are same-origin POSTs; the HttpOnly cookie carries the token (security.py).
"use strict";
const FRAME = 1 / 30;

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
  let active = "start";
  for (const [name, el] of Object.entries(sliders)) {
    Object.assign(el, {min: from, max: to, step: 0.001, value: sec.dataset[name]});
    el.addEventListener("input", () => {
      if (document.getElementById("snap").checked) {
        const near = ticks.map(t => t.t).concat([+sec.dataset[name]])
          .reduce((a, b) => Math.abs(b - el.value) < Math.abs(a - el.value) ? b : a);
        if (Math.abs(near - el.value) < (to - from) / 200) el.value = near;
      }
      active = name; show(); video.currentTime = el.value - from;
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
    for (const n of ["start", "end"])
      document.getElementById(n + "-label").textContent = (+sliders[n].value).toFixed(3) + " s";
  }
  document.querySelectorAll("[data-play]").forEach(b => b.addEventListener("click", () => {
    const at = +sliders[b.dataset.play].value - from;
    video.currentTime = Math.max(0, at - 3); video.play();
    setTimeout(() => video.pause(), 6000);
  }));
  document.addEventListener("keydown", e => {
    if (e.target.tagName === "TEXTAREA" || (e.key !== "," && e.key !== ".")) return;
    const el = sliders[active];
    el.value = (+el.value + (e.key === "." ? FRAME : -FRAME)).toFixed(3);
    show(); video.pause(); video.currentTime = el.value - from;
  });
  const status = document.getElementById("status");
  const send = action => post(`/api/scene/${sec.dataset.scene}/borders`,
                              {action, start: +sliders.start.value, end: +sliders.end.value})
    .then(r => { status.textContent = "saved"; if (r.next) location.href = r.next; })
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
