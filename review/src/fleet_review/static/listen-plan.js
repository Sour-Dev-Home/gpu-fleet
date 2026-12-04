// What the mod would say in one scene, and when (ADR 0054). Pure functions over the room's payload: listen.js runs
// the schedule against the video; listen-strip.js draws the estimate; review/tools/js-check.mjs tests them in Node.
// Times in a schedule are clip seconds (the clip starts at the scene's start).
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
  const readingText = line => line.speaker || `line ${line.order}`;
  function unplacedText(u, table) {
    if (u.text == null) return table ? "(no text in the script table)" : "(script table not loaded)";
    return u.speaker ? `${u.speaker}: ${u.text}` : u.text;
  }

  const RANK = { close: 0, "gap-end": 1, "voice-end": 2, summary: 3, open: 4, gap: 5 };
  function schedule(room, entries, sw) {
    const c = abs => abs - room.start;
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
      if (entries.summary.brief) {
        const at = sw.summary_when === "before line 1" || !lines.length ? 0 : c(lines[0].end);
        ev.push({ at, kind: "summary", key: "summary" });
      }
    } else {
      if (entries.summary.brief) ev.push({ at: 0, kind: "summary", key: "summary" });
      if (sw.movie_gap_text_auto)
        for (const e of entries.lines)
          if (e.at !== undefined && e.brief) {
            ev.push({ at: e.at, kind: "gap", key: keyOf(e) });
            ev.push({ at: e.at + e.gap, kind: "gap-end", key: keyOf(e) });
          }
    }
    return ev.sort((a, b) => a.at - b.at || RANK[a.kind] - RANK[b.kind]);
  }

  function openLine(room, clip) {
    let open = null;
    for (const l of byTime(room.lines)) if (l.t - room.start <= clip) open = l;
    return clip <= room.end - room.start ? open : null;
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
  function gapAt(entries, clip) {
    let g = null;
    for (const e of entries.lines) if (e.at !== undefined && e.at <= clip && (!g || e.at >= g.at)) g = e;
    return g;
  }
  function fTexts(d, sw) {
    const pick = sw.f_first_text === "full" ? [d.full] : sw.f_first_text === "brief then full" ? [d.brief, d.full] : [d.brief];
    return pick.filter(Boolean);
  }
  const voiceSpans = room =>
    byTime(room.lines).map(l => ({ from: l.t - room.start, to: l.end - room.start, key: keyOf(l) }));

  // a span is in the warning colour when it was cut or runs over a voice; the name said as a box opens and the
  // cue sit on the voice by design
  function warn(spans, voices) {
    for (const s of spans) {
      s.overVoice = s.source !== "reading" && s.source !== "cue" && voices.some(v => s.from < v.to && s.to > v.from);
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
      const cue = e.entry && sw.cue_sound !== "off";
      const name = !(sw.name_once_per_scene && q.named.has(who));
      q.named.add(who);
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
      q.say(q.entries.summary.brief, "summary", "summary");
    } else if (e.kind === "gap") {
      q.say(entryOf(q.entries, e.key)?.brief, "gap", e.key);
    } else return false;
    return true;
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
      say(text, source, key) {
        if (source !== "cue" && !text) return;
        queue.push({ text, source, key });
        run(now);
      },
      cut(list) {
        queue = queue.filter(i => !list.includes(i.source));
        if (cur && list.includes(cur.source)) { cur.to = now; cur.cut = true; cur = null; run(now); }
      },
    };
    for (const e of schedule(room, entries, sw)) {
      run(e.at);
      now = e.at;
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
    ALL, keyOf, chars, byTime, emptyEntries, entriesOf, entryOf, readingText, unplacedText, schedule, openLine,
    inEffect, gapAt, fTexts, voiceSpans, warn, speechOf, simulate, rateOf, settingsText,
  };
})(globalThis);
