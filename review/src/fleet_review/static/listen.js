// The listening room (ADR 0054): the scene's clip plays and the mod's speech is spoken through the browser's speech
// API when the mod would speak. Rules: the payload's `model` (player-model.json); what is said when: listen-plan.js.
// One queue, one utterance at a time, so the mod's cut rules can stop one source and keep another.
// Every string goes in with textContent.
"use strict";

const LISTEN_SWITCHES = "fleet-listen-switches"; // localStorage: the maintainer's last switch values

async function listenRoom() {
  const sec = document.getElementById("listen");
  if (!sec) return;
  const P = window.ListenPlan;
  const R = window.ListenReview;
  const $ = id => document.getElementById(id);
  const video = $("video");
  let data;
  try {
    const r = await fetch(`/api/scene/${encodeURIComponent(sec.dataset.scene)}/listen`);
    if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
    data = await r.json();
  } catch (e) {
    toast(`could not load the room: ${e.message}`, true);
    return;
  }
  const model = data.model;
  const clip = () => video.currentTime;
  const byKey = new Map(data.lines.map(l => [P.keyOf(l), l]));
  // rate: what the speech-rate measurement rests on changed (a sample, the voice, the rate setting, a new pass)
  const listeners = { tick: [], change: [], pass: [], heard: [], speak: [], hearing: [], rate: [] };
  const emit = (name, ...args) => listeners[name].forEach(f => f(...args));
  const synth = window.speechSynthesis || null;
  const firstOpen = data.lines.length ? P.clipOf(data, Math.min(...data.lines.map(l => l.t))) : Infinity;
  const RESYNC_BACKOFF = 0.001; // seconds
  let events = [], last = 0, resync = true, waiting = null, heldForGap = null, passDone = false;
  // held: the description the video waits for; opening: A's held press {next, key}; spokenByA: the description A
  // already spoke, whose schedule event the jump lands on
  let held = null, opening = null, spokenByA = null;
  // the descriptions begun in this pass, by key: one plays once (the room's event, A's hold), until a seek back before it
  const described = new Set();
  const WAIT_TEXT = "waiting at the box: A or Enter for the next";
  let jumped = null, ownSeeks = 0; // A's last jump, {line, to}, kept until any other seek; A's seeks not yet seen
  let queue = [], cur = null, audio = null, voices = [], voice = null, rate = 1, measuring = 0;
  const named = new Set(), measured = [], samples = [], padDown = new Map();
  // the speech rate is saved for one voice at one rate setting, so a change of either starts the measurement again
  // (and an utterance begun before the change is not counted), and Use this rate waits for a new full play
  function setVoiceAndRate(v, r) {
    if (v?.voiceURI !== voice?.voiceURI || r !== rate) { samples.length = 0; measuring++; passDone = false; }
    voice = v;
    rate = r;
    emit("rate");
  }

  // switches: the model's defaults, then the maintainer's last values for undecided entries
  const sw = Object.fromEntries(Object.entries(model).map(([k, e]) => [k, e.value]));
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(LISTEN_SWITCHES) || "{}"); } catch { saved = {}; }
  for (const [k, v] of Object.entries(saved)) {
    const e = model[k];
    if (e && !e.decided && typeof v === typeof e.value && (!e.choices || e.choices.includes(v))) sw[k] = v;
  }
  const cueFile = data.cues[0] || null;

  // the texts spoken: the hand draft by default, else pass 2's (with the maintainer's corrections)
  const sources = {};
  // (a pass2-v2 document is spoken from its typed entries, ListenPlan.scheduleTyped; a v1 one as before, until
  // `fleet-review migrate-drafts` has converted every draft)
  if (data.draft) sources.draft = P.sourceOf(data.draft, null);
  if (data.machine) sources.machine = P.sourceOf(data.machine, data.corrected);
  // ADR 0093: the room hears pass 2 first (the texts the primary marks), else the draft
  let speaking = sources.machine ? "machine" : sources.draft ? "draft" : null;
  let countCol = speaking; // the column whose texts count as heard (listen-panel.js may set it)
  const heardKey = R.heardStoreKey(data.scene, sec.dataset.pass2Sha || "");
  const heard = new Set();
  try { for (const id of JSON.parse(sessionStorage.getItem(heardKey) || "[]")) if (typeof id === "string") heard.add(id); }
  catch { /* nothing kept */ }
  // heard means heard in place (ADR 0093): only the schedule's events, F at the box and A's hold call this
  function hear(id) {
    if (!id || speaking !== countCol || heard.has(id)) return;
    heard.add(id);
    try { sessionStorage.setItem(heardKey, JSON.stringify([...heard])); } catch { /* storage refused: this visit only */ }
    emit("heard", id);
  }
  let entries = speaking ? sources[speaking] : P.emptyEntries();
  const rebuild = () => { events = entries.typed ? P.scheduleTyped(data, entries.typed, sw) : P.schedule(data, entries, sw); emit("change"); };

  for (const n of [...data.notes, data.draft_error, data.machine_error].filter(Boolean)) {
    const p = document.createElement("p");
    p.className = "note";
    p.textContent = n;
    $("notes").appendChild(p);
  }

  // what was said, for the checks (ListenRoom.log()); the page shows ✓ heard instead (ADR 0093)
  const logged = [];
  function logItem(it, state) {
    if (!it.rec) { it.rec = {}; logged.push(it.rec); if (logged.length > 200) logged.shift(); }
    const tail = state === "cut" ? " (cut)" : state === "unspoken" ? " (not spoken: no voice)" : "";
    Object.assign(it.rec, { source: it.source, key: it.key || "", at: it.from.toFixed(2), state,
      text: `${it.from.toFixed(2)} s · ${it.source} · ${it.source === "cue" ? "(cue)" : it.text}${tail}` });
  }
  function note(text) {
    logItem({ source: "note", key: "", from: clip(), text }, "note");
    $("said").textContent = text;
  }

  function playCue() {
    const ms = Math.max(20, Number(sw.cue_tone_ms) || 120);
    if (sw.cue_sound === "cue folder" && cueFile) {
      const a = new Audio(`/media/cue/${encodeURIComponent(cueFile)}`);
      return new Promise(r => { a.onended = r; a.onerror = r; setTimeout(r, 3000); a.play().catch(r); });
    }
    try {
      audio ||= new AudioContext();
      const o = audio.createOscillator(), g = audio.createGain();
      o.frequency.value = Number(sw.cue_tone_hz) || 660;
      g.gain.value = 0.15;
      o.connect(g).connect(audio.destination);
      o.start();
      o.stop(audio.currentTime + ms / 1000);
    } catch { /* no audio output: the cue still takes its time */ }
    return new Promise(r => setTimeout(r, ms));
  }
  function startNext() {
    if (cur || !queue.length) return;
    const it = (cur = queue.shift());
    it.from = clip();
    measured.push(it);
    if (it.source === "cue") { logItem(it, "said"); playCue().then(() => finish(it)); return; }
    $("said").textContent = it.text;
    if (DESCRIBES.includes(it.source)) emit("speak", it.key);
    if (!synth || !voices.length) { logItem(it, "unspoken"); setTimeout(() => finish(it), 0); return; }
    logItem(it, "said");
    const u = new SpeechSynthesisUtterance(it.text);
    if (voice) u.voice = voice;
    u.rate = rate;
    const t0 = performance.now(), run = measuring;
    u.onend = () => {
      if (cur !== it) return;
      if (run === measuring) { samples.push({ chars: P.chars(it.text), seconds: (performance.now() - t0) / 1000 }); emit("rate"); }
      finish(it);
    };
    u.onerror = () => finish(it);
    synth.speak(u);
  }
  // a held item (a description the video or A's press waits for) lets go when it ends or is cut: hold is true to
  // play the video on, or a function (A's press: open the next box)
  function release(it) {
    if (!it.hold) return;
    if (held === it) held = null;
    if (typeof it.hold === "function") it.hold(); else if (!waiting) video.play(); // at a box only A moves on
  }
  function finish(it) {
    if (cur !== it) return;
    it.to = clip();
    cur = null;
    if (DESCRIBES.includes(it.source)) emit("speak", null);
    if (heldForGap && it.source === "gap" && it.key === heldForGap) { heldForGap = null; video.play(); }
    release(it);
    startNext();
  }
  // what the room speaks about the scene (not the game's own lines) is checked for scaffolding first (spec rule 6.6):
  // ids, line numbers, placeholders. A string with a hit is not spoken; the log says which codes, never the text.
  const DESCRIBES = ["summary", "description", "gap"];
  function say(text, source, key = "", hold = null) {
    if (source !== "cue" && !text) return;
    if (DESCRIBES.includes(source)) {
      const hits = P.guard(text, data.scaffolding || [], data.marks || [], data.allowed_tokens || []);
      if (hits.length) { note(`not spoken, scaffolding (${hits.join(", ")}) in ${key || "a text"}`); return; }
      text = P.standIn(text, data.token_fallbacks || {});
    }
    const it = { text, source, key };
    if (hold) { it.hold = hold; held = it; video.pause(); }
    queue.push(it);
    startNext();
  }
  function cut(list) {
    const dropped = queue.filter(i => list.includes(i.source));
    queue = queue.filter(i => !list.includes(i.source));
    dropped.forEach(release);
    if (!cur || !list.includes(cur.source)) return;
    const it = cur;
    it.to = clip();
    it.cut = true;
    cur = null;
    if (DESCRIBES.includes(it.source)) emit("speak", null);
    logItem(it, "cut");
    if (heldForGap && it.source === "gap") { heldForGap = null; video.play(); }
    release(it);
    if (synth && it.source !== "cue") synth.cancel();
    setTimeout(startNext, 0);
  }

  // voices: the system's, an English one first; none installed is said on the page, and nothing is spoken
  function loadVoices() {
    voices = synth ? synth.getVoices() : [];
    const sel = $("voice");
    sel.replaceChildren(...voices.map(v => {
      const o = document.createElement("option");
      o.value = v.voiceURI;
      o.textContent = `${v.name} (${v.lang})`;
      return o;
    }));
    const pick = voices.find(v => v.voiceURI === voice?.voiceURI) || voices.find(v => v.default && v.lang.startsWith("en"))
      || voices.find(v => v.lang.startsWith("en")) || voices[0] || null;
    setVoiceAndRate(pick, rate);
    if (voice) sel.value = voice.voiceURI;
    sel.disabled = !voices.length;
    $("no-voices").hidden = voices.length > 0;
  }
  synth?.addEventListener?.("voiceschanged", loadVoices);
  loadVoices();
  if (!voices.length) setTimeout(loadVoices, 1500); // some engines list their voices only after a moment
  $("voice").addEventListener("change", e => setVoiceAndRate(voices.find(v => v.voiceURI === e.target.value) || voice, rate));
  $("rate").addEventListener("input", () => {
    setVoiceAndRate(voice, Number($("rate").value));
    $("rate-value").textContent = `${rate.toFixed(1)}×`;
  });

  const pacing = () => ($("pace-wait").getAttribute("aria-pressed") === "true" && data.kind === "evt" ? "wait" : "recorded");
  for (const b of [$("pace-recorded"), $("pace-wait")]) b.addEventListener("click", () => {
    if (b.disabled) return; // a movie: Wait at boxes is off, with its reason
    for (const x of [$("pace-recorded"), $("pace-wait")]) x.setAttribute("aria-pressed", String(x === b));
  });

  // one schedule event: the speech by the mod's rules (listen-plan.js's speechOf, which the estimate shares), then
  // what only the room does: wait at a box, hold a movie while its gap text runs over
  function fire(e) {
    hear(R.heardIdOf(e, entries));
    if (e.kind === "describe") {
      const again = described.has(e.key);
      described.add(e.key);
      if (spokenByA === e.key) { spokenByA = null; return; } // A just spoke it
      if (again) return; // already played in this pass (A's hold, or a jump back to just before it)
    }
    if (P.speechOf(e, { sw, entries, byKey, named, say, cut })) return;
    if (e.kind === "voice-end") {
      // after A, a line before the one it jumped to is behind us: its voice may end after the jump's target time
      // (the lead), and waiting there again would send A back to the same seek for ever
      if (pacing() === "wait" && !(jumped && byKey.get(e.key).t < jumped.line.t)) {
        video.pause();
        waiting = e.key;
        $("box").textContent = WAIT_TEXT;
      }
    } else if (e.kind === "gap-end") {
      if (sw.movie_pause_for_overflow && cur && cur.source === "gap" && cur.key === e.key) {
        heldForGap = e.key;
        video.pause();
      }
    }
  }

  // A (Enter): stop everything the mod is saying; in an in-engine scene, on to the next box
  // open the next box: seek to its start less the lead and play (spoke: the description A already spoke or cut)
  function moveTo(next, spoke) {
    waiting = null;
    spokenByA = spoke || null;
    if (next) {
      jumped = { line: next, to: Math.max(0, P.clipOf(data, next.t) - model.next_line_lead_s.value) };
      ownSeeks++;
      video.currentTime = jumped.to;
    }
    video.play();
  }
  // Where a description plays (description_placement): A holds its press while the description speaks (the mod's
  // PressWait, #1413, unverified), then opens the box; a second A cuts the description and opens it at once. In
  // as-recorded pacing the video holds at the box instead (a "describe" event), and A during that hold opens the box.
  function nextBox() {
    const pending = opening, live = held && typeof held.hold !== "function" ? held.key : null;
    opening = null;
    cut(P.ALL);
    if (data.kind !== "evt") return;
    if (pending) { moveTo(pending.next, pending.key); return; }
    const from = waiting ? byKey.get(waiting) : P.openLine(data, clip());
    const after = from ? from.t : data.clip_start + clip();
    const next = P.byTime(data.lines).find(l => l.t > after) || null;
    let h = P.holdOnA(sw, entries, from, next, described);
    if (h && h.key === live) h = null; // it was already speaking: this press cuts it
    if (!h) { moveTo(next, live); return; }
    const op = { next, key: h.key };
    opening = op;
    described.add(h.key);
    hear(R.idOf(entries, h.key));
    video.pause();
    if (h.cue && sw.cue_sound !== "off") say("", "cue", h.key);
    say(h.text, "description", h.key, () => { if (opening !== op) return; opening = null; moveTo(next, h.key); });
    $("box").textContent = "holding A: the description plays, then the next box (A again skips it)";
  }

  // a scrub, Space or F during A's hold ends the hold: the description runs on, but opens nothing when it ends
  function abandonHold() {
    if (!opening) return;
    opening = null;
    if (waiting) $("box").textContent = WAIT_TEXT;
  }

  // F (R3): the description in effect at the open box; a second press repeats it
  function detail() {
    // a movie's recap is read after the movie's end (the clock is past room.end)
    const recap = P.recapAfter(data, entries, clip());
    if (recap) {
      hear(R.idOf(entries, recap.key));
      cut(["description"]);
      for (const text of P.fTexts(recap, sw)) say(text, "description", recap.key);
      return;
    }
    if (data.kind === "movie") {
      if (!sw.movie_f_reads_gap) { note("F: nothing during a movie (switch off)"); return; }
      const g = P.gapAt(data, entries, clip());
      if (!g) { note("F: no gap text yet"); return; }
      hear(g.id || P.keyOf(g));
      cut(["description"]);
      say(g.brief, "description", P.keyOf(g));
      return;
    }
    const d = P.inEffect(data, entries, clip());
    if (!d) { note("F: no description in effect at this box"); return; }
    hear(R.idOf(entries, d.key));
    abandonHold();
    cut(["description"]);
    for (const text of P.fTexts(d, sw)) say(text, "description", d.key);
  }

  const typing = t => t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement
    || (t instanceof HTMLInputElement && !["range", "checkbox", "radio"].includes(t.type));
  const pressable = t => t instanceof HTMLButtonElement || t instanceof HTMLAnchorElement
    || (t instanceof HTMLInputElement && (t.type === "checkbox" || t.type === "radio"));
  document.addEventListener("keydown", e => {
    if (e.ctrlKey || e.altKey || e.metaKey || e.repeat || typing(e.target)) return;
    const k = e.key.toLowerCase();
    if (k === "f") { e.preventDefault(); detail(); }
    else if (k === "a" || (k === "enter" && !pressable(e.target))) { e.preventDefault(); nextBox(); }
    else if (k === " " && !pressable(e.target)) {
      e.preventDefault();
      abandonHold();
      if (video.paused) { waiting = null; video.play(); } else video.pause();
    }
    else if (k === "u") { const u = document.querySelector("#toast.show .undo"); if (u) { e.preventDefault(); u.click(); } }
  }, true);

  function pollPad() {
    const pads = navigator.getGamepads ? [...navigator.getGamepads()] : [];
    for (const p of pads) {
      if (!p) continue;
      for (const [i, act] of [[0, nextBox], [11, detail]]) { // the standard mapping: 0 is A, 11 is R3
        const id = `${p.index}:${i}`, down = !!p.buttons[i]?.pressed;
        if (down && !padDown.get(id)) act();
        padDown.set(id, down);
      }
    }
  }

  // One resync per seek. A seek moves currentTime at once but its "seeking" event comes later, so a tick in between
  // must not fire every event the jump skipped: it resyncs on video.seeking, and the late event is then ignored
  // (until "seeked"), or it would resync a second time after playback had moved on and drop events at the target.
  let seekSeen = false;
  video.addEventListener("seeking", () => { if (!seekSeen) resync = true; });
  // any seek but A's own ends A's jump (counted, not compared by time: a "seeking" event may come late, see above)
  video.addEventListener("seeking", () => { if (ownSeeks > 0) ownSeeks--; else { jumped = null; spokenByA = null; abandonHold(); waiting = null; } }); // a scrub ends the wait at a box
  video.addEventListener("seeked", () => { seekSeen = false; });
  video.addEventListener("ended", () => { passDone = true; emit("pass"); });
  function tick() {
    const now = clip();
    if (jumped && now < jumped.to - 0.05) jumped = null; // back before A's target: the lines before it are ahead again
    if (resync || video.seeking) {
      if (video.seeking) seekSeen = true;
      resync = false;
      // back off 1 ms so an event exactly at the new time still fires; enough, as events lead by 0.3 s and a tick is
      // ~16 ms, so no event sits within 1 ms of a time that another event or tick already passed
      last = now - RESYNC_BACKOFF;
      if (now < firstOpen) { named.clear(); named.last = null; }
      // a description ahead of the new position plays again (0.05 s of slack: A's own jump back lands on its event)
      for (const ev of events) if (ev.kind === "describe" && ev.at > now + 0.05) described.delete(ev.key);
      if (now < 0.2) described.clear();
      if (now < 0.2) { measured.length = 0; if (passDone) { passDone = false; emit("rate"); } }
    } else if (!video.paused && now > last) {
      for (const e of events) if (e.at > last && e.at <= now) fire(e);
      last = now;
    }
    $("clock").textContent = `${R.mss(now)} / ${R.mss(P.clipOf(data, data.end))}`;
    if (!waiting && !opening) {
      const open = P.openLine(data, now);
      $("box").textContent = open ? `box open: line ${open.order}${open.speaker ? `, ${open.speaker}` : ""}` : "";
    }
    pollPad();
    emit("tick", now);
    requestAnimationFrame(tick);
  }

  // the switches: every undecided value of the player model, with its source; and, for comparing, where a
  // description plays (decided: on demand, but switchable here, for this visit only, never saved)
  for (const [k, e] of Object.entries(model)) {
    if (e.decided && k !== "description_placement" && k !== "verbosity") continue; // these two: this visit only
    const label = document.createElement("label");
    let input;
    if (typeof e.value === "boolean") {
      input = document.createElement("input");
      input.type = "checkbox";
      input.checked = sw[k];
      label.className = "check";
      label.append(input, ` ${e.label}`);
    } else if (e.choices) {
      input = document.createElement("select");
      for (const c of e.choices) {
        const o = document.createElement("option");
        o.value = c;
        o.textContent = c;
        if (k === "cue_sound" && c === "cue folder" && !data.cues.length) {
          o.disabled = true;
          o.textContent = "cue folder (start fleet-review with --cues)";
        }
        input.appendChild(o);
      }
      input.value = sw[k];
      label.append(`${e.label} `, input);
    } else {
      input = document.createElement("input");
      input.type = "number";
      input.step = "any";
      input.value = sw[k];
      label.append(`${e.label} `, input);
    }
    input.id = `sw-${k}`;
    const src = document.createElement("small");
    src.className = "source";
    src.textContent = e.source;
    label.appendChild(src);
    input.addEventListener("change", () => {
      const v = input.type === "checkbox" ? input.checked : input.type === "number" ? Number(input.value) : input.value;
      if (input.type === "number" && !Number.isFinite(v)) return;
      sw[k] = v;
      const keep = {};
      for (const [n, x] of Object.entries(sw)) if (!model[n].decided && x !== model[n].value) keep[n] = x;
      localStorage.setItem(LISTEN_SWITCHES, JSON.stringify(keep));
      rebuild();
    });
    $("switches").appendChild(label);
  }

  const choices = $("switches").closest("details")?.querySelector("summary");
  if (choices) choices.textContent = `The mod's open choices (${$("switches").children.length})`;

  // unplaced lines: no time, so not on the timeline; a click speaks them as the mod would read them (the heading is
  // the page's "Not placed": the list itself is the count)
  for (const u of data.unplaced) {
    const li = document.createElement("li"), b = document.createElement("button"), span = document.createElement("span");
    const text = P.unplacedText(u, data.table);
    b.textContent = "Speak";
    b.addEventListener("click", () => say(text, "reading", P.keyOf(u)));
    span.textContent = ` line ${u.order}: ${text}`;
    li.append(b, span);
    $("unplaced").appendChild(li);
  }
  $("unplaced-sec").hidden = !data.unplaced.length; // show only what's needed: no heading over an empty list

  window.ListenRoom = {
    data, sw, pacing, clip, say, cut, nextBox, detail, sources,
    entries: () => entries,
    speaking: () => speaking,
    setSource(which, e) { sources[which] = e; if (speaking === which) { entries = e; rebuild(); } },
    speakFrom(which) { if (sources[which]) { speaking = which; entries = sources[which]; rebuild(); emit("hearing", which); } },
    heard: () => new Set(heard),
    countCol: () => countCol,
    setCountCol(c) { countCol = c; },
    log: () => logged.map(r => ({ ...r })),
    openLine: () => P.openLine(data, clip()),
    spans: () => measured.filter(i => i.to !== undefined).map(({ rec, ...s }) => s),
    passDone: () => passDone,
    samples: () => samples.slice(),
    cps: () => P.rateOf(samples) ?? data.cps,
    voiceName: () => (voice ? voice.name : ""),
    rate: () => rate,
    hasVoices: () => voices.length > 0,
    on(name, f) { listeners[name].push(f); },
  };
  rebuild();
  sec.dataset.ready = "1";
  document.dispatchEvent(new Event("listen-ready"));
  requestAnimationFrame(tick);
}

listenRoom();
