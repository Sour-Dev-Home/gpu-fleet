// Shared by browser-check.mjs and capture.mjs (ADR 0047): start `fleet-review demo` and a headless Edge, and talk
// to the page over the Chrome DevTools protocol with Node's built-in WebSocket. No npm packages.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const sleep = ms => new Promise(r => setTimeout(r, ms));
const REVIEW = resolve(fileURLToPath(import.meta.url), "../..");

const EDGES = [
  process.env.EDGE,
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  "/usr/bin/microsoft-edge",
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
].filter(Boolean);

// Teardown that survives a crash. A check's own try/finally does not run on an uncaught exception outside it, an
// unhandled rejection, Ctrl+C or a kill; the demo server (uv, fleet-review, python) then kept running and held
// corrections.db, and the next run failed with "corrections.db is in use" (twice on 2026-12-05). Everything this
// module starts is registered here and is killed, as a whole process tree, on every way out Node lets us see.
// Only a hard kill of Node itself (SIGKILL, power loss) runs nothing; startDemo recovers from that one.
const cleanups = new Set();
let hooked = false;
function runCleanups() {
  for (const f of [...cleanups]) { try { f(); } catch { /* best effort on the way out */ } }
}
function hook() {
  if (hooked) return;
  hooked = true;
  process.on("exit", runCleanups); // sync only: spawnSync below, no timers
  const die = (code, why) => e => { if (why) console.error(why, e?.stack ?? e); runCleanups(); process.exit(code); };
  process.on("uncaughtException", die(1, "uncaught exception:"));
  process.on("unhandledRejection", die(1, "unhandled rejection:"));
  for (const [sig, code] of [["SIGINT", 130], ["SIGTERM", 143], ["SIGHUP", 129], ["SIGBREAK", 131]]) {
    try { process.on(sig, die(code)); } catch { /* signal not supported on this OS */ }
  }
}
// Register a teardown; returns a function that runs it once now and unregisters it.
function onTeardown(f) {
  hook();
  const once = () => { if (cleanups.delete(once)) f(); };
  cleanups.add(once);
  return once;
}

// Synchronous, so it also works inside the "exit" event. Windows: taskkill /T walks the tree from the pid.
// Elsewhere the child leads its own process group (spawned detached), so one signal reaches every descendant.
export function killTree(p) {
  if (!p.pid) return;
  if (process.platform === "win32") spawnSync("taskkill", ["/pid", String(p.pid), "/T", "/F"], { stdio: "ignore" });
  else { try { process.kill(-p.pid, "SIGKILL"); } catch { try { p.kill("SIGKILL"); } catch { /* gone */ } } }
}

// Stop what an earlier run left behind: any process whose command line contains this folder (so only that
// demo's own uv, fleet-review and python processes; never other python or node processes). Returns the pids.
export function stopStale(folder) {
  let pids = [];
  if (process.platform === "win32") {
    const r = spawnSync("powershell", ["-NoProfile", "-NonInteractive", "-Command",
      "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and " +
      "$_.CommandLine.IndexOf($env:FLEET_STALE, [StringComparison]::OrdinalIgnoreCase) -ge 0 } | " +
      "ForEach-Object { $_.ProcessId }"], { encoding: "utf8", env: { ...process.env, FLEET_STALE: folder } });
    pids = (r.stdout ?? "").split(/\s+/).filter(Boolean).map(Number);
  } else {
    const r = spawnSync("ps", ["-eo", "pid=,args="], { encoding: "utf8" });
    for (const line of (r.stdout ?? "").split("\n")) {
      const m = line.match(/^\s*(\d+)\s+(.*)$/);
      if (m && m[2].includes(folder)) pids.push(Number(m[1]));
    }
  }
  pids = pids.filter(p => p && p !== process.pid && p !== process.ppid);
  for (const pid of pids) {
    if (process.platform === "win32") spawnSync("taskkill", ["/pid", String(pid), "/T", "/F"], { stdio: "ignore" });
    else { try { process.kill(pid, "SIGKILL"); } catch { /* gone */ } }
  }
  return pids;
}

// Start a uv-run command that prints a one-run address (http://127.0.0.1:<port>/?t=<key>) on stdout; the
// address never leaves this process. Used for fleet-review's demo and fleet-dash's (ADR 0047, ADR 0057).
export async function startServer(project, args, what = args.join(" ")) {
  const proc = spawn("uv", ["run", "-q", "--project", project, ...args],
    { stdio: ["ignore", "pipe", "pipe"], detached: process.platform !== "win32",
      env: { ...process.env, PYTHONUNBUFFERED: "1" } });
  const teardown = onTeardown(() => killTree(proc));
  let out = "";
  proc.stdout.on("data", d => { out += d; });
  proc.stderr.on("data", d => { out += d; });
  for (let i = 0; i < 1200; i++) { // fleet-review's first run encodes the test pattern
    const m = out.match(/http:\/\/127\.0\.0\.1:(\d+)\/\?t=(\S+)/);
    if (m) return { base: `http://127.0.0.1:${m[1]}`, login: m[0], stop: teardown };
    if (proc.exitCode !== null) { teardown(); throw new Error(`${what} exited:\n` + out); }
    await sleep(100);
  }
  teardown();
  throw new Error(`${what} did not print its address in 120 s`);
}

// Each tool has its own demo folder (a demo resets its log, so two cannot share one); the video is reused.
// A demo an earlier crashed run left in this folder is stopped first.
export function startDemo(name) {
  const folder = join(tmpdir(), name);
  const stale = stopStale(folder);
  if (stale.length) console.error(`stopped a stale demo of ${name} (pids ${stale.join(", ")})`);
  return startServer(REVIEW, ["fleet-review", "demo", "--no-browser", "--data", folder], "fleet-review demo");
}

// A fresh profile per run: no sign-in, no sync, no extensions (a synced extension once took the frame keys).
// Port 0: this Edge picks a free port and writes it into its own (fresh) profile, so the tool can only ever
// connect to the browser it started, never to another one listening on a well-known port (a real profile would
// then receive the one-run login address).
export async function startEdge({ width = 1280, height = 800, scale = 1 } = {}) {
  const exe = EDGES.find(p => existsSync(p));
  if (!exe) throw new Error("Microsoft Edge not found; set EDGE to its path");
  const profile = mkdtempSync(join(tmpdir(), "fleet-edge-"));
  const edge = spawn(exe, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`,
    "--no-first-run", "--disable-sync", "--disable-features=msImplicitSignin,msEdgeSyncConsent",
    "--disable-extensions", "--autoplay-policy=no-user-gesture-required", "--mute-audio",
    `--window-size=${width},${height}`, "--hide-scrollbars",
    ...(process.env.EDGE_FLAGS?.split(/\s+/).filter(Boolean) ?? []), // CI: "--no-sandbox" on a locked-down runner
    "about:blank"], { stdio: "ignore", detached: process.platform !== "win32" });
  // Edge and its renderer children die with this process, whichever way it ends; the profile folder goes too.
  const teardown = onTeardown(() => {
    killTree(edge);
    try { rmSync(profile, { recursive: true, force: true, maxRetries: 5 }); } catch { /* still locked */ }
  });
  let target;
  for (let i = 0; i < 100 && !target; i++) {
    try {
      const port = readFileSync(join(profile, "DevToolsActivePort"), "utf8").split("\n")[0].trim();
      target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t => t.type === "page");
    } catch { await sleep(200); }
  }
  if (!target) throw new Error("Edge's debugging port did not answer");
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r, j) => { ws.addEventListener("open", r); ws.addEventListener("error", j); });
  let id = 0;
  const pending = new Map(), listeners = [];
  ws.addEventListener("message", m => {
    const d = JSON.parse(m.data);
    if (pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); }
    else if (d.method) listeners.forEach(f => f(d));
  });
  const send = (method, params = {}) => new Promise(r => {
    const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params }));
  });
  const js = async expr => {
    const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.result?.exceptionDetails) throw new Error(`${expr}: ${r.result.exceptionDetails.exception?.description}`);
    return r.result.result.value;
  };
  const until = async (expr, ms = 15000) => {
    for (let t = 0; t < ms; t += 100) { if (await js(expr)) return true; await sleep(100); }
    return false;
  };
  const go = async url => {
    await send("Page.navigate", { url });
    await until("document.readyState === 'complete'");
    await js("document.fonts.ready.then(() => true)");
  };
  const theme = dark => send("Emulation.setEmulatedMedia",
    { features: [{ name: "prefers-color-scheme", value: dark ? "dark" : "light" }] });
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: scale, mobile: false });
  const close = () => {
    try { ws.close(); } catch { /* already closed */ }
    teardown();
  };
  return { send, js, until, go, theme, close, on: f => listeners.push(f) };
}

// Keys as a person types them (CDP key events reach the page's handlers like a keyboard does).
// [Windows virtual key, code, text]; keys without text go as rawKeyDown, as a keyboard sends them.
const KEYS = { ",": [188, "Comma", ","], ".": [190, "Period", "."], ArrowLeft: [37, "ArrowLeft"],
               ArrowRight: [39, "ArrowRight"], Enter: [13, "Enter", "\r"],
               f: [70, "KeyF", "f"], a: [65, "KeyA", "a"], " ": [32, "Space", " "] };
export async function press(b, k) {
  const [vk, code, text] = KEYS[k];
  await b.send("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", key: k, code,
                                           windowsVirtualKeyCode: vk, ...(text ? { text } : {}) });
  await b.send("Input.dispatchKeyEvent", { type: "keyUp", key: k, code, windowsVirtualKeyCode: vk });
  await b.until("!document.getElementById('video')?.seeking", 5000); // the chapter page has no video
  await sleep(120);
}

export async function click(b, selector) {
  // scroll it into view first, as a person would: a mouse event outside the viewport hits nothing
  const box = await b.js(`(() => { const el = document.querySelector(${JSON.stringify(selector)});
    el.scrollIntoView({block: "center", behavior: "instant"}); const r = el.getBoundingClientRect();
    return {x: r.x + r.width / 2, y: r.y + r.height / 2}; })()`);
  for (const type of ["mousePressed", "mouseReleased"])
    await b.send("Input.dispatchMouseEvent", { type, x: box.x, y: box.y, button: "left", clickCount: 1 });
  await sleep(150);
}
