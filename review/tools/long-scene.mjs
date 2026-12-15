// A long invented pass 2 scene for the browser checks (ADR 0107): the demo's own has 3 texts with one shot each, so a
// list taller than the window and a text with many shots never showed there. Written into a demo folder by the check
// that needs it, not by `fleet-review demo`: 30 more sampled texts would change every other check's queue.
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

export const LONG = "d1-s008", TEXTS = 30, BUSY = 5, BUSY_SHOTS = 16; // text 6 of 30 has 16 shots
const START = 150, SHOTS = 44, STEP = 0.5; // d1-s008 runs from 150 s to 172 s

export function writeLongScene(folder) {
  const dir = join(folder, LONG), doc = JSON.parse(readFileSync(join(folder, "d1-s003", "pass2.json"), "utf8"));
  mkdirSync(dir, { recursive: true });
  const sha = "0".repeat(64);
  writeFileSync(join(dir, "manifest.tsv"), "shot\tpiece\tstart\tlength\tfile\tsha256\n" + Array.from({ length: SHOTS }, (_, i) =>
    `${String(i + 1).padStart(3, "0")}\t1\t${(START + i * STEP).toFixed(3)}\t${STEP.toFixed(3)}\tshots/${sha}.mp4\t${sha}\n`).join(""));
  let shot = 1;
  const entries = Array.from({ length: TEXTS }, (_, i) => {
    const n = i === BUSY ? BUSY_SHOTS : 1, shots = Array.from({ length: n }, () => Math.min(shot++, SHOTS));
    const text = { brief: `Bright bird ${i + 1} crosses the water.`, full: `Bright bird ${i + 1} crosses the water and lands on the harbour rail.` };
    return i === 0 ? { id: "orientation", seq: 1, type: "orientation", importance: "essential", shots, ...text }
      : { id: `silent:${i}`, seq: i + 1, type: "silent", importance: i % 3 ? "essential" : "detail", after: null, offset: i,
          room: 2, fits_chars: 40, shots, ...text };
  });
  writeFileSync(join(dir, "pass2.json"), JSON.stringify({ ...doc, scene: LONG, flags: [], entries }));
}

// The demo keeps files it did not write, so a check that starts from the plain demo takes an earlier run's scene away.
export function removeLongScene(folder) {
  for (const f of ["pass2.json", "manifest.tsv"]) rmSync(join(folder, LONG, f), { force: true });
}
