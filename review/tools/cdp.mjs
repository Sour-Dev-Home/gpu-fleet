// Shared by browser-check.mjs and capture.mjs (ADR 0047): start `fleet-review demo` and a headless Edge, and talk
// to the page over the Chrome DevTools protocol with Node's built-in WebSocket. No npm packages.
import { spawn } from "node:child_process";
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

// Start a uv-run command that prints a one-run address (http://127.0.0.1:<port>/?t=<key>) on stdout; the
// address never leaves this process. Used for fleet-review's demo and fleet-dash's (ADR 0047, ADR 0057).
export async function startServer(project, args, what = args.join(" ")) {
  const proc = spawn("uv", ["run", "-q", "--project", project, ...args],
    { stdio: ["ignore", "pipe", "pipe"], env: { ...process.env, PYTHONUNBUFFERED: "1" } });
  let out = "";
  proc.stdout.on("data", d => { out += d; });
  proc.stderr.on("data", d => { out += d; });
  for (let i = 0; i < 1200; i++) { // fleet-review's first run encodes the test pattern
    const m = out.match(/http:\/\/127\.0\.0\.1:(\d+)\/\?t=(\S+)/);
    if (m) return { base: `http://127.0.0.1:${m[1]}`, login: m[0], stop: () => killTree(proc) };
    if (proc.exitCode !== null) throw new Error(`${what} exited:\n` + out);
    await sleep(100);
  }
  killTree(proc);
  throw new Error(`${what} did not print its address in 120 s`);
}

// Each tool has its own demo folder (a demo resets its log, so two cannot share one); the video is reused.
export function startDemo(name) {
  return startServer(REVIEW, ["fleet-review", "demo", "--no-browser", "--data", join(tmpdir(), name)],
    "fleet-review demo");
}

function killTree(p) {
  if (process.platform === "win32") spawn("taskkill", ["/pid", String(p.pid), "/T", "/F"], { stdio: "ignore" });
  else p.kill();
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
    `--window-size=${width},${height}`, "--hide-scrollbars", "about:blank"], { stdio: "ignore" });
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
    edge.kill();
    setTimeout(() => rmSync(profile, { recursive: true, force: true, maxRetries: 5 }), 500);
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
