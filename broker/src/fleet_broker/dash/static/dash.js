// fleet-dash's one renderer (ADR 0057): plain JavaScript building SVG; no libraries, no build step, no network
// except the live page's own /data. The live page polls /data every 5 s; a snapshot reads its inlined data and
// adds a replay. Every string from the data is set with textContent or setAttribute, never parsed as HTML.
"use strict";
(() => {
  const SVG = "http://www.w3.org/2000/svg";
  const MODE = document.body.dataset.mode;
  const POLL_MS = 5000;
  const REPLAY_MS = 15000;
  const ANNOUNCE_MS = 60000;
  const STEP_MS = 100; // the replay redraws at most 10 times a second, so 2000 bars stay smooth
  const PALETTE = 6; // --scene-0 .. --scene-5 in dash.css
  const W = 960, LEFT = 150, PLOT_R = 830, TOP = 8, AXIS = 36, LANE_H = 34, BAR_H = 20, RACE_H = 280;
  const LADDER = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200];
  const STATE_WORDS = { done: "done", running: "running", stalled: "stalled (lease expired)", dead: "failed" };
  const ERRORS = {
    token_refused: "The viewer token was refused (likely a stale vault copy; see the runbook, \"Watching a batch on a page\").",
    no_batch: "No such batch (or not cleared for it).",
    unreachable: "The broker did not answer; showing the last data.",
    bad_answer: "The broker's answer was not understood; showing the last data.",
  };

  const $ = id => document.getElementById(id);
  function el(tag, text) {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = String(text);
    return e;
  }
  function svg(tag, attrs = {}, text) {
    const e = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
    if (text !== undefined) e.textContent = String(text);
    return e;
  }
  const pad = n => String(n).padStart(2, "0");
  function clock(s, hours = false) {
    s = Math.max(0, Math.floor(s));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
    return hours || h ? `${h}:${pad(m)}:${pad(x)}` : `${m}:${pad(x)}`;
  }
  function ticks(span) {
    const step = LADDER.find(s => Math.floor(span / s) + 1 <= 8) ?? 86400 * Math.ceil(span / (7 * 86400));
    const out = [];
    for (let t = 0; t <= span; t += step) out.push(t);
    return out;
  }
  const short = (s, n = 22) => (s.length <= n ? s : s.slice(0, n - 1) + "…");

  // The bars as they stood at time `at`: a job not yet leased is absent; one that finished later is running.
  function bars(view, at) {
    const out = [];
    for (const j of view.jobs) {
      if (j.worker == null || j.leased_at == null || j.leased_at > at) continue;
      let kind = j.state;
      let end = kind === "done" ? j.done_at : kind === "stalled" || kind === "dead" ? j.stopped_at : at;
      if (end == null) end = j.leased_at;
      if (end > at) { kind = "running"; end = at; }
      out.push({ j, kind, start: j.leased_at, end: Math.max(end, j.leased_at) });
    }
    return out;
  }

  // One time frame for both charts, fixed per view, so a replay grows into it instead of rescaling.
  function frameOf(view) {
    const all = bars(view, view.now);
    const t0 = all.length ? Math.min(...all.map(b => b.start)) : view.now;
    const end = all.length ? Math.max(...all.map(b => b.end)) : view.now;
    return { t0, end, span: Math.max(end - t0, 1), empty: all.length === 0 };
  }
  const xOf = fr => t => LEFT + ((t - fr.t0) / fr.span) * (PLOT_R - LEFT);

  function axis(root, fr, yBase) {
    const x = xOf(fr), long = fr.span >= 3600;
    for (const t of ticks(fr.span)) {
      const tx = x(fr.t0 + t);
      root.append(svg("line", { class: "grid", x1: tx, x2: tx, y1: TOP, y2: yBase }));
      root.append(svg("text", { class: "tick", x: tx, y: yBase + 16, "text-anchor": "middle" }, clock(t, long)));
    }
    root.append(svg("text", { class: "tick", x: PLOT_R, y: yBase + 32, "text-anchor": "end" },
      `time since the first lease (${long ? "h:mm:ss" : "m:ss"})`));
  }

  function describe(b) {
    const j = b.j, parts = [`${j.worker}: scene ${j.scene ?? "?"}`];
    if (j.shot != null) parts.push(`shot ${j.shot}`);
    parts.push(STATE_WORDS[b.kind] ?? b.kind, `${clock(b.end - b.start)}${b.kind === "running" ? " so far" : ""}`);
    if (j.attempts != null) parts.push(`attempt ${j.attempts}`);
    return parts.join(", ");
  }

  function tip(g) {
    const t = $("tip");
    if (!g) { t.hidden = true; return; }
    t.textContent = g.getAttribute("aria-label");
    const box = g.getBoundingClientRect(), host = t.parentElement.getBoundingClientRect();
    t.style.left = `${Math.max(0, Math.min(box.left - host.left, host.width - 280))}px`;
    t.style.top = `${box.bottom - host.top + 6}px`;
    t.hidden = false;
  }

  // Keyboard: one tab stop for the lanes (roving tabindex); arrows move along a lane or to the nearest bar
  // in the next lane that has one; Home and End jump to the first and last bar.
  function rove(e, list, gs, lanes) {
    const cur = e.target.closest && e.target.closest("g.bar");
    if (!cur) return;
    const i = Number(cur.dataset.i), lane = Number(cur.dataset.lane);
    let next = null;
    if (e.key === "ArrowRight" && i + 1 < gs.length && gs[i + 1].dataset.lane === cur.dataset.lane) next = i + 1;
    else if (e.key === "ArrowLeft" && i > 0 && gs[i - 1].dataset.lane === cur.dataset.lane) next = i - 1;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = gs.length - 1;
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const dir = e.key === "ArrowDown" ? 1 : -1;
      for (let l = lane + dir; l >= 0 && l < lanes && next == null; l += dir) {
        gs.forEach((g, k) => {
          if (Number(g.dataset.lane) !== l) return;
          if (next == null || Math.abs(list[k].start - list[i].start) < Math.abs(list[next].start - list[i].start)) next = k;
        });
      }
    }
    if (next == null) return;
    e.preventDefault();
    cur.setAttribute("tabindex", "-1");
    gs[next].setAttribute("tabindex", "0");
    gs[next].focus();
  }

  function drawLanes(view, fr, at, scenes) {
    const x = xOf(fr);
    const names = view.workers.map(w => w.name);
    const lane = new Map(names.map((n, i) => [n, i]));
    const yBase = TOP + Math.max(names.length, 1) * LANE_H;
    const root = svg("svg", { viewBox: `0 0 ${W} ${yBase + AXIS}`, role: "group",
      "aria-label": "Worker lanes: one row per worker, one bar per shot from lease to finish. Arrow keys move between bars." });
    if (fr.empty) {
      root.append(svg("text", { class: "empty", x: LEFT, y: TOP + LANE_H / 2 + 5 }, "No shot has started yet."));
      $("lanes").replaceChildren(root);
      return [];
    }
    names.forEach((n, i) => {
      const y = TOP + i * LANE_H;
      root.append(svg("rect", { class: "lane-bg", x: LEFT, y, width: PLOT_R - LEFT, height: LANE_H }));
      const label = svg("text", { class: "lane-name", x: LEFT - 10, y: y + LANE_H / 2 + 4, "text-anchor": "end" }, short(n));
      label.append(svg("title", {}, n));
      root.append(label);
    });
    axis(root, fr, yBase);
    const list = bars(view, at).filter(b => lane.has(b.j.worker))
      .sort((a, b) => lane.get(a.j.worker) - lane.get(b.j.worker) || a.start - b.start);
    list.forEach((b, i) => {
      const y = TOP + lane.get(b.j.worker) * LANE_H + (LANE_H - BAR_H) / 2;
      const x0 = x(b.start), w = Math.max(x(b.end) - x0, 3);
      const retried = b.j.attempts != null && b.j.attempts > 1;
      const g = svg("g", { class: `bar ${b.kind}${retried ? " retried" : ""}`, tabindex: -1, role: "img",
        "data-i": i, "data-lane": lane.get(b.j.worker), "data-key": `${b.j.worker}|${b.j.scene}|${b.j.shot}|${b.start}`,
        "aria-label": describe(b) });
      g.append(svg("rect", { class: `fill s${scenes.get(b.j.scene) ?? 0}`, x: x0, y, width: w, height: BAR_H, rx: 2 }));
      if (retried) g.append(svg("rect", { x: x0, y, width: w, height: BAR_H, rx: 2, fill: "url(#p-retry)" }));
      if (b.kind === "dead") g.append(svg("rect", { x: x0, y, width: w, height: BAR_H, rx: 2, fill: "url(#p-failed)" }));
      if (b.kind === "running") g.append(svg("path", { class: "open-end", d: `M${x0 + w} ${y} l6 ${BAR_H / 2} l-6 ${BAR_H / 2} z` }));
      root.append(g);
    });
    const gs = [...root.querySelectorAll("g.bar")];
    if (gs.length) gs[0].setAttribute("tabindex", "0");
    root.addEventListener("keydown", e => rove(e, list, gs, names.length));
    root.addEventListener("focusin", e => tip(e.target.closest("g.bar")));
    root.addEventListener("focusout", () => tip(null));
    root.addEventListener("mouseover", e => tip(e.target.closest("g.bar")));
    root.addEventListener("mouseleave", () => tip(null));
    $("lanes").replaceChildren(root);
    return gs;
  }

  function drawRace(view, fr, at) {
    const x = xOf(fr);
    const names = view.workers.map(w => w.name);
    const root = svg("svg", { viewBox: `0 0 ${W} ${RACE_H}`, role: "img",
      "aria-label": "Race chart: finished shots per worker over time. The table below has the numbers." });
    if (fr.empty) {
      root.append(svg("text", { class: "empty", x: LEFT, y: TOP + 20 }, "No shot has started yet."));
      $("race").replaceChildren(root);
      return;
    }
    const doneAt = new Map(names.map(n => [n, []]));
    for (const j of view.jobs) {
      if (j.state === "done" && j.done_at != null && doneAt.has(j.worker)) doneAt.get(j.worker).push(j.done_at);
    }
    for (const a of doneAt.values()) a.sort((p, q) => p - q);
    const most = Math.max(1, ...[...doneAt.values()].map(a => a.length));
    const yBase = RACE_H - AXIS, plotH = yBase - TOP;
    const y = n => yBase - (n / most) * plotH;
    axis(root, fr, yBase);
    const step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find(s => most / s <= 5) ?? 1000;
    for (let n = 0; n <= most; n += step) {
      root.append(svg("line", { class: "grid", x1: LEFT, x2: PLOT_R, y1: y(n), y2: y(n) }));
      root.append(svg("text", { class: "ytick", x: LEFT - 8, y: y(n) + 4, "text-anchor": "end" }, n));
    }
    const until = Math.min(at, fr.end), ends = [];
    names.forEach((n, i) => {
      const times = doneAt.get(n).filter(t => t <= at);
      let d = `M${x(fr.t0)} ${y(0)}`;
      times.forEach((t, k) => { d += ` H${x(t)} V${y(k + 1)}`; });
      d += ` H${x(until)}`;
      root.append(svg("path", { class: `race c${i % PALETTE}`, d }));
      ends.push({ name: n, count: times.length, y: y(times.length) });
    });
    ends.sort((a, b) => a.y - b.y);
    let prev = -Infinity;
    for (const e of ends) { // labelled at the line's end, pushed apart so none overlap
      const ly = Math.max(e.y + 4, prev + 14);
      prev = ly;
      root.append(svg("text", { class: "race-label", x: x(until) + 8, y: ly }, `${short(e.name, 16)} ${e.count}`));
    }
    $("race").replaceChildren(root);
  }

  function tiles(items) {
    $("headline").replaceChildren(...items.map(([id, label, value]) => {
      const box = el("div");
      box.className = "tile";
      const dd = el("dd", value);
      dd.id = `h-${id}`;
      box.append(el("dt", label), dd);
      return box;
    }));
  }

  function headline(view, fr, at) {
    const h = view.headline;
    if (view.live) {
      tiles([["done", "Shots done", `${h.done} of ${h.total}`],
             ["elapsed", "Elapsed", h.elapsed_seconds == null ? "not started" : clock(h.elapsed_seconds)],
             ["rate", "Shots per minute (last 10 min)", h.per_minute == null ? "–" : h.per_minute.toFixed(2)],
             ["left", "Time left", h.eta_seconds == null ? "unknown" : clock(h.eta_seconds)]]);
    } else if (at >= fr.end) {
      tiles([["done", "Shots done", `${h.done} of ${h.total}`],
             ["duration", "Duration", h.duration_seconds == null ? "–" : clock(h.duration_seconds)],
             ["rate", "Shots per minute", h.per_minute == null ? "–" : h.per_minute.toFixed(2)]]);
    } else { // the replay's running counters
      const done = view.jobs.filter(j => j.state === "done" && j.done_at != null && j.done_at <= at).length;
      const secs = Math.max(0, at - fr.t0);
      tiles([["done", "Shots done", `${done} of ${h.total}`],
             ["duration", "Elapsed", clock(secs)],
             ["rate", "Shots per minute", secs > 0 ? (done / (secs / 60)).toFixed(2) : "–"]]);
    }
  }

  function rowsInto(id, rows) {
    $(id).replaceChildren(...rows.map(cells => {
      const tr = el("tr");
      tr.append(...cells.map(c => el("td", c ?? "–")));
      return tr;
    }));
  }

  function tables(view, fr) {
    const order = new Map(view.workers.map((w, i) => [w.name, i]));
    const all = bars(view, view.now).sort((a, b) => (order.get(a.j.worker) ?? 0) - (order.get(b.j.worker) ?? 0) || a.start - b.start);
    rowsInto("lanes-table", all.map(b => [b.j.worker, b.j.scene, b.j.shot, STATE_WORDS[b.kind] ?? b.kind,
      clock(b.start - fr.t0), clock(b.end - b.start), b.j.attempts]));
    rowsInto("race-table", view.workers.map(w => {
      const mine = view.jobs.filter(j => j.worker === w.name && j.state === "done" && j.done_at != null);
      const last = mine.length ? Math.max(...mine.map(j => j.done_at)) : null;
      return [w.name, w.done, last == null ? null : clock(last - fr.t0)];
    }));
    rowsInto("workers", view.workers.map(w => [w.name, w.done,
      w.median_seconds == null ? null : clock(w.median_seconds), w.failures]));
  }

  function sceneKey(scenes) {
    $("scene-key").replaceChildren(...[...scenes].map(([name, i]) => {
      const li = el("li");
      const s = svg("svg", { viewBox: "0 0 28 14", "aria-hidden": "true" });
      s.append(svg("rect", { class: `fill s${i}`, width: 28, height: 14, rx: 2 }));
      li.append(s, document.createTextNode(name));
      return li;
    }));
  }

  let view = null, fr = null, scenes = new Map();

  function setView(v) {
    view = v;
    fr = frameOf(v);
    const names = [...new Set(v.jobs.map(j => j.scene).filter(s => s != null))].sort();
    scenes = new Map(names.map((s, i) => [s, i % PALETTE]));
    $("title").textContent = v.title;
    document.title = v.title;
    const cap = $("caption");
    cap.hidden = !v.caption;
    cap.textContent = v.caption ?? "";
    sceneKey(scenes);
    tables(v, fr);
    const foot = ["Times are counted from the first lease."];
    if (v.truncated) foot.push("Only the first 2000 jobs are shown (the broker's limit).");
    $("foot").textContent = foot.join(" ");
  }

  function draw(at) {
    const active = document.activeElement;
    const focused = active && active.closest ? active.closest("#lanes g.bar") : null;
    const key = focused ? focused.dataset.key : null;
    const gs = drawLanes(view, fr, at, scenes);
    drawRace(view, fr, at);
    headline(view, fr, at);
    if (key) { // a redraw keeps keyboard focus on the same bar
      const g = gs.find(x => x.dataset.key === key);
      if (g) {
        gs.forEach(x => x.setAttribute("tabindex", "-1"));
        g.setAttribute("tabindex", "0");
        g.focus({ preventScroll: true });
      }
    }
  }

  function live() {
    $("workers-sec").hidden = false;
    let last = null, received = 0, localError = null, announced = -Infinity;
    const LOCAL = {
      network: "The local fleet-dash server did not answer.",
      refused: "The local server refused this page; open the address fleet-dash printed again.",
      draw: "The page could not draw the data.",
    };
    function status() {
      const p = $("status");
      if (localError) {
        p.textContent = LOCAL[localError];
        p.classList.add("problem");
        return;
      }
      if (!last) return;
      const age = last.age_seconds == null ? null : last.age_seconds + (Date.now() - received) / 1000;
      const parts = [age == null ? "No data yet." : `Last update ${Math.round(age)} s ago.`];
      if (last.error) parts.push(ERRORS[last.error] ?? ERRORS.bad_answer);
      p.textContent = parts.join(" ");
      p.classList.toggle("problem", Boolean(last.error));
    }
    async function poll() {
      let stage = "network";
      try {
        const r = await fetch("/data", { cache: "no-store", credentials: "same-origin" });
        if (r.status === 403) {
          stage = "refused";
          throw new Error("refused");
        }
        if (!r.ok) throw new Error(`status ${r.status}`);
        stage = "draw";
        const d = await r.json();
        last = d.poll;
        received = Date.now();
        localError = null;
        if (d.view) {
          setView(d.view);
          draw(d.view.now);
          if (Date.now() - announced >= ANNOUNCE_MS) {
            announced = Date.now();
            const h = d.view.headline;
            $("announce").textContent = `${h.done} of ${h.total} shots done; ${h.per_minute ?? 0} per minute; ` +
              `time left ${h.eta_seconds == null ? "unknown" : clock(h.eta_seconds)}.`;
          }
          document.body.dataset.ready = "1";
        }
      } catch {
        localError = stage;
      }
      status();
      setTimeout(poll, POLL_MS);
    }
    setInterval(status, 1000);
    poll();
  }

  // The snapshot opens on the finished picture in every case (and so under prefers-reduced-motion);
  // the replay runs only when asked.
  function snapshot() {
    setView(JSON.parse($("data").textContent));
    $("replay").hidden = false;
    let at = fr.end, playing = false, startedAt = 0, lastDraw = 0;
    const show = state => {
      document.body.dataset.replay = state;
      $("replay-clock").textContent = `${clock(at - fr.t0)} of ${clock(fr.end - fr.t0)}`;
    };
    function tick() {
      if (!playing) return;
      const now = performance.now();
      at = Math.min(fr.end, fr.t0 + ((now - startedAt) / REPLAY_MS) * (fr.end - fr.t0));
      if (at >= fr.end || now - lastDraw >= STEP_MS) { draw(at); lastDraw = now; show("playing"); }
      if (at >= fr.end) { playing = false; show("finished"); return; }
      setTimeout(tick, 16);
    }
    function play() {
      if (playing) return;
      if (at >= fr.end) at = fr.t0;
      startedAt = performance.now() - ((at - fr.t0) / Math.max(fr.end - fr.t0, 1e-9)) * REPLAY_MS;
      playing = true;
      lastDraw = 0;
      show("playing");
      tick();
    }
    $("play").addEventListener("click", play);
    $("pause").addEventListener("click", () => { if (playing) { playing = false; show("paused"); } });
    $("restart").addEventListener("click", () => { playing = false; at = fr.t0; play(); });
    draw(at);
    show("finished");
    document.body.dataset.ready = "1";
  }

  if (MODE === "snapshot") snapshot();
  else live();
})();
