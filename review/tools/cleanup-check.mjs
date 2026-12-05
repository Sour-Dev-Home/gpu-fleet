// Checks that cdp.mjs never leaves a demo server behind (2026-12-05: a check that died abnormally left its
// `fleet-review demo` and the python children holding corrections.db; the next run failed with "corrections.db
// is in use"). Each scenario runs a child Node process that starts a demo through the helper, then ends the
// way a crashed check would. The parent then asserts the demo's port answers no more and a fresh demo starts.
//   node review/tools/cleanup-check.mjs        (needs uv and ffmpeg, like the browser checks; about a minute)
import { spawn } from "node:child_process";
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";
import { sleep, startDemo } from "./cdp.mjs";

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

try {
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
