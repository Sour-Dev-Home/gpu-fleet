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
  const offsite = [];
  b.on(e => {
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
  const type = (col, key, field, text) => b.js(`(() => { const t = ${ta(col, key, field)}; t.value = ${JSON.stringify(text)};
    t.dispatchEvent(new Event('input')); return 0; })()`);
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
  check("unplaced lines are counted and listed", await b.js("document.getElementById('unplaced-title').textContent")
        === "Not placed: 1 line", await b.js("document.getElementById('unplaced').textContent"));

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
  if (PART !== "room") { // a panel check (Task 5 rewrites the panel); the room part skips it
    const names = await b.js("[...document.querySelectorAll('.entry-grid textarea')].map(t => t.getAttribute('aria-label'))");
    check("[panel] each textarea is named by its row and column, and the names are unique",
          names.length === 12 && new Set(names).size === 12 && names.includes("line 3, Draft, brief")
          && names.includes("summary, Pass 2, full"), JSON.stringify(names));
  }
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
  // the speech rate and copy settings
  check("[rate] a play with a voice measures the rate", await b.until("!document.getElementById('save-rate').disabled", 3000),
        await b.js("document.getElementById('rate-out').textContent"));
  check("[rate] an enabled Save speech rate has no aria-describedby link",
        await b.js("document.getElementById('save-rate').getAttribute('aria-describedby') === null"), "");
  await click(b, "#save-rate");
  await b.until("document.getElementById('toast').textContent.startsWith('Speech rate saved')", 5000);
  check("[rate] the rate is saved", /^Speech rate saved: \d+(\.\d+)? characters a second$/.test(await toastText()),
        await toastText());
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

  // the panel: side by side, the open row, cap refusal, a saved edit that is spoken, a pass 2 correction
  check("[panel] the draft and pass 2 side by side", await b.js(
    "document.querySelector('.entry-grid.cols-2') !== null && document.querySelectorAll('.entry-row[data-key]').length === 3"), "");
  check("[panel] the draft is spoken by default", await b.js("document.getElementById('speak-draft').checked"), "");
  await pauseAt(3.0);
  await sleep(200);
  check("[panel] the open box's entry is highlighted",
        await b.js("document.querySelector('.entry-row.open')?.dataset.key") === "demo_002:3",
        await b.js("document.querySelector('.entry-row.open')?.dataset.key"));
  await type("draft", "demo_002:3", "brief", "x".repeat(121));
  check("[panel] the counter marks a brief over its cap", await b.js(
    `${ta("draft", "demo_002:3", "brief")}.closest('.field').querySelector('.counter.over') !== null`), "");
  await click(b, "#draft-save");
  // wait for the cap message itself: a headless clipboard refusal (copy settings) may already have left .error
  const CAP = "line demo_002:3 brief is 121 characters; the cap is 120";
  await b.until(`document.getElementById('toast').textContent.includes(${JSON.stringify(CAP)})`, 5000);
  check("[panel] an edit over its cap is refused", (await toastText()).includes(CAP)
        && await b.js("document.getElementById('toast').classList.contains('error')"), await toastText());
  const edited = "The courier lifts a satchel from the cobbles.";
  await type("draft", "demo_002:3", "brief", edited);
  await press(b, "f");
  check("[panel] an edit is spoken before it is saved",
        await b.until(`window.__said.some(x => x.text === ${JSON.stringify(edited)})`, 3000), JSON.stringify(await said()));
  await click(b, "#draft-save");
  await b.until("document.getElementById('toast').textContent === 'Draft saved'", 5000);
  await open("d1-s002");
  check("[panel] the saved draft is read back", await b.js(`${ta("draft", "demo_002:3", "brief")}.value`) === edited,
        await b.js(`${ta("draft", "demo_002:3", "brief")}.value`));
  await click(b, '.use-draft[data-key="demo_002:3"]');
  check("[panel] 'Use the draft's text' copies it into pass 2's column",
        await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === edited, "");
  await click(b, "#pass2-save");
  await b.until("document.getElementById('toast').textContent === 'Pass 2 edit recorded in the corrections log'", 5000);
  await open("d1-s002");
  check("[panel] a pass 2 edit is shown from the corrections log",
        await b.js(`${ta("machine", "demo_002:3", "brief")}.value`) === edited, "");

  // one entry on its own, from the pass 2 column: its brief, then its full text
  const m4 = { brief: await b.js(`${ta("machine", "demo_002:4", "brief")}.value`),
               full: await b.js(`${ta("machine", "demo_002:4", "full")}.value`) };
  await pauseAt(3.0);
  await click(b, '.speak[data-col="machine"][data-key="demo_002:4"]');
  await b.until("window.__said.length === 2", 10000);
  check("[panel] Speak says that entry's brief and full text on its own",
        (await said()).map(x => x.text).join("|") === `${m4.brief}|${m4.full}`, JSON.stringify(await said()));
  // Play from here: the line's start minus the lead
  await pauseAt(0.5);
  const want = await b.js("ListenRoom.data.lines.find(l => l.order === 4).t - ListenRoom.data.clip_start"
                          + " - ListenRoom.data.model.next_line_lead_s.value");
  await b.js(`${V}.playbackRate = 0.25; 0`); // slow, so the time it takes to click barely moves the clock
  await click(b, '.play[data-key="demo_002:4"]');
  const at = await b.js(`${V}.currentTime`);
  await b.js(`${V}.pause(); ${V}.playbackRate = 1; ListenRoom.cut(ListenPlan.ALL); 0`);
  check("[panel] Play from here starts at the line's start minus the lead", at >= want - 0.05 && at < want + 0.2,
        `${at} (wanted ${want})`);
  // the other source: with Speak the pass 2 column chosen, F reads pass 2's text
  const typed = "A satchel rests by the courier.";
  await type("machine", "demo_002:3", "brief", typed);
  await click(b, "#speak-machine");
  await pauseAt(3.0);
  await press(b, "f");
  check("[panel] choosing Speak the pass 2 text makes the room speak that column",
        await b.until(`window.__said[0]?.text === ${JSON.stringify(typed)}`, 3000), JSON.stringify(await said()));
  // a shot that the draft joined to a line but T would leave in the summary (the demo's data never reaches this by
  // itself, so the page's copy of the draft is changed: nothing is saved)
  await b.js("ListenRoom.data.draft.lines.find(l => l.order === 3).shots.push(1); 0");
  await setT(1.0);
  check("[T] a shot that falls back to the summary is named", await b.js(
    "document.querySelector('.entry-row[data-key=\"demo_002:3\"] .moves').textContent")
    === "shot 1 moves to the summary at T = 1.00 s",
    await b.js("document.querySelector('.entry-row[data-key=\"demo_002:3\"] .moves').textContent"));

  // T: line 4's shot (26.5 s) moves to line 5 when T reaches 1.5 s (line 5 at 28.0 s)
  await setT(1.5);
  check("[T] the slider moves an entry to another line", await b.js(
    "document.querySelector('.entry-row[data-key=\"demo_002:4\"]').classList.contains('moving')")
    && (await b.js("document.querySelector('.entry-row[data-key=\"demo_002:4\"] .moves').textContent"))
      === "shot 3 moves to line 5 at T = 1.50 s",
    await b.js("document.querySelector('.entry-row[data-key=\"demo_002:4\"] .moves').textContent"));
  check("[T] new and lost entries are named", await b.js("document.getElementById('t-new').textContent")
        === "At T = 1.50 s, would get an entry: line 5; would lose its entry: line 4",
        await b.js("document.getElementById('t-new').textContent"));
  await unfold(); // T and the settings fold away in the rail (UI review M-10): open the fold, as a person would
  check("[T] an enabled Save T has no aria-describedby link",
        await b.js("!document.getElementById('save-t').disabled && document.getElementById('save-t').getAttribute('aria-describedby') === null"), "");
  await click(b, "#save-t");
  await b.until("document.getElementById('toast').textContent.startsWith('T saved')", 5000);
  check("[T] Save T", await toastText() === "T saved: 1.50 s; pass 2 reads it on its next run", await toastText());
  await setT(1.0);
  await click(b, "#save-t");
  // the reset must land before the next page load, or a later run of this check starts at T = 1.5
  await b.until("document.getElementById('toast').textContent.startsWith('T saved: 1.00 s')", 5000);

  // a scene with no draft: the panel offers to start one, and the T preview does not sit half-lit. The movie's draft
  // file is taken away for this and written back, byte for byte, before the next page load.
  const draftFile = join(demoFolder("fleet-review-listen-check"), "d1-s001", "pass2-draft.json");
  const original = readFileSync(draftFile);
  try {
    unlinkSync(draftFile);
    await open("d1-s001");
    check("[panel] with no draft and no pass 2 output the panel offers to start a draft",
          await b.js("document.getElementById('draft-create') !== null"), "");
    check("[T] with nothing to preview the readout is filled and Save T is off, its reason linked", await b.js(
      "document.getElementById('t-out').textContent !== '' && document.getElementById('save-t').disabled"
      + " && document.getElementById(document.getElementById('save-t').getAttribute('aria-describedby')).textContent.trim() !== ''"),
      await b.js("document.getElementById('t-out').textContent"));
    await click(b, "#draft-create");
    // a new draft is pass2-v2 (Task 13): the movie's skeleton is the card, two silent entries and the recap
    check("[panel] Start a draft says so and shows the draft's rows",
          await b.until("document.getElementById('toast').textContent === 'Draft started'", 5000)
          && await b.js("document.getElementById('draft-save') !== null"
                        + " && document.querySelectorAll('.entry-row[data-key]').length === 4"), await toastText());
  } finally {
    writeFileSync(draftFile, original);
  }

  // the movie: the overrunning brief is marked
  await open("d1-s001");
  check("[strip] a gap per movie entry", await b.js("document.querySelectorAll('#strip rect.gap').length") === 2, "");
  check("[strip] the overrunning brief is marked", await b.js(
    "[...document.querySelectorAll('#strip rect.overrun')].map(r => r.dataset.key).join()") === "demo_001:1"
    && await b.js("document.querySelector('#strip rect.gap[data-overrun]')?.dataset.key") === "demo_001:1", "");
  check("[panel] the movie entry says how long its brief needs", await b.js(
    `${ta("draft", "demo_001:1", "brief")}.closest('.field').querySelector('.gapinfo.over') !== null`), "");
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
    await b.until("document.getElementById('toast').textContent === 'Draft started'", 5000);
    const row16 = await b.js("document.querySelector('.entry-row[data-key$=\":16\"] .entry-label .dim')?.textContent");
    check("[off grid] a row's time is clip time (line 16 at 3.00 s)", row16?.startsWith("3.00 s"),
          `${row16} (${await toastText()})`);
    await pauseAt(0.5);
    await b.js(`${V}.playbackRate = 0.1; 0`);
    await click(b, '.play[data-key$=":16"]');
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
  // the panel's gap line says the same clip time (an edit redraws it; the same text is typed back)
  await type("draft", "demo_001:1", "brief", await b.js(`${ta("draft", "demo_001:1", "brief")}.value`));
  const gapLine = await b.js(`${ta("draft", "demo_001:1", "brief")}.closest('.field').querySelector('.gapinfo').textContent`);
  check("[off grid] a movie entry's gap line gives its at in clip seconds",
        gapLine.startsWith(`at ${(0.3 + gapAt1).toFixed(2)} s`), gapLine);

  // -- Task 13: a pass2-v2 scene (d1-s003: orientation, one detail box, one essential silent entry), beside the v1 ones
  const v2File = join(demoFolder("fleet-review-listen-check"), "d1-s003", "pass2-draft.json");
  const v2Before = readFileSync(v2File);
  await open("d1-s003");
  const v2Doc = await b.js("ListenRoom.data.draft"), orient = v2Doc.entries.find(e => e.id === "orientation");
  const boxId = "box:demo_003:6", boxBrief = v2Doc.entries.find(e => e.id === boxId).brief;
  check("[v2] the typed rows render, a row per entry", await b.js(
    "[...document.querySelectorAll('.entry-row[data-key]')].map(r => r.dataset.key).join()")
    === ["orientation", boxId, "silent:1"].join(), await b.js(
    "[...document.querySelectorAll('.entry-row[data-key]')].map(r => r.dataset.key).join()"));
  const v2Time = await b.js(`document.querySelector('.entry-row[data-key="${boxId}"] .entry-label .dim')?.textContent`);
  check("[v2] a box row gives its clip time first (line at 3.00 s)", v2Time?.startsWith("3.00 s"), v2Time);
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
  await click(b, "#draft-save");
  check("[v2] the guard refuses scaffolding on save", await b.until(
    "document.getElementById('toast').textContent.includes('holds scaffolding')", 5000), await toastText());
  check("[v2] the refused draft file is unchanged", readFileSync(v2File).equals(v2Before), "");
  await b.js("ListenRoom.cut(ListenPlan.ALL); 0");

  // -- Mark texts reviewed (ADR 0083). d1-s003 ships an invented pass2.json (demo.py), which is what the room marks
  // reviewed; d1-s001 has none.
  await open("d1-s001");
  const noDraft = await b.js(`(() => ({ off: document.getElementById('mark-reviewed').disabled,
    why: document.querySelector('.phead .why').textContent }))()`);
  check("[mark] no pass 2 draft: the button is disabled with the reason",
        noDraft.off && noDraft.why === "No pass 2 draft for this scene yet", JSON.stringify(noDraft));
  // final review M2: the server saw a pass 2 draft, but the room's own load came back without one (its machine
  // column empty): the button says so instead of a click that throws half way and leaves it dead
  const noMachine = await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
    const real = window.fetch;
    window.fetch = (u, o) => real(u, o).then(r => !/\\/api\\/scene\\/d1-s003\\/listen$/.test(String(u)) ? r
      : r.json().then(d => new Response(JSON.stringify({ ...d, machine: null }), { status: 200,
          headers: { "content-type": "application/json" } })));
  })()` });
  await open("d1-s003");
  const lost = await b.js(`(() => ({ off: document.getElementById('mark-reviewed').disabled,
    why: document.querySelector('.phead .why').textContent }))()`);
  check("[mark] a pass 2 draft the room could not load: disabled, with the reason", lost.off
        && /could not load this scene's pass 2 texts: reload/.test(lost.why), JSON.stringify(lost));
  await b.send("Page.removeScriptToEvaluateOnNewDocument", { identifier: noMachine.result.identifier });
  await open("d1-s003");
  const queueOf = () => b.js(`fetch('/api/queue').then(r => r.json()).then(q => q.filter(i => i.scene === 'd1-s003' && i.panel === 'pass2').map(i => i.reason).join(" "))`);
  const queueBefore = await queueOf();
  check("[mark] before the click the queue lists the texts as unreviewed, and the header agrees",
        queueBefore.includes("The pass 2 texts are waiting for you.") && (await b.js("document.querySelector('.phead .pstat .pill').textContent"))
        === "texts not reviewed", JSON.stringify(queueBefore));
  const markState = () => b.js(`(() => ({ off: document.getElementById('mark-reviewed').disabled,
    why: document.querySelector('.phead .why').textContent, pill: document.querySelector('.phead .pstat .pill').className,
    dirty: ListenRoom.dirty }))()`);
  check("[mark] a scene with a pass 2 draft can be marked, and nothing is unsaved", (s => !s.off && !s.dirty
    && s.why.startsWith("Play the scene through once"))(await markState()), JSON.stringify(await markState()));
  const m1 = await b.js(`${ta("machine", boxId, "brief")}.value`);
  await type("machine", boxId, "brief", m1);
  check("[mark] an edit disables it: save your text edits first", (s => s.off && s.dirty
    && s.why === "Save your text edits first.")(await markState()), JSON.stringify(await markState()));
  await click(b, "#pass2-save");
  check("[mark] saving the edit enables it again", await b.until(
    "!document.getElementById('mark-reviewed').disabled && !ListenRoom.dirty", 5000), await toastText());
  await b.js(`(() => { const v = ${V}; v.currentTime = 2; return 0; })()`);
  await click(b, "#play-start");
  check("[mark] Play from start seeks to 0 and plays", await b.until(`!${V}.paused && ${V}.currentTime < 1.5`, 5000), "");
  await b.js(`ListenRoom.cut(ListenPlan.ALL); ${V}.pause(); 0`);
  await click(b, "#mark-reviewed");
  check("[mark] marking reviewed toasts and turns the pill green", await b.until(
    "document.getElementById('toast').textContent === 'Texts marked reviewed'"
    + " && document.querySelector('.phead .pstat .pill').className === 'pill ok'", 5000), await toastText());
  const queue = await queueOf();
  check("[mark] the pass 2 review no longer lists the texts as unreviewed",
        !queue.includes("The pass 2 texts are waiting for you."), JSON.stringify(queue));
  await open("d1-s003");
  check("[mark] a reload says reviewed from the server", await b.js("document.querySelector('.phead .pstat .pill').className")
        === "pill ok", "");

  // -- Spoken, in order: one row per text with a pill (ok, talks over line N, F only), and the header's status line
  const plan = await b.js("[...document.querySelectorAll('#speech-plan li')].map(li => li.dataset.pill)");
  check("[plan] every row of Spoken, in order has a pill, and some say ok", plan.length > 0 && plan.every(Boolean)
        && plan.includes("ok"), JSON.stringify(plan));
  await setSwitch("verbosity", "essential");
  check("[plan] a detail box is F only at essential", await b.until(
    "[...document.querySelectorAll('#speech-plan li')].some(li => li.dataset.pill === 'F only')", 3000), "");
  const stat = await b.js("document.querySelector('.phead .pstat span:not(.pill)').textContent");
  check("[plan] the header counts texts and unplaced lines and says the voice was not measured",
        /3 texts · 0 lines not placed · voice not measured yet/.test(stat), stat);
  await open("d1-s002");
  const talks = await b.js("[...document.querySelectorAll('#speech-plan li')].map(li => li.dataset.pill)");
  check("[plan] d1-s002 lists its rows", talks.length > 0 && talks.every(Boolean), JSON.stringify(talks));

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
