// Shared by browser-check.mjs and capture.mjs (ADR 0047): start `fleet-review demo` and a headless Edge, and talk
// to the page over the Chrome DevTools protocol with Node's built-in WebSocket. No npm packages.
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const sleep = ms => new Promise(r => setTimeout(r, ms));
const REVIEW = resolve(fileURLToPath(import.meta.url), "../..");
const PID_FILE = ".demo.pid";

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
  else { try { process.kill(-p.pid, "SIGKILL"); } catch { try { process.kill(p.pid, "SIGKILL"); } catch { /* gone */ } } }
}

// Every process as { pid, cmd }. POSIX: -ww so a long command line is not cut at the terminal width (the demo
// folder sits near the end of it).
function listProcesses() {
  const r = process.platform === "win32"
    ? spawnSync("powershell", ["-NoProfile", "-NonInteractive", "-Command",
        "Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId) $($_.CommandLine)\" }"],
        { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 })
    : spawnSync("ps", ["-ww", "-eo", "pid=,args="], { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  const out = [];
  for (const line of (r.stdout ?? "").split("\n")) {
    const m = line.match(/^\s*(\d+)\s+(.*?)\s*$/);
    if (m) out.push({ pid: Number(m[1]), cmd: m[2] });
  }
  return out;
}

// Is this command line a `fleet-review demo` serving exactly this folder? The folder must end there: a demo of
// `<folder>-2` does not count as a demo of `<folder>`.
function isDemoOf(cmd, folder) {
  if (!cmd.includes("fleet-review") || !/\bdemo\b/.test(cmd)) return false;
  const esc = folder.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`${esc}(?=$|[\\s"'/\\\\])`, process.platform === "win32" ? "i" : "").test(cmd);
}

// Each checkout gets its own demo folder: tmpdir is shared by every worktree on the machine, and one worktree's
// cleanup must never reach another's live demo. The name plus a short hash of this review project's path.
export function demoFolder(name) {
  return join(tmpdir(), `${name}-${createHash("sha1").update(REVIEW).digest("hex").slice(0, 8)}`);
}

// Stop what an earlier run of this checkout left behind. startDemo records the server's pid in <folder>/.demo.pid
// (POSIX: its process-group id), and with no record nothing is touched. The recorded pid is killed (with its
// tree) only if its command line still is a fleet-review demo of exactly this folder, so a recycled pid or a
// bystander that merely mentions the path is left alone. One more case: after a hard kill of Node the recorded
// leader (uv) can be gone while its children (fleet-review, python) still run and hold corrections.db; then,
// and only then, the leftovers are the processes whose command line is such a demo of this folder.
// Returns the pids killed.
export function stopStale(folder) {
  const file = join(folder, PID_FILE);
  let pid = NaN;
  try { pid = Number(readFileSync(file, "utf8").trim()); } catch { return []; }
  rmSync(file, { force: true });
  if (!Number.isInteger(pid) || pid <= 1) return [];
  const procs = listProcesses(), leader = procs.find(p => p.pid === pid);
  const own = p => p.pid === process.pid || p.pid === process.ppid;
  const victims = leader ? [leader] : procs.filter(p => p.pid > 1);
  const killed = victims.filter(p => !own(p) && isDemoOf(p.cmd, folder)).map(p => p.pid);
  for (const k of killed) killTree({ pid: k });
  return killed;
}

// Start a uv-run command that prints a one-run address (http://127.0.0.1:<port>/?t=<key>) on stdout; the
// address never leaves this process. Used for fleet-review's demo and fleet-dash's (ADR 0047, ADR 0057).
// `pidFile`: where to record the server's pid for stopStale. `fleet-review demo` refuses a non-empty folder that
// lacks its marker, so the record goes in at once when the folder is already a demo (the usual rerun), and
// otherwise as soon as the demo has built the folder (its address is printed): a crash in the first, fresh-folder
// start-up leaves no record, which is the price of not weakening the demo's own folder check.
// --locked: a stale uv.lock fails here instead of silently re-resolving from PyPI (check.sh is as strict).
export async function startServer(project, args, what = args.join(" "), pidFile = null) {
  const proc = spawn("uv", ["run", "-q", "--locked", "--project", project, ...args],
    { stdio: ["ignore", "pipe", "pipe"], detached: process.platform !== "win32",
      env: { ...process.env, PYTHONUNBUFFERED: "1" } });
  let recorded = false;
  const record = () => {
    if (recorded || !pidFile || !proc.pid || !existsSync(join(dirname(pidFile), ".fleet-review-demo"))) return;
    writeFileSync(pidFile, String(proc.pid)); // POSIX: detached, so this is also its process-group id
    recorded = true;
  };
  record();
  const teardown = onTeardown(() => killTree(proc));
  let out = "";
  proc.stdout.on("data", d => { out += d; });
  proc.stderr.on("data", d => { out += d; });
  for (let i = 0; i < 1200; i++) { // fleet-review's first run encodes the test pattern
    record();
    const m = out.match(/http:\/\/127\.0\.0\.1:(\d+)\/\?t=(\S+)/);
    // log(): everything the server printed so far, for a failed check to show (CI has no other trace of it)
    if (m) return { base: `http://127.0.0.1:${m[1]}`, login: m[0], stop: teardown, log: () => out };
    if (proc.exitCode !== null) { teardown(); throw new Error(`${what} exited:\n` + out); }
    await sleep(100);
  }
  teardown();
  throw new Error(`${what} did not print its address in 120 s`);
}

// Each tool has its own demo folder (a demo resets its log, so two cannot share one); the video is reused.
// A demo an earlier crashed run left in this folder is stopped first.
export function startDemo(name) {
  const folder = demoFolder(name);
  const stale = stopStale(folder);
  if (stale.length) console.error(`stopped a stale demo of ${name} (pids ${stale.join(", ")})`);
  return startServer(REVIEW, ["fleet-review", "demo", "--no-browser", "--data", folder], "fleet-review demo",
    join(folder, PID_FILE));
}

// Wait until the browser `edge` (a spawned child) has a page on its debugging port; returns that target.
// The wait is on a condition: a browser that has died fails at once with its exit code and what it printed; a live
// one gets up to limitMs (a cold CI runner's first Edge start is slow, not broken; a 30 s clock gave up on it).
export async function waitForPage(edge, profile, limitMs = 120000) {
  let target, seen = "no DevToolsActivePort file yet";
  for (const end = Date.now() + limitMs; !target && Date.now() < end; ) {
    if (edge.exitCode !== null || edge.signalCode) {
      const err = String(edge.stderrTail ?? "").trim().slice(-600);
      throw new Error(`Edge exited with ${edge.signalCode ? `signal ${edge.signalCode}` : `code ${edge.exitCode}`} ` +
                      `before opening a page (${seen})${err ? `:\n${err}` : ""}`);
    }
    try {
      const port = readFileSync(join(profile, "DevToolsActivePort"), "utf8").split("\n")[0].trim();
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      target = list.find(t => t.type === "page");
      seen = `port ${port} answered with ${list.length} target(s): ${list.map(t => t.type).join(",") || "none"}`;
    } catch (e) { if (!/ENOENT/.test(String(e))) seen = `port not answering (${e.cause?.code ?? e.message})`; }
    if (!target) await sleep(200);
  }
  if (!target) throw new Error(`Edge's debugging port did not answer with a page in ${limitMs / 1000} s: ${seen}`);
  return target;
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
    "about:blank"], { stdio: ["ignore", "ignore", "pipe"], detached: process.platform !== "win32" });
  // What Edge says on stderr (CI had no other trace of why a start failed); the last 2 KB, shown only on failure.
  edge.stderrTail = "";
  edge.stderr.on("data", d => { edge.stderrTail = (edge.stderrTail + d).slice(-2048); });
  // Edge and its renderer children die with this process, whichever way it ends; the profile folder goes too.
  const teardown = onTeardown(() => {
    killTree(edge);
    try { rmSync(profile, { recursive: true, force: true, maxRetries: 5 }); } catch { /* still locked */ }
  });
  // Wait by the clock, sleeping after every miss: the port can answer before Edge has opened its page, and a loop
  // that slept only on errors spent its tries in milliseconds (CI 2026-12-05: "did not answer" on a slow runner).
  const target = await waitForPage(edge, profile);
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
               f: [70, "KeyF", "f"], a: [65, "KeyA", "a"], s: [83, "KeyS", "s"], u: [85, "KeyU", "u"],
               "1": [49, "Digit1", "1"], "2": [50, "Digit2", "2"], "3": [51, "Digit3", "3"],
               j: [74, "KeyJ", "j"], k: [75, "KeyK", "k"], e: [69, "KeyE", "e"], d: [68, "KeyD", "d"],
               " ": [32, "Space", " "], "/": [191, "Slash", "/"], Escape: [27, "Escape"], Tab: [9, "Tab"] };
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
