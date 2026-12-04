// The listening room in a real browser, on `fleet-review demo` data (ADR 0054).
//   node review/tools/listen-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// The speech API is stubbed: it records what is said and when (video time), and "speaks" at __stubCps characters per
// second, so the checks can assert the mod's rules without a voice. Nothing leaves the machine.
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";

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
    getVoices: () => noVoices ? [] : [{ name: "Stub voice", lang: "en-US", voiceURI: "stub", default: true, localService: true }],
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

  const READY = `${V}.readyState >= 1 && !!window.Pass2Join`; // Task 6 waits for listen.js's data-ready instead
  const open = async scene => {
    await b.go(`${demo.base}/scene/${scene}/listen`);
    return b.until(READY, 90000);
  };
  const said = () => b.js("window.__said.map(s => ({ ...s }))");
  const log = () => b.js("[...document.querySelectorAll('#speech-log li')].map(li => ({ ...li.dataset, text: li.textContent }))");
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

  // the page and the demo media
  check("the room's page loads with the scene's clip", await open("d1-s002"), await b.js(`${V}.src`));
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

  // -- Task 6: the room's behaviour --
  // -- Task 7: strip, entries, T slider --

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
