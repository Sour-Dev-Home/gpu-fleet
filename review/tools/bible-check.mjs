// The story-bible page in a real browser (ADR 0092: one character at a time), on `fleet-review demo` data: its
// invented speaker-first d1 bible of five characters (Ilse, Bram, Cass waiting for a click, the boatman, and the
// lamplighter with 9 frames, so "Show 1 more").
//   node review/tools/bible-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// Layout and contrast at 1440 and 900, light and dark; the whole walk at 1440 light: navigation, the list, Keep with
// its circle (and nothing else moving), Drop, Show more, Keep the rest with Undo, Splits off and Split, the place
// click, unsaved text across navigation, quick Keep/Drop against the server's answer, and Confirm.
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const q = JSON.stringify;
const card = id => `article.entity[data-id="${id}"]`;
const tileSel = (id, key) => `${card(id)} figure.tile[data-key="${key}"]`;
const OPEN = "article.entity:not([hidden])";
const images = "[...document.images].every(i => (i.loading === 'lazy' && i.getBoundingClientRect().top >= innerHeight) || !i.currentSrc || (i.complete && i.naturalWidth > 0))";
const READY = `document.querySelectorAll('${OPEN} figure.tile').length >= 1 && ${images}`;

// Injected into every document: contrast (WCAG) of an element's text over what is painted behind it, the opacity it
// is drawn with, and the open card's element boxes.
const HELPERS = `(() => {
  const cx = new OffscreenCanvas(1, 1).getContext("2d");
  const rgba = s => { cx.fillStyle = "#000"; cx.fillStyle = s; const v = cx.fillStyle;
    if (v[0] === "#") return [1, 3, 5].map(i => parseInt(v.slice(i, i + 2), 16)).concat(1);
    const m = v.match(/[\\d.]+/g).map(Number); return [m[0], m[1], m[2], m[3] ?? 1]; };
  const over = (a, b) => [0, 1, 2].map(i => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const lum = c => { const f = v => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const behind = el => { const layers = [];
    for (let e = el; e; e = e.parentElement) { const c = rgba(getComputedStyle(e).backgroundColor);
      if (c[3] > 0) { layers.push(c); if (c[3] >= 1) break; } }
    return layers.reverse().reduce((b, c) => over(c, b), [255, 255, 255, 1]); };
  const opacity = el => { let a = 1; for (let e = el; e; e = e.parentElement) a *= parseFloat(getComputedStyle(e).opacity); return a; };
  const ratio = el => { const bg = behind(el), fg = over(rgba(getComputedStyle(el).color), bg);
    const [x, y] = [lum(fg), lum(bg)].sort((p, r) => r - p); return Math.round(100 * (x + 0.05) / (y + 0.05)) / 100; };
  const boxes = () => [...document.querySelector("${OPEN}").querySelectorAll("*")].map(e => {
    const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height, e.tagName.toLowerCase() + "." + (e.getAttribute("class") || "")]; });
  window.__bc = { ratio, opacity, boxes };
})();`;

let demo, b;
try {
  demo = await startDemo("fleet-review-bible-check");
  b = await startEdge({ width: 1440, height: 900 });
  const errors = [];
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") errors.push(e.params.exceptionDetails.text);
    // the browser's own favicon.ico request 404s on every page of the app; any other failed load is an error
    const en = e.method === "Log.entryAdded" && e.params.entry;
    if (en && en.level === "error" && !(en.url || "").endsWith("/favicon.ico")) errors.push(`${en.text} ${en.url || ""}`);
  });
  await b.send("Runtime.enable");
  await b.send("Log.enable");
  await b.send("Page.addScriptToEvaluateOnNewDocument", { source: HELPERS });
  await b.go(demo.login);
  const PAGE = `${demo.base}/chapter/d1/bible`;
  const media = (dark, reduce) => b.send("Emulation.setEmulatedMedia", { features: [
    { name: "prefers-color-scheme", value: dark ? "dark" : "light" },
    { name: "prefers-reduced-motion", value: reduce ? "reduce" : "no-preference" }] });
  const load = async (hash = "") => {
    await b.go(`${PAGE}${hash}`);
    if (!await b.until(READY, 30000)) throw new Error(`the bible page did not draw its tiles (${hash || "no hash"})`);
  };
  const title = () => b.js(`document.querySelector('${OPEN} h2').textContent`);
  const openId = () => b.js(`document.querySelector('${OPEN}').dataset.id`);
  const settled = id => b.until(`!document.querySelector('${card(id)} button.rest')?.disabled
    && [...document.querySelectorAll('${card(id)} figure.tile')].every(f => !f.dataset.m || f.querySelector('[data-saved]'))`, 8000);
  const toastText = () => b.js("document.getElementById('toast')?.textContent.trim() || ''");

  // ---- layout and contrast, at 1440 and 900, light and dark, on the first character (Ilse) ----
  for (const width of [1440, 900]) {
    await b.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    for (const dark of [false, true]) {
      const at = `${width} ${dark ? "dark" : "light"}`;
      await media(dark, true);
      await load();
      // Splits off shown on the picked tile, so its pill is measured too (page-only state, never posted)
      await click(b, `${tileSel("char-01", "d1-s001:1")} button.tsplit-toggle`);
      const lay = await b.js(`(() => {
        const c = document.querySelector('${OPEN}'), tiles = [...c.querySelectorAll('figure.tile')].map(f => f.getBoundingClientRect());
        const segs = [...c.querySelectorAll('figure.tile .seg button')].map(x => x.getBoundingClientRect().height);
        const texts = ['h2 .cpos', '.cmeta', '.state .pill', 'figure.tile figcaption a', '.tsug', '.seg button',
                       '.tsplit-toggle', 'figure.tile[data-split] .tsplit', '.chead-2 .why']
          .flatMap(s => [...c.querySelectorAll(s)].filter(e => e.getClientRects().length && !e.closest('[hidden]'))
          .map(e => [s, __bc.ratio(e)]));
        // Keep | Drop whole: not cut by the segment's own edge, and inside its tile; the suggestion within its cell
        const cut = [...c.querySelectorAll('figure.tile')].filter(f => { const s = f.querySelector('.seg'), t = f.querySelector('.tsug');
          return s.scrollWidth > s.clientWidth + 0.5 || s.getBoundingClientRect().right > f.getBoundingClientRect().right + 0.5
            || (t && t.scrollWidth > t.clientWidth + 0.5); })
          .map(f => f.dataset.key);
        return { n: tiles.length, w: new Set(tiles.map(r => Math.round(r.width))).size, h: new Set(tiles.map(r => Math.round(r.height))).size,
                 segs, cut, row2: c.querySelector('.chead-2').getBoundingClientRect().height,
                 over: document.documentElement.scrollWidth - innerWidth, texts }; })()`);
      check(`${at}: the tiles share one width and one height`, lay.n === 2 && lay.w === 1 && lay.h === 1, q(lay.n));
      check(`${at}: Keep and Drop are 40px high`, lay.segs.length === 4 && lay.segs.every(h => Math.abs(h - 40) < 0.6), q(lay.segs));
      check(`${at}: Keep | Drop are whole, inside the tile`, !lay.cut.length, q(lay.cut));
      check(`${at}: header row 2 is one fixed 40px row`, Math.abs(lay.row2 - 40) < 1, q(lay.row2));
      check(`${at}: nothing scrolls sideways`, lay.over <= 0, q(lay.over));
      const low = lay.texts.filter(([, r]) => r < 4.5);
      check(`${at}: every text in the card is 4.5:1 or more (stage included)`, lay.texts.length >= 9 && !low.length,
            low.length ? q(low) : `${lay.texts.length} texts, lowest ${Math.min(...lay.texts.map(t => t[1]))}`);
    }
  }
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await media(false, false);

  // ---- 1. the page opens on the first character to mark ----
  await load();
  const ilse = await b.js(`document.querySelector('${card("char-01")} .cname').textContent`);
  check("1. it opens on the first character to mark, its id in the URL and \"<name> · N of 5\" as the title",
        await openId() === "char-01" && await b.js("location.hash") === "#c=char-01" && await title() === `${ilse} · 1 of 5`,
        `${await title()} ${await b.js("location.hash")}`);

  // ---- 2. Previous / Next and the arrow keys ----
  const prev = await b.js(`(() => { const p = document.querySelector('${OPEN} button.prev'), w = document.getElementById(p.getAttribute('aria-describedby'));
    return { off: p.disabled, why: w && !w.hidden && w.getClientRects().length ? w.textContent : null }; })()`);
  check("2. Previous on character 1 is disabled, its reason shown and linked", prev.off && prev.why === "This is the first character", q(prev));
  await click(b, `${OPEN} button.next`);
  const n2 = await openId();
  await press(b, "ArrowRight");
  const n3 = await openId();
  await press(b, "ArrowLeft");
  const n2b = await openId();
  await click(b, `${OPEN} button.prev`);
  check("2. Next →, → , ← and ← Previous move one character at a time", n2 === "char-02" && n3 === "char-03"
        && n2b === "char-02" && await openId() === "char-01" && /^\S.* · 1 of 5$/.test(await title()), `${n2} ${n3} ${n2b} ${await openId()}`);

  // ---- 3. the list ----
  await b.js("document.activeElement?.blur(), true");
  await press(b, "/");
  const list0 = await b.js(`({ open: !document.getElementById('clist').hidden, focus: document.activeElement?.id,
    done: document.querySelector('#clist details.clist-done').open })`);
  check("3. / opens the list with the search focused and Done folded", list0.open && list0.focus === "clist-q" && !list0.done, q(list0));
  await b.send("Input.insertText", { text: "lamp" });
  const rows = await b.js(`[...document.querySelectorAll('#clist .clist-todo li')].filter(l => !l.hidden).map(l => l.textContent)`);
  check("3. typing \"lamp\" leaves one To mark row", rows.length === 1 && /^the lamplighter/.test(rows[0])
        && !await b.js("document.querySelector('#clist details.clist-done').open"), q(rows));
  await click(b, "#clist .clist-todo li:not([hidden]) button");
  check("3. a row click opens that character and closes the list", await openId() === "char-05"
        && await b.js("document.getElementById('clist').hidden"), await title());
  await press(b, "/");
  await press(b, "Escape");
  check("3. Escape closes the list and returns focus to All characters", await b.js(`document.getElementById('clist').hidden
    && document.activeElement === document.querySelector('${OPEN} button.all')`), await b.js("document.activeElement?.className"));

  // ---- 12. Keep and Drop clicked quickly on one tile end with the tile showing the server's answer ----
  await b.js("location.hash = '#c=char-01'; true");
  await b.until(`document.querySelector('${OPEN}').dataset.id === 'char-01'`);
  const T1 = tileSel("char-01", "d1-s001:1");
  await b.js(`(() => { const f = document.querySelector(${q(T1)});
    f.querySelector('[data-answer=keep]').click(); f.querySelector('[data-answer=drop]').click(); return true; })()`);
  await settled("char-01");
  const race = await b.js(`(async () => {
    const doc = new DOMParser().parseFromString(await (await fetch(location.pathname)).text(), "text/html");
    const e = JSON.parse(doc.querySelector('div.bible').dataset.entities).find(x => x.id === 'char-01');
    const f = document.querySelector(${q(T1)});
    return { server: e.marks['d1-s001:1'], tile: f.dataset.m, pressed: f.querySelector('[aria-pressed=true]')?.dataset.answer }; })()`);
  check("12. Keep then Drop at once: the tile shows the server's answer (drop)", race.server === "drop" && race.tile === "drop"
        && race.pressed === "drop", q(race));

  // ---- 5. Drop fades the image only ----
  const drop = await b.js(`(() => { const f = document.querySelector(${q(T1)});
    const seg = [...f.querySelectorAll('.seg button')], tog = f.querySelector('.tsplit-toggle');
    return { img: __bc.opacity(f.querySelector('.tframe img')), seg: seg.map(x => [__bc.opacity(x), __bc.ratio(x)]),
             tog: [__bc.opacity(tog), __bc.ratio(tog)], cap: [__bc.opacity(f.querySelector('figcaption a')), __bc.ratio(f.querySelector('figcaption a'))] }; })()`);
  check("5. Drop fades the image only; Keep | Drop, Splits off and the caption keep full contrast", drop.img < 0.6
        && [...drop.seg, drop.tog, drop.cap].every(([o, r]) => o === 1 && r >= 4.5), q(drop));

  // ---- 4. Keep on an unpicked candidate: the circle draws, nothing moves ----
  const T2 = tileSel("char-01", "d1-s001:2");
  await b.js(`document.querySelector(${q(T2)}).scrollIntoView({ block: "center" }); true`);
  const before = await b.js("__bc.boxes()");
  const off0 = await b.js(`getComputedStyle(document.querySelector(${q(T2)} + ' .gp-ink')).strokeDashoffset`);
  const meta0 = await b.js(`document.querySelector('${card("char-01")} .cmeta').textContent`);
  // the click and the mid-stroke sample in one page script: every frame until a value strictly between the start
  // and 0 shows (or 1.5s pass), so a slow machine cannot miss the animation by sampling too late
  const offMid = await b.js(`new Promise(done => {
    const ink = document.querySelector(${q(T2)} + ' .gp-ink'), start = parseFloat(getComputedStyle(ink).strokeDashoffset);
    document.querySelector(${q(T2)} + ' [data-answer=keep]').click();
    const t0 = performance.now();
    const tick = () => {
      const v = getComputedStyle(ink).strokeDashoffset, n = parseFloat(v);
      if ((n > 0 && n < start) || performance.now() - t0 > 1500) done(v); else requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  })`);
  const after = await b.js("__bc.boxes()");
  await settled("char-01");
  await sleep(400);
  const offEnd = await b.js(`getComputedStyle(document.querySelector(${q(T2)} + ' .gp-ink')).strokeDashoffset`);
  // an element that hid (Keep the rest, once nothing is left) has no box to compare
  const shift = (a, z) => z[2] + z[3] > 0 && (Math.abs(a[0] - z[0]) > 0.5 || Math.abs(a[1] - z[1]) > 0.5);
  const moved = before.length !== after.length ? [`${before.length} -> ${after.length} elements`]
    : before.flatMap((r, i) => shift(r, after[i]) ? [`${r[4]} ${q(r.slice(0, 2))} -> ${q(after[i].slice(0, 2))}`] : []);
  const after2 = await b.js("__bc.boxes()");
  const moved2 = before.length !== after2.length ? ["count"]
    : before.flatMap((r, i) => shift(r, after2[i]) ? [`${r[4]} ${q(r.slice(0, 2))} -> ${q(after2[i].slice(0, 2))}`] : []);
  // whatever the reply changes ("Keep the rest" hides once nothing is left to answer), the fields below stay put
  check("4. Keep on an unpicked candidate (Ilse's d1-s001:2) moves nothing in the card (0.5px), at once or after the reply",
        !moved.length && !moved2.length, moved.concat(moved2).slice(0, 6).join("; ") || `${before.length} boxes`);
  // the Keep added a shot to the pick: the header's meta follows it, as a reload would render it
  const meta = await b.js(`(async () => {
    const doc = new DOMParser().parseFromString(await (await fetch(location.pathname)).text(), "text/html");
    return { live: document.querySelector('${card("char-01")} .cmeta').textContent,
             server: doc.querySelector('${card("char-01")} .cmeta').textContent }; })()`);
  check("4. the header's meta line follows the new pick (as the server renders it)", meta.live === meta.server
        && meta.live !== meta0, `${meta0} -> ${q(meta)}`);
  const px = s => parseFloat(s);
  check("4. the circle's stroke-dashoffset animates to 0", px(off0) > 0.9 && px(offMid) > 0 && px(offMid) < px(off0) && px(offEnd) === 0,
        `${off0} -> ${offMid} -> ${offEnd}`);
  const pressed = await b.js(`document.querySelector(${q(T2)}).dataset.m + ' ' + document.querySelector(${q(T2)} + ' [data-answer=keep]').hasAttribute('data-saved')`);
  check("4. the answer is saved (pressed with data-saved, no toast)", pressed === "keep true", pressed);
  // under reduced motion the circle is there at once (Bram's unpicked candidate)
  await media(false, true);
  await b.js("location.hash = '#c=char-02'; true");
  await b.until(`document.querySelector('${OPEN}').dataset.id === 'char-02'`);
  const TB = tileSel("char-02", "d1-s002:1");
  await b.js(`document.querySelector(${q(TB)} + ' [data-answer=keep]').click(), true`);
  const rm = await b.js(`(() => { const p = document.querySelector(${q(TB)} + ' .gp-ink'), s = getComputedStyle(p);
    return [s.transitionDuration, s.strokeDashoffset]; })()`);
  check("4. under prefers-reduced-motion the circle is drawn at once (0s)", rm[0] === "0s" && px(rm[1]) === 0, q(rm));
  await settled("char-02");
  await media(false, false);

  // ---- 6. the lamplighter: Show 1 more, Keep the rest, Undo ----
  await b.js("location.hash = '#c=char-05'; true");
  await b.until(`document.querySelector('${OPEN}').dataset.id === 'char-05' && document.querySelectorAll('${OPEN} figure.tile').length === 8`);
  const L = card("char-05");
  const more = await b.js(`(() => { const m = document.querySelector('${L} button.more'), r = document.querySelector('${L} button.rest');
    return { more: m.hidden ? null : m.textContent, rest: r.hidden ? null : r.textContent }; })()`);
  check("6. 8 tiles, \"Show 1 more\", and Keep the rest counts the hidden frame (9)", more.more === "Show 1 more"
        && more.rest === "Keep the rest as suggested (9)", q(more));
  const first8 = await b.js(`[...document.querySelectorAll('${L} figure.tile')].map(f => { const r = f.getBoundingClientRect(); return [f.dataset.key, r.x, r.y]; })`);
  await click(b, `${L} button.more`);
  const all9 = await b.js(`[...document.querySelectorAll('${L} figure.tile')].map(f => { const r = f.getBoundingClientRect(); return [f.dataset.key, r.x, r.y]; })`);
  const same8 = first8.every((t, i) => t[0] === all9[i][0] && Math.abs(t[1] - all9[i][1]) < 0.6);
  check("6. Show 1 more reveals the ninth tile in place, in story order", all9.length === 9 && same8 && all9[8][0] === "d1-s003:3"
        && await b.js(`document.querySelector('${L} button.more').hidden`), all9.map(t => t[0]).join(","));
  const confirmOff = () => b.js("document.getElementById('confirm').disabled");
  const c0 = await confirmOff();
  await click(b, `${L} button.rest`);
  await b.until("/Kept the rest/.test(document.getElementById('toast').textContent)", 5000);
  await settled("char-05");
  const kept = await b.js(`({ toast: document.getElementById('toast').textContent.trim(), pill: document.querySelector('${L} .state .pill').textContent,
    keep: document.querySelectorAll('${L} figure.tile[data-m=keep]').length, rest: document.querySelector('${L} button.rest').hidden })`);
  check("6. Keep the rest: a toast with Undo, every tile answered, the character done", kept.toast === "Kept the rest as suggested (9). Undo"
        && kept.pill === "done" && kept.keep === 9 && kept.rest, q(kept));
  check("6. Confirm stays disabled (other characters are still to mark)", c0 && await confirmOff(), String(c0));
  await sleep(300); // the toast has slid in
  await click(b, "#toast .undo");
  await b.until(`document.querySelector('${L} .state .pill').textContent === 'to mark'`, 8000);
  const undone = await b.js(`({ pill: document.querySelector('${L} .state .pill').textContent, rest: document.querySelector('${L} button.rest').textContent,
    m: document.querySelectorAll('${L} figure.tile[data-m=keep]').length })`);
  check("6. Undo: to mark again, N back to 9, no tile answered", undone.pill === "to mark" && undone.rest === "Keep the rest as suggested (9)"
        && undone.m === 0, q(undone));

  // ---- 11. the Undo is gone once the reviewer clicks anything else ----
  await click(b, `${L} button.rest`);
  await b.until("!!document.querySelector('#toast .undo')", 5000);
  await settled("char-05");
  await click(b, `${L} .cmeta`); // anything else: here the plain text under the title
  const gone = await b.until("!document.querySelector('#toast .undo')", 1500);
  check("11. after Keep the rest, a click elsewhere takes the Undo away (it only ever reverts the newest action)", gone,
        await toastText());
  check("11. the kept answers stay", await b.js(`document.querySelectorAll('${L} figure.tile[data-m=keep]').length`) === 9, "9 kept");

  // ---- 9. unsaved text survives Next and Previous and blocks Split ----
  const BOAT = card("char-04");
  await b.js("location.hash = '#c=char-04'; true");
  await b.until(`document.querySelector('${OPEN}').dataset.id === 'char-04'`);
  const label0 = await b.js(`document.querySelector('${BOAT} input.label').value`);
  const typeLabel = v => b.js(`(() => { const i = document.querySelector('${BOAT} input.label'); i.value = ${q(v)};
    i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await typeLabel("the old boatman");
  await click(b, `${BOAT} button.next`);
  await click(b, `${L} button.prev`);
  const kept9 = await b.js(`({ v: document.querySelector('${BOAT} input.label').value, dirty: !document.querySelector('${BOAT} span.dirty').hidden })`);
  check("9. text typed and not saved survives Next and Previous", kept9.v === "the old boatman" && kept9.dirty, q(kept9));
  await click(b, `${BOAT} button.next`);
  await click(b, `${tileSel("char-05", "d1-s002:1")} button.tsplit-toggle`);
  const ticks = await b.js(`({ split: [...document.querySelectorAll('${L} figure.tile[data-split]')].map(f => f.dataset.key),
    btn: document.querySelector('${L} button.split').textContent, off: document.querySelector('${L} button.split').disabled })`);
  check("7. Splits off on a kept tile ticks every tile of its scene; \"Split off 1 scene\" is enabled",
        q(ticks.split) === q(["d1-s002:1", "d1-s002:2", "d1-s002:3"]) && ticks.btn === "Split off 1 scene" && !ticks.off, q(ticks));
  await b.js("window.__kept = 1; true");
  await click(b, `${L} button.split`);
  await sleep(500);
  const blocked = await toastText();
  check("9. Split is refused while a character has unsaved text, with the reason", blocked === `${label0} has unsaved changes: Save it first`
        && await b.js("window.__kept === 1"), blocked);
  await b.js("location.hash = '#c=char-04'; true");
  await b.until(`document.querySelector('${OPEN}').dataset.id === 'char-04'`);
  await typeLabel(label0);
  await b.js("location.hash = '#c=char-05'; true");
  await b.until(`document.querySelector('${OPEN}').dataset.id === 'char-05'`);

  // ---- 7. Split off 1 scene: the page reloads on the same character, the new one in the list ----
  const ids0 = await b.js("JSON.parse(document.querySelector('div.bible').dataset.entities).map(e => e.id)");
  await click(b, `${L} button.split`);
  await b.until("window.__kept !== 1", 10000);
  await b.until(READY, 30000);
  const ids1 = await b.js("JSON.parse(document.querySelector('div.bible').dataset.entities).map(e => e.id)");
  const added = ids1.filter(i => !ids0.includes(i));
  await press(b, "/");
  const listed = await b.js(`[...document.querySelectorAll('#clist li button')].map(x => x.dataset.id)`);
  await press(b, "Escape");
  check("7. Split reloads to the same character; the new one is in the list", await openId() === "char-05"
        && /· \d of 6$/.test(await title()) && added.length === 1 && listed.includes(added[0]), `${await title()} +${q(added)}`);
  const left = await b.js(`document.querySelectorAll('${L} figure.tile').length`);
  check("7. the split moved d1-s002's three frames off the lamplighter", left === 6, `${left} tiles`);

  // ---- 10. a place click on Cass moves the marker without a reload ----
  const CASS = card("char-03");
  await b.js("location.hash = '#c=char-03'; window.__kept = 1; true");
  await b.until(`document.querySelectorAll('${CASS} img.place-target').length === 2`, 5000);
  const markerOn = () => b.js(`[...document.querySelectorAll('${CASS} figure.tile')].filter(f => f.querySelector('.place-marker')).map(f => f.dataset.key)`);
  await click(b, `${tileSel("char-03", "d1-s003:1")} img.place-target`);
  await b.until(`!!document.querySelector('${CASS} .place-marker')`, 5000);
  const m1 = await markerOn();
  await click(b, `${tileSel("char-03", "d1-s003:2")} img.place-target`);
  await b.until(`!!document.querySelector('${tileSel("char-03", "d1-s003:2")} .place-marker')`, 5000);
  const m2 = await markerOn();
  check("10. a place click draws the marker and a second click moves it, with no reload", q(m1) === q(["d1-s003:1"])
        && q(m2) === q(["d1-s003:2"]) && await b.js("window.__kept === 1"), `${q(m1)} -> ${q(m2)}`);

  // ---- 8. Confirm on the last character ----
  const last = ids1[ids1.length - 1];
  await b.js(`location.hash = '#c=${last}'; true`);
  await b.until(`document.querySelector('${OPEN}').dataset.id === ${q(last)}`);
  const gate = await b.js(`(() => { const c = document.getElementById('confirm'), w = document.getElementById('confirm-why'), a = document.querySelector('a.next-todo');
    return { off: c.disabled, link: c.getAttribute('aria-describedby'), why: w.hidden ? null : w.textContent,
             next: a.hidden ? null : a.textContent, to: a.getAttribute('href') }; })()`);
  check("8. on the last character Confirm is disabled with \"N characters still to mark\" and \"Go to the next one →\"",
        gate.off && gate.link === "confirm-why" && /^\d+ characters? still to mark$/.test(gate.why) && gate.next === "Go to the next one →"
        && /^#c=/.test(gate.to), q(gate));
  // answer everything: Cass's texts saved after placing her, then Keep the rest on each
  await b.js("location.hash = '#c=char-03'; true");
  await b.until(`document.querySelector('${OPEN}').dataset.id === 'char-03'`);
  await b.js(`(() => { for (const [s, v] of [["input.label", "a short figure in green"], [".full", "A short figure in a green cap."]]) {
    const i = document.querySelector('${CASS} ' + s); i.value = v; i.dispatchEvent(new Event("input", { bubbles: true })); } return true; })()`);
  await click(b, `${CASS} button.save`);
  check("8. Cass's texts save, and she no longer needs placing", await b.until(`document.querySelector('${CASS} .seg button')
    && !document.querySelector('${CASS} img.place-target')`, 8000), await toastText());
  for (const id of ids1) {
    await b.js(`location.hash = '#c=${id}'; true`);
    await b.until(`document.querySelector('${OPEN}').dataset.id === ${q(id)}`);
    if (await b.js(`!document.querySelector('${card(id)} button.rest').hidden`)) {
      await click(b, `${card(id)} button.rest`);
      await b.until(`document.querySelector('${card(id)} button.rest').hidden`, 8000);
      await settled(id);
    }
  }
  await b.js(`location.hash = '#c=${last}'; true`);
  await b.until(`document.querySelector('${OPEN}').dataset.id === ${q(last)}`);
  const ready = await b.js(`({ off: document.getElementById('confirm').disabled, why: document.getElementById('confirm-why').hidden,
    link: document.getElementById('confirm').getAttribute('aria-describedby'), line: document.querySelector('.progress-line')?.textContent })`);
  check("8. with every character answered Confirm is enabled, its reason hidden and unlinked", !ready.off && ready.why
        && ready.link === null && ready.line === "6 of 6 characters done", q(ready));
  await click(b, "#confirm");
  await b.until("window.__kept !== 1", 10000);
  const status = await b.until("[...document.querySelectorAll('.pill')].some(p => p.textContent === 'confirmed')", 15000);
  check("8. a click confirms: the status pill reads confirmed", status,
        await b.js("[...document.querySelectorAll('.phead .pill')].map(p => p.textContent).join(',')"));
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
