// The Pipeline page (ADR 0110): DOM over pipeline-plan.js. It polls while a step runs and draws only what changed, so
// focus, a picked video and loaded pictures stay. post() and toast() are review.js's.
"use strict";
(function () {
  const top = document.getElementById("pipeline");
  if (!top) return;
  const P = PipelinePlan, $ = id => document.getElementById(id), esc = P.esc;
  const chapter = top.dataset.chapter, api = `/api/chapter/${encodeURIComponent(chapter)}`;
  let view = null, chosen = null, key = null, picked = null, videos = null, shots = null, shotsFor = "", shotsAsked = 0; // picked: a file's name
  let asked = 0, applied = -1, timer = null, failures = 0, sending = false, listing = false, relist = true, lost = null;
  let filled = {}; // the pictures the grid shows, by scene
  const was = {}, drawn = {}, NO_LIST = "Could not list the videos. Reload the page.";

  // Set an element's HTML only when it changed.
  const put = (id, html) => {
    if (drawn[id] === html) return false;
    drawn[id] = html;
    $(id).innerHTML = html;
    return true;
  };
  const bar = percent => `<div class="progress-bar"><i style="width:${percent.toFixed(1)}%"></i></div>`;
  const list = items => `<ul class="pl-rows">${items.join("")}</ul>`;

  function drawSteps() {
    const html = view.steps.map((s, i) => {
      const inner = `<span class="n">${i + 1}</span><span><span class="name">${esc(s.label)}</span>`
        + `<small data-sub="${s.key}"></small></span>${s.status === "done" ? '<svg class="ok-mark" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8.5l3.5 3.5L13 4.5"/></svg><span class="sr-only">done</span>' : ""}`;
      return s.status === "waiting"
        ? `<li><div class="wait">${inner}</div></li>`
        : `<li><button data-step="${s.key}"${s.key === key ? ' aria-current="step"' : ""}>${inner}</button></li>`;
    }).join("");
    const had = document.activeElement?.dataset?.step;
    if (put("pl-steps", html) && had) document.querySelector(`[data-step="${had}"]`)?.focus();
    for (const s of view.steps) { // on their own: a percent that moves must not replace a button being pressed
      const el = document.querySelector(`[data-sub="${s.key}"]`), says = P.sub(s);
      if (el.textContent !== says) el.textContent = says;
    }
  }

  function drawAction(s) {
    const a = P.action(s, view.busy, picked);
    if (!a) return put("pl-acts", "");
    const cls = a.primary ? "btn p" : "btn";
    const off = a.why ? " disabled aria-describedby=pl-why" : "";
    const named = a.scene ? `<a href="/scene/${esc(encodeURIComponent(a.scene))}">${esc(a.scene)}</a> ` : "";
    put("pl-acts", a.kind === "open" ? `<a class="${cls}" href="${esc(a.url)}">${esc(a.word)}</a>`
      : `${a.why ? `<span class="reason" id="pl-why">${named}${esc(a.why)}</span>` : ""}<button class="${cls}" data-do="${a.kind}"${off}>${esc(a.word)}</button>`);
  }

  function drawVideos(s) {
    if (s.status === "failed") return put("pl-body", "");
    if (relist && !listing) {
      listing = true;
      relist = false;
      fetch("/api/videos").then(r => r.ok ? r.json() : Promise.reject(new Error(String(r.status))))
        .then(r => {
          videos = r.videos; listing = false;
          if ($("toast").textContent === NO_LIST) toastDismiss();
          if (!videos.some(v => v.name === picked)) picked = null;
          draw();
        })
        .catch(() => { listing = false; toast(NO_LIST, true); });
    }
    if (videos === null) return put("pl-body", "");
    if (s.status === "done") {
      const mine = videos.filter(v => v.chapters.includes(chapter));
      return put("pl-body", list(mine.map(v => `<li class="one"><span>${esc(v.name)}</span><span class="v">${v.seconds ? P.clock(v.seconds) : ""}</span></li>`)));
    }
    if (!videos.length) return put("pl-body", '<p class="dim">No video at the top of the data folder.</p>');
    const had = document.activeElement?.name === "video" ? document.activeElement.value : null;
    const isNew = put("pl-body", `<fieldset class="pl-files"><legend class="sr-only">Video</legend>${videos.map(v =>
      `<label><input type="radio" name="video" value="${esc(v.name)}"><span>${esc(v.name)}</span>`
      + `<span class="v">${v.seconds ? P.clock(v.seconds) : ""}${v.chapters.length ? ` · used by ${esc(v.chapters.join(", "))}` : ""}</span></label>`).join("")}</fieldset>`);
    if (isNew) for (const el of $("pl-body").querySelectorAll("input")) { // a new list keeps the choice and the focus
      el.checked = el.value === picked;
      if (el.value === had) el.focus();
    }
  }

  // The scenes' places and pictures: asked again when a step that changes them ends.
  function needShots(tag) {
    if (shotsFor === tag) return shots;
    shotsFor = tag;
    const seq = ++shotsAsked, newest = () => seq === shotsAsked; // an older answer may land last, even for this tag
    fetch(`${api}/shots`).then(r => r.ok ? r.json() : Promise.reject(new Error(String(r.status))))
      .then(r => { if (newest()) { shots = r.scenes; draw(); } })
      .catch(() => setTimeout(() => { if (newest()) { shotsFor = ""; draw(); } }, 5000));
    return shots;
  }

  function drawTrack(s) {
    const done = s.status === "done" ? P.spans(needShots(`scenes-${s.total}`) || []) : [];
    put("pl-body", `<div class="pl-track">${s.status === "done" ? "" : `<div class="heard" style="width:${P.percent(s).toFixed(1)}%"></div>`}`
      + done.map(x => `<div class="sc" style="left:${x.left.toFixed(2)}%;width:${x.width.toFixed(2)}%" title="${esc(x.scene)}">${esc(x.scene.replace(/^.*-s0*/, ""))}</div>`).join("") + "</div>");
  }

  function drawGrid(s) {
    const n = P.seen(s);
    if (Object.keys(filled).some(k => (n[k] || 0) < filled[k])) { // fewer read than shown: cut again, so new pictures
      shotsFor = "";
      drawn["pl-body"] = null;
    }
    filled = n;
    const scenes = needShots(`pass1-${s.items.map(i => i.total).join()}`) || [];
    const flat = scenes.flatMap(x => x.shots.map((t, i) => ({ scene: x.scene, t, i })));
    if (!flat.length) return put("pl-body", "");
    put("pl-body", `<div class="pl-shots">${flat.map(x => `<div data-t="${x.t}"></div>`).join("")}</div>`);
    const cells = $("pl-body").firstElementChild.children;
    flat.forEach((x, k) => { // filled once each: a picture never loads twice
      if (x.i >= (n[x.scene] || 0) || cells[k].firstChild) return;
      const img = new Image();
      img.loading = "lazy";
      img.alt = `${x.scene}, shot ${x.i + 1}`;
      img.src = `/media/${encodeURIComponent(x.scene)}/frame?t=${x.t}`;
      cells[k].append(img);
    });
  }

  function drawBody(s) {
    if (s.key === "video") return drawVideos(s);
    if (s.key === "scenes") return drawTrack(s);
    if (P.hasGrid(s)) return drawGrid(s);
    if (s.key === "cast")
      return put("pl-body", list(P.castRows(s).map(r => `<li class="one"><span>${r.word}</span><span class="v">${r.done ? "done" : "to do"}</span></li>`)));
    if (s.key === "export" && s.status === "done") {
      const total = k => view.steps.find(x => x.key === k).total;
      return put("pl-body", `<div class="pl-sum"><p><b>${s.total}</b>scenes</p><p><b>${total("describe")}</b>shots</p><p><b>${total("cast")}</b>characters</p></div>`);
    }
    put("pl-body", list(P.rows(s).map(r => `<li><span>${esc(r.scene)}</span>${bar(r.percent)}<span class="v">${esc(r.says)}</span></li>`)));
  }

  function draw() {
    const got = P.shown(view.steps, chosen, was[chosen]);
    key = got.key; chosen = got.chosen;
    const s = view.steps.find(x => x.key === key);
    drawSteps();
    if (view.steps[1].status === "done") $("pl-chapter").hidden = false; // the chapter's own page exists now
    const done = view.steps.filter(x => x.status === "done").length;
    $("pl-over").textContent = `${done} of ${view.steps.length} steps done`;
    put("pl-h", esc(s.label));
    const pill = P.PILLS[s.status];
    put("pl-pill", pill ? `<span class="pill ${pill[0]}">${pill[1]}</span>` : "");
    drawAction(s);
    const bad = s.status === "failed";
    $("pl-fail").hidden = !bad || !s.message;
    $("pl-fail").textContent = bad ? s.message || "" : "";
    const said = !bad && s.message ? s.message : "";
    $("pl-said").hidden = !said;
    $("pl-said").textContent = said;
    const numbers = s.key !== "video", c = P.count(s), t = P.time(s);
    $("pl-now").hidden = !numbers || !(c || t);
    $("pl-bar").hidden = !numbers || !c;
    put("pl-count", c ? `${esc(c.n)} <span>${esc(c.of)}</span>` : "");
    put("pl-time", t ? `<b>${t.now}</b> ${t.said}${t.left ? `<br>${t.left}` : ""}` : "");
    $("pl-phase").textContent = s.phase ? `${s.phase}${s.item && s.phase !== "Listening" ? ` · ${s.item}` : ""}` : "";
    $("pl-phase").hidden = !s.phase;
    const used = P.ringsHtml(P.rings(s, view.steps, Date.now())); // only the two Claude steps have any
    $("pl-use").hidden = !used;
    put("pl-use", used);
    const p = P.percent(s);
    $("pl-fill").style.width = `${p}%`;
    $("pl-bar").setAttribute("aria-valuenow", String(Math.floor(p)));
    if (drawn.body !== key) { drawn.body = key; drawn["pl-body"] = null; } // another step: a new body
    drawBody(s);
    const word = `${s.label}: ${pill ? pill[1] : "waiting"}`;
    if ($("pl-say").textContent !== word) $("pl-say").textContent = word; // once per change, not per poll
    for (const x of view.steps) was[x.key] = x.status;
  }

  function later(wait) {
    clearTimeout(timer);
    timer = wait !== null && !document.hidden ? setTimeout(poll, wait) : null;
  }
  function apply(seq, answer) {
    if (seq < applied) return; // an older answer than the one on the page
    applied = seq;
    if (lost && $("toast").textContent === lost) toastDismiss(); // an error stays until something takes it away
    failures = 0; lost = null;
    view = answer;
    draw();
    later(P.nextPoll(view));
  }
  function poll() {
    const seq = ++asked;
    fetch(`${api}/pipeline`)
      .then(r => { if (!r.ok) throw Object.assign(new Error(), { status: r.status }); return r.json(); })
      .then(r => apply(seq, r))
      .catch(e => {
        if (seq < applied) return;
        const next = P.pollError(e.status ?? null, failures++);
        if (next.say) { lost = next.say; toast(lost, true); }
        later(next.wait);
      });
  }

  top.addEventListener("click", e => {
    const step = e.target.closest("[data-step]");
    if (step) { chosen = step.dataset.step; was[chosen] = null; draw(); return; }
    const act = e.target.closest("[data-do]");
    if (!act || act.disabled || sending) return;
    const kind = act.dataset.do;
    sending = act.disabled = true;
    const sent = kind === "pick"
      ? post("/api/chapters", { chapter, video: picked })
      : post(`${api}/steps/${key}/${kind}`);
    sent.then(r => {
      applied = asked; // polls sent before this answer may know less than it
      if (kind === "pick") { videos = picked = null; relist = true; } // the list says which chapter uses each
      apply(++asked, r);
      if (kind === "stop") poll();
      $("pl-h").focus(); // the pressed button is gone
    }).catch(err => { toast(err.message, true); poll(); })
      .finally(() => { sending = false; act.disabled = false; });
  });
  top.addEventListener("change", e => {
    if (e.target.name === "video") { picked = e.target.value; draw(); }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return clearTimeout(timer);
    relist = true; // a video may have been added meanwhile
    poll();
  });
  window.addEventListener("pageshow", e => { if (e.persisted) poll(); }); // Back from a review page
  poll();
})();
