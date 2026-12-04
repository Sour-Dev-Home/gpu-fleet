// fleet-dash in a real browser on invented data (ADR 0057, with the ADR 0047 tooling).
//   node broker/tools/dash-check.mjs [--shots DIR]        (needs uv, Node 22+ and Microsoft Edge)
// Checks the live demo page and three snapshots: the finished demo, the same under reduced motion, and a batch
// with nothing leased. --shots DIR also writes light and dark PNGs of both pages (keep DIR outside the repo).
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { click, press, sleep, startEdge, startServer } from "../../review/tools/cdp.mjs";

const BROKER = resolve(fileURLToPath(import.meta.url), "../..");
const at = process.argv.indexOf("--shots");
const SHOTS = at > 0 ? resolve(process.argv[at + 1]) : null;
const BROKER_ONLY = ["demo-model", "demo-v1", "demo-00"]; // job ids, model, prompt version: the trim drops them
const RAW_WORKERS = ["atlas", "birch", "cedar"]; // a snapshot anonymizes them

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };

function snapshot(args, dir) {
  const r = spawnSync("uv", ["run", "-q", "--project", BROKER, "fleet-dash", "snapshot", ...args, "-o", dir],
    { encoding: "utf8" });
  if (r.status !== 0) throw new Error(`fleet-dash snapshot ${args.join(" ")} failed:\n${r.stdout}${r.stderr}`);
  return pathToFileURL(join(dir, "index.html")).href;
}

async function shoot(b, name) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  for (const dark of [false, true]) {
    await b.theme(dark);
    await sleep(300);
    const r = await b.send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
    writeFileSync(join(SHOTS, `${name}-${dark ? "dark" : "light"}.png`), Buffer.from(r.result.data, "base64"));
  }
  await b.theme(false);
}

const page = b => b.js(`({
  ready: document.body.dataset.ready, replay: document.body.dataset.replay,
  lanes: document.querySelectorAll('#lanes .lane-name').length,
  bars: document.querySelectorAll('#lanes g.bar').length,
  dead: document.querySelectorAll('#lanes g.bar.dead rect[fill="url(#p-failed)"]').length,
  retried: document.querySelectorAll('#lanes g.bar.retried rect[fill="url(#p-retry)"]').length,
  race: document.querySelectorAll('#race path.race').length,
  done: document.getElementById('h-done')?.textContent,
  laneRows: document.querySelectorAll('#lanes-table tr').length,
  tables: document.querySelectorAll('details > table').length,
  workers: document.querySelectorAll('#workers tr').length,
  workersShown: !document.getElementById('workers-sec').hidden,
  empty: document.getElementById('lanes').textContent,
  status: document.getElementById('status').textContent,
  announce: document.getElementById('announce').textContent,
  html: document.documentElement.outerHTML.replace(/base64,[A-Za-z0-9+\/=]+/g, ""), // a name could occur in a font
  fonts: [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family).join(','),
})`);

let server, b;
const work = mkdtempSync(join(tmpdir(), "fleet-dash-check-"));
try {
  server = await startServer(BROKER, ["fleet-dash", "demo", "--no-browser"], "fleet-dash demo");
  b = await startEdge();
  const offsite = [], errors = [];
  b.on(e => {
    if (e.method === "Network.requestWillBeSent") {
      const u = e.params.request.url;
      if (!u.startsWith(server.base) && !u.startsWith("data:") && !u.startsWith("file:")) offsite.push(u);
    }
    if (e.method === "Runtime.exceptionThrown") errors.push(e.params.exceptionDetails.exception?.description ?? "exception");
    if (e.method === "Log.entryAdded" && /Content.Security.Policy/i.test(e.params.entry.text)) errors.push(e.params.entry.text);
  });
  await b.send("Network.enable");
  await b.send("Log.enable");

  // the live page, on the demo's moving batch
  await b.go(server.login);
  check("the live page draws", await b.until("document.body.dataset.ready === '1'", 20000), "data-ready");
  let p = await page(b);
  check("three worker lanes", p.lanes === 3, p.lanes);
  check("bars are drawn", p.bars > 0, p.bars);
  check("three race lines", p.race === 3, p.race);
  check("the headline counts shots", /^\d+ of 24$/.test(p.done), p.done);
  check("the per-worker table has three rows", p.workers === 3 && p.workersShown, p.workers);
  check("the lanes table lists every bar", p.laneRows === p.bars, `${p.laneRows} rows, ${p.bars} bars`);
  check("both charts have a text table", p.tables >= 2, p.tables);
  check("headings use the bundled Fraunces", p.fonts.includes("Fraunces"), p.fonts);
  check("the announcer spoke once", p.announce.includes("shots done"), p.announce);
  const data = await b.js("(async () => await (await fetch('/data')).text())()");
  check("/data carries no broker-only field", BROKER_ONLY.every(s => !data.includes(s) && !p.html.includes(s)), "");
  await sleep(6000);
  p = await page(b);
  const age = Number((p.status.match(/Last update (\d+) s ago/) ?? [])[1]);
  check("the status says how fresh the data is", age >= 0 && age <= 10, p.status);
  await b.js("document.querySelector('#lanes g.bar[tabindex=\"0\"]').focus(); 0");
  await press(b, "ArrowRight");
  const k = await b.js(`(() => { const a = document.activeElement, f = a.querySelector('.fill');
    return {bar: a.matches('#lanes g.bar'), i: a.dataset.i, tip: !document.getElementById('tip').hidden,
            text: document.getElementById('tip').textContent, ring: getComputedStyle(f).strokeWidth}; })()`);
  check("ArrowRight moves to the next bar", k.bar && k.i === "1", k.i);
  check("keyboard focus shows the bar's details", k.tip && /shot \d+/.test(k.text), k.text);
  check("the focused bar has a visible ring", k.ring === "3px", k.ring);
  await shoot(b, "dash-live");

  // the snapshot of the finished demo
  const finished = snapshot(["--demo"], join(work, "demo"));
  await b.go(finished);
  check("the snapshot draws", await b.until("document.body.dataset.ready === '1'", 10000), "data-ready");
  p = await page(b);
  check("it opens on the finished picture", p.replay === "finished" && p.done === "23 of 24", `${p.replay} ${p.done}`);
  check("all 24 bars", p.bars === 24, p.bars);
  check("the failed shot is cross-hatched", p.dead === 1, p.dead);
  check("the retried shot is striped", p.retried >= 1, p.retried);
  check("workers are anonymized", p.html.includes("GPU 1") && RAW_WORKERS.every(w => !p.html.includes(w)), "");
  check("no broker-only field in the file", BROKER_ONLY.every(s => !p.html.includes(s)), "");
  check("no per-worker table in a snapshot", !p.workersShown, p.workersShown);
  await click(b, "#play");
  await sleep(3000);
  p = await page(b);
  check("the replay runs", p.replay === "playing" && parseInt(p.done, 10) < 23, `${p.replay} ${p.done}`);
  await click(b, "#pause");
  const paused = await b.js("document.getElementById('replay-clock').textContent");
  await sleep(1000);
  check("pause holds", await b.js("document.getElementById('replay-clock').textContent") === paused, paused);
  await click(b, "#play");
  check("the replay reaches the end", await b.until("document.body.dataset.replay === 'finished'", 20000), "finished");
  p = await page(b);
  check("and ends on the finished picture", p.done === "23 of 24" && p.bars === 24, `${p.done} ${p.bars}`);
  await shoot(b, "dash-snapshot");

  // reduced motion: still opens on the finished picture and plays only on request
  await b.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
  await b.go(finished);
  await sleep(1000);
  p = await page(b);
  check("reduced motion opens finished and still", p.replay === "finished" && p.done === "23 of 24", `${p.replay} ${p.done}`);
  await b.send("Emulation.setEmulatedMedia", { features: [] });

  // a batch with nothing leased
  const empty = join(work, "empty.json");
  writeFileSync(empty, JSON.stringify({ batch: "nothing-leased", truncated: false, jobs: [1, 2, 3].map(n => ({
    job_id: `e${n}`, scene: "demo-s1", shot: n, state: "queued", attempts: 0, enqueued_at: 1000 + n,
    leased_at: null, lease_expires_at: null, leased_by: null, done_at: null, done_by: null })) }));
  await b.go(snapshot(["--from-json", empty], join(work, "empty")));
  p = await page(b);
  check("a batch with nothing leased", p.empty.includes("No shot has started yet.") && p.done === "0 of 3", `${p.done}`);

  check("no script error or CSP violation", errors.length === 0, errors.join(" | ") || "none");
  check("nothing was fetched from outside", offsite.length === 0, offsite.join(" ") || "none");
} catch (e) {
  check("harness", false, e.stack);
} finally {
  b?.close();
  server?.stop();
  rmSync(work, { recursive: true, force: true, maxRetries: 5 });
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  await sleep(600);
  process.exit(ok ? 0 : 1);
}
