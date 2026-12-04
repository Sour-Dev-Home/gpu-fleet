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
  const entryOf = (entries, key) => entries.lines.find(e => keyOf(e) === key) || null;
  // without names.json nobody is named: say nothing (the box's cue still plays; the log shows the line key)
  const readingText = line => line.speaker || "";
  function unplacedText(u, table) {
    if (u.text == null) return table ? "(no text in the script table)" : "(script table not loaded)";
    return u.speaker ? `${u.speaker}: ${u.text}` : u.text;
  }

  const RANK = { close: 0, "gap-end": 1, "voice-end": 2, summary: 3, open: 4, gap: 5, describe: 6 };
  const clipOf = (room, abs) => abs - room.clip_start;
  function schedule(room, entries, sw) {
    const c = abs => clipOf(room, abs), zero = c(room.start); // the scene's start, in clip seconds
    const has = new Set(entries.lines.map(keyOf));
    const ev = [];
    if (room.kind === "evt") {
      const lines = byTime(room.lines);
      lines.forEach((l, i) => {
        const k = keyOf(l);
        ev.push({ at: c(l.t), kind: "open", key: k, entry: has.has(k) });
        ev.push({ at: c(l.end), kind: "voice-end", key: k });
        // the recording does not mark box closes: the next line's start, the latest a box can close
        ev.push({ at: c(i + 1 < lines.length ? lines[i + 1].t : room.end), kind: "close", key: k });
      });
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
      q.say(q.entries.summary.brief, "summary", "summary", e.hold || null);
    } else if (e.kind === "gap") {
      q.say(entryOf(q.entries, e.key)?.brief, "gap", e.key);
    } else if (e.kind === "describe") {
      const text = entryOf(q.entries, e.key)?.brief;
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
    if (!e || !e.brief || (done && done.has(keyOf(line)))) return null;
    return { key: keyOf(line), cue: sw.description_placement === "before the box", text: e.brief };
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
    for (const e of schedule(room, entries, sw)) {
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
    inEffect, gapAt, fTexts, voiceSpans, warn, speechOf, holdOnA, simulate, rateOf, settingsText,
  };
})(globalThis);
