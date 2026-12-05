// Checks that cdp.mjs never leaves a demo server behind (2026-12-05: a check that died abnormally left its
// `fleet-review demo` and the python children holding corrections.db; the next run failed with "corrections.db
// is in use"). Each scenario runs a child Node process that starts a demo through the helper, then ends the
// way a crashed check would. The parent then asserts the demo's port answers no more and a fresh demo starts.
//   node review/tools/cleanup-check.mjs        (needs uv and ffmpeg, like the browser checks; about a minute)
import { spawn } from "node:child_process";
import { pathToFileURL } from "node:url";
import { existsSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import * as cdp from "./cdp.mjs";
const { sleep, startDemo } = cdp;

const NAME = "fleet-review-cleanup-check";
const CDP = pathToFileURL(resolve(import.meta.dirname, "cdp.mjs")).href;
const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };

const up = async base => { try { await fetch(base, { signal: AbortSignal.timeout(1500) }); return true; } catch { return false; } };

// How the child ends, after printing "BASE <url>" once the demo is up.
const ENDINGS = {
  "uncaught exception": `throw new Error("boom");`,
  "unhandled rejection": `Promise.reject(new Error("boom"));`,
  "normal exit": `process.exit(0);`, // the check forgot demo.stop()
  "SIGTERM": `process.kill(process.pid, "SIGTERM"); setInterval(() => {}, 1000);`,
  "SIGINT": `process.kill(process.pid, "SIGINT"); setInterval(() => {}, 1000);`,
  "hard kill (no handler can run)": `process.kill(process.pid, "SIGKILL");`,
};
// On Windows process.kill(self, "SIGTERM"/"SIGINT") ends the process without running handlers, so these two
// cannot be raised from inside; the hard-kill scenario covers the same leftover through startDemo's recovery.
const SKIP_WIN = new Set(["SIGTERM", "SIGINT"]);

async function scenario(label, ending) {
  const child = spawn(process.execPath, ["--input-type=module", "-e",
    `import { startDemo } from ${JSON.stringify(CDP)};
     const d = await startDemo(${JSON.stringify(NAME)});
     console.log("BASE " + d.base);
     await new Promise(r => setTimeout(r, 300));
     ${ending}`], { stdio: ["ignore", "pipe", "ignore"] });
  let out = "";
  child.stdout.on("data", d => { out += d; });
  await new Promise(r => child.on("exit", r));
  const base = out.match(/BASE (\S+)/)?.[1];
  if (!base) return check(label, false, "child never started a demo: " + out.slice(-200));
  const gone = async () => {
    let alive = true;
    for (let i = 0; i < 30 && alive; i++) { alive = await up(base); if (alive) await sleep(200); }
    return alive ? `${base} still answers` : null;
  };
  // A hard kill runs no handler, so its server is still up; the next startDemo must be the one that stops it.
  const hard = label.startsWith("hard kill");
  if (!hard) { const e = await gone(); check(`${label}: demo server is gone`, !e, e ?? "port closed"); }
  try { // the next run: must not meet "corrections.db is in use"
    const fresh = await startDemo(NAME);
    check(`${label}: a fresh demo starts`, true, "started");
    if (hard) { const e = await gone(); check(`${label}: startDemo stopped the stale server`, !e, e ?? "port closed"); }
    fresh.stop();
  } catch (e) { check(`${label}: a fresh demo starts`, false, String(e.message).split("\n").slice(-3).join(" | ")); }
  await sleep(500);
}

// stopStale must kill the one demo this checkout left behind, and nothing else. Fake "demos" are idle Node
// processes whose command line looks like (or only partly like) a real one; no uv or ffmpeg is involved.
const FOLDER = cdp.demoFolder(NAME);
const alive = pid => { try { process.kill(pid, 0); return true; } catch { return false; } };
const fake = args => spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)", "--", ...args], { stdio: "ignore" });
async function stopStaleScenarios() {
  mkdirSync(FOLDER, { recursive: true });
  const pidFile = join(FOLDER, ".demo.pid");
  const demoArgs = folder => ["fleet-review", "demo", "--no-browser", "--data", folder];
  const run = async (label, args, writePid, wantKilled) => {
    const p = fake(args);
    await sleep(300);
    if (writePid) writeFileSync(pidFile, String(p.pid)); else rmSync(pidFile, { force: true });
    cdp.stopStale(FOLDER);
    await sleep(500);
    const dead = !alive(p.pid);
    check(`stopStale: ${label}`, dead === wantKilled, dead ? "killed" : "left alone");
    try { process.kill(p.pid, "SIGKILL"); } catch { /* already gone */ }
    check(`stopStale: ${label}: pid file removed`, !existsSync(pidFile) || !writePid, "ok");
  };
  // 1. the real thing: pid file + a command line that is this folder's demo
  await run("kills this folder's demo", demoArgs(FOLDER), true, true);
  // 2. another process that merely has the folder in its arguments (no pid file): never matched by text
  await run("ignores a process that only mentions the folder", ["--note", FOLDER], false, false);
  // 3. pid reuse: the pid file names a live process that is not a fleet-review demo
  await run("ignores a recycled pid (not a demo)", ["--note", FOLDER], true, false);
  // 4. a sibling name sharing the prefix (`<name>` vs `<name>-2`)
  await run("ignores a demo of a longer folder name", demoArgs(FOLDER + "-2"), true, false);
  // 5. hard kill: the recorded leader (uv) is gone, its child still runs this folder's demo and is stopped; a
  //    bystander of another folder with the same shape is not
  const orphan = fake(demoArgs(FOLDER)), other = fake(demoArgs(FOLDER + "-2"));
  await sleep(300);
  writeFileSync(pidFile, "2000000"); // no such process
  cdp.stopStale(FOLDER);
  await sleep(500);
  check("stopStale: leader gone: kills the orphaned demo of this folder", !alive(orphan.pid), alive(orphan.pid) ? "still running" : "killed");
  check("stopStale: leader gone: leaves a demo of another folder", alive(other.pid), alive(other.pid) ? "left alone" : "killed");
  for (const p of [orphan, other]) { try { process.kill(p.pid, "SIGKILL"); } catch { /* gone */ } }
  rmSync(FOLDER, { recursive: true, force: true });
}

try {
  await stopStaleScenarios();
  for (const [label, ending] of Object.entries(ENDINGS)) {
    if (process.platform === "win32" && SKIP_WIN.has(label)) continue;
    await scenario(label, ending);
  }
} catch (e) {
  check("harness", false, e.stack);
} finally {
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  process.exit(ok ? 0 : 1);
}
