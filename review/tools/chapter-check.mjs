// The chapter page in a real browser, on `fleet-review demo` data (ADR 0051, 0093): d1's eight scenes (d1-s003's end
// is 4 frames out of the run's acceptance band), its 128-136 s leftover, and the invented script table. Every check
// looks at what a person would: the row, the block, the panel, the toast, the focus.
//   node review/tools/chapter-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// It changes the demo (marks, a skip, "Nothing to describe here") and undoes each change before it ends.
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const q = JSON.stringify;
const enc = encodeURIComponent;
const clock = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
const range = (a, b) => `${clock(a)} to ${clock(b)}`;
const ROW = key => `li.srow[data-key=${q(key)}]`;

let demo, b;
try {
  demo = await startDemo("fleet-review-chapter-check");
  b = await startEdge({ width: 1280, height: 800 });
  const errors = [], offsite = [];
  b.on(e => {
    if (e.method === "Network.requestWillBeSent" && !e.params.request.url.startsWith(demo.base)
        && !e.params.request.url.startsWith("data:")) offsite.push(e.params.request.url);
    if (e.method === "Runtime.exceptionThrown") errors.push(`${e.params.exceptionDetails.text} ${e.params.exceptionDetails.exception?.description || ""}`.slice(0, 300));
    const en = e.method === "Log.entryAdded" && e.params.entry;
    if (en && en.level === "error" && !(en.url || "").endsWith("/favicon.ico")) errors.push(`${en.text} ${en.url || ""}`);
  });
  await b.send("Network.enable");
  await b.send("Runtime.enable");
  await b.send("Log.enable");
  await b.go(demo.login);

  // ---- helpers ----
  const settled = async (expr, ms = 10000) => { // an evaluation that lands mid-navigation is retried
    for (let t = 0; t < ms; t += 100) {
      try { if (await b.js(expr)) return true; } catch { /* the page is reloading */ }
      await sleep(100);
    }
    return false;
  };
  const READY = "document.readyState === 'complete' && document.querySelectorAll('li.srow').length > 0 && !!document.getElementById('p-title')";
  // a fresh document every time (a hash change alone would not reload the page)
  const load = async (path = "/chapter/d1") => { await b.go("about:blank"); await b.go(`${demo.base}${path}`); await b.until(READY, 15000); await sleep(250); };
  const arm = () => b.js("window.__kept = 1; true");
  const reloaded = async () => settled(`window.__kept === undefined && ${READY}`, 15000);
  const toastText = () => b.js("document.getElementById('toast').textContent");
  const toastSays = (said, undo = true) => settled(`(t => t.classList.contains('show') && !t.classList.contains('error')
    && t.textContent.startsWith(${q(said)}) && (${undo} === !!t.querySelector('.undo')))(document.getElementById('toast'))`);
  const clickUndo = async () => { // after the slide-in has finished: `#toast` takes no pointer events before that
    await b.js("Promise.all(document.getElementById('toast').getAnimations().map(a => a.finished)).then(() => true)");
    await click(b, "#toast .undo");
  };
  const payload = () => b.js("fetch('/api/chapter/d1').then(r => r.json())");
  const text = sel => b.js(`document.querySelector(${q(sel)})?.textContent ?? null`);
  const typeInto = (sel, value) => b.js(`(() => { const i = document.querySelector(${q(sel)}); i.focus(); i.value = ${q(value)};
    i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  const selectedKey = () => b.js("document.querySelector('li.srow.current-row')?.dataset.key ?? null");
  const opacityOf = sel => b.js(`getComputedStyle(document.querySelector(${q(sel)})).opacity`);
  const same = (a, c) => JSON.stringify(a) === JSON.stringify(c);

  await load();
  const P = await payload();
  const scenes = P.scenes, left = P.leftovers[0];
  const addr = left.url.slice(left.url.lastIndexOf("/") + 1);
  const story = [...P.leftovers.map(l => [l.start, 0, l.url.slice(l.url.lastIndexOf("/") + 1), "leftover"]),
                 ...scenes.map(s => [s.start, 2, s.scene, "scene"])].sort((x, y) => x[0] - y[0] || x[1] - y[1]);

  // ---- 1. the shell ----
  const nextScene = scenes.find(s => s.state === "conflict") || scenes.find(s => s.state !== "done" && s.state !== "muted");
  const shell = await b.js(`({ rail: !!document.querySelector('.rail'), acceptance: !!document.getElementById('acceptance'),
    nav: [...document.querySelectorAll('header nav a')].map(a => a.textContent + '>' + a.getAttribute('href')),
    primaries: [...document.querySelectorAll('.btn.p')].map(a => a.textContent + '>' + a.getAttribute('href')),
    timing: document.getElementById('timing').open })`);
  check("no rail and no acceptance row", !shell.rail && !shell.acceptance, JSON.stringify([shell.rail, shell.acceptance]));
  check("the nav is Queue and Story bible", same(shell.nav, ["Queue>/", "Story bible>/chapter/d1/bible"]), shell.nav.join(" "));
  check("one primary, Review next, to the first problem or to-review scene",
        nextScene && same(shell.primaries, [`Review next →>/scene/${nextScene.scene}`]), shell.primaries.join(" "));
  check("Timing details starts closed", !shell.timing, String(shell.timing));

  // ---- 2. the rows ----
  const rows = await b.js(`(() => { const word = ChapterPlan.word;
    return [...document.querySelectorAll('li.srow')].map(li => ({ key: li.dataset.key, kind: li.dataset.kind,
      pill: li.querySelector('.pill')?.textContent ?? null, tick: !!li.querySelector('.mark svg.ok-mark'),
      sr: li.querySelector('.mark .sr-only')?.textContent ?? null, listen: li.querySelector('a.listen')?.getAttribute('href') ?? null })); })()`);
  check("one row per scene and leftover, in story order", same(rows.map(r => r.key), story.map(s => s[2])), rows.map(r => r.key).join(" "));
  const bad = [];
  for (const r of rows) {
    if (r.kind !== "scene") { if (r.pill !== "to review") bad.push(`${r.key} pill ${r.pill}`); continue; }
    const s = scenes.find(x => x.scene === r.key);
    const want = await b.js(`ChapterPlan.word(${q(s.state)})?.[1] ?? null`);
    if (s.state === "done") { if (!(r.tick && r.sr === "confirmed" && r.pill === null)) bad.push(`${r.key} done row ${JSON.stringify(r)}`); }
    else if (r.pill !== want) bad.push(`${r.key} pill ${r.pill} want ${want}`);
    if (r.listen !== `/scene/${r.key}/listen`) bad.push(`${r.key} listen ${r.listen}`);
  }
  check("done rows have the tick and no pill, others the planned word, each scene a Listen link", bad.length === 0, bad.join(" | ") || "ok");
  const sel0 = await selectedKey(), other = scenes.find(s => s.scene !== sel0)?.scene;
  const shown = await opacityOf(`${ROW(sel0)} a.listen`), hidden = await opacityOf(`${ROW(other)} a.listen`);
  // with no hover (touch, or a headless browser with no pointer, as on CI) every row shows Listen
  const noHover = await b.js("matchMedia('(hover: none)').matches");
  check("Listen shows on the selected row and not on an unselected, unhovered one (always, with no hover)",
        shown === "1" && hidden === (noHover ? "1" : "0"), `${shown} / ${hidden} (hover: none ${noHover})`);

  // every row's pill sits in the same column, the leftover's and a scene's alike
  const pillX = await b.js(`[...new Set([...document.querySelectorAll('li.srow')].filter(li => li.querySelector('.pill'))
    .map(li => Math.round(li.querySelector('.pill').getBoundingClientRect().right)))]`);
  check("the pills of all rows end at the same x", pillX.length === 1, JSON.stringify(pillX));

  // ---- 3. the strip ----
  // one block per scene, leftover and skipped stretch, in story order (the items ChapterPlan makes from the payload)
  const wantBlocks = await b.js(`ChapterPlan.items(${JSON.stringify(P)}).map(i => i.kind + ':' + i.key)`);
  const gotBlocks = await b.js(`[...document.querySelectorAll('#strip .sb')].sort((a, c) => parseFloat(a.style.left) - parseFloat(c.style.left))
    .map(x => x.dataset.kind + ':' + x.dataset.key)`);
  check("one strip block per item, in story order", wantBlocks.length > 0 && same(gotBlocks, wantBlocks), `${gotBlocks.length} of ${wantBlocks.length}`);
  const badLabels = [];
  for (const s of scenes) {
    const lab = await b.js(`document.querySelector('#strip .sb[data-kind=scene][data-key=${s.scene}]')?.getAttribute('aria-label') ?? null`);
    const word = s.state === "done" ? "confirmed" : await b.js(`ChapterPlan.word(${q(s.state)})?.[1] ?? null`);
    const want = word ? `${range(s.start, s.end)}, ${word}` : range(s.start, s.end);
    if (lab !== want) badLabels.push(`${s.scene}: ${lab} want ${want}`);
  }
  check("every scene block names its range and state word", badLabels.length === 0, badLabels.join(" | ") || "ok");
  const lb = await b.js(`(() => { const x = document.querySelector('#strip .sb.leftover'); return x && { label: x.getAttribute('aria-label'),
    image: getComputedStyle(x).backgroundImage }; })()`);
  check("the leftover block is hatched and labelled leftover <range>, to review",
        lb && lb.image !== "none" && lb.label === `leftover ${range(left.start, left.end)}, to review`, JSON.stringify(lb));
  const strip = await b.js(`(() => { const probe = c => { const p = document.createElement('span'); p.style.background = c; p.style.color = c;
      document.body.append(p); const s = getComputedStyle(p), out = [s.backgroundColor, s.color]; p.remove(); return out; };
    const done = probe('var(--done)')[0], red = probe('var(--conflict)')[1];
    const blocks = [...document.querySelectorAll('#strip .sb')];
    return { done: blocks.filter(x => x.classList.contains('done')).map(x => getComputedStyle(x).backgroundColor === done),
      conflict: blocks.filter(x => x.classList.contains('conflict')).map(x => getComputedStyle(x).borderTopColor === red),
      ticks: [...new Set([...document.querySelectorAll('#cticks i')].map(i => i.title))].sort() }; })()`);
  check("done blocks are filled with --done", strip.done.length === scenes.filter(s => s.state === "done").length && strip.done.length > 0 && strip.done.every(Boolean), JSON.stringify(strip.done));
  check("conflict blocks have the --conflict border", strip.conflict.length === scenes.filter(s => s.state === "conflict").length && strip.conflict.every(Boolean), JSON.stringify(strip.conflict));
  check("tick titles are only cut and game event", same(strip.ticks, ["cut", "game event"]), strip.ticks.join(" | "));
  const pick = scenes.find(s => s.scene !== sel0 && s.state !== "done") || scenes[1];
  await click(b, `#strip .sb[data-key=${q(pick.scene)}]`);
  check("a click on a block selects it and sets the hash",
        await b.js(`document.querySelector('#strip .sb[data-key=${pick.scene}]').getAttribute('aria-current')`) === "true"
        && await b.js("location.hash") === `#s=${pick.scene}` && await selectedKey() === pick.scene,
        `${await b.js("location.hash")} ${await selectedKey()}`);
  await b.js("document.activeElement.blur(); window.scrollTo(0, 0); true");
  let reached = "";
  for (let i = 0; i < 25 && !reached; i++) { await press(b, "Tab"); reached = await b.js("document.activeElement.classList.contains('sb') ? document.activeElement.dataset.key : ''"); }
  check("Tab reaches a strip block", reached !== "", reached || "never");

  // ---- 4. the scene panel ----
  const acc = P.acceptance.find(a => a.start_out || a.end_out);
  const accScene = acc.scene;
  await click(b, `${ROW(accScene)} .row-open`);
  const panelOf = scene => { const s = scenes.find(x => x.scene === scene); return range(s.start, s.end); };
  check("clicking a row's text selects it and the heading reads its range",
        await selectedKey() === accScene && (await text("#p-title")).startsWith(panelOf(accScene)), await text("#p-title"));
  const notes = await b.js("[...document.querySelectorAll('#panel .note.conflict')].map(n => n.textContent)");
  check("d1-s003's panel says where the run moved its end",
        accScene === "d1-s003" && notes.includes("The run moved the end 0.07 s from your border."), JSON.stringify(notes));
  const hrefs = await b.js("[document.getElementById('p-open').getAttribute('href'), document.getElementById('p-listen').getAttribute('href')]");
  check("Open scene and Listen link to the scene and its room", same(hrefs, [`/scene/${accScene}`, `/scene/${accScene}/listen`]), hrefs.join(" "));
  const nLines = P.lines.filter(l => l.scene === accScene).length;
  const shownLines = await b.js("document.querySelectorAll('#panel .plines button').length");
  check("Lines N counts the scene's lines", (await text("#pl-title")) === `Lines ${nLines}` && shownLines === nLines, `${await text("#pl-title")} ${shownLines}`);
  // ADR 0093 (maintainer, 2026-12-07): each row reads its line's script text, here the demo's invented table
  const rowTexts = await b.js("[...document.querySelectorAll('#panel .plines .s')].map(s => s.textContent)");
  const wantTexts = P.lines.filter(l => l.scene === accScene).sort((x, y) => x.t - y.t || x.order - y.order).map(l => l.text);
  const rowTitles = await b.js("[...document.querySelectorAll('#panel .plines .s')].map(s => s.title)");
  check("the scene's line rows read their script text, the full line on hover",
        same(rowTexts, wantTexts) && same(wantTexts, ["The bridge will not hold two carts.", "Ask the ferryman for his price."]) && same(rowTitles, wantTexts),
        JSON.stringify([rowTexts, rowTitles]));

  // ---- 5. Mark choices ----
  const markScene = P.lines.find(l => l.order === 3).scene;
  const mine = P.lines.filter(l => l.scene === markScene).sort((x, y) => x.order - y.order);
  const k1 = `${mine[0].event}:${mine[0].order}`, k2 = `${mine[1].event}:${mine[1].order}`;
  const markOf = async () => (await payload()).choices[markScene];
  const mr = panelOf(markScene);
  await click(b, `${ROW(markScene)} .row-open`);
  check("the scene starts unmarked", same(await markOf(), { keys: [], none: false }), JSON.stringify(await markOf()));
  await click(b, "#p-mark");
  check("Mark choices opens the form", await b.js("!document.getElementById('p-marks').hidden") && await text("#p-mark") === "Mark choices", "");
  await click(b, "#p-none");
  check("No choices saves none and says so, with Undo", await toastSays(`No choices in ${mr}.`) && (await markOf()).none === true, await toastText());
  const dis = await b.js(`({ keys: document.getElementById('p-keys').disabled, save: document.getElementById('p-save').disabled,
    why: document.getElementById('p-why').textContent, hidden: document.getElementById('p-why').hidden,
    link: [document.getElementById('p-keys'), document.getElementById('p-save')].map(x => x.getAttribute('aria-describedby')) })`);
  check("the field and Save are disabled and say No choices is ticked",
        dis.keys && dis.save && dis.why === "No choices is ticked" && !dis.hidden && dis.link.every(x => x === "p-why"), JSON.stringify(dis));
  await clickUndo();
  check("Undo puts the mark back to unmarked and says Undone.",
        await toastSays("Undone.", false) && same(await markOf(), { keys: [], none: false }), `${await toastText()} ${JSON.stringify(await markOf())}`);
  check("the form stays open and enabled", await b.js("!document.getElementById('p-marks').hidden && !document.getElementById('p-keys').disabled"), "");
  await typeInto("#p-keys", `${k1}, ${k2}`);
  await click(b, "#p-save");
  check("Save saves the lines and the fact says 2 choice lines",
        await toastSays(`Saved 2 choice lines in ${mr}.`) && await settled("document.getElementById('p-choices')?.textContent === '2 choice lines'"),
        `${await toastText()} | ${await text("#p-choices")}`);
  await press(b, "u");
  check("u undoes the save", await toastSays("Undone.", false) && same(await markOf(), { keys: [], none: false }), JSON.stringify(await markOf()));
  // two saves, one Undo: it restores the first save's mark, not the unmarked one
  await typeInto("#p-keys", k1);
  await click(b, "#p-save");
  await toastSays("Saved 1 choice line in");
  await typeInto("#p-keys", `${k1}, ${k2}`);
  await click(b, "#p-save");
  await toastSays("Saved 2 choice lines in");
  await clickUndo();
  check("Undo of the second save restores the first save's mark",
        await toastSays("Undone.", false) && same(await markOf(), { keys: [k1], none: false }), JSON.stringify(await markOf()));
  await typeInto("#p-keys", "");
  await click(b, "#p-save");
  check("clearing the field clears the mark", await toastSays(`Choices cleared in ${mr}.`) && same(await markOf(), { keys: [], none: false }),
        `${await toastText()} ${JSON.stringify(await markOf())}`);
  // an Undo pressed while another save is in flight says so (it was dropped silently before)
  await typeInto("#p-keys", k1);
  await click(b, "#p-save");
  await toastSays("Saved 1 choice line in");
  await b.js(`(() => { window.__fetch = window.fetch; window.fetch = (u, o) => (/\\/choices$/.test(String(u)) && o && o.method === "POST"
    ? new Promise(r => setTimeout(r, 2500)).then(() => window.__fetch(u, o)) : window.__fetch(u, o)); return true; })()`);
  await typeInto("#p-keys", `${k1}, ${k2}`);
  await click(b, "#p-save");
  await clickUndo();
  check("an Undo during a save in flight says to wait",
        await settled(`(t => t.classList.contains('show') && t.classList.contains('error') && t.textContent === 'Wait for the save to finish.')(document.getElementById('toast'))`),
        await toastText());
  await settled(`!document.querySelector('#p-marks[aria-busy]')`, 15000);
  await b.js("window.fetch = window.__fetch; true");
  check("the save that was in flight still lands", same(await markOf(), { keys: [k1, k2].sort(), none: false }), JSON.stringify(await markOf()));
  await typeInto("#p-keys", "");
  await click(b, "#p-save");
  check("clearing the field clears the mark again", await toastSays(`Choices cleared in ${mr}.`) && same(await markOf(), { keys: [], none: false }),
        `${await toastText()} ${JSON.stringify(await markOf())}`);

  // ---- 6. Timing details ----
  await click(b, "#timing summary");
  check("Timing details draws one dot per line, 13 good and 4 weak",
        await settled(`document.querySelectorAll('#alignment circle.dot').length === ${P.lines.length}`)
        && await b.js("document.querySelectorAll('#alignment circle.dot.good').length") === 13
        && await b.js("document.querySelectorAll('#alignment circle.dot.weak').length") === 4,
        await b.js("document.querySelectorAll('#alignment circle.dot').length"));
  await click(b, "#alignment circle.dot[data-order='3']");
  check("a dot opens its line: Line 3, the script, the heard text",
        await settled(`document.getElementById('p-title').textContent === 'Line 3' && document.getElementById('p-script').textContent === 'Morning came late to the square.'
          && document.getElementById('p-heard').textContent === 'morning came late to the square'`),
        `${await text("#p-title")} | ${await text("#p-script")} | ${await text("#p-heard")} | on top of the dot: ${await b.js(`(() => { const r = document.querySelector("#alignment circle.dot[data-order='3']").getBoundingClientRect();
          const t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return t?.tagName + "#" + t?.id + "." + t?.className; })()`)}`);
  check("the line's frame loads", await b.until("document.getElementById('p-frame').complete && document.getElementById('p-frame').naturalWidth > 0", 60000), "");
  const at = await b.js("document.getElementById('p-at').getAttribute('href')");
  check("Open at links to that moment", at === "/scene/d1-s002?at=14.000", at);
  await click(b, "#p-choice");
  check("the line checkbox saves a choice, with Undo", await toastSays("Line 3 marked as a choice.") && (await markOf()).keys.length === 1, await toastText());
  check("the toast's Undo is the topmost thing under the pointer",
        await b.js(`(() => { const u = document.querySelector("#toast .undo"), r = u.getBoundingClientRect();
          return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === u; })()`), "");
  await clickUndo();
  check("Undo unmarks it", await toastSays("Undone.", false) && same(await markOf(), { keys: [], none: false }), `${await toastText()} ${JSON.stringify(await markOf())} ${await b.js("location.href")}`);
  // the keyboard: focus the plot (it starts at the open line), three steps right, Enter
  const byTime = P.lines.slice().sort((x, y) => x.t - y.t || x.order - y.order);
  const i3 = byTime.findIndex(l => l.order === 3), want = byTime[i3 + 3];
  await b.js("document.getElementById('alignment').focus()");
  for (let i = 0; i < 3; i++) await press(b, "ArrowRight");
  await press(b, "Enter");
  check("the arrow keys and Enter on the plot open a line",
        await settled(`location.hash === '#l=' + encodeURIComponent(${q(`${want.event}:${want.order}`)}) && document.getElementById('p-order').textContent === '${want.order}'`),
        `${await b.js("location.hash")} ${await text("#p-order")}`);
  await click(b, "#p-back");
  check("Back returns to the scene", await b.js("location.hash") === `#s=${want.scene}` && (await text("#p-title")).startsWith(panelOf(want.scene)), await b.js("location.hash"));
  await press(b, "Escape");
  check("Esc in the panel focuses the selected row",
        await b.js(`document.activeElement === document.querySelector(${q(`${ROW(want.scene)} .row-open`)})`), await b.js("document.activeElement.className"));

  // ---- 7. the hash ----
  const l3 = P.lines.find(l => l.order === 3);
  await load(`/chapter/d1#l=${enc(`${l3.event}:3`)}`);
  check("a #l= hash opens that line", await text("#p-title") === "Line 3", await text("#p-title"));
  await load("/chapter/d1#s=d1-s005");
  check("a #s= hash selects that scene", await selectedKey() === "d1-s005" && (await text("#p-title")).startsWith(panelOf("d1-s005")), `${await selectedKey()} ${await text("#p-title")}`);

  // ---- 8. the leftover ----
  await load();
  await click(b, `${ROW(addr)} .row-open`);
  const lo = await b.js(`(() => { const p = document.getElementById('panel'); return { decisions: p.querySelectorAll('.decision').length,
    src: p.querySelector('.decision video')?.getAttribute('src'), choices: [...p.querySelectorAll('[data-choice]')].map(x => x.dataset.choice),
    skip: p.querySelector('[data-skip]')?.textContent, open: [...p.querySelectorAll('a')].find(a => a.textContent === 'Open leftover')?.getAttribute('href'),
    primaries: p.querySelectorAll('.btn.p').length, focus: document.activeElement?.tagName === 'VIDEO' && p.contains(document.activeElement),
    title: document.getElementById('p-title').textContent }; })()`);
  const wantChoices = [left.before ? "before" : null, left.after ? "after" : null, "scene", "skip"].filter(Boolean);
  check("a leftover's panel is the queue's decision: one video of the leftover, its choices, Skip for now, Open leftover, no primary",
        lo.decisions === 1 && lo.src === `/media/leftover/d1/${addr}/preview` && same(lo.choices, wantChoices) && lo.skip === "Skip for now"
        && lo.open === left.url && lo.primaries === 0 && lo.title.startsWith(`Leftover ${range(left.start, left.end)}`), JSON.stringify(lo));
  check("the video has the focus", lo.focus, String(lo.focus));
  await click(b, "#panel [data-skip]");
  check("Skip for now says Skipped … for now. with Undo", await toastSays(`Skipped ${range(left.start, left.end)} for now.`), await toastText());
  await clickUndo();
  check("Undo of the skip says Undone.", await toastSays("Undone.", false), await toastText());
  await arm();
  await click(b, "#panel [data-choice=skip]");
  check("Nothing to describe here reloads the chapter with its toast and Undo",
        await reloaded() && await b.js("location.pathname") === "/chapter/d1"
        && await toastSays(`Marked ${Math.round(left.end - left.start)} s as nothing to describe.`), `${await b.js("location.pathname")} ${await toastText()}`);
  const P2 = await payload();
  const skipped = P2.skipped.find(s => s.start <= left.start && s.end >= left.end);
  check("a skipped block covers the range", !!skipped && await b.js(`!!document.querySelector('#strip .sb.skipped[data-key=${q(skipped?.id ?? "")}]')`), JSON.stringify(skipped));
  check("the selection is that skipped stretch, with a History link",
        !!skipped && await text("#panel .sub-id") === "Skipped" && await b.js("document.getElementById('p-history')?.getAttribute('href')") === `/history/${skipped.id}`
        && await b.js(`document.querySelector('#strip .sb.skipped').getAttribute('aria-current')`) === "true",
        `${await text("#panel .sub-id")} ${await b.js("document.getElementById('p-history')?.getAttribute('href')")}`);
  check("the leftover row is gone", await b.js(`!document.querySelector(${q(ROW(addr))})`), "");
  check("after a choice's reload the focus is on the panel heading", await b.js("document.activeElement?.id === 'p-title'"), await b.js("document.activeElement?.id || document.activeElement?.tagName"));
  // 5. a short skipped stretch keeps a clickable width
  const sw = await b.js(`document.querySelector('#strip .sb.skipped').getBoundingClientRect().width`);
  check("a skipped block is at least 3 px wide", sw >= 3, String(sw));
  // read the expected hash before Undo: Undo reloads the page, and on a slow runner ChapterPlan is not defined yet
  const backHash = await b.js(`ChapterPlan.formatHash({ kind: "x", value: ${q(addr)} })`);
  await arm();
  await clickUndo();
  check("Undo brings the leftover row back", await reloaded() && await b.js(`!!document.querySelector(${q(ROW(addr))})`) && (await payload()).leftovers.length === P.leftovers.length, "");
  check("Undo keeps the place: the hash is the leftover's and the panel is its panel",
        await b.js("location.hash") === backHash && (await text("#p-title")).startsWith(`Leftover ${range(left.start, left.end)}`)
        && await selectedKey() === addr, `${await b.js("location.hash")} ${await text("#p-title")}`);
  check("after Undo's reload the focus is on the panel heading", await b.js("document.activeElement?.id === 'p-title'"), await b.js("document.activeElement?.id || document.activeElement?.tagName"));

  // 6. a breakpoint change moves the panel and keeps the focus in it
  await b.js("document.getElementById('p-title').focus(); true");
  await b.send("Emulation.setDeviceMetricsOverride", { width: 800, height: 800, deviceScaleFactor: 1, mobile: false });
  check("the panel moves under its row at a narrow width, focus kept",
        await settled("document.getElementById('panel').parentElement.classList.contains('panel-host') && document.activeElement?.id === 'p-title'"),
        await b.js("document.getElementById('panel').parentElement.className + ' ' + (document.activeElement?.id || document.activeElement?.tagName)"));
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false });
  check("and back to its column, focus kept",
        await settled("document.getElementById('panel').parentElement.id === 'panel-col' && document.activeElement?.id === 'p-title'"),
        await b.js("document.getElementById('panel').parentElement.id + ' ' + (document.activeElement?.id || document.activeElement?.tagName)"));

  // ---- 9. drag to zoom and Whole chapter ----
  await load();
  await click(b, "#timing summary");
  await b.until(`document.querySelectorAll('#alignment circle.dot').length === ${P.lines.length}`, 10000);
  const g = await b.js(`(() => { const s = document.getElementById('strip');
    s.scrollIntoView({block: 'center', behavior: 'instant'}); const r = s.getBoundingClientRect();
    return {x0: r.x + r.width * 0.25, x1: r.x + r.width * 0.5, y: r.y + r.height / 2}; })()`);
  const dragAcross = async (x0, x1, y) => {
    await b.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: x0, y });
    await b.send("Input.dispatchMouseEvent", { type: "mousePressed", x: x0, y, button: "left", clickCount: 1 });
    for (let i = 1; i <= 10; i++)
      await b.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: x0 + (x1 - x0) * i / 10, y, button: "left" });
    await b.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: x1, y, button: "left", clickCount: 1 });
    await sleep(300);
  };
  const hash0 = await b.js("location.hash");
  await dragAcross(g.x0, g.x1, g.y);
  const z = await b.js(`({range: document.getElementById('axis-range').textContent, whole: document.getElementById('whole').disabled,
    whyHidden: document.getElementById('whole-why').hidden, dots: document.querySelectorAll('#alignment circle.dot').length, hash: location.hash})`);
  check("a drag across the strip zooms, enables Whole chapter and hides its reason, and selects nothing",
        z.range !== "" && !z.whole && z.whyHidden && z.dots < P.lines.length && z.hash === hash0, JSON.stringify(z));
  await dragAcross(g.x0, g.x1, g.y); // zoomed again: about 11 s across, so 12 px is under 0.5 s
  const r2 = await text("#axis-range");
  const blk = await b.js(`(() => { const r = [...document.querySelectorAll('#strip .sb')].map(e => e.getBoundingClientRect())
    .reduce((a, c) => c.width > a.width ? c : a); return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
  await dragAcross(blk.x, blk.x + 12, blk.y);
  await sleep(500);
  check("a short drag on one block neither zooms nor selects it", await text("#axis-range") === r2 && await b.js("location.hash") === hash0,
        `${await text("#axis-range")} ${await b.js("location.hash")}`);
  await click(b, "#whole");
  const back = await b.js(`({range: document.getElementById('axis-range').textContent, why: document.getElementById('whole-why').hidden ? '' : document.getElementById('whole-why').textContent,
    dots: document.querySelectorAll('#alignment circle.dot').length, off: document.getElementById('whole').disabled})`);
  check("Whole chapter restores the axis and says Not zoomed", back.range === "" && back.why === "Not zoomed" && back.off && back.dots === P.lines.length, JSON.stringify(back));

  // ---- 10. narrow ----
  await b.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 900, deviceScaleFactor: 1, mobile: false });
  await load();
  const host = () => b.js(`(() => { const h = document.querySelector('li.panel-host'); return { hosts: document.querySelectorAll('li.panel-host').length,
    inside: !!h?.querySelector(':scope > #panel'), after: h?.previousElementSibling?.dataset.key ?? null,
    current: document.querySelector('li.srow.current-row')?.dataset.key ?? null, scrollW: document.documentElement.scrollWidth }; })()`);
  const h1 = await host();
  check("at 390 px nothing scrolls sideways", h1.scrollW <= 390, String(h1.scrollW));
  check("at 390 px the panel sits in a host right after the selected row", h1.hosts === 1 && h1.inside && h1.after === h1.current && !!h1.current, JSON.stringify(h1));
  const next = rows.find(r => r.key !== h1.current && r.kind === "scene").key;
  await click(b, `${ROW(next)} .row-open`);
  const h2 = await host();
  check("selecting another row moves the panel under it", h2.hosts === 1 && h2.inside && h2.after === next && h2.current === next, JSON.stringify(h2));
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false });
  await sleep(300);
  check("back at 1280 px the panel is in its column",
        await b.js("document.getElementById('panel').parentElement.id === 'panel-col' && !document.querySelector('li.panel-host')"), "");

  // ---- 12 (before the failing request, whose failure the browser logs). Nothing from outside the app ----
  check("no script errors on the page", errors.length === 0, errors.join(" | ") || "none");
  check("nothing is fetched from outside the app", offsite.length === 0, offsite.join(" ") || "none");

  // ---- 11. a failed request ----
  await b.send("Fetch.enable", { patterns: [{ urlPattern: "*/api/chapter/d1" }] });
  b.on(e => { if (e.method === "Fetch.requestPaused") b.send("Fetch.failRequest", { requestId: e.params.requestId, errorReason: "Failed" }); });
  await b.go("about:blank");
  await b.go(`${demo.base}/chapter/d1`);
  check("a chapter that cannot load says so in an alert",
        await b.until(`(t => t.classList.contains('error') && t.textContent.startsWith('could not load the chapter') && t.getAttribute('role') === 'alert')(document.getElementById('toast'))`, 5000),
        await toastText());
  await b.send("Fetch.disable");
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
