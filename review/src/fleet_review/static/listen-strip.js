// The overlap strip (ADR 0054): voice spans from lines.json, the mod's speech spans (estimated from the speech rate
// before a first play, measured after it), cut or over-a-voice speech in the warning colour, and for movies the gaps,
// with a brief that overruns its gap marked. Drawn as SVG in clip seconds; every string goes in with textContent.
"use strict";

function listenStrip(room) {
  const P = window.ListenPlan, J = window.Pass2Join, data = room.data;
  const NS = "http://www.w3.org/2000/svg";
  const host = document.getElementById("strip"), mode = document.getElementById("strip-mode");
  const dur = Math.max(0.001, P.clipOf(data, data.end)), X = 100; // 100 view units a second
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "overlap-svg");
  svg.setAttribute("viewBox", `0 0 ${dur * X} 40`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Overlap strip: voice spans, the mod's speech and, for a movie, the gaps, in clip seconds");
  const layer = document.createElementNS(NS, "g"), head = document.createElementNS(NS, "line");
  head.setAttribute("class", "head");
  head.setAttribute("y1", "0");
  head.setAttribute("y2", "40");
  svg.append(layer, head);
  host.replaceChildren(svg);

  function rect(cls, from, to, y, h, title, attrs = {}) {
    const r = document.createElementNS(NS, "rect");
    r.setAttribute("class", cls);
    r.setAttribute("x", (Math.max(0, from) * X).toFixed(1));
    r.setAttribute("width", (Math.max(0.02, Math.min(dur, to) - Math.max(0, from)) * X).toFixed(1));
    r.setAttribute("y", y);
    r.setAttribute("height", h);
    for (const [k, v] of Object.entries(attrs)) r.setAttribute(k, v);
    const t = document.createElementNS(NS, "title");
    t.textContent = title;
    r.appendChild(t);
    layer.appendChild(r);
  }

  function draw() {
    layer.replaceChildren();
    const entries = room.entries(), cps = room.cps();
    for (const v of P.voiceSpans(data)) rect("voice", v.from, v.to, 2, 10, `voice, line ${v.key}`);
    const measured = room.passDone() && room.spans().length > 0;
    const spans = measured ? P.warn(room.spans(), P.voiceSpans(data)) : P.simulate(data, entries, room.sw, cps);
    for (const s of spans) {
      const why = s.cut ? ", cut off" : s.overVoice ? ", over a voice" : "";
      rect(s.warn ? "speech warn" : "speech", s.from, s.to, 15, 10, `${s.source}${why}: ${s.text || "cue"}`);
    }
    if (data.kind === "movie") {
      const margin = data.config.gap_margin, zero = P.clipOf(data, data.start); // at counts from the scene's start
      for (const e of entries.lines) {
        if (e.at === undefined) continue;
        const key = e.id || J.keyOf(e), over = !!e.brief && J.overflows(e.brief, e.gap, cps, margin), at = zero + e.at;
        rect("gap", at, at + e.gap, 28, 10, `gap after line ${key}: ${e.gap.toFixed(2)} s`,
             over ? { "data-key": key, "data-overrun": "1" } : { "data-key": key });
        if (over) rect("overrun", at + Math.max(0, e.gap - margin), at + J.chars(e.brief) / cps, 28, 10,
                       `the brief needs ${(J.chars(e.brief) / cps).toFixed(1)} s`, { "data-key": key });
      }
    }
    const plan = document.getElementById("speech-plan");
    plan.replaceChildren(...P.spokenRows(data, entries, room.sw, spans).map(r => {
      const li = document.createElement("li"), pill = document.createElement("span");
      pill.className = `pill ${r.pill.kind}`;
      pill.textContent = r.pill.text;
      li.dataset.pill = r.pill.text;
      li.append(`${r.at.toFixed(2)} s · ${r.type} · ${r.text} `, pill);
      return li;
    }));
    mode.textContent = measured ? "measured on the last play" : `estimated at ${cps.toFixed(1)} characters a second`;
  }
  room.on("change", draw);
  room.on("pass", draw);
  room.on("tick", t => {
    const x = (Math.min(dur, Math.max(0, t)) * X).toFixed(1);
    head.setAttribute("x1", x);
    head.setAttribute("x2", x);
  });
  draw();
}

if (window.ListenRoom) listenStrip(window.ListenRoom);
else document.addEventListener("listen-ready", () => listenStrip(window.ListenRoom), { once: true });
