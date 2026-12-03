// The review page's behaviour in a real browser, on `fleet-review demo` data (ADR 0047).
//   node review/tools/browser-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// Each check pins a fault found by hand in acceptance (2026-12-03) or a promise of the polished page.
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const near = (a, b) => Math.abs(a - b) < 0.004;
const V = "document.getElementById('video')";

let demo, b;
try {
  demo = await startDemo("fleet-review-check");
  b = await startEdge();
  const offsite = [];
  b.on(e => {
    if (e.method === "Network.requestWillBeSent" && !e.params.request.url.startsWith(demo.base)
        && !e.params.request.url.startsWith("data:")) offsite.push(e.params.request.url);
  });
  await b.send("Network.enable");
  await b.go(demo.login);

  // queue: every reason has its badge; every scene is listed
  const q = await b.js(`({badges: [...document.querySelectorAll('.queue .badge')].map(e => e.className),
    scenes: document.querySelectorAll('table.scenes tbody tr').length,
    font: getComputedStyle(document.querySelector('h1')).fontFamily,
    loaded: [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family)})`);
  for (const c of ["conflict", "neighbour", "stale", "low", "new"])
    check(`queue shows a '${c}' badge`, q.badges.includes(`badge ${c}`), q.badges.join(","));
  check("queue lists all 8 demo scenes", q.scenes === 8, q.scenes);
  check("the queue links the chapter view",
        await b.js("!!document.querySelector(\"a[href='/chapter/d1']\")"), "");
  check("headings use the bundled Fraunces", q.loaded.includes("Fraunces") && /^"?Fraunces/.test(q.font),
        `${q.font} / loaded ${q.loaded}`);

  await b.go(`${demo.base}/scene/d1-s006`);
  check("video metadata loads", await b.until(`${V}.readyState >= 1`, 90000), "readyState>=1");
  const state = () => b.js(`({t: ${V}.currentTime, from: +document.getElementById('borders').dataset.from,
    to: +document.getElementById('borders').dataset.to,
    start: +document.getElementById('start').value, end: +document.getElementById('end').value,
    playhead: document.getElementById('playhead').textContent,
    endLabel: document.getElementById('end-label').textContent,
    save: document.getElementById('save').disabled, dirty: !document.getElementById('dirty').hidden,
    head: parseFloat(document.getElementById('head').style.left),
    range: document.getElementById('range').getBoundingClientRect().width})`);
  let s = await state();
  check("Save starts disabled with no unsaved marker", s.save && !s.dirty, `disabled=${s.save} dirty=${s.dirty}`);
  const ticks = await b.js("JSON.parse(document.getElementById('borders').dataset.ticks).length");
  check("every cut and event is drawn on the track",
        await b.js("document.querySelectorAll('#ticks .tick').length") === ticks, ticks);
  check("the scene range is drawn", s.range > 50, `${s.range.toFixed(0)} px`);

  // "swallowed": something on the page stops key events at the slider, as a video-shortcut extension did in
  // acceptance; the page's frame keys listen in the capture phase, so they still work.
  for (const focus of ["video", "end", "body", "swallowed"]) {
    await b.js(`${V}.currentTime = 31.5; 0`);
    await b.until(`!${V}.seeking`);
    if (focus === "swallowed")
      await b.js(`(() => { const el = document.getElementById('start'); el.focus();
        el.addEventListener('keydown', e => e.stopImmediatePropagation()); })()`);
    else
      await b.js(focus === "body" ? "document.activeElement.blur()" : `document.getElementById('${focus}').focus()`);
    await press(b, ".");
    s = await state();
    check(`[focus ${focus}] '.' steps +1 frame`, near(s.t, 31.5 + 1 / 60), s.t.toFixed(4));
    await press(b, ","); await press(b, ",");
    s = await state();
    check(`[focus ${focus}] ',' twice steps -2 frames`, near(s.t, 31.5 - 1 / 60), s.t.toFixed(4));
    check(`[focus ${focus}] the playhead shows the frame`,
          s.playhead.startsWith(`frame ${Math.round((s.from + s.t) * 60)} `), s.playhead);
    check(`[focus ${focus}] the playhead line follows the video`,
          Math.abs(s.head - 100 * s.t / (s.to - s.from)) < 0.2, `${s.head.toFixed(2)}%`);
  }

  // played, then paused the way a person does: click the video twice
  await b.js(`${V}.currentTime = 40; 0`); await b.until(`!${V}.seeking`);
  await click(b, "#video"); await sleep(1100); await click(b, "#video"); await sleep(300);
  const p0 = await b.js(`({paused: ${V}.paused, t: ${V}.currentTime})`);
  check("[played then paused] the video played and is paused", p0.paused && p0.t > 40.2, JSON.stringify(p0));
  await press(b, ".");
  s = await state();
  check("[played then paused] '.' steps +1 frame", near(s.t, p0.t + 1 / 60), `${p0.t.toFixed(4)} -> ${s.t.toFixed(4)}`);

  await click(b, "[data-set=end]");
  s = await state();
  check("Set end here puts the end on the video's time", near(s.end, s.from + s.t), `end=${s.end}`);
  check("an unsaved change enables Save and shows the marker", !s.save && s.dirty, `disabled=${s.save} dirty=${s.dirty}`);
  check("the end label is in frames", /^frame \d+ \(/.test(s.endLabel), s.endLabel);
  const spoken = await b.js("document.getElementById('end').getAttribute('aria-valuetext')");
  check("a screen reader hears the end slider in frames", spoken === `end frame ${Math.round(s.end * 60)}`, spoken);

  // Found by the capture clip (2026-12-03): an end before the start was offered for saving, and the server's
  // refusal showed as raw JSON.
  await b.js(`${V}.currentTime = 20; 0`); await b.until(`!${V}.seeking`);
  await click(b, "[data-set=end]");
  const bad = await b.js(`({save: document.getElementById('save').disabled,
    confirm: document.getElementById('confirm').disabled, note: document.getElementById('dirty').textContent,
    shown: !document.getElementById('dirty').hidden})`);
  check("an end before the start cannot be saved or confirmed, and the page says why",
        bad.save && bad.confirm && bad.shown && bad.note === "the start must be before the end", JSON.stringify(bad));
  const refusal = await b.js("post('/api/scene/d1-s006/borders', {action: 'save', start: 110, end: 105})" +
                             ".then(() => 'accepted', e => e.message)");
  check("a refusal reads as a sentence, not JSON", refusal.startsWith("start must be before end"), refusal);

  // Go to saved start/end: the saved border, not the unsaved one; play state unchanged
  const saved = await b.js("+document.getElementById('borders').dataset.start");
  await b.js(`${V}.pause()`);
  await click(b, "[data-goto=start]");
  await b.until(`!${V}.seeking`); await sleep(200);
  s = await state();
  check("Go to saved start lands on its frame and stays paused",
        Math.abs(s.from + s.t - saved) < 0.01 && await b.js(`${V}.paused`), `video=${(s.from + s.t).toFixed(3)} saved=${saved}`);
  const savedEnd = await b.js("+document.getElementById('borders').dataset.end");
  await b.js(`${V}.play()`); await sleep(300);
  await click(b, "[data-goto=end]"); await sleep(400);
  const p1 = await b.js(`({t: ${V}.currentTime, paused: ${V}.paused})`);
  check("Go to saved end while playing lands on it and keeps playing",
        !p1.paused && s.from + p1.t >= savedEnd - 0.02 && s.from + p1.t < savedEnd + 0.8, JSON.stringify(p1));
  await b.js(`${V}.pause()`);

  // a sensible pair, then Save: toast, Save disabled again, on to the next item
  await b.js(`${V}.currentTime = 31; 0`); await b.until(`!${V}.seeking`);
  await click(b, "[data-set=start]");
  await b.js(`${V}.currentTime = 53; 0`); await b.until(`!${V}.seeking`);
  await click(b, "[data-set=end]");
  await click(b, "#save");
  check("Save shows a toast with the frames",
        await b.until("/^Saved · start frame \\d+ · end frame \\d+$/.test(document.getElementById('toast').textContent)", 5000),
        await b.js("document.getElementById('toast').textContent"));
  check("after Save, Save is disabled again", await b.js("document.getElementById('save').disabled"), "");
  check("after Save, the page moves on", await b.until("location.pathname !== '/scene/d1-s006'", 5000),
        await b.js("location.pathname"));

  // History: grouped by border, Revert only on the row in effect
  await b.go(`${demo.base}/history/d1-s006`);
  const h = await b.js(`({groups: [...document.querySelectorAll('.history h2')].map(e => e.textContent),
    reverts: document.querySelectorAll('[data-revert]').length})`);
  check("History groups by border", h.groups.join(",") === "Start,End", h.groups.join(","));
  check("History offers Revert once per border in effect", h.reverts === 2, h.reverts);

  // ?at= opens a scene with the video at that moment, clamped into the window (d1-s007's window is 98-180 s)
  for (const [at, want] of [[140, 140], [20, 98]]) {
    await b.go(`${demo.base}/scene/d1-s007?at=${at}`);
    const landed = await b.until(`${V}.readyState >= 1 && !${V}.seeking && Math.abs(` +
      `+document.getElementById('borders').dataset.from + ${V}.currentTime - ${want}) < 0.05`, 90000);
    check(`?at=${at} opens the video at ${want} s`, landed,
          await b.js(`+document.getElementById('borders').dataset.from + ${V}.currentTime`));
  }

  // The chapter view (ADR 0051)
  await b.go(`${demo.base}/chapter/d1`);
  check("the chapter page shows the whole chapter's range",
        await b.until("document.getElementById('axis-range').textContent === '0:00 – 2:52'", 10000),
        await b.js("document.getElementById('axis-range').textContent"));
  check("a chapter with a matching run shows no notes",
        await b.js("document.querySelectorAll('#notes .note').length") === 0, "");

  check("nothing was fetched from outside the app", offsite.length === 0, offsite.join(" ") || "none");
} catch (e) {
  check("harness", false, e.stack);
} finally {
  b?.close();
  demo?.stop();
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  await sleep(600);
  process.exit(ok ? 0 : 1);
}
