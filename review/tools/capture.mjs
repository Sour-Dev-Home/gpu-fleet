// Portfolio images of the review app, from `fleet-review demo` data only (ADR 0047): no game footage can appear.
//   node review/tools/capture.mjs [out dir]     (default: <temp>/fleet-review-captures; needs uv, ffmpeg and Edge)
// Writes PNG screenshots (light and dark, the chapter view included; plus every page at 1440 and 900 px wide, named
// <page>-<light|dark>-<width>.png), a short clip of a border being fixed, as GIF and MP4, and last the queue, its list
// view, the leftover page, the leftover card, the chapter view, names (as loaded and with Wren open) and History (as
// loaded, and after a Revert with its toast) at 1280 and 390 px. A page that never gets ready stops the run.
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";

const out = resolve(process.argv[2] || join(tmpdir(), "fleet-review-captures"));
mkdirSync(out, { recursive: true });
const V = "document.getElementById('video')";
// the chapter page has its payload: rows drawn and the panel titled (chapter-check.mjs READY)
const CHAPTER = "document.querySelectorAll('li.srow').length > 0 && !!document.getElementById('p-title')";
const WREN = "article.nrow[data-speaker='Wren']";
const WREN_OPEN = `(document.querySelector("${WREN}.open") || document.querySelector("${WREN} .open-row")?.click(),` +
  ` !!document.querySelector("${WREN}.open"))`;

async function shot(b, name) {
  await sleep(250); // let transitions settle
  const r = await b.send("Page.captureScreenshot", { format: "png" });
  writeFileSync(join(out, `${name}.png`), Buffer.from(r.result.data, "base64"));
  console.log(`  ${name}.png`);
}

// The whole page, not only the first screen (the UI review could not see below the fold)
async function fullShot(b, name) {
  await sleep(250);
  const size = await b.js("({w: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight})");
  const r = await b.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true,
    clip: { x: 0, y: 0, width: size.w, height: Math.min(size.h, 6000), scale: 1 } });
  writeFileSync(join(out, `${name}.png`), Buffer.from(r.result.data, "base64"));
  console.log(`  ${name}.png`);
}

async function seekTo(b, t) {
  await b.js(`${V}.currentTime = ${t}; 0`);
  await waitReady(b, `!${V}.seeking && ${V}.readyState >= 3`);
  await sleep(700); // the browser's own loading spinner fades out after the frame arrives
}

// b.until answers false on a timeout: a shot of a page that never got ready is worse than none
async function waitReady(b, expr, ms = 90000) {
  if (!(await b.until(expr, ms))) throw new Error(`never ready: ${expr}`);
}

let demo, b;
try {
  demo = await startDemo("fleet-review-capture");
  console.log(`screenshots -> ${out}`);
  b = await startEdge({ width: 1280, height: 800, scale: 2 });
  await b.go(demo.login);
  for (const dark of [false, true]) {
    const t = dark ? "dark" : "light";
    await b.theme(dark);
    await b.go(`${demo.base}/`);
    await shot(b, `queue-${t}`);
    await b.go(`${demo.base}/scene/d1-s006`);
    await waitReady(b, `${V}.readyState >= 2`);
    await seekTo(b, 38.4);
    await shot(b, `scene-${t}`);
    await b.go(`${demo.base}/chapter/d1`);
    await waitReady(b, CHAPTER, 15000);
    // the rebuilt page draws the alignment plot only while Timing details is open (ADR 0093)
    await b.js("document.getElementById('timing').open = true; true");
    await waitReady(b, "document.querySelectorAll('#alignment circle.dot').length > 0", 15000);
    await click(b, "#alignment circle.dot[data-order='4']"); // a weak line: the panel shows why
    await waitReady(b, "document.getElementById('p-frame').complete && document.getElementById('p-frame').naturalWidth > 0" +
                       " && document.getElementById('p-heard').textContent !== 'loading…'", 60000);
    await b.js("window.scrollTo(0, 0)");
    // taller viewport for this shot only, so the whole alignment plot and its time axis are in frame
    await b.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 1100, deviceScaleFactor: 2, mobile: false });
    await shot(b, `chapter-${t}`);
    await b.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 2, mobile: false });
    await b.go(`${demo.base}/scene/d1-s002/listen`);
    await waitReady(b, `document.getElementById('listen').dataset.ready === '1' && ${V}.readyState >= 2`);
    await seekTo(b, 3.0);
    await shot(b, `listen-${t}`);
    // the script with a text's editor open, scrolled to it (ADR 0093): a taller frame
    await b.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 1100, deviceScaleFactor: 2, mobile: false });
    await b.js("document.querySelector('#script li.text button')?.click(); document.getElementById('script-sec').scrollIntoView({block: 'start', behavior: 'instant'}); 0");
    await shot(b, `listen-script-${t}`);
    await b.js("window.scrollTo(0, 0)");
    await b.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 2, mobile: false });
  }
  // Every page in the shared frame (ADR 0083), light and dark, at 1440 and 900 px wide: for the before/after review,
  // each as its first screen and as the whole page (<name>-full). Demo data only (startDemo); d1-s003 is the demo
  // scene that ships a pass2.json, so pass 2 and the room show real rows; the queue's Model agreement table is the
  // demo's invented agreement fixture; d1-s002 is the borders page with a scene card.
  const images = "[...document.images].every(i => i.complete && i.naturalWidth > 0)";
  // the bible page lazy-loads its tiles' images below the fold (bible-check.mjs READY)
  const lazyImages = "[...document.images].every(i => !i.offsetParent || (i.loading === 'lazy' && i.getBoundingClientRect().top >= innerHeight)" +
    " || !i.currentSrc || (i.complete && i.naturalWidth > 0))";
  const PAGES = [
    ["queue", "/", "true"],
    ["scene-d1-s006", "/scene/d1-s006", `${V}.readyState >= 2`],
    ["scene-d1-s002", "/scene/d1-s002", `${V}.readyState >= 2 && ${images}`],
    ["chapter-d1", "/chapter/d1", CHAPTER],
    ["bible-d1", "/chapter/d1/bible", `document.querySelectorAll('article.entity:not([hidden]) figure.tile').length >= 1 && ${lazyImages}`],
    ["pass2-d1-s003", "/scene/d1-s003/pass2", `document.getElementById('save-review') && ${V}.readyState >= 2 && ${lazyImages}`],
    ["listen-d1-s003", "/scene/d1-s003/listen", `document.getElementById('listen').dataset.ready === '1' && ${V}.readyState >= 2`],
    ["history-d1-s003", "/history/d1-s003", "true"],
    ["names", "/names", "document.querySelector('article.nrow') !== null"],
    // the first table row opened by its name button, as a person would
    ["names-open", "/names", `(document.querySelector('article.nrow.open') || document.querySelector('article.nrow .open-row')?.click(), document.querySelector('article.nrow.open') !== null)`],
    ["styleguide", "/styleguide", "!!document.querySelector('.sg-measure dd')"],
  ];
  for (const width of [1440, 900]) {
    await b.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    for (const dark of [false, true]) {
      await b.theme(dark);
      for (const [name, path, ready] of PAGES) {
        await b.go(`${demo.base}${path}`);
        await waitReady(b, ready);
        if (name === "scene-d1-s006") await seekTo(b, 38.4);
        await shot(b, `${name}-${dark ? "dark" : "light"}-${width}`);
        await fullShot(b, `${name}-${dark ? "dark" : "light"}-${width}-full`);
      }
    }
  }
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 2, mobile: false });
  await b.theme(false);
  await b.go(`${demo.base}/scene/d1-s003`);
  await waitReady(b, `${V}.readyState >= 2`);
  await seekTo(b, 30);
  await shot(b, "conflict");
  await b.go(`${demo.base}/history/d1-s003`);
  await shot(b, "history");
  await b.go(`${demo.base}/scene/d1-s002`);
  await waitReady(b, "[...document.querySelectorAll('#card img')].every(i => i.complete && i.naturalWidth)", 60000);
  await b.js("document.getElementById('card').scrollIntoView({block: 'start', behavior: 'instant'})");
  await shot(b, "card");
  b.close();

  // The clip: play, pause, step frames, set the end, drag the start, save, move on.
  console.log("clip: recording");
  b = await startEdge({ width: 1280, height: 800, scale: 1 });
  await b.theme(false); // the site's default paper
  await b.go(demo.login);
  await b.go(`${demo.base}/scene/d1-s006`);
  await waitReady(b, `${V}.readyState >= 2`);
  await seekTo(b, 45.5); // inside the scene (window from 74 s): the end is pulled in from 128 s to about 121 s
  const frames = [];
  b.on(e => {
    if (e.method !== "Page.screencastFrame") return;
    frames.push({ data: e.params.data, at: e.params.metadata.timestamp });
    b.send("Page.screencastFrameAck", { sessionId: e.params.sessionId });
  });
  await b.send("Page.startScreencast", { format: "jpeg", quality: 90, maxWidth: 1280, maxHeight: 800 });
  await sleep(900);
  await click(b, "#video"); await sleep(1500); await click(b, "#video"); // play 1.5 s, pause
  await sleep(500);
  for (let i = 0; i < 4; i++) { await press(b, "."); await sleep(220); }
  await sleep(400);
  await click(b, "[data-set=end]");
  await sleep(900);
  // drag the start thumb right by about 1.5 s, as a person would
  const g = await b.js(`(() => { const tl = document.getElementById('timeline').getBoundingClientRect();
    const s = document.getElementById('borders').dataset; const f = +s.from, t = +s.to;
    const x = v => tl.x + tl.width * (v - f) / (t - f);
    return {x0: x(+s.start), x1: x(+s.start + 1.5), y: tl.y + tl.height / 2}; })()`);
  await b.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: g.x0, y: g.y });
  await b.send("Input.dispatchMouseEvent", { type: "mousePressed", x: g.x0, y: g.y, button: "left", clickCount: 1 });
  for (let i = 1; i <= 15; i++) {
    await b.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: g.x0 + (g.x1 - g.x0) * i / 15, y: g.y, button: "left" });
    await sleep(45);
  }
  await b.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: g.x1, y: g.y, button: "left", clickCount: 1 });
  await sleep(1000);
  await click(b, "#save");
  await sleep(550); // end on the toast (the page moves on to the next item 700 ms after a save)
  await b.send("Page.stopScreencast");
  await sleep(200);

  const work = mkdtempSync(join(tmpdir(), "fleet-capture-frames-")); // its own folder: never one inside `out`
  let list = "";
  frames.forEach((f, i) => {
    const name = `f${String(i).padStart(4, "0")}.jpg`;
    writeFileSync(join(work, name), Buffer.from(f.data, "base64"));
    const next = frames[i + 1]?.at ?? f.at + 2.0; // hold the last frame
    list += `file '${name}'\nduration ${Math.max(0.01, next - f.at).toFixed(3)}\n`;
  });
  list += `file 'f${String(frames.length - 1).padStart(4, "0")}.jpg'\n`; // concat needs the last file twice
  writeFileSync(join(work, "list.txt"), list);
  const ff = args => {
    const r = spawnSync("ffmpeg", ["-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", join(work, "list.txt"), ...args]);
    if (r.status !== 0) throw new Error(`ffmpeg: ${r.stderr}`);
  };
  ff(["-vf", "fps=30,scale=1280:-2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
      "-movflags", "+faststart", join(out, "fix-a-border.mp4")]);
  ff(["-vf", "fps=12,scale=960:-1:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];" +
      "[b][p]paletteuse=dither=bayer:bayer_scale=4", join(out, "fix-a-border.gif")]);
  rmSync(work, { recursive: true, force: true });
  console.log(`  fix-a-border.gif, fix-a-border.mp4 (${frames.length} frames)`);

  // The queue and its leftovers (ADR 0090, 0092) at 1280 and 390 px, light and dark, each as its first screen and
  // the whole page. Last, because the leftover card is first only once Disagree and Borders are confirmed (through
  // the API here); the leftover's address comes from the queue, since the clip above moved d1-s006's end.
  const leftoverUrl = async () => (await b.js("fetch('/api/queue').then(r => r.json())")).find(i => i.kind === "leftover")?.url;
  const QUEUE_WIDTHS = [1280, 390];
  const queueShots = async list => {
    for (const width of QUEUE_WIDTHS) {
      await b.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
      for (const dark of [false, true]) {
        await b.theme(dark);
        for (const [name, path, ready] of list) {
          await b.go(`${demo.base}${path}`);
          await waitReady(b, ready);
          await shot(b, `${name}-${dark ? "dark" : "light"}-${width}`);
          await fullShot(b, `${name}-${dark ? "dark" : "light"}-${width}-full`);
        }
      }
    }
  };
  const left = await leftoverUrl();
  if (!left) throw new Error("the demo has no leftover to capture");
  await queueShots([
    ["queue", "/", "true"],
    ["queue-all", "/?view=all", "true"],
    ["leftover", left, `${V}.readyState >= 2`],
    ["chapter-d1", "/chapter/d1", CHAPTER],
    ["names", "/names", "document.querySelector('article.nrow') !== null"],
    ["names-wren", "/names", WREN_OPEN],
    ["history-d1-s003", "/history/d1-s003", "!!document.getElementById('history-tables')"],
  ]);
  // History's Revert answered by its toast (ADR 0093), then undone by the toast's Undo. Undo writes a copy
  // row, so the log grows by two rows per shot; the shots differ only in those extra rows (d1-s003's Start is the demo's confirm at 34.0 s: "Start is the machine's again.")
  for (const width of QUEUE_WIDTHS) {
    await b.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    for (const dark of [false, true]) {
      await b.theme(dark);
      await b.go(`${demo.base}/history/d1-s003`);
      await click(b, ".history [data-revert]");
      await waitReady(b, "!!document.querySelector('#toast.show .undo')", 10000);
      await shot(b, `history-revert-${dark ? "dark" : "light"}-${width}`);
      await b.js("document.querySelector('#toast .undo').click(); true");
      await waitReady(b, "/Undone\\./.test(document.getElementById('toast').textContent)", 10000);
    }
  }
  const post = (url, body) => b.js(`fetch(${JSON.stringify(url)}, {method: 'POST', headers: {'content-type':
    'application/json'}, body: ${JSON.stringify(JSON.stringify(body))}}).then(r => r.status)`);
  await post("/api/scene/d1-s003/borders", { action: "save", start: 34, end: 59.25 }); // the Disagree card resolved
  for (let i = 0; i < 15; i++) {
    const open = (await b.js("fetch('/api/queue').then(r => r.json())")).find(x => x.stage === 1 || x.stage === 2);
    if (!open) break;
    await post(`/api/scene/${open.scene}/borders`, { action: "confirm" });
  }
  await queueShots([["queue-leftover-card", "/", "document.querySelector('.decision video')?.readyState >= 1"]]); // preload=metadata
} catch (e) {
  console.error(e.stack);
  process.exitCode = 1;
} finally {
  b?.close();
  demo?.stop();
  await sleep(600);
}
