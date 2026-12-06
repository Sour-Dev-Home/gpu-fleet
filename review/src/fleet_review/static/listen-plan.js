// What the mod would say in one scene, and when (ADR 0054). Pure functions over the room's payload: listen.js runs
// the schedule against the video; listen-strip.js draws the estimate; review/tools/js-check.mjs tests them in Node.
// Times in a schedule are clip seconds: the clip starts at clip_start, the scene's start snapped down to the
// preview proxy's 0.5 s grid (ADR 0056), so clip time = source seconds - clip_start. Movie at/gap/firstLineAt are
// seconds from the scene's start, so in clip seconds they are later by start - clip_start.
"use strict";
(function (root) {
  const ALL = ["reading", "description", "summary", "gap", "cue"];
  const keyOf = x => `${x.event}:${x.order}`;
  const chars = s => [...s].length;
  const byTime = lines => [...lines].sort((a, b) => a.t - b.t || a.order - b.order);
  const emptyEntries = () => ({ summary: { brief: "", full: "" }, lines: [] });

  // the spoken texts: the doc's groups (with at, gap and shots), texts from the corrections when given
  function entriesOf(doc, corrected) {
    const texts = corrected || doc;
    const by = new Map(texts.lines.map(e => [keyOf(e), e]));
    return {
      summary: { brief: texts.summary.brief, full: texts.summary.full },
      lines: doc.lines.map(e => {
        const t = by.get(keyOf(e)) || e;
        const out = { event: e.event, order: e.order, brief: t.brief, full: t.full, shots: e.shots || [] };
        if (e.at !== undefined) { out.at = e.at; out.gap = e.gap; }
        return out;
      }),
    };
  }
  // a typed entry is found by its id ("orientation", "box:demo_002:3") or, for a box or choice, by its line's key
  const entryOf = (entries, key) => entries.lines.find(e => e.id === key || keyOf(e) === key) || null;
  // without names.json nobody is named: say nothing (the box's cue still plays; the log shows the line key)
  const readingText = line => line.speaker || "";
  function unplacedText(u, table) {
    if (u.text == null) return table ? "(no text in the script table)" : "(script table not loaded)";
    return u.speaker ? `${u.speaker}: ${u.text}` : u.text;
  }

  const RANK = { close: 0, "gap-end": 1, "voice-end": 2, summary: 3, open: 4, gap: 5, describe: 6 };
  const clipOf = (room, abs) => abs - room.clip_start;
  // a box's open, the end of its voice and its close; withCue says whether a cue plays as the box opens
  function lineEvents(room, withCue) {
    const c = abs => clipOf(room, abs), ev = [], lines = byTime(room.lines);
    lines.forEach((l, i) => {
      const k = keyOf(l);
      ev.push({ at: c(l.t), kind: "open", key: k, entry: withCue(k) });
      ev.push({ at: c(l.end), kind: "voice-end", key: k });
      // the recording does not mark box closes: the next line's start, the latest a box can close
      ev.push({ at: c(i + 1 < lines.length ? lines[i + 1].t : room.end), kind: "close", key: k });
    });
    return ev;
  }
  function schedule(room, entries, sw) {
    const c = abs => clipOf(room, abs), zero = c(room.start); // the scene's start, in clip seconds
    const has = new Set(entries.lines.map(keyOf));
    const ev = [];
    if (room.kind === "evt") {
      const lines = byTime(room.lines);
      ev.push(...lineEvents(room, k => has.has(k)));
      // Where a box's description plays (ADR 0055, amended 2026-12-04). "describe" events hold the video until the
      // description ends: at the box's start less the lead (before the box), at the next box's start less the lead,
      // or at the last voice's end (after the box). "reading pause" is a "gap" event in the pause before the box.
      // "on demand (F)" has none: the description is the player's to ask for (F).
      const place = sw.description_placement, lead = Number(sw.next_line_lead_s) || 0;
      lines.forEach((l, i) => {
        const k = keyOf(l), next = lines[i + 1];
        if (!has.has(k) || !entryOf(entries, k).brief) return;
        if (place === "before the box")
          ev.push({ at: Math.max(0, c(l.t) - lead), kind: "describe", key: k, cue: true });
        else if (place === "reading pause")
          ev.push({ at: i ? c(lines[i - 1].end) : zero, kind: "gap", key: k });
        else if (place === "after the box")
          ev.push({ at: next ? Math.max(0, c(next.t) - lead) : c(l.end), kind: "describe", key: k, cue: false });
      });
      if (entries.summary.brief) {
        const before = sw.summary_when === "before line 1";
        // a few tenths in, past the fade from black, so a player with some sight sees the scene (never past line 1)
        const delay = Math.max(0, Number(sw.summary_delay_s) || 0);
        const at = !lines.length ? zero : before ? Math.min(zero + delay, c(lines[0].t)) : c(lines[0].end);
        // before line 1 the mod waits for the summary (mod#1424, unverified): the video holds until it ends
        ev.push({ at, kind: "summary", key: "summary", hold: before && lines.length > 0 });
      }
    } else {
      if (entries.summary.brief) ev.push({ at: zero, kind: "summary", key: "summary" });
      if (sw.movie_gap_text_auto)
        for (const e of entries.lines)
          if (e.at !== undefined && e.brief) {
            ev.push({ at: zero + e.at, kind: "gap", key: keyOf(e) });
            ev.push({ at: zero + e.at + e.gap, kind: "gap-end", key: keyOf(e) });
          }
    }
    return ev.sort((a, b) => a.at - b.at || RANK[a.kind] - RANK[b.kind]);
  }

  // ---- typed entries (pass2-v2; spec 2026-12-04 section 9, ADR 0066) ----
  const LEVEL = { off: 0, essential: 1, every: 2, full: 3 };
  // the typed entries the room speaks: the doc's (code-owned) entries with texts from the corrections when given
  function typedOf(doc, corrected) {
    const by = new Map(((corrected && corrected.entries) || []).map(e => [e.id, e]));
    return doc.entries.map(e => {
      const t = by.get(e.id) || e;
      const key = e.event !== undefined ? `${e.event}:${e.order}` : undefined;
      return { ...e, key, brief: t.brief, full: t.full, importance: t.importance ?? e.importance };
    });
  }
  const historyOf = entries => [...entries].sort((a, b) => a.seq - b.seq);
  // auto: plays by itself; cue: the cue, then F reads it; none: silent at this verbosity (ADR 0066)
  function audible(e, sw) {
    const level = LEVEL[sw.verbosity] ?? 1;
    if (level === 0 || !spoken(e, sw)) return "none";
    if (level >= 2 || e.importance === "essential") return "auto";
    return "cue";
  }
  // what the room says of an entry: at verbosity full a typed entry's full text (brief when full is empty), else the
  // brief (spec 2026-12-04 section 9: "full = full text")
  function spoken(e, sw) {
    if (!e) return undefined;
    return e.type && sw.verbosity === "full" ? e.full || e.brief : e.brief;
  }
  // the typed entries in the shape the rest of this file reads (summary and lines; entryOf finds an entry by id
  // or, for a box or choice, by its line's key), with the typed list kept for scheduleTyped
  function entriesFromTyped(typed) {
    const sorted = historyOf(typed);
    const head = sorted.find(e => e.type === "orientation" || e.type === "card");
    const lines = sorted.map(e => {
      const at = e.key ? e.key.lastIndexOf(":") : -1;
      const out = {
        id: e.id, type: e.type, brief: e.brief, full: e.full, shots: e.shots || [], importance: e.importance,
        event: e.event !== undefined ? e.event : at > 0 ? e.key.slice(0, at) : undefined,
        order: e.order !== undefined ? e.order : at > 0 ? Number(e.key.slice(at + 1)) : undefined,
      };
      if (e.type === "silent" && e.at !== undefined) { out.at = e.at; out.gap = e.gap ?? e.room; }
      return out;
    });
    return { summary: { brief: head ? head.brief : "", full: head ? head.full : "" }, lines, typed: sorted };
  }
  const isV2 = doc => !!doc && doc.schema === "pass2-v2";
  // the spoken texts of either schema, in the shape the room runs
  const sourceOf = (doc, corrected) => (isV2(doc) ? entriesFromTyped(typedOf(doc, corrected)) : entriesOf(doc, corrected));
  function scheduleTyped(room, entries, sw) {
    const c = abs => clipOf(room, abs), zero = c(room.start), ev = [];
    const lines = byTime(room.lines), byKey = new Map(lines.map(l => [keyOf(l), l]));
    // a detail box only cues as it opens (F reads it); the cue is the box's, so a held or choice entry has none here
    // (an entry that would play held but for essential_plays_held being off gets the cue too, so it is never silent)
    const cued = new Set(entries.filter(e => e.type === "box"
      && (audible(e, sw) === "cue" || (audible(e, sw) === "auto" && !sw.essential_plays_held))).map(e => e.key));
    if (room.kind === "evt") ev.push(...lineEvents(room, k => cued.has(k)));
    for (const e of entries) {
      const how = audible(e, sw);
      if (how === "none") continue;
      if (e.type === "orientation" || e.type === "card") {
        // before line 1 the orientation starts a few tenths in, past the fade from black, never past line 1's start
        const before = sw.summary_when === "before line 1" || !lines.length;
        const delay = Math.max(0, Number(sw.summary_delay_s) || 0);
        const at = e.type === "card" ? zero : !lines.length ? zero : before ? Math.min(zero + delay, c(lines[0].t)) : c(lines[0].end);
        ev.push({ at, kind: "summary", key: e.id });
      } else if ((e.type === "box" || e.type === "choice") && byKey.has(e.key)) {
        const l = byKey.get(e.key);
        if (e.type === "choice") ev.push({ at: c(l.t), kind: "describe", key: e.id, cue: true });
        else if (how === "auto" && sw.essential_plays_held) ev.push({ at: c(l.end), kind: "describe", key: e.id, cue: true });
      } else if (e.type === "silent") {
        const base = room.kind === "movie" ? zero + e.at
          : e.after && byKey.has(e.after) ? c(byKey.get(e.after).end) + e.offset : zero + (e.offset || 0);
        if (how === "auto" && Number.isFinite(base) && Number.isFinite(e.room)) {
          ev.push({ at: base, kind: "gap", key: e.id });
          ev.push({ at: base + e.room, kind: "gap-end", key: e.id });
        }
      }
    }
    return ev.sort((a, b) => a.at - b.at || RANK[a.kind] - RANK[b.kind]);
  }
  // a movie's recap, read by F once the clock is past the movie's end
  function recapAfter(room, entries, clip) {
    if (room.kind !== "movie" || !entries.typed || clip < clipOf(room, room.end) - 0.05) return null;
    const r = entries.typed.find(e => e.type === "recap" && e.brief);
    return r ? { key: r.id, brief: r.brief, full: r.full } : null;
  }
  // the scaffolding codes found in a string meant to be spoken (spec rule 6.6); a placeholder mark the boxes
  // themselves show (marks, e.g. "???") is allowed
  // The exact allowed tokens of scaffolding.json (e.g. the hero's name placeholder) are stripped before the patterns apply.
  // A scaffolding.json pattern (Python syntax) as a Unicode RegExp source: Python's \w, \b and \d are Unicode, JS's
  // are ASCII even with the u flag, so they become property classes and lookarounds (final review M2: "Ténull" is
  // one word to Python, so no placeholder; ASCII \b found "null" in it).
  const WORD = "\\p{L}\\p{N}_";
  function unicodeSource(pattern) {
    let out = "", inClass = false;
    for (let i = 0; i < pattern.length; i++) {
      const ch = pattern[i];
      if (ch === "\\" && i + 1 < pattern.length) {
        const nx = pattern[++i];
        if (nx === "w") out += inClass ? WORD : `[${WORD}]`;
        else if (nx === "d") out += "\\p{Nd}";
        else if (nx === "b" && !inClass) out += `(?:(?<=[${WORD}])(?![${WORD}])|(?<![${WORD}])(?=[${WORD}]))`;
        else out += "\\" + nx;
        continue;
      }
      if (ch === "[" && !inClass) inClass = true;
      else if (ch === "]" && inClass) inClass = false;
      out += ch;
    }
    return out;
  }
  function guard(text, patterns, marks, allowed = []) {
    const hits = new Set();
    let s = String(text);
    for (const tok of allowed) s = s.split(tok).join(" ");
    for (const p of patterns) {
      const rx = new RegExp(unicodeSource(p.pattern), p.flags && p.flags.includes("i") ? "giu" : "gu");
      for (const m of s.matchAll(rx)) if (!(p.code === "placeholder" && marks.includes(m[0]))) hits.add(p.code);
    }
    return [...hits].sort();
  }
  // the mod replaces an allowed token with the player's name, or its fallback word when none was typed; the room
  // speaks the fallback (scaffolding.json token_fallbacks), sentence-cased at the start or after . ! ? and whitespace
  const standIn = (text, fallbacks = {}) => Object.entries(fallbacks).reduce((s, [tok, word]) => {
    const cap = word.charAt(0).toUpperCase() + word.slice(1);
    return s.split(tok).reduce((out, part, i) => (i === 0 ? part : out + (/(^|[.!?]\s+)$/.test(out) ? cap : word) + part), "");
  }, String(text));

  function openLine(room, clip) {
    let open = null;
    for (const l of byTime(room.lines)) if (clipOf(room, l.t) <= clip) open = l;
    return clip <= clipOf(room, room.end) ? open : null;
  }
  function inEffect(room, entries, clip) {
    const open = openLine(room, clip);
    if (!open) return null;
    for (const l of byTime(room.lines).filter(x => x.t <= open.t).reverse()) {
      const e = entryOf(entries, keyOf(l));
      if (e) return { key: keyOf(l), brief: e.brief, full: e.full };
    }
    return null;
  }
  // a movie's latest gap text started by clip (its at counts from the scene's start)
  function gapAt(room, entries, clip) {
    const zero = clipOf(room, room.start);
    let g = null;
    for (const e of entries.lines) if (e.at !== undefined && zero + e.at <= clip && (!g || e.at >= g.at)) g = e;
    return g;
  }
  function fTexts(d, sw) {
    const pick = sw.f_first_text === "full" ? [d.full] : sw.f_first_text === "brief then full" ? [d.brief, d.full] : [d.brief];
    return pick.filter(Boolean);
  }
  const voiceSpans = room =>
    byTime(room.lines).map(l => ({ from: clipOf(room, l.t), to: clipOf(room, l.end), key: keyOf(l) }));

  // a span is in the warning colour when it was cut or runs over a voice; the name said as a box opens and the
  // cue sit on the voice by design
  function warn(spans, voices) {
    for (const s of spans) {
      s.overVoice = s.source !== "reading" && s.source !== "cue" && !s.hold && voices.some(v => s.from < v.to && s.to > v.from);
      s.warn = !!s.cut || s.overVoice;
    }
    return spans;
  }

  // What one schedule event says or cuts, by the mod's rules: the one step simulate() (the estimate) and listen.js
  // (the room) share. q = {sw, entries, byKey (room lines by key), named (speakers named so far),
  // say(text, source, key), cut(sources)}. Returns false for the kinds only the room acts on (voice-end, gap-end).
  function speechOf(e, q) {
    const { sw } = q;
    if (e.kind === "open") {
      const line = q.byKey.get(e.key), who = line.speaker || e.key;
      // before the box the cue already played ahead of the description, so the box's opening has none
      const cue = e.entry && sw.cue_sound !== "off" && sw.description_placement !== "before the box";
      // mod #1408: a voiced scene names each speaker the first time they talk; an unvoiced scene names the speaker
      // only when it changes (q.named.last; a box closing is not a change); the switch names every box
      const name = sw.voiced_name_every_box || (line.voiced === false ? who !== q.named.last : !q.named.has(who));
      q.named.add(who);
      q.named.last = who;
      if (cue && sw.cue_order === "before the name") q.say("", "cue", e.key);
      if (name) q.say(readingText(line), "reading", e.key);
      if (cue && sw.cue_order === "after the name") q.say("", "cue", e.key);
    } else if (e.kind === "close") {
      const list = [];
      if (sw.window_close_stops_reading) list.push("reading");
      if (sw.window_close_stops_descriptions) list.push("description", "summary");
      if (list.length) q.cut(list);
    } else if (e.kind === "summary") {
      if (sw.summary_mode === "interrupt") q.cut(ALL);
      // a typed orientation is an entry of its own (found by id); it holds the video before line 1 as the v1 summary does
      const typed = entryOf(q.entries, e.key);
      const hold = e.hold !== undefined ? e.hold
        : !!typed && typed.type === "orientation" && sw.summary_when === "before line 1" && q.byKey.size > 0;
      q.say(spoken(typed || q.entries.summary, sw), "summary", e.key, hold || null);
    } else if (e.kind === "gap") {
      q.say(spoken(entryOf(q.entries, e.key), sw), "gap", e.key);
    } else if (e.kind === "describe") {
      const text = spoken(entryOf(q.entries, e.key), sw);
      if (!text) return true;
      if (e.cue && sw.cue_sound !== "off") q.say("", "cue", e.key);
      q.say(text, "description", e.key, true); // true: the video is held until this ends
    } else return false;
    return true;
  }

  // What A speaks before it moves on, holding the press (mod #1413 PressWait, unverified): before the box, the next
  // box's description (after the cue); after the box, the box A was pressed on. from/next are room lines or null.
  // done: the keys already described in this pass (a description plays once; none is held again)
  function holdOnA(sw, entries, from, next, done) {
    const line = sw.description_placement === "before the box" ? next
      : sw.description_placement === "after the box" ? from : null;
    const e = line && entryOf(entries, keyOf(line));
    if (!e || !spoken(e, sw) || (done && done.has(keyOf(line)))) return null;
    return { key: keyOf(line), cue: sw.description_placement === "before the box", text: spoken(e, sw) };
  }

  // the estimate before a first play: the schedule run through one queue, as recorded, at cps characters a second
  function simulate(room, entries, sw, cps) {
    const out = [];
    let queue = [], cur = null;
    const seconds = it => (it.source === "cue" ? (Number(sw.cue_tone_ms) || 120) / 1000 : chars(it.text) / cps);
    const begin = (it, at) => { cur = { ...it, from: at, to: at + seconds(it), cut: false }; out.push(cur); };
    const run = t => {
      for (;;) {
        if (cur && cur.to <= t) {
          const end = cur.to;
          cur = null;
          if (queue.length) begin(queue.shift(), end);
          continue;
        }
        if (!cur && queue.length) { begin(queue.shift(), t); continue; }
        return;
      }
    };
    let now = 0;
    const q = {
      sw, entries, named: new Set(), byKey: new Map(room.lines.map(l => [keyOf(l), l])),
      say(text, source, key, hold) {
        if (source !== "cue" && !text) return;
        queue.push({ text, source, key, hold: !!hold });
        run(now);
      },
      // a held description is not cut by a close: the video waits for it, so the close comes after it
      cut(list) {
        queue = queue.filter(i => i.hold || !list.includes(i.source));
        if (cur && !cur.hold && list.includes(cur.source)) { cur.to = now; cur.cut = true; cur = null; run(now); }
      },
    };
    // e.at is clip time; the clip stands still while a held description plays, so real time = clip time + shift
    let shift = 0;
    for (const e of entries.typed ? scheduleTyped(room, entries.typed, sw) : schedule(room, entries, sw)) {
      let t = e.at + shift;
      for (;;) {
        run(t);
        if (!(cur && cur.hold && cur.to > t)) break;
        shift += cur.to - cur.from;
        t = e.at + shift;
      }
      now = t;
      speechOf(e, q);
    }
    run(Infinity);
    return warn(out, voiceSpans(room));
  }

  // "Spoken, in order" (ADR 0083): one row per text the mod says, from spans (simulate's or the measured ones, run
  // through warn), with a pill: ok, "talks over line N" or "cut off" (bad), and "F only" for a detail box that only
  // cues and waits for F. The cue sounds have no text and no row.
  function spokenRows(room, entries, sw, spans) {
    const voices = voiceSpans(room), rows = [];
    for (const s of spans) {
      if (s.source === "cue") continue;
      const v = s.overVoice ? voices.find(x => s.from < x.to && s.to > x.from) : null;
      const pill = s.cut ? { kind: "bad", text: "cut off" }
        : v ? { kind: "bad", text: `talks over line ${v.key.split(":").pop()}` } : { kind: "ok", text: "ok" };
      rows.push({ at: s.from, type: s.source, text: s.text, pill });
    }
    const byKey = new Map(room.lines.map(l => [keyOf(l), l]));
    for (const e of entries.typed || []) {
      if (e.type !== "box" || audible(e, sw) !== "cue" || !byKey.has(e.key)) continue;
      rows.push({ at: clipOf(room, byKey.get(e.key).t), type: "box", text: spoken(e, sw), pill: { kind: "plain", text: "F only" } });
    }
    return rows.sort((a, b) => a.at - b.at);
  }

  function rateOf(samples) {
    const c = samples.reduce((a, s) => a + s.chars, 0), t = samples.reduce((a, s) => a + s.seconds, 0);
    return t > 0 ? c / t : null;
  }

  function settingsText(model, sw, extra) {
    const parts = Object.entries(model)
      .filter(([, e]) => !e.decided)
      .map(([k, e]) => `${k} = ${sw[k]}${sw[k] === e.value ? "" : ` (default ${e.value})`}`);
    return `Listening room settings (player model, ADR 0054). Switches: ${parts.join("; ")}. ` +
      `Pacing: ${extra.pacing === "wait" ? "wait at boxes" : "as recorded"}. ` +
      `Speech: ${extra.voice || "no voice"} at rate ${Number(extra.rate).toFixed(1)}; ${extra.measured}.`;
  }

  root.ListenPlan = {
    ALL, keyOf, chars, byTime, emptyEntries, entriesOf, entryOf, readingText, unplacedText, clipOf, schedule, openLine,
    inEffect, gapAt, fTexts, voiceSpans, warn, speechOf, holdOnA, simulate, spokenRows, rateOf, settingsText,
    typedOf, scheduleTyped, audible, historyOf, entriesFromTyped, recapAfter, guard, standIn, isV2, sourceOf,
  };
})(globalThis);
