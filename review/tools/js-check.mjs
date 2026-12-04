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

// listen-plan.js: what the mod says, and when (ADR 0054)
const LP = load("pass2join.js", "listen-plan.js").ListenPlan;
const MODEL = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "player-model.json"), "utf8")).entries;
const SW = Object.fromEntries(Object.entries(MODEL).map(([k, e]) => [k, e.value]));
const EVT = { kind: "evt", start: 12, clip_start: 12, end: 34, lines: [
  { event: "demo_002", order: 3, t: 14, end: 17.5, speaker: "Ilse" },
  { event: "demo_002", order: 4, t: 21, end: 24, speaker: "Bram" },
  { event: "demo_002", order: 5, t: 28, end: 31.5, speaker: "Ilse" },
] };
const ENTRIES = { summary: { brief: "Summary.", full: "Summary, in full." }, lines: [
  { event: "demo_002", order: 3, brief: "Three.", full: "Three, in full.", shots: [2] },
  { event: "demo_002", order: 4, brief: "Four.", full: "Four, in full.", shots: [3] },
] };
const MOVIE = { kind: "movie", start: 0, clip_start: 0, end: 12, lines: [
  { event: "demo_001", order: 1, t: 3, end: 6.2, speaker: "Ilse" },
  { event: "demo_001", order: 2, t: 7.5, end: 10, speaker: "Bram" },
] };
const GAPS = { summary: { brief: "Dusk.", full: "" }, lines: [
  { event: "demo_001", order: 1, brief: "x".repeat(78), full: "", at: 6.2, gap: 1.3, shots: [2] },
  { event: "demo_001", order: 2, brief: "The wheel stops.", full: "", at: 10, gap: 2, shots: [3] },
] };
const B = ev => plain(ev.map(e => `${e.at}:${e.kind}:${e.key}`));
const reading = (spans, key) => spans.find(s => s.source === "reading" && s.key === key);

test("schedule: boxes open at line times, close at the next line's start, the summary after line 1's voice", () => {
  const ev = LP.schedule(EVT, ENTRIES, SW);
  assert.deepStrictEqual(B(ev), [
    "2:open:demo_002:3", "5.5:voice-end:demo_002:3", "5.5:summary:summary", "9:close:demo_002:3",
    "9:open:demo_002:4", "12:voice-end:demo_002:4", "16:close:demo_002:4", "16:open:demo_002:5",
    "19.5:voice-end:demo_002:5", "22:close:demo_002:5",
  ]);
  assert.deepStrictEqual(plain(ev.filter(e => e.kind === "open").map(e => e.entry)), [true, true, false]);
});

test("schedule: 'before line 1' moves the summary to the start", () => {
  const ev = LP.schedule(EVT, ENTRIES, { ...SW, summary_when: "before line 1" });
  assert.equal(`${ev[0].at}:${ev[0].kind}`, "0:summary");
});

test("no lines: only the summary, at 0", () => {
  const room = { ...EVT, lines: [] };
  assert.deepStrictEqual(B(LP.schedule(room, ENTRIES, SW)), ["0:summary:summary"]);
  assert.equal(LP.openLine(room, 5), null);
  assert.equal(LP.inEffect(room, ENTRIES, 5), null);
});

test("inEffect: the latest entry at or before the open box; nothing before the first box", () => {
  assert.equal(LP.inEffect(EVT, ENTRIES, 1), null);
  assert.equal(LP.inEffect(EVT, ENTRIES, 3).brief, "Three.");
  assert.equal(LP.inEffect(EVT, ENTRIES, 17).key, "demo_002:4"); // line 5's box has no entry of its own
});

test("fTexts: brief, full, or brief then full", () => {
  const d = { brief: "B.", full: "F." };
  assert.deepStrictEqual(plain(LP.fTexts(d, SW)), ["B."]);
  assert.deepStrictEqual(plain(LP.fTexts(d, { ...SW, f_first_text: "full" })), ["F."]);
  assert.deepStrictEqual(plain(LP.fTexts(d, { ...SW, f_first_text: "brief then full" })), ["B.", "F."]);
});

test("simulate: a closing box cuts its line reading; with the switch off it runs on", () => {
  const on = reading(LP.simulate(EVT, ENTRIES, SW, 0.5), "demo_002:3"); // "Ilse" takes 8 s at 0.5 cps
  assert.equal(on.cut, true);
  assert.equal(on.to, 9);
  assert.equal(on.warn, true);
  const off = reading(LP.simulate(EVT, ENTRIES, { ...SW, window_close_stops_reading: false }, 0.5), "demo_002:3");
  assert.equal(off.cut, false);
  assert.ok(off.to > 9);
});

test("simulate: the summary is not cut on close, and a summary over a voice is marked", () => {
  const long = { ...ENTRIES, summary: { brief: "x".repeat(60), full: "" } };
  const s = LP.simulate(EVT, long, SW, 15).find(x => x.source === "summary"); // 5.5 s + 4 s runs into 9 s
  assert.equal(s.cut, false);
  assert.equal(s.overVoice, true);
  assert.equal(LP.simulate(EVT, ENTRIES, SW, 15).find(x => x.source === "summary").overVoice, false);
});

test("movie: the summary at the start, gap text at at; none with the switch off", () => {
  const ev = LP.schedule(MOVIE, GAPS, SW);
  assert.deepStrictEqual(plain(ev.map(e => e.kind)), ["summary", "gap", "gap-end", "gap", "gap-end"]);
  assert.equal(ev[1].at, 6.2);
  assert.ok(Math.abs(ev[2].at - 7.5) < 1e-9);
  const off = LP.schedule(MOVIE, GAPS, { ...SW, movie_gap_text_auto: false });
  assert.deepStrictEqual(plain(off.map(e => e.kind)), ["summary"]);
});

test("zero gap: gap text runs over the next voice", () => {
  const room = { kind: "movie", start: 0, clip_start: 0, end: 8, lines: [
    { event: "demo_009", order: 1, t: 2, end: 5, speaker: "Ilse" },
    { event: "demo_009", order: 2, t: 4.8, end: 8, speaker: "Ilse" },
  ] };
  const e = { summary: { brief: "", full: "" }, lines: [
    { event: "demo_009", order: 1, brief: "Short text.", full: "", at: 5, gap: 0, shots: [2] },
  ] };
  const s = LP.simulate(room, e, SW, 15).find(x => x.source === "gap");
  assert.equal(s.from, 5);
  assert.equal(s.overVoice, true);
  assert.equal(s.warn, true);
});

test("gapAt: the latest gap text started", () => {
  assert.equal(LP.gapAt(MOVIE, GAPS, 2), null);
  assert.equal(LP.gapAt(MOVIE, GAPS, 7).order, 1);
  assert.equal(LP.gapAt(MOVIE, GAPS, 11).order, 2);
});

// ADR 0056: the clip starts at the scene start snapped down to the proxy's 0.5 s grid, so clip time is source
// seconds minus clip_start; movie at/gap stay seconds from the scene start (start - clip_start later in the clip).
const near = (got, want) => assert.ok(Math.abs(got - want) < 1e-9, `${got} is not ${want}`);
test("off-grid start: clip seconds count from clip_start, scene-relative times shift by start - clip_start", () => {
  const evt = { kind: "evt", start: 12.3, clip_start: 12, end: 20, lines: [
    { event: "demo_002", order: 3, t: 15, end: 17, speaker: "Ilse" },
  ] };
  const ev = LP.schedule(evt, ENTRIES, SW);
  near(ev.find(e => e.kind === "open").at, 3);
  near(ev.find(e => e.kind === "voice-end").at, 5);
  near(ev.find(e => e.kind === "close").at, 8);
  near(LP.schedule(evt, ENTRIES, { ...SW, summary_when: "before line 1" })[0].at, 0.3);
  near(LP.schedule({ ...evt, lines: [] }, ENTRIES, SW)[0].at, 0.3);
  assert.equal(LP.openLine(evt, 2.9), null);
  assert.equal(LP.openLine(evt, 3).order, 3);
  assert.equal(LP.openLine(evt, 8.1), null); // past the scene's end (20 - 12)
  const v = LP.voiceSpans(evt)[0];
  near(v.from, 3);
  near(v.to, 5);
  const movie = { kind: "movie", start: 12.3, clip_start: 12, end: 20, lines: [] };
  const gaps = { summary: { brief: "Dusk.", full: "" }, lines: [
    { event: "demo_001", order: 1, brief: "The wheel stops.", full: "", at: 2, gap: 1, shots: [2] },
  ] };
  const mv = LP.schedule(movie, gaps, SW);
  assert.deepStrictEqual(plain(mv.map(e => e.kind)), ["summary", "gap", "gap-end"]);
  near(mv[0].at, 0.3);
  near(mv[1].at, 2.3);
  near(mv[2].at, 3.3);
  assert.equal(LP.gapAt(movie, gaps, 2.25), null);
  assert.equal(LP.gapAt(movie, gaps, 2.31).order, 1);
  near(LP.simulate(movie, gaps, SW, 15).find(s => s.source === "gap").from, 2.3);
});

test("entriesOf: corrections replace texts; at, gap and shots stay", () => {
  const doc = { summary: { brief: "a", full: "b" },
                lines: [{ event: "e", order: 1, brief: "c", full: "d", at: 1, gap: 2, shots: [4] }] };
  const fixed = { summary: { brief: "A", full: "B" }, lines: [{ event: "e", order: 1, brief: "C", full: "D" }] };
  assert.deepStrictEqual(plain(LP.entriesOf(doc, fixed)), { summary: { brief: "A", full: "B" },
    lines: [{ event: "e", order: 1, brief: "C", full: "D", shots: [4], at: 1, gap: 2 }] });
});

test("unplaced lines: the speaker and the line; without the table, say so", () => {
  assert.equal(LP.unplacedText({ text: "Leave it.", speaker: "Bram" }, true), "Bram: Leave it.");
  assert.equal(LP.unplacedText({ text: null, speaker: null }, false), "(script table not loaded)");
});

test("settingsText lists every open choice and marks the changed ones", () => {
  const t = LP.settingsText(MODEL, { ...SW, summary_mode: "interrupt" },
    { pacing: "wait", voice: "Stub voice", rate: 1, measured: "not measured" });
  assert.ok(t.includes("f_first_text = brief;"), t);
  assert.ok(t.includes("summary_mode = interrupt (default queue)"), t);
  assert.ok(t.includes("Pacing: wait at boxes."), t);
  assert.ok(!t.includes("voiced_name_every_box"), "decided values are not switches");
});

test("rateOf: characters over seconds; null with no samples", () => {
  assert.equal(LP.rateOf([{ chars: 30, seconds: 2 }, { chars: 12, seconds: 1 }]), 14);
  assert.equal(LP.rateOf([]), null);
});

// speechOf is the one step simulate() and listen.js's fire() share: what one schedule event adds to or cuts from
// the queue
test("speechOf: a box opening, a close, the summary and gap text, through the queue's say and cut", () => {
  const calls = [];
  const q = (sw, entries = ENTRIES) => ({
    sw, entries, named: new Set(), byKey: new Map(EVT.lines.map(l => [LP.keyOf(l), l])),
    say: (text, source, key) => calls.push(`say ${source} ${key} ${text}`),
    cut: list => calls.push(`cut ${list.join(",")}`),
  });
  const open = { at: 2, kind: "open", key: "demo_002:3", entry: true };
  const once = q({ ...SW, cue_order: "after the name", name_once_per_scene: true });
  assert.equal(LP.speechOf(open, once), true);
  assert.equal(LP.speechOf({ ...open, key: "demo_002:5", entry: false }, once), true); // Ilse again: no name
  assert.equal(LP.speechOf({ at: 9, kind: "close", key: "demo_002:3" },
    q({ ...SW, window_close_stops_descriptions: true })), true);
  assert.equal(LP.speechOf({ at: 0, kind: "summary", key: "summary" }, q({ ...SW, summary_mode: "interrupt" })), true);
  assert.equal(LP.speechOf({ at: 6.2, kind: "gap", key: "demo_001:2" }, q(SW, GAPS)), true);
  assert.equal(LP.speechOf({ at: 5.5, kind: "voice-end", key: "demo_002:3" }, q(SW)), false); // the room's to handle
  assert.deepStrictEqual(calls, [
    "say reading demo_002:3 Ilse", "say cue demo_002:3 ", "cut reading,description,summary",
    "cut reading,description,summary,gap,cue", "say summary summary Summary.", "say gap demo_001:2 The wheel stops.",
  ]);
});
