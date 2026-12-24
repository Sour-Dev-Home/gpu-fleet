// The scene editor in a real browser, on `fleet-review demo` data (ADR 0100, ADR 0101): d1-s001 (the movie) has an
// invented failed answer; its v1 draft is deleted first in this check's own demo folder. Start from the failed answer;
// problems open, clean entries fold; live checks as you type; the primary's states and reason; Save; Next problem;
// Play span pauses at the span's end; Clear with Undo; Use with Undo; Stop using with Undo; the compact player
// pinned under 62rem.
//   node review/tools/editor-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
import { existsSync, readdirSync, readFileSync, unlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { click, demoFolder, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const NAME = "fleet-review-editor-check";
const PAGE = "/scene/d1-s001/edit";
// a value put into page code: JSON plus the characters that could end a script or a line (as names-check.mjs)
const ESC = { "<": "\\u003C", ">": "\\u003E", "/": "\\u002F", "\u{2028}": "\\u2028", "\u{2029}": "\\u2029" };
const J = s => JSON.stringify(s).replace(/[<>/\u{2028}\u{2029}]/gu, c => ESC[c]);

let demo, b;
try {
  demo = await startDemo(NAME);
  const dir = join(demoFolder(NAME), "d1-s001");
  // an earlier run's kept files too: with a hand file set aside, a new draft asks before Use (ADR 0147)
  for (const f of readdirSync(dir))
    if (/^pass2(-draft.*|\.hand(-\d+)?|\.before-hand(-\d+)?)?\.json$/.test(f)) unlinkSync(join(dir, f));
  b = await startEdge({ width: 1280, height: 900 });
  const errors = [];
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") errors.push(`${e.params.exceptionDetails.text} ${e.params.exceptionDetails.exception?.description || ""}`.slice(0, 300));
    const en = e.method === "Log.entryAdded" && e.params.entry;
    if (en && en.level === "error" && !(en.url || "").endsWith("/favicon.ico")) errors.push(`${en.text} ${en.url || ""}`);
  });
  await b.send("Runtime.enable");
  await b.send("Log.enable");
  await b.go(demo.login);
  const load = async () => {
    await b.go(`${demo.base}${PAGE}`);
    await b.until("document.getElementById('edit')?.dataset.ready === '1'", 30000);
    await sleep(200);
  };
  const toastText = () => b.js("document.getElementById('toast').textContent");
  // b.until answers false on a timeout: a toast that never comes fails here, with what the toast said instead
  const waitToast = async t => {
    if (!(await b.until(`document.getElementById('toast').textContent.startsWith(${J(t)})`, 8000)))
      throw new Error(`no toast "${t}"; the toast says "${await toastText()}"`);
  };
  // a click that confirms with a toast: the old text goes first, so a second "Saved" is not the first one's
  const tap = async (selector, t) => {
    await b.js("document.getElementById('toast').textContent = ''; 0");
    await click(b, selector);
    await waitToast(t);
  };
  const S = () => b.js(`(() => {
    const rows = [...document.querySelectorAll('#entries > li')];
    return { n: rows.length, open: rows.map(li => li.querySelector('.rowbtn').getAttribute('aria-expanded') === 'true'),
      states: rows.map(li => li.dataset.state), pill: document.querySelector('.phead .pstat .pill').textContent,
      origin: document.querySelector('.phead .pstat .dim').textContent, label: document.getElementById('primary').textContent,
      off: document.getElementById('primary').disabled, why: document.getElementById('primary-why').hidden ? '' : document.getElementById('primary-why').textContent,
      dirty: document.getElementById('dirty').textContent, facts: document.getElementById('fact-counts').textContent }; })()`);
  const type = async (i, field, text) => {
    await b.js(`(() => { const t = document.getElementById(${J(`ta-${i}-${field}`)}); t.focus(); t.value = ${J(text)};
      t.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()`);
  };
  const openRow = async i => {
    if (!(await b.js(`document.querySelector(${J(`#entry-${i} .rowbtn`)}).getAttribute('aria-expanded') === 'true'`)))
      await click(b, `#entry-${i} .rowbtn`);
  };

  await load();
  check("no draft: the start buttons offer the failed answer and blank, not the model", await b.js(`!document.getElementById('start').hidden
    && !document.getElementById('start-failed').hidden && document.getElementById('start-model').hidden
    && document.getElementById('primary').hidden`), "");
  await tap("#start-failed", "Draft started.");
  let s = await S();
  check("the failed answer's four entries are drawn", s.n === 4, J(s));
  check("entries with a problem are open, clean ones fold", J(s.open) === J([true, false, false, true])
        && J(s.states) === J(["problem", "clean", "clean", "problem"]), J(s));
  check("the header says not in use, started from the failed answer", s.pill === "not in use"
        && s.origin === "Started from the failed answer", J(s));
  check("Use is disabled with its reason beside it", s.label === "Use as the scene's pass 2" && s.off
        && s.why === "2 entries still have problems." && await b.js(
          "document.getElementById('primary').getAttribute('aria-describedby') === 'primary-why'"), J(s));
  check("the card says who it names too early, and that there is no stand-in yet", await b.js(`(() => {
    const t = document.querySelector('#entry-0 .notes').textContent;
    return t.includes('names someone not shown yet: Cass.') && t.includes('No stand-in yet.')
      && !!document.querySelector('#entry-0 .notes a[href^="/chapter/d1/bible"]'); })()`),
        await b.js("document.querySelector('#entry-0 .notes').textContent"));
  check("This scene counts the entries by state", s.facts === "4 entries: 2 with problems, 2 clean", s.facts);
  check("every textarea has a visible label", await b.js(`[...document.querySelectorAll('#entries textarea')]
    .every(t => (document.querySelector('label[for="' + t.id + '"]')?.textContent || '').trim() !== '')`), "");

  check("the recap's shot list is a closed fold labelled with the count; other entries list their shots plainly", await b.js(`(() => {
    const d = document.querySelector('#entry-3 .ctx2 details'), n = d ? d.querySelectorAll('li').length : 0;
    return !!d && !d.open && n > 0 && d.querySelector('summary').textContent === 'Shots (' + n + ')'
      && !document.querySelector('#entry-0 .ctx2 details'); })()`), await b.js("document.querySelector('#entry-3 .ctx2')?.innerHTML.slice(0, 200)"));

  await openRow(1);
  await type(1, "brief", "x".repeat(120));
  check("the counter says how far over the cap", await b.js(
    "document.querySelector('#entry-1 .count').textContent") === "120 / 100 · 20 over", await b.js("document.querySelector('#entry-1 .count').textContent"));
  await type(1, "brief", "A gull lands on the rail.");
  await type(0, "brief", "The watcher waits.");
  await type(0, "full", "The watcher waits on the sea wall as the boats come in.");
  s = await S();
  check("a fixed entry's problem goes as you type; Save becomes the primary", s.states[0] === "clean"
        && s.label === "Save" && !s.off && s.dirty === "Not saved", J(s));
  await tap("#primary", "Saved");
  s = await S();
  check("Save says Saved; Use is the primary again with one problem left", s.label === "Use as the scene's pass 2"
        && s.off && s.why === "1 entry still has problems." && s.dirty === "", `${await toastText()} ${J(s)}`);

  await b.js("document.getElementById('ta-0-brief').focus(); 0");
  await click(b, "#next-problem");
  // Next problem scrolls smoothly: let it settle, or the next click's place moves under the mouse
  for (let y = -1, t = 0; t < 30; t++) { const now = await b.js("scrollY"); if (now === y) break; y = now; await sleep(150); }
  check("Next problem opens and focuses the next broken entry", await b.js(
    "document.activeElement?.id === 'ta-3-brief'"), await b.js("document.activeElement?.id"));
  await type(3, "brief", "The boats are in.");
  await type(3, "full", "By dusk every boat is in and the watcher has gone home.");
  await tap("#primary", "Saved");
  s = await S();
  check("no problems left: Use is enabled, no reason, Next problem disabled with its reason", s.label === "Use as the scene's pass 2"
        && !s.off && s.why === "" && s.dirty === ""
        && await b.js("document.getElementById('next-problem').disabled && !document.getElementById('next-why').hidden"), J(s));

  // Play span: silent:1 sits at 6.2 s for 1.3 s on the 0.0 clip, so it stops at 7.5 s
  await openRow(1);
  await b.js("document.getElementById('video').muted = true; 0");
  await click(b, "#entry-1 [data-act=play]");
  await b.until("document.getElementById('video').paused && document.getElementById('video').currentTime > 7", 15000);
  const at = await b.js("document.getElementById('video').currentTime");
  check("Play span pauses at the span's end", at >= 7.49 && at <= 7.75, at);
  check("the clock names the entry and its span", await b.js("document.getElementById('clock').textContent") === "Entry 2 · 0:06–0:08",
        await b.js("document.getElementById('clock').textContent"));

  await openRow(2);
  await tap("#entry-2 [data-act=clear]", "Cleared entry 3");
  check("Clear empties the entry and offers Undo", await b.js("document.getElementById('ta-2-brief').value === '' && !!document.querySelector('#toast .undo')"), await toastText());
  await click(b, "#toast .undo");
  check("Undo puts the cleared texts back", await b.js("document.getElementById('ta-2-brief').value") === "The bell sways in the wind.",
        await b.js("document.getElementById('ta-2-brief').value"));

  await tap("#primary", "This draft is now the scene's pass 2");
  s = await S();
  const pass2 = () => existsSync(join(dir, "pass2.json")) ? JSON.parse(readFileSync(join(dir, "pass2.json"), "utf8")) : null;
  check("Use writes the hand-made pass2.json and says so, with Undo", pass2()?.producer === "hand" && s.pill === "in use"
        && s.off && s.why === "This draft is the scene's pass 2." && !!(await b.js("document.querySelector('#toast .undo')")), J(s));
  await click(b, "#toast .undo");
  await waitToast("Undone.");
  check("Undo after Use takes the hand-made file away", pass2() === null && (await S()).pill === "not in use", "");

  await tap("#primary", "This draft is now the scene's pass 2");
  // final review I1: an action that leaves the draft as it is keeps the texts typed since the last Save
  const typed = "The watcher waits, and waits.";
  await type(0, "brief", typed);
  await tap("#stop-using", "Stopped using this draft");
  check("Stop using moves the file aside", pass2() === null && existsSync(join(dir, "pass2.hand.json")), "");
  s = await S();
  check("Stop using keeps the unsaved text, still Not saved", await b.js("document.getElementById('ta-0-brief').value") === typed
        && s.dirty === "Not saved" && s.label === "Save", J(s));
  await click(b, "#toast .undo");
  await waitToast("Undone.");
  check("Undo after Stop using puts it back", pass2()?.producer === "hand", "");
  s = await S();
  check("and Undo keeps the unsaved text too", await b.js("document.getElementById('ta-0-brief').value") === typed
        && s.dirty === "Not saved", J(s));
  await tap("#primary", "Saved"); // saved, so the next load leaves the page without the unsaved-texts question
  check("Save after them stores the text", await b.js("SceneEditor.data.draft.entries[0].brief") === typed
        && (await S()).dirty === "", "");

  // a write that the server could not describe afterwards (draft null, draft_error): the page keeps its view and says so
  // in one line; it does not fall back to the start screen, which would invite a new draft over the one that exists
  await type(0, "brief", typed + " again");
  await b.js(`(() => { const real = window.fetch; window.__realFetch = real;
    window.fetch = async (u, o) => { const r = await real(u, o);
      if (!o || o.method !== 'POST') return r;
      return new Response(JSON.stringify({ draft: null, draft_sha: null, draft_error: 'pass2.json does not parse', sources: {}, result: {} }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }); }; return 0; })()`);
  await tap("#primary", "Done. The page could not reload the scene");
  await b.js("window.fetch = window.__realFetch; 0");
  check("a degraded answer keeps the view, not the start screen", await b.js("document.getElementById('start').hidden && !document.getElementById('entries').hidden"), await toastText());
  check("and says so in one short line", (await toastText()) === "Done. The page could not reload the scene: reload to see it.", await toastText());
  await type(0, "brief", typed); // back to what the page last took, so leaving it asks no unsaved-texts question
  await load();
  check("a reload shows what was saved", await b.js("document.getElementById('ta-0-brief').value") === typed + " again", "");

  // ADR 0147: pass2.json changed some other way (this check's own demo folder)
  await tap("#anyway", "This draft is now the scene's pass 2"); // the Undo after Stop using left it asking
  check("Use anyway makes the draft the scene's pass 2, and it stops asking", (await S()).pill === "in use", J(await S()));
  const doc = pass2();
  doc.entries[1].brief = "A heron stands on the old step.";
  writeFileSync(join(dir, "pass2.json"), JSON.stringify(doc));
  await load();
  const two = () => b.js(`(() => { const p = document.getElementById('primary'), a = document.getElementById('anyway');
    return { fact: document.querySelector('.phead .pstat .dim').textContent, label: p.textContent, off: p.disabled,
      second: a.hidden ? '' : a.textContent, enabledPrimaries: document.querySelectorAll('.btn.p:not(:disabled):not([hidden])').length }; })()`);
  let t = await two();
  check("a changed scene: the fact says so, Start again is the one primary, Use anyway beside it",
        t.fact === "This scene changed since this draft" && t.label === "Start again from the scene's pass 2" && !t.off
        && t.second === "Use this draft anyway" && t.enabledPrimaries === 1, J(t));
  await tap("#primary", "Started again from the scene's pass 2");
  check("Start again takes the file's texts, with Undo", await b.js("document.getElementById('ta-1-brief').value")
        === "A heron stands on the old step." && !!(await b.js("document.querySelector('#toast .undo')")), await toastText());
  // the Undo would drop unsaved texts: it refuses, says what works, and keeps the Undo
  const started = await b.js("document.getElementById('ta-0-brief').value");
  await openRow(0);
  await type(0, "brief", started + " Again.");
  await click(b, "#toast .undo");
  await waitToast("Nothing undone");
  check("Undo over unsaved texts says to take them back, and keeps the Undo",
        (await toastText()).startsWith("Nothing undone: your unsaved changes would be lost. Take them back, then press Undo.")
        && !!(await b.js("!!document.querySelector('#toast .undo')")), await toastText());
  await type(0, "brief", started);
  if (await b.js("!!document.querySelector('#toast .undo')")) await click(b, "#toast .undo");
  else throw new Error("the Undo of Start again is gone");
  await waitToast("Undone.");
  t = await two();
  check("Undo brings the old draft back, and it asks", await b.js("document.getElementById('ta-1-brief').value")
        !== "A heron stands on the old step." && t.label === "Start again from the scene's pass 2", J(t));

  // a refused Start again leaves the page working: its rows still open and close
  await b.js(`(() => { const real = window.fetch; window.__realFetch = real;
    window.fetch = async (u, o) => (!o || o.method !== 'POST') ? real(u, o)
      : new Response(JSON.stringify({ detail: 'the draft changed in another tab: reload' }),
          { status: 409, headers: { 'Content-Type': 'application/json' } }); return 0; })()`);
  await tap("#primary", "the draft changed in another tab");
  await b.js("window.fetch = window.__realFetch; 0");
  const expanded = () => b.js("document.querySelector('#entry-1 .rowbtn').getAttribute('aria-expanded')");
  const was = await expanded();
  await click(b, "#entry-1 .rowbtn");
  check("after a refused Start again a row still opens and closes", (await expanded()) !== was && errors.length === 0,
        `${was} -> ${await expanded()}; ${errors.join(" | ")}`);
  errors.length = 0; // the stubbed refusal is not the page's error

  // no record of what this draft has seen, and Start again would only make the same draft (ADR 0147)
  await tap("#primary", "Started again from the scene's pass 2");
  unlinkSync(join(dir, "pass2-draft.seen.json"));
  await load();
  t = await two();
  check("no record, but the same texts as the file in place: it says so, and Use anyway is the one primary",
        t.fact === "This draft has the same texts as the scene's pass 2" && t.label === "Use this draft anyway"
        && t.second === "" && t.enabledPrimaries === 1, J(t));
  writeFileSync(join(dir, "pass2.hand-9.json"), "{");
  await load();
  await click(b, "#versions summary");
  const bad = await b.js(`(() => { const li = [...document.querySelectorAll('#version-list li')]
      .find(x => x.textContent.startsWith('Unreadable'));
    if (!li) return null;
    const btn = li.querySelector('button'), why = document.getElementById(btn.getAttribute('aria-describedby'));
    return { off: btn.disabled, why: why && !why.hidden ? why.textContent : '' }; })()`);
  check("a damaged kept file is unreadable, Put back off with its reason",
        bad && bad.off && bad.why === "It cannot be read.", J(bad));
  unlinkSync(join(dir, "pass2.hand-9.json"));
  await load();
  await tap("#stop-using", "Stopped using this draft");
  t = await two();
  check("no pass 2 in place: Use anyway is the only button, and the primary", t.label === "Use this draft anyway"
        && t.second === "" && t.enabledPrimaries === 1, J(t));
  check("the earlier versions are a closed fold", await b.js(
    "!document.getElementById('versions').hidden && !document.getElementById('versions').open"), "");
  await click(b, "#versions summary");
  await tap("#version-list li:first-child button", "Put back");
  check("Put back puts a kept version in place, with Undo", pass2() !== null
        && !!(await b.js("document.querySelector('#toast .undo')")), await toastText());
  await click(b, "#toast .undo");
  await waitToast("Undone.");
  check("Undo after Put back takes it away again", pass2() === null, "");

  await b.send("Emulation.setDeviceMetricsOverride", { width: 600, height: 800, deviceScaleFactor: 1, mobile: false });
  await load();
  await b.js("window.scrollTo(0, document.body.scrollHeight); 0");
  await sleep(300);
  const lay = await b.js(`(() => { const p = document.querySelector('.split.pin-player .player').getBoundingClientRect();
    const bar = document.querySelector('header.bar').getBoundingClientRect();
    return { pos: getComputedStyle(document.querySelector('.split .player')).position, top: Math.round(p.top),
      bar: Math.round(bar.bottom), h: Math.round(p.height), scrollW: document.documentElement.scrollWidth }; })()`);
  check("under 62rem the compact player stays pinned under the bar, nothing scrolls sideways",
        lay.pos === "sticky" && Math.abs(lay.top - lay.bar) <= 2 && lay.h < 320 && lay.scrollW <= 600, J(lay));
  check("no script errors on the page", errors.length === 0, errors.join(" | ") || "none");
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
