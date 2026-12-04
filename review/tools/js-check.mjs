// The browser-side rules in Node (ADR 0055): pass2join.js against the golden files fleet_review/pass2rules.py and
// pass 2 share, and listen-plan.js's unit checks. No npm packages.
//   node review/tools/js-check.mjs        (Node 22+; review/tests/test_js.py runs it under pytest)
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const REVIEW = join(dirname(fileURLToPath(import.meta.url)), "..");
const STATIC = join(REVIEW, "src", "fleet_review", "static");
const GOLDEN = join(REVIEW, "tests", "golden", "pass2");
const DEFAULTS = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "pass2-config.json"), "utf8"));
const JOIN_FILES = readdirSync(GOLDEN).filter(f => /^join-.*\.json$/.test(f)).sort();

// Each static file is a classic script that sets a global; run them in a fresh context, as a page would.
export function load(...files) {
  const ctx = vm.createContext({});
  for (const f of files) vm.runInContext(readFileSync(join(STATIC, f), "utf8"), ctx, { filename: f });
  return ctx;
}
const plain = x => JSON.parse(JSON.stringify(x)); // objects from the vm's realm, compared as data

const { Pass2Join } = load("pass2join.js");
test("the join golden files are there", () => assert.equal(JOIN_FILES.length, 7));
for (const f of JOIN_FILES) {
  const c = JSON.parse(readFileSync(join(GOLDEN, f), "utf8"));
  test(`join: ${f}`, () => {
    const got = Pass2Join.join(c.kind, c.scene.start, c.scene.end, c.lines, c.shots, { ...DEFAULTS, ...c.config });
    assert.deepStrictEqual(plain(Pass2Join.expectOf(got)), { ...c.expect, flags: [...c.expect.flags].sort() });
  });
}

test("join copies occurrence and never counts it", () => {
  const lines = [{ event: "e1", order: 1, t: 2, end: 3, score: 0.9, label: "tam", occurrence: 7 }];
  const got = plain(Pass2Join.join("evt", 0, 10, lines, [{ shot: 1, start: 2 }], DEFAULTS));
  assert.equal(got.lines[0].occurrence, 7);
});

test("a line out of time order is flagged with the reason pass2rules pins", () => {
  const row = (order, t) => ({ event: "e", order, t, end: t + 1, score: 0.9, label: null, occurrence: null });
  const lines = [row(1, 20), row(2, 10), row(3, 30)];
  const got = plain(Pass2Join.join("evt", 9, 40, lines, [{ shot: 1, start: 9.5 }], DEFAULTS));
  assert.deepStrictEqual(got.flags, [{
    flag: "join-low",
    reasons: ["line e:2 is out of time order: it is heard before line e:1, which comes earlier in the table"],
  }]);
  assert.deepStrictEqual(got.lines.map(g => [g.order, g.shots]), [[2, [1]]]);
});

test("overflows: characters over the speech rate against the gap less its margin", () => {
  assert.equal(Pass2Join.overflows("x".repeat(15), 1.5, 15, 0.5), false); // 1.0 s in 1.0 s
  assert.equal(Pass2Join.overflows("x".repeat(16), 1.5, 15, 0.5), true);
  assert.equal(Pass2Join.overflows("😀".repeat(15), 1.5, 15, 0.5), false); // code points, as Python's len()
});
