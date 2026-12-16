// The Pipeline page in a real browser (ADR 0110). The demo runs no jobs, so this check answers the page's requests
// itself: one invented chapter taken from its video to its export, with a failure, a stop and a broken poll.
//   node review/tools/pipeline-check.mjs [folder]   (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// With a folder it also saves a picture of each step there, in both themes and both widths.
import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { click, sleep, startDemo, startEdge } from "./cdp.mjs";

const REVIEW = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = process.argv[2];
const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const q = JSON.stringify;

const STEPS = [["video", "Add video", "video"], ["scenes", "Find scenes", "scenes"], ["borders", "Confirm borders", "scenes"],
  ["pass1", "Pass 1", "shots"], ["describe", "Describe shots", "shots"], ["cast", "Cast and names", "characters"],
  ["pass2", "Pass 2", "scenes"], ["review", "Review and listen", "scenes"], ["export", "Export", "scenes"]];
const SCENES = ["d2-s001", "d2-s002", "d2-s003"];
const each = (done, total) => SCENES.map((scene, i) => ({ scene, done: done[i], total }));
let tokensBy = {}, at = "video", over = {}, broken = false, busy = null, shotsFail = 0, shift = 0;
const posts = [];
let videos = [{ name: "part-1.mp4", bytes: 1, seconds: 900, chapters: ["d1"] }, { name: "part-2 <b>.mp4", bytes: 1, seconds: 4230, chapters: [] }];
let listed = 0, listFail = false, holdVideos = null, holdShots = null; // while an array: those requests wait in it
function answer() {
  const n = at === "end" ? 9 : STEPS.findIndex(s => s[0] === at);
  return { chapter: "d2", busy, steps: STEPS.map(([key, label, unit], i) => {
    const total = { video: 1, pass1: 12, describe: 12, cast: 5 }[key] ?? 3;
    const per = ["pass1", "describe"].includes(key) ? 4 : 1;
    const done = i < n;
    return { key, label, unit, done: done ? total : 0, total, items: ["video", "scenes", "cast"].includes(key) ? [] : each(Array(3).fill(done ? per : 0), per),
      url: null, message: null, seconds: done ? 75 : null, phase: null, item: null, left: null, tokens: tokensBy[key] ?? null, limits: null,
      status: done ? "done" : i === n ? "ready" : "waiting", ...(i === n ? over : {}) };
  }) };
}
const set = (step, o = {}) => { at = step; over = o; };
const PIXEL = Buffer.from("<svg xmlns='http://www.w3.org/2000/svg' width='160' height='90'><rect width='160' height='90' fill='#557'/></svg>").toString("base64");

let demo, b;
try {
  demo = await startDemo("fleet-review-pipeline-check");
  const py = "import sys; from fleet_review import pages; sys.stdout.buffer.write(pages.pipeline_page('d2', False).encode())";
  const shell = spawnSync("uv", ["run", "--frozen", "--project", REVIEW, "python", "-c", py], { encoding: "buffer" });
  if (shell.status !== 0) throw new Error(`the page did not render: ${shell.stderr}`);
  b = await startEdge({ width: 1440, height: 900 });
  const errors = [];
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") errors.push(`${e.params.exceptionDetails.exception?.description}`.slice(0, 300));
    if (e.method !== "Fetch.requestPaused") return;
    const { requestId, request } = e.params, path = new URL(request.url).pathname;
    const give = (type, body, code = 200) => b.send("Fetch.fulfillRequest", { requestId, responseCode: code,
      responseHeaders: [{ name: "content-type", value: type }], body: Buffer.from(body).toString("base64") });
    const json = (o, code) => give("application/json", JSON.stringify(o), code);
    if (path === "/chapter/d2/pipeline") return give("text/html; charset=utf-8", shell.stdout);
    if (path === "/api/videos") listed++;
    if (path === "/api/videos" && listFail) return json({ detail: "no" }, 500);
    if (path === "/api/videos") return holdVideos ? holdVideos.push(() => json({ videos })) : json({ videos });
    if (path.endsWith("/shots") && shotsFail-- > 0) return json({ detail: "no" }, 503);
    const shots = n => json({ scenes: SCENES.map((scene, i) => ({ scene, start: 60 * i, end: 60 * i + 50, shots: [1, 2, 3, 4].slice(0, n).map(k => 60 * i + k + (i ? 0 : shift)) })) });
    if (path.endsWith("/shots")) return holdShots ? holdShots.push(shots) : shots(4);
    if (path.startsWith("/media/")) return b.send("Fetch.fulfillRequest", { requestId, responseCode: 200, responseHeaders: [{ name: "content-type", value: "image/svg+xml" }], body: PIXEL });
    if (request.method === "POST") {
      posts.push([path, request.postData]);
      if (path === "/api/chapters") set("scenes");
      else if (path.endsWith("/start")) over = { status: "running", phase: "Starting", seconds: 0 };
      else over = { status: "stopped", message: "Stopped. What finished is kept.", seconds: 20 };
      return json(answer(), path === "/api/chapters" ? 201 : 200);
    }
    return broken ? json({ detail: "no" }, 500) : json(answer());
  });
  await b.send("Network.enable");
  await b.go(demo.login);
  await b.send("Fetch.enable", { patterns: ["*/chapter/d2/*", "*/api/videos", "*/api/chapters", "*/media/*"].map(urlPattern => ({ urlPattern })) });

  const load = async () => { await b.go("about:blank"); await b.go(`${demo.base}/chapter/d2/pipeline`); await b.until("!!document.querySelector('#pl-steps li')", 8000); await sleep(200); };
  const text = sel => b.js(`document.querySelector(${q(sel)})?.textContent ?? null`);
  const says = (sel, want, ms = 4000) => b.until(`document.querySelector(${q(sel)})?.textContent === ${q(want)}`, ms);
  const primaries = () => b.js("document.querySelectorAll('.btn.p').length");
  async function look(name, strict = true, widths = [1440, 900, 390]) {
    for (const width of widths) {
      await b.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
      await sleep(80);
      const wide = await b.js("document.documentElement.scrollWidth - innerWidth");
      if (strict) check(`${name} fits ${width}px`, wide <= 0, `${wide}px over`);
      if (OUT) for (const dark of [false, true]) {
        await b.theme(dark);
        await sleep(350);
        const { result } = await b.send("Page.captureScreenshot", { format: "png" });
        writeFileSync(join(OUT, `${name}-${width}-${dark ? "dark" : "light"}.png`), Buffer.from(result.data, "base64"));
      }
    }
    await b.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  }

  // ---- 1. pick a video ----
  set("video", { status: "yours", url: "/chapter/d2/pipeline" });
  await load();
  await b.until("document.querySelectorAll('input[name=video]').length === 2");
  const pick = await b.js(`({ checked: document.querySelectorAll('input[name=video]:checked').length, off: document.querySelector('[data-do=pick]').disabled,
    why: document.getElementById(document.querySelector('[data-do=pick]').getAttribute('aria-describedby'))?.textContent, bold: document.querySelectorAll('#pl-body b').length })`);
  check("no video is picked for the reviewer, and the button says why it is off", pick.checked === 0 && pick.off && pick.why === "Pick a video.", q(pick));
  check("a file name is text, not markup", pick.bold === 0, pick.bold);
  const linked = () => b.js("document.getElementById('pl-chapter').offsetWidth > 0");
  check("no link to a chapter page that does not exist yet", !await linked(), await linked());
  await look("1-video");
  // back from adding a video to the folder: the old list stays until the new one is here, and a choice made meanwhile
  // is the file chosen, not its place in the list
  holdVideos = [];
  await b.js("document.dispatchEvent(new Event('visibilitychange')); true");
  for (let i = 0; i < 40 && !holdVideos.length; i++) await sleep(50);
  check("the list stays while it is asked for again", holdVideos.length === 1 && await b.js("document.querySelectorAll('input[name=video]').length") === 2, holdVideos.length);
  await click(b, "input[name=video][value^='part-2']");
  videos = [{ name: "a-new.mp4", bytes: 1, seconds: 60, chapters: [] }, ...videos];
  for (const go of holdVideos.splice(0)) go();
  holdVideos = null;
  check("a video added meanwhile shows", await b.until("document.querySelectorAll('input[name=video]').length === 3"), await b.js("document.querySelectorAll('input[name=video]').length"));
  const still = await b.js("document.querySelector('input[name=video]:checked')?.closest('label').textContent ?? null");
  check("the choice stays on its file", still?.startsWith("part-2 <b>.mp4"), still);
  check("and so does the focus", await b.js("document.activeElement?.value") === "part-2 <b>.mp4", await b.js("document.activeElement?.value"));
  const back = () => b.js("document.dispatchEvent(new Event('visibilitychange')); true");
  const all = videos;
  videos = all.filter(v => !v.name.startsWith("part-2"));
  await back();
  await b.until("document.querySelectorAll('input[name=video]').length === 2");
  check("a chosen file that is gone is no longer chosen", await b.js("document.querySelector('[data-do=pick]').disabled"), await text("#pl-why"));
  videos = all;
  listFail = true;
  const before = listed;
  await back();
  check("a list that fails says so", await says("#toast span, #toast", "Could not list the videos. Reload the page."), await text("#toast"));
  for (let i = 0; i < 3; i++) await click(b, `input[name=video][value='${i % 2 ? "a-new.mp4" : "part-1.mp4"}']`);
  check("and is not asked for again until the tab is back", listed === before + 1, listed - before);
  listFail = false;
  await back();
  check("the next one that works takes its notice away", await b.until("!document.getElementById('toast').classList.contains('show') && document.querySelectorAll('input[name=video]').length === 3"), await text("#toast"));
  await click(b, "input[name=video][value^='part-2']");
  broken = true; // a poll fails, then an answer that needs no poll: its notice must not stay
  await b.js("document.dispatchEvent(new Event('visibilitychange')); true");
  await b.until("document.getElementById('toast').classList.contains('error')");
  await click(b, "[data-do=pick]");
  broken = false;
  check("using it moves on to Find scenes", await says("#pl-h", "Find scenes"), await text("#pl-h"));
  check("the lost connection's notice goes with any answer", await b.until("!document.getElementById('toast').classList.contains('show')", 2000), await text("#toast"));
  check("the picked file is what is sent", posts[0]?.[0] === "/api/chapters" && JSON.parse(posts[0][1]).video === "part-2 <b>.mp4", q(posts[0]));
  check("focus goes to the step's title", await b.js("document.activeElement?.id === 'pl-h'"), await b.js("document.activeElement?.id"));
  set("video", { status: "yours", url: "/chapter/d2/pipeline" }); // the chapter's file was removed
  listFail = true;
  await back();
  await says("#pl-h", "Add video");
  check("a used choice does not come back without its list", await b.js("document.querySelector('[data-do=pick]').disabled"), await text("#pl-why"));
  listFail = false;
  set("scenes");
  await load();

  // ---- 2. a step that runs ----
  await click(b, "[data-do=start]");
  check("Start turns into Stop", await says("[data-do]", "Stop"), await text("[data-do]"));
  over = { status: "running", phase: "Listening", item: "630", done: 2, total: 4, seconds: 62, left: 60 };
  check("the count moves without a reload", await says("#pl-count", "11 minutes heard"), await text("#pl-count"));
  check("the bar and the time left follow", await b.js("document.getElementById('pl-bar').getAttribute('aria-valuenow') === '50' && document.getElementById('pl-time').textContent.includes('about 1 min left')"), await text("#pl-time"));
  await look("2-listening");
  await click(b, "[data-do=stop]");
  check("Stop keeps what finished and offers Start", await says("[data-do]", "Start") && await text("#pl-said") === "Stopped. What finished is kept.", await text("#pl-said"));

  // ---- 3. the reviewer's step, then pass 1's pictures ----
  set("borders", { status: "yours", url: "/chapter/d2", done: 1, items: each([1, 0, 0], 1) });
  await load();
  check("once scenes are found the chapter page is linked", await linked(), await linked());
  check("the reviewer's step links to its page", await b.js("document.querySelector('#pl-acts a.btn.p')?.getAttribute('href')") === "/chapter/d2", await text("#pl-acts"));
  await click(b, "[data-step=scenes]");
  check("a done step shows its scenes on the line", await b.until("document.querySelectorAll('.pl-track .sc').length === 3"), await b.js("document.querySelectorAll('.pl-track .sc').length"));
  await look("3-scenes-found");
  set("pass1", { status: "running", phase: "Cutting shots", item: "d2-s002", done: 1, total: 3, items: SCENES.map((scene, i) => ({ scene, done: 0, total: i ? 0 : 4 })), seconds: 3 });
  shotsFail = 1;
  await load();
  check("cutting counts scenes, not shots", await says("#pl-count", "1 of 3 scenes cut"), await text("#pl-count"));
  check("a shot list that failed once is asked for again", await b.until("document.querySelectorAll('.pl-shots div').length === 12", 9000), await b.js("document.querySelectorAll('.pl-shots div').length"));
  set("pass1", { status: "running", phase: "Reading shots", item: "d2-s001", done: 4, items: each([3, 1, 0], 4), seconds: 30, left: 90 });
  await load();
  const pics = "document.querySelectorAll('.pl-shots img').length";
  check("pass 1 shows a picture per shot read", await b.until(`${pics} === 4`), await b.js(pics));
  await b.js("window.__first = document.querySelector('.pl-shots img'); window.__button = document.querySelector('[data-step=scenes]'); true");
  over = { ...over, done: 7, items: each([4, 2, 1], 4) };
  check("new shots add pictures and keep the old ones", await b.until(`${pics} === 7`) && await b.js("window.__first.isConnected"), await b.js(pics));
  check("a moving percent leaves the steps' buttons in place", await text("[data-sub=pass1]") === "58%" && await b.js("window.__button.isConnected"), await text("[data-sub=pass1]"));
  over = { ...over, phase: "Fetching results", left: null };
  check("fetching keeps the pictures", await b.until("document.getElementById('pl-phase').textContent.startsWith('Fetching')") && await b.js(`${pics} === 7 && window.__first.isConnected`), await b.js(pics));
  await look("4-pass1");
  holdShots = []; // pass 1, the scenes, pass 1 again: the first request is answered last, with fewer shots
  await load();
  await click(b, "[data-step=scenes]");
  await click(b, "[data-step=pass1]");
  for (let i = 0; i < 40 && holdShots.length < 3; i++) await sleep(50);
  const [first, , last] = holdShots, cells = "document.querySelectorAll('.pl-shots > div').length";
  check("each visit asks for the shots", holdShots.length === 3, holdShots.length);
  holdShots = null;
  last?.(4);
  await b.until(`${cells} === 12`);
  first?.(2);
  await sleep(400);
  check("a late older answer does not replace the newer one", await b.js(cells) === 12, await b.js(cells));
  // the first scene is cut again into as many shots
  over = { ...over, done: 3, items: each([0, 2, 1], 4) };
  check("a scene cut again loses its old pictures", await b.until(`${pics} === 3`), await b.js(pics));
  over = { ...over, done: 6, items: each([3, 2, 1], 4) };
  await b.until(`${pics} === 6`);
  shift = 0.5; // and again, with one new shot read before the new list is here
  holdShots = [];
  over = { ...over, done: 4, items: each([1, 2, 1], 4) };
  await b.until(`${pics} === 4`);
  for (const go of holdShots.splice(0)) go(4);
  holdShots = null;
  check("and gets its new ones", await b.until("document.querySelector('.pl-shots img')?.src.endsWith('t=1.5')"), await b.js("document.querySelector('.pl-shots img')?.src"));
  shift = 0;

  // ---- 4. a failure, another chapter's run, a lost connection ----
  over = { status: "failed", message: "3 job(s) failed on every try.", done: 9, items: each([4, 4, 1], 4), seconds: 80 };
  check("a failure shows its reason and Retry", await says("[data-do]", "Retry") && await text("#pl-fail") === over.message, await text("#pl-fail"));
  await look("5-failed");
  busy = "Pass 2 is running for d1.";
  await load();
  check("a run elsewhere turns Start off and says so", await b.js("document.querySelector('[data-do]').disabled") && await text("#pl-why") === busy, await text("#pl-why"));
  busy = null;
  set("describe", { status: "running", phase: "Describing", item: "d2-s002", done: 5, items: each([4, 1, 0], 4), seconds: 30, left: 50 });
  await load();
  await look("6-describe");
  broken = true;
  check("a failed poll says so and keeps the page", await b.until("document.getElementById('toast').classList.contains('error')") && await text("#pl-h") === "Describe shots", await text("#toast"));
  broken = false;
  over = { ...over, done: 8, items: each([4, 4, 0], 4) };
  check("and it picks up again", await says("#pl-count", "8 of 12 shots", 9000), await text("#pl-count"));
  check("the error goes away with it", await b.until("!document.getElementById('toast').classList.contains('show')", 2000), await b.js("document.getElementById('toast').className"));

  // ---- 4b. Claude usage rings (ADR 0111) ----
  const soon = hours => Math.round(Date.now() / 1000 + hours * 3600), day = 24;
  const figs = () => b.js("[...document.querySelectorAll('#pl-use figure')].map(f => [f.querySelector('text').textContent, f.querySelector('figcaption').textContent, f.classList.contains('near')])");
  const hereNow = { phase: "Describing", item: "d2-s002", done: 5, items: each([4, 1, 0], 4), seconds: 30, left: 50 };
  tokensBy = { describe: 1_200_000 };
  set("describe", { status: "running", ...hereNow, tokens: 1_200_000, limits: [
    { key: "five_hour", percent: 34, resets_at: soon(2), near: false }, { key: "seven_day", percent: 18, resets_at: soon(3 * day), near: false }] });
  await load();
  await b.until("document.querySelectorAll('#pl-use figure').length === 3");
  let got = await figs();
  check("running describe: tokens, 5-hour and weekly rings", got.map(f => f[0]).join() === "1.2M,34%,18%" && got.every(f => !f[2]), q(got));
  check("the tokens ring says it is all of the chapter so far", got[0][1] === "Tokensall of this chapter so far", got[0][1]);
  check("the reset times are under the limit rings", /resets \d{1,2}:\d{2}\s?[AP]M|resets [A-Z][a-z]{2} \d/.test(got[1][1]) && /resets [A-Z][a-z]+day/.test(got[2][1]), q([got[1][1], got[2][1]]));
  check("a ring is a drawing with a name, not text to read twice", await b.js("[...document.querySelectorAll('#pl-use svg')].every(s => s.getAttribute('role') === 'img' && s.getAttribute('aria-label').length > 10)"), "labels");
  await look("9-rings-describe-running", true, [1440, 520, 390]);
  tokensBy = { describe: 3_300_000, pass2: 140_000 };
  set("pass2", { status: "running", phase: "Writing", item: "d2-s002", done: 1, items: each([1, 0, 0], 1), seconds: 40, left: 80, tokens: 140_000, limits: [
    { key: "five_hour", percent: 91, resets_at: soon(1), near: true }, { key: "seven_day", percent: 27, resets_at: soon(2 * day), near: false }] });
  await load();
  await b.until("document.querySelectorAll('#pl-use figure.near').length === 1");
  got = await figs();
  check("pass 2 near the limit: share of the chapter and the warning words", got[0][1] === "Tokens4% of this chapter" && got[1][2] && got[1][1].startsWith("5-hour limitnear the limit, resets"), q(got));
  const stroke = sel => b.js(`getComputedStyle(document.querySelector(${q(sel)})).stroke`);
  const [warn, calm] = [await stroke("#pl-use figure.near .v"), await stroke("#pl-use figure:not(.near) .v")];
  check("the near ring has its own colour", warn !== calm, q([warn, calm]));
  await look("10-rings-pass2-near-limit", true, [1440, 520, 390]);
  set("describe", { status: "done", done: 12, items: each([4, 4, 4], 4), seconds: 2345 });
  tokensBy = { describe: 3_300_000, pass2: 140_000 };
  await load();
  await click(b, "[data-step=describe]"); // a step that is done is opened from the list
  await b.until("document.querySelectorAll('#pl-use figure').length === 1");
  got = await figs();
  check("a done describe keeps its tokens ring and drops the limits", got.length === 1 && got[0][0] === "3.3M" && got[0][1] === "Tokens96% of this chapter", q(got));
  await look("11-rings-describe-done", true, [1440, 520, 390]);
  tokensBy = {};
  set("describe", { status: "done", done: 12, items: each([4, 4, 4], 4), seconds: 2345 });
  await load();
  await click(b, "[data-step=describe]");
  check("nothing known is no ring and no empty row", await b.js("document.getElementById('pl-use').hidden && document.querySelectorAll('#pl-use figure').length === 0 && document.getElementById('pl-use').offsetHeight === 0 && document.getElementById('pl-h').textContent === 'Describe shots'"), "hidden");
  tokensBy = { describe: 3_300_000, pass2: 140_000 };
  set("pass1", { status: "running", phase: "Reading shots", item: "d2-s001", done: 4, items: each([3, 1, 0], 4), seconds: 30, left: 90, tokens: 5, limits: [{ key: "five_hour", percent: 50, resets_at: soon(1), near: false }] });
  await load();
  check("another step shows none of it, whatever the answer carries", await b.js("document.getElementById('pl-use').hidden && document.querySelectorAll('#pl-use figure').length === 0"), "hidden");
  await look("12-rings-none-on-pass1", true, [1440, 520, 390]);
  tokensBy = {};

  // ---- 5. to the end ----
  set("cast", { status: "yours", url: "/chapter/d2/bible" });
  await load();
  const list = await b.js(`(() => { const s = getComputedStyle(document.querySelector('.pl-steps .ok-mark path'));
    const size = sel => getComputedStyle(document.querySelector('.pl-steps ' + sel + ' .name')).fontSize;
    return { fill: s.fill, stroke: s.stroke, open: size('button'), wait: size('.wait') }; })()`);
  check("a tick is a line in the done colour, and opening a step keeps its name's size",
        list.fill === "none" && list.stroke !== "none" && list.open === list.wait, q(list));
  await look("7-cast");
  check("the drafted cast asks to be confirmed", await text("#pl-acts") === "Confirm the cast", await text("#pl-acts"));
  set("pass2", { status: "running", phase: "Writing", item: "d2-s002", done: 1, items: each([1, 0, 0], 1), seconds: 40, left: 80 });
  await load();
  await click(b, "[data-step=pass1]");
  await sleep(1500);
  check("an opened step stays open while another runs", await text("#pl-h") === "Pass 1", await text("#pl-h"));
  await click(b, "[data-step=pass2]");
  set("review", { status: "yours", url: "/scene/d2-s001/pass2" });
  check("the page moves on when the step ends", await says("#pl-h", "Review and listen"), await text("#pl-h"));
  check("one primary", await primaries() === 1, await primaries());
  set("end");
  await load();
  check("the end: all done, nothing to press", await text("#pl-over") === "9 of 9 steps done" && await primaries() === 0 && await says("#pl-count", "Ready for the mod "), await text("#pl-count"));
  await look("8-done");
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
