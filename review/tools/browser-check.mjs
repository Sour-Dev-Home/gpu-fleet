// The review page's behaviour in a real browser, on `fleet-review demo` data (ADR 0047).
//   node review/tools/browser-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// Each check pins a fault found by hand in acceptance (2026-12-03) or a promise of the polished page.
import { rmSync } from "node:fs";
import { join } from "node:path";
import { click, demoFolder, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const near = (a, b) => Math.abs(a - b) < 0.004;
const V = "document.getElementById('video')";

let demo, b;
// The video's side of the wire, printed when a check fails (CI 2026-12-05: a seek ended in media error 2 while the
// server logged nothing): each /media/ response's status and range headers, and each failed load's reason.
const media = new Map(), mediaLog = [];
try {
  demo = await startDemo("fleet-review-check");
  b = await startEdge();
  const offsite = [];
  b.on(e => {
    if (e.method === "Network.requestWillBeSent" && !e.params.request.url.startsWith(demo.base)
        && !e.params.request.url.startsWith("data:")) offsite.push(e.params.request.url);
    if (e.method === "Network.responseReceived" && e.params.response.url.includes("/media/")) {
      const r = e.params.response, h = Object.fromEntries(Object.entries(r.headers).map(([k, v]) => [k.toLowerCase(), v]));
      media.set(e.params.requestId, r.url.replace(demo.base, ""));
      mediaLog.push(`${r.status} ${r.url.replace(demo.base, "").replace(/t=[^&]+/, "t=…")} range ${h["content-range"] ?? "-"}` +
        ` length ${h["content-length"] ?? "-"} accept-ranges ${h["accept-ranges"] ?? "-"}`);
    }
    if (e.method === "Network.loadingFailed" && media.has(e.params.requestId))
      mediaLog.push(`FAILED ${media.get(e.params.requestId)}: ${e.params.errorText}${e.params.canceled ? " (canceled)" : ""}`);
  });
  await b.send("Network.enable");
  await b.go(demo.login);

  // queue (ADR 0092): one card in dependency order; the demo's first is its one Disagree item
  // a reload may be under way: an evaluation that lands mid-navigation is retried, not a failure
  const settled = async (expr, ms = 10000) => {
    for (let t = 0; t < ms; t += 100) {
      try { if (await b.js(expr)) return true; } catch { /* the page is reloading */ }
      await sleep(100);
    }
    return false;
  };
  const card = () => b.js(`(() => { const c = document.querySelector('article.qcard'), p = c?.querySelector('.btn.p');
    return c && {stage: c.querySelector('.sect').textContent, title: c.querySelector('h2').textContent,
      needs: c.querySelector('.pill.bad')?.textContent, text: p?.textContent, href: p?.getAttribute('href'),
      primaries: document.querySelectorAll('.btn.p').length, focus: document.activeElement === p}; })()`);
  const q = await b.js(`({font: getComputedStyle(document.querySelector('h1')).fontFamily,
    loaded: [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family)})`);
  const c1 = await card();
  check("the first card is a Disagree card that needs you",
        c1 && c1.stage === "Disagree" && c1.needs === "needs you", JSON.stringify(c1));
  check("its one primary is 'Check this scene →' to the scene's borders, focused",
        c1 && c1.primaries === 1 && c1.text === "Check this scene →" && c1.href === `/scene/${c1.title}#borders` && c1.focus,
        JSON.stringify(c1));
  check("the queue links the chapter view",
        await b.js("!!document.querySelector(\"a[href='/chapter/d1']\")"), "");
  check("headings use the bundled Fraunces", q.loaded.includes("Fraunces") && /^"?Fraunces/.test(q.font),
        `${q.font} / loaded ${q.loaded}`);
  // Skip for now: the demo's Disagree stage has one item, so it stays first (a skip never leaves its stage); the
  // toast says so with Undo, the list view marks it skipped, and `u` undoes it
  await click(b, "article.qcard [data-skip]");
  const skippedSaid = `Skipped ${c1?.title} for now.`;
  check("Skip shows its toast with Undo",
        await settled(`document.querySelector('#toast.show')?.textContent.startsWith(${JSON.stringify(skippedSaid)})
          && !!document.querySelector('#toast .undo')`),
        await b.js("document.getElementById('toast').textContent"));
  const c2 = await card();
  check("a skipped card stays in its own stage: still the one Disagree card", c2?.title === c1?.title, c2?.title);
  await b.go(`${demo.base}/?view=all`);
  check("the list view marks it skipped", await b.js("document.querySelectorAll('.qlist .dim').length") === 1,
        await b.js("document.querySelectorAll('.qlist .dim').length"));
  await b.go(`${demo.base}/`);
  // the toast was spent on the first load; skip again with the key, then undo with the key
  const tap = async k => { try { await press(b, k); } catch { /* the key reloaded the page under press's wait */ } };
  await tap("s");
  check("the s key skips too", await settled("!!document.querySelector('#toast.show .undo')"), "");
  await tap("u");
  await settled("fetch('/api/queue').then(r => r.json()).then(q => !q.some(i => i.skipped))");
  await b.go(`${demo.base}/?view=all`);
  const list = await b.js(`(async () => {
    const q = await fetch('/api/queue').then(r => r.json());
    return {rows: document.querySelectorAll('.qlist li').length, deck: q.filter(i => i.stage > 0).length,
            skipped: document.querySelectorAll('.qlist .dim').length,
            heads: [...document.querySelectorAll('h2.sect')].map(h => h.textContent).join(',')}; })()`);
  check("s skips and u undoes it: nothing is marked skipped", list.skipped === 0, list.skipped);
  check("the list view lists every demo item under its stage",
        list.rows === list.deck && list.rows > 8 && list.heads === "Disagree,Borders,Leftovers,Check", JSON.stringify(list));
  await b.go(`${demo.base}/`);

  // the leftover page (ADR 0090): the stage bounded to the leftover, four equal choices, the toast on the queue
  const LEFT = "/leftover/d1/128.000-136.000";
  await b.go(`${demo.base}${LEFT}`);
  check("the leftover's video loads", await b.until(`${V}.readyState >= 1`, 90000), "readyState>=1");
  const lp = await b.js(`(() => { const s = document.getElementById('start'), e = document.getElementById('end'), w = document.getElementById('borders');
    return {primaries: document.querySelectorAll('.btn.p').length,
      choices: [...document.querySelectorAll('[data-choice]')].map(x => x.dataset.choice).join(','),
      bounds: [s.min, s.max, e.min, e.max].map(Number).join(','), focus: document.activeElement?.id,
      win: [w.dataset.from, w.dataset.to].map(Number).join(','),
      // where the thumb sits on its own scale against where the track draws the value (the range's left edge)
      thumb: 100 * (s.value - s.min) / (s.max - s.min), drawn: parseFloat(document.getElementById('range').style.left),
      confirm: !!document.getElementById('confirm'), save: !!document.getElementById('save')}; })()`);
  check("the leftover page has four equal choices and no primary, focus on the video",
        lp.primaries === 0 && lp.choices === "before,after,scene,skip" && lp.focus === "video" && !lp.confirm && !lp.save,
        JSON.stringify(lp));
  // fix wave 1: the sliders span the window as the track does (a thumb bounded to the leftover sat off its value's
  // place); the leftover's limits are the input handler's clamp, checked just below
  check("both sliders span the window, so a thumb sits where the track draws its value",
        lp.bounds === `${lp.win},${lp.win}` && Math.abs(lp.thumb - lp.drawn) < 0.01, JSON.stringify(lp));
  // past the leftover's start by slider, then by Set start here with the video before it: both stop at data-lo
  const pushed = await b.js(`(() => { const s = document.getElementById('start');
    s.value = 127; s.dispatchEvent(new Event('input')); return +s.value; })()`);
  await b.js(`${V}.pause(), ${V}.currentTime = 0`);
  await b.until(`${V}.currentTime === 0 && !${V}.seeking`, 5000);
  await click(b, "[data-set=start]");
  const setAt = await b.js("+document.getElementById('start').value");
  // the keyboard goes through the same handler: Left from the leftover's start stays on it, Right from its end too
  await b.js("document.getElementById('start').focus()");
  await press(b, "ArrowLeft");
  const keyed = await b.js("+document.getElementById('start').value");
  await b.js("document.getElementById('end').focus()");
  await press(b, "ArrowRight");
  const keyedEnd = await b.js("+document.getElementById('end').value");
  check("the start cannot pass the leftover's start", pushed === 128 && setAt === 128 && keyed === 128,
        `${pushed} ${setAt} ${keyed}`);
  check("the end cannot pass the leftover's end by key", keyedEnd === 136, keyedEnd);
  const trimmed = await b.js(`(() => { const s = document.getElementById('start');
    s.value = 130; s.dispatchEvent(new Event('input'));
    return {v: +s.value, moved: document.getElementById('start-moved').textContent}; })()`);
  check("the start trims inward", trimmed.v === 130 && trimmed.moved === "2.00 s later", JSON.stringify(trimmed));
  const lbad = await b.js(`(() => { const s = document.getElementById('start'), e = document.getElementById('end');
    s.value = 135; s.dispatchEvent(new Event('input')); e.value = 133; e.dispatchEvent(new Event('input'));
    const r = id => { const x = document.getElementById(id); return x.hidden ? 'hidden' : x.textContent; };
    const out = {dirty: r('dirty'), sb: r('start-bad'), eb: r('end-bad')};
    s.value = 130; s.dispatchEvent(new Event('input')); e.value = 136; e.dispatchEvent(new Event('input'));
    return out; })()`);
  check("a leftover with the start past the end shows only its reason, no row error",
        lbad.dirty === "the start must be before the end" && lbad.sb === "hidden" && lbad.eb === "hidden", JSON.stringify(lbad));
  // a double click sends once: the second click meets a disabled button, not a 409
  const busyLp = await b.js(`(() => { const m = document.querySelector('[data-choice=scene]'); m.click();
    const busy = m.closest('.acts').getAttribute('aria-busy'); m.click(); return busy; })()`);
  check("a choice in flight marks its row busy (aria-busy)", busyLp === "true", busyLp);
  check("Make it a scene lands on the queue", await settled("location.pathname === '/'"), "");
  const made = await settled(`document.querySelector('#toast.show:not(.error)')?.textContent.startsWith('Made d1-x001 from 6 s.')
    && !!document.querySelector('#toast .undo')`);
  check("the queue says Made d1-x001 from 6 s. with Undo", made, await b.js("document.getElementById('toast').textContent"));
  await tap("u"); // presses the toast's Undo: the recorded rows are reverted newest first
  check("after Undo the leftover is back at the same address",
        await settled(`fetch('${LEFT}').then(r => r.text()).then(t => t.includes('data-mode=leftover'))`), "");
  await b.go(`${demo.base}/`);

  await b.go(`${demo.base}/scene/d1-s006`);
  check("video metadata loads", await b.until(`${V}.readyState >= 1`, 90000), "readyState>=1");
  const state = () => b.js(`({t: ${V}.currentTime, from: +document.getElementById('borders').dataset.from,
    to: +document.getElementById('borders').dataset.to,
    start: +document.getElementById('start').value, end: +document.getElementById('end').value,
    playhead: document.getElementById('playhead').textContent, fHead: document.getElementById('f-head').textContent,
    endLabel: document.getElementById('end-label').textContent,
    save: document.getElementById('save').disabled, dirty: !document.getElementById('dirty').hidden,
    why: (document.getElementById('save-why').hidden ? 'hidden: ' : '') + document.getElementById('save-why').textContent,
    head: parseFloat(document.getElementById('head').style.left),
    range: document.getElementById('range').getBoundingClientRect().width})`);
  let s = await state();
  check("Save starts disabled with no unsaved marker, its reason beside it", s.save && !s.dirty && s.why === "No border moved",
        `disabled=${s.save} dirty=${s.dirty} why=${s.why}`);
  const confirmLink = () => b.js("document.getElementById('confirm').getAttribute('aria-describedby')");
  check("an enabled Looks right links no reason", await confirmLink() === null, String(await confirmLink()));
  const ticks = await b.js("JSON.parse(document.getElementById('borders').dataset.ticks).length");
  check("every cut and event is drawn on the track",
        await b.js("document.querySelectorAll('#ticks .tick').length") === ticks, ticks);
  check("the scene range is drawn", s.range > 50, `${s.range.toFixed(0)} px`);
  const misc = await b.js(`({setH: document.querySelector('[data-set=start]').getBoundingClientRect().height,
    fold: document.querySelector('details.frames').open,
    ticks: [...document.querySelectorAll('#ticks .tick')].map(t => t.title).every(t => t === 'cut' || t === 'game event'),
    ghosts: ['start', 'end'].map(n => document.getElementById('ghost-' + n).title).join()})`);
  check("stage buttons are at least 40px tall", misc.setH >= 40, misc.setH);
  check("the Exact frames fold is closed on load", misc.fold === false, String(misc.fold));
  const sum = await b.js(`(() => { const s = document.querySelector('details.frames > summary');
    return {display: getComputedStyle(s).display, h: s.getBoundingClientRect().height}; })()`);
  check("the Exact frames summary keeps its disclosure triangle (list-item) and is 40px tall",
        sum.display === "list-item" && sum.h >= 40, JSON.stringify(sum));
  check("tick titles are cut or game event; ghosts are machine start, machine end",
        misc.ticks && misc.ghosts === "machine start,machine end", JSON.stringify(misc));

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
    check(`[focus ${focus}] the playhead shows a clock, the fold its frame`,
          /^\d+:\d\d\.\d\d$/.test(s.playhead) && s.fHead === String(Math.round((s.from + s.t) * 60)),
          `${s.playhead} ${s.fHead}`);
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
  check("an unsaved change enables Save, shows the marker and hides Save's reason", !s.save && s.dirty && s.why === "hidden: ",
        `disabled=${s.save} dirty=${s.dirty} why=${s.why}`);
  check("the end label is a clock", /^\d+:\d\d\.\d\d$/.test(s.endLabel), s.endLabel);
  const spoken = await b.js("document.getElementById('end').getAttribute('aria-valuetext')");
  const spokenWant = await b.js(`'end ' + BordersPlan.clock(+document.getElementById('end').value)`);
  check("a screen reader hears the end slider as a clock", spoken === spokenWant, `${spoken} / ${spokenWant}`);

  // Found by the capture clip (2026-12-03): an end before the start was offered for saving, and the server's
  // refusal showed as raw JSON.
  await b.js(`${V}.currentTime = 20; 0`); await b.until(`!${V}.seeking`);
  await click(b, "[data-set=end]");
  const row = id => `(() => { const e = document.getElementById('${id}'); return e.hidden ? 'hidden' : e.textContent; })()`;
  const bad = await b.js(`({save: document.getElementById('save').disabled,
    confirm: document.getElementById('confirm').disabled, dirty: ${row("dirty")},
    endBad: ${row("end-bad")}, startBad: ${row("start-bad")},
    moved: [${row("start-moved")}, ${row("end-moved")}], oldText: !![...document.querySelectorAll('#borders *')]
      .find(e => e.children.length === 0 && e.textContent.includes('the start must be before the end')),
    why: (document.getElementById('save-why').hidden ? 'hidden: ' : '') + document.getElementById('save-why').textContent})`);
  check("an end before the start cannot be saved or confirmed; the error sits on the End row",
        bad.save && bad.confirm && bad.why === "Fix the end first" && bad.endBad === "Before the start"
        && bad.startBad === "hidden" && bad.dirty === "hidden" && bad.moved.join() === "hidden,hidden" && !bad.oldText,
        JSON.stringify(bad));
  check("a disabled Looks right names its reason (Fix the end first) by aria-describedby", await confirmLink() === "save-why",
        String(await confirmLink()));
  const ariaOf = () => b.js(`['start', 'end'].map(n => { const s = document.getElementById(n);
    return n + ':' + s.getAttribute('aria-invalid') + '/' + s.getAttribute('aria-describedby'); }).join(' ')`);
  const ariaBad = await ariaOf();
  check("the wrong row's slider is aria-invalid and described by its error; the other has neither",
        ariaBad === "start:null/null end:true/end-bad", ariaBad);
  check("the row error is the canonical field-error kind",
        await b.js("document.getElementById('end-bad').className") === "field-error");
  // the other way round: the start dragged past the end by slider, Snap off
  const startPast = await b.js(`(() => { document.getElementById('snap').checked = false;
    const s = document.getElementById('start'), e = document.getElementById('end');
    s.value = +e.value + 2; s.dispatchEvent(new Event('input'));
    return {startBad: ${row("start-bad")}, endBad: ${row("end-bad")},
      why: document.getElementById('save-why').textContent}; })()`);
  check("a start past the end: After the end on the Start row, Fix the start first",
        startPast.startBad === "After the end" && startPast.endBad === "hidden" && startPast.why === "Fix the start first",
        JSON.stringify(startPast));
  await b.js(`(() => { for (const n of ['start', 'end']) { const s = document.getElementById(n);
    s.value = document.getElementById('borders').dataset[n]; s.dispatchEvent(new Event('input')); }
    document.getElementById('snap').checked = true; })()`); // put both back
  const ariaOk = await ariaOf();
  check("fixed: neither slider keeps aria-invalid or aria-describedby", ariaOk === "start:null/null end:null/null", ariaOk);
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

  // S and E set the borders at the video's frame (ADR 0083); the primary button follows the unsaved state.
  const keyDown = k => b.js(`document.body.dispatchEvent(new KeyboardEvent('keydown', {key: '${k}', bubbles: true})); 0`);
  await b.js(`document.activeElement.blur(); ${V}.currentTime = 25; 0`); await b.until(`!${V}.seeking`);
  await keyDown("s");
  s = await state();
  check("S sets the start at the video's frame", near(s.start, s.from + s.t), `start=${s.start} video=${s.from + s.t}`);
  const prim = await b.js(`({save: document.getElementById('save').classList.contains('p'),
    confirm: document.getElementById('confirm').classList.contains('p'),
    noWhy: !document.querySelector('.phead .why'),
    dirty: document.getElementById('dirty').hidden ? 'hidden' : document.getElementById('dirty').textContent,
    moved: document.getElementById('start-moved').textContent})`);
  check("an unsaved move makes Save the primary button, shows Not saved and says how far", prim.save && !prim.confirm
        && prim.noWhy && prim.dirty === "Not saved" && /^\d+\.\d\d s (earlier|later)$/.test(prim.moved), JSON.stringify(prim));
  // moved back by slider: nothing differs from the saved borders
  const movedBack = await b.js(`(() => { for (const n of ['start', 'end']) { const s = document.getElementById(n);
      s.value = document.getElementById('borders').dataset[n]; s.dispatchEvent(new Event('input')); }
    return {save: document.getElementById('save').disabled, why: document.getElementById('save-why').textContent,
      dirty: document.getElementById('dirty').hidden, moved: document.getElementById('start-moved').hidden}; })()`);
  check("a border moved back to its saved value disables Save: No border moved, no marker, no moved words",
        movedBack.save && movedBack.why === "No border moved" && movedBack.dirty && movedBack.moved, JSON.stringify(movedBack));
  await b.js(`${V}.currentTime = 25; 0`); await b.until(`!${V}.seeking`);
  await keyDown("s"); // moved again, as the rest of the walk expects
  await b.js(`${V}.currentTime = 45; 0`); await b.until(`!${V}.seeking`);
  await keyDown("e");
  s = await state();
  check("E sets the end at the video's frame", near(s.end, s.from + s.t), `end=${s.end} video=${s.from + s.t}`);
  check("Looks right enabled again drops the reason link", await confirmLink() === null
        && !(await b.js("document.getElementById('confirm').disabled")), String(await confirmLink()));
  const before = s.start;
  await b.js(`(() => { const i = document.createElement('input'); i.type = 'text'; i.id = '__t';
    document.querySelector('.rail').appendChild(i); i.focus(); })()`);
  await b.js(`${V}.currentTime = 30; 0`); await b.until(`!${V}.seeking`);
  await b.js(`document.getElementById('__t').dispatchEvent(new KeyboardEvent('keydown', {key: 's', bubbles: true})); 0`);
  s = await state();
  check("S is ignored while typing in a text field", s.start === before, `start=${s.start} before=${before}`);
  await b.js(`document.getElementById('__t').remove(); document.activeElement.blur(); 0`);
  await b.js(`document.body.dispatchEvent(new KeyboardEvent('keydown', {key: 's', ctrlKey: true, bubbles: true})); 0`);
  s = await state();
  check("Ctrl+S does not set the start", s.start === before, `start=${s.start} before=${before}`);
  await b.js(`document.getElementById('confirm').dispatchEvent(new KeyboardEvent('keydown', {key: 's', bubbles: true})); 0`);
  s = await state();
  check("S with a button focused does not set the start", s.start === before, `start=${s.start} before=${before}`);
  await b.js(`${V}.pause(); document.activeElement.blur(); 0`);
  await keyDown(" ");
  const playing = await b.until(`!${V}.paused`, 3000);
  await keyDown(" ");
  check("Space plays and pauses the video", playing && await b.js(`${V}.paused`), `playing=${playing}`);
  // final review M1: Space on a focused checkbox, summary or link is that control's, not the video's
  for (const [what, sel] of [["the Snap checkbox", "#snap"], ["a fold's summary", "details.how > summary"],
                             ["a link", "#listen-btn"]]) {
    const got = await b.js(`(() => { ${V}.pause(); const t = document.querySelector(${JSON.stringify(sel)}); t.focus();
      const ev = new KeyboardEvent('keydown', {key: ' ', bubbles: true, cancelable: true}); t.dispatchEvent(ev);
      return {kept: !ev.defaultPrevented, paused: ${V}.paused}; })()`);
    await sleep(150);
    check(`Space on ${what} leaves the video alone`, got.kept && got.paused && await b.js(`${V}.paused`), JSON.stringify(got));
  }
  await b.js(`${V}.pause(); document.activeElement.blur(); 0`);

  // a sensible pair, then Save: toast, Save disabled again, on to the next item
  await b.js(`${V}.currentTime = 31; 0`); await b.until(`!${V}.seeking`);
  await click(b, "[data-set=start]");
  await b.js(`${V}.currentTime = 53; 0`); await b.until(`!${V}.seeking`);
  await click(b, "[data-set=end]");
  await click(b, "#save");
  // Task 9: a save goes straight back to the queue, whose toast says what was saved and carries Undo
  check("after Save, the page returns to the queue", await b.until("location.pathname === '/'", 5000),
        await b.js("location.pathname"));
  check("Save shows the toast on the queue, with Undo",
        await b.until(`document.querySelector('#toast.show')?.textContent.startsWith('Saved the borders of d1-s006.')
          && !!document.querySelector('#toast .undo')`, 5000),
        await b.js("document.getElementById('toast').textContent"));
  // Looks right: confirms, returns to the queue with the toast and Undo; u undoes it
  await b.go(`${demo.base}/scene/d1-s007`);
  check("d1-s007 starts not confirmed", await b.js(`fetch('/scene/d1-s007').then(r => r.text()).then(t => !t.includes('>confirmed<'))`), "");
  await click(b, "#confirm");
  check("Looks right returns to the queue", await b.until("location.pathname === '/'", 5000), await b.js("location.pathname"));
  check("Looks right toasts Confirmed the borders of d1-s007 with Undo",
        await b.until(`document.querySelector('#toast.show')?.textContent.startsWith('Confirmed the borders of d1-s007.')
          && !!document.querySelector('#toast .undo')`, 5000), await b.js("document.getElementById('toast').textContent"));
  check("the scene is confirmed after Looks right",
        await b.js(`fetch('/scene/d1-s007').then(r => r.text()).then(t => t.includes('>confirmed<'))`), "");
  await tap("u");
  check("u on the toast undoes the confirmation", await settled(
        `fetch('/scene/d1-s007').then(r => r.text()).then(t => !t.includes('>confirmed<'))`), "");
  await b.go(`${demo.base}/`);
  const politeness = () => b.js("(t => `${t.getAttribute('role')} ${t.getAttribute('aria-live')}`)(document.getElementById('toast'))");
  check("a notice is a polite status", await politeness() === "status polite", await politeness());

  // Finding the listening room (maintainer's demo test, 2026-12-04): a button by the title, F/A hint, links in the
  // chapter view's list (the queue page's scenes table left it, ADR 0092)
  await b.go(`${demo.base}/scene/d1-s006`);
  const lb = await b.js(`(() => { const a = document.getElementById('listen-btn'); a.focus();
    return {href: a.getAttribute('href'), text: a.textContent, focus: document.activeElement === a,
      hidden: document.getElementById('listen-hint').hidden}; })()`);
  check("a Listen button by the title reaches the room and takes focus",
        lb.href === "/scene/d1-s006/listen" && lb.text === "Listen to it" && lb.focus, lb.href);
  check("the hint is hidden until F or A", lb.hidden === true, "");
  check("the History link says History, no count", await b.js(
    "document.querySelector(\".rail a[href^='/history/']\").textContent.trim()") === "History", "");
  await b.js(`(() => { const i = document.createElement('input'); i.type = 'text'; i.id = 'probe';
    document.body.appendChild(i); i.focus(); })()`);
  await press(b, "f"); await press(b, "a");
  check("typing F and A in a text field does not show the hint",
        await b.js("document.getElementById('listen-hint').hidden") === true, "");
  await b.js("document.getElementById('probe').remove(); document.activeElement.blur()");
  await press(b, "a");
  const hint = await b.js(`({hidden: document.getElementById('listen-hint').hidden,
    text: document.getElementById('listen-hint').textContent,
    href: document.querySelector('#listen-hint a').getAttribute('href')})`);
  check("A on the review page shows the hint with a link to the room",
        !hint.hidden && /F and A work in the listening room/.test(hint.text) && hint.href === "/scene/d1-s006/listen", hint.text);
  await b.go(`${demo.base}/scene/d1-s007`);
  await press(b, "f");
  check("F shows the hint too", await b.js("!document.getElementById('listen-hint').hidden"), "");
  await b.go(`${demo.base}/scene/d1-s006/listen`);
  const backLink = await b.js("(() => { const a = document.getElementById('back-review'); return [a.getAttribute('href'), a.textContent]; })()");
  check("the room links back to the scene's review page", backLink[0] === "/scene/d1-s006" && /Review/.test(backLink[1]), backLink.join(" "));
  await b.go(`${demo.base}/chapter/d1`);
  await b.until("document.querySelectorAll('#scene-list li').length > 0", 10000);
  const cl = await b.js("[...document.querySelectorAll('#scene-list a[aria-label^=Listen]')].map(a => a.getAttribute('href'))");
  check("the chapter view lists a Listen link per scene", cl.length === (await b.js("fetch('/api/chapter/d1').then(r => r.json()).then(d => d.scenes.length)")) &&cl[0].endsWith("/listen"), cl.length);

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
          // on a miss, say what the video is stuck on (CI 2026-12-05: right time, but the wait timed out)
          await b.js(`(() => { const v = ${V}; return (+document.getElementById('borders').dataset.from + v.currentTime)` +
            ` + ' (readyState ' + v.readyState + ', seeking ' + v.seeking + ', networkState ' + v.networkState +` +
            ` ', error ' + (v.error ? v.error.code : 'none') + ', src ' + (v.currentSrc ? 'set' : 'none') + ')'; })()`));
    if (!landed) // the same file asked for again with a range, from the page (its cookie): what does the server send?
      mediaLog.push("probe " + await b.js(`(async () => { const v = ${V}; if (!v.currentSrc) return 'no src';
        const r = await fetch(v.currentSrc, {headers: {Range: 'bytes=1000000-'}}); const n = (await r.arrayBuffer()).byteLength;
        return r.status + ' range ' + r.headers.get('content-range') + ' length ' + r.headers.get('content-length') +
          ' got ' + n + ' bytes, ' + v.error?.message; })()`));
  }

  // The chapter view (ADR 0051)
  await b.go(`${demo.base}/chapter/d1`);
  check("the chapter page shows the whole chapter's range",
        await b.until("document.getElementById('axis-range').textContent === '0:00 – 2:52'", 10000),
        await b.js("document.getElementById('axis-range').textContent"));
  check("a chapter with a matching run shows no notes",
        await b.js("document.querySelectorAll('#notes .note').length") === 0, "");
  const payload = await b.js("fetch('/api/chapter/d1').then(r => r.json())");
  check("one dot per matched line",
        await b.until(`document.querySelectorAll('#alignment circle.dot').length === ${payload.lines.length}`, 10000),
        payload.lines.length);
  const SB = "#strip a.block:not(:has(.leftover, .skipped))"; // scene blocks (leftovers and skipped are checked below)
  const ch = await b.js(`({blocks: [...document.querySelectorAll('${SB}')].map(a => a.getAttribute('aria-label')),
    hrefs: [...document.querySelectorAll('${SB}')].map(a => a.getAttribute('href')),
    good: document.querySelectorAll('#alignment circle.dot.good').length,
    weak: document.querySelectorAll('#alignment circle.dot.weak').length})`);
  check("one strip block per scene", ch.blocks.length === payload.scenes.length, ch.blocks.length);
  check("a block is named by its scene and state", ch.blocks.every(n => /^d1-s00\d: \S/.test(n)), ch.blocks.join(" | "));
  check("a block links to its scene page", ch.hrefs.every(h => /^\/scene\/d1-s00\d$/.test(h)), ch.hrefs.join(" "));
  check("Tab can reach a block",
        await b.js("(() => { const a = document.querySelector('#strip a.block'); a.focus(); return document.activeElement === a; })()"), "");
  check("a score of 0.6 or more is filled, below is hollow", ch.good === 13 && ch.weak === 4,
        `good=${ch.good} weak=${ch.weak}`);
  const acc = await b.js(`(() => { const probe = document.createElement('span'); probe.style.color = 'var(--conflict)';
    document.body.appendChild(probe); const red = getComputedStyle(probe).color; probe.remove();
    const marks = [...document.querySelectorAll('#acceptance rect.mark')];
    return {marks: marks.length, red: marks.filter(m => getComputedStyle(m).fill === red)
      .map(m => m.dataset.scene + ' ' + m.dataset.which)}; })()`);
  check("a start and an end mark per confirmed scene the run placed", acc.marks === 8, acc.marks);
  check("only the mark outside ±2 frames is red", acc.red.length === 1 && acc.red[0] === "d1-s003 end",
        acc.red.join(",") || "none");

  // The chapter page in the frame (ADR 0083): next scene on top, a pill per row, ink and one red in the strip
  const fr = await b.js(`(() => {
    const p = document.querySelector('.phead a.btn.p');
    const probe = document.createElement('span'); probe.style.color = 'var(--ink-soft)';
    document.body.appendChild(probe); const ink = getComputedStyle(probe).color; probe.remove();
    const fills = [...document.querySelectorAll('.strip .fill')].map(r => { const s = getComputedStyle(r);
      return {state: r.getAttribute('class'), fill: s.fill, stroke: s.stroke}; });
    const cprobe = document.createElement('span'); cprobe.style.color = 'var(--conflict)';
    document.body.appendChild(cprobe); const red = getComputedStyle(cprobe).color; cprobe.remove();
    const hollow = f => f.fill === 'none' || f.fill === 'rgba(0, 0, 0, 0)';
    const conflicts = fills.filter(f => f.state.includes('conflict'));
    const own = f => /leftover|skipped/.test(f.state); // hatched / muted blocks are checked on their own below
    const odd = fills.filter(f => !own(f) && !f.state.includes('conflict') && !hollow(f) && f.fill !== ink);
    const badConflict = conflicts.filter(f => !(hollow(f) && f.stroke === red));
    return {href: p && p.getAttribute('href'), rows: document.querySelectorAll('#scene-list li').length,
      pills: document.querySelectorAll('#scene-list li .pill').length, odd: odd.map(f => f.state + ' ' + f.fill),
      conflicts: conflicts.length, badConflict: badConflict.map(f => f.fill + ' / ' + f.stroke),
      cells: [...document.querySelectorAll('#scene-list li')].every(li => li.children.length === 5)}; })()`);
  // final review: the primary goes to the first To do item, a scene with a problem first, then story order
  const nextScene = payload.scenes.find(s => s.state === "conflict")
    || payload.scenes.find(s => s.state !== "done" && s.state !== "muted");
  check("the primary button links to the first To do scene (a problem first)",
        nextScene && fr.href === `/scene/${nextScene.scene}`, `${fr.href} vs ${nextScene && nextScene.scene}`);
  check("every scene row has a state pill", fr.rows === payload.scenes.length && fr.pills === fr.rows, `${fr.pills}/${fr.rows}`);
  check("strip fills are ink or hollow", fr.odd.length === 0, fr.odd.join(" | "));
  // Task 9: leftovers hatched and linked, skipped stretches muted and linked to History, a History link per row
  const left = await b.js(`(() => ({
    hatched: [...document.querySelectorAll('#strip a.block rect.fill.leftover')].map(r => ({
      href: r.closest('a').getAttribute('href'), label: r.closest('a').getAttribute('aria-label'),
      fill: getComputedStyle(r).fill, dash: getComputedStyle(r).strokeDasharray})),
    skipped: [...document.querySelectorAll('#strip a.block rect.fill.skipped')].map(r => r.closest('a').getAttribute('href')),
    history: [...document.querySelectorAll('#scene-list li')].map(li => li.querySelector("a[href^='/history/']")?.getAttribute('href')),
    summary: document.querySelector('.phead')?.textContent || ''}))()`);
  check("a leftover is a hatched block linking its page, labelled with its seconds",
        left.hatched.length === payload.leftovers.length
          && left.hatched.every((h, i) => h.href === payload.leftovers[i].url && /^leftover, [\d.]+ s in no scene$/.test(h.label)
            && h.fill.includes('leftover-hatch') && h.dash !== 'none'), JSON.stringify(left.hatched));
  check("a skipped stretch is a muted block linking its History",
        left.skipped.length === payload.skipped.length
          && left.skipped.every((h, i) => h === `/history/${payload.skipped[i].id}`), left.skipped.join(" "));
  // fix wave 7: Tab walks the strip in story order, leftovers and skipped stretches in place among the scenes
  const strip = await b.js("[...document.querySelectorAll('#strip a.block')].map(a => a.getAttribute('href'))");
  const story = [...payload.leftovers.map(l => [l.start, 0, l.url]),
                 ...payload.skipped.map(k => [k.start, 1, `/history/${k.id}`]),
                 ...payload.scenes.map(s => [s.start, 2, `/scene/${s.scene}`])]
    .sort((p, q) => p[0] - q[0] || p[1] - q[1]).map(p => p[2]);
  check("the strip's links are in story order, a leftover among the scenes",
        payload.leftovers.length + payload.skipped.length > 0 && strip.join(" ") === story.join(" ")
          && strip[0].startsWith("/scene/"), strip.join(" "));
  check("every scene row links its History",
        left.history.length === payload.scenes.length
          && left.history.every((h, i) => h === `/history/${payload.scenes[i].scene}`), left.history.join(" "));
  check("the summary line carries the coverage",
        /covered \d+%/.test(left.summary) && (payload.leftovers.length === 0 || /\d+ leftovers? \([\d.]+ s\)/.test(left.summary)),
        left.summary.slice(0, 200));
  const wantConflicts = payload.scenes.filter(s => s.state === "conflict").length;
  check("conflict blocks render hollow with a red outline",
        fr.conflicts === wantConflicts && fr.badConflict.length === 0, `${fr.conflicts}/${wantConflicts} ${fr.badConflict.join(" | ")}`);
  check("the next scene's band has the one accent ring",
        await b.js(`document.querySelectorAll('#strip rect.ring').length === 1 &&
          getComputedStyle(document.querySelector('#strip rect.ring')).stroke !== 'none'`), "");
  check("a scene row has Scene, Status, Lines, Choices, Listen", fr.cells, "");
  check("the demo chapter has a scene to mark", await b.js("!!document.querySelector('#scene-list li button.btn')"), "");
  await b.js("document.querySelector('#scene-list li button.btn').click()");
  check("Mark choices shows the choice inputs in its row",
        await b.js("document.querySelectorAll('#scene-list li .choice-marks').length") === 1, "");
  // mark that scene "none", reload: the plain text is back and a small Edit control reopens the same inputs
  await b.js("document.querySelector('#scene-list li .choice-marks input[type=checkbox]').click()");
  check("the mark is saved", await b.until(
        "fetch('/api/chapter/d1').then(r => r.json()).then(d => Object.values(d.choices).some(c => c.none))", 10000), "");
  await b.go(`${demo.base}/chapter/d1`);
  await b.until("document.querySelectorAll('#scene-list li').length > 0", 10000);
  check("a marked row reads none and keeps an Edit control",
        await b.js("(() => { const c = document.querySelector('#scene-list li .choices-cell'); " +
                   "return /^none/.test(c.textContent) && !!c.querySelector('button.btn'); })()"), "");
  await b.js("[...document.querySelectorAll('#scene-list li button.btn')].find(x => x.textContent === 'Edit').click()");
  check("Edit reopens the choice inputs in that row",
        await b.js("document.querySelectorAll('#scene-list li .choice-marks').length") === 1, "");
  await b.until(`document.querySelectorAll('#alignment circle.dot').length === ${payload.lines.length}`, 10000);

  // the keyboard path: focus the plot (selects the first dot in time), three steps right, Enter
  await b.js("document.getElementById('alignment').focus()");
  for (let i = 0; i < 3; i++) await press(b, "ArrowRight");
  await press(b, "Enter");
  const byTime = payload.lines.slice().sort((p, q) => p.t - q.t || p.order - q.order);
  check("the arrow keys and Enter open a line",
        await b.until(`!document.getElementById('panel').hidden && ` +
                      `document.getElementById('p-order').textContent === '${byTime[3].order}'`, 5000),
        await b.js("document.getElementById('p-order').textContent"));
  // the open panel takes a grid column: the rows redraw narrower instead of running under it
  const fit = await b.js(`new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => {
    const p = document.getElementById('panel').getBoundingClientRect().left;
    r(['strip', 'acceptance', 'alignment', 'axis'].map(id => {
      const s = document.querySelector('#' + id + ' > svg'); return id + ':' + Math.round(s.getBoundingClientRect().right - p);
    })); })))`);
  check("the rows stop short of the open panel", fit.every(s => +s.split(":")[1] < 0), fit.join(" "));

  // a click opens the invented line's script and heard text, a frame and a link to that moment
  await click(b, "#alignment circle.dot[data-order='3']");
  check("clicking a dot shows the script and heard text",
        await b.until("document.getElementById('p-script').textContent === 'Morning came late to the square.' && " +
                      "document.getElementById('p-heard').textContent === 'morning came late to the square'", 5000),
        await b.js("document.getElementById('p-script').textContent + ' / ' + document.getElementById('p-heard').textContent"));
  check("the panel shows a frame",
        await b.until("document.getElementById('p-frame').complete && document.getElementById('p-frame').naturalWidth > 0", 60000), "");
  const open = await b.js("document.getElementById('p-open').getAttribute('href')");
  check("the panel opens the scene at that moment", open === "/scene/d1-s002?at=14.000", open);

  // drag across the strip: every row zooms; Whole chapter restores
  const r0 = await b.js("document.getElementById('axis-range').textContent");
  const g = await b.js(`(() => { const s = document.getElementById('strip');
    s.scrollIntoView({block: 'center', behavior: 'instant'}); const q = s.getBoundingClientRect();
    return {x0: q.x + q.width * 0.25, x1: q.x + q.width * 0.5, y: q.y + 20}; })()`);
  const dragAcross = async (x0, x1, y) => {
    await b.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: x0, y });
    await b.send("Input.dispatchMouseEvent", { type: "mousePressed", x: x0, y, button: "left", clickCount: 1 });
    for (let i = 1; i <= 10; i++)
      await b.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: x0 + (x1 - x0) * i / 10, y, button: "left" });
    await b.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: x1, y, button: "left", clickCount: 1 });
    await sleep(300);
  };
  await dragAcross(g.x0, g.x1, g.y);
  const z = await b.js(`({range: document.getElementById('axis-range').textContent,
    whole: document.getElementById('whole').disabled, path: location.pathname, whyHidden: document.getElementById('whole-why').hidden,
    dots: document.querySelectorAll('#alignment circle.dot').length})`);
  check("a drag across the strip zooms every row (and opens no scene); Whole chapter's reason hides",
        z.range !== r0 && !z.whole && z.whyHidden && z.dots < payload.lines.length && z.path === "/chapter/d1", JSON.stringify(z));
  // zoom again (about 11 s across), then drag 12 px inside one block: under 0.5 s, so nothing redraws and the
  // release lands on the same link; the click that follows must not open the scene
  await dragAcross(g.x0, g.x1, g.y);
  const blk = await b.js(`(() => { const r = [...document.querySelectorAll('${SB} rect')]
    .map(e => e.getBoundingClientRect()).reduce((a, c) => c.width > a.width ? c : a);
    return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
  const r2 = await b.js("document.getElementById('axis-range').textContent");
  // 12 px stays under 0.5 s only because the view is ~11 s wide at the 1280 px viewport
  await dragAcross(blk.x, blk.x + 12, blk.y);
  await sleep(700);
  const short = await b.js(`({path: location.pathname, range: document.getElementById('axis-range')?.textContent})`);
  check("a short drag on one block opens no scene", short.path === "/chapter/d1" && short.range === r2,
        JSON.stringify({ r2, ...short }));
  await click(b, "#whole");
  const back = await b.js(`({range: document.getElementById('axis-range').textContent,
    why: document.getElementById('whole-why').hidden ? '' : document.getElementById('whole-why').textContent,
    dots: document.querySelectorAll('#alignment circle.dot').length})`);
  check("Whole chapter restores the axis and says Not zoomed beside it",
        back.range === r0 && back.why === "Not zoomed" && back.dots === payload.lines.length, JSON.stringify(back));

  // the chapter's request fails at the network: the page says so instead of staying blank
  await b.send("Fetch.enable", { patterns: [{ urlPattern: "*/api/chapter/d1" }] });
  b.on(e => { if (e.method === "Fetch.requestPaused")
    b.send("Fetch.failRequest", { requestId: e.params.requestId, errorReason: "Failed" }); });
  await b.go(`${demo.base}/chapter/d1`);
  check("a chapter that cannot load says so",
        await b.until("document.getElementById('toast').classList.contains('error') && " +
                      "document.getElementById('toast').textContent.startsWith('could not load the chapter')", 5000),
        await b.js("document.getElementById('toast').textContent"));
  check("an error is announced at once (role=alert, aria-live=assertive)", await politeness() === "alert assertive", await politeness());
  await b.send("Fetch.disable");

  // the page frame on every page (ADR 0083), d1-s002 being the borders page with a scene card
  const PAGES = ["/", "/scene/d1-s006", "/scene/d1-s002", "/chapter/d1", "/chapter/d1/bible", "/scene/d1-s003/pass2",
                 "/scene/d1-s003/listen", "/history/d1-s003", "/leftover/d1/128.000-136.000"];
  const settle = async () => {
    await b.until("document.readyState === 'complete' && (!document.getElementById('listen') "
                  + "|| document.getElementById('listen').dataset.ready === '1')", 90000);
    await sleep(300); // the room and the bible fill their rails and cards after load
  };
  // wide: one accent button, the reason under the buttons, and a rail that never scrolls sideways (UI review I-1,
  // I-3; final review I1: every accent-filled button counts, whatever its class)
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  for (const path of PAGES) {
    await b.go(`${demo.base}${path}`);
    await settle();
    const f = await b.js(`(() => {
      const probe = document.body.appendChild(document.createElement('i'));
      probe.style.background = 'var(--accent)'; const accent = getComputedStyle(probe).backgroundColor; probe.remove();
      const filled = [...document.querySelectorAll('button, a')].filter(e => e.offsetParent !== null
        && getComputedStyle(e).backgroundColor === accent).map(e => e.id || e.textContent.trim());
      const r = document.querySelector('.rail'), why = document.querySelector('.phead .why');
      const btns = [...document.querySelectorAll('.phead .primary > :not(.why)')];
      // a To do row's mark ("place", "shots") stays on one line: its text, not its box (the row stretches the box)
      const oneLine = e => { const g = document.createRange(); g.selectNodeContents(e);
        return new Set([...g.getClientRects()].map(x => Math.round(x.top))).size <= 1; };
      const right = r && r.getBoundingClientRect().left + r.clientLeft + r.clientWidth;
      const wide = r ? [...r.querySelectorAll('*')].filter(e => e.getBoundingClientRect().right > right + 0.5)
        .map(e => e.tagName + '.' + e.className + ' ' + (e.textContent || '').trim().slice(0, 30)) : [];
      if (r && r.scrollWidth > r.clientWidth) wide.push(r.scrollWidth + '/' + r.clientWidth);
      for (const n of document.querySelectorAll('ul.todo .n')) if (!oneLine(n)) wide.push('mark wraps: ' + n.textContent);
      return { filled, wide: wide.slice(-4), railOk: (!r || r.scrollWidth <= r.clientWidth)
                 && [...document.querySelectorAll('ul.todo .n')].every(oneLine),
               whyUnder: !why || btns.every(x => why.getBoundingClientRect().top >= x.getBoundingClientRect().bottom - 1) };
    })()`);
    // history has no primary action (spec); a leftover's four choices are equal (ADR 0090)
    const want = path.startsWith("/history") || path.startsWith("/leftover") ? 0 : 1;
    check(`wide ${path}: exactly ${want} accent-filled button`, f.filled.length === want, JSON.stringify(f.filled));
    check(`wide ${path}: the rail never scrolls sideways`, f.railOk, JSON.stringify(f.wide));
    check(`wide ${path}: the reason sits under the buttons`, f.whyUnder, path);
  }
  // narrow (ADR 0084): no sideways scroll; the header (one column), then the work, then the rail
  await b.send("Emulation.setDeviceMetricsOverride", { width: 800, height: 900, deviceScaleFactor: 1, mobile: false });
  for (const path of PAGES) {
    await b.go(`${demo.base}${path}`);
    await settle();
    check(`narrow ${path}: no sideways scroll`, await b.js("document.documentElement.scrollWidth <= innerWidth"), path);
    const n = await b.js(`(() => { const top = s => document.querySelector(s)?.getBoundingClientRect();
      const r = top('.rail'), w = top('.work'), h1 = top('.phead h1'), p = top('.phead .primary');
      return { workFirst: !r || w.top < r.top, oneColumn: !p || p.top >= h1.bottom,
               whyLeft: !document.querySelector('.phead .why')
                 || getComputedStyle(document.querySelector('.phead .why')).textAlign !== 'right' }; })()`);
    check(`narrow ${path}: the work comes before the rail`, n.workFirst, path);
    check(`narrow ${path}: the header is one column, its reason left-aligned`, n.oneColumn && n.whyLeft, JSON.stringify(n));
  }
  await b.send("Emulation.clearDeviceMetricsOverride");

  // The whole walk (Task 10, ADR 0090 + 0092), last because it confirms the chapter. A skip never leaves its stage, so
  // the leftover card comes first only once Disagree and Borders are empty: those are confirmed through the API.
  const refused = []; // every API call of the walk must be accepted, or a later check fails for the wrong reason
  const api = async (url, body) => {
    const status = await b.js(`fetch(${JSON.stringify(url)}, {method: 'POST', headers: {'content-type':
      'application/json'}, body: ${JSON.stringify(JSON.stringify(body ?? {}))}}).then(r => r.status)`);
    if (status !== 200) refused.push(`${status} ${url}`);
  };
  const getQueue = () => b.js("fetch('/api/queue').then(r => r.json())");
  const leftCard = () => b.js(`(() => { const c = document.querySelector('article.qcard'), d = c?.querySelector('.decision');
    return c && {stage: c.querySelector('.sect')?.textContent, address: d?.dataset.address,
      choices: [...c.querySelectorAll('[data-choice]')].map(x => x.dataset.choice).join(','),
      primaries: document.querySelectorAll('.btn.p').length}; })()`);
  // a toast's Undo, pressed with the mouse once the slide-in has finished. An earlier task blamed the slide-in for a
  // click that did nothing and pressed u instead; the cause was `#toast`'s pointer-events: none outranking the
  // has-undo rule, so this click is the one that fails without that fix
  const clickUndo = async () => {
    await b.js("Promise.all(document.getElementById('toast').getAnimations().map(a => a.finished)).then(() => true)");
    await click(b, "#toast .undo");
  };
  const toastSays = said => settled(`document.querySelector('#toast.show:not(.error)')?.textContent.startsWith(${JSON.stringify(said)})
    && !!document.querySelector('#toast .undo')`);
  // d1-s006 back on its machine borders (the Save above moved them), so the demo's leftover is 128-136 again
  await api("/api/scene/d1-s006/borders", { action: "save", start: 104, end: 128 });
  await b.go(`${demo.base}/`); // the stage counts of this visit are what the stage-change line compares with
  await api("/api/scene/d1-s003/borders", { action: "save", start: 34, end: 59.25 }); // the Disagree card resolved
  for (let i = 0; i < 15; i++) {
    const open = (await getQueue()).find(x => x.stage === 1 || x.stage === 2);
    if (!open) break;
    await api(`/api/scene/${open.scene}/borders`, { action: "confirm" });
  }
  await b.go(`${demo.base}/`);
  const moment = await b.js("document.getElementById('moment').textContent");
  check("the stage-change line says Borders is done", moment === "✓ Disagree done · ✓ Borders done", moment);
  let lc = await leftCard();
  check("with Borders done, the first card is the leftover: four choices, no primary",
        lc?.stage === "Leftovers" && lc.address === "128.000-136.000" && lc.choices === "before,after,scene,skip"
          && lc.primaries === 0, JSON.stringify(lc));
  // fix wave 5: on a short window the leftover card's focus lands on its video without scrolling the title under
  // the sticky header
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 300, deviceScaleFactor: 1, mobile: false });
  await b.go(`${demo.base}/`);
  const lfocus = await b.js(`(() => { const h = document.querySelector('article.qcard h2').getBoundingClientRect();
    return {focus: document.activeElement?.tagName, scrollY, below: h.top >= document.querySelector('header.bar').getBoundingClientRect().bottom}; })()`);
  await b.send("Emulation.clearDeviceMetricsOverride");
  check("the leftover card focuses its video without scrolling its title away",
        lfocus.focus === "VIDEO" && lfocus.scrollY === 0 && lfocus.below, JSON.stringify(lfocus));
  // fix wave 2: a double click sends once, and the row says it is busy while the request is in flight
  const dbl = await b.js(`(() => { let n = 0; const f = window.fetch;
    window.fetch = (u, o) => { if (String(u).includes('/api/leftover/')) n++; return f(u, o); };
    const m = document.querySelector('article.qcard [data-choice=before]'); m.click();
    const busy = m.closest('.acts').getAttribute('aria-busy'); m.click(); return {n, busy}; })()`);
  check("a double click on a leftover card's choice sends one request, its row aria-busy",
        dbl.n === 1 && dbl.busy === "true", JSON.stringify(dbl));
  check("Add to the scene before: the toast says Added 8 s to d1-s006. with Undo",
        await toastSays("Added 8 s to d1-s006."), await b.js("document.getElementById('toast').textContent"));
  await clickUndo();
  check("a mouse click on Undo brings the leftover card back",
        await settled(`(c => c?.dataset.address === '128.000-136.000')(document.querySelector('article.qcard .decision'))`),
        JSON.stringify(await leftCard()));

  // Make it a scene after trimming the start to 131: d1-x002 (x001 was made and undone above), and the trimmed-off
  // 128-131 comes back as a smaller leftover
  await b.go(`${demo.base}${LEFT}`);
  await b.until(`${V}.readyState >= 1`, 90000);
  await b.js("(() => { const s = document.getElementById('start'); s.value = 131; s.dispatchEvent(new Event('input')); })()");
  await click(b, "[data-choice=scene]");
  check("Make it a scene after a trim: Made d1-x002 from 5 s. on the queue",
        await settled("location.pathname === '/'") && await toastSays("Made d1-x002 from 5 s."),
        await b.js("document.getElementById('toast').textContent"));
  lc = await leftCard();
  check("the trimmed-off 3 s are the next card, a smaller leftover", lc?.address === "128.000-131.000",
        JSON.stringify(lc) + " " + (await getQueue()).filter(i => i.stage < 3).map(i => `${i.scene}: ${i.reason}`).join(" | "));
  await click(b, "article.qcard [data-choice=skip]");
  check("Nothing to describe here: the toast says Marked 3 s as nothing to describe.",
        await toastSays("Marked 3 s as nothing to describe."), await b.js("document.getElementById('toast').textContent"));
  // fix wave 3: Undo pressed twice reverts once; a revert the server refuses (stubbed here, so the skip stays) still
  // reloads the queue, which then says why
  const undoes = await b.js(`(() => { window.__before = 1; let n = 0;
    window.fetch = u => { if (String(u).includes('/revert')) n++;
      return Promise.resolve(new Response(JSON.stringify({detail: 'nothing to undo'}),
                                          {status: 409, headers: {'content-type': 'application/json'}})); };
    const u = document.querySelector('#toast .undo'); u.click(); u.click(); return n; })()`);
  check("a failed Undo, pressed twice, sends one revert, reloads and says why",
        undoes === 1 && await settled(`!window.__before
          && document.querySelector('#toast.show.error')?.textContent === 'nothing to undo'`), undoes);
  check("the marked leftover leaves the queue",
        !(await getQueue()).some(i => i.kind === "leftover"), JSON.stringify((await getQueue()).map(i => i.url)));
  // History's Revert on the skipped stretch (its id is the next one, d1-x003) brings the leftover back
  await b.go(`${demo.base}/history/d1-x003`);
  const reverts = await b.js("document.querySelectorAll('[data-revert]').length");
  if (reverts) await click(b, "[data-revert]");
  check("History's Revert of the skip brings the leftover back", reverts === 1 && await settled(
        "fetch('/api/queue').then(r => r.json()).then(q => q.some(i => i.url === '/leftover/d1/128.000-131.000'))"),
        `${reverts} revert buttons`);
  // marked again: no time outside a scene, and every scene confirmed
  await api("/api/leftover/d1/128.000-131.000", { action: "skip" });
  await b.go(`${demo.base}/chapter/d1`);
  const head = await b.js("document.querySelector('.phead').textContent");
  check("the chapter view reaches covered 100%", /covered 100%/.test(head) && !/leftover/.test(head), head.slice(0, 200));
  check("and, every scene confirmed, says all confirmed", /all confirmed/.test(head), head.slice(0, 200));
  // All clear: the demo's Check items cannot all be cleared through the API (pass 2's flags live in its file), so
  // the card is accepted and the other two inputs leave this check's own demo folder (rebuilt on every start)
  await api("/api/scene/d1-s002/card", { action: "accept" });
  const folder = demoFolder("fleet-review-check");
  for (const f of [["d1-s003", "pass2.json"], ["d1", "bible.draft.json"]]) rmSync(join(folder, ...f));
  await b.go(`${demo.base}/`);
  const clear = await b.js(`({empty: document.querySelector('section.empty p')?.textContent,
    primaries: document.querySelectorAll('.btn.p').length, cards: document.querySelectorAll('article.qcard').length})`);
  check("all clear shows Nothing is waiting ✓, no card and no primary",
        clear.empty === "Nothing is waiting ✓" && clear.primaries === 0 && clear.cards === 0, JSON.stringify(clear));
  check("the walk's API calls were all accepted", refused.length === 0, refused.join(" | ") || "all 200");

  check("nothing was fetched from outside the app", offsite.length === 0, offsite.join(" ") || "none");
} catch (e) {
  check("harness", false, e.stack);
} finally {
  b?.close();
  demo?.stop();
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  if (!ok && mediaLog.length) console.log("--- video requests, last 40 ---\n" + mediaLog.slice(-40).join("\n"));
  if (!ok && demo?.log) // the server's side of a failure (CI 2026-12-05: a video load ended in a network error)
    console.log("--- fleet-review demo output, last 60 lines ---\n" + demo.log().split("\n").slice(-60).join("\n"));
  await sleep(600);
  process.exit(ok ? 0 : 1);
}
