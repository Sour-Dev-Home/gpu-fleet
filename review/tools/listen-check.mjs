// The listening room in a real browser, on `fleet-review demo` data (ADR 0054).
//   node review/tools/listen-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// The speech API is stubbed: it records what is said and when (video time), and "speaks" at __stubCps characters per
// second, so the checks can assert the mod's rules without a voice. Nothing leaves the machine.
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, unlinkSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";
import { click, demoFolder, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const REVIEW = join(dirname(fileURLToPath(import.meta.url)), "..");
const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const V = "document.getElementById('video')";

const STUB = `(() => {
  const said = window.__said = [];
  window.__stubCps = 15;
  const noVoices = sessionStorage.getItem("noVoices") === "1";
  const clip = () => document.getElementById("video")?.currentTime ?? 0;
  let queue = [], cur = null;
  function next() {
    if (cur || !queue.length) return;
    const u = cur = queue.shift();
    const rec = u._rec = { text: u.text, at: clip(), cut: false };
    said.push(rec);
    setTimeout(() => u.onstart?.({}), 0);
    u._timer = setTimeout(() => {
      if (cur !== u) return;
      rec.end = clip(); cur = null; u.onend?.({}); next();
    }, 1000 * [...u.text].length / window.__stubCps / (u.rate || 1));
  }
  window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; this.rate = 1; this.voice = null; } };
  const synth = {
    getVoices: () => noVoices ? [] : [{ name: "Stub voice", lang: "en-US", voiceURI: "stub", default: true, localService: true },
                                      { name: "Stub voice two", lang: "en-GB", voiceURI: "stub2", default: false, localService: true }],
    speak(u) { queue.push(u); next(); },
    cancel() {
      queue = [];
      const u = cur; cur = null;
      if (u) { clearTimeout(u._timer); u._rec.cut = true; u._rec.end = clip(); u.onerror?.({ error: "interrupted" }); }
    },
    get speaking() { return !!cur; },
    pause() {}, resume() {}, addEventListener() {}, removeEventListener() {},
  };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  window.__pad = null; // a fake standard-mapping gamepad: {index, buttons: [{pressed}]}
  Object.defineProperty(navigator, "getGamepads", { value: () => (window.__pad ? [window.__pad] : []), configurable: true });
})();`;

class Stop extends Error {} // LISTEN_CHECK_PART=room ends the run before the panel's checks (Task 4 of ADR 0093's plan)
const PART = process.env.LISTEN_CHECK_PART || "all";

let demo, b;
try {
  demo = await startDemo("fleet-review-listen-check");
  b = await startEdge();
  const offsite = [], posts = []; // posts: every POST the page sends (a step that saves nothing sends none)
  b.on(e => {
    if (e.method === "Network.requestWillBeSent" && e.params.request.method === "POST") posts.push(e.params.request.url);
    if (e.method === "Network.requestWillBeSent" && !e.params.request.url.startsWith(demo.base)
        && !e.params.request.url.startsWith("data:")) offsite.push(e.params.request.url);
  });
  await b.send("Network.enable");
  await b.send("Page.addScriptToEvaluateOnNewDocument", { source: STUB });
  await b.go(demo.login);

  const READY = `${V}.readyState >= 1 && document.getElementById('listen').dataset.ready === '1'`;
  // ADR 0093: the room hears pass 2 first; the speech checks below were written against the draft's texts
  const open = async (scene, hear = "draft") => {
    await b.go(`${demo.base}/scene/${scene}/listen`);
    const ready = await b.until(READY, 90000);
    if (hear) await b.js(`(ListenRoom.sources[${JSON.stringify(hear)}] && ListenRoom.speakFrom(${JSON.stringify(hear)}), 0)`);
    return ready;
  };
  const said = () => b.js("window.__said.map(s => ({ ...s }))");
  const log = () => b.js("ListenRoom.log()"); // ADR 0093 drops the on-page log; the room keeps it for the checks
  const setSwitch = (name, value) => b.js(`(() => { const el = document.getElementById('sw-${name}');
    if (el.type === 'checkbox') el.checked = ${JSON.stringify(value)}; else el.value = ${JSON.stringify(value)};
    el.dispatchEvent(new Event('change')); return 0; })()`);
  const pauseAt = async t => {
    await b.js(`(() => { window.ListenRoom?.cut(ListenPlan.ALL); ${V}.pause(); ${V}.currentTime = ${t};
      window.__said.length = 0; return 0; })()`);
    await b.until(`!${V}.seeking`);
    await sleep(100);
  };
  const playFrom = async t => { await pauseAt(t); await b.js(`${V}.play().then(() => 0)`); };
  const clipIs = t => `${V}.currentTime >= ${t}`;
  const toastText = () => b.js("document.getElementById('toast').textContent");
  const ta = (col, key, field) => `document.querySelector('textarea[data-col="${col}"][data-key="${key}"][data-field="${field}"]')`;
  const unfold = () => b.js("[...document.querySelectorAll('#listen details')].forEach(d => { d.open = true; }), 0");
  const setT = t => b.js(`(() => { const s = document.getElementById('t-slider'); s.value = ${t};
    s.dispatchEvent(new Event('input')); return 0; })()`);

  // the page and the demo media
  check("the room's page loads with the scene's clip", await open("d1-s002"), await b.js(`${V}.src`));
  // ADR 0056: the preview file's t=0 (X-Preview-Start) is the clip start the page counts from
  const starts = await b.js(`fetch(${V}.src).then(r => { r.body.cancel();
    return [r.headers.get('X-Preview-Start'), document.getElementById('listen').dataset.clipStart]; })`);
  check("the preview starts at the page's clip start", starts[0] !== null && starts[0] === starts[1],
        JSON.stringify(starts));
  await b.js(`${V}.currentTime = 2.0; ${V}.play().then(() => 0)`);
  await sleep(800);
  await b.js(`${V}.pause()`);
  check("the demo clip carries the tone track", await b.js(`${V}.webkitAudioDecodedByteCount > 0`),
        await b.js(`${V}.webkitAudioDecodedByteCount`));

  // the browser's join is pass 2's join: the page's Pass2Join against the shared golden files
  const GOLDEN = join(REVIEW, "tests", "golden", "pass2");
  const DEFAULTS = readFileSync(join(REVIEW, "src", "fleet_review", "pass2-config.json"), "utf8");
  const golden = readdirSync(GOLDEN).filter(f => /^join-.*\.json$/.test(f)).sort()
    .map(f => ({ name: f, ...JSON.parse(readFileSync(join(GOLDEN, f), "utf8")) }));
  const got = await b.js(`(${JSON.stringify(golden)}).map(c => JSON.stringify(Pass2Join.expectOf(Pass2Join.join(
    c.kind, c.scene.start, c.scene.end, c.lines, c.shots, { ...${DEFAULTS}, ...c.config }))))`);
  golden.forEach((c, i) => check(`[page join] ${c.name}`,
    isDeepStrictEqual(JSON.parse(got[i]), { ...c.expect, flags: [...c.expect.flags].sort() }), got[i]));

  // -- ADR 0093 "Heard": a text counts once its speech event fires in place, on pass 2's texts; a reload keeps it
  await open("d1-s003", null);
  await b.js("sessionStorage.clear(), 0");
  await open("d1-s003", null);
  check("[heard] the room hears pass 2 by default", await b.js("ListenRoom.speaking()") === "machine",
        await b.js("ListenRoom.speaking()"));
  check("[log] the page has no Spoken, in order and no Heard so far", await b.js(
    "!document.getElementById('speech-plan') && !document.getElementById('speech-log')"), "");
  await b.js("ListenRoom.say('A cart wheel wobbles.', 'description', 'box:demo_003:6'), 0");
  await sleep(300);
  check("[heard] Speak does not count as heard", await b.js("ListenRoom.heard().size") === 0,
        await b.js("[...ListenRoom.heard()].join()"));
  await b.js("document.getElementById('pace-recorded').click()");
  await pauseAt(0);
  await b.js(`${V}.playbackRate = 4; ${V}.play().then(() => 0)`);
  await b.until(`${V}.ended`, 30000);
  await b.js(`${V}.playbackRate = 1; 0`);
  const hearWant = await b.js("[...ListenReview.hearable(ListenRoom.data, ListenRoom.sources.machine, ListenRoom.sw).keys()].sort().join()");
  const hearGot = await b.js("[...ListenRoom.heard()].sort().join()");
  check("[heard] a full play hears every text the mod says in place", hearWant.split(",").length === 3 && hearGot === hearWant,
        `${hearGot} (wanted ${hearWant})`);
  await open("d1-s003", null);
  check("[heard] a reload keeps what was heard", await b.js("[...ListenRoom.heard()].sort().join()") === hearWant, "");
  await b.js("ListenRoom.speakFrom('draft'), 0");
  await pauseAt(0);
  await b.js("sessionStorage.clear(), 0");
  await open("d1-s003", "draft");
  await b.js(`${V}.playbackRate = 4; ${V}.play().then(() => 0)`);
  await b.until(`${V}.ended`, 30000);
  await b.js(`${V}.playbackRate = 1; 0`);
  check("[heard] hearing the draft does not mark pass 2's texts", await b.js("ListenRoom.heard().size") === 0, "");
  await pauseAt(3.0);
  const clock = await b.js("document.getElementById('clock').textContent");
  check("[clock] the clock reads m:ss / m:ss", clock === await b.js(
    "'0:03 / ' + ListenReview.mss(ListenPlan.clipOf(ListenRoom.data, ListenRoom.data.end))"), clock);
  await b.js("sessionStorage.clear(), 0");

  // F and A's hold are in place too (ruling 1): each marks its text heard, with the video paused so no schedule
  // event can; the draft column is made the counted one so the draft's demo texts are used
  const heardNew = async (act, settle) => {
    const before = new Set(await b.js("[...ListenRoom.heard()]"));
    await act();
    await b.until(settle, 5000);
    return (await b.js("[...ListenRoom.heard()]")).filter(id => !before.has(id));
  };
  await open("d1-s002", "draft");
  await b.js("ListenRoom.setCountCol('draft'), 0");
  await pauseAt(3.0);
  const fWant = await b.js("ListenReview.idOf(ListenRoom.entries(), ListenPlan.inEffect(ListenRoom.data, ListenRoom.entries(), 3.0).key)");
  const fGot = await heardNew(() => press(b, "f"), "window.__said.length >= 1");
  check("[heard, F] F at an open box hears the description in effect", fGot.join() === fWant, `${fGot} (wanted ${fWant})`);
  await b.js("sessionStorage.clear(), 0");
  await open("d1-s002", "draft");
  await b.js("ListenRoom.setCountCol('draft'); ListenRoom.sw.description_placement = 'before the box'; ListenRoom.speakFrom('draft'), 0");
  await b.js("document.getElementById('pace-wait').click()");
  await playFrom(0);
  await b.until(`${V}.paused && ${V}.currentTime > 5`, 15000); // waiting at line 3's box
  const aWant = await b.js(`(() => { const ls = ListenPlan.byTime(ListenRoom.data.lines), i = ls.findIndex(l => l.order === 3);
    const h = ListenPlan.holdOnA(ListenRoom.sw, ListenRoom.entries(), ls[i], ls[i + 1], new Set());
    return ListenReview.idOf(ListenRoom.entries(), h.key); })()`);
  const aGot = await heardNew(() => press(b, "a"), `${V}.paused && window.__said.some(x => x.end === undefined)`);
  check("[heard, A's hold] A's held description is heard", aGot.join() === aWant, `${aGot} (wanted ${aWant})`);
  await b.js(`ListenRoom.cut(ListenPlan.ALL); ${V}.pause(); 0`);
  await b.js("sessionStorage.clear(), 0");
  // a movie: F reads the gap text (with its switch on, this visit only), and after the end, the recap
  await open("d1-s001", null);
  const recapCol = await b.js("Object.keys(ListenRoom.sources).find(c => (ListenRoom.sources[c].typed || []).some(e => e.type === 'recap' && e.brief)) || ''");
  await b.js(`ListenRoom.speakFrom(${JSON.stringify(recapCol || "draft")}); ListenRoom.setCountCol(ListenRoom.speaking()); ListenRoom.sw.movie_f_reads_gap = true; 0`);
  await pauseAt(7.0);
  const gWant = await b.js("(g => g ? g.id || ListenPlan.keyOf(g) : '')(ListenPlan.gapAt(ListenRoom.data, ListenRoom.entries(), 7.0))");
  const gGot = await heardNew(() => press(b, "f"), "window.__said.length >= 1");
  check("[heard, movie F] F in a movie hears the current gap text", gWant !== "" && gGot.join() === gWant, `${gGot} (wanted ${gWant})`);
  // the demo's movie columns carry no typed recap on load: the page's copy gets one for this check (nothing is saved)
  const typedWas = await b.js("ListenRoom.entries().typed === undefined ? 'none' : 'kept'");
  if (!recapCol) await b.js(`ListenRoom.entries().typed = [{ type: "recap", id: "check:recap",
    brief: "The courier leaves the square.", full: "" }]; 0`);
  const endClip = await b.js("ListenPlan.clipOf(ListenRoom.data, ListenRoom.data.end)");
  await pauseAt(endClip);
  const rWant = await b.js(`ListenPlan.recapAfter(ListenRoom.data, ListenRoom.entries(), ${V}.currentTime)?.key || ''`);
  const rGot = await heardNew(() => press(b, "f"), "window.__said.length >= 1");
  check("[heard, recap F] F after a movie's end hears its recap", rWant !== "" && rGot.join() === rWant,
        `${rGot} (wanted ${rWant}; recap from ${recapCol || "the check"})`);
  if (!recapCol && typedWas === "none") await b.js("delete ListenRoom.entries().typed; 0");
  await b.js("ListenRoom.sw.movie_f_reads_gap = false; sessionStorage.clear(), 0");

  // -- Task 6: the room's behaviour --
  await open("d1-s002");
  const room = await b.js("ListenRoom.data");
  const draft = room.draft, brief3 = draft.lines.find(e => e.order === 3).brief;
  check("unplaced lines are listed under Not placed", await b.js("document.getElementById('unplaced-title').textContent")
        === "Not placed" && await b.js("document.querySelectorAll('#unplaced li').length") === 1,
        await b.js("document.getElementById('unplaced-title').textContent + ' | ' + document.getElementById('unplaced').textContent"));
  check("the Not placed section shows when a line is unplaced", await b.js("!document.getElementById('unplaced-sec').hidden"), "");
  await open("d1-s003", null);
  check("the Not placed section is hidden when no line is unplaced", await b.js(
    "document.querySelectorAll('#unplaced li').length === 0 && document.getElementById('unplaced-sec').hidden"), "");
  await open("d1-s002");

  // the maintainer's defaults (2026-12-04): wait at boxes, and a description plays before its box
  check("[default] wait at boxes is the default pacing", await b.js(
    "document.getElementById('pace-wait').getAttribute('aria-pressed') === 'true' && ListenRoom.pacing() === 'wait'"), "");
  check("[default] descriptions are on demand (F)", await b.js("ListenRoom.sw.description_placement")
        === "on demand (F)", await b.js("ListenRoom.sw.description_placement"));
  check("[default] the page offers the placement for comparison", await b.js(
    "!!document.getElementById('sw-description_placement')"), "");
  check("[default] the page says holding on A is unverified", (await b.js(
    "document.getElementById('presswait-note').textContent")).includes("#1413"), "");
  const J = JSON.stringify, brief4 = draft.lines.find(e => e.order === 4).brief;
  // the script (ADR 0093): a text's row, its editor opened in place, the Hearing segment, the header's primary
  const row = id => `[...document.querySelectorAll('#script li.text')].find(li => li.dataset.id === ${J(id)})`;
  const openText = id => b.js(`(() => { const li = ${row(id)}; if (!li.querySelector('.editor')) li.querySelector('button').click(); return 0; })()`);
  const hearCol = col => b.js(`(document.querySelector('#hear-seg [data-col=${col}]')?.click(), 0)`);
  const type = async (col, key, field, text) => {
    if (await b.js(`ListenRoom.speaking() !== ${J(col)}`)) await hearCol(col);
    await openText(key);
    return b.js(`(() => { const t = ${ta(col, key, field)}; t.value = ${J(text)}; t.dispatchEvent(new Event('input')); return 0; })()`);
  };
  const prim = () => b.js(`(() => { const p = document.getElementById('primary');
    return { label: p.textContent, act: p.dataset.act, off: p.disabled, why: document.getElementById('primary-why').textContent }; })()`);
  const pillOf = () => b.js("document.querySelector('.phead .pstat .pill')?.className + ' ' + document.querySelector('.phead .pstat .pill')?.textContent");
  const placeAndRebuild = p => b.js(`ListenRoom.sw.description_placement = ${J(p)}; ListenRoom.speakFrom('draft'); 0`);

  // on demand: nothing description-like plays by itself; F reads the open box's, a second F repeats it; A does not hold
  await playFrom(0);
  await b.until(`${V}.paused && ${V}.currentTime > 5`, 15000);
  await sleep(300);
  let od = await said();
  check("[on demand] the box's name plays and no description does", od.some(x => x.text === "Ilse")
        && !od.some(x => x.text === brief3 || x.text === brief4), JSON.stringify(od.map(x => x.text)));
  check("[on demand] the cue still plays as the box opens", (await log()).some(l => l.source === "cue"), "");
  await press(b, "f");
  await b.until(`window.__said.filter(x => x.text === ${J(brief3)}).length >= 1`, 3000);
  await b.until(`window.__said.every(x => x.end !== undefined)`, 8000);
  await press(b, "f");
  await b.until(`window.__said.filter(x => x.text === ${J(brief3)}).length >= 2`, 3000);
  check("[on demand] F reads the open box's description and a second F repeats it",
        (await said()).filter(x => x.text === brief3).length === 2, "");
  await b.until(`window.__said.every(x => x.end !== undefined)`, 8000);
  await press(b, "a");
  const advanced = await b.until(`!${V}.paused && ${V}.currentTime >= 8.6`, 3000);
  check("[on demand] A just advances: no hold, the next box's description does not play",
        advanced && !(await said()).some(x => x.text === brief4), JSON.stringify((await said()).map(x => x.text)));
  await b.js(`${V}.pause(); 0`);

  // the decided default (maintainer, 2026-12-04): the summary before line 1, the video waiting for it
  await b.js("document.getElementById('pace-recorded').click()");
  await playFrom(0);
  await b.until(`window.__said.some(x => x.text === ${J(draft.summary.brief)} && x.end !== undefined)`, 15000);
  await b.until(`window.__said.some(x => x.text === "Ilse")`, 8000);
  {
    const s0 = await said(), sum0 = s0.find(x => x.text === draft.summary.brief), name0 = s0.find(x => x.text === "Ilse");
    check("[default] the summary is said before line 1, 0.5 s in (past the fade from black)",
          sum0 && Math.abs(sum0.at - 0.5) < 0.15, JSON.stringify(sum0));
    // at and end are clip times: a summary that ends where it began held the video while it spoke
    check("[default] the video waits while the summary is said", sum0 && sum0.end - sum0.at < 0.05,
          JSON.stringify(sum0));
    check("[default] line 1's box opens after the summary", sum0 && name0 && name0.at >= sum0.end,
          JSON.stringify([sum0, name0]));
  }
  await b.js(`${V}.pause(); 0`);

  // the next sections check the earlier rules (name, cue, summary, A) with the description in its reading pause and
  // the summary at its old time, after line 1's voice (still a choice; set for this visit only, nothing is saved)
  await b.js(`ListenRoom.sw.summary_when = "after line 1's voice"; 0`);
  await placeAndRebuild("reading pause");
  // as recorded: the name as each box opens, the cue before it, the summary after line 1's voice
  await b.js("document.getElementById('pace-recorded').click()");
  await playFrom(0);
  await b.until(clipIs(6.3), 15000);
  let s = await said();
  const ilse = s.find(x => x.text === "Ilse");
  check("[as recorded] the name is said as line 3's box opens (2.0 s)", ilse && Math.abs(ilse.at - 2.0) < 0.3,
        JSON.stringify(ilse));
  const summ = s.find(x => x.text === draft.summary.brief);
  check("[as recorded] the summary follows line 1's voice (5.5 s)", summ && Math.abs(summ.at - 5.5) < 0.3,
        JSON.stringify(summ));
  const cue = (await log()).find(l => l.source === "cue");
  check("[as recorded] a cue plays before the name on a box with a new description",
        cue && +cue.at <= ilse.at + 0.05, JSON.stringify(cue));

  // wait at boxes: the video waits at the voice's end; A cuts the summary and the next box replaces it
  await b.js("document.getElementById('pace-wait').click()");
  await playFrom(0);
  const waited = await b.until(`${V}.paused && ${V}.currentTime > 5`, 15000);
  const tWait = await b.js(`${V}.currentTime`);
  check("[wait at boxes] the video waits at line 1's voice end", waited && Math.abs(tWait - 5.5) < 0.2, tWait);
  check("[wait at boxes] the summary is being said while it waits",
        (await said()).some(x => x.text === draft.summary.brief && x.end === undefined), JSON.stringify(await said()));
  await press(b, "a");
  const tJump = await b.js(`${V}.currentTime`);
  check("[A] A jumps to the next line's start minus 0.3 s", tJump >= 8.65 && tJump < 9.0, tJump);
  await b.until(clipIs(9.4), 5000);
  s = await said();
  check("[A] A cuts the summary", s.find(x => x.text === draft.summary.brief)?.cut === true, JSON.stringify(s));
  const bram = s.find(x => x.text === "Bram");
  check("[A] the next box's speech replaces it: Bram at line 4's start (9.0 s)",
        bram && Math.abs(bram.at - 9.0) < 0.3, JSON.stringify(bram));
  // A past a line whose voice ends within the lead of the next line's start, or after it: A seeks to 8.7 s, before
  // that voice's end, and must not wait at the same box again (the page's copy of line 3 is changed: nothing is saved)
  const line3 = "ListenRoom.data.lines.find(l => l.order === 3)", end3 = await b.js(`${line3}.end`);
  for (const [end, label] of [[20.9, "0.1 s before line 4's start"], [21.5, "0.5 s after line 4's start"]]) {
    await b.js(`${line3}.end = ${end}; 0`);
    await setSwitch("window_close_stops_reading", true); // a switch change rebuilds the schedule
    await playFrom(8.0);
    const endClip = end - room.clip_start;
    const held = await b.until(`${V}.paused && ${V}.currentTime >= ${endClip - 0.05}`, 5000);
    await press(b, "a");
    const moved = await b.until(`!${V}.paused && ${V}.currentTime > ${endClip + 0.3}`, 5000);
    check(`[A] A moves on past a line whose voice ends ${label}`, held && moved,
          `held ${held}, at ${await b.js(`${V}.currentTime`)}`);
  }
  await b.js(`${V}.pause(); ${line3}.end = ${end3}; 0`);
  await setSwitch("window_close_stops_reading", true);
  await b.js("document.getElementById('pace-recorded').click()");

  // F: the description in effect; a second press repeats it; nothing in effect before the first box
  await pauseAt(3.0);
  await press(b, "f");
  await b.until("window.__said.length === 1 && window.__said[0].end !== undefined", 5000);
  await press(b, "f");
  await b.until("window.__said.length === 2", 3000);
  s = await said();
  check("[F] the first press reads the brief in effect; the second repeats it",
        s.map(x => x.text).join("|") === `${brief3}|${brief3}`, s.map(x => x.text).join("|"));
  await pauseAt(0.5);
  await press(b, "f");
  await sleep(300);
  const lastNote = (await log()).at(-1);
  check("[F] with no description in effect nothing is said and the log says why",
        (await said()).length === 0 && lastNote.source === "note"
        && lastNote.text.includes("F: no description in effect at this box"), JSON.stringify(lastNote));

  // A replaces a description in progress
  await pauseAt(3.0);
  await press(b, "f");
  await press(b, "a");
  await b.until(clipIs(9.4), 5000);
  s = await said();
  check("[A] A cuts a description and the next box speaks", s[0]?.text === brief3 && s[0].cut
        && s.some(x => x.text === "Bram" && Math.abs(x.at - 9.0) < 0.3), JSON.stringify(s));

  // the window-close rule: a slow reading of "Ilse" (8 s) is cut when line 4 starts; with the switch off it runs on
  await b.js("window.__stubCps = 0.5");
  await playFrom(1.5);
  await b.until(clipIs(9.4), 15000);
  let rec = (await said()).find(x => x.text === "Ilse");
  check("[window close] the closing box cuts its line reading at the next line's start (estimate)",
        rec?.cut && Math.abs(rec.end - 9.0) < 0.3, JSON.stringify(rec));
  await setSwitch("window_close_stops_reading", false);
  await playFrom(1.5);
  await b.until(clipIs(9.4), 15000);
  rec = (await said()).find(x => x.text === "Ilse");
  check("[window close off] the reading runs on past the close", rec && !rec.cut, JSON.stringify(rec));
  await setSwitch("window_close_stops_reading", true);
  await pauseAt(8.5);
  await press(b, "f");
  await b.js(`${V}.play().then(() => 0)`);
  await b.until(clipIs(9.4), 5000);
  rec = (await said())[0];
  check("[window close] a description is not cut when its box closes", rec?.text === brief3 && !rec.cut,
        JSON.stringify(rec));
  await b.js("window.__stubCps = 15");

  // mod #1408: a voiced scene names each speaker once (Ilse, Bram, Ilse again); the switch names every box
  await playFrom(1.5);
  await b.until(clipIs(17.3), 15000);
  s = await said();
  check("[names] by default a voiced scene says Ilse once and Bram once",
        s.filter(x => x.text === "Ilse").length === 1 && s.filter(x => x.text === "Bram").length === 1,
        JSON.stringify(s.map(x => x.text)));
  await setSwitch("voiced_name_every_box", true);
  await playFrom(1.5);
  await b.until(clipIs(17.3), 15000);
  s = await said();
  check("[names] with 'name at every box' Ilse is said again at her second line",
        s.filter(x => x.text === "Ilse").length === 2, JSON.stringify(s.map(x => x.text)));
  await setSwitch("voiced_name_every_box", false);
  await b.js(`${V}.pause(); 0`);

  // a gamepad: R3 reads, A moves on
  await pauseAt(3.0);
  await b.js("window.__pad = { index: 0, buttons: Array.from({ length: 17 }, (_, i) => ({ pressed: i === 11 })) }; 0");
  await sleep(200);
  await b.js("window.__pad.buttons[11].pressed = false; 0");
  check("[pad] R3 reads the description", await b.until(`window.__said.some(x => x.text === ${JSON.stringify(brief3)})`, 3000), "");
  await b.js("window.__pad.buttons[0].pressed = true; 0");
  await sleep(200);
  await b.js("window.__pad.buttons[0].pressed = false; 0");
  check("[pad] A moves to the next box", await b.until(`${V}.currentTime > 8.6`, 3000), await b.js(`${V}.currentTime`));
  await b.js(`window.__pad = null; ${V}.pause(); 0`);

  // description placement: before the box (the default). Line 3's box opens at 2.0 s, line 4's at 9.0 s; A jumps to
  // a box's start less 0.3 s, and the video holds there while the description plays
  // the log is off the page (ADR 0093): mark where it ends and read past the mark (it keeps 200, far more than here)
  let logMark = 0;
  const clearLog = async () => { logMark = (await log()).length; };
  const speakingNow = text => `window.__said.some(x => x.text === ${J(text)} && x.end === undefined)`;
  await placeAndRebuild("before the box");
  await b.js("document.getElementById('pace-wait').click()");
  await clearLog();
  await playFrom(0);
  const firstHeld = await b.until(`${V}.paused && ${speakingNow(brief3)}`, 8000);
  const tFirst = await b.js(`${V}.currentTime`);
  check("[before the box] the first box's description plays before line 1 and the video holds",
        firstHeld && tFirst >= 1.6 && tFirst < 2.0, tFirst);
  await b.until("window.__said.some(x => x.text === 'Ilse')", 8000);
  s = await said();
  const d3 = s.find(x => x.text === brief3), ilse1 = s.find(x => x.text === "Ilse");
  check("[before the box] line 1's name follows its description", d3?.end !== undefined && ilse1.at >= d3.end - 0.05,
        JSON.stringify([d3, ilse1]));
  const cues = (await log()).slice(logMark).filter(l => l.source === "cue" && +l.at < 4);
  check("[before the box] one cue, ahead of the description, none again as the box opens",
        logMark < 190 && cues.length === 1 && +cues[0].at < d3.at + 0.05, `${JSON.stringify(cues)} (mark ${logMark})`);

  // A at box N-1 holds its press: the description plays with the video waiting, then box N opens
  await b.until(`${V}.paused && ${V}.currentTime > 5`, 15000);
  await press(b, "a");
  const holding = await b.js(`${V}.paused && ${V}.currentTime < 6.5`);
  check("[before the box] A holds: the video waits and line 4's description plays",
        holding && await b.js(speakingNow(brief4)), await b.js(`${V}.currentTime`));
  check("[before the box] box 4 has not opened while the description plays", !(await said()).some(x => x.text === "Bram"), "");
  await b.until(clipIs(9.4), 8000);
  s = await said();
  const d4 = s.find(x => x.text === brief4), bram1 = s.find(x => x.text === "Bram");
  check("[before the box] box 4 opens when the description ends (Bram at 9.0 s, after it)",
        d4 && !d4.cut && bram1 && bram1.at >= d4.end - 0.05 && Math.abs(bram1.at - 9.0) < 0.3, JSON.stringify([d4, bram1]));

  // a second A cuts the description and opens the box at once
  await playFrom(0);
  await b.until(`${V}.paused && ${V}.currentTime > 5 && ${V}.currentTime < 6`, 15000);
  await press(b, "a");
  await b.until(speakingNow(brief4), 3000);
  await press(b, "a");
  const skipped = await b.until(`!${V}.paused && ${V}.currentTime >= 8.65`, 3000);
  s = await said();
  check("[before the box] a second A cuts the description and opens the box at once",
        skipped && s.find(x => x.text === brief4)?.cut === true, JSON.stringify(s.find(x => x.text === brief4)));
  await b.until("window.__said.some(x => x.text === 'Bram')", 3000);
  check("[before the box] the box's name follows at once (9.0 s)", Math.abs((await said()).find(x => x.text === "Bram").at - 9.0) < 0.3, "");

  // as recorded, the video holds at the next line's start until the description ends
  await b.js("document.getElementById('pace-recorded').click()");
  await pauseAt(0); // a seek before the first box forgets who was named (Bram was named in the pass above)
  await playFrom(8.0);
  const heldRec = await b.until(`${V}.paused && ${speakingNow(brief4)}`, 5000);
  const tRec = await b.js(`${V}.currentTime`);
  await b.until("window.__said.some(x => x.text === 'Bram')", 8000);
  s = await said();
  check("[before the box, as recorded] the video holds at line 4's start less the lead until its description ends",
        heldRec && tRec >= 8.6 && tRec < 9.0 && s.find(x => x.text === "Bram").at >= s.find(x => x.text === brief4).end - 0.05,
        JSON.stringify([tRec, s.map(x => x.text)]));

  // after the box: A on box N speaks box N's own description, then opens box N+1
  await placeAndRebuild("after the box");
  await b.js("document.getElementById('pace-wait').click()");
  await playFrom(0);
  await b.until(`${V}.paused && ${V}.currentTime > 5`, 15000);
  await sleep(200);
  check("[after the box] nothing speaks a description before the box", !(await said()).some(x => x.text === brief3), "");
  await press(b, "a");
  const heldAfter = await b.js(`${V}.paused && ${speakingNow(brief3)}`);
  check("[after the box] A holds: the video waits while box 3's own description plays", heldAfter, "");
  await b.until(clipIs(9.4), 8000);
  s = await said();
  const a3 = s.find(x => x.text === brief3), bram2 = s.find(x => x.text === "Bram");
  check("[after the box] box 4 opens when the description ends", a3 && !a3.cut && bram2 && bram2.at >= a3.end - 0.05,
        JSON.stringify([a3, bram2]));
  await placeAndRebuild("before the box");

  // a description plays once: A in the 0.3 s after the first box's description neither repeats it nor jumps it again
  await playFrom(0);
  const pausedAfter = await b.until(`window.__said.some(x => x.text === ${J(brief3)} && x.end !== undefined)
    && (${V}.pause(), true)`, 15000);
  const t13 = await b.js(`${V}.currentTime`);
  check("[describe once] the video is between the description's end and box 1's start", pausedAfter && t13 >= 1.6 && t13 < 2.0, t13);
  await press(b, "a");
  await b.until("window.__said.some(x => x.text === 'Ilse')", 8000);
  await sleep(600);
  const n3 = (await said()).filter(x => x.text === brief3).length;
  check("[describe once] A just after a description does not play it a second time", n3 === 1, n3);

  // A's hold, then a scrub, Space or F: the hold ends, the description runs on, and nothing opens when it ends
  const reachHold = async () => {
    await playFrom(0);
    await b.until(`${V}.paused && ${V}.currentTime > 5`, 15000);
    await press(b, "a");
    return b.until(speakingNow(brief4), 3000);
  };
  const boxLabel = () => b.js("document.getElementById('box').textContent");
  await reachHold();
  await b.js(`${V}.currentTime = 3.0; 0`);
  await b.until(`window.__said.some(x => x.text === ${J(brief4)} && x.end !== undefined)`, 8000);
  await sleep(400);
  let tHold = await b.js(`${V}.currentTime`), lab = await boxLabel();
  check("[hold, scrub] the description's end does not pull the video back to the box", tHold < 6, tHold);
  check("[hold, scrub] the box label leaves 'holding A'", !lab.includes("holding A"), lab);

  await reachHold();
  await press(b, "f");
  await b.until(`window.__said.filter(x => x.text === ${J(brief3)}).length >= 2`, 3000); // the auto one, then F's
  await sleep(500);
  tHold = await b.js(`${V}.currentTime`);
  s = await said();
  check("[hold, F] F's cut does not open the next box", await b.js(`${V}.paused`) && tHold < 6.5
        && !s.some(x => x.text === "Bram"), JSON.stringify([tHold, s.map(x => x.text)]));
  check("[hold, F] the box label leaves 'holding A'", !(await boxLabel()).includes("holding A"), await boxLabel());

  await reachHold();
  await press(b, " ");
  await sleep(300);
  lab = await boxLabel();
  check("[hold, Space] the box label leaves 'holding A'", !lab.includes("holding A"), lab);
  await b.js(`ListenRoom.cut(ListenPlan.ALL); ${V}.pause(); 0`);

  // a description ending where the room waits at a box does not play the video on
  await playFrom(0);
  await b.until(`${V}.paused && ${V}.currentTime > 5`, 15000);
  await b.js("ListenRoom.say('A held description.', 'description', 'check:held', true); 0");
  await b.until("window.__said.some(x => x.text === 'A held description.' && x.end !== undefined)", 5000);
  await sleep(300);
  check("[waiting] a held description ending leaves the video waiting at the box", await b.js(`${V}.paused`),
        await b.js(`${V}.currentTime`));

  // the movie's switches
  await open("d1-s001");
  const movie = await b.js("ListenRoom.data.draft");
  const gap1 = movie.lines.find(e => e.order === 1);
  check("[movie] wait at boxes is off for a movie", await b.js("document.getElementById('pace-wait').disabled"), "");
  await playFrom(0);
  await b.until(clipIs(6.6), 15000);
  s = await said();
  check("[movie] the summary plays at the movie's start", s[0]?.text === movie.summary.brief && s[0].at < 0.3,
        JSON.stringify(s[0]));
  check("[movie] gap text plays at its at (6.2 s)", s.some(x => x.text === gap1.brief && Math.abs(x.at - gap1.at) < 0.3),
        JSON.stringify(s));
  // the seek race, forced: the room's tick sees video.seeking (tick A), then the "seeking" event arrives late, after
  // playback has moved delta past the target (tick B). The summary at 0 must still be said, once per seek. Headless
  // Edge cannot be made to interleave these on demand, so the clock and the seeking flag are faked on the element.
  for (const delta of [0.01, 0.05, 0.12]) {
    await b.js(`(async () => {
      const v = ${V}, frames = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      let T = 3, S = false;
      Object.defineProperty(v, "currentTime", { configurable: true, get: () => T });
      Object.defineProperty(v, "paused", { configurable: true, get: () => false });
      Object.defineProperty(v, "seeking", { configurable: true, get: () => S });
      await frames();
      window.ListenRoom.cut(ListenPlan.ALL);        // nothing already speaking may hold the summary back
      window.__said.length = 0;
      T = 0; S = true; await frames();             // tick A: a seek to 0 is in flight
      S = false; T = ${delta};                      // the seek is done and playback has moved on
      v.dispatchEvent(new Event("seeking"));        // ...and only now does the event arrive
      v.dispatchEvent(new Event("seeked"));
      await frames();                               // tick B
      for (const k of ["currentTime", "paused", "seeking"]) delete v[k];
      return 0; })()`);
    const sd = await said();
    check(`[movie, seek race] a seek to 0 still says the summary (playback ${delta} s past the target)`,
          sd.filter(x => x.text === movie.summary.brief).length === 1, JSON.stringify(sd));
  }
  await setSwitch("movie_pause_for_overflow", true);
  await playFrom(5.8);
  check("[movie, pause for overflow] the movie holds at the gap's end while the brief runs over",
        await b.until(`${V}.paused && ${V}.currentTime > 7.3`, 8000), await b.js(`${V}.currentTime`));
  check("[movie, pause for overflow] it plays on when the brief ends", await b.until(`!${V}.paused`, 10000), "");
  await setSwitch("movie_pause_for_overflow", false);
  await setSwitch("movie_gap_text_auto", false);
  await playFrom(5.8);
  await b.until(clipIs(7.0), 5000);
  check("[movie, gap text off] nothing is said at at", !(await said()).some(x => x.text === gap1.brief),
        JSON.stringify(await said()));
  await setSwitch("movie_gap_text_auto", true);
  await pauseAt(7.0);
  await press(b, "f");
  await sleep(300);
  check("[movie] F does nothing with its switch off", (await said()).length === 0
        && (await log()).at(-1).text.includes("nothing during a movie"), JSON.stringify((await log()).at(-1)));
  await setSwitch("movie_f_reads_gap", true);
  await press(b, "f");
  check("[movie, F reads the gap] F reads the current gap text",
        await b.until(`window.__said[0]?.text === ${JSON.stringify(gap1.brief)}`, 3000), "");
  await setSwitch("movie_f_reads_gap", false);

  // no voices installed: the page says so; the schedule still runs and is logged as not spoken
  await b.js("sessionStorage.setItem('noVoices', '1')");
  await open("d1-s002");
  await sleep(1700);
  check("[no voices] the page says no voice is installed", await b.js("!document.getElementById('no-voices').hidden"), "");
  await playFrom(1.5);
  await b.until(clipIs(2.6), 8000);
  check("[no voices] what the mod would say is logged as not spoken",
        (await log()).some(l => l.source === "reading" && l.state === "unspoken") && (await said()).length === 0,
        JSON.stringify(await log()));
  await b.js(`${V}.pause(); sessionStorage.removeItem('noVoices'); 0`);
  // -- Task 7: strip, entries, T slider --
  await open("d1-s002");
  check("[strip] a voice span per placed line", await b.js("document.querySelectorAll('#strip rect.voice').length") === 3,
        await b.js("document.querySelectorAll('#strip rect.voice').length"));
  check("[strip] speech is estimated before a first play",
        (await b.js("document.getElementById('strip-mode').textContent")).startsWith("estimated at"), "");
  check("[strip] the close times are labelled as estimates",
        (await b.js("document.getElementById('close-note').textContent")).startsWith("Box close times are estimates"), "");
  check("[strip] by default nothing runs over a voice (on demand; the summary waits before line 1)",
        await b.js("document.querySelectorAll('#strip rect.speech.warn').length") === 0,
        await b.js("[...document.querySelectorAll('#strip rect.speech')].map(r => r.getAttribute('class')).join()"));
  await placeAndRebuild("reading pause"); // this visit only: a placement that runs over a voice in the demo
  check("[strip] speech over a voice is in the warning colour",
        await b.js("document.querySelectorAll('#strip rect.speech.warn').length") > 0,
        await b.js("[...document.querySelectorAll('#strip rect.speech')].map(r => r.getAttribute('class')).join()"));
  check("[strip] the strip is an image with a name", await b.js(
    "document.querySelector('#strip svg')?.getAttribute('role') === 'img'"
    + " && document.querySelector('#strip svg').getAttribute('aria-label').length > 10"), "");
  await openText("demo_002:3");
  const names = await b.js("[...document.querySelectorAll('#script .editor textarea')].map(t => t.labels[0]?.firstChild.textContent)");
  check("[editor] each textarea is named by its own label, Brief and Full", names.join() === "Brief,Full"
        && await b.js("new Set([...document.querySelectorAll('#script .editor textarea')].map(t => t.id)).size === 2"), J(names));
  await press(b, "Escape");
  // a long voice name (Edge lists "Microsoft ... Online (Natural) - English (United States)") must not widen the page
  await b.js(`(() => { const o = document.createElement("option"); o.value = "long";
    o.textContent = "Microsoft Aria Online (Natural) - English (United States) ".repeat(3);
    document.getElementById("voice").appendChild(o); return 0; })()`);
  check("[layout] a long voice name does not make the page wider than the window",
        await b.js("document.documentElement.scrollWidth <= window.innerWidth"),
        await b.js("document.documentElement.scrollWidth + ' > ' + window.innerWidth"));
  await b.js("document.getElementById('pace-recorded').click()"); // a full play to the end needs no waiting at boxes
  await pauseAt(0);
  await b.js(`${V}.playbackRate = 4; ${V}.play().then(() => 0)`);
  await b.until(`${V}.ended`, 30000);
  check("[strip] after a full play the spans are measured",
        await b.js("document.getElementById('strip-mode').textContent") === "measured on the last play", "");
  await b.js(`${V}.playbackRate = 1; 0`);

  if (PART === "room") throw new Stop();
  // the speech rate (ADR 0093): nothing saves by itself; after a full play with a voice, Use this rate, with Undo
  const rateFile = join(demoFolder("fleet-review-listen-check"), "review", "speech-rate.json");
  check("[rate] after a full play with a voice, Use this rate shows", await b.until("!document.getElementById('use-rate').hidden", 3000), "");
  check("[rate] nothing was saved by itself", !existsSync(rateFile), "");
  await click(b, "#use-rate");
  await b.until("document.getElementById('toast').textContent.startsWith('Speech rate saved')", 5000);
  check("[rate] the rate is saved, with Undo", /^Speech rate saved: \d+\.\d characters a second\. Undo$/.test(await toastText())
        && existsSync(rateFile), await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  check("[rate] U undoes it: there was no rate before, so the file is gone", !existsSync(rateFile), "");
  check("[style] the Rate and T sliders are ink, not the browser's blue", (await b.js(`(() => {
    const p = document.createElement('span'); p.style.color = 'var(--ink)'; document.body.append(p);
    const ink = getComputedStyle(p).color; p.remove();
    return ['rate', 't-slider'].every(id => getComputedStyle(document.getElementById(id)).accentColor === ink); })()`)), "");
  // a rate is saved for one voice at one rate setting, so a change of either starts the measurement again
  const pickVoice = uri => b.js(`(() => { const s = document.getElementById('voice'); s.value = '${uri}';
    s.dispatchEvent(new Event('change')); return 0; })()`);
  const setRate = r => b.js(`(() => { const s = document.getElementById('rate'); s.value = '${r}';
    s.dispatchEvent(new Event('input')); return 0; })()`);
  const nSamples = () => b.js("ListenRoom.samples().length");
  const before = await nSamples();
  await pickVoice("stub2");
  check("[rate] another voice starts the measurement again", before > 0 && await nSamples() === 0,
        `${before} -> ${await nSamples()}`);
  await b.js("ListenRoom.say('a short line', 'reading'); 0");
  await b.until("ListenRoom.samples().length === 1", 3000);
  // a rate measured on one utterance is not a full play's: Use this rate waits for the next full play
  check("[rate] after a voice change, Use this rate waits for a full play", await b.js(
    "document.getElementById('use-rate').hidden && !ListenRoom.passDone()"), await b.js("ListenRoom.passDone()"));
  await setRate(1.5);
  check("[rate] another rate setting starts the measurement again", await nSamples() === 0, await nSamples());
  await setRate(1);
  await pickVoice("stub");
  await b.js("document.getElementById('pace-wait').click()"); // the default pacing, as the page offers it
  await unfold();
  await click(b, "#copy-settings");
  await sleep(200);
  const settings = await b.js("document.getElementById('settings-text').textContent");
  check("[copy settings] the summary lists the switches and the pacing",
        settings.includes("summary_mode = queue") && settings.includes("Pacing: wait at boxes."), settings);
  await b.js("document.getElementById('pace-recorded').click()");

  // the script (ADR 0093): lines and texts in time order beside the player; an editor in place, one at a time
  await open("d1-s002", null);
  const order = await b.js("[...document.querySelectorAll('#script > li')].map(li => li.dataset.id || 'line ' + li.dataset.line).join()");
  check("[script] the lines and the texts in time order", order === await b.js(
    "ListenReview.scriptRows(ListenRoom.data, ListenReview.itemsOf(ListenRoom.data.machine)).map(r => r.kind === 'line' ? 'line ' + r.key : r.id).join()")
    && order.startsWith("summary,line "), order);
  check("[script] a text's place is in words", await b.js(`${row("demo_002:4")}.querySelector('.k').textContent`) === "At Bram's line",
        await b.js(`${row("demo_002:4")}.querySelector('.k').textContent`));
  check("[script] Hearing starts on Pass 2", await b.js("document.querySelector('#hear-seg [data-col=machine]').getAttribute('aria-pressed')") === "true", "");
  await openText("demo_002:3");
  await openText("demo_002:4");
  check("[script] one editor at a time, aria-expanded on its row", await b.js(`document.querySelectorAll('#script .editor').length === 1
    && ${row("demo_002:4")}.querySelector('button').getAttribute('aria-expanded') === 'true'
    && ${row("demo_002:3")}.querySelector('button').getAttribute('aria-expanded') === 'false'`), "");
  await press(b, "Escape");
  check("[script] Esc closes the editor and returns focus to its row", await b.js(
    `document.querySelectorAll('#script .editor').length === 0 && document.activeElement === ${row("demo_002:4")}.querySelector('button')`), "");
  await b.js("(document.querySelector('#strip rect.speech[data-key]')?.dispatchEvent(new MouseEvent('click', { bubbles: true })), 0)");
  check("[strip] a speech block opens its text", await b.js("document.querySelectorAll('#script .editor').length") === 1, "");

  // an edit: counter near the cap, Save edits appears; a refused save; a saved one with Undo
  await open("d1-s002"); // hearing the draft
  await pauseAt(3.0);
  await type("draft", "demo_002:3", "brief", "x".repeat(121));
  check("[editor] the counter says how far over the cap", await b.js(
    `${ta("draft", "demo_002:3", "brief")}.closest('.field').querySelector('.count').textContent`) === "1 over", "");
  check("[editor] an edit shows Save edits and the count", await b.js(
    "!document.getElementById('save-edits').hidden && document.getElementById('dirty').textContent === '1 change not saved'"
    + " && !document.getElementById('save-edits').disabled && document.getElementById('save-edits').getAttribute('aria-describedby') === null"), "");
  await click(b, "#save-edits");
  const CAP = "line demo_002:3 brief is 121 characters; the cap is 120";
  await b.until(`document.getElementById('toast').textContent.includes(${J(CAP)})`, 5000);
  check("[editor] an edit over its cap is refused", (await toastText()).includes(CAP)
        && await b.js("document.getElementById('toast').classList.contains('error')"), await toastText());
  const edited = "The courier lifts a satchel from the cobbles.";
  await type("draft", "demo_002:3", "brief", edited);
  await press(b, "f");
  check("[editor] an edit is spoken before it is saved",
        await b.until(`window.__said.some(x => x.text === ${J(edited)})`, 3000), JSON.stringify(await said()));
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Draft saved.')", 5000);
  check("[save] Save edits says what it saved, with Undo", await toastText() === "Draft saved. Undo", await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  check("[save] Undo puts the earlier draft back", await b.js("ListenRoom.data.draft.lines.find(e => e.order === 3).brief") === brief3,
        await b.js("ListenRoom.data.draft.lines.find(e => e.order === 3).brief"));
  await type("draft", "demo_002:3", "brief", edited);
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Draft saved.')", 5000);
  await open("d1-s002");
  await openText("demo_002:3");
  check("[save] the saved draft is read back", await b.js(`${ta("draft", "demo_002:3", "brief")}.value`) === edited, "");
  await hearCol("machine");
  await openText("demo_002:3");
  const postsBefore = posts.length;
  await click(b, "#script .editor [data-act=use]");
  check("[editor] Use the draft's text copies it in, nothing saved", await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === edited
        && (await toastText()).startsWith("Draft's text copied in.") && posts.length === postsBefore
        && /^\d changes? not saved$/.test(await b.js("document.getElementById('dirty').textContent")),
        `${await toastText()} | ${await b.js("document.getElementById('dirty').textContent")} | ${posts.slice(postsBefore).join(" ")}`);
  check("[editor] after Use the draft's text, focus is on the brief", await b.js(
    `document.activeElement === ${ta("machine", "demo_002:3", "brief")}`), await b.js("document.activeElement?.outerHTML.slice(0, 80)"));
  // an edit after it drops its Undo: the Undo would put back a snapshot and lose the edit (the same text is typed back)
  await type("machine", "demo_002:3", "brief", edited);
  check("[editor] an edit after Use the draft's text drops its Undo", await b.js("!document.querySelector('#toast .undo')"), await toastText());
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Pass 2 edits saved.')", 5000);
  await open("d1-s002", null);
  await openText("demo_002:3");
  check("[save] a pass 2 edit is shown from the corrections log", await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === edited, "");

  // half-saved (Review Focus 3): the draft saves, pass 2 is refused; the error toast keeps the draft's Undo
  // (d1-s002's pass 2 is v1: its route checks the caps, not the scaffolding guard, so pass 2's brief is over its cap)
  await type("draft", "demo_002:4", "brief", "The bell rings once.");
  await type("machine", "demo_002:4", "brief", "x".repeat(121));
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Draft saved; pass 2 edits not saved:')", 5000);
  check("[save] half-saved: says which part, keeps the draft's Undo, pass 2 stays unsaved", await b.js(
    "document.getElementById('toast').classList.contains('error') && !!document.querySelector('#toast .undo')"
    + " && document.getElementById('dirty').textContent !== ''"), await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  const halfUndo = await b.js(`({ draft: ListenRoom.data.draft.lines.find(e => e.order === 4).brief,
    machine: ${ta("machine", "demo_002:4", "brief")}?.value, dirty: document.getElementById('dirty').textContent })`);
  check("[save] the half-saved Undo puts the draft back and leaves pass 2's edit unsaved", halfUndo.draft === brief4
        && halfUndo.machine === "x".repeat(121) && halfUndo.dirty === "1 change not saved", J(halfUndo));
  // a save that worked is said as saved even when the reload after it fails (the page's next GET .../listen fails once)
  await open("d1-s002");
  await type("draft", "demo_002:4", "brief", "The bell rings twice.");
  await b.js(`(() => { const real = window.fetch;
    window.fetch = (u, o) => /\\/listen$/.test(String(u)) ? (window.fetch = real, Promise.resolve(new Response("down", { status: 503 }))) : real(u, o);
    return 0; })()`);
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Draft saved')", 5000);
  check("[save] a failed reload after a save still says what saved, with Undo", await toastText() === "Draft saved. Undo"
        && await b.js("document.getElementById('dirty').textContent") === "", await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);

  // Speak and Play from here, in the open editor only
  await open("d1-s002", null);
  await openText("demo_002:4");
  const m4 = { brief: await b.js(`${ta("machine", "demo_002:4", "brief")}.value`), full: await b.js(`${ta("machine", "demo_002:4", "full")}.value`) };
  check("[editor] Speak and Play from here live in the open editor only", await b.js(
    "document.querySelectorAll('#script [data-act=speak]').length === 1 && document.querySelectorAll('#script [data-act=from]').length === 1"), "");
  await pauseAt(3.0);
  await click(b, "#script .editor [data-act=speak]");
  await b.until("window.__said.length === 2", 10000);
  check("[editor] Speak says that text's brief and full text", (await said()).map(x => x.text).join("|") === `${m4.brief}|${m4.full}`,
        JSON.stringify(await said()));
  await pauseAt(0.5);
  const want = await b.js("ListenRoom.data.lines.find(l => l.order === 4).t - ListenRoom.data.clip_start - ListenRoom.data.model.next_line_lead_s.value");
  await b.js(`${V}.playbackRate = 0.25; 0`);
  await click(b, "#script .editor [data-act=from]");
  const at = await b.js(`${V}.currentTime`);
  await b.js(`${V}.pause(); ${V}.playbackRate = 1; ListenRoom.cut(ListenPlan.ALL); 0`);
  check("[editor] Play from here starts at the line's start minus the lead", at >= want - 0.05 && at < want + 0.2, `${at} (wanted ${want})`);
  const typed = "A satchel rests by the courier.";
  await type("machine", "demo_002:3", "brief", typed);
  await pauseAt(3.0);
  await press(b, "f");
  check("[script] F reads the column being heard", await b.until(`window.__said[0]?.text === ${J(typed)}`, 3000), JSON.stringify(await said()));

  // T: the preview's sentence names the moved shots and entries; Save T with Undo; its reason while unchanged
  await open("d1-s002");
  await unfold();
  check("[T] Save T starts disabled, T is unchanged", await b.js(
    "document.getElementById('save-t').disabled && document.getElementById('t-why').textContent === 'T is unchanged'"
    + " && document.getElementById('save-t').getAttribute('aria-describedby') === 't-why'"), "");
  await b.js("ListenRoom.data.draft.lines.find(l => l.order === 3).shots.push(1); 0");
  await setT(1.0);
  check("[T] a shot that falls back to the summary is named", (await b.js("document.getElementById('t-new').textContent"))
        .includes("shot 1 moves to the summary"), await b.js("document.getElementById('t-new').textContent"));
  await setT(1.5);
  const tNew = await b.js("document.getElementById('t-new').textContent");
  check("[T] the slider names a moved shot and new and lost entries", tNew.startsWith("At T = 1.50 s, ")
        && tNew.includes("shot 3 moves to line 5") && tNew.includes("would get an entry: line 5")
        && tNew.includes("would lose its entry: line 4"), tNew);
  const tBefore = await b.js("ListenRoom.data.config.snap_t");
  check("[T] an enabled Save T has no aria-describedby link",
        await b.js("!document.getElementById('save-t').disabled && document.getElementById('save-t').getAttribute('aria-describedby') === null"), "");
  await click(b, "#save-t");
  await b.until("document.getElementById('toast').textContent.startsWith('T saved')", 5000);
  check("[T] Save T, with Undo", await toastText() === "T saved: 1.50 s. Undo", await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  check("[T] Undo puts the earlier T back", await b.js("ListenRoom.data.config.snap_t") === tBefore, "");

  // a scene with no draft: the empty state's one button
  const draftFile = join(demoFolder("fleet-review-listen-check"), "d1-s001", "pass2-draft.json");
  const original = readFileSync(draftFile);
  try {
    unlinkSync(draftFile);
    await open("d1-s001");
    check("[empty] with no draft and no pass 2 output, Start a draft", await b.js(
      "!document.getElementById('script-empty').hidden && document.getElementById('draft-create') !== null"), "");
    await click(b, "#draft-create");
    check("[empty] Start a draft says so and shows the draft's texts",
          await b.until("document.getElementById('toast').textContent === 'Draft started.'", 5000)
          && await b.js("document.querySelectorAll('#script li.text').length === 4"), await toastText());
  } finally {
    writeFileSync(draftFile, original);
  }

  // the movie
  await open("d1-s001");
  check("[strip] a gap per movie entry", await b.js("document.querySelectorAll('#strip rect.gap').length") === 2, "");
  check("[strip] the overrunning brief is marked", await b.js(
    "[...document.querySelectorAll('#strip rect.overrun')].map(r => r.dataset.key).join()") === "demo_001:1"
    && await b.js("document.querySelector('#strip rect.gap[data-overrun]')?.dataset.key") === "demo_001:1", "");
  await openText("demo_001:1");
  check("[editor] a quiet moment's fit is a fact", (await b.js("document.querySelector('#script .editor p.dim')?.textContent || ''"))
        .startsWith("The quiet moment fits about "), "");
  check("[pacing] a movie offers As recorded only, with the reason", await b.js(
    "document.getElementById('pace-wait').disabled && document.getElementById('pace-why').textContent === 'Movies have no text boxes'"), "");
  check("[T] the T preview is off for a movie", await b.js("document.getElementById('t-slider').disabled"), "");

  // -- ADR 0056 off the grid: d1-s008's start is corrected to 151.2, so its clip is cut from snap(151.2) = 151.0 and
  // clip time = source seconds - 151.0. Line 16 (Bram) is at 154.0 (clip 3.0), line 17 (Ilse) at 164.0 (clip 13.0).
  // Each check below fails if a conversion counts from the scene start (151.2) or from source seconds.
  await open("d1-s008");
  const off = await b.js(`fetch(${V}.src).then(r => { r.body.cancel(); const d = document.getElementById('listen').dataset;
    return [r.headers.get('X-Preview-Start'), d.clipStart, d.start]; })`);
  check("[off grid] the preview starts at the snapped clip start, not the scene start",
        off[0] === "151.000" && off[1] === "151.000" && off[2] === "151.200", JSON.stringify(off));
  const viewBox = await b.js("document.querySelector('#strip svg').getAttribute('viewBox')");
  check("[off grid] the strip is the clip's length (172.0 - 151.0 s)", viewBox === "0 0 2100 40", viewBox);
  // A before the first box: 2.9 s is source 153.9 (line 16 is next); counted from 151.2 it would be 154.1 (line 17)
  // (slowed to a tenth, so the clock barely moves while press() waits for the seek: 0.2 s off must show)
  await pauseAt(2.9);
  await b.js(`${V}.playbackRate = 0.1; 0`);
  await press(b, "a");
  const offJump = await b.js(`${V}.currentTime`);
  await b.js(`${V}.pause(); ${V}.playbackRate = 1; 0`);
  check("[off grid] A before the first box jumps to line 16's clip start minus 0.3 s (2.7 s)",
        offJump >= 2.69 && offJump < 2.8, offJump);
  // a seek before the first box (clip 3.0) forgets who was named; a seek after it does not
  await playFrom(2.0);
  await b.until(clipIs(3.3), 5000);
  await playFrom(2.9);
  await b.until(clipIs(3.3), 5000);
  s = await said();
  check("[off grid] a seek to 2.9 s, before the first box, says the name again", s.some(x => x.text === "Bram"),
        JSON.stringify(s));
  await playFrom(12.0);
  await b.until(clipIs(13.3), 5000);
  await playFrom(12.5);
  await b.until(clipIs(13.3), 5000);
  s = await said();
  check("[off grid] a seek to 12.5 s, after the first box, does not say a name twice", !s.some(x => x.text === "Ilse"),
        JSON.stringify(s));
  await b.js(`${V}.pause(); 0`);
  // the panel's rows, on a draft started for this check: the demo has no shots for d1-s008, so a shot list (one shot
  // on each line) is written for it; both are taken away after it
  const offDir = join(demoFolder("fleet-review-listen-check"), "d1-s008"), zero64 = "0".repeat(64);
  try {
    rmSync(offDir, { recursive: true, force: true }); // a killed run may have left its draft behind
    mkdirSync(offDir, { recursive: true });
    writeFileSync(join(offDir, "manifest.tsv"), ["shot\tpiece\tstart\tlength\tfile\tsha256",
      ...[[151.2, 2.8], [154.0, 10.0], [164.0, 8.0]].map(([t, n], i) =>
        `00${i + 1}\t1\t${t.toFixed(3)}\t${n.toFixed(3)}\tshots/${zero64}.mp4\t${zero64}`)].join("\n") + "\n");
    await click(b, "#draft-create");
    await b.until("document.getElementById('toast').textContent === 'Draft started.'", 5000);
    const row16 = await b.js("[...document.querySelectorAll('#script li.line')].find(li => li.dataset.line.endsWith(':16'))?.querySelector('.t').textContent");
    check("[off grid] a line's time is clip time (line 16 at 0:03)", row16 === "0:03", `${row16} (${await toastText()})`);
    await pauseAt(0.5);
    await b.js(`${V}.playbackRate = 0.1; 0`);
    await openText(await b.js("ListenRoom.data.draft.entries.find(e => e.order === 16).id"));
    await click(b, "#script .editor [data-act=from]");
    const offPlay = await b.js(`${V}.currentTime`);
    await b.js(`${V}.pause(); ${V}.playbackRate = 1; ListenRoom.cut(ListenPlan.ALL); 0`);
    check("[off grid] Play from here starts at line 16's clip start minus 0.3 s (2.7 s)",
          offPlay >= 2.69 && offPlay < 2.8, offPlay);
  } finally {
    rmSync(offDir, { recursive: true, force: true });
  }
  // a movie's gaps count from its scene start: the page's copy of d1-s001 is given a start of 0.3 s on its 0.0 clip
  // (snap(0.3) = 0.0), the shape an off-grid movie has; nothing is saved
  await open("d1-s001");
  const gapAt1 = await b.js("ListenRoom.data.draft.lines.find(e => e.order === 1).at");
  await b.js("ListenRoom.data.start = 0.3; 0");
  await setSwitch("movie_gap_text_auto", true); // a switch change redraws the strip
  const gapX = await b.js("document.querySelector('#strip rect.gap[data-key=\"demo_001:1\"]').getAttribute('x')");
  check("[off grid] a movie's gap is drawn at scene start + at, in clip seconds",
        gapX === ((0.3 + gapAt1) * 100).toFixed(1), `${gapX} (wanted ${((0.3 + gapAt1) * 100).toFixed(1)})`);

  // -- Task 13: a pass2-v2 scene (d1-s003: orientation, one detail box, one essential silent entry), beside the v1 ones
  const v2File = join(demoFolder("fleet-review-listen-check"), "d1-s003", "pass2-draft.json");
  const v2Before = readFileSync(v2File);
  await open("d1-s003");
  const v2Doc = await b.js("ListenRoom.data.draft"), orient = v2Doc.entries.find(e => e.id === "orientation");
  const boxId = "box:demo_003:6", boxBrief = v2Doc.entries.find(e => e.id === boxId).brief;
  const v2Rows = await b.js("[...document.querySelectorAll('#script li.text')].map(li => li.dataset.id).join()");
  check("[v2] the typed rows render, a row per entry, in the script's order", v2Rows === await b.js(
    "ListenReview.scriptRows(ListenRoom.data, ListenReview.itemsOf(ListenRoom.data.draft)).filter(r => r.kind === 'text').map(r => r.id).join()")
    && [...v2Rows.split(",")].sort().join() === ["orientation", boxId, "silent:1"].sort().join(), v2Rows);
  const v2Time = await b.js("[...document.querySelectorAll('#script li.line')].find(li => li.dataset.line.endsWith(':6'))?.querySelector('.t').textContent");
  check("[v2] the box's line gives its clip time (line 6 at 0:03)", v2Time === "0:03", v2Time);
  await setSwitch("verbosity", "essential");
  await playFrom(0);
  check("[v2] the orientation is said", await b.until(
    `window.__said.some(x => x.text === ${J(orient.brief)})`, 5000), JSON.stringify(await said()));
  const o1 = (await said()).find(x => x.text === orient.brief);
  check("[v2] the orientation starts at summary_delay_s (0.5 s), past the fade from black", Math.abs(o1.at - 0.5) < 0.3,
        JSON.stringify(o1));
  await sleep(1000);
  const heldAt = await b.js(`${V}.currentTime`);
  check("[v2] the video is held while the orientation is spoken", heldAt - o1.at < 0.3
        && !(await said()).find(x => x.text === orient.brief).end, `${o1.at} -> ${heldAt}`);
  check("[v2] it plays on, and waits at the box", await b.until(`${V}.paused && ${V}.currentTime > 2.9`, 15000), "");
  await sleep(300);
  check("[v2, essential] a detail box is cued, not spoken", (await log()).some(l => l.source === "cue")
        && !(await said()).some(x => x.text === boxBrief), JSON.stringify((await said()).map(x => x.text)));
  await press(b, "f");
  check("[v2, essential] F reads the detail box", await b.until(
    `window.__said.some(x => x.text === ${J(boxBrief)})`, 3000), "");
  await b.js(`ListenRoom.cut(ListenPlan.ALL); ${V}.pause(); 0`);
  // the guard: a spoken text with a line number is refused on save, and the file stays as it was
  await type("draft", boxId, "brief", "As in line 12.");
  await click(b, "#save-edits");
  check("[v2] the guard refuses scaffolding on save", await b.until(
    "document.getElementById('toast').textContent.includes('holds scaffolding')", 5000), await toastText());
  check("[v2] the refused draft file is unchanged", readFileSync(v2File).equals(v2Before), "");
  await b.js("ListenRoom.cut(ListenPlan.ALL); 0");

  // -- the current-row bar and the playing line (ADR 0093): the text being said carries aria-current until its speech
  // ends; the open box's line row is on (ink)
  await open("d1-s002", "draft");
  await pauseAt(3.0);
  const curWant = await b.js("ListenReview.idOf(ListenRoom.entries(), ListenPlan.inEffect(ListenRoom.data, ListenRoom.entries(), 3.0).key)");
  const curRows = () => b.js("[...document.querySelectorAll('#script li.text[aria-current=true]')].map(li => li.dataset.id).join()");
  await press(b, "f");
  await b.until("window.__said.some(x => x.end === undefined)", 3000);
  check("[script] the text being said carries the current-row bar", !!curWant && await curRows() === curWant,
        `${await curRows()} (wanted ${curWant})`);
  await b.until("window.__said.length >= 1 && window.__said.every(x => x.end !== undefined)", 10000);
  await sleep(100);
  check("[script] the bar leaves when its speech ends", await curRows() === "", await curRows());
  const lineWant = await b.js("(l => l ? ListenPlan.keyOf(l) : '')(ListenRoom.openLine())");
  await sleep(200); // a tick or two
  const linesOn = await b.js("[...document.querySelectorAll('#script li.line.on')].map(li => li.dataset.line).join()");
  check("[script] the open box's line row is on", lineWant !== "" && linesOn === lineWant, `${linesOn} (wanted ${lineWant})`);

  // -- the primary (ADR 0093): Play from start until every text is heard, then Mark texts reviewed; Undo reverts it
  await open("d1-s001", null);
  const noV2 = await b.js(`(() => ({ p: document.getElementById('primary').textContent, off: document.getElementById('primary').disabled,
    fact: document.querySelector('.phead .pstat .dim')?.textContent, pill: !!document.querySelector('.phead .pstat .pill') }))()`);
  check("[primary] no pass 2 draft: Play from start, and a muted fact instead of a pill",
        noV2.p === "Play from start" && !noV2.off && noV2.fact === "No pass 2 draft" && !noV2.pill, J(noV2));
  const linkOf = () => b.js("document.getElementById('primary').getAttribute('aria-describedby')");
  check("[primary] with no reason, no aria-describedby link", await linkOf() === null, await linkOf());
  // nothing is counted with no pass 2 v2 draft, so Play from start leaves Hearing where the maintainer put it
  // (d1-s002: a v1 pass2.json beside the hand draft, so there are two columns to pick from)
  await open("d1-s002", null);
  const picked = await b.js("Object.keys(ListenRoom.sources).find(c => c !== ListenRoom.countCol()) || ''");
  if (picked) await b.js(`ListenRoom.speakFrom(${J(picked)}), 0`);
  await click(b, "#primary");
  const hearingNow = await b.js("ListenRoom.speaking()");
  await b.js(`${V}.pause(); ListenRoom.cut(ListenPlan.ALL); 0`);
  check("[primary] no pass 2 draft: Play from start does not switch Hearing", picked !== "" && hearingNow === picked,
        `${hearingNow} (picked ${picked || "none: one column only"}, counted ${await b.js("ListenRoom.countCol()")})`);
  const noMachine = await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
    const real = window.fetch;
    window.fetch = (u, o) => real(u, o).then(r => !/\\/api\\/scene\\/d1-s003\\/listen$/.test(String(u)) ? r
      : r.json().then(d => new Response(JSON.stringify({ ...d, machine: null }), { status: 200,
          headers: { "content-type": "application/json" } })));
  })()` });
  await open("d1-s003", null);
  check("[primary] a pass 2 draft the room could not load: disabled, with the reason", (p => p.off
    && /could not load this scene's pass 2 texts: reload/.test(p.why))(await prim()), J(await prim()));
  await b.send("Page.removeScriptToEvaluateOnNewDocument", { identifier: noMachine.result.identifier });
  await b.js("sessionStorage.clear(), 0");
  await open("d1-s003", null);
  // the queue's reason for unreviewed pass 2 texts (pass2review.py); one card per scene joins its sentences
  const WAITING = "The pass 2 texts are waiting for you.";
  const queueOf = () => b.js(`fetch('/api/queue').then(r => r.json()).then(q => q.filter(i => i.scene === 'd1-s003').map(i => i.reason).join(' '))`);
  check("[primary] before anything is heard: Play from start, the count, the pill says not reviewed", (p => p.label === "Play from start"
    && !p.off && p.why === "0 of 3 texts heard")(await prim()) && (await pillOf()) === "pill todo not reviewed"
    && (await queueOf()).includes(WAITING), J(await prim()));
  check("[primary] its reason is linked while it holds one", await linkOf() === "primary-why", await linkOf());
  await b.js("document.getElementById('pace-recorded').click()");
  await click(b, "#primary");
  await b.until("ListenRoom.heard().size >= 1", 15000);
  await b.js(`${V}.pause(); ListenRoom.cut(ListenPlan.ALL); 0`);
  check("[primary] part way: Keep listening, with the count", (p => p.label === "Keep listening" && /^[12] of 3 texts heard$/.test(p.why))(await prim()),
        J(await prim()));
  const keepAt = await b.js("Math.max(0, ListenReview.firstUnheardAt(ListenReview.hearable(ListenRoom.data, ListenRoom.sources.machine, ListenRoom.sw), ListenRoom.heard()) - ListenRoom.data.model.next_line_lead_s.value)");
  await b.js(`${V}.playbackRate = 0.1; 0`);
  await click(b, "#primary");
  const keptAt = await b.js(`${V}.currentTime`);
  check("[primary] Keep listening starts at the first unheard text, less the lead", Math.abs(keptAt - keepAt) < 0.2, `${keptAt} (wanted ${keepAt})`);
  await b.js(`${V}.playbackRate = 4; 0`);
  await b.until(`${V}.ended`, 30000);
  await b.js(`${V}.playbackRate = 1; 0`);
  check("[script] every text says ✓ heard (or over a voice)", await b.js(
    "(s => s.length === 3 && s.every(s => s.textContent === '✓ heard' || !!s.querySelector('.pill.bad')))([...document.querySelectorAll('#script li.text .st')])"),
    await b.js("document.querySelectorAll('#script li.text').length"));
  // nothing pressed on load: the model's importance is a suggestion; Mark waits for every importance
  check("[importance] all heard: Mark texts reviewed waits for 2 importances", (p => p.label === "Mark texts reviewed" && p.off
    && p.why === "2 texts need an importance")(await prim()), J(await prim()));
  await openText("box:demo_003:6");
  check("[importance] nothing pressed on load, the suggestion is a fact", await b.js(
    "!document.querySelector('#script .editor [data-decision] [aria-pressed=true]')"
    + " && document.querySelector('#script .editor .imp .dim').textContent === 'Suggested: detail'"), "");
  const m1 = await b.js(`${ta("machine", "box:demo_003:6", "brief")}.value`);
  await type("machine", "box:demo_003:6", "brief", `${m1} Again.`);
  check("[save] Save edits waits for every importance in pass 2", await b.js(
    "document.getElementById('save-edits').disabled && document.getElementById('save-why').textContent === '2 texts need an importance'"
    + " && document.getElementById('save-edits').getAttribute('aria-describedby') === 'save-why'"), "");
  check("[primary] a text edit blocks marking: Save your edits first", (await prim()).why === "Save your edits first", J(await prim()));
  await type("machine", "box:demo_003:6", "brief", m1);
  await click(b, "#use-suggested");
  check("[importance] Use suggested for the rest, with Undo", (await toastText()) === "Suggested importance used for 2 texts. Undo", await toastText());
  check("[primary] importance answers go with the mark: Mark texts reviewed is enabled", (p => p.label === "Mark texts reviewed" && !p.off)(await prim()),
        J(await prim()));
  await click(b, "#primary");
  await b.until("document.getElementById('toast').textContent.startsWith('Texts marked reviewed.')", 5000);
  check("[mark] the toast, the pill and the primary", (await pillOf()) === "pill ok texts reviewed"
        && (await prim()).why === "Reviewed on this pass 2 draft" && !(await queueOf()).includes(WAITING), await toastText());
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  check("[mark] U reverts the mark: not reviewed, the importances empty again", (await pillOf()) === "pill todo not reviewed"
        && (await prim()).why === "2 texts need an importance" && (await queueOf()).includes(WAITING), J(await prim()));
  // controller ruling: on a pass2-v2 scene, Save edits on pass 2 is itself a review (the /pass2 correction is the one
  // the pill reads), so the pill says texts reviewed, from the server's GET after the save; its Undo reverts that too
  await click(b, "#use-suggested");
  await type("machine", "box:demo_003:6", "brief", m1.slice(0, -1));
  await click(b, "#save-edits");
  await b.until("document.getElementById('toast').textContent.startsWith('Pass 2 edits saved.')", 5000);
  check("[save] on a v2 scene, Save edits on pass 2 marks the texts reviewed", (await pillOf()) === "pill ok texts reviewed"
        && !(await queueOf()).includes(WAITING), `${await pillOf()} | ${await toastText()}`);
  await press(b, "u");
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  check("[save] U reverts that save: not reviewed again", (await pillOf()) === "pill todo not reviewed"
        && (await queueOf()).includes(WAITING), await pillOf());
  // Mark, then a page load: the pill and the pressed importance come from the server
  await click(b, "#use-suggested");
  await click(b, "#primary");
  await b.until("document.getElementById('toast').textContent.startsWith('Texts marked reviewed.')", 5000);
  await open("d1-s003", null);
  check("[mark] a reload says reviewed from the server", (await pillOf()) === "pill ok texts reviewed", await pillOf());
  await openText("box:demo_003:6");
  check("[importance] an answer saved before is pressed on load, with data-saved", await b.js(
    "!!document.querySelector('#script .editor [data-decision] [data-imp=detail][aria-pressed=true][data-saved]')"
    + " && !document.querySelector('#script .editor [data-decision] [data-imp=essential][aria-pressed=true]')"), "");
  await b.js("sessionStorage.clear(), 0");

  // over a voice: the row's pill follows the plan. The defaults run nothing over a voice ([strip] above), so the
  // reading pause is set for this visit (nothing is saved); a switch change rebuilds the plan and the rows' marks
  await open("d1-s002", null);
  await b.js("ListenRoom.sw.description_placement = 'reading pause'; ListenRoom.speakFrom(ListenRoom.speaking()); 0");
  const overVoice = await b.js(`(() => {
    const want = [...ListenReview.overVoiceIds(ListenPlan.simulate(ListenRoom.data, ListenRoom.entries(), ListenRoom.sw, ListenRoom.cps()))].sort().join();
    const got = [...document.querySelectorAll('#script li.text')].filter(li => li.querySelector('.st .pill.bad')).map(li => li.dataset.id).sort().join();
    return { want, got }; })()`);
  check("[script] a text over a voice carries the bad pill", overVoice.want !== "" && overVoice.want === overVoice.got, J(overVoice));

  // narrow screens (Review Focus 5): the player above the script, not sticky, nothing sideways
  await b.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await open("d1-s003", null);
  check("[narrow] the player is above the script and not sticky; no sideways scroll", await b.js(`(() => {
    const pl = document.querySelector('.player'), sc = document.getElementById('script');
    return getComputedStyle(pl).position !== 'sticky' && pl.getBoundingClientRect().bottom <= sc.getBoundingClientRect().top + 1
      && document.documentElement.scrollWidth <= window.innerWidth; })()`), "");
  await b.send("Emulation.clearDeviceMetricsOverride");

  check("nothing was fetched from outside the app", offsite.length === 0, offsite.join(" ") || "none");
} catch (e) {
  if (!(e instanceof Stop)) check("harness", false, e.stack);
} finally {
  b?.close();
  demo?.stop();
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  await sleep(600);
  process.exit(ok ? 0 : 1);
}
