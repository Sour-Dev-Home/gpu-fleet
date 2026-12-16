// The pass 2 page in a real browser, on `fleet-review demo` data (ADR 0093): d1-s003 ships an invented pass2.json
// (an orientation, a detail box and an essential quiet moment). One text at a time; a verdict moves on to the next
// text that misses something; J/K, 1 2 3, E/D, U, Esc; one Save with Undo, a draft until nothing is missing (ADR 0107);
// nothing pressed on load; one queue card. Then a long invented scene (long-scene.mjs): the layout with 30 texts.
//   node review/tools/pass2-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { click, demoFolder, press, sleep, startDemo, startEdge } from "./cdp.mjs";
import { BUSY, BUSY_SHOTS, LONG, TEXTS, removeLongScene, writeLongScene } from "./long-scene.mjs";

const q = JSON.stringify;
// a value put into page code: JSON plus the characters that could end a script or a line (as editor-check.mjs)
const ESC = { "<": "\\u003C", ">": "\\u003E", "/": "\\u002F", "\u{2028}": "\\u2028", "\u{2029}": "\\u2029" };
const J = s => JSON.stringify(s).replace(/[<>/\u{2028}\u{2029}]/gu, c => ESC[c]);
const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const PAGE = "/scene/d1-s003/pass2";
const SHOWN = "section.p2-text:not([hidden])";

let demo, b;
try {
  demo = await startDemo("fleet-review-pass2-check");
  removeLongScene(demoFolder("fleet-review-pass2-check"));
  b = await startEdge({ width: 1280, height: 900 });
  const errors = [];
  let asked = 0; // "leave this page?" dialogs, accepted
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") errors.push(`${e.params.exceptionDetails.text} ${e.params.exceptionDetails.exception?.description || ""}`.slice(0, 300));
    if (e.method === "Page.javascriptDialogOpening") { asked++; b.send("Page.handleJavaScriptDialog", { accept: true }); }
    const en = e.method === "Log.entryAdded" && e.params.entry;
    if (en && en.level === "error" && !(en.url || "").endsWith("/favicon.ico")) errors.push(`${en.text} ${en.url || ""}`);
  });
  await b.send("Runtime.enable");
  await b.send("Log.enable");
  await b.go(demo.login);
  const load = async (page = PAGE) => {
    await b.go(`${demo.base}${page}`);
    await b.until("document.readyState === 'complete' && !!document.getElementById('save-review')", 15000);
    await b.js("document.querySelector('[data-show=all]').click(); 0"); // every row clickable
    await sleep(200);
  };
  const S = () => b.js(`(() => {
    const secs = [...document.querySelectorAll('section.p2-text')];
    const val = (s, d) => s.querySelector('[data-decision=' + d + '] [aria-pressed=true]')?.dataset.v ?? null;
    return { n: secs.length, at: secs.findIndex(s => !s.hidden), shown: secs.filter(s => !s.hidden).length,
      ver: secs.map(s => val(s, 'verdict')), imp: secs.map(s => s.dataset.proposes === '1' ? val(s, 'importance') : '-'),
      proposes: secs.map(s => s.dataset.proposes === '1'),
      saved: document.querySelectorAll('[data-decision] [data-saved]').length,
      current: [...document.querySelectorAll('.p2-list .lrow')].findIndex(r => r.getAttribute('aria-current') === 'true'),
      marks: [...document.querySelectorAll('.p2-list .lrow .st')].map(x => x.textContent),
      off: document.getElementById('save-review').disabled, why: document.getElementById('save-why').textContent,
      pill: document.querySelector('.phead .pstat .pill').textContent,
      summary: document.querySelector('.phead .pstat span:not(.pill)').textContent,
      dirty: document.getElementById('p2-dirty').textContent }; })()`);
  const toastText = () => b.js("document.getElementById('toast').textContent");
  const cards = () => b.js("fetch('/api/queue').then(r => r.json()).then(q => q.filter(i => i.scene === 'd1-s003' && i.panel === 'pass2').length)");

  check("the queue holds one pass 2 card for the scene", await cards() === 1, String(await cards()));
  await load();
  let s = await S();
  const need = s.proposes.filter(Boolean).length;
  check("the demo scene has three texts, two asking for importance", s.n === 3 && need === 2, JSON.stringify(s.proposes));
  check("nothing is pressed on load", s.ver.every(v => v === null) && s.imp.every(v => v === null || v === "-")
        && s.saved === 0 && s.pill === "not reviewed", JSON.stringify(s));
  check("one text shows, the first, and its list row is current", s.shown === 1 && s.at === 0 && s.current === 0, JSON.stringify(s));
  check("Save is off while there is nothing to save, and the header says what is left", s.off && s.why === "Nothing to save yet"
        && s.summary === "2 need an importance, 3 need a verdict.", `${s.why} / ${s.summary}`);
  check("every textarea has a visible label", await b.js(`[...document.querySelectorAll('section.p2-text textarea')]
    .every(t => (document.querySelector('label[for="' + t.id + '"]')?.textContent || '').trim() !== '')`), "labels");
  check("no browser radios are left", await b.js("document.querySelectorAll('input[type=radio]').length === 0"), "radios");

  await press(b, "1");
  s = await S();
  check("1 answers Correct and moves to the next text that misses something", s.ver[0] === "correct" && s.at === 1 && s.current === 1, JSON.stringify(s));
  check("the list marks it done and the header counts it", s.marks[0] === "✓ done" && s.summary === "2 need an importance, 2 need a verdict.",
        `${s.marks[0]} / ${s.summary}`);
  await press(b, "k");
  await press(b, "1");
  s = await S();
  check("K goes back; pressing the pressed verdict clears it and stays", s.at === 0 && s.ver[0] === null, JSON.stringify(s));

  const p = s.proposes.indexOf(true);
  for (let k = 0; k < p; k++) await press(b, "j");
  await press(b, "e");
  s = await S();
  check("J moves on; E answers Essential where importance is asked", s.at === p && s.imp[p] === "essential", JSON.stringify(s.imp));
  await press(b, "d");
  check("D answers Detail", (await S()).imp[p] === "detail", "");

  await click(b, ".p2-rest");
  s = await S();
  check("Use suggested for the rest answers the other importance", s.imp.every(v => v !== null), JSON.stringify(s.imp));
  check("... with a toast that offers Undo", (await toastText()).startsWith("Used the suggestion for 1 text.")
        && await b.js("!!document.querySelector('#toast.show .undo')"), await toastText());
  await press(b, "u");
  s = await S();
  check("U undoes it: the other is unanswered again", s.imp.filter(v => v !== null && v !== "-").length === 1, JSON.stringify(s.imp));
  await click(b, ".p2-rest");

  await b.js(`(() => { const s = document.querySelector(${J(SHOWN)}), t = s.querySelector('textarea.brief');
    window.__brief = t.value; t.value = 'x'.repeat(+s.dataset.bcap + 12); t.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()`);
  s = await S();
  check("a brief 12 over its cap says so in the list, the header and its counter; Save stays on", !s.off && s.marks[s.at] === "too long"
        && s.summary.startsWith("1 is too long") && await b.js(`document.querySelector(${J(SHOWN + " .counter.over")})?.textContent`) === "12 over",
        JSON.stringify(s));
  await b.js(`(() => { const t = document.querySelector(${J(SHOWN + " textarea.brief")}); t.value = window.__brief;
    t.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()`);
  await b.js(`document.querySelector(${J(SHOWN + " textarea.brief")}).focus(); 0`);
  await press(b, "Escape");
  check("Esc leaves the field so the keys work again", await b.js("document.activeElement?.tagName !== 'TEXTAREA'"), "");

  await click(b, ".p2-list li:first-child .lrow");
  for (let k = 0; k < s.n; k++) await press(b, String(1 + (k % 3)));
  s = await S();
  check("Wrong and Unsure still need a decision", s.ver.every(Boolean) && s.summary === "2 need a verdict.", JSON.stringify(s));
  check("Save is enabled, without a reason", !s.off && s.why === "", s.why);

  // a double click sends one request (Review Focus 2)
  await b.js(`window.__posts = 0; const f = window.fetch; window.fetch = (u, ...r) => {
    if (/\\/pass2v2$/.test(String(u))) window.__posts++; return f(u, ...r); }; 0`);
  await b.js("const x = document.getElementById('save-review'); x.focus(); x.click(); x.click(); 0");
  await b.until("!!document.querySelector('#toast.show .undo')", 5000);
  check("after Save review, focus is on the shown text, not <body>",
        await b.js(`(() => { const a = document.activeElement; return a !== document.body && !!a.closest(${J(SHOWN)}); })()`),
        await b.js("document.activeElement.tagName + '#' + document.activeElement.id"));
  check("a double click on Save review sends one request", await b.js("window.__posts") === 1, String(await b.js("window.__posts")));
  s = await S();
  check("Save review toasts what it saved, with Undo", /^Review saved: .*3 verdicts\. Undo$/.test(await toastText()), await toastText());
  check("the pill turns in progress without a reload; Save says nothing new", s.pill === "in progress" && s.off
        && s.why === "Saved; nothing new" && s.dirty === "", JSON.stringify(s));

  // slow the reverts, then change an answer mid-Undo: Save would be enabled, but must stay off until the Undo ends
  await b.js(`const f2 = window.fetch; window.fetch = (u, ...r) => /\\/revert$/.test(String(u))
    ? new Promise(ok => setTimeout(ok, 400)).then(() => f2(u, ...r)) : f2(u, ...r);
    document.querySelector('#toast .undo').click();
    document.querySelector('section.p2-text:not([hidden]) [data-decision=verdict] button[data-v=unsure]').click(); 0`);
  const offDuringUndo = await b.js("document.getElementById('save-review').disabled");
  check("Save review is off while an Undo is in flight", offDuringUndo === true, String(offDuringUndo));
  await b.until("document.getElementById('toast').textContent === 'Undone.'", 5000);
  s = await S();
  check("U undoes the review: the pill is back and the answers are unsaved again", s.pill === "not reviewed" && !s.off
        && s.dirty !== "", JSON.stringify(s));
  await load();
  s = await S();
  check("after the Undo a reload presses nothing", s.saved === 0 && s.ver.every(v => v === null), JSON.stringify(s));

  // an unfinished review is saved as a draft and comes back; nothing is marked reviewed (ADR 0107)
  await b.js(`(() => { const t = document.querySelector(${J(SHOWN + " textarea.brief")}); window.__brief = t.value;
    t.value = 'A half finished thought.'; t.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()`);
  asked = 0;
  await press(b, "j"); // Chrome asks only on a page that had a key or a click
  await press(b, "k");
  await load();
  check("leaving with unsaved changes asks first", asked === 1, String(asked));
  const was = await b.js(`document.querySelector(${J(SHOWN + " textarea.brief")}).value`);
  const write = v => b.js(`(() => { const t = document.querySelector(${J(SHOWN + " textarea.brief")});
    t.value = ${J(v)}; t.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()`);
  await write("A half finished thought.");
  await click(b, "#save-review");
  await b.until("!!document.querySelector('#toast.show .undo')", 5000);
  check("Save on an unfinished review saves a draft", (await toastText()).startsWith("Draft saved: 1 text."), await toastText());
  asked = 0;
  await load();
  s = await S();
  check("a reload shows the draft, in progress, without asking", asked === 0 && s.pill === "in progress" && s.off
        && await b.js("document.querySelector('section.p2-text textarea.brief').value") === "A half finished thought.", `${asked} ${JSON.stringify(s)}`);
  check("the draft is not a review: the queue still waits for the texts",
        await b.js("fetch('/api/queue').then(r => r.json()).then(q => q.some(i => i.scene === 'd1-s003' && /waiting for you/.test(i.reason)))"), "");
  // another window changes the scene: Save refuses, takes the other change over and keeps this page's
  await write("Mine.");
  await b.js(`(async () => { const t = [...document.querySelectorAll('section.p2-text')].map((s, k) => ({ id: s.dataset.id,
      brief: k === 1 ? 'Theirs.' : s.querySelector('textarea.brief').defaultValue, full: s.querySelector('textarea.full').defaultValue,
      ...(s.dataset.proposes === '1' ? { importance: null } : {}) }));
    await post('/api/scene/d1-s003/pass2v2', { action: 'draft', texts: t }); })()`);
  await b.until("true", 100);
  await sleep(500);
  await click(b, "#save-review");
  await b.until("document.getElementById('toast').textContent.startsWith('This scene changed elsewhere')", 5000);
  const briefs = () => b.js("[...document.querySelectorAll('section.p2-text textarea.brief')].map(t => t.value)");
  check("a change elsewhere is taken over and the edit here is kept, unsaved", q(await briefs()).startsWith('["Mine.","Theirs."')
        && (await S()).dirty === "1 change not saved", q(await briefs()));
  await click(b, "#save-review");
  await b.until("document.getElementById('toast').textContent.startsWith('Draft saved')", 5000);
  check("... and the next Save works", (await S()).dirty === "", await toastText());
  // pass 2 runs again under the open page: the saved draft and what was typed since both stay, as unsaved edits
  const file = join(demoFolder("fleet-review-pass2-check"), "d1-s003", "pass2.json"), old = readFileSync(file, "utf8");
  const again = JSON.parse(old);
  again.key = "1".repeat(64);
  again.entries[2].brief = "A new run's words.";
  writeFileSync(file, JSON.stringify(again));
  await click(b, "#save-review"); // nothing new yet: off
  await write("Typed after the draft.");
  await click(b, "#save-review");
  await b.until("document.getElementById('toast').textContent.startsWith('This scene changed elsewhere')", 5000);
  check("after a pass 2 rerun the draft's text stays, and an untouched text takes the new run's", q(await briefs())
        === q(["Typed after the draft.", "Theirs.", "A new run's words."]), q(await briefs()));
  await click(b, "#save-review");
  await b.until("document.getElementById('toast').textContent.startsWith('Draft saved')", 5000);
  await load();
  check("... and is saved on the new file", q(await briefs()) === q(["Typed after the draft.", "Theirs.", "A new run's words."]), q(await briefs()));
  writeFileSync(file, old);
  await load();
  await write(was);

  await click(b, ".p2-rest");
  await click(b, ".p2-list li:first-child .lrow");
  for (let k = 0; k < s.n; k++) await press(b, "1");
  await click(b, "#save-review");
  await b.until("!!document.querySelector('#toast.show .undo')", 5000);
  await load();
  s = await S();
  check("a reload shows every saved answer pressed with data-saved", s.saved === s.n + need && s.pill === "texts reviewed"
        && s.why === "Saved; nothing new", JSON.stringify(s));

  // an answer changed while the save is in flight is not sent, so it stays unsaved (review fix F1)
  check("the finished draft's importance was confirmed with the review", await b.js(`fetch('/history/d1-s003').then(r => r.text()).then(t => t.includes('Importance'))`), "");
  await click(b, ".p2-list li:first-child .lrow");
  await press(b, "2");
  await b.js(`document.getElementById('save-review').click();
    document.querySelector('section.p2-text [data-decision=verdict] button[data-v=unsure]').click(); 0`);
  await b.until("document.getElementById('toast').textContent.startsWith('Review saved')", 5000);
  s = await S();
  check("an answer changed during the save stays unsaved", s.ver[0] === "unsure" && s.dirty === "1 change not saved" && !s.off,
        JSON.stringify(s));

  // focus follows the work when the pane swaps (review fix F2)
  const inShown = `(() => { const a = document.activeElement; return !!a && !!a.closest(${J(SHOWN)}); })()`;
  await click(b, ".p2-list li:first-child .lrow");
  await b.js(`document.querySelector(${J(SHOWN + " .p2-next")}).focus(); 0`);
  await press(b, "Enter");
  s = await S();
  check("Next keeps the focus in the text it shows", s.at === 1 && await b.js(inShown),
        `${s.at} ${await b.js("document.activeElement?.outerHTML.slice(0, 80)")}`);
  await click(b, ".p2-list li:nth-child(3) .lrow");
  await press(b, "1"); // clears the third text's verdict, so a verdict on the second moves on to it
  await click(b, ".p2-list li:nth-child(2) .lrow");
  await b.js(`document.querySelector(${J(SHOWN + " [data-decision=verdict] button")}).focus(); 0`);
  await press(b, "2");
  s = await S();
  check("a verdict that moves on keeps the focus in the text it shows", s.at === 2 && await b.js(inShown),
        `${s.at} ${await b.js("document.activeElement?.outerHTML.slice(0, 80)")}`);

  // the long scene: 30 texts, one of 16 shots
  writeLongScene(demoFolder("fleet-review-pass2-check"));
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  const LP = `/scene/${LONG}/pass2`, video = "document.getElementById('video')";
  await load(LP);
  await b.until(`${video}.readyState >= 2`, 90000);
  const box = async sel => b.js(`(() => { const r = document.querySelector(${J(sel)}).getBoundingClientRect();
    return { top: r.top, bottom: r.bottom, h: r.height }; })()`);
  await click(b, `.p2-list li:nth-child(${BUSY + 1}) .lrow`);
  const tall = await b.js("document.documentElement.scrollHeight"), ans = await box(`${SHOWN} .p2-answers`);
  check("a text with 16 shots keeps its answers on the first screen at 1440x900", ans.bottom <= 900 && tall < 1400, `${ans.bottom} of 900, page ${tall}`);
  check("its shots are one sideways strip", await b.js(`document.querySelectorAll('.p2-strip:not([hidden]) .thumb').length`) === BUSY_SHOTS
        && (await box(".p2-strip:not([hidden])")).h < 80, JSON.stringify(await box(".p2-strip:not([hidden])")));
  const type = v => b.js(`(() => { const t = document.querySelector(${J(SHOWN + " textarea.brief")}); t.value = ${J(v)};
    t.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()`);
  const warned = () => b.js(`document.querySelector(${J(SHOWN + " .p2-room")})?.checkVisibility() ?? null`);
  const brief = await b.js(`document.querySelector(${J(SHOWN + " textarea.brief")}).value`), fits = await warned();
  await type("x".repeat(41));
  const past = await warned();
  await type(brief);
  check("a brief past its room of 40 says so while typing, and stops once it fits", fits === false && past === true && await warned() === false,
        JSON.stringify([fits, past]));
  const y = await b.js("scrollY");
  check("the place, its facts and Previous and Next share one row at 1440", (await box(`${SHOWN} .p2-head`)).h < 60, JSON.stringify(await box(`${SHOWN} .p2-head`)));
  for (let k = 0; k < TEXTS; k++) await press(b, "j");
  const row = await box(".p2-list .lrow[aria-current=true]"), listBox = await box(".p2-list");
  check("J to the last text scrolls the list to its row, not the page", (await S()).at === TEXTS - 1 && row.bottom <= listBox.bottom + 1
        && await b.js("scrollY") === y, JSON.stringify({ row, listBox, y }));
  check("Previous and Next hide at the ends", await b.js(`document.querySelector(${J(SHOWN + " .p2-next")}).hidden`), "");

  await click(b, `.p2-list li:nth-child(${BUSY + 1}) .lrow`);
  const want = await b.js(`(() => { const s = document.querySelector(${J(SHOWN)}); return [+s.dataset.from, +s.dataset.to]; })()`);
  await b.until(`!${video}.seeking && Math.abs(${video}.currentTime - ${want[0]}) < 0.05`, 10000);
  check("showing a text puts the video at its first shot", Math.abs(await b.js(`${video}.currentTime`) - want[0]) < 0.05, String(want));
  await b.js(`${video}.muted = true; ${video}.playbackRate = 4; 0`);
  await click(b, "#p2-play");
  await b.until(`${video}.currentTime > ${want[0]} + 1`, 10000);
  await b.until(`${video}.paused`, 20000);
  const end = await b.js(`${video}.currentTime`);
  check("Play this text stops at the end of its last shot", want[1] - want[0] === BUSY_SHOTS * 0.5 && end >= want[1] && end < want[1] + 0.5, `${end} vs ${want}`);
  await b.js("document.querySelectorAll('.p2-strip:not([hidden]) .thumb')[3].click(); 0");
  await b.until(`!${video}.seeking`, 5000);
  check("a shot moves the video there and is marked", Math.abs(await b.js(`${video}.currentTime`) - want[0] - 1.5) < 0.05
        && await b.js("[...document.querySelectorAll('.p2-strip:not([hidden]) .thumb')].findIndex(x => x.getAttribute('aria-current') === 'true')") === 3,
        String(await b.js(`${video}.currentTime`)));

  s = await S();
  const sample = await b.js("[...document.querySelectorAll('section.p2-text')].map(s => s.dataset.sampled === '1')");
  const shownVer = () => b.js("[...document.querySelectorAll('section.p2-text .p2-ver')].map(x => !x.hidden)");
  check("only sampled texts ask for a verdict, unless the chapter has a Wrong", sample.some(x => !x)
        && (await shownVer()).every(x => x), `${sample.filter(Boolean).length} sampled; d1-s003 holds a Wrong`);
  await click(b, "[data-show=check]");
  await click(b, ".p2-rest");
  check("Use suggested answers every importance at once", (await S()).imp.every(v => v !== null), "");
  asked = 0;
  await b.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: false });
  await load();
  await load(LP);
  const lay = await b.js(`(() => { const s = document.querySelector(${J(SHOWN)}), n = document.querySelector('.p2-nav');
    const top = e => e.getBoundingClientRect().top;
    return { folded: !n.open && !!n.querySelector('summary').offsetParent, order: top(document.querySelector('.p2-stage')) < top(s) && top(s) < top(n),
      scrollW: document.documentElement.scrollWidth }; })()`);
  check("at 390 px the stage, the text, then the list as a closed fold; nothing scrolls sideways",
        lay.folded && lay.order && lay.scrollW <= 390, JSON.stringify(lay));
  await b.js("window.scrollTo(0, 600); 0");
  await sleep(200);
  const pin = await box(".p2-stage");
  check("... and the stage stays in view while the text scrolls", pin.top >= 0 && pin.top < 120, JSON.stringify(pin));
  const refusedSave = e => /status of 409 .*\/pass2v2$/.test(e); // the Saves this check has the server refuse
  check("no script errors on the page but the two refused Saves", errors.filter(refusedSave).length === 2
        && errors.every(refusedSave), errors.join(" | "));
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
