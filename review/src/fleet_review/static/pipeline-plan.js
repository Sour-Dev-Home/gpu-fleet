// The Pipeline page's choices (ADR 0110), pure over GET /api/chapter/<id>/pipeline; pipeline.js does the DOM,
// review/tools/js-check.mjs tests these in Node.
"use strict";
(function (root) {
  const POLL_MS = 1000; // while a step runs here
  const BUSY_MS = 3000; // while something else runs
  const RETRY_MS = 5000; // after a failed poll
  const PILLS = {
    running: ["todo", "Running"], yours: ["todo", "Needs you"], ready: ["todo", "Ready"], done: ["ok", "Done"],
    failed: ["bad", "Failed"], stopped: ["stale", "Stopped"],
  };
  const OPEN = { borders: "Confirm borders", review: "Review the texts" };

  const esc = s => String(s).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);

  function clock(seconds) {
    const s = Math.round(seconds);
    if (s < 60) return `${s} s`;
    if (s < 3600) return `${Math.floor(s / 60)} min${s % 60 ? ` ${s % 60} s` : ""}`;
    return `${Math.floor(s / 3600)} h${Math.floor((s % 3600) / 60) ? ` ${Math.floor((s % 3600) / 60)} min` : ""}`;
  }

  const percent = step => step.total > 0 ? Math.min(100, (100 * step.done) / step.total) : 0;

  // The step the chapter is at: the first that is not done, or the last when all are.
  const current = steps => (steps.find(s => s.status !== "done") || steps[steps.length - 1]).key;

  // What to show: the step the person opened, else the one the chapter is at. An opened step that was running and
  // has ended well lets go, so the page moves on by itself.
  function shown(steps, chosen, before) {
    const now = current(steps);
    const s = steps.find(x => x.key === chosen);
    if (!s || s.status === "waiting" || chosen === now) return { key: now, chosen: null };
    if (before === "running" && s.status === "done") return { key: now, chosen: null };
    return { key: chosen, chosen };
  }

  const openWord = step => OPEN[step.key] || (step.url === "/names" ? "Confirm the names" : "Confirm the cast");

  // The stage's one action: {word, primary, kind: start|stop|open|pick, url?, why?}. `why` disables it, and is shown.
  function action(step, busy, picked) {
    if (step.status === "running") return { word: "Stop", primary: false, kind: "stop" };
    if (step.key === "video" && step.status === "yours")
      return { word: "Use this video", primary: true, kind: "pick", why: picked ? null : "Pick a video." };
    if (step.status === "yours") return { word: openWord(step), primary: true, kind: "open", url: step.url };
    if (step.key === "video") return null; // its file is gone: the message names it
    const word = { ready: "Start", failed: "Retry", stopped: "Start" }[step.status];
    if (!word) return null;
    // ADR 0151: scenes to be written have lost a line; the reason line names the first, linked
    const lost = busy ? null : step.shut;
    const out = { word, primary: true, kind: "start", why: busy || (lost ? lost.why : null) };
    return lost?.scene ? { ...out, scene: lost.scene } : out;
  }

  // The small line under a step's name.
  function sub(step) {
    if (step.status === "running" && count(step)) return `${Math.floor(percent(step))}%`;
    if (step.status === "done" && step.seconds) return clock(step.seconds);
    return PILLS[step.status] && step.status !== "done" ? PILLS[step.status][1] : "";
  }

  // The big number, or null while there is nothing true to count: before its first line a command's total is 0, and a
  // step whose scenes, shots or cast are not known yet has a stand-in total.
  function count(step) {
    if (step.total === 0) return null;
    if (step.phase === "Listening") return { n: String(Math.round(Number(step.item || 0) / 60)), of: "minutes heard" };
    if (step.phase === "Cutting shots") return { n: String(step.done), of: `of ${step.total} scenes cut` };
    if (["scenes", "cast"].includes(step.key) && step.done === 0 && step.total === 1) return null;
    if (step.items.some(i => i.total === 0)) return null;
    if (step.key === "scenes" && step.status === "done") return { n: String(step.total), of: "scenes found" };
    if (step.key === "export" && step.status === "done") return { n: "Ready for the mod", of: "" };
    return { n: String(step.done), of: `of ${step.total} ${step.unit}` };
  }

  function time(step) {
    if (step.status === "running")
      return { now: clock(step.seconds || 0), said: "so far", left: step.left === null ? null : `about ${clock(step.left)} left` };
    if (step.status === "done" && step.seconds) return { now: clock(step.seconds), said: "in all", left: null };
    return null;
  }

  // One row per scene: its name, how full its bar is, and what it says.
  function rows(step) {
    const words = { borders: ["confirmed", "to do"], pass2: ["written", "waiting"], review: ["reviewed", "to do"], export: ["exported", ""] };
    return step.items.map(i => {
      const full = i.total > 0 && i.done >= i.total;
      const w = words[step.key];
      let says = w ? w[full ? 0 : 1] : i.total ? `${i.done} of ${i.total}` : "waiting";
      if (step.key === "pass2" && step.status === "running" && !full && i.scene === step.item) says = "writing";
      return { scene: i.scene, percent: i.total ? Math.min(100, (100 * i.done) / i.total) : 0, says };
    });
  }

  // Pass 1 shows its shots once any scene is cut, whatever has been read.
  const hasGrid = step => step.key === "pass1" && step.items.some(i => i.total > 0);

  // Pass 1's grid: how many of each scene's pictures to show.
  const seen = step => Object.fromEntries(step.items.map(i => [i.scene, i.done]));

  // Cast and names is three things in a row; the middle one is the machine's.
  function castRows(step) {
    const names = step.url !== "/names", drafted = names && (step.status === "done" || step.url !== null);
    return [["Names confirmed", names], ["Cast drafted", drafted], ["Cast confirmed", step.status === "done"]]
      .map(([word, done]) => ({ word, done }));
  }

  // Where each scene sits on the chapter's line, in percent.
  function spans(scenes) {
    if (!scenes.length) return [];
    const lo = Math.min(...scenes.map(s => s.start)), hi = Math.max(...scenes.map(s => s.end));
    return scenes.map(s => ({ scene: s.scene, left: (100 * (s.start - lo)) / (hi - lo || 1), width: (100 * (s.end - s.start)) / (hi - lo || 1) }));
  }

  // ---- Claude usage rings (ADR 0111). Only the two steps that call Claude have any. ----
  const whole = x => typeof x === "number" && Number.isFinite(x);
  const CLAUDE = ["describe", "pass2"];
  const WINDOWS = { five_hour: "5-hour limit", seven_day: "Weekly limit" };

  // 940, 12k, 1.2M
  function short(n) {
    const tidy = (x, unit) => (x < 10 ? String(Math.round(x * 10) / 10) : String(Math.round(x))) + unit;
    if (n < 1000) return String(n);
    if (n < 999500) return tidy(n / 1e3, "k");
    return tidy(n / 1e6, "M");
  }

  const text = (ms, opt) => new Date(ms).toLocaleString("en-US", opt).replace(/\s/g, " ");

  // "6:00 PM" for the 5-hour window (with the day when it is not today), the weekday for the weekly one.
  function resetWord(key, resetsAt, nowMs) {
    const ms = resetsAt * 1000;
    if (key === "seven_day") return text(ms, { weekday: "long" });
    const hour = text(ms, { hour: "numeric", minute: "2-digit" });
    return new Date(ms).toDateString() === new Date(nowMs).toDateString() ? hour : `${text(ms, { weekday: "short" })} ${hour}`;
  }

  // The rings under a step's numbers: [{kind, pct, mid, name, sub, near}]. Nothing known is no ring, never a 0.
  function rings(step, steps, nowMs) {
    if (!CLAUDE.includes(step.key)) return [];
    const out = [];
    const spent = s => (whole(s.tokens) && s.tokens > 0 ? s.tokens : 0);
    if (spent(step) && step.status !== "waiting") {
      const total = steps.filter(s => CLAUDE.includes(s.key)).reduce((a, s) => a + spent(s), 0);
      const share = (100 * spent(step)) / total;
      out.push({
        kind: "tokens", pct: share < 1 ? 0 : Math.round(share), mid: short(spent(step)), name: "Tokens", near: false,
        sub: spent(step) === total ? "all of this chapter so far" : share < 1 ? "under 1% of this chapter" : `${Math.round(share)}% of this chapter`,
      });
    }
    if (step.status === "running" && Array.isArray(step.limits)) {
      for (const key of Object.keys(WINDOWS)) {
        const w = step.limits.find(x => x && x.key === key);
        if (!w || !whole(w.percent) || w.percent < 0 || w.percent > 100 || !whole(w.resets_at) || w.resets_at * 1000 <= nowMs) continue;
        const near = w.near === true, when = `resets ${resetWord(key, w.resets_at, nowMs)}`;
        out.push({ kind: key, pct: w.percent, mid: `${w.percent}%`, name: WINDOWS[key], sub: near ? `near the limit, ${when}` : when, near });
      }
    }
    return out;
  }

  // One ring as markup: the track, the arc, the number in the middle, and the words beside it.
  function ringsHtml(list) {
    const c = 2 * Math.PI * 32;
    return list.map(r => {
      const arc = (Math.max(Math.min(r.pct, 100), 1) / 100) * c;
      return `<figure${r.near ? ' class="near"' : ""}><svg viewBox="0 0 72 72" role="img" aria-label="${esc(r.name)}: ${esc(r.mid)}, ${esc(r.sub)}">`
        + `<circle class="t" cx="36" cy="36" r="32"/><circle class="v" cx="36" cy="36" r="32" transform="rotate(-90 36 36)" stroke-dasharray="${arc.toFixed(2)} ${c.toFixed(2)}"/>`
        + `<text x="36" y="36">${esc(r.mid)}</text></svg><figcaption>${esc(r.name)}<small>${esc(r.sub)}</small></figcaption></figure>`;
    }).join("");
  }

  // When to ask again; null: when the page is next looked at.
  const nextPoll = view => view.steps.some(s => s.status === "running") ? POLL_MS : view.busy ? BUSY_MS : null;

  function pollError(status, failures) {
    if (status === 403 || status === 404) return { wait: null, say: `Could not read the chapter (${status}). Reload the page.` };
    return { wait: RETRY_MS, say: failures === 0 ? "Could not read the progress. Trying again." : null };
  }

  root.PipelinePlan = { PILLS, esc, clock, percent, current, shown, action, sub, count, time, rows, hasGrid, seen, castRows, spans, short, rings, ringsHtml, nextPoll, pollError };
})(globalThis);
