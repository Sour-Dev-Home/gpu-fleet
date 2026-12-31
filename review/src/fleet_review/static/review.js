// fleet-review's browser side: sliders over the preview, frame steps, and calls to the JSON API.
// Writes are same-origin POSTs; the HttpOnly cookie carries the token (security.py).
"use strict";
const FPS = 60; // the Metaphor longplay and its previews are 60 fps (ffprobe, 2026-12-03)
const FRAME = 1 / FPS;
const frameOf = sec => Math.round(sec * FPS); // a source frame number from source seconds

// The header bar is sticky, so scrollIntoView and #anchor jumps must stop below it, not under it (the names page's
// opened row lost its first 52 px; maintainer, 2026-12-06). Measured, so a wrapped bar on a narrow screen still fits.
function padUnderBar() {
  const bar = document.querySelector("header.bar");
  if (!bar) return;
  const h = Math.ceil(bar.getBoundingClientRect().height);
  document.documentElement.style.scrollPaddingTop = `${h + 8}px`;
  document.documentElement.style.setProperty("--bar-h", `${h}px`); // the room's sticky player and script head
}
padUnderBar();
addEventListener("resize", padUnderBar);

async function post(url, body) {
  const r = await fetch(url, {method: "POST", headers: {"content-type": "application/json"},
                              body: JSON.stringify(body || {})});
  if (!r.ok) { // FastAPI says {"detail": "..."}; a person should read the sentence, not the envelope
    const text = await r.text();
    let detail = text;
    try { detail = JSON.parse(text).detail ?? text; } catch { /* plain text */ }
    throw Object.assign(new Error(typeof detail === "string" ? detail : JSON.stringify(detail)), { status: r.status });
  }
  return r.json();
}

// A short notice at the bottom of the page (ADR 0091). toast(message) hides after a moment; toast(message, true) is
// an error (role=alert) and stays until the next notice; toast(message, false, undo) carries an Undo button and stays
// until the next action or 10 s after the pointer and focus leave it, whichever is later (toast-plan.js).
let toastTimer, toastState = null;
function toastHide() {
  const el = document.getElementById("toast");
  el.classList.remove("show", "has-undo");
  el.querySelector(".undo")?.remove(); // a hidden Undo must not stay in the tab order
  toastState = null;
}
// Hides the notice now, its Undo with it (bible.js: an Undo that would no longer revert the newest action).
function toastDismiss() {
  clearTimeout(toastTimer);
  toastHide();
}
function toastSchedule() {
  clearTimeout(toastTimer);
  const at = ToastPlan.hideAt(toastState);
  if (at !== null) toastTimer = setTimeout(toastHide, Math.max(0, at - Date.now()));
}
function toastEvent(event) {
  if (!toastState) return;
  toastState = ToastPlan.step(toastState, event, Date.now());
  toastSchedule();
}
function toast(message, error = false, undo = null) {
  const el = document.getElementById("toast");
  // role and politeness first, so the new text is announced the way it is meant: an error at once, a notice politely
  // (an aria-live=polite left on the element would override role=alert's assertive)
  el.setAttribute("role", error ? "alert" : "status");
  el.setAttribute("aria-live", error ? "assertive" : "polite");
  el.textContent = message; // drops an earlier notice's Undo button with its text
  el.classList.toggle("error", error);
  el.classList.toggle("has-undo", !!undo);
  if (undo) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "linkish undo";
    b.textContent = "Undo";
    b.addEventListener("click", () => { clearTimeout(toastTimer); toastHide(); undo(); });
    el.append(" ", b);
  }
  el.classList.add("show");
  toastState = ToastPlan.step(null, error ? "error" : undo ? "undo" : "plain", Date.now());
  toastSchedule();
}
(() => {
  const el = document.getElementById("toast");
  if (!el) return;
  el.addEventListener("pointerenter", () => toastEvent("pointerin"));
  el.addEventListener("pointerleave", () => toastEvent("pointerout"));
  el.addEventListener("focusin", () => toastEvent("focusin"));
  el.addEventListener("focusout", e => { if (!el.contains(e.relatedTarget)) toastEvent("focusout"); });
  // the next action: a click or a key anywhere but the toast itself; Tab on the way to Undo is not one (toast-plan.js)
  document.addEventListener("click", e => { if (!el.contains(e.target)) toastEvent("act"); }, true);
  document.addEventListener("keydown", e => {
    if (!el.contains(e.target) && ToastPlan.isAct(e.key, e.repeat)) toastEvent("act");
  }, true);
})();

function borders() {
  const sec = document.getElementById("borders");
  if (!sec) return;
  const from = +sec.dataset.from, to = +sec.dataset.to, ticks = JSON.parse(sec.dataset.ticks);
  const pct = t => (100 * (t - from) / (to - from)) + "%"; // a source time's place on the track
  const video = document.getElementById("video");
  // ?at=<seconds> (the chapter view's "Open scene at this moment"): start there; the server clamped it into the window.
  if (sec.dataset.at !== undefined) {
    const seek = () => { video.currentTime = +sec.dataset.at - from; };
    if (video.readyState >= 1) seek(); else video.addEventListener("loadedmetadata", seek, { once: true });
  }
  // A leftover page (ADR 0090) trims inward only: both borders stay inside [data-lo, data-hi], the leftover's edges.
  const leftover = sec.dataset.mode === "leftover";
  const lo = leftover ? +sec.dataset.lo : from, hi = leftover ? +sec.dataset.hi : to;
  const inside = t => Math.min(hi, Math.max(lo, t));
  const sliders = {start: document.getElementById("start"), end: document.getElementById("end")};
  let last = "end"; // the border moved last: BordersPlan names the other one when the pair is wrong
  // The sliders span the whole window, as the track and its ticks do, so a thumb sits at pct(value); a leftover's
  // limits are kept by clamping here (a drag, a key and a snap all come through this handler), never by min/max.
  for (const [name, el] of Object.entries(sliders)) {
    Object.assign(el, {min: from, max: to, step: 0.001, value: sec.dataset[name]});
    el.addEventListener("input", () => {
      if (leftover) el.value = inside(+el.value);
      last = name;
      if (document.getElementById("snap").checked) {
        const near = ticks.map(t => t.t).concat([+sec.dataset[name]])
          .reduce((a, b) => Math.abs(b - el.value) < Math.abs(a - el.value) ? b : a);
        if (Math.abs(near - el.value) < (to - from) / 200) el.value = inside(near);
      }
      if (leftover) el.value = inside(+el.value);
      show(); video.currentTime = el.value - from;
    });
  }
  const box = document.getElementById("ticks");
  for (const t of ticks) {
    const d = document.createElement("div");
    d.className = "tick" + (t.kind === "cut" ? "" : " evt");
    d.title = t.kind === "cut" ? "cut" : "game event";
    d.style.left = pct(t.t);
    box.appendChild(d);
  }
  for (const n of ["start", "end"]) {
    const g = document.getElementById("ghost-" + n), t = +sec.dataset["machine" + (n === "start" ? "Start" : "End")];
    if (!g) continue; // a leftover has no machine borders
    g.style.left = pct(t); g.title = "machine " + n;
  }
  const range = document.getElementById("range"), save = document.getElementById("save");
  const confirm = document.getElementById("confirm");
  const dirtyNote = document.getElementById("dirty"), saveWhy = document.getElementById("save-why");
  const dropButton = document.getElementById("drop");
  // a dropped scene (ADR 0150) has no Save: its borders are held still, and the server's line says why
  const locked = sec.dataset.dropped === undefined ? "" : saveWhy.textContent;
  // Unsaved: a slider differs from what the database holds (sec.dataset, updated on save).
  const dirty = () => BordersPlan.state({ start: +sliders.start.value, end: +sliders.end.value,
    savedStart: +sec.dataset.start, savedEnd: +sec.dataset.end, last }).dirty;
  // Lost lines (ADR 0151): facts in red while a border is moved, and Save says what it now does. One click still saves.
  // With nothing moved, the same notes name this scene's own lines already outside its borders.
  const lostBox = document.getElementById("lost"), lines = JSON.parse(sec.dataset.lines || "[]");
  let lostShown = "";
  function showLost(st) {
    if (!lostBox) return;
    const shown = { start: +sec.dataset.start, end: +sec.dataset.end };
    const found = st.bad ? [] : !st.dirty ? BordersPlan.outside(lines, sec.dataset.scene, shown)
      : BordersPlan.lost(lines, sec.dataset.scene, shown,
        { start: +sliders.start.value, end: +sliders.end.value });
    const move = st.dirty && found.length > 0;
    save.textContent = move ? "Save anyway" : "Save borders";
    confirm.hidden = move; // a confirm stores the borders shown and ignores the move
    const key = JSON.stringify(found);
    if (key === lostShown) return; // a drag fires often: the live region speaks only on a change
    lostShown = key;
    lostBox.replaceChildren(...found.map(f => {
      const p = document.createElement("p"), b = document.createElement("b"), [head, rest] = BordersPlan.lostSays(f);
      p.className = "note conflict";
      b.textContent = head;
      p.append(b, rest);
      f.at.forEach((t, i) => {
        const a = document.createElement("a");
        a.href = "#video";
        a.textContent = BordersPlan.clock(t).slice(0, -3);
        a.addEventListener("click", e => { e.preventDefault(); video.currentTime = Math.min(to, Math.max(from, t)) - from; });
        p.append(i === 0 ? "" : i === f.at.length - 1 ? " and " : ", ", a);
      });
      p.append(".");
      return p;
    }));
  }
  function show() {
    for (const n of ["start", "end"]) {
      const t = +sliders[n].value;
      document.getElementById(n + "-label").textContent = BordersPlan.clock(t);
      sliders[n].setAttribute("aria-valuetext", `${n} ${BordersPlan.clock(t)}`);
      document.getElementById("f-" + n).textContent = frameOf(t);
    }
    const a = Math.min(+sliders.start.value, +sliders.end.value), b = Math.max(+sliders.start.value, +sliders.end.value);
    range.style.left = pct(a); range.style.width = `calc(${pct(b)} - ${pct(a)})`;
    // An end before the start cannot be saved (the server refuses it too): the error sits on the row that is wrong.
    const st = BordersPlan.state({ start: +sliders.start.value, end: +sliders.end.value,
                                   savedStart: +sec.dataset.start, savedEnd: +sec.dataset.end, last });
    for (const n of ["start", "end"]) {
      const m = document.getElementById(n + "-moved");
      m.textContent = st.bad ? "" : BordersPlan.moved(+sliders[n].value - +sec.dataset[n]);
      m.hidden = !m.textContent;
      const e = document.getElementById(n + "-bad");
      const mine = !leftover && st.error?.row === n;
      e.hidden = !mine; e.textContent = mine ? st.error.text : "";
      if (mine) { sliders[n].setAttribute("aria-invalid", "true"); sliders[n].setAttribute("aria-describedby", n + "-bad"); }
      else { sliders[n].removeAttribute("aria-invalid"); sliders[n].removeAttribute("aria-describedby"); }
    }
    if (leftover) { // no Save here: only the reason for Make it a scene (leftover.js listens for "trim")
      dirtyNote.hidden = !st.bad;
      dirtyNote.textContent = st.bad ? "the start must be before the end" : "";
      sec.dispatchEvent(new Event("trim"));
      return;
    }
    // busy (a save in flight, or the next page loading) turns both off, whatever the sliders say
    if (!locked) {
      save.disabled = !!busy || !st.dirty || st.bad; confirm.disabled = !!busy || st.bad;
      // rule 3 (ADR 0091): Save's reason, shown only while it is disabled (emptied too: a hidden line still describes)
      saveWhy.hidden = !save.disabled; saveWhy.textContent = busy || (save.disabled ? st.why : "");
      // Looks right is disabled only while busy or the pair is wrong: then the same line is its reason
      if (confirm.disabled) confirm.setAttribute("aria-describedby", "save-why");
      else confirm.removeAttribute("aria-describedby");
      // The one primary action follows the state: Looks right until a border moves, then Save keeps the move.
      save.classList.toggle("p", st.dirty); confirm.classList.toggle("p", !st.dirty);
      dirtyNote.hidden = !!busy || !st.dirty || st.bad;
      showLost(st);
    }
    // a move made while busy would not be in the save: nothing moves until it is over, for the same reason
    const held = [sliders.start, sliders.end, ...document.querySelectorAll("[data-set]")];
    for (const c of dropButton ? [dropButton, ...held] : held) {
      c.disabled = !!busy;
      if (busy) c.setAttribute("aria-describedby", "save-why");
      else if (c.getAttribute("aria-describedby") === "save-why") c.removeAttribute("aria-describedby");
    }
  }
  let busy = locked; // the line said while a save is in flight or the queue is loading
  const hold = holder(line => { busy = line || locked; show(); });
  // a trimmed leftover is not unsaved work: a choice sends it, and the page then leaves for the queue
  let leaving = false; // a drop discards unsaved slider moves: no "leave the page?" over it
  if (!leftover) window.addEventListener("beforeunload", e => { if (!leaving && dirty()) e.preventDefault(); });
  // Don't describe and Bring back (ADR 0150): the click does it, the reloaded page says so with Undo
  const setDropped = on => {
    hold("Saving…");
    post(`/api/scene/${sec.dataset.scene}/drop`, { on }).then(r => {
      keepToast(on ? { said: r.said, recorded: r.recorded } : { said: r.said, unrevert: r.recorded[0] });
      leaving = true;
      location.reload();
    }).catch(e => { hold(""); toast(e.message, true); });
  };
  dropButton?.addEventListener("click", () => setDropped(true));
  document.getElementById("bring")?.addEventListener("click", () => setDropped(false));
  const note = leftover ? null : takeToast();
  if (note) toast(note.said, !!note.error, note.error ? null : undoFor(note, () => {
    try { if (sessionStorage.getItem("fleet-toast") === null) keepToast({ said: "Undone." }); } catch { /* none */ }
    location.reload();
  }));
  const playhead = document.getElementById("playhead"), head = document.getElementById("head");
  const showPlayhead = () => {
    const t = from + video.currentTime;
    playhead.textContent = BordersPlan.clock(t);
    document.getElementById("f-head").textContent = frameOf(t);
    head.style.left = pct(t);
  };
  for (const ev of ["timeupdate", "seeked", "loadedmetadata"]) video.addEventListener(ev, showPlayhead);
  // Jump to the saved border's frame without changing play/pause.
  // The saved border, not an unsaved drag (maintainer's choices, 2026-12-03).
  document.querySelectorAll("[data-goto]").forEach(b => b.addEventListener("click", () => {
    video.currentTime = inside(+sec.dataset[b.dataset.goto]) - from;
  }));
  // A border takes the video's current time (in source seconds), clamped to the window (a leftover: to the leftover).
  const setHere = name => {
    if (busy) return; // the S and E keys
    const t = inside(from + video.currentTime);
    sliders[name].value = t.toFixed(3);
    last = name;
    show();
  };
  document.querySelectorAll("[data-set]").forEach(b =>
    b.addEventListener("click", () => setHere(b.dataset.set)));
  // `,`/`.` step the video one frame from where it is, like an editor; the "Set ... here" buttons put a border there.
  // Capture phase: runs before a focused <video> or range slider can consume the key.
  // S and E set the start and end at the video's frame; ignored while typing, with a modifier, or on a button.
  const typing = t => t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement
    || (t instanceof HTMLInputElement && !["range", "checkbox", "radio"].includes(t.type));
  // Space toggles or follows a focused control itself (final review M1): a checkbox, a radio, a summary, a link
  const ownsSpace = t => t instanceof HTMLButtonElement || t instanceof HTMLAnchorElement
    || (t instanceof HTMLElement && t.tagName === "SUMMARY")
    || (t instanceof HTMLInputElement && ["checkbox", "radio"].includes(t.type));
  window.addEventListener("keydown", e => {
    if (e.target.tagName === "TEXTAREA" || e.target.tagName === "INPUT" && e.target.type === "text") return;
    if (e.key === "," || e.key === ".") {
      e.preventDefault();
      video.pause();
      const t = video.currentTime + (e.key === "." ? FRAME : -FRAME);
      video.currentTime = Math.min(to - from, Math.max(0, t));
    }
    const free = !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey && !typing(e.target) && !ownsSpace(e.target);
    if (free && e.key === " ") {
      e.preventDefault();
      if (video.paused) video.play(); else video.pause();
    }
    if (!e.ctrlKey && !e.altKey && !e.metaKey && !typing(e.target) && !(e.target instanceof HTMLButtonElement)
        && (e.key === "s" || e.key === "S" || e.key === "e" || e.key === "E")) {
      e.preventDefault();
      setHere(e.key.toLowerCase() === "s" ? "start" : "end");
    }
  }, true);
  // F and A mean nothing here but are the listening room's keys: say where they work (same typing rule as listen.js).
  const hint = document.getElementById("listen-hint");
  document.addEventListener("keydown", e => {
    if (e.ctrlKey || e.altKey || e.metaKey || e.repeat || typing(e.target)) return;
    const k = e.key.toLowerCase();
    if (hint && (k === "f" || k === "a")) hint.hidden = false;
  });
  const status = document.getElementById("status");
  const send = action => {
    const start = sliders.start.value, end = sliders.end.value;
    hold("Saving…");
    post(`/api/scene/${sec.dataset.scene}/borders`, {action, start: +start, end: +end}).then(r => {
      sec.dataset.start = start; sec.dataset.end = end; // what was sent is what is saved
      hold("Saved, loading…");
      status.textContent = "saved";
      backToQueue(`${action === "confirm" ? "Confirmed" : "Saved"} the borders of ${sec.dataset.scene}.`, r.recorded);
    })
      .catch(e => { hold(""); status.textContent = e.message; toast(e.message, true); });
  };
  confirm?.addEventListener("click", () => send("confirm")); // a leftover page has neither (leftover.js sends)
  save?.addEventListener("click", () => send("save"));
  show();
}

// hold(line) holds a page's buttons while it saves or leaves, hold("") gives them back. They also come back when the
// browser restores the page as it was left (the back/forward cache), and after 15 s without an answer or a next page.
function holder(set) {
  let timer = 0;
  const hold = line => {
    clearTimeout(timer);
    if (line) timer = setTimeout(() => set(""), 15000);
    set(line);
  };
  window.addEventListener("pageshow", e => { if (e.persisted) hold(""); });
  return hold;
}

// A saved border or card goes back to the queue with its toast: the queue restores `fleet-toast` and shows Undo for
// `recorded` (the same key leftover.js writes).
function backToQueue(said, recorded) {
  try { sessionStorage.setItem("fleet-toast", JSON.stringify({ said, recorded: recorded ?? [] })); }
  catch { /* storage refused: the queue shows no toast */ }
  location.href = "/";
}

// The toast a save or a choice leaves for the next load (ADR 0092/0093), shared by the queue and the chapter page.
function keepToast(note) {
  try { sessionStorage.setItem("fleet-toast", JSON.stringify(note)); }
  catch { /* storage refused: the next page shows no toast */ }
}

// Reads and removes the kept toast; null when there is none or it is junk.
function takeToast() {
  let note = null;
  try { note = JSON.parse(sessionStorage.getItem("fleet-toast")); } catch { note = null; }
  try { sessionStorage.removeItem("fleet-toast"); } catch { /* nothing to remove */ }
  return note;
}

// The Undo for a kept toast, or null where nothing can be undone. `reload` redraws the page after it.
function undoFor(note, reload) {
  if (!note) return null;
  if (Number.isInteger(note.unrevert)) // the Undo of a Bring back, itself a revert (ADR 0093)
    return () => post(`/api/correction/${note.unrevert}/undo`).then(reload).catch(e => toast(e.message, true));
  if (note.kind === "skip" && Array.isArray(note.key))
    return () => post("/api/queue/skip", { key: note.key, on: false }).then(reload).catch(e => toast(e.message, true));
  if (Array.isArray(note.recorded) && note.recorded.length) {
    // one Undo at a time (a second click would revert a revert); a failed revert still reloads, since earlier ones
    // may have landed, and its error is kept for the reloaded page (fix wave 3)
    let undoing = false;
    return async () => {
      if (undoing) return;
      undoing = true;
      try {
        for (const id of [...note.recorded].reverse()) await post(`/api/correction/${encodeURIComponent(id)}/revert`);
      } catch (e) {
        keepToast({ said: e.message, error: true });
      } finally { reload(); }
    };
  }
  return null;
}

// A leftover's decision block (`.decision[data-chapter][data-address]` with `[data-choice]` buttons) inside `root`:
// one request at a time, a 409 means the stretch changed under us, success calls done(answer). Also fills the
// neighbours' quotes, one line per request (the page carries no script text).
function wireLeftover(root, done) {
  const block = root.matches(".decision") ? root : root.querySelector(".decision");
  if (!block) return;
  const url = `/api/leftover/${encodeURIComponent(block.dataset.chapter)}/${encodeURIComponent(block.dataset.address)}`;
  // one request at a time, as on the leftover page: a second click must not meet the first one's 409 (fix wave 2)
  const choices = [...root.querySelectorAll("[data-choice]")], acts = choices[0]?.closest(".acts");
  let busy = false;
  const settle = () => {
    for (const c of choices) c.disabled = busy;
    if (busy) acts?.setAttribute("aria-busy", "true"); else acts?.removeAttribute("aria-busy");
  };
  for (const b of choices)
    b.addEventListener("click", async () => {
      if (busy) return;
      busy = true;
      settle();
      const r = await fetch(url, { method: "POST", headers: { "content-type": "application/json" },
                                   body: JSON.stringify({ action: b.dataset.choice }) }).catch(() => null);
      if (r && r.ok) {
        let body = {};
        try { body = await r.json(); } catch { /* recorded, but the answer was unreadable */ }
        done(body);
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
  for (const q of block.querySelectorAll("q[data-event]"))
    fetch(`/api/chapter/${encodeURIComponent(block.dataset.chapter)}/line/${encodeURIComponent(q.dataset.event)}/${encodeURIComponent(q.dataset.order)}`)
      .then(r => (r.ok ? r.json() : null))
      .then(d => { if (d && typeof d.script === "string" && d.script) { q.textContent = d.script; q.hidden = false; } })
      .catch(() => {});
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
  // while the card saves and the queue loads, both buttons are off and the line beside them says why (as the borders')
  const why = document.getElementById("card-why");
  const buttons = ["card-accept", "card-save"].map(id => document.getElementById(id));
  const hold = holder(line => {
    for (const b of buttons) {
      b.disabled = !!line;
      if (line) b.setAttribute("aria-describedby", "card-why"); else b.removeAttribute("aria-describedby");
    }
    why.hidden = !line;
    why.textContent = line;
  });
  const send = action => {
    const sent = post(`/api/scene/${sec.dataset.scene}/card`, {action, card: value()});
    hold("Saving…");
    sent.then(r => {
      hold("Saved, loading…");
      status.textContent = "saved";
      backToQueue(`Saved the scene card of ${sec.dataset.scene}.`, r.recorded);
    })
      .catch(e => { hold(""); status.textContent = e.message; toast(e.message, true); });
  };
  document.getElementById("add-person").addEventListener("click", () => {
    const row = document.createElement("div");
    row.className = "person-row";
    row.innerHTML = "<b>new</b><textarea class=person rows=2></textarea>";
    document.getElementById("people").appendChild(row);
  });
  document.getElementById("card-accept").addEventListener("click", () => send("accept"));
  document.getElementById("card-save").addEventListener("click", () => send("save"));
}

borders(); card();

// U presses the visible toast's Undo (ADR 0093 "The toast with Undo"), ignored while typing or with a modifier. A
// fallback: on `window` in the bubble phase, it runs after every page's own `document` handler (queue, chapter,
// listen, pass 2), and one that acted called preventDefault, so U never presses two Undos.
window.addEventListener("keydown", e => {
  if (e.defaultPrevented || e.key !== "u" || e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
  const t = e.target;
  if (t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement
      || (t instanceof HTMLElement && t.isContentEditable)) return;
  const u = document.querySelector("#toast.show .undo");
  if (u) { e.preventDefault(); u.click(); }
});
