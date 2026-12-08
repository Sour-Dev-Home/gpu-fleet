// The pass 2 page in a real browser, on `fleet-review demo` data (ADR 0093): d1-s003 ships an invented pass2.json
// (an orientation, a detail box and an essential quiet moment). One text at a time; a verdict moves on to the next
// text without one; J/K, 1 2 3, E/D, U, Esc; one Save review with Undo; nothing pressed on load; one queue card.
//   node review/tools/pass2-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const PAGE = "/scene/d1-s003/pass2";
const SHOWN = "section.p2-text:not([hidden])";

let demo, b;
try {
  demo = await startDemo("fleet-review-pass2-check");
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
    await b.until("document.readyState === 'complete' && !!document.getElementById('save-review')", 15000);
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
  check("Save review is disabled until every importance is answered", s.off && s.why === "2 texts need an importance", s.why);
  check("every textarea has a visible label", await b.js(`[...document.querySelectorAll('section.p2-text textarea')]
    .every(t => (document.querySelector('label[for="' + t.id + '"]')?.textContent || '').trim() !== '')`), "labels");
  check("no browser radios are left", await b.js("document.querySelectorAll('input[type=radio]').length === 0"), "radios");

  await press(b, "1");
  s = await S();
  check("1 answers Correct and moves to the next text without a verdict", s.ver[0] === "correct" && s.at === 1 && s.current === 1, JSON.stringify(s));
  check("the list marks it judged and the header counts it", s.marks[0] === "✓ judged" && s.summary === "1 of 3 have a verdict.",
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

  await click(b, `${SHOWN} .p2-rest`);
  s = await S();
  check("Use suggested for the rest answers the other importance", s.imp.every(v => v !== null), JSON.stringify(s.imp));
  check("... with a toast that offers Undo", (await toastText()).startsWith("Used the suggestion for 1 text.")
        && await b.js("!!document.querySelector('#toast.show .undo')"), await toastText());
  await press(b, "u");
  s = await S();
  check("U undoes it: the other is unanswered again", s.imp.filter(v => v !== null && v !== "-").length === 1, JSON.stringify(s.imp));
  await click(b, `${SHOWN} .p2-rest`);

  const place = await b.js(`(() => { const s = document.querySelector(${JSON.stringify(SHOWN)}), t = s.querySelector('textarea.brief');
    window.__brief = t.value; t.value = 'x'.repeat(+s.dataset.bcap + 12); t.dispatchEvent(new Event('input', { bubbles: true }));
    return s.dataset.place; })()`);
  s = await S();
  check("a brief 12 over its cap disables Save review with the place and the count", s.off && s.why === `${place}: the brief is 12 over`, s.why);
  check("... and the list says too long", s.marks[s.at] === "too long", s.marks[s.at]);
  await b.js(`(() => { const t = document.querySelector(${JSON.stringify(SHOWN + " textarea.brief")}); t.value = window.__brief;
    t.dispatchEvent(new Event('input', { bubbles: true })); return 0; })()`);
  await b.js(`document.querySelector(${JSON.stringify(SHOWN + " textarea.brief")}).focus(); 0`);
  await press(b, "Escape");
  check("Esc leaves the field so the keys work again", await b.js("document.activeElement?.tagName !== 'TEXTAREA'"), "");

  await click(b, ".p2-list li:first-child .lrow");
  for (let k = 0; k < s.n; k++) await press(b, String(1 + (k % 3)));
  s = await S();
  check("every text has a verdict and the header says so", s.ver.every(Boolean) && s.summary === "Every text has a verdict.", JSON.stringify(s));
  check("Save review is enabled, without a reason", !s.off && s.why === "", s.why);

  // a double click sends one request (Review Focus 2)
  await b.js(`window.__posts = 0; const f = window.fetch; window.fetch = (u, ...r) => {
    if (/\\/pass2v2$/.test(String(u))) window.__posts++; return f(u, ...r); }; 0`);
  await b.js("const x = document.getElementById('save-review'); x.focus(); x.click(); x.click(); 0");
  await b.until("!!document.querySelector('#toast.show .undo')", 5000);
  check("after Save review, focus is on the shown text, not <body>",
        await b.js(`(() => { const a = document.activeElement; return a !== document.body && !!a.closest(${JSON.stringify(SHOWN)}); })()`),
        await b.js("document.activeElement.tagName + '#' + document.activeElement.id"));
  check("a double click on Save review sends one request", await b.js("window.__posts") === 1, String(await b.js("window.__posts")));
  s = await S();
  check("Save review toasts what it saved, with Undo", /^Review saved: .*3 verdicts\. Undo$/.test(await toastText()), await toastText());
  check("the pill turns texts reviewed without a reload; Save says nothing new", s.pill === "texts reviewed" && s.off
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

  await click(b, `.p2-list li:nth-child(${p + 1}) .lrow`);
  await click(b, `${SHOWN} .p2-rest`);
  await click(b, ".p2-list li:first-child .lrow");
  for (let k = 0; k < s.n; k++) await press(b, "1");
  await click(b, "#save-review");
  await b.until("!!document.querySelector('#toast.show .undo')", 5000);
  await load();
  s = await S();
  check("a reload shows every saved answer pressed with data-saved", s.saved === s.n + need && s.pill === "texts reviewed"
        && s.why === "Saved; nothing new", JSON.stringify(s));

  // an answer changed while the save is in flight is not sent, so it stays unsaved (review fix F1)
  await click(b, ".p2-list li:first-child .lrow");
  await press(b, "2");
  await b.js(`document.getElementById('save-review').click();
    document.querySelector('section.p2-text [data-decision=verdict] button[data-v=unsure]').click(); 0`);
  await b.until("document.getElementById('toast').textContent.startsWith('Review saved')", 5000);
  s = await S();
  check("an answer changed during the save stays unsaved", s.ver[0] === "unsure" && s.dirty === "1 change not saved" && !s.off,
        JSON.stringify(s));

  // focus follows the work when the pane swaps (review fix F2)
  const inShown = `(() => { const a = document.activeElement; return !!a && !!a.closest(${JSON.stringify(SHOWN)}); })()`;
  await b.js(`document.querySelector(${JSON.stringify(SHOWN + " .p2-next")}).focus(); 0`);
  await press(b, "Enter");
  s = await S();
  check("Next keeps the focus in the text it shows", s.at === 1 && await b.js(inShown),
        `${s.at} ${await b.js("document.activeElement?.outerHTML.slice(0, 80)")}`);
  await click(b, ".p2-list li:nth-child(3) .lrow");
  await press(b, "1"); // clears the third text's verdict, so a verdict on the second moves on to it
  await click(b, ".p2-list li:nth-child(2) .lrow");
  await b.js(`document.querySelector(${JSON.stringify(SHOWN + " [data-decision=verdict] button")}).focus(); 0`);
  await press(b, "2");
  s = await S();
  check("a verdict that moves on keeps the focus in the text it shows", s.at === 2 && await b.js(inShown),
        `${s.at} ${await b.js("document.activeElement?.outerHTML.slice(0, 80)")}`);

  await b.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: false });
  await load();
  const lay = await b.js(`(() => { const s = document.querySelector(${JSON.stringify(SHOWN)});
    return { nav: getComputedStyle(document.querySelector('.p2-nav')).display, pos: !!s.querySelector('.p2-pos').offsetParent,
      framesFirst: s.querySelector('.p2-frames').getBoundingClientRect().top < s.querySelector('.p2-fields').getBoundingClientRect().top,
      scrollW: document.documentElement.scrollWidth }; })()`);
  check("at 390 px the list is hidden, the count shows, frames sit above the fields, nothing scrolls sideways",
        lay.nav === "none" && lay.pos && lay.framesFirst && lay.scrollW <= 390, JSON.stringify(lay));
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
