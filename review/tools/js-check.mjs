// The browser-side rules in Node (ADR 0055): pass2join.js against the golden files fleet_review/pass2rules.py and
// pass 2 share, listen-plan.js's unit checks, and editor-plan.js (the scene editor's rules). No npm packages.
//   node review/tools/js-check.mjs        (Node 22+; review/tests/test_js.py runs it under pytest)
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import * as DR from "./design-rules.mjs";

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
const SW_DEFAULT = Object.fromEntries(Object.entries(MODEL).map(([k, e]) => [k, e.value]));
// the tests below take placement "before the box" unless they say otherwise; the default is tested by name
const SW = { ...SW_DEFAULT, description_placement: "before the box" };
const AFTER = { ...SW, summary_when: "after line 1's voice" }; // the summary's old time, still a choice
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
  const ev = LP.schedule(EVT, ENTRIES, AFTER);
  assert.deepStrictEqual(B(ev.filter(e => e.kind !== "describe")), [
    "2:open:demo_002:3", "5.5:voice-end:demo_002:3", "5.5:summary:summary", "9:close:demo_002:3",
    "9:open:demo_002:4", "12:voice-end:demo_002:4", "16:close:demo_002:4", "16:open:demo_002:5",
    "19.5:voice-end:demo_002:5", "22:close:demo_002:5",
  ]);
  assert.deepStrictEqual(plain(ev.filter(e => e.kind === "open").map(e => e.entry)), [true, true, false]);
});

// ADR 0055 (amended 2026-12-04): where a box's description plays, one switch, three placements
const R2 = x => Math.round(x * 100) / 100;
const D = (ev, kinds) => plain(ev.filter(e => kinds.includes(e.kind)).map(e => `${R2(e.at)}:${e.kind}:${e.key}`));
test("description placement: the default is on demand (F), decided", () => {
  assert.equal(MODEL.description_placement.value, "on demand (F)");
  assert.equal(MODEL.description_placement.decided, true);
  assert.equal(SW_DEFAULT.description_placement, "on demand (F)");
  assert.ok(MODEL.description_placement.choices.includes("before the box"));
});

test("on demand: no description event, the cue still plays as a box with a description opens, F reads it, A does not hold", () => {
  const SW = SW_DEFAULT;
  const ev = LP.schedule(EVT, ENTRIES, SW);
  assert.deepStrictEqual(D(ev, ["describe", "gap"]), []);
  assert.equal(ev.filter(e => e.kind === "open").length, 3);
  const calls = [];
  const open = ev.find(e => e.kind === "open" && e.key === "demo_002:3");
  LP.speechOf(open, { sw: SW, entries: ENTRIES, named: new Set(), byKey: new Map(EVT.lines.map(l => [LP.keyOf(l), l])),
    cut() {}, say: (text, source) => calls.push(source) });
  assert.deepStrictEqual(calls, ["cue", "reading"]);
  const sim = LP.simulate(EVT, ENTRIES, SW, 15);
  assert.ok(!sim.some(s => s.source === "description" || s.source === "gap"));
  assert.ok(sim.some(s => s.source === "cue"));
  assert.equal(LP.holdOnA(SW, ENTRIES, EVT.lines[0], EVT.lines[1]), null);
  assert.equal(LP.inEffect(EVT, ENTRIES, 22).brief, "Four."); // F at box 4 reads its description
});

test("schedule, before the box: each description at its box's start less the lead, held there", () => {
  const ev = LP.schedule(EVT, ENTRIES, SW);
  assert.deepStrictEqual(D(ev, ["describe", "gap"]), ["1.7:describe:demo_002:3", "8.7:describe:demo_002:4"]);
  assert.equal(ev.find(e => e.kind === "describe").cue, true);
});

test("schedule, reading pause: the description at the previous voice's end (the first at the start)", () => {
  const ev = LP.schedule(EVT, ENTRIES, { ...SW, description_placement: "reading pause" });
  assert.deepStrictEqual(D(ev, ["describe", "gap"]), ["0:gap:demo_002:3", "5.5:gap:demo_002:4"]);
});

test("schedule, after the box: each description at the next box's start less the lead; the last at its voice end", () => {
  const ev = LP.schedule(EVT, ENTRIES, { ...SW, description_placement: "after the box" });
  assert.deepStrictEqual(D(ev, ["describe", "gap"]), ["8.7:describe:demo_002:3", "15.7:describe:demo_002:4"]);
  const last = { ...ENTRIES, lines: [...ENTRIES.lines, { event: "demo_002", order: 5, brief: "Five.", full: "", shots: [4] }] };
  const l = LP.schedule(EVT, last, { ...SW, description_placement: "after the box" }).filter(e => e.kind === "describe");
  assert.equal(R2(l[2].at), 19.5);
  assert.equal(l[0].cue, false);
});

test("schedule: a box with no entry gets no description event, in any placement", () => {
  for (const p of MODEL.description_placement.choices) {
    const ev = LP.schedule(EVT, { ...ENTRIES, lines: [] }, { ...SW, description_placement: p });
    assert.deepStrictEqual(D(ev, ["describe", "gap"]), [], p);
  }
});

test("readingText: no speaker name, nothing is said (never 'line N')", () => {
  assert.equal(LP.readingText({ order: 3, speaker: "Ilse" }), "Ilse");
  assert.equal(LP.readingText({ order: 3 }), "");
  assert.equal(LP.readingText({ order: 3, speaker: null }), "");
});

test("speechOf, a box opening with no name says nothing but keeps its cue", () => {
  const calls = [];
  const nameless = { ...EVT, lines: EVT.lines.map(({ speaker, ...l }) => l) };
  const q = { sw: { ...SW, description_placement: "reading pause" }, entries: ENTRIES, named: new Set(),
    byKey: new Map(nameless.lines.map(l => [LP.keyOf(l), l])),
    say: (text, source, key) => { if (source === "cue" || text) calls.push(`${source} ${key} [${text}]`); } }; // say drops empty text, as the real one
  q.cut = () => {};
  LP.speechOf({ at: 2, kind: "open", key: "demo_002:3", entry: true }, q);
  assert.deepStrictEqual(calls, ["cue demo_002:3 []"]);
});

test("speechOf, describe: the cue then the description, held; none of the cue when it is off or already played", () => {
  const calls = [];
  const q = sw => ({ sw, entries: ENTRIES, named: new Set(), byKey: new Map(), cut: () => {},
    say: (text, source, key, hold) => calls.push(`${source} ${key} [${text}]${hold ? " hold" : ""}`) });
  const before = { at: 1.7, kind: "describe", key: "demo_002:3", cue: true };
  assert.equal(LP.speechOf(before, q(SW)), true);
  assert.equal(LP.speechOf(before, q({ ...SW, cue_sound: "off" })), true);
  assert.equal(LP.speechOf({ ...before, cue: false }, q(SW)), true);
  assert.deepStrictEqual(calls, ["cue demo_002:3 []", "description demo_002:3 [Three.] hold",
    "description demo_002:3 [Three.] hold", "description demo_002:3 [Three.] hold"]);
  // a box opening: before the box the cue already played ahead of the description, so none at the open
  calls.length = 0;
  const open = { at: 2, kind: "open", key: "demo_002:3", entry: true };
  const eq = sw => ({ ...q(sw), byKey: new Map(EVT.lines.map(l => [LP.keyOf(l), l])) });
  LP.speechOf(open, eq(SW));
  assert.deepStrictEqual(calls, ["reading demo_002:3 [Ilse]"]);
  calls.length = 0;
  LP.speechOf(open, eq({ ...SW, description_placement: "after the box" }));
  assert.deepStrictEqual(calls, ["cue demo_002:3 []", "reading demo_002:3 [Ilse]"]);
});

test("holdOnA: before the box, A on box N-1 speaks box N's description; after the box, box N's own", () => {
  const [l3, l4, l5] = EVT.lines;
  const cue = sw => ({ ...SW, ...sw });
  assert.deepStrictEqual(plain(LP.holdOnA(cue({}), ENTRIES, l3, l4)), { key: "demo_002:4", cue: true, text: "Four." });
  assert.deepStrictEqual(plain(LP.holdOnA(cue({}), ENTRIES, null, l3)), { key: "demo_002:3", cue: true, text: "Three." });
  assert.equal(LP.holdOnA(cue({}), ENTRIES, l4, l5), null); // box 5 has no entry
  assert.equal(LP.holdOnA(cue({}), ENTRIES, l4, null), null);
  const after = cue({ description_placement: "after the box" });
  assert.deepStrictEqual(plain(LP.holdOnA(after, ENTRIES, l4, l5)), { key: "demo_002:4", cue: false, text: "Four." });
  assert.deepStrictEqual(plain(LP.holdOnA(after, ENTRIES, l4, null)), { key: "demo_002:4", cue: false, text: "Four." });
  assert.equal(LP.holdOnA(after, ENTRIES, null, l3), null);
  assert.equal(LP.holdOnA(cue({ description_placement: "reading pause" }), ENTRIES, l3, l4), null);
  // a description already played in this pass is not held again
  assert.equal(LP.holdOnA(cue({}), ENTRIES, l3, l4, new Set(["demo_002:4"])), null);
  assert.deepStrictEqual(plain(LP.holdOnA(cue({}), ENTRIES, l3, l4, new Set(["demo_002:3"]))),
    { key: "demo_002:4", cue: true, text: "Four." });
});

test("simulate: a held description is not marked as over a voice; a reading-pause one that runs over is", () => {
  const long = { ...ENTRIES, lines: [{ event: "demo_002", order: 4, brief: "x".repeat(150), full: "", shots: [3] }] };
  const held = LP.simulate(EVT, long, SW, 15).find(s => s.source === "description");
  assert.equal(held.overVoice, false); // 10 s from 8.7: the video waits for it
  const pause = LP.simulate(EVT, long, { ...AFTER, description_placement: "reading pause" }, 15).find(s => s.source === "gap");
  assert.ok(pause.from >= 5.5 && pause.from < 6.5, pause.from); // after the summary queued at the same time
  assert.equal(pause.overVoice, true); // 10 s from about 6 s runs into line 4 (9 s)
});

test("simulate: the clock stops during a held description, so later events shift by its length", () => {
  const room = { kind: "evt", start: 0, clip_start: 0, end: 20, lines: [
    { event: "e", order: 1, t: 1, end: 4, speaker: "A" }, { event: "e", order: 2, t: 5, end: 8, speaker: "B" },
    { event: "e", order: 3, t: 9, end: 12, speaker: "C" },
  ] };
  const ent = { summary: { brief: "", full: "" }, lines: [{ event: "e", order: 2, brief: "x".repeat(90), full: "" }] };
  const spans = LP.simulate(room, ent, SW, 15);
  const d = spans.find(s => s.source === "description"), r = spans.find(s => s.source === "reading" && s.key === "e:2");
  assert.ok(Math.abs(d.to - d.from - 6) < 1e-9, `${d.to - d.from}`);
  assert.ok(r && !r.cut, "box 2's name is not cut by the close");
  assert.ok(r.from >= d.to, `${r.from} vs ${d.to}`);
  assert.ok(r.from < d.to + 0.5, "the box opens right after the description, 0.3 s lead at most");
  assert.ok(r.to - r.from > 0);
});

test("schedule: 'before line 1' moves the summary to the start", () => {
  const ev = LP.schedule(EVT, ENTRIES, { ...SW, summary_when: "before line 1", summary_delay_s: 0 });
  assert.equal(`${ev[0].at}:${ev[0].kind}`, "0:summary");
});

// maintainer, 2026-12-04 (#123): the summary is the scene's orientation, before the first voice (ADR 0066); after
// line 1's voice it cut into the first box
test("summary: the default is before line 1, decided", () => {
  assert.equal(MODEL.summary_when.value, "before line 1");
  assert.equal(MODEL.summary_when.decided, true);
});

// maintainer, 2026-12-04: a few tenths past the scene's start, so the fade from black ends and a player with some
// sight sees the scene as the summary begins
test("summary: it starts summary_delay_s into the scene, never after line 1 opens", () => {
  assert.equal(MODEL.summary_delay_s.value, 0.5);
  const first = (room, sw) => LP.schedule(room, ENTRIES, sw).find(e => e.kind === "summary").at;
  assert.equal(first(EVT, SW), 0.5);
  assert.equal(first(EVT, { ...SW, summary_delay_s: 0 }), 0);
  assert.equal(first(EVT, { ...SW, summary_delay_s: 9 }), 2); // clamped to line 1's start (14 - 12)
  assert.equal(first(EVT, AFTER), 5.5); // after line 1's voice: the delay does not apply
});

test("summary: before line 1 the video waits for it, so it never runs over line 1's voice", () => {
  assert.equal(LP.schedule(EVT, ENTRIES, SW).find(e => e.kind === "summary").hold, true);
  assert.notEqual(LP.schedule(EVT, ENTRIES, AFTER).find(e => e.kind === "summary").hold, true);
  const long = { ...NO_LINES, summary: { brief: "x".repeat(60), full: "" } }; // 4 s at 15 cps; line 1 at 2 s
  const spans = LP.simulate(EVT, long, SW, 15);
  const s = spans.find(x => x.source === "summary"), r = reading(spans, "demo_002:3");
  assert.equal(s.overVoice, false);
  assert.ok(r.from >= s.to, `${r.from} vs ${s.to}`); // line 1's box opens after the summary ends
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

const NO_LINES = { summary: ENTRIES.summary, lines: [] }; // the summary only: no description in the way
test("simulate: a closing box cuts its line reading; with the switch off it runs on", () => {
  const on = reading(LP.simulate(EVT, NO_LINES, AFTER, 0.5), "demo_002:3"); // "Ilse" takes 8 s at 0.5 cps
  assert.equal(on.cut, true);
  assert.equal(on.to, 9);
  assert.equal(on.warn, true);
  const off = reading(LP.simulate(EVT, NO_LINES, { ...AFTER, window_close_stops_reading: false }, 0.5), "demo_002:3");
  assert.equal(off.cut, false);
  assert.ok(off.to > 9);
});

test("simulate: the summary is not cut on close, and a summary over a voice is marked", () => {
  const long = { ...NO_LINES, summary: { brief: "x".repeat(60), full: "" } };
  const s = LP.simulate(EVT, long, AFTER, 15).find(x => x.source === "summary"); // 5.5 s + 4 s runs into 9 s
  assert.equal(s.cut, false);
  assert.equal(s.overVoice, true);
  assert.equal(LP.simulate(EVT, NO_LINES, AFTER, 15).find(x => x.source === "summary").overVoice, false);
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
  near(LP.schedule(evt, ENTRIES, { ...SW, summary_when: "before line 1", summary_delay_s: 0 })[0].at, 0.3);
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
  assert.ok(!t.includes("name_once_per_scene"), "decided values are not switches");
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
  const once = q({ ...SW, cue_order: "after the name", description_placement: "reading pause" });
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

// mod #1408 (maintainer, 2026-12-04): voiced scene, each speaker named the first time they talk; unvoiced scene, named
// only when the speaker changes; the box closing between lines is not a speaker change
test("speaker names: voiced once per speaker per scene, unvoiced on a change, every box on request", () => {
  const run = (who, voiced, over = {}) => {
    const lines = who.map((s, i) => ({ event: "e", order: i + 1, t: i * 5, end: i * 5 + 3, speaker: s, voiced }));
    const named = new Set(), said = [];
    const q = {
      sw: { ...SW_DEFAULT, ...over }, entries: ENTRIES, named, byKey: new Map(lines.map(l => [LP.keyOf(l), l])),
      say: (text, source) => { if (source === "reading") said.push(text); }, cut: () => {},
    };
    for (const l of lines) {
      LP.speechOf({ at: l.t, kind: "open", key: LP.keyOf(l) }, q);
      LP.speechOf({ at: l.end, kind: "close", key: LP.keyOf(l) }, q); // a close is not a speaker change
    }
    return said;
  };
  assert.deepStrictEqual(run(["A", "B", "A"], true), ["A", "B"]);
  assert.deepStrictEqual(run(["A", "A", "B", "A"], false), ["A", "B", "A"]);
  assert.deepStrictEqual(run(["A", "B", "A"], true, { voiced_name_every_box: true }), ["A", "B", "A"]);
  assert.deepStrictEqual(run(["A", "A", "B", "A"], false, { voiced_name_every_box: true }), ["A", "A", "B", "A"]);
});

// typed entries (spec 2026-12-04 section 9; ADR 0066): the room speaks pass2-v2 entries by importance
const ROOM = { kind: "evt", clip_start: 0, start: 0, end: 15,
  lines: [{ event: "demo_002", order: 3, t: 2, end: 4 }, { event: "demo_002", order: 4, t: 11, end: 13 }] };
const TYPED = [
  { id: "orientation", seq: 1, type: "orientation", importance: "essential", brief: "Morning.", full: "Morning in a square.", shots: [1] },
  { id: "box:demo_002:3", seq: 2, type: "box", importance: "essential", key: "demo_002:3", brief: "A satchel.", full: "A satchel on the cobbles.", shots: [2] },
  { id: "silent:1", seq: 3, type: "silent", importance: "detail", after: "demo_002:3", offset: 0, room: 2.5, brief: "Pigeons.", full: "Pigeons circle.", shots: [3] },
];
const SWT = { verbosity: "essential", essential_plays_held: true, summary_when: "before line 1" };

test("typed: the orientation plays before the first voice, at the scene start", () => {
  const ev = plain(LP.scheduleTyped(ROOM, TYPED, SWT));
  assert.deepStrictEqual(ev.find(e => e.key === "orientation"), { at: 0, kind: "summary", key: "orientation" });
});

test("typed: the orientation honours summary_delay_s, never past line 1, and the video holds for it", () => {
  const sw = { ...SW_DEFAULT, verbosity: "essential" };
  assert.equal(sw.summary_when, "before line 1");
  assert.equal(plain(LP.scheduleTyped(ROOM, TYPED, sw)).find(e => e.key === "orientation").at, 0.5);
  const early = { ...ROOM, lines: [{ event: "demo_002", order: 3, t: 0.2, end: 1 }] };
  assert.equal(plain(LP.scheduleTyped(early, TYPED, sw)).find(e => e.key === "orientation").at, 0.2);
  const said = [];
  const entries = LP.entriesFromTyped(TYPED);
  const q = { sw, entries, byKey: new Map(), named: new Set(), say: (...a) => said.push(a), cut() {} };
  LP.speechOf({ at: 0.5, kind: "summary", key: "orientation" }, { ...q, byKey: new Map(ROOM.lines.map(l => [LP.keyOf(l), l])) });
  assert.deepStrictEqual(plain(said), [["Morning.", "summary", "orientation", true]]);
});

test("typed: an essential box plays held at its voice end; a detail silent only cues at verbosity essential", () => {
  const ev = plain(LP.scheduleTyped(ROOM, TYPED, SWT));
  assert.deepStrictEqual(ev.find(e => e.key === "box:demo_002:3"), { at: 4, kind: "describe", key: "box:demo_002:3", cue: true });
  assert.equal(LP.audible(TYPED[2], SWT), "cue");
  assert.equal(LP.audible(TYPED[2], { ...SWT, verbosity: "every" }), "auto");
  assert.equal(LP.audible(TYPED[1], { ...SWT, verbosity: "off" }), "none");
});

test("typed: an evt silent entry starts at its anchor's voice end plus its offset and ends after its room", () => {
  const ev = plain(LP.scheduleTyped(ROOM, TYPED, { ...SWT, verbosity: "every" }));
  assert.deepStrictEqual(ev.filter(e => e.key === "silent:1").map(e => [e.kind, e.at]), [["gap", 4], ["gap-end", 6.5]]);
});

test("typed: verbosity full speaks each entry's full text (brief when full is empty); every speaks the brief", () => {
  const said = sw => {
    const out = [], entries = LP.entriesFromTyped([...TYPED, { id: "box:demo_002:4", seq: 4, type: "box", key: "demo_002:4", importance: "detail", brief: "Brief only.", full: "", shots: [] }]);
    const q = { sw, entries, byKey: new Map(ROOM.lines.map(l => [LP.keyOf(l), l])), named: new Set(), say: (...a) => out.push(a[0]), cut() {} };
    LP.speechOf({ at: 0, kind: "summary", key: "orientation" }, q);
    LP.speechOf({ at: 4, kind: "describe", key: "box:demo_002:3", cue: false }, q);
    LP.speechOf({ at: 4, kind: "describe", key: "box:demo_002:4", cue: false }, q);
    LP.speechOf({ at: 4, kind: "gap", key: "silent:1" }, q);
    return out;
  };
  assert.deepStrictEqual(plain(said({ ...SWT, verbosity: "full" })),
    ["Morning in a square.", "A satchel on the cobbles.", "Brief only.", "Pigeons circle."]);
  assert.deepStrictEqual(plain(said({ ...SWT, verbosity: "every" })), ["Morning.", "A satchel.", "Brief only.", "Pigeons."]);
  assert.equal(LP.audible(TYPED[2], { ...SWT, verbosity: "full" }), "auto");
});

test("typed: an essential box with essential_plays_held off gets the cue at its opening, not silence", () => {
  const sw = { ...SWT, essential_plays_held: false };
  const ev = plain(LP.scheduleTyped(ROOM, TYPED, sw));
  assert.equal(ev.some(e => e.kind === "describe" && e.key === "box:demo_002:3"), false);
  const open = ev.find(e => e.kind === "open" && e.key === "demo_002:3");
  assert.ok(open && open.entry, "the box opens with the cue");
  const held = plain(LP.scheduleTyped(ROOM, TYPED, SWT)).find(e => e.kind === "open" && e.key === "demo_002:3");
  assert.ok(!held.entry, "held: the description plays at the voice end instead, no cue at the opening");
});

test("typed: history steps by seq", () => {
  assert.deepStrictEqual(plain(LP.historyOf([TYPED[2], TYPED[0], TYPED[1]]).map(e => e.seq)), [1, 2, 3]);
});

test("typed: typedOf takes texts from the corrections and keeps the code's anchors", () => {
  const doc = { entries: [{ id: "box:demo_002:3", seq: 1, type: "box", event: "demo_002", order: 3, importance: null, brief: "a", full: "b" }] };
  const got = plain(LP.typedOf(doc, { entries: [{ id: "box:demo_002:3", brief: "x", full: "y", importance: "essential" }] }));
  assert.deepStrictEqual([got[0].key, got[0].brief, got[0].importance, got[0].order], ["demo_002:3", "x", "essential", 3]);
});

test("typed: a movie's recap is read by F once the clock is past the end, and entryOf finds typed entries by id", () => {
  const e = LP.entriesFromTyped([{ id: "recap", seq: 2, type: "recap", importance: "detail", brief: "R.", full: "Rr." },
    { id: "box:demo_002:3", seq: 1, type: "box", key: "demo_002:3", brief: "B.", full: "Bb." }]);
  assert.equal(LP.entryOf(e, "recap").brief, "R.");
  assert.equal(LP.entryOf(e, "demo_002:3").brief, "B.");
  assert.equal(LP.recapAfter({ kind: "movie", clip_start: 0, end: 12 }, e, 13).brief, "R.");
  assert.equal(LP.recapAfter({ kind: "movie", clip_start: 0, end: 12 }, e, 5), null);
});

test("guard: scaffolding in a spoken string is caught; a box of letters is not; ??? only when the box shows it", () => {
  const pats = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "scaffolding.json"), "utf8")).patterns;
  assert.deepStrictEqual(plain(LP.guard("As in line 12.", pats, [])), ["line-number"]);
  assert.deepStrictEqual(plain(LP.guard("A box of letters.", pats, [])), []);
  assert.deepStrictEqual(plain(LP.guard("A sign reads ???.", pats, ["???"])), []);
  assert.deepStrictEqual(plain(LP.guard("A sign reads ???.", pats, [])), ["placeholder"]);
});

test("guard: the shared golden cases give the same codes as the Python validator's", () => {
  const pats = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "scaffolding.json"), "utf8")).patterns;
  const cases = JSON.parse(readFileSync(join(GOLDEN, "..", "pass2v2", "guard-scaffolding.json"), "utf8")).cases;
  assert.ok(cases.length >= 12);
  const allowed = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "scaffolding.json"), "utf8")).allowed_tokens;
  for (const c of cases) assert.deepStrictEqual(plain(LP.guard(c.text, pats, c.marks, allowed)), [...c.codes].sort(), c.name);
});

test("hero token: the room speaks the stand-in word, never the raw token", () => {
  const fb = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "scaffolding.json"), "utf8")).token_fallbacks;
  assert.deepStrictEqual(plain(fb), { "<HERO_NAME>": "the protagonist" });
  assert.equal(LP.standIn("<HERO_NAME> runs.", fb), "The protagonist runs.");
  assert.equal(LP.standIn("Then <HERO_NAME>'s sword glints.", fb), "Then the protagonist's sword glints.");
  assert.equal(LP.standIn("It ends. <HERO_NAME> waits!", fb), "It ends. The protagonist waits!");
  assert.equal(LP.standIn("Did <HERO_NAME> win? <HERO_NAME> did.", fb), "Did the protagonist win? The protagonist did.");
  assert.equal(LP.standIn("<HERO_NAME> and <HERO_NAME>'s sword.", fb), "The protagonist and the protagonist's sword.");
  assert.equal(LP.standIn("<hero_name> waits.", fb), "<hero_name> waits.");
  assert.equal(LP.standIn("No token here.", fb), "No token here.");
});

// bible-plan.js: the story-bible page's choices (task 13g), pure over the data the page embeds
const BP = load("bible-plan.js").BiblePlan;
// (speakerFrames and its test went with the evidence column: the card's one frames grid replaced it, spec 2026-12-05)

test("bible: split collects the ticked scenes and refuses none or all", () => {
  const groups = [{ scene: "s1", ticked: false }, { scene: "s2", ticked: true }, { scene: "s3", ticked: true }];
  assert.deepStrictEqual(plain(BP.tickedScenes(groups)), ["s2", "s3"]);
  assert.equal(BP.splitProblem(["s2", "s3"], 3), null);
  assert.equal(BP.splitProblem([], 3), "Mark Splits off on the scenes to move first.");
  assert.match(BP.splitProblem(["s1", "s2", "s3"], 3), /all/);
});

test("bible: a card's unsaved fields are the ones that differ from the saved values", () => {
  const saved = { label: "a guard", full: "Tall.", speaker: "" };
  assert.deepStrictEqual(plain(BP.unsavedFields(saved, { ...saved })), []);
  assert.deepStrictEqual(plain(BP.unsavedFields(saved, { ...saved, label: "the tallest guard" })), ["label"]);
  assert.deepStrictEqual(plain(BP.unsavedFields(saved, { label: "a guard", full: "Short.", speaker: "tam" })), ["full", "speaker"]);
  assert.deepStrictEqual(plain(BP.unsavedFields({ label: "x" }, { label: "x", full: "", speaker: null })), []); // missing = empty
});

test("bible: a whole-page action is refused while a card has unsaved changes, naming it", () => {
  assert.equal(BP.reloadProblem([]), null);
  assert.match(BP.reloadProblem(["char-03"]), /^char-03 has unsaved changes: Save it first$/);
  assert.match(BP.reloadProblem(["char-01", "char-03"]), /^char-01, char-03 have unsaved changes: Save them first$/);
});

test("bible: merge choices are the other entities of the same kind, never the entity itself", () => {
  const ents = [
    { id: "char-01", kind: "character", label: "a", thumb: "/x1" },
    { id: "char-02", kind: "character", label: "b", thumb: null },
    { id: "place-01", kind: "place", label: "c", thumb: "/x3" },
  ];
  assert.deepStrictEqual(plain(BP.mergeChoices(ents, "char-01")), [{ id: "char-02", label: "b", thumb: null }]);
  assert.deepStrictEqual(plain(BP.mergeChoices(ents, "place-01")), []);
});

test("bible: a clicked frame plays its shot, or its line from a little before; the file starts on the 0.5 s grid", () => {
  assert.deepStrictEqual(plain(BP.clipOf(15, 20.25, 0)), { from: 15, to: 20.25 }); // a shot: start to next start
  assert.deepStrictEqual(plain(BP.clipOf(12.3, 13, 2)), { from: 10, to: 13 }); // a line: 2 s before, snapped down
  assert.deepStrictEqual(plain(BP.clipOf(0.7, 2, 2)), { from: 0, to: 2 }); // never before 0
  assert.deepStrictEqual(plain(BP.clipOf(5, null, 0)), { from: 5, to: 5 + BP.NO_END }); // no known end: a few seconds
  assert.deepStrictEqual(plain(BP.clipOf(100, 500, 0)), { from: 100, to: 100 + BP.MAX_CLIP }); // capped
  assert.equal(BP.clipUrl("ch1-s002", { from: 10, to: 13 }), "/media/ch1-s002/preview?from=10.000&to=13.000");
});

test("bible: a linked speaker's role pre-fills an untouched label, never a typed one", () => {
  const role = { suggest: "the aged lord", locked: null }, none = { suggest: null, locked: null };
  // untouched (the draft's label): the role fills it, still editable
  assert.deepStrictEqual(plain(BP.labelChoice(role, "the courier", "the courier", null, null)),
    { label: "the aged lord", readOnly: false, last: "the aged lord", kept: null });
  // a previous suggestion counts as untouched: another role replaces it
  assert.equal(BP.labelChoice({ suggest: "the scout", locked: null }, "the aged lord", "the courier", "the aged lord", null).label,
    "the scout");
  // typed by the maintainer: kept
  assert.deepStrictEqual(plain(BP.labelChoice(role, "the tall man", "the courier", null, null)),
    { label: "the tall man", readOnly: false, last: null, kept: null });
  assert.equal(BP.labelChoice(role, "the tall man", "the courier", "the scout", null).label, "the tall man");
  // no usable box, or (none): an untouched suggestion goes back to the draft's label; anything else stays
  assert.equal(BP.labelChoice(none, "the aged lord", "the courier", "the aged lord", null).label, "the courier");
  assert.equal(BP.labelChoice(null, "the aged lord", "the courier", "the aged lord", null).label, "the courier");
  assert.equal(BP.labelChoice(null, "the tall man", "the courier", "the aged lord", null).label, "the tall man");
});

test("bible: the protagonist locks the label to the fallback; unlinking restores the label before", () => {
  const hero = { suggest: null, locked: "the protagonist" };
  const on = plain(BP.labelChoice(hero, "the tall man", "the courier", null, null));
  assert.deepStrictEqual(on, { label: "the protagonist", readOnly: true, last: null, kept: "the tall man" });
  const off = plain(BP.labelChoice(null, on.label, "the courier", on.last, on.kept));
  assert.deepStrictEqual(off, { label: "the tall man", readOnly: false, last: null, kept: null });
  // straight from the protagonist to a role: the label before the lock decides whether the role may fill it
  assert.equal(BP.labelChoice({ suggest: "the scout", locked: null }, "the protagonist", "the courier", null, "the courier").label,
    "the scout");
  assert.equal(BP.labelChoice({ suggest: "the scout", locked: null }, "the protagonist", "the courier", null, "the tall man").label,
    "the tall man");
  // loaded already linked (the label is the fallback): unlinking gives the draft's label back
  const loaded = plain(BP.labelChoice(hero, "the protagonist", "the courier", null, null));
  assert.equal(loaded.kept, "the courier");
  assert.equal(BP.labelChoice(null, loaded.label, "the courier", null, loaded.kept).label, "the courier");
});

test("bible: a character is done only when every frame is answered, hidden ones too", () => {
  const e = { label: "x", full: "y", frames: Array.from({ length: 12 }, (_, i) => ({ scene: "a", shot: i + 1, picked: true })) };
  const eight = Object.fromEntries(e.frames.slice(0, 8).map(f => [BP.key(f.scene, f.shot), "keep"]));
  assert.equal(BP.doneOf(e, eight, false), false);
  const all = Object.fromEntries(e.frames.map(f => [BP.key(f.scene, f.shot), "drop"]));
  assert.equal(BP.doneOf(e, all, false), true);
  assert.equal(BP.doneOf(e, all, true), false);
  assert.equal(BP.doneOf({ ...e, needs_place: true }, all, false), false);
  assert.equal(BP.doneOf({ label: "x", full: "y", frames: [] }, {}, false), true);
  assert.equal(BP.doneOf({ label: "x", full: " ", frames: [] }, {}, false), false);
});
test("bible: tile state shows the suggestion only before an answer, nothing pressed", () => {
  assert.deepEqual(plain(BP.tileState({ picked: true }, undefined, false)),
    { m: "", pressed: null, hint: "Suggested: keep", suggested: "Suggested: keep", split: false, canSplit: true });
  // answered: nothing suggested, but the hint's text stays (unseen) so the row keeps its layout
  assert.deepEqual(plain(BP.tileState({ picked: false }, "keep", false)),
    { m: "keep", pressed: "keep", hint: "Suggested: drop", suggested: "", split: false, canSplit: false });
  assert.equal(BP.tileState({ picked: true }, "drop", true).split, true);
});
test("bible: keep the rest answers every unanswered frame with its suggestion", () => {
  const e = { frames: [{ scene: "a", shot: 1, picked: true }, { scene: "a", shot: 2, picked: false }, { scene: "b", shot: 1, picked: true, shown: false }] };
  assert.deepEqual(plain(BP.restAnswers(e, { "a:1": "drop" })), { "a:2": "drop", "b:1": "keep" });
});
test("bible: first to mark, row reasons, card state, confirm and labels", () => {
  assert.equal(BP.firstToMark([{ id: "a", done: true }, { id: "b", done: false }]), "b");
  assert.equal(BP.firstToMark([{ id: "a", done: true }]), "a");
  assert.equal(BP.firstToMark([]), null);
  const e = { label: "x", full: "y", frames: [{ scene: "a", shot: 1 }, { scene: "a", shot: 2 }] };
  assert.equal(BP.rowReason(e, {}, false), "2 frames to mark");
  assert.equal(BP.rowReason(e, { "a:1": "keep" }, false), "1 frame to mark");
  assert.equal(BP.rowReason(e, {}, true), "not saved");
  assert.equal(BP.rowReason({ ...e, needs_place: true }, {}, true), "needs placing");
  assert.equal(BP.rowReason({ label: "", full: "y", frames: [] }, {}, false), "needs a label and a description");
  assert.equal(BP.rowReason({ label: "x", full: "y", frames: [] }, {}, false), "");
  assert.deepEqual(plain(BP.cardState({ ...e, moved: true }, {}, false)), { kind: "stale", text: "placed again" });
  assert.deepEqual(plain(BP.cardState(e, { "a:1": "keep", "a:2": "drop" }, false)), { kind: "ok", text: "done" });
  assert.deepEqual(plain(BP.cardState(e, {}, false)), { kind: "todo", text: "to mark" });
  assert.deepEqual(plain(BP.confirmState({ disabled: true, why: "No script table." }, 3)), { disabled: true, why: "No script table." });
  assert.deepEqual(plain(BP.confirmState({ disabled: false, why: "" }, 1)), { disabled: true, why: "1 character still to mark" });
  assert.deepEqual(plain(BP.confirmState({ disabled: false, why: "" }, 19)), { disabled: true, why: "19 characters still to mark" });
  assert.deepEqual(plain(BP.confirmState({ disabled: false, why: "" }, 0)), { disabled: false, why: "" });
  assert.equal(BP.progressLine(12, 31), "12 of 31 characters done");
  assert.equal(BP.moreLabel(4), "Show 4 more");
  assert.equal(BP.restLabel(8), "Keep the rest as suggested (8)");
  assert.equal(BP.splitLabel(1), "Split off 1 scene");
  assert.equal(BP.splitLabel(2), "Split off 2 scenes");
  assert.equal(BP.matches({ shown: "Wren", label: "the courier" }, " COUR "), true);
  assert.equal(BP.matches({ shown: "Wren", label: "the courier" }, "char-01"), false);
  assert.equal(BP.matches({ shown: "Wren", label: "x" }, ""), true);
  assert.deepEqual(plain(BP.unanswered(e, { "a:1": "keep" }).map(f => f.shot)), [2]);
});

test("bible: Keep the rest leaves a frame whose answer is in flight to that answer", () => {
  const e = { frames: [{ scene: "a", shot: 1, picked: true }, { scene: "a", shot: 2, picked: false }, { scene: "a", shot: 3, picked: true }] };
  assert.deepEqual(plain(BP.restAnswers(e, {}, ["a:2"])), { "a:1": "keep", "a:3": "keep" });
  assert.deepEqual(plain(BP.restAnswers(e, { "a:1": "drop" })), { "a:2": "drop", "a:3": "keep" });
});

test("bible: Keep the rest's N leaves out a frame whose answer is in flight, as the post does", () => {
  const e = { frames: [{ scene: "a", shot: 1, picked: true }, { scene: "a", shot: 2, picked: false }, { scene: "a", shot: 3, picked: true }] };
  assert.equal(BP.restCount(e, {}, ["a:2"]), 2);
  assert.equal(BP.restCount(e, { "a:1": "keep" }, ["a:2"]), 1);
  assert.equal(BP.restCount(e, {}, ["a:1", "a:2", "a:3"]), 0);
});
test("bible: a reply that recorded nothing offers no Undo", () => {
  assert.equal(BP.undoable({ recorded: [] }), false);
  assert.equal(BP.undoable({ recorded: [7, 8] }), true);
  assert.equal(BP.undoable(null), false);
});
test("bible: the header's meta line follows the pick", () => {
  assert.equal(BP.metaLine("character", [["d1-s001", 1]]), "1 shot in 1 scene");
  assert.equal(BP.metaLine("character", [["a", 1], ["a", 2], ["b", 4]]), "3 shots in 2 scenes");
  assert.equal(BP.metaLine("character", []), "0 shots in 0 scenes");
  assert.equal(BP.metaLine("place", [["a", 1], ["b", 2]]), "place · 2 shots in 2 scenes");
});
test("bible: a Splits off tick on a scene with no picked shot left is dropped", () => {
  assert.deepEqual(plain(BP.liveTicks(new Set(["a", "b"]), [["a", 1]])), ["a"]);
  assert.deepEqual(plain(BP.liveTicks(new Set(["a"]), [])), []);
});
test("bible: a malformed #c= escape reads as no hash", () => {
  assert.equal(BP.hashId("#c=%E0"), null);
  assert.equal(BP.hashId("#c=char-01"), "char-01");
  assert.equal(BP.hashId("#c=a%20b"), "a b");
  assert.equal(BP.hashId(""), null);
});
test("bible: an unticked acknowledgement of skipped scenes blocks Confirm, after the server's and the count's", () => {
  const why = "Tick the acknowledgement in How this page works first.";
  assert.equal(BP.ACK_WHY, why);
  assert.deepEqual(plain(BP.confirmState({ disabled: false, why: "" }, 0, true)), { disabled: true, why });
  assert.deepEqual(plain(BP.confirmState({ disabled: false, why: "" }, 0, false)), { disabled: false, why: "" });
  assert.deepEqual(plain(BP.confirmState({ disabled: false, why: "" }, 2, true)), { disabled: true, why: "2 characters still to mark" });
  assert.deepEqual(plain(BP.confirmState({ disabled: true, why: "No script table." }, 0, true)), { disabled: true, why: "No script table." });
});

test("bible: one entity's mark posts run one after another, so replies apply in click order", async () => {
  const run = BP.serial(), order = [];
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const first = run(async () => { await wait(30); order.push("first"); return 1; }); // the slower reply
  const failed = run(async () => { order.push("second"); throw new Error("refused"); });
  const third = run(async () => { order.push("third"); return 3; });
  assert.equal(await first, 1);
  await assert.rejects(failed, /refused/); // the caller still sees its own failure
  assert.equal(await third, 3); // and a failure does not stop the queue
  assert.deepEqual(order, ["first", "second", "third"]);
});

test("bible: a refresh redraws the tiles when the frames, placing or the place click changed", () => {
  const e = { frames: [{ scene: "a", shot: 1 }], needs_place: true, place: { scene: "a", shot: 1, x: 0.2, y: 0.3 } };
  assert.equal(BP.redrawNeeded(e, { ...e }), false);
  assert.equal(BP.redrawNeeded(e, { ...e, place: { ...e.place, x: 0.6 } }), true); // the marker moves
  assert.equal(BP.redrawNeeded({ ...e, place: null }, e), true); // the first click
  assert.equal(BP.redrawNeeded(e, { ...e, needs_place: false }), true);
  assert.equal(BP.redrawNeeded(e, { ...e, frames: [...e.frames, { scene: "a", shot: 2 }] }), true);
});

test("bible: only a speaker-first draft locks the 'Who is this' select", () => {
  assert.deepStrictEqual(plain(BP.speakerLock("speaker-first", "Tam")), { disabled: true, note: "set from the script" });
  assert.deepStrictEqual(plain(BP.speakerLock(undefined, "Tam")), { disabled: false, note: "" });
  // an entity with no speaker (a split-off one) may still be linked by hand
  assert.deepStrictEqual(plain(BP.speakerLock("speaker-first", null)), { disabled: false, note: "" });
});

test("bible: a click in a frame is two fractions of the image, y down, kept inside 0..1", () => {
  const rect = { left: 100, top: 50, width: 320, height: 180 };
  assert.deepStrictEqual(plain(BP.placeFromClick(rect, 260, 140)), { x: 0.5, y: 0.5 });
  assert.deepStrictEqual(plain(BP.placeFromClick(rect, 420, 50)), { x: 1, y: 0 });
  assert.deepStrictEqual(plain(BP.placeFromClick(rect, 90, 400)), { x: 0, y: 1 }); // outside: clamped
  assert.deepStrictEqual(plain(BP.placeFromClick({ ...rect, width: 0 }, 100, 100)), null); // no layout yet
});

test("bible: a seen answer posts true or false and its toast says what was recorded (ADR 0097)", () => {
  assert.deepStrictEqual(plain(BP.seenBody("char-01", "s2", "yes")), { action: "seen", id: "char-01", scene: "s2", accept: true });
  assert.deepStrictEqual(plain(BP.seenBody("char-01", "s2", "no")), { action: "seen", id: "char-01", scene: "s2", accept: false });
  assert.equal(BP.seenBody("char-01", "s2", "maybe"), null);
  assert.equal(BP.seenToast("Ilse", "s2", true), "Ilse is on screen in s2.");
  assert.equal(BP.seenToast("Ilse", "s2", false), "Ilse is not in s2.");
  // the pressed button follows the saved answer; nothing is pressed while unanswered
  assert.equal(BP.seenPressed(true), "yes");
  assert.equal(BP.seenPressed(false), "no");
  assert.equal(BP.seenPressed(null), null);
});

test("bible: the placed note and marker belong to the shot that was clicked", () => {
  const place = { scene: "s1", shot: 3, x: 0.8, y: 0.25 };
  assert.equal(BP.placeNote(place), "placed: s1 shot 3");
  assert.equal(BP.placeNote(null), "");
  assert.deepStrictEqual(plain(BP.markerAt(place, "s1", 3)), { left: "80%", top: "25%" });
  assert.equal(BP.markerAt(place, "s1", 4), null);
  assert.equal(BP.markerAt(place, "s2", 3), null);
  assert.equal(BP.markerAt(null, "s1", 3), null);
});

test("bible: a placed description is offered only on a card that still needs placing, and never half of one", () => {
  const placed = { label: "the tall guard", full: "A tall guard in grey mail.", scene: "s1", shot: 3 };
  assert.deepStrictEqual(plain(BP.placedOffer({ needs_place: true, placed })), { label: placed.label, full: placed.full });
  assert.equal(BP.placedOffer({ needs_place: false, placed }), null); // already applied or typed: an ordinary card
  assert.equal(BP.placedOffer({ needs_place: true, placed: null }), null);
  assert.equal(BP.placedOffer({ needs_place: true, placed: { ...placed, full: " " } }), null);
});

test("bible: a placed description fills only the empty boxes, so nothing the card already says is overwritten", () => {
  const offer = { label: "the tall guard", full: "A tall guard in grey mail." };
  assert.deepStrictEqual(plain(BP.placedFill(offer, { label: "", full: "  " })), offer);
  assert.deepStrictEqual(plain(BP.placedFill(offer, { label: "the protagonist", full: "" })), { full: offer.full });
  assert.deepStrictEqual(plain(BP.placedFill(offer, { label: "x", full: "y" })), {});
  assert.deepStrictEqual(plain(BP.placedFill(null, { label: "", full: "" })), {});
});

// run-plan.js: the run panel's and the chapter dots' choices (ADR 0069; ruling C8)
const RP = load("run-plan.js").RunPlan;

test("runs: the panel polls every 2 s while a run goes and stops once every run has ended", () => {
  assert.equal(RP.RUN_POLL_MS, 2000);
  assert.equal(RP.nextPoll([{ state: "done" }, { state: "running" }]), 2000);
  for (const state of ["none", "done", "failed"]) assert.equal(RP.nextPoll([{ state }]), null, state);
  assert.equal(RP.nextPoll([]), null);
  assert.equal(RP.nextPoll(undefined), null);
  assert.ok(RP.RETRY_MS > RP.RUN_POLL_MS); // a failing poll backs off
});

test("runs: a click is the POST it makes, to fleet-review's own routes only", () => {
  assert.equal(RP.runUrl("ch1-s002"), "/api/run/ch1-s002");
  assert.equal(RP.runUrl("a/../b"), "/api/run/a%2F..%2Fb"); // one path segment, whatever the id
  assert.deepStrictEqual(plain(RP.request("ch1-s002", { run: "pass1" })),
    { url: "/api/run/ch1-s002", body: { type: "pass1" } });
  assert.deepStrictEqual(plain(RP.request("ch1-s002", { requeue: "ch1-s002-pass1-abc", type: "pass1" })),
    { url: "/api/run/ch1-s002/requeue", body: { type: "pass1", job_id: "ch1-s002-pass1-abc" } });
  assert.equal(RP.request("ch1-s002", {}), null); // another button in the panel
  assert.equal(RP.request("ch1-s002", { requeue: "x" }), null); // a Requeue without its type
  assert.equal(RP.request("ch1-s002", { run: "" }), null);
});

test("runs: a dot per scene and job type, in the registry's order; anything unknown is none", () => {
  const runs = { types: [{ name: "pass1", label: "Pass 1" }, { name: "toy", label: "Toy" }],
    scenes: { s1: { pass1: "done", toy: "running" }, s2: { pass1: "failed", toy: "<b>" } } };
  assert.deepStrictEqual(plain(RP.dots(runs, "s1")), [
    { k: 0, state: "done", cls: "run-dot done", title: "Pass 1: done" },
    { k: 1, state: "running", cls: "run-dot running", title: "Toy: running" },
  ]);
  assert.deepStrictEqual(plain(RP.dots(runs, "s2")).map(d => d.cls), ["run-dot failed", "run-dot none"]);
  assert.deepStrictEqual(plain(RP.dots(runs, "s3")).map(d => d.title), ["Pass 1: not run", "Toy: not run"]);
  assert.deepStrictEqual(plain(RP.dots({ types: [], scenes: {} }, "s1")), []); // no runner: no dots
  assert.deepStrictEqual(plain(RP.dots({ types: runs.types, scenes: { s1: { pass1: "toString" } } }, "s1"))
    .map(d => d.title), ["Pass 1: not run", "Toy: not run"]); // a state that is an Object method is not a word
});

test("runs: an answer older than the one drawn is ignored (m1), and an unchanged panel is not redrawn (I2)", () => {
  let v = RP.view();
  const a = RP.accept(v, 1, { html: "<p>running</p>", status: "Pass 1: running" });
  assert.deepStrictEqual(plain([a.draw, a.say]), [true, true]);
  v = a.view;
  const old = RP.accept(v, 0, { html: "<p>not run</p>", status: "Pass 1: not run" }); // the first GET, late
  assert.deepStrictEqual(plain([old.draw, old.say, old.stale]), [false, false, true]);
  assert.equal(old.view, v);
  const same = RP.accept(v, 2, { html: "<p>running</p>", status: "Pass 1: running" });
  assert.deepStrictEqual(plain([same.draw, same.say, same.stale]), [false, false, false]);
  const moved = RP.accept(same.view, 3, { html: "<p>running 2</p>", status: "Pass 1: running" });
  assert.deepStrictEqual(plain([moved.draw, moved.say]), [true, false]); // the status line stays quiet
  assert.equal(moved.view.seq, 3);
});

test("runs: a POST answer always applies; a GET asked before it was applied is dropped (m-c, two types)", () => {
  const ans = (p, t) => ({ html: `<p>${p} ${t}</p>`, status: `Pass 1: ${p}; Toy: ${t}`,
    runs: [{ type: "pass1", state: p }, { type: "toy", state: t }] });
  let v = RP.view();
  v = RP.accept(v, 1, ans("running", "not run")).view; // a poll: pass 1 runs, so the page polls
  // Run toy is POSTed (seq 2), then the timer's GET (seq 3) goes out; the GET is served before the run starts
  const get3 = RP.accept(v, 3, ans("running", "not run"));
  assert.equal(get3.stale, false);
  v = get3.view;
  const post2 = RP.accept(v, 2, ans("running", "running"), 3); // asked before the GET, answered after: applies
  assert.deepStrictEqual(plain([post2.stale, post2.draw]), [false, true]);
  v = post2.view;
  assert.equal(RP.nextPoll(ans("running", "running").runs), RP.RUN_POLL_MS); // polling goes on
  // the other order: the POST is answered first, then a GET asked before that answer, served before the start
  let w = RP.accept(RP.view(), 1, ans("running", "not run")).view;
  w = RP.accept(w, 2, ans("running", "running"), 3).view; // POST seq 2 answered; GET seq 3 already out
  const late = RP.accept(w, 3, ans("running", "not run"));
  assert.deepStrictEqual(plain([late.stale, late.draw]), [true, false]); // "not run" is not drawn over the run
  const next = RP.accept(w, 4, ans("done", "running")); // the next poll applies
  assert.deepStrictEqual(plain([next.stale, next.draw]), [false, true]);
});

test("runs: a 403 or 404 stops polling with one message; other errors back off and say so once (m2)", () => {
  for (const status of [403, 404]) {
    const e = RP.pollError(status, 0);
    assert.equal(e.wait, null, String(status));
    assert.match(e.say, /reload the page/);
  }
  const first = RP.pollError(500, 0), again = RP.pollError(null, 1);
  assert.equal(first.wait, RP.RETRY_MS);
  assert.equal(again.wait, RP.RETRY_MS);
  assert.ok(first.say && again.say === null); // one toast, not one every 10 s
});

test("runs: a hidden page pauses polling and polls once when it is shown again (m3)", () => {
  assert.equal(RP.onVisibility(true), "pause");
  assert.equal(RP.onVisibility(false), "poll");
});

test("runs: the button that had focus is found again after a redraw (I2)", () => {
  assert.equal(RP.buttonKey({ run: "pass1" }), "run:pass1");
  assert.equal(RP.buttonKey({ requeue: "j1", type: "pass1" }), "requeue:pass1:j1");
  assert.equal(RP.buttonKey({}), null);
});

test("every static script of the run panel parses", () => {
  for (const f of ["run-plan.js", "run-panel.js", "chapter.js"])
    assert.doesNotThrow(() => new vm.Script(readFileSync(join(STATIC, f), "utf8"), { filename: f }), f);
});

test("every static script of the bible page parses", () => {
  for (const f of ["bible.js", "bible-plan.js", "names.js", "names-plan.js"])
    assert.doesNotThrow(() => new vm.Script(readFileSync(join(STATIC, f), "utf8"), { filename: f }), f);
});

test("no page script declares a global that replaces a browser one the others use", () => {
  // review.js once declared `function history()`, which replaced window.history: the names page's
  // history.replaceState threw on every filter click (found by names-check, 2026-12-06)
  const BROWSER = ["history", "location", "document", "window", "localStorage", "sessionStorage", "fetch", "name", "top", "parent", "event"];
  for (const f of readdirSync(STATIC).filter(n => n.endsWith(".js"))) {
    const top = [...readFileSync(join(STATIC, f), "utf8").matchAll(/^(?:async\s+)?function\s+(\w+)|^(?:var|let|const)\s+(\w+)/gm)]
      .map(m => m[1] || m[2]);
    assert.deepStrictEqual(top.filter(n => BROWSER.includes(n)), [], `${f} declares a browser global`);
  }
});

// names-plan.js: the names page's choices (ADR 0070), pure over the rows' data attributes
const NP = load("names-plan.js").NamesPlan;
const ROWS = [
  { id: "sp-a", speaker: "Wren", forms: ["Halloway"], group: "card", kind: "name", unset: true, chapters: ["ch2"], captured: true },
  { id: "sp-b", speaker: "Pell", forms: [], group: "waiting", kind: "name", unset: true, chapters: ["ch4"], captured: false },
  { id: "sp-c", speaker: "Ferryman", forms: [], group: "decided", kind: "role", unset: false, chapters: ["ch2"], captured: true },
  { id: "sp-d", speaker: "Tamsin", forms: ["Tam"], group: "check", kind: "name", unset: false, chapters: ["ch1"], captured: true },
];
const only = (filter, chapter = "", hideUncaptured = false) =>
  plain(NP.filterRows(ROWS, { query: "", filter, chapter, hideUncaptured }));
test("names: search matches a name or a form, case-insensitively", () => {
  assert.deepEqual(plain(NP.filterRows(ROWS, { query: "halloway", filter: "all", chapter: "", hideUncaptured: false })), ["sp-a"]);
});
test("names: the table's filters are names, labels, waiting and needs a look (ADR 0088)", () => {
  assert.deepEqual(only("names"), ["sp-a", "sp-b", "sp-d"]);
  assert.deepEqual(only("labels"), ["sp-c"]);
  assert.deepEqual(only("waiting"), ["sp-b"]);
  assert.deepEqual(only("look"), ["sp-d"]);
});
test("names: no filter, all or an unknown word keeps every row, even an Object.prototype name", () => {
  const every = ROWS.map(r => r.id);
  for (const f of ["all", "", undefined, null, "nope", "constructor", "__proto__", "toString", "hasOwnProperty"])
    assert.deepEqual(only(f), every, String(f));
});
test("names: the filters and the chapter combine", () => {
  assert.deepEqual(only("names", "ch2"), ["sp-a"]);
  assert.deepEqual(only("names", "", true), ["sp-a", "sp-d"]);
});
test("names: the chapter list also filters by where the name is revealed (spec 5)", () => {
  const rows = ROWS.map(r => ({ ...r, revealIn: r.id === "sp-d" ? "ch3" : "" }));
  assert.deepEqual(plain(NP.filterRows(rows, { query: "", filter: "all", chapter: "reveal:ch3", hideUncaptured: false })), ["sp-d"]);
  assert.deepEqual(plain(NP.filterRows(rows, { query: "", filter: "all", chapter: "reveal:ch1", hideUncaptured: false })), []);
});
test("names: the queue's undecided link lists every name with no reveal, waiting or not", () => {
  assert.deepEqual(only("undecided"), ["sp-a", "sp-b"]);
  assert.deepEqual(only("undecided", "ch2"), ["sp-a"]);
});
test("names: a malformed URL hash is read as it is instead of throwing (review M3)", () => {
  assert.equal(NP.hashId("#sp-0a1b"), "sp-0a1b");
  assert.equal(NP.hashId("#%E0"), "%E0");
  assert.equal(NP.hashId(""), "");
  assert.equal(NP.hashId("#sp%2Dx"), "sp-x");
});
test("names: a refused Undo has its own note, not the decision's (review M4)", () => {
  const undo = NP.onAnswer(409, { detail: "the names changed in another tab: reload" }, "undo");
  assert.equal(undo.note, "The names changed in another tab, so nothing was undone.");
  assert.match(NP.onAnswer(409, { detail: "x" }).note, /nothing was saved.*decide again/);
});
test("names: Rewrite comes back to the row that hit the failure (review M5)", () => {
  const r = NP.onAnswer(500, { detail: "saved; press Rewrite", record_sha: "s" }, "save", "sp-a");
  assert.equal(r.rowId, "sp-a");
  assert.equal(NP.onAnswer(500, { detail: "press Rewrite", record_sha: "s" }, "undo").rowId, null);
});
test("names: a refused change puts its control back; a saved one or a reload does not (review M6)", () => {
  assert.equal(NP.onAnswer(400, { detail: "shared: no speaker has that form" }).undoControl, true);
  assert.equal(NP.onAnswer(500, { detail: "saved; press Rewrite", record_sha: "s" }).undoControl, false); // logged
  assert.equal(NP.onAnswer(200, {}).undoControl, false);
});
test("names: no answer, or a 500 that does not say what was stored, reloads the row from the server (re-review N4)", () => {
  // the change may have been stored before the failure: put the control back by the server's state, not a guess
  for (const [status, json] of [[0, { detail: "the server did not answer (offline)" }], [500, null],
                                [500, { detail: "boom" }], [502, { detail: "bad gateway" }]]) {
    const r = NP.onAnswer(status, json, "save", "sp-a");
    assert.equal(r.do, "reload", status);
    assert.equal(r.undoControl, false);
    assert.equal(r.rowId, "sp-a");
    assert.ok(r.note.startsWith(NP.NOTES.unsure) && r.note.includes(r.message), r.note);
    assert.deepEqual(plain(NP.onLoad(r.note)), { focus: true, note: r.note, error: true });
  }
  assert.equal(NP.onAnswer(0, { detail: "x" }, "undo").rowId, null);
  assert.equal(NP.onAnswer(400, { detail: "x" }).do, "say"); // a 4xx stored nothing: the control goes back
});
test("names: after a save's reload the row gets the focus, and the note is shown (review M2)", () => {
  assert.deepEqual(plain(NP.onLoad("Saved")), { focus: true, note: "Saved", error: false });
  assert.deepEqual(plain(NP.onLoad(NP.NOTES.stale)), { focus: true, note: NP.NOTES.stale, error: true });
  assert.deepEqual(plain(NP.onLoad(null)), { focus: false, note: null, error: false });
  assert.deepEqual(plain(NP.onLoad(NP.NOTES.waited)), { focus: true, note: NP.NOTES.waited, error: false });
});
test("names: an unknown filter shows every row instead of none", () => {
  for (const f of ["bogus", "constructor", "__proto__", "all", undefined]) assert.equal(only(f).length, 4, String(f));
});
test("names: a line in one phrase, for the reason beside From this line", () => {
  assert.equal(NP.lineLabel({ chapter: "ch2", event: "e02_019", order: 14, approximate: false }), "ch2 · e02_019 · 14");
  assert.equal(NP.lineLabel({ chapter: null, event: "e04_012", order: 34, approximate: true }), "no chapter · e04_012 · 34 (approximate)");
});
test("names: forms are one per line, trimmed, without blanks or repeats", () => {
  assert.deepEqual(plain(NP.parseForms(" Wren \n\nHalloway\nwren\n")), ["Wren", "Halloway"]);
  assert.deepEqual(plain(NP.parseForms("Wren\r\nHalloway\r\n")), ["Wren", "Halloway"]); // a pasted Windows line end
});
test("names: an open row counts its unsaved changes, one per field, and says it (ADR 0088)", () => {
  const was = { box: "Hooded Girl", forms: ["Wrennie"], exactCase: false };
  assert.equal(NP.dirtyCount(was, { ...was, moment: null }), 0);
  assert.equal(NP.dirtyCount(was, { ...was, box: " Hooded Girl ", moment: null }), 0); // the server trims
  assert.equal(NP.dirtyCount(was, { ...was, box: "Hooded Girl in Grey", moment: null }), 1);
  assert.equal(NP.dirtyCount(was, { ...was, exactCase: true }), 1);
  assert.equal(NP.dirtyCount(was, { box: "x", forms: [], exactCase: true, moment: "unset" }), 4);
});
test("names: the open row's line says No changes while Save is off, Not saved only when true", () => {
  assert.deepEqual(plain(NP.saveLine(0, false)), { reason: "No changes", dirty: false });
  assert.deepEqual(plain(NP.saveLine(2, false)), { reason: null, dirty: true });
  assert.deepEqual(plain(NP.saveLine(1, true)), { reason: "Type what the text box shows", dirty: true });
  assert.deepEqual(plain(NP.saveLine(0, true)), { reason: "Type what the text box shows", dirty: false });
  assert.equal(NP.dirtyText, undefined);
});
test("names: a saved reload's toast carries Undo; any other note never does", () => {
  assert.deepEqual(plain(NP.loadToast("Saved", "Pell: label")), { message: "Saved. Pell: label", error: false, undo: true });
  assert.deepEqual(plain(NP.loadToast(NP.NOTES.waited, "Pell: waiting for later lines")),
                   { message: NP.NOTES.waited, error: false, undo: true });
  assert.deepEqual(plain(NP.loadToast("Saved", "")), { message: "Saved", error: false, undo: false });
  for (const n of [NP.NOTES.undone, NP.NOTES.rewritten])
    assert.deepEqual(plain(NP.loadToast(n, "Pell: label")), { message: n, error: false, undo: false });
  for (const n of [NP.NOTES.stale, NP.NOTES.staleUndo, `${NP.NOTES.unsure} (x)`])
    assert.deepEqual(plain(NP.loadToast(n, "Pell: label")), { message: n, error: true, undo: false });
  assert.equal(NP.loadToast(null, "Pell: label"), null);
});
test("names: an open row's one Save decides with a chosen line, undecides, or edits", () => {
  assert.equal(NP.saveAction(null), "edit");
  assert.equal(NP.saveAction("unset"), "undecide");
  assert.equal(NP.saveAction({ kind: "said", index: 0, event: "e1", order: 2, approximate: false }), "decide");
  assert.deepEqual(plain(NP.body("undecide", "Wren", { basedOn: "h", box: "b", formsText: "W", exactCase: false })),
    { action: "undecide", speaker: "Wren", based_on: "h", box: "b", forms: ["W"], exact_case: false });
});
test("names: the exact-case box is sent with the box and forms (ADR 0086)", () => {
  assert.deepEqual(plain(NP.body("edit", "More", { basedOn: "h", box: "b", formsText: "", exactCase: true })),
    { action: "edit", speaker: "More", based_on: "h", box: "b", forms: [], exact_case: true });
  assert.deepEqual(plain(NP.body("never", "More", { basedOn: "h", box: "b", formsText: "", exactCase: false })),
    { action: "decide", speaker: "More", based_on: "h", known_from: null, box: "b", forms: [], exact_case: false });
  assert.equal("exact_case" in NP.body("kind", "More", { basedOn: "h", kind: "role", exactCase: true }), false);
});
test("names: wait and unwait send the speaker only; the server counts the lines itself", () => {
  assert.deepEqual(plain(NP.body("wait", "Pell", { basedOn: "h", box: "x", said: 9 })), { action: "wait", speaker: "Pell", based_on: "h" });
  assert.deepEqual(plain(NP.body("unwait", "Pell", { basedOn: "h" })), { action: "unwait", speaker: "Pell", based_on: "h" });
});
test("names: a card redraw keeps the same name until its last answer (ADR 0088)", () => {
  assert.equal(NP.cardSearch("", "sp-a"), "?decide=sp-a");
  assert.equal(NP.cardSearch("?filter=look&decide=old", "sp-a"), "?filter=look&decide=sp-a");
  assert.equal(NP.cardSearch("?filter=look&decide=sp-a", null), "?filter=look");
  assert.equal(NP.cardSearch("?decide=sp-a", null), "");
  assert.equal(NP.cardSearch("", "a b&c"), "?decide=a+b%26c");
});
test("names: the pin survives filter rewrites of the URL, and a last answer still clears it (ADR 0088)", () => {
  assert.equal(NP.decideOf("?q=a&decide=sp-a"), "sp-a");
  assert.equal(NP.decideOf("?decide=a+b%26c"), "a b&c");
  assert.equal(NP.decideOf("?q=a"), "");
  assert.equal(NP.decideOf(""), "");
  // applyFilters rebuilds the filters, then carries the pin over
  assert.equal(NP.cardSearch("q=a&filter=look", NP.decideOf("?decide=sp-a&q=old")), "?q=a&filter=look&decide=sp-a");
  assert.equal(NP.cardSearch("", NP.decideOf("?decide=sp-a")), "?decide=sp-a");
  assert.equal(NP.cardSearch("q=a", NP.decideOf("?q=a")), "?q=a");
});
test("names: after a save settles, a button's state is what the page says now, not what it was (ADR 0089)", () => {
  // the table Save: off for a clean row and for a blank box, on only for a real change
  assert.equal(NP.saveBlocked(0, false), true);
  assert.equal(NP.saveBlocked(2, true), true);
  assert.equal(NP.saveBlocked(0, true), true);
  assert.equal(NP.saveBlocked(1, false), false);
});
test("names: a blank box is never an answer; the reason is said beside the button (ADR 0088)", () => {
  assert.equal(NP.boxBlank(""), true);
  assert.equal(NP.boxBlank("  \t"), true);
  assert.equal(NP.boxBlank(" Wren "), false);
  assert.equal(NP.BOX_REASON, "Type what the text box shows");
  const cur = { box: "Wren", forms: [], exact: false, kind: "name" };
  assert.deepEqual(plain(NP.cardAnswer("box", "box", cur, { basedOn: "h", box: "   ", formsText: "", cand: null })),
    { post: null, last: false, refuse: true });
  assert.equal(NP.cardAnswer("box", "box", cur, { basedOn: "h", box: "Wren", formsText: "", cand: null }).refuse, undefined);
});
test("names: only an answer that reloads the page leaves the buttons blocked (ADR 0088)", () => {
  for (const [s, j] of [[200, {}], [409, {}], [0, null], [503, null]]) assert.equal(NP.reloads(NP.onAnswer(s, j, "save", "card")), true, String(s));
  assert.equal(NP.reloads(NP.onAnswer(400, { detail: "no" }, "save", "card")), false);
  assert.equal(NP.reloads(NP.onAnswer(500, { detail: "rewrite it", record_sha: "x" }, "save", "card")), false);
});
test("names: the card resumes a save's step for the same name only (ADR 0088)", () => {
  const steps = ["kind", "case", "box", "when"];
  assert.deepEqual(plain(NP.cardResume(null, "sp-a", steps)), { step: "kind", done: [] });
  assert.deepEqual(plain(NP.cardResume(JSON.stringify({ id: "sp-a", step: "box", done: ["kind", "case"] }), "sp-a", steps)),
    { step: "box", done: ["kind", "case"] });
  assert.deepEqual(plain(NP.cardResume(JSON.stringify({ id: "sp-b", step: "box", done: ["kind"] }), "sp-a", steps)),
    { step: "kind", done: [] }); // another name (decided in another tab, say): start again
  assert.deepEqual(plain(NP.cardResume(JSON.stringify({ id: "sp-a", step: "case", done: ["kind"] }), "sp-a", ["when"])),
    { step: "when", done: [] }); // a step this name does not have
  assert.deepEqual(plain(NP.cardResume("{not json", "sp-a", steps)), { step: "kind", done: [] });
  assert.equal(NP.nextStep(steps, "kind"), "case");
  assert.equal(NP.nextStep(["kind", "box", "when"], "kind"), "box");
  assert.equal(NP.nextStep(steps, "when"), null);
  assert.equal(NP.nextStep(steps, "bogus"), null);
});
test("names: a card answer that is already the row's value saves nothing and moves on", () => {
  const cur = { box: "Mysterious Stranger", forms: ["Mo"], exact: true, kind: "name" };
  const x = { basedOn: "h", box: "Mysterious Stranger", formsText: "", cand: null };
  assert.deepEqual(plain(NP.cardAnswer("kind", "name", cur, x)), { post: null, last: false });
  assert.deepEqual(plain(NP.cardAnswer("case", "yes", cur, x)), { post: null, last: false });
  assert.deepEqual(plain(NP.cardAnswer("box", "box", cur, { ...x, box: " Mysterious Stranger " })), { post: null, last: false });
});
test("names: a changed card answer posts one action; a label or a step-4 answer ends the card", () => {
  const cur = { box: "the stranger", forms: ["Mo"], exact: false, kind: "name" };
  const x = { basedOn: "h", box: "the tall stranger", formsText: "Mo\nMr More",
              cand: { kind: "said", index: 0, event: "e1", order: 2, approximate: false } };
  const bodyOf = r => plain(NP.body(r.post[0], "More", r.post[1]));
  const role = NP.cardAnswer("kind", "role", cur, x);
  assert.deepEqual(bodyOf(role), { action: "kind", speaker: "More", based_on: "h", kind: "role" });
  assert.equal(role.last, true);
  assert.deepEqual(bodyOf(NP.cardAnswer("case", "yes", cur, x)),
    { action: "edit", speaker: "More", based_on: "h", box: "the stranger", forms: ["Mo"], exact_case: true });
  assert.deepEqual(bodyOf(NP.cardAnswer("box", "box", cur, x)),
    { action: "edit", speaker: "More", based_on: "h", box: "the tall stranger", forms: ["Mo"] });
  const forms = NP.cardAnswer("when", "forms", cur, x);
  assert.deepEqual(bodyOf(forms), { action: "edit", speaker: "More", based_on: "h", box: "the stranger", forms: ["Mo", "Mr More"] });
  assert.equal(forms.last, false);
  assert.equal(forms.stay, true);
  for (const [a, want] of [["pick", "decide"], ["wait", "wait"], ["never", "decide"]]) {
    const r = NP.cardAnswer("when", a, cur, x);
    assert.equal(r.last, true, a);
    assert.equal(bodyOf(r).action, want, a);
  }
  assert.deepEqual(bodyOf(NP.cardAnswer("when", "never", cur, x)), { action: "decide", speaker: "More", based_on: "h", known_from: null });
});
test("names: a decision body carries based_on, the moment and the pick", () => {
  const cand = { kind: "said", index: 0, event: "e02_019", order: 14, approximate: false };
  assert.deepEqual(plain(NP.body("decide", "Wren", { basedOn: "h", cand, box: "the stranger", formsText: "Wren\nHalloway" })), {
    action: "decide", speaker: "Wren", based_on: "h", known_from: { event: "e02_019", order: 14 },
    pick: cand, box: "the stranger", forms: ["Wren", "Halloway"] });
  assert.deepEqual(plain(NP.body("never", "Wren", { basedOn: "h" })), { action: "decide", speaker: "Wren", based_on: "h", known_from: null });
});
test("names: the pick sent is exactly the five keys the server accepts", () => {
  const cand = { kind: "first", index: 0, event: "e1", order: 2, approximate: true, chapter: "ch4", extra: 1 };
  assert.deepEqual(Object.keys(NP.body("decide", "Wren", { basedOn: "h", cand }).pick).sort(),
    ["approximate", "event", "index", "kind", "order"]);
});
test("names: never saves the box and forms of an undecided row with it", () => {
  assert.deepEqual(plain(NP.body("never", "Pell", { basedOn: "h", box: "the clerk", formsText: "Pell" })),
    { action: "decide", speaker: "Pell", based_on: "h", known_from: null, box: "the clerk", forms: ["Pell"] });
});
test("names: keep this moment re-decides the current reveal without a pick", () => {
  assert.deepEqual(plain(NP.body("keep", "Tamsin", { basedOn: "h", known: { event: "e1", order: 4 } })),
    { action: "decide", speaker: "Tamsin", based_on: "h", known_from: { event: "e1", order: 4 } });
  assert.deepEqual(plain(NP.body("keep", "Tamsin", { basedOn: "h", known: null })),
    { action: "decide", speaker: "Tamsin", based_on: "h", known_from: null });
});
test("names: kind, shared and rewrite bodies", () => {
  assert.deepEqual(plain(NP.body("kind", "Ferryman", { basedOn: "h", kind: "role" })),
    { action: "kind", speaker: "Ferryman", based_on: "h", kind: "role" });
  assert.deepEqual(plain(NP.body("shared", null, { basedOn: "h", form: "Halloway", on: true })),
    { action: "shared", based_on: "h", form: "Halloway", on: true });
  assert.deepEqual(plain(NP.body("rewrite", null, { basedOn: "h" })), { action: "rewrite", based_on: "h" });
  assert.deepEqual(plain(NP.body("edit", "Wren", { basedOn: "h", box: "b", formsText: "W" })),
    { action: "edit", speaker: "Wren", based_on: "h", box: "b", forms: ["W"] });
});
test("names: the per-kind setting hides later said moments, never the picked one or a first line", () => {
  assert.equal(NP.candVisible({ kind: "said", index: 3, checked: false }, 3), false);
  assert.equal(NP.candVisible({ kind: "said", index: 2, checked: false }, 3), true);
  assert.equal(NP.candVisible({ kind: "said", index: 4, checked: true }, 3), true);
  assert.equal(NP.candVisible({ kind: "first", index: 0, checked: false }, 3), true);
  assert.equal(NP.candVisible({ kind: "said", index: 4, checked: false }, 5), true);
  assert.equal(NP.moreText(2, 1), "3 more moments where the name is said");
  assert.equal(NP.moreText(0, 1), "1 more moment where the name is said");
  assert.equal(NP.moreText(0, 0), "");
});
test("names: an answer's status says what the page does next", () => {
  assert.equal(NP.onAnswer(200, {}).do, "go");
  assert.equal(NP.onAnswer(409, { detail: "the names changed in another tab: reload" }).do, "refresh");
  const r = NP.onAnswer(500, { detail: "saved (row 4); ... press Rewrite", record_sha: "s" });
  assert.equal(r.do, "rewrite");
  assert.equal(r.message, "saved (row 4); ... press Rewrite");
  assert.equal(r.basedOn, "s");
  const say = x => { const a = NP.onAnswer(...x); return { do: a.do, message: a.message }; };
  assert.deepEqual(plain(say([404, { detail: "no speaker 'X<b>'" }])), { do: "say", message: "no speaker 'X<b>'" });
  assert.deepEqual(plain(say([500, null])), { do: "reload", message: "the server failed (500)" });
  assert.deepEqual(plain(say([422, { detail: [{ msg: "bad" }] }])), { do: "say", message: '[{"msg":"bad"}]' });
});

test("every static script of the room parses (a syntax error would only show in the browser)", () => {
  for (const f of ["listen.js", "listen-panel.js", "listen-plan.js", "listen-strip.js", "listen-review.js"])
    assert.doesNotThrow(() => new vm.Script(readFileSync(join(STATIC, f), "utf8"), { filename: f }), f);
});

// a v8 movie cue (ADR 0115) has at, shot_at and silence_after, and no gap, room or fits_chars
const MOVIE_V8 = { kind: "movie", clip_start: 0, start: 0, end: 30, lines: [{ event: "m", order: 1, t: 2, end: 5 }] };
const V8 = [
  { id: "card", seq: 1, type: "card", importance: "essential", brief: "A street.", full: "A street at night.", shots: [1] },
  { id: "silent:1", seq: 2, type: "silent", importance: "essential", at: 8, shot_at: 8, silence_after: 3.5, brief: "A door shuts.", full: "A door shuts.", shots: [2] },
];
const SW_AUTO = { ...SW_DEFAULT, verbosity: "every", movie_gap_text_auto: true };

test("v8: the plan schedules a movie cue over the silence it sits in (silence_after)", () => {
  const ev = plain(LP.scheduleTyped(MOVIE_V8, V8, SW_AUTO));
  assert.deepStrictEqual(ev.filter(e => e.key === "silent:1").map(e => [e.kind, e.at]), [["gap", 8], ["gap-end", 11.5]]);
  const src = LP.sourceOf({ schema: "pass2-v2", entries: V8 });
  const cue = src.lines.find(e => e.id === "silent:1");
  assert.equal(cue.gap, 3.5);
  assert.equal(cue.pauses, true);
});

test("v8: an older movie cue keeps reading its gap and room", () => {
  const old = [V8[0], { id: "silent:1", seq: 2, type: "silent", importance: "essential", at: 8, gap: 2, room: 1.5, brief: "A door.", full: "A door.", shots: [2] }];
  const src = LP.sourceOf({ schema: "pass2-v2", entries: old });
  const cue = src.lines.find(e => e.id === "silent:1");
  assert.equal(cue.gap, 2);
  assert.equal(cue.pauses, undefined);
  const ev = plain(LP.scheduleTyped(MOVIE_V8, old, SW_AUTO));
  assert.deepStrictEqual(ev.filter(e => e.key === "silent:1").map(e => [e.kind, e.at]), [["gap", 8], ["gap-end", 9.5]]);
});

test("v8: the strip draws a movie cue's silence and no overrun, and does not throw", () => {
  const made = [];
  const el = tag => ({ tag, attrs: {}, kids: [], setAttribute(k, v) { this.attrs[k] = v; }, append() {}, appendChild(k) { this.kids.push(k); },
    replaceChildren() { this.kids = []; made.length = 0; }, set textContent(v) { this.text = v; } });
  const ctx = load("pass2join.js", "listen-plan.js");
  const layerRects = []; ctx.window = ctx;
  ctx.document = { createElementNS: (_, t) => { const e = el(t); if (t === "rect") layerRects.push(e); return e; },
    getElementById: () => el("div"), addEventListener() {} };
  const src = ctx.ListenPlan.sourceOf({ schema: "pass2-v2", entries: V8 });
  const long = { ...V8[1], brief: "x".repeat(200), full: "" }; // far longer than 3.5 s of speech: a v7 cue would overrun
  const srcLong = ctx.ListenPlan.sourceOf({ schema: "pass2-v2", entries: [V8[0], long] });
  for (const entries of [src, srcLong]) {
    layerRects.length = 0;
    ctx.ListenRoom = { data: { ...MOVIE_V8, config: { gap_margin: 0.5 } }, sw: SW_AUTO, entries: () => entries, cps: () => 15,
      passDone: () => false, spans: () => [], on() {} };
    vm.runInContext(readFileSync(join(STATIC, "listen-strip.js"), "utf8"), ctx, { filename: "listen-strip.js" });
    const gap = layerRects.filter(r => r.attrs.class === "gap");
    assert.equal(gap.length, 1);
    assert.equal(layerRects.filter(r => r.attrs.class === "overrun").length, 0);
    assert.equal(gap[0].attrs["data-overrun"], undefined);
  }
});

test("v1: speechOf's summary hold is exactly the event's own (the typed derivation never touches a v1 summary)", () => {
  const said = [];
  const q = { sw: SW_DEFAULT, entries: ENTRIES, byKey: new Map(EVT.lines.map(l => [LP.keyOf(l), l])), named: new Set(),
    say: (...a) => said.push(a), cut() {} };
  LP.speechOf({ at: 0, kind: "summary", key: "summary", hold: true }, q);
  LP.speechOf({ at: 0, kind: "summary", key: "summary", hold: false }, q);
  LP.speechOf({ at: 0, kind: "summary", key: "summary" }, q); // a movie's: no hold
  assert.deepStrictEqual(plain(said.map(a => a[3])), [true, null, null]);
});

// queue.js: the stage-change line (ADR 0092); the file's DOM half does not run without a document
const QP = load("queue.js").QueuePlan;
test("the stage-change line: a stage that emptied, and what appeared after it", () => {
  assert.equal(QP.stageLine(null, { 1: 0, 2: 3 }), ""); // a first visit says nothing
  assert.equal(QP.stageLine({ 1: 0, 2: 3, 3: 0 }, { 1: 0, 2: 2, 3: 1 }), ""); // nothing emptied
  assert.equal(QP.stageLine({ 1: 0, 2: 1, 3: 0, 4: 0, 5: 0 }, { 1: 0, 2: 0, 3: 2, 4: 0, 5: 0 }),
               "✓ Borders done · 2 leftovers appeared");
  assert.equal(QP.stageLine({ 1: 1, 2: 4, 3: 1 }, { 1: 0, 2: 5, 3: 1 }), "✓ Disagree done · 1 border appeared");
  assert.equal(QP.stageLine({ 3: 1, 2: 0 }, { 3: 0, 2: 1 }), "✓ Leftovers done"); // an earlier stage is not "later"
  assert.equal(QP.stageLine({ 4: 0, 5: 1 }, { 4: 0, 5: 0 }), "✓ Check done");
});

// toast-plan.js: the toast's timing (ADR 0091, WCAG 2.2.1)
const TP = load("toast-plan.js").ToastPlan;
test("a plain notice hides after 2.6 s and an error never hides by itself", () => {
  assert.equal(TP.hideAt(TP.step(null, "plain", 1000)), 3600);
  assert.equal(TP.hideAt(TP.step(null, "error", 1000)), null);
});
test("an Undo notice waits for the next action, then 10 s after the pointer and focus left", () => {
  let s = TP.step(null, "undo", 0);
  assert.equal(TP.hideAt(s), null); // no action yet: it stays
  s = TP.step(s, "act", 3000);
  assert.equal(TP.hideAt(s), 10000); // never entered: 10 s after it appeared
  s = TP.step(s, "pointerin", 4000);
  assert.equal(TP.hideAt(s), null); // being read
  s = TP.step(s, "pointerout", 5000);
  assert.equal(TP.hideAt(s), 15000);
});
test("an Undo notice whose action comes late hides at the action", () => {
  assert.equal(TP.hideAt(TP.step(TP.step(null, "undo", 0), "act", 60000)), 60000);
});
test("focus inside keeps an Undo notice even after the pointer leaves", () => {
  let s = TP.step(TP.step(TP.step(null, "undo", 0), "act", 100), "focusin", 200);
  s = TP.step(TP.step(s, "pointerin", 300), "pointerout", 400);
  assert.equal(TP.hideAt(s), null);
  s = TP.step(s, "focusout", 900);
  assert.equal(TP.hideAt(s), 10900);
});
test("a new notice replaces an Undo notice and its timing", () => {
  let s = TP.step(TP.step(null, "undo", 0), "pointerin", 10);
  s = TP.step(s, "plain", 500);
  assert.deepStrictEqual(plain(s), { kind: "plain", shownAt: 500, pointer: false, focus: false, leftAt: 500, actedAt: null });
  assert.equal(TP.hideAt(s), 3100);
});
test("only the first action counts", () => {
  assert.equal(TP.step(TP.step(TP.step(null, "undo", 0), "act", 100), "act", 200).actedAt, 100);
});
test("a key that only moves the focus, a modifier alone or a held key is not the next action", () => {
  // Tab and Shift+Tab are how a keyboard user reaches Undo (final review)
  for (const k of ["Tab", "Shift", "Control", "Alt", "Meta"]) assert.equal(TP.isAct(k, false), false, k);
  assert.equal(TP.isAct("s", true), false);
  for (const k of ["s", "Enter", " ", "Escape", "ArrowRight"]) assert.equal(TP.isAct(k, false), true, k);
});
// borders-plan.js: the border editor's clock, moved words and save state (ADR 0093)
const BDP = load("borders-plan.js").BordersPlan;
test("the clock reads m:ss.ss and never shows 60 seconds", () => {
  assert.equal(BDP.clock(90), "1:30.00");
  assert.equal(BDP.clock(5.5), "0:05.50");
  assert.equal(BDP.clock(59.999), "1:00.00");
  assert.equal(BDP.clock(0), "0:00.00");
  assert.equal(BDP.clock(754.126), "12:34.13");
});
test("moved is in words, empty below half a frame", () => {
  assert.equal(BDP.moved(-6), "6.00 s earlier");
  assert.equal(BDP.moved(0.25), "0.25 s later");
  assert.equal(BDP.moved(0.004), "");
  assert.equal(BDP.moved(0), "");
});
test("the save state: untouched, moved, moved back, invalid by end and by start", () => {
  const base = { start: 10, end: 30, savedStart: 10, savedEnd: 30, last: "end" };
  assert.deepStrictEqual(plain(BDP.state(base)), { bad: false, dirty: false, why: "No border moved", error: null });
  assert.deepStrictEqual(plain(BDP.state({ ...base, end: 25 })), { bad: false, dirty: true, why: "", error: null });
  assert.deepStrictEqual(plain(BDP.state({ ...base, end: 30.0002 })).dirty, false);
  assert.equal(BDP.state({ ...base, end: 30.004 }).dirty, false); // under half a frame: the same threshold as moved()
  assert.equal(BDP.state({ ...base, end: 30 + 1 / 60 }).dirty, true); // a whole frame
  assert.equal(BDP.state({ ...base, start: 10 - 1 / 60 }).dirty, true);
  assert.deepStrictEqual(plain(BDP.state({ ...base, end: 8 })),
    { bad: true, dirty: true, why: "Fix the end first", error: { row: "end", text: "Before the start" } });
  assert.deepStrictEqual(plain(BDP.state({ ...base, start: 31, last: "start" })),
    { bad: true, dirty: true, why: "Fix the start first", error: { row: "start", text: "After the end" } });
  assert.equal(BDP.state({ ...base, start: 30, savedStart: 30, savedEnd: 30 }).bad, true); // equal is invalid
});
test("lost lines (ADR 0151): what a moved border cuts off and what it takes in", () => {
  const shown = { start: 10, end: 30 };
  const lines = [
    ["ch1-s002", 14, 15, "d:1"], ["ch1-s002", 28, 29, "d:2"], ["ch1-s002", 29, 29.5, "d:2"], // one line, two pieces
    ["ch1-s002", 40, 41, "d:3"], // already outside the shown borders: not this move's doing
    ["ch1-s003", 37, 38, "d:4"], ["ch1-s003", 45, 46, "d:5"],
  ];
  const lost = now => plain(BDP.lost(lines, "ch1-s002", shown, now));
  assert.deepStrictEqual(lost(shown), []);
  assert.deepStrictEqual(lost({ start: 10, end: 29 }), [{ scene: "ch1-s002", own: true, at: [29] }]); // the cut piece
  assert.deepStrictEqual(lost({ start: 14, end: 29.5 }), []); // exactly on a border is inside
  assert.deepStrictEqual(lost({ start: 14.0004, end: 30 }), []); // within EPS
  assert.deepStrictEqual(lost({ start: 15, end: 50 }), [
    { scene: "ch1-s003", own: false, at: [37, 45] }, { scene: "ch1-s002", own: true, at: [14] }]);
  assert.deepStrictEqual(lost({ start: 10, end: 37 }), []); // touching a neighbour's line is not covering it
  assert.deepStrictEqual(plain(BDP.lost(lines, "ch1-s002", { start: 10, end: 38 }, { start: 10, end: 39 })), []);
});
test("lost lines on an unmoved page (ADR 0151): this scene's own lines already outside its borders", () => {
  const lines = [
    ["ch1-s002", 14, 15, "d:1"], ["ch1-s002", 40, 41, "d:3"], ["ch1-s002", 42, 43, "d:3"], // one line, two pieces
    ["ch1-s002", 900, 901, "d:6"], // too far for the sliders: its time is still said
    ["ch1-s003", 37, 38, "d:4"], // another scene's is not this page's business
  ];
  const outside = shown => plain(BDP.outside?.(lines, "ch1-s002", shown));
  assert.deepStrictEqual(outside({ start: 10, end: 30 }), [{ scene: "ch1-s002", own: true, stays: true, at: [40, 900] }]);
  assert.deepStrictEqual(outside({ start: 10, end: 901 }), []);
  assert.equal(BDP.lostSays({ scene: "ch1-s002", own: true, stays: true, at: [40] }).join("|"),
    "1 line of this scene| is outside these borders, at ");
  assert.equal(BDP.lostSays({ scene: "ch1-s002", own: true, stays: true, at: [40, 900] }).join("|"),
    "2 lines of this scene| are outside these borders, at ");
});
test("lost lines in words", () => {
  assert.equal(BDP.lostSays({ scene: "ch1-s003", own: false, at: [37, 45] }).join("|"), "2 lines of ch1-s003| are inside these borders, at ");
  assert.equal(BDP.lostSays({ scene: "ch1-s003", own: false, at: [37] }).join("|"), "1 line of ch1-s003| is inside these borders, at ");
  assert.equal(BDP.lostSays({ scene: "ch1-s002", own: true, at: [14] }).join("|"), "1 line of this scene| is cut off, at ");
  assert.equal(BDP.lostSays({ scene: "ch1-s002", own: true, at: [14, 20] }).join("|"), "2 lines of this scene| are cut off, at ");
});
test("every static script of the toast and the leftover page parses", () => {
  for (const f of ["toast-plan.js", "review.js", "leftover.js", "borders-plan.js"])
    assert.doesNotThrow(() => new vm.Script(readFileSync(join(STATIC, f), "utf8"), { filename: f }), f);
});

// styleguide.js: the inventory's measured line and token names (ADR 0091)
const SG = load("styleguide.js").Styleguide;
test("the inventory names every token a colour resolves to, and none for transparent", () => {
  const resolved = { ink: "rgb(20, 20, 20)", rule: "rgb(20, 20, 20)", paper: "rgb(243, 239, 230)" };
  assert.deepStrictEqual(plain(SG.tokenNames("rgb(20, 20, 20)", resolved)), ["ink", "rule"]);
  assert.deepStrictEqual(plain(SG.tokenNames("rgba(0, 0, 0, 0)", resolved)), []);
});
test("the inventory knows the stage's problem token", () => {
  assert.ok(SG.TOKENS.includes("fleet-conflict"));
});
test("the inventory's measured line", () => {
  assert.equal(SG.format({ height: 40, padTop: "7.65px", padRight: "13.77px", padBottom: "7.65px",
                           padLeft: "13.77px", radius: "8px", fontSize: "15.3px" }),
               "40 high · pad 7.7/13.8 · radius 8 · 15.3px");
});

// design-rules.mjs: the design check's rules (ADR 0091)
const rec = o => ({ page: "/ 1440 light", sel: "button", width: 1440, singleLine: true, pad: [7.7, 13.8, 7.7, 13.8],
                    radius: 8, h: 40, drift: [], ...o });
const CANON = { 1440: { secondary: rec({ kind: "secondary" }) } };
test("contrast follows WCAG's formula", () => {
  assert.equal(Math.round(DR.contrast([0, 0, 0, 1], [255, 255, 255, 1]) * 100) / 100, 21);
  // --field-edge on the light --paper (ADR 0089: 3.54)
  assert.equal(Math.round(DR.contrast(DR.parseColor("rgb(133, 125, 112)"), DR.parseColor("rgb(243, 239, 230)")) * 100) / 100, 3.54);
});
test("parseColor reads rgb, rgba and the slash form; over composites", () => {
  assert.deepStrictEqual(DR.parseColor("rgba(20, 20, 20, 0.12)"), [20, 20, 20, 0.12]);
  assert.deepStrictEqual(DR.parseColor("rgb(20 20 20 / 50%)"), [20, 20, 20, 0.5]);
  assert.equal(DR.parseColor("transparent"), null);
  assert.deepStrictEqual(DR.over([0, 0, 0, 0.5], [255, 255, 255, 1]), [127.5, 127.5, 127.5, 1]);
});
test("size: a single-line control off its kind's canonical height fails; a taller wrapped one does not", () => {
  const f = DR.sizeFindings([rec({ kind: "secondary", h: 36 }), rec({ kind: "secondary", h: 58, singleLine: false }),
                             rec({ kind: "secondary" })], CANON);
  assert.equal(f.length, 1);
  assert.match(f[0].got, /height 36 \(canonical 40\)/);
});
test("size: padding and radius within 0.5 px pass, beyond fail", () => {
  assert.equal(DR.sizeFindings([rec({ kind: "secondary", pad: [8.1, 13.8, 7.7, 13.8] })], CANON).length, 0);
  const f = DR.sizeFindings([rec({ kind: "secondary", pad: [6.1, 11.5, 6.1, 11.5], radius: 999 })], CANON);
  assert.equal(f.length, 1);
  assert.match(f[0].got, /padding 6.1\/11.5\/6.1\/11.5/);
  assert.match(f[0].got, /radius 999/);
});
test("size: canonical values are per width", () => {
  const canon = { ...CANON, 900: { secondary: rec({ kind: "secondary", width: 900, h: 38.6 }) } };
  assert.equal(DR.sizeFindings([rec({ kind: "secondary", width: 900, h: 38.6 })], canon).length, 0);
  assert.equal(DR.sizeFindings([rec({ kind: "secondary", width: 900, h: 40 })], canon).length, 1);
});
test("size: a control with no canonical kind fails", () => {
  assert.match(DR.sizeFindings([rec({ kind: null, noKind: true })], CANON)[0].got, /no canonical kind/);
});
test("primary: two enabled visible primaries on one page fail, samples do not count, the excused one is reported", () => {
  const p = o => rec({ kind: "primary", enabled: true, visible: true, sample: false, ...o });
  const f = DR.primaryFindings([p({ sel: "a" }), p({ sel: "b", drift: [{ id: "D5", rules: ["primary"] }] }), p({ sel: "c", sample: true })]);
  assert.deepStrictEqual(f.map(x => x.sel), ["b"]);
  assert.equal(DR.primaryFindings([p({}), p({ page: "/names 1440 light" })]).length, 0);
});
test("disabled, pre-selected, motion, colour and contrast findings, in rule order", () => {
  const f = DR.findings([
    rec({ disabled: true, reasonOk: false }), rec({ disabled: true, reasonOk: true }),
    rec({ decision: true, preset: true }), rec({ decision: true, preset: false }),
    rec({ motion: "0.15s / none 0s 1" }),
    rec({ colour: [{ token: "accent", prop: "background-color" }] }),
    rec({ textRatio: 4.49 }), rec({ textRatio: 4.5 }), rec({ edgeRatio: 2.99 }), rec({ edgeRatio: 3 }),
  ], CANON);
  assert.deepStrictEqual(f.map(x => x.rule), ["colour", "disabled", "preselect", "motion", "contrast", "contrast"]);
});
test("colour: one accent rule on the names page: the card while no row is open, else an open row still to decide", () => {
  // ADR 0093 Names 2: with a row open the card's rule turns ink and the open to-decide row holds the accent
  const rule = DR.COLOUR_RULES.find(r => r.token === "accent" && r.props.includes("border-top-color"));
  const parts = rule.allow.split(/,\s*(?![^(]*\))/);
  const cards = parts.filter(p => /card|nrow|entity/.test(p));
  assert.deepStrictEqual(cards, [".card-rule.needs", ".work:not(:has(.nrow.open)) > .ncard", ".nrow.open[data-group='card']"]);
});
test("judge: a drift case excuses only its own rules; a checked case that matched nothing is stale", () => {
  const drift = [{ id: "D1", selectors: [".x"], rules: ["size"] }, { id: "D9", selectors: [".y"], rules: ["colour"] },
                 { id: "R2", selectors: [], rules: [] }];
  const on = [{ id: "D1", rules: ["size"] }];
  const j = DR.judge([{ rule: "size", sel: ".x", drift: on }, { rule: "contrast", sel: ".x", drift: on }], drift, ["D1", "D9"]);
  assert.deepStrictEqual(j.drifts.map(x => x.id), ["D1"]);
  assert.deepStrictEqual(j.fails.map(x => x.rule), ["contrast"]);
  assert.deepStrictEqual(j.stale.map(x => x.id), ["D9"]);
});
test("judge: a case whose selectors matched nothing on any page is stale, whatever its rules; no selectors, never", () => {
  // spec "The size and consistency test": a drift entry that no longer matches anything fails as stale
  const drift = [{ id: "D7", selectors: [".gone:hover"], rules: [] }, { id: "D8", selectors: ["h3 .badge"], rules: [] },
                 { id: "R2", selectors: [], rules: [] }, { id: "D1", selectors: [".x"], rules: ["size"] }];
  const j = DR.judge([], drift, new Set(["D8"]));
  assert.deepStrictEqual(j.stale.map(x => x.id), ["D7", "D1"]);
  assert.match(j.stale[0].why, /matched nothing/);
});
test("keep circle: ink off --fleet-head or halo off --fleet-stage is colour; a drawing time is motion", () => {
  // ADR 0092 Task 3: the check runs under reduced motion, where --dur is 0
  const HEAD = "rgb(243, 239, 230)", STAGE = "rgb(27, 24, 19)";
  const c = o => rec({ circle: { ink: HEAD, halo: STAGE, dur: "0s", want: { ink: HEAD, halo: STAGE }, ...o } });
  assert.deepStrictEqual(DR.circleFindings([c({})]), []);
  const f = DR.circleFindings([c({ ink: "rgb(194, 80, 31)" }), c({ halo: HEAD }), c({ dur: "0s, 0.25s" }), rec({})]);
  assert.deepStrictEqual(f.map(x => x.rule), ["colour", "colour", "motion"]);
  assert.match(f[0].got, /ink rgb\(194, 80, 31\).*--fleet-head/);
  assert.match(f[1].got, /halo .*--fleet-stage/);
  assert.match(f[2].got, /0\.25s/);
  assert.deepStrictEqual(DR.findings([c({ ink: STAGE })], CANON).map(x => x.rule), ["colour"]);
  assert.deepStrictEqual(DR.CIRCLE, { sel: ".gp", ink: ".gp-ink", halo: ".gp-halo", tokens: { ink: "fleet-head", halo: "fleet-stage" } });
  assert.ok(DR.KINDS.some(([k, s]) => k === "keep-circle" && s === DR.CIRCLE.sel));
});
test("kinds: the chapter's row button is sized before secondary; its strip block is a chart mark, not sized", () => {
  const at = k => DR.KINDS.findIndex(([x]) => x === k);
  assert.ok(at("row-button") >= 0 && at("row-button") < at("secondary"));
  assert.ok(at("strip-block") >= 0 && at("strip-block") < at("secondary"));
  assert.ok(DR.SIZED.includes("row-button") && !DR.SIZED.includes("strip-block"));
  assert.deepStrictEqual(DR.KINDS.filter(([k]) => k === "row-button" || k === "strip-block"),
                         [["row-button", ".rowbtn"], ["strip-block", ".cstrip .sb"]]);
});
test("kinds: an image button on the stage is an image button, not a stage button; the tile's frame is edged", () => {
  const at = k => DR.KINDS.findIndex(([x]) => x === k);
  assert.ok(at("image-button") >= 0 && at("image-button") < at("stage-button"));
  assert.ok(at("segment") < at("stage-button"));
  assert.match(DR.EDGED, /figure\.tile \.tframe/);
  assert.doesNotMatch(DR.EDGED, /figure\.cand/);
});
test("stripUserAction: hover, focus and active go; a bare state becomes *; other pseudo-classes stay", () => {
  assert.equal(DR.stripUserAction(".bible .cands .row button:hover:not(:disabled)"), ".bible .cands .row button:not(:disabled)");
  assert.equal(DR.stripUserAction(".ncard .field:focus"), ".ncard .field");
  assert.equal(DR.stripUserAction("a:focus-visible, b:active"), "a, b");
  assert.equal(DR.stripUserAction(".a > :hover"), ".a > *");
  assert.equal(DR.stripUserAction(":focus-visible"), "*");
  assert.equal(DR.stripUserAction(".w:focus-within"), ".w:focus-within");
});

// chapter-plan.js: the chapter view's words, ranges, hash and anchors (ADR 0093)
const CP = load("chapter-plan.js").ChapterPlan;
test("ChapterPlan.clock and range floor whole seconds", () => {
  assert.equal(CP.clock(59.9), "0:59");
  assert.equal(CP.clock(252), "4:12");
  assert.equal(CP.range(84, 252), "1:24 to 4:12");
});
test("ChapterPlan.word: a word only when the scene needs you", () => {
  assert.deepEqual(plain(CP.word("conflict")), ["bad", "problem"]);
  assert.deepEqual(plain(CP.word("new")), ["todo", "to review"]);
  assert.deepEqual(plain(CP.word("low")), ["todo", "to review"]);
  assert.deepEqual(plain(CP.word("neighbour")), ["todo", "neighbour changed"]);
  assert.deepEqual(plain(CP.word("stale")), ["stale", "stale"]);
  assert.deepEqual(plain(CP.word("leftover")), ["todo", "to review"]);
  assert.equal(CP.word("done"), null);
  assert.equal(CP.word("muted"), null);
});
test("ChapterPlan.acceptanceNote words only the sides outside the band", () => {
  assert.equal(CP.acceptanceNote({ start_frames: -1, end_frames: 4, start_out: false, end_out: true }),
    "The run moved the end 0.07 s from your border.");
  assert.equal(CP.acceptanceNote({ start_frames: -3, end_frames: 4, start_out: true, end_out: true }),
    "The run moved the start 0.05 s and the end 0.07 s from your border.");
  assert.equal(CP.acceptanceNote({ start_frames: 1, end_frames: 0, start_out: false, end_out: false }), null);
  assert.equal(CP.acceptanceNote(null), null);
});
const DATA = {
  scenes: [{ scene: "d1-s001", start: 0, end: 12 }, { scene: "d1-s002", start: 12, end: 34 },
           { scene: "d1-s003", start: 40, end: 58 }],
  leftovers: [{ start: 34, end: 38, url: "/leftover/d1/34.000-38.000" }],
  skipped: [{ id: "d1-x001", start: 38, end: 40 }],
};
test("ChapterPlan.items are in story order with their keys", () => {
  assert.deepEqual(plain(CP.items(DATA).map(i => [i.kind, i.key])),
    [["scene", "d1-s001"], ["scene", "d1-s002"], ["leftover", "34.000-38.000"], ["skipped", "d1-x001"],
     ["scene", "d1-s003"]]);
  assert.equal(CP.address("/leftover/d1/34.000-38.000"), "34.000-38.000");
});
test("ChapterPlan hash round-trips and rejects junk", () => {
  assert.deepEqual(plain(CP.parseHash("#s=d1-s003")), { kind: "s", value: "d1-s003" });
  assert.deepEqual(plain(CP.parseHash("#l=Wp__%3A4")), { kind: "l", value: "Wp__:4" });
  assert.equal(CP.parseHash("#q=1"), null);
  assert.equal(CP.parseHash(""), null);
  assert.equal(CP.formatHash({ kind: "l", value: "Wp__:4" }), "#l=Wp__%3A4");
});
test("ChapterPlan.resolve keeps, re-finds by midpoint, or falls back", () => {
  const items = CP.items(DATA), lines = [{ event: "E", order: 4, t: 14 }];
  assert.deepEqual(plain(CP.resolve({ kind: "s", value: "d1-x001" }, items, lines, "d1-s002")), { kind: "s", value: "d1-x001" });
  assert.deepEqual(plain(CP.resolve({ kind: "l", value: "E:4" }, items, lines, null)), { kind: "l", value: "E:4" });
  // a leftover made into a scene: its old range now lies in d1-s002
  assert.deepEqual(plain(CP.resolve({ kind: "x", value: "20.000-30.000" }, items, lines, null)), { kind: "s", value: "d1-s002" });
  assert.deepEqual(plain(CP.resolve({ kind: "x", value: "34.000-38.000" }, items, lines, null)), { kind: "x", value: "34.000-38.000" });
  assert.deepEqual(plain(CP.resolve({ kind: "s", value: "gone" }, items, lines, "d1-s003")), { kind: "s", value: "d1-s003" });
  assert.deepEqual(plain(CP.resolve(null, items, lines, null)), { kind: "s", value: "d1-s001" });
  assert.equal(CP.resolve(null, [], [], null), null);
});
test("ChapterPlan.anchorOf puts the narrow panel under a row", () => {
  const items = CP.items(DATA);
  assert.equal(CP.anchorOf(items, "d1-s002"), "d1-s002");
  assert.equal(CP.anchorOf(items, "34.000-38.000"), "34.000-38.000");
  assert.equal(CP.anchorOf(items, "d1-x001"), "34.000-38.000");
  assert.equal(CP.anchorOf([{ kind: "skipped", key: "k" }], "k"), null);
});
test("ChapterPlan.parseKeys and choiceFact", () => {
  assert.deepEqual(plain(CP.parseKeys(" E:4, ,E:5,E:4 ")), ["E:4", "E:5"]);
  assert.equal(CP.choiceFact({ keys: [], none: true }), "No choices");
  assert.equal(CP.choiceFact({ keys: ["E:4"], none: false }), "1 choice line");
  assert.equal(CP.choiceFact({ keys: ["E:4", "E:5"], none: false }), "2 choice lines");
  assert.equal(CP.choiceFact({ keys: [], none: false }), "");
});

// pass2-plan.js: the pass 2 page's rules, one text at a time (ADR 0093)
const P2 = load("pass2-plan.js").Pass2Plan;
const P2T = [
  { id: "orientation", sampled: true, proposes: false, suggested: null, bcap: 10, fcap: 20 },
  { id: "box:e:3", sampled: false, proposes: true, suggested: "detail", bcap: 10, fcap: 20 },
  { id: "silent:1", sampled: false, proposes: true, suggested: "essential", bcap: 10, fcap: 20 },
];
const p2state = () => ({
  texts: { orientation: { brief: "a", full: "b" }, "box:e:3": { brief: "c", full: "d" }, "silent:1": { brief: "e", full: "f" } },
  imp: { orientation: null, "box:e:3": null, "silent:1": null },
  ver: { orientation: null, "box:e:3": null, "silent:1": null },
});
const p2clone = o => JSON.parse(JSON.stringify(o));

test("pass2 nextOpen: the next text that misses something, wrapping; it stays when no other does", () => {
  assert.equal(P2.nextOpen(["", "verdict", "over"], 0), 1);
  assert.equal(P2.nextOpen(["", "", "over"], 0), 2);
  assert.equal(P2.nextOpen(["importance", "", ""], 2), 0);
  assert.equal(P2.nextOpen(["", "verdict", ""], 1), 1);
  assert.equal(P2.nextOpen([], 0), 0);
});
test("pass2 missingOf: over a cap, then importance, then a verdict where one is asked", () => {
  const cur = p2state(), [o, box] = P2T;
  assert.equal(P2.missingOf(o, cur, false), "verdict");
  cur.ver.orientation = "unsure";
  assert.equal(P2.missingOf(o, cur, false), "verdict"); // unsure still needs a decision, as the queue says
  cur.ver.orientation = "correct";
  assert.equal(P2.missingOf(o, cur, false), "");
  assert.equal(P2.missingOf(box, cur, false), "importance");
  cur.imp["box:e:3"] = "detail";
  assert.equal(P2.missingOf(box, cur, false), ""); // outside the sample: no verdict asked
  assert.equal(P2.missingOf(box, cur, true), "verdict");
  cur.texts["box:e:3"].full = "y".repeat(21);
  assert.equal(P2.missingOf(box, cur, true), "over");
});
test("pass2 everyone: a Wrong here or elsewhere in the chapter makes every text ask", () => {
  const cur = p2state();
  assert.equal(P2.everyone(P2T, cur, false), false);
  assert.equal(P2.everyone(P2T, cur, true), true);
  cur.ver["silent:1"] = "wrong";
  assert.equal(P2.everyone(P2T, cur, false), true);
});
test("pass2 toggle: pressing the pressed value clears it", () => {
  assert.equal(P2.toggle(null, "correct"), "correct");
  assert.equal(P2.toggle("correct", "correct"), null);
  assert.equal(P2.toggle("correct", "wrong"), "wrong");
});
test("pass2 tooLong: a brief past its room, and never a text without one", () => {
  assert.equal(P2.tooLong("x".repeat(10), 10), false);
  assert.equal(P2.tooLong("x".repeat(11), 10), true);
  assert.equal(P2.tooLong("x", 0), true); // no room at all
  assert.equal(P2.tooLong("x".repeat(99), null), false);
});
test("pass2 counter: nothing far from the cap, 'N left' from 80%, 'N over' past it", () => {
  assert.deepEqual(plain(P2.counter(7, 10)), { text: "", over: false });
  assert.deepEqual(plain(P2.counter(8, 10)), { text: "2 left", over: false });
  assert.deepEqual(plain(P2.counter(10, 10)), { text: "0 left", over: false });
  assert.deepEqual(plain(P2.counter(22, 10)), { text: "12 over", over: true });
});
test("pass2 primaryState: Save is off only when it would change nothing", () => {
  const cur = p2state(), saved = p2clone(cur), none = { reviewed: false, draft: false };
  assert.deepEqual(plain(P2.primaryState(P2T, cur, saved, none)), { disabled: true, why: "Nothing to save yet" });
  cur.texts["box:e:3"].brief = "x".repeat(22); // unfinished and over its cap: still saved, as a draft
  assert.deepEqual(plain(P2.primaryState(P2T, cur, saved, none)), { disabled: false, why: "" });
  assert.equal(P2.complete(P2T, cur), false);
  cur.texts["box:e:3"].brief = "c";
  cur.imp["box:e:3"] = "detail"; cur.imp["silent:1"] = "essential";
  assert.equal(P2.complete(P2T, cur), true);
  const same = p2clone(cur);
  assert.equal(P2.primaryState(P2T, cur, same, none).disabled, false); // never reviewed: a first confirm is allowed
  assert.equal(P2.primaryState(P2T, cur, same, { reviewed: true, draft: true }).disabled, false); // finishes a draft
  assert.deepEqual(plain(P2.primaryState(P2T, cur, same, { reviewed: true, draft: false })), { disabled: true, why: "Saved; nothing new" });
  assert.equal(P2.primaryState([], { texts: {}, imp: {}, ver: {} }, { texts: {}, imp: {}, ver: {} }, none).disabled, true);
});
test("pass2 changes: texts, importance and verdicts counted apart", () => {
  const saved = p2state(), cur = p2clone(saved);
  assert.deepEqual(plain(P2.changes(P2T, cur, saved)), { t: 0, i: 0, v: 0, n: 0 });
  cur.texts.orientation.brief = "z"; cur.texts.orientation.full = "zz"; // one text, however many fields
  cur.imp["box:e:3"] = "detail"; cur.ver.orientation = "correct"; cur.ver["silent:1"] = "wrong";
  assert.deepEqual(plain(P2.changes(P2T, cur, saved)), { t: 1, i: 1, v: 2, n: 4 });
});
test("pass2 saveBody: every text; importance and verdicts only when one changed, each as the whole map", () => {
  const saved = p2state();
  saved.imp = { orientation: null, "box:e:3": "detail", "silent:1": "essential" };
  const cur = p2clone(saved);
  assert.deepEqual(plain(P2.saveBody("review", P2T, cur, saved, { base: "b", draft: false })), { action: "review", base: "b", texts: [
    { id: "orientation", brief: "a", full: "b" },
    { id: "box:e:3", brief: "c", full: "d", importance: "detail" },
    { id: "silent:1", brief: "e", full: "f", importance: "essential" }] });
  cur.imp["box:e:3"] = "essential"; cur.ver.orientation = "correct";
  const body = plain(P2.saveBody("review", P2T, cur, saved, { base: "b", draft: false }));
  assert.deepEqual(body.importance, { "box:e:3": "essential", "silent:1": "essential" });
  assert.deepEqual(body.verdicts, { orientation: "correct" });
  const was = p2clone(cur);
  cur.ver.orientation = null; // pressing the pressed verdict cleared it: the whole map, now empty
  assert.deepEqual(plain(P2.saveBody("review", P2T, cur, was, { base: "b", draft: false })).verdicts, {});
});
test("pass2 saveBody: a draft carries unanswered importance as null; a review that ends a draft confirms it", () => {
  const cur = p2state(), saved = p2clone(cur);
  cur.imp["box:e:3"] = "detail";
  const d = plain(P2.saveBody("draft", P2T, cur, saved, { base: "b", draft: false }));
  assert.deepEqual([d.action, d.texts.map(t => t.importance), d.importance], ["draft", [undefined, "detail", null], undefined]);
  cur.imp["silent:1"] = "essential";
  assert.deepEqual(plain(P2.saveBody("review", P2T, cur, p2clone(cur), { base: "b", draft: true })).importance, { "box:e:3": "detail", "silent:1": "essential" });
});
test("pass2 merge: what was changed here stays; everything else is taken from the server", () => {
  const saved = p2state(), cur = p2clone(saved), fresh = p2clone(saved);
  cur.texts.orientation.brief = "mine"; cur.imp["box:e:3"] = "detail";
  fresh.texts.orientation = { brief: "theirs", full: "theirs too" }; fresh.texts["silent:1"].brief = "new"; fresh.ver["silent:1"] = "wrong";
  const m = plain(P2.merge(cur, saved, fresh));
  assert.deepEqual(m.texts.orientation, { brief: "mine", full: "theirs too" });
  assert.deepEqual([m.texts["silent:1"].brief, m.imp["box:e:3"], m.ver["silent:1"]], ["new", "detail", "wrong"]);
});
test("pass2 merge: an unsaved verdict does not move onto words it was not given to", () => {
  const saved = p2state();
  saved.ver.orientation = "wrong";
  const cur = p2clone(saved), fresh = p2clone(saved);
  cur.ver.orientation = "correct";
  assert.equal(P2.merge(cur, saved, fresh).ver.orientation, "correct"); // the same words: kept
  fresh.texts.orientation.brief = "theirs";
  assert.equal(P2.merge(cur, saved, fresh).ver.orientation, "wrong");
  cur.texts.orientation.brief = "mine"; // the reviewer's own words stay, and so does the verdict on them
  assert.equal(P2.merge(cur, saved, fresh).ver.orientation, "correct");
});
test("pass2 restAnswers: the suggestion for each unanswered text that asks for importance", () => {
  const cur = p2state();
  cur.imp["box:e:3"] = "essential";
  assert.deepEqual(plain(P2.restAnswers(P2T, cur)), { "silent:1": "essential" });
  assert.deepEqual(plain(P2.restAnswers([{ ...P2T[1], suggested: null }], p2state())), {});
});
test("pass2 savedMessage: the parts that changed, or Review saved.", () => {
  assert.equal(P2.savedMessage({ t: 2, i: 0, v: 5 }), "Review saved: 2 texts, 5 verdicts.");
  assert.equal(P2.savedMessage({ t: 1, i: 2, v: 1 }), "Review saved: 1 text, 2 importance, 1 verdict.");
  assert.equal(P2.savedMessage({ t: 0, i: 0, v: 0 }), "Review saved.");
  assert.equal(P2.savedMessage({ t: 1, i: 0, v: 0 }, "Draft saved"), "Draft saved: 1 text.");
});
test("pass2 progressLine says what is left", () => {
  const cur = p2state();
  assert.equal(P2.progressLine(P2T, cur, false), "2 need an importance, 1 needs a verdict.");
  cur.texts["box:e:3"].brief = "x".repeat(11);
  cur.imp["silent:1"] = "detail";
  assert.equal(P2.progressLine(P2T, cur, true), "1 is too long, 1 needs an importance, 3 need a verdict.");
  cur.texts["box:e:3"].brief = "c"; cur.imp["box:e:3"] = "detail"; cur.ver.orientation = "correct";
  assert.equal(P2.progressLine(P2T, cur, false), "Nothing left to check.");
  assert.equal(P2.progressLine([], cur, false), "No texts in this draft.");
});
test("pass2 keyAction: J K 1 2 3 E D U; nothing while typing or with a modifier; E and D only where asked", () => {
  const k = (key, o = {}) => P2.keyAction(key, { typing: false, mods: false, proposes: true, asks: true, ...o });
  assert.deepEqual(["j", "J", "k", "u", "1", "2", "3", "e", "d"].map(x => k(x)),
                   ["next", "next", "prev", "undo", "verdict:correct", "verdict:wrong", "verdict:unsure",
                    "importance:essential", "importance:detail"]);
  assert.equal(k("e", { proposes: false }), null);
  assert.equal(k("1", { asks: false }), null); // no verdict asked of this text
  assert.equal(k("1", { typing: true }), null);
  assert.equal(k("j", { mods: true }), null);
  for (const x of ["4", "F1", "Enter", "x", ""]) assert.equal(k(x), null, x);
});

// listen-review.js: the listening room's page rules (ADR 0093)
const LR = load("pass2join.js", "pass2-plan.js", "listen-plan.js", "listen-review.js").ListenReview;
const DOC_V2 = { schema: "pass2-v2", kind: "evt", entries: [
  { id: "orientation", seq: 1, type: "orientation", importance: "essential", brief: "Morning.", full: "Morning in a square.", shots: [1] },
  { id: "box:demo_002:3", seq: 2, type: "box", event: "demo_002", order: 3, importance: "essential", brief: "A satchel.", full: "A satchel on the cobbles.", shots: [2] },
  { id: "silent:1", seq: 3, type: "silent", importance: "detail", after: "demo_002:3", offset: 0, room: 2.5, fits_chars: 37, brief: "Pigeons.", full: "Pigeons circle.", shots: [3] },
  { id: "box:demo_002:4", seq: 4, type: "box", event: "demo_002", order: 4, importance: "detail", brief: "A bell.", full: "A bell rings.", shots: [4] },
] };
const ROOM_B = { ...ROOM, lines: [{ ...ROOM.lines[0], speaker: "Bram" }, ROOM.lines[1]] };
const V1_DOC = { summary: ENTRIES.summary, lines: ENTRIES.lines };

test("mss: whole seconds rounded down, never 0:60", () => {
  for (const [t, want] of [[0, "0:00"], [4.9, "0:04"], [59.99, "0:59"], [60, "1:00"], [754.2, "12:34"], [-1, "0:00"]])
    assert.equal(LR.mss(t), want, String(t));
});

test("placeOf says where a text sits in words, never an id", () => {
  const items = LR.itemsOf(DOC_V2);
  assert.deepEqual(plain(items.map(i => LR.placeOf(i, ROOM_B))),
    ["Scene opening", "At Bram's line", "Quiet moment after line 3", "At line 4"]);
  assert.equal(LR.placeOf({ id: "c", type: "choice", key: "demo_002:3" }, ROOM_B), "At Bram's choice");
  assert.equal(LR.placeOf({ id: "c", type: "choice", key: "demo_002:4" }, ROOM_B), "At the choice at line 4");
  assert.equal(LR.placeOf({ id: "card", type: "card" }, ROOM_B), "Before playback");
  assert.equal(LR.placeOf({ id: "recap", type: "recap" }, MOVIE), "After the movie");
  assert.equal(LR.placeOf({ id: "silent:2", type: "silent", at: 6.2 }, MOVIE), "Quiet moment at 0:06");
  assert.equal(LR.placeOf({ id: "silent:3", type: "silent" }, ROOM_B), "Quiet moment before line 1");
  assert.equal(LR.placeOf({ id: "summary" }, EVT), "Scene opening");
  assert.equal(LR.placeOf({ id: "demo_002:4", event: "demo_002", order: 4 }, EVT), "At Bram's line");
  assert.equal(LR.placeOf({ id: "demo_001:1", event: "demo_001", order: 1, at: 6.2, gap: 1.3 }, MOVIE), "Quiet moment after line 1");
  for (const i of items) assert.ok(!/demo_|box:|silent:/.test(LR.placeOf(i, ROOM_B)));
});

test("scriptRows: the lines and the texts in time order, a text after its line", () => {
  const ids = rows => plain(rows.map(r => (r.kind === "line" ? `line ${r.key}` : r.id)));
  assert.deepEqual(ids(LR.scriptRows(ROOM_B, LR.itemsOf(DOC_V2))),
    ["orientation", "line demo_002:3", "box:demo_002:3", "silent:1", "line demo_002:4", "box:demo_002:4"]);
  assert.deepEqual(ids(LR.scriptRows(EVT, LR.itemsOf(V1_DOC))),
    ["summary", "line demo_002:3", "demo_002:3", "line demo_002:4", "demo_002:4", "line demo_002:5"]);
});

test("heard: the events that say a text in place, and the texts the mod says at these switches", () => {
  const ent = LP.sourceOf(DOC_V2, null);
  assert.equal(LR.heardIdOf({ kind: "describe", key: "box:demo_002:3" }, ent), "box:demo_002:3");
  assert.equal(LR.heardIdOf({ kind: "summary", key: "orientation" }, ent), "orientation");
  assert.equal(LR.heardIdOf({ kind: "gap", key: "silent:1" }, ent), "silent:1");
  assert.equal(LR.heardIdOf({ kind: "open", key: "demo_002:4", entry: true }, ent), "box:demo_002:4");
  assert.equal(LR.heardIdOf({ kind: "open", key: "demo_002:3", entry: false }, ent), null);
  assert.equal(LR.heardIdOf({ kind: "voice-end", key: "demo_002:3" }, ent), null);
  assert.equal(LR.idOf(ent, "demo_002:3"), "box:demo_002:3");
  assert.equal(LR.idOf(LP.sourceOf(V1_DOC, null), "demo_002:3"), "demo_002:3");
  // at verbosity essential the detail quiet moment is never said: it is not counted (spec Risks)
  assert.deepEqual(plain([...LR.hearable(ROOM_B, ent, SWT)]),
    [["orientation", 0], ["box:demo_002:3", 4], ["box:demo_002:4", 11]]);
  assert.ok(LR.hearable(ROOM_B, ent, { ...SWT, verbosity: "every" }).has("silent:1"));
  const hear = new Map([["a", 0], ["b", 4], ["c", 11]]);
  assert.equal(LR.firstUnheardAt(hear, new Set(["a"])), 4);
  assert.equal(LR.firstUnheardAt(hear, new Set(["a", "b", "c"])), null);
  assert.equal(LR.heardCount(hear, new Set(["a", "gone"])), 1); // a text no longer said here does not count
  assert.equal(LR.heardStoreKey("d1-s003", "ab12"), "fleet-listen-heard:d1-s003:ab12");
  assert.equal(LR.heardStoreKey("d1-s003", ""), "fleet-listen-heard:d1-s003:none");
});

test("primaryState: listen first, then mark; edits, a missing importance and a done review block marking", () => {
  const S = { hasV2: true, total: 3, heard: 0, dirty: 0, missing: 0, reviewed: false };
  const p = s => plain(LR.primaryState({ ...S, ...s }));
  const mark = (disabled, why) => ({ label: "Mark texts reviewed", act: "mark", disabled, why });
  assert.deepEqual(p({ hasV2: false, heard: 1 }), { label: "Play from start", act: "play", disabled: false, why: "" });
  assert.deepEqual(p({}), { label: "Play from start", act: "play", disabled: false, why: "0 of 3 texts heard" });
  assert.deepEqual(p({ heard: 2 }), { label: "Keep listening", act: "keep", disabled: false, why: "2 of 3 texts heard" });
  assert.deepEqual(p({ heard: 3, dirty: 2, missing: 1 }), mark(true, "Save your edits first"));
  assert.deepEqual(p({ heard: 3, missing: 2 }), mark(true, "2 texts need an importance"));
  assert.deepEqual(p({ heard: 3, missing: 1 }), mark(true, "1 text needs an importance"));
  assert.deepEqual(p({ heard: 3, reviewed: true }), mark(true, "Reviewed on this pass 2 draft"));
  assert.deepEqual(p({ heard: 3 }), mark(false, ""));
  assert.equal(p({ total: 0 }).act, "mark"); // nothing said in place at these switches: nothing to wait for
});

test("the editor's counter shows only near the cap; the fit is a fact; caps by type", () => {
  assert.deepEqual(plain(LR.counter(79, 100)), { text: "", over: false });
  assert.deepEqual(plain(LR.counter(80, 100)), { text: "20 left", over: false });
  assert.deepEqual(plain(LR.counter(100, 100)), { text: "0 left", over: false });
  assert.deepEqual(plain(LR.counter(103, 100)), { text: "3 over", over: true });
  assert.equal(LR.fitFact(DOC_V2.entries[2], 15), "The quiet moment fits about 37 characters");
  assert.equal(LR.fitFact(DOC_V2.entries[1], 15), "");
  assert.equal(LR.fitFact({ id: "demo_001:1", event: "demo_001", order: 1, at: 6.2, gap: 1.3 }, 15),
    "The quiet moment fits about 19 characters");
  assert.deepEqual(plain(LR.capsOf(DOC_V2.entries[2], DEFAULTS)), [100, 200]);
  assert.deepEqual(plain(LR.capsOf({ id: "summary" }, DEFAULTS)), [120, 400]);
  assert.deepEqual(plain(LR.capsOf({ id: "demo_002:3", event: "demo_002", order: 3 }, DEFAULTS)), [120, 200]);
});

test("answers: pass 2's importance is yours or empty (the model's is a suggestion); the draft's is its own", () => {
  const corr = { entries: [
    { id: "orientation", brief: "Dawn.", full: "Dawn in a square." },
    { id: "box:demo_002:3", brief: "A satchel.", full: "A satchel on the cobbles.", importance: "detail" },
    { id: "silent:1", brief: "Pigeons.", full: "Pigeons circle.", importance: "essential" },
    { id: "box:demo_002:4", brief: "A bell.", full: "A bell rings.", importance: "detail" } ] };
  const fresh = plain(LR.answersOf(DOC_V2, null, "machine"));
  assert.deepEqual(fresh["box:demo_002:3"], { brief: "A satchel.", full: "A satchel on the cobbles.", importance: null });
  assert.deepEqual(fresh.orientation, { brief: "Morning.", full: "Morning in a square." });
  const saved = plain(LR.answersOf(DOC_V2, corr, "machine"));
  assert.equal(saved.orientation.brief, "Dawn.");
  assert.equal(saved["silent:1"].importance, "essential");
  assert.equal(plain(LR.answersOf(DOC_V2, null, "draft"))["box:demo_002:3"].importance, "essential");
  assert.deepEqual(plain(LR.suggestionsOf(DOC_V2)), { "box:demo_002:3": "essential", "silent:1": "detail", "box:demo_002:4": "detail" });
  assert.equal(LR.missing(fresh, DOC_V2), 3);
  assert.equal(LR.missingWhy(1), "1 text needs an importance");
  const filled = LR.useSuggested(fresh, DOC_V2);
  assert.equal(filled.n, 3);
  assert.equal(plain(filled.answers)["silent:1"].importance, "detail");
  assert.equal(fresh["silent:1"].importance, null); // a copy: the old answers stay for Undo
  const one = { ...fresh, "silent:1": { ...fresh["silent:1"], importance: "essential" } };
  assert.equal(LR.useSuggested(one, DOC_V2).n, 2);
  assert.equal(plain(LR.useSuggested(one, DOC_V2).answers)["silent:1"].importance, "essential"); // an answer stays
  assert.equal(LR.dirtyCount(fresh, fresh), 0);
  const ed = { ...fresh, orientation: { ...fresh.orientation, brief: "Noon." }, "silent:1": { ...fresh["silent:1"], importance: "detail" } };
  assert.equal(LR.dirtyCount(ed, fresh), 2);
  assert.equal(LR.dirtyCount(ed, fresh, ["brief", "full"]), 1);
  assert.deepEqual(plain(LR.bodyOf(DOC_V2, saved)).entries[0], { id: "orientation", brief: "Dawn.", full: "Dawn in a square." });
  assert.deepEqual(plain(LR.bodyOf(DOC_V2, fresh)).entries[1],
    { id: "box:demo_002:3", brief: "A satchel.", full: "A satchel on the cobbles.", importance: null });
  assert.deepEqual(plain(LR.bodyOf(V1_DOC, LR.answersOf(V1_DOC, null, "draft"))), { summary: { brief: "Summary.", full: "Summary, in full." },
    lines: [{ event: "demo_002", order: 3, brief: "Three.", full: "Three, in full." }, { event: "demo_002", order: 4, brief: "Four.", full: "Four, in full." }] });
});

test("save words, and the texts over a voice", () => {
  assert.equal(LR.saveMessage(["draft", "machine"]), "Draft and pass 2 edits saved.");
  assert.equal(LR.saveMessage(["draft"]), "Draft saved.");
  assert.equal(LR.saveMessage(["machine"]), "Pass 2 edits saved.");
  assert.deepEqual(plain([...LR.overVoiceIds([{ key: "a", overVoice: true }, { key: "b", overVoice: false }, { key: "", overVoice: true }])]), ["a"]);
});

// editor-plan.js: the scene editor's rules (ADR 0100), a mirror of pass2rules.validate_answer checked on the
// golden files the worker and the review app share, and the page's choices
const EP = load("pass2join.js", "listen-plan.js", "editor-plan.js").EditorPlan;
const SCAF = JSON.parse(readFileSync(join(REVIEW, "src", "fleet_review", "scaffolding.json"), "utf8"));
const SC = { patterns: SCAF.patterns, allowed: SCAF.allowed_tokens };
const V2_DIR = join(GOLDEN, "..", "pass2v2");
const V2_FILES = readdirSync(V2_DIR).filter(f => /^validate-v2-.*\.json$/.test(f)).sort();
test("editor: the validate-v2 golden files are there", () => assert.equal(V2_FILES.length, 27));
for (const f of V2_FILES) {
  const c = JSON.parse(readFileSync(join(V2_DIR, f), "utf8"));
  test(`editor validate: ${f}`, () => {
    const got = EP.validateAnswer(c.answer, c.kind, c.skeleton, c.checks, { ...DEFAULTS, ...c.config }, SC, false);
    const key = p => `${p.path} ${p.code}`;
    assert.deepStrictEqual(plain(got).map(key).sort(), c.expect.map(key).sort());
  });
}

test("editor: a script run names the copied words; a guarded name names who", () => {
  const sk = [{ id: "silent:1", seq: 1, type: "silent", shots: [1] }];
  const checks = { guarded: ["Tam"], shown: { "silent:1": [] }, script: ["Then we row before it does."],
    literals: [], marks: [], exact: [] };
  const answer = { entries: [{ id: "silent:1", brief: "Tam waits.", full: "Then we row before it does, says nobody.", importance: "detail" }] };
  const got = plain(EP.validateAnswer(answer, "movie", sk, checks, DEFAULTS, SC, false));
  const by = Object.fromEntries(got.map(p => [p.code, p]));
  assert.deepStrictEqual(by.name.names, ["Tam"]);
  assert.deepStrictEqual(by["script-run"].run, ["then", "we", "row", "before", "it", "does"]);
  assert.equal(EP.noteOf({ ...by.name, field: "brief" }), "names someone not shown yet: Tam.");
  assert.equal(EP.noteOf({ ...by["script-run"], field: "full" }), "repeats 6 or more script words: “then we row before it does”.");
  assert.equal(EP.noteOf({ code: "brief-longer", field: "brief" }), "brief longer than full.");
  assert.equal(EP.noteOf({ code: "empty", field: "full" }), "full is empty.");
  assert.equal(EP.noteOf({ code: "importance", field: "importance" }), "needs an importance: essential or detail.");
  assert.equal(EP.noteOf({ code: "cap", field: "brief" }), null);
  // ADR 0136: a movie's setup note points to the recap; an in-engine scene has no recap
  const setup = { code: "setup", field: "full" };
  assert.equal(EP.noteOf(setup, "movie"), "full is the setup only: at most two sentences. Move the rest to the recap.");
  assert.equal(EP.noteOf(setup, "evt"), "full is the setup only: at most two sentences.");
  assert.equal(EP.noteOf(setup), "full is the setup only: at most two sentences. Move the rest to the recap.");
});

test("the editor's span for an in-engine quiet moment with no time is the whole scene (ADR 0136)", () => {
  assert.deepStrictEqual(plain(EP.spanOf({ type: "silent", room: 2 }, undefined, 60)), [0, 60]);
  assert.deepStrictEqual(plain(EP.spanOf({ type: "silent", at: 4, gap: 2, room: 2 }, undefined, 60)), [4, 6]);
});

test("editor: a draft's answer, and problems by entry", () => {
  const draft = { kind: "movie", entries: [
    { id: "card", type: "card", seq: 1, shots: [], importance: "essential", brief: "A", full: "AB" },
    { id: "silent:1", type: "silent", seq: 2, shots: [2], at: 4, gap: 2, room: 2, importance: null, brief: "", full: "" }] };
  assert.deepStrictEqual(plain(EP.answersOf(draft)), [{ id: "card", brief: "A", full: "AB" },
    { id: "silent:1", brief: "", full: "", importance: null }]);
  assert.deepStrictEqual(plain(EP.skeletonOf(draft))[1], { id: "silent:1", type: "silent", seq: 2, shots: [2], at: 4, gap: 2, room: 2 });
  const probs = EP.byEntry([{ path: "$.entries[1].brief", code: "empty" }, { path: "$.entries[id=card]", code: "missing" },
    { path: "$", code: "schema" }], EP.answersOf(draft));
  assert.deepStrictEqual(plain([...probs.keys()]), ["silent:1", "card"]);
  assert.equal(probs.get("silent:1")[0].field, "brief");
  assert.equal(EP.stateOf([]), "clean");
  assert.equal(EP.stateOf([{ code: "cap" }]), "over");
  assert.equal(EP.stateOf([{ code: "cap" }, { code: "name" }]), "problem");
});

test("editor: the counter says how far over the cap, in characters", () => {
  assert.deepStrictEqual(plain(EP.counter("  abc  ", 10)), { text: "3 / 10", over: false });
  assert.deepStrictEqual(plain(EP.counter("x".repeat(190), 180)), { text: "190 / 180 · 10 over", over: true });
  assert.deepStrictEqual(plain(EP.counter("é".repeat(3), 2)), { text: "3 / 2 · 1 over", over: true });
  assert.deepStrictEqual(plain(EP.capsOf("silent", DEFAULTS)), [DEFAULTS.silent_brief_cap, DEFAULTS.silent_full_cap]);
});

test("editor: the primary follows the state", () => {
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: true, hard: 2, inUse: false })),
    { act: "save", label: "Save", disabled: false, why: "" });
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: false, hard: 2, inUse: false })),
    { act: "use", label: EP.USE, disabled: true, why: "2 entries still have problems." });
  assert.equal(EP.primaryState({ dirty: false, hard: 1, inUse: true }).why, "1 entry still has problems.");
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: false, hard: 0, inUse: true })),
    { act: "use", label: EP.USE, disabled: true, why: "This draft is the scene's pass 2." });
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: false, hard: 0, inUse: false })),
    { act: "use", label: EP.USE, disabled: false, why: "" });
  assert.equal(EP.USE, "Use as the scene's pass 2");
});

const AGAIN = "Start again from the scene's pass 2", ANYWAY = "Use this draft anyway";
const changed = over => plain(EP.primaryState({ dirty: false, hard: 0, inUse: false, changed: true, file: true,
  againWhy: "", ...over }));

test("editor: a changed scene offers Start again, with Use anyway beside it (ADR 0147)", () => {
  assert.deepStrictEqual(changed(), { act: "again", label: AGAIN, disabled: false, why: "",
    second: { label: ANYWAY, disabled: false, why: "" } });
  assert.equal(EP.CHANGED_FACT, "This scene changed since this draft");
  assert.equal(EP.originText("pass2"), "Started from the scene's pass 2");
});

test("editor: Use anyway obeys the problem checks, Start again its own reason (ADR 0147)", () => {
  assert.deepStrictEqual(changed({ hard: 2 }).second,
    { label: ANYWAY, disabled: true, why: "2 entries still have problems." });
  assert.equal(changed({ noScript: true }).second.why, EP.NO_SCRIPT);
  const split = "This scene's entries are not today's: change its texts on its Pass 2 page.";
  assert.deepStrictEqual(changed({ againWhy: split }), { act: "again", label: AGAIN, disabled: true, why: split,
    second: { label: ANYWAY, disabled: false, why: "" } });
});

test("editor: with no file in place, Use anyway is the only and primary button (ADR 0147)", () => {
  assert.deepStrictEqual(changed({ file: false }), { act: "anyway", label: ANYWAY, disabled: false, why: "" });
  assert.deepStrictEqual(changed({ file: false, hard: 1 }),
    { act: "anyway", label: ANYWAY, disabled: true, why: "1 entry still has problems." });
});

test("editor: with no record for this draft the fact only says it may lack changes (ADR 0147)", () => {
  assert.equal(EP.changedFact({ seen_draft: true }), "This scene changed since this draft");
  assert.equal(EP.changedFact({ seen_draft: false }), "This draft may be missing changes made to this scene");
  assert.equal(EP.changedFact({ seen_draft: false, file: true, again: { why: null } }), "This draft may be missing changes made to this scene");
  assert.equal(EP.changedFact({ seen_draft: false, file: true, again: null }), "This draft has the same texts as the scene's pass 2");
});

test("editor: unsaved texts keep Save the one button on a changed scene (ADR 0147)", () => {
  assert.deepStrictEqual(changed({ dirty: true }), { act: "save", label: "Save", disabled: false, why: "" });
});

test("editor: a draft (draft=true) may hold empty texts and no importance; only shape and a bad importance block Save", () => {
  const sk = [{ id: "card", seq: 1, type: "card", shots: [] }, { id: "silent:1", seq: 2, type: "silent", shots: [1] }];
  const checks = { guarded: ["Tam"], shown: {}, script: [], literals: [], marks: [], exact: [] };
  const v = (entries, draft) => plain(EP.validateAnswer({ entries }, "movie", sk, checks, DEFAULTS, SC, draft)).map(p => p.code).sort();
  const half = [{ id: "card", brief: "", full: "Tam waits." }, { id: "silent:1", brief: "", full: "", importance: null }];
  assert.deepStrictEqual(v(half, true), ["name"]); // the problems a draft keeps are not refusals
  assert.deepStrictEqual(v(half, false), ["empty", "empty", "empty", "importance", "name"]);
  assert.deepStrictEqual(v([half[0], { ...half[1], importance: "maybe" }], true), ["importance", "name"]);
  assert.deepStrictEqual(v([half[0], { ...half[1], tone: "x" }], true), ["field", "name"]);
  assert.deepStrictEqual(v([half[0]], true), ["missing", "name"]);
  const data = { draft: { kind: "movie", entries: sk.map((e, i) => ({ ...e, ...half[i] })) }, checks, config: DEFAULTS, scaffolding: SC };
  assert.deepStrictEqual(plain(EP.saveBlocks(data, half)), []);
  assert.deepStrictEqual(plain(EP.saveBlocks(data, [half[0], { ...half[1], importance: "maybe" }])).map(p => p.code), ["importance"]);
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: true, hard: 0, inUse: false, blocked: 1 })),
    { act: "save", label: "Save", disabled: true, why: EP.SAVE_BLOCKED });
  // the server's sets win over the page's defaults (final review T9-2): the payload's save_refuses and soft
  assert.deepStrictEqual(plain(EP.saveBlocks({ ...data, save_refuses: ["field"] },
    [half[0], { ...half[1], importance: "maybe" }])), []);
  assert.equal(EP.stateOf([{ code: "cap" }]), "over");
  assert.equal(EP.stateOf([{ code: "cap" }], ["cap", "name"]), "over");
  assert.equal(EP.stateOf([{ code: "cap" }, { code: "name" }], ["cap", "name"]), "over");
  assert.equal(EP.stateOf([{ code: "name" }], []), "problem");
});

test("editor: Use without the script table is disabled with the server's reason; Save still works", () => {
  assert.deepStrictEqual(plain(EP.primaryState({ dirty: false, hard: 0, inUse: false, noScript: true })),
    { act: "use", label: EP.USE, disabled: true, why: EP.NO_SCRIPT });
  assert.equal(EP.primaryState({ dirty: false, hard: 2, inUse: false, noScript: true }).why, "2 entries still have problems.");
  assert.equal(EP.primaryState({ dirty: true, hard: 0, inUse: false, noScript: true }).label, "Save");
});

test("editor: after a Save, texts typed while it was on its way are kept", () => {
  const sent = [{ id: "a", brief: "one", full: "one more" }, { id: "b", brief: "x", full: "y", importance: null }];
  const now = [{ id: "a", brief: "one, then two", full: "one more" }, { id: "b", brief: "x", full: "y", importance: "detail" }];
  const stored = [{ id: "a", brief: "one", full: "one more" }, { id: "b", brief: "x", full: "y", importance: null }];
  assert.deepStrictEqual(plain(EP.rebase(now, sent, stored)), now);
  assert.deepStrictEqual(plain(EP.rebase(sent, sent, stored)), stored);
  // an entry the server changed and the page did not touch since takes the server's value
  assert.deepStrictEqual(plain(EP.rebase(sent, sent, [{ ...stored[0], brief: "one." }, stored[1]]))[0].brief, "one.");
});

test("editor: Next problem goes round from the current entry; none left is -1", () => {
  const s = ["clean", "problem", "clean", "over"];
  assert.equal(EP.nextProblem(s, -1), 1);
  assert.equal(EP.nextProblem(s, 1), 3);
  assert.equal(EP.nextProblem(s, 3), 1);
  assert.equal(EP.nextProblem(["clean", "clean"], 0), -1);
  assert.equal(EP.nextProblem([], -1), -1);
  assert.equal(EP.factCounts(["problem", "problem", "over", "clean", "clean", "clean", "clean", "clean"]),
    "8 entries: 2 with problems, 1 over its cap, 5 clean");
  assert.equal(EP.factCounts(["problem", "clean"]), "2 entries: 1 with a problem, 1 clean");
});

test("editor: a person's appearance shows once per scene, then only what they do", () => {
  const sh = (shot, ...people) => ({ shot, setting: "a pier", people, actions: [] });
  const notes = shots => EP.shotNotes(shots);
  // first appearance shown; a repeat (most words shared) shows only the doing
  const n = notes([sh(1, "a tall man in a grey coat (rowing)"), sh(2, "a tall man in a green coat (waving)")]);
  assert.equal(n[0], "a pier; a tall man in a grey coat (rowing)");
  assert.equal(n[1], "a pier; waving");
  // a new person (few shared words) is shown in full, next to a hidden repeat
  const m = notes([sh(1, "a tall man in a grey coat (rowing)"),
    sh(2, "a tall man in a grey coat (rowing)", "a short woman in a red scarf (watching)")]);
  assert.equal(m[1], "a pier; rowing, a short woman in a red scarf (watching)");
  // unsure (an appearance under 3 content words) is always shown, even when identical
  const u = notes([sh(1, "a man (rowing)"), sh(2, "a man (rowing)")]);
  assert.equal(u[1], "a pier; a man (rowing)");
  // a repeat with no doing adds nothing; a person without a doing is plain text
  assert.equal(notes([sh(1, "a tall man in a grey coat"), sh(2, "a tall man in a grey coat")])[1], "a pier");
  assert.equal(notes([sh(1, "a tall man in a grey coat")])[0], "a pier; a tall man in a grey coat");
  assert.deepStrictEqual(notes([]), []);
});

test("editor: sentences are counted as the Python rule counts them (ADR 0115)", () => {
  for (const [text, n] of [["One. Two! Three?", 3], ["One.  Two.\nThree", 3], ["One... Two. Three", 3], ["One. Two.", 2],
    ["One.", 1], ["A line with no end", 1], ["It is 3.5 metres to the e.g.quay. Done.", 2]])
    assert.equal(EP.sentenceCount(text), n, text);
  for (const [text, n] of [
    ["He says \"Go.\" Then he leaves. Rain.", 3],
    ["(She waits.) He leaves.", 2],
    ["Wait... he is here. Rain.", 2],
    ["Wait\u2026 he is here. Rain.", 2],
    ["Wait\u2026 He is here.", 2],
    ["Mr. Kim waits at the gate. Rain falls.", 2],
    ["Dr. A meets St. B. They nod.", 2],
    ["Mrs. A and Ms. B meet. Go.", 2],
  ]) assert.equal(EP.sentenceCount(text), n, text); // a closing quote ends one; an ellipsis before a lowercase word or a title's dot does not
  assert.equal(JSON.stringify(EP.sentencesOf('He says "Go." Mr. Kim leaves. Rain')), JSON.stringify(['He says "Go."', "Mr. Kim leaves.", "Rain"]));
  assert.equal(EP.noteOf({ code: "cue-sentences", field: "brief" }), "brief is one or two short sentences: at most two.");
  assert.equal(EP.noteOf({ code: "setup", field: "full" }), "full is the setup only: at most two sentences. Move the rest to the recap.");
});

test("editor: a movie cue spans from its time to the end of its silence (ADR 0115)", () => {
  const cue = { id: "silent:1", type: "silent", at: 6.2, shot_at: 4.0, silence_after: 1.3, shots: [2], after: "e:1" };
  assert.deepStrictEqual(plain(EP.spanOf(cue, 2, 12)), [6.2, 7.5]);
});

test("editor: spans, labels and the context of an entry", () => {
  const silent = { id: "silent:1", type: "silent", at: 6.2, gap: 1.3, room: 1.3, shots: [2], after: "e:1" };
  assert.deepStrictEqual(plain(EP.spanOf(silent, 2, 12)), [6.2, 7.5]);
  assert.deepStrictEqual(plain(EP.spanOf({ type: "card", shots: [] }, 2, 12)), [0, 2]);
  assert.deepStrictEqual(plain(EP.spanOf({ type: "card", shots: [] }, undefined, 12)), [0, 12]);
  assert.deepStrictEqual(plain(EP.spanOf({ type: "recap", shots: [] }, 2, 12)), [0, 12]);
  assert.equal(EP.mss(41.4), "0:41");
  assert.equal(EP.mss(192), "3:12");
  assert.equal(EP.labelOf(2), "Entry 3");
  const shots = [{ shot: 1, t: 0, end: 4 }, { shot: 2, t: 4, end: 8.5 }, { shot: 3, t: 8.5, end: 12 }];
  const lines = [{ key: "e:1", who: "Ilse", text: "One.", t: 2, end: 6.2 }, { key: "e:2", who: "Bram", text: "Two.", t: 7.5, end: 10 }];
  const c = plain(EP.contextOf(silent, [6.2, 7.5], shots, lines));
  assert.deepStrictEqual(c.shots.map(s => s.shot), [2]);
  assert.deepStrictEqual(c.lines, []);
  assert.equal(c.before.key, "e:1");
  const card = plain(EP.contextOf({ type: "card", shots: [] }, [0, 2], shots, lines));
  assert.deepStrictEqual(card.shots.map(s => s.shot), [1]);
  assert.equal(card.before, null);
  assert.equal(EP.shotNote({ setting: "a pier", people: ["a boatman (rowing)"], actions: ["oars dip", "gulls"] }),
    "a pier; a boatman (rowing); oars dip, gulls");
  assert.equal(EP.shotNote({ setting: "", people: [], actions: [] }), "");
  assert.equal(EP.originText("failed"), "Started from the failed answer");
  assert.equal(EP.originText(undefined), "Started blank");
});

// startEdge's wait (CI 2026-12-05 to 12-09: "no DevToolsActivePort file yet" on the first Edge of the job, main
// twice). A browser that has died must fail at once with its exit code; a live one is waited for (a cold runner is
// slow, not broken) up to a hard limit.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { waitForPage } from "./cdp.mjs";

function fakeBrowser(code) { // a stand-in for Edge: a node child running `code`, the profile folder is argv[1]
  const profile = mkdtempSync(join(tmpdir(), "fleet-fakeedge-"));
  const child = spawn(process.execPath, ["-e", code, profile], { stdio: "ignore" });
  return { child, profile, done: () => { child.kill(); rmSync(profile, { recursive: true, force: true }); } };
}
const SERVE = `const h=require("http").createServer((q,r)=>r.end(JSON.stringify([{type:"page"}])));
  h.listen(0,"127.0.0.1",()=>require("fs").writeFileSync(process.argv[1]+"/DevToolsActivePort",h.address().port+"\\n/x"));`;

test("edge wait: a browser that died fails at once with its exit code, not after the whole limit", async () => {
  const f = fakeBrowser("process.exit(3)");
  const t0 = Date.now();
  try {
    await assert.rejects(waitForPage(f.child, f.profile, 20000), /exited with code 3/);
    assert.ok(Date.now() - t0 < 5000, `took ${Date.now() - t0} ms`);
  } finally { f.done(); }
});

test("edge wait: a live browser that is slow to start is waited for", async () => {
  const f = fakeBrowser(`setTimeout(()=>{${SERVE}},2500)`);
  try {
    assert.equal((await waitForPage(f.child, f.profile, 10000)).type, "page");
  } finally { f.done(); }
});

test("edge wait: a live browser that never opens a port still fails, at the hard limit", async () => {
  const f = fakeBrowser("setTimeout(()=>{},60000)");
  try {
    await assert.rejects(waitForPage(f.child, f.profile, 1500), /did not answer with a page in 1\.5 s/);
  } finally { f.done(); }
});

// ---- the Pipeline page (ADR 0110) ----
const { PipelinePlan: PP } = load("pipeline-plan.js");
const KEYS = ["video", "scenes", "borders", "pass1", "describe", "cast", "pass2", "review", "export"];
const stepsAt = (at, over = {}) => {
  const n = KEYS.indexOf(at);
  return KEYS.map((key, i) => ({ key, label: key, unit: "scenes", done: i < n ? 2 : 0, total: 2, items: [], url: null,
    message: null, seconds: null, phase: null, item: null, left: null,
    status: i < n ? "done" : i === n ? "ready" : "waiting", ...(key === at ? over : {}) }));
};
const pstep = (key, over) => stepsAt(key, over).find(s => s.key === key);

test("pipeline: the page follows the run, and an opened step stays open", () => {
  const at = stepsAt("pass1", { status: "running" });
  assert.deepEqual(plain(PP.shown(at, null)), { key: "pass1", chosen: null });
  assert.deepEqual(plain(PP.shown(at, "scenes", "done")), { key: "scenes", chosen: "scenes" });
  assert.deepEqual(plain(PP.shown(at, "export", "waiting")), { key: "pass1", chosen: null }, "a waiting step has nothing to show");
  assert.deepEqual(plain(PP.shown(stepsAt("describe"), "pass1", "running")), { key: "describe", chosen: null }, "it ended: move on");
  assert.equal(PP.current(KEYS.map(key => ({ key, status: "done" }))), "export");
});

test("pipeline: one action per state", () => {
  const act = (key, over, busy = null, picked = null) => plain(PP.action(pstep(key, over), busy, picked));
  assert.equal(act("pass1").word, "Start");
  assert.equal(act("pass1", { status: "failed" }).word, "Retry");
  assert.deepEqual(act("pass1", { status: "running" }), { word: "Stop", primary: false, kind: "stop" });
  assert.equal(act("pass1", {}, "Pass 1 is running for ch1.").why, "Pass 1 is running for ch1.");
  assert.equal(act("video", { status: "yours" }).why, "Pick a video.");
  assert.equal(act("video", { status: "yours" }, null, { i: 0 }).why, null);
  assert.deepEqual(act("borders", { status: "yours", url: "/chapter/ch2" }), { word: "Confirm borders", primary: true, kind: "open", url: "/chapter/ch2" });
  assert.equal(act("cast", { status: "yours", url: "/names" }).word, "Confirm the names");
  assert.equal(act("cast", { status: "yours", url: "/chapter/ch2/bible" }).word, "Confirm the cast");
  assert.equal(PP.action({ key: "pass1", status: "done" }), null);
});

test("pipeline: a step shut by lost lines keeps Start, says why and names the scene (ADR 0151)", () => {
  const shut = { scene: "ch1-s002", why: "has 1 line outside its borders." };
  const act = (over, busy = null) => plain(PP.action(pstep("pass2", over), busy));
  assert.deepEqual(act({ shut }), { word: "Start", primary: true, kind: "start", why: shut.why, scene: "ch1-s002" });
  assert.equal(act({ shut, status: "failed" }).why, shut.why);
  assert.deepEqual(act({ shut: { scene: null, why: "lines.json cannot be read: run Find scenes again." } }),
    { word: "Start", primary: true, kind: "start", why: "lines.json cannot be read: run Find scenes again." });
  assert.equal(act({ shut: null }).why, null);
});

test("pipeline: the cast step's three parts", () => {
  const done = over => plain(PP.castRows(pstep("cast", over))).map(r => r.done);
  assert.deepEqual(done({ status: "yours", url: "/names" }), [false, false, false]);
  assert.deepEqual(done({ status: "ready" }), [true, false, false]);
  assert.deepEqual(done({ status: "running" }), [true, false, false]);
  assert.deepEqual(done({ status: "yours", url: "/chapter/ch2/bible" }), [true, true, false]);
  assert.deepEqual(done({ status: "done" }), [true, true, true]);
});

test("pipeline: numbers, times and the line", () => {
  assert.deepEqual([0, 59.6, 61, 3600, 5400].map(PP.clock), ["0 s", "1 min", "1 min 1 s", "1 h", "1 h 30 min"]);
  assert.deepEqual(plain(PP.count(pstep("scenes", { status: "running", phase: "Listening", item: "630" }))), { n: "11", of: "minutes heard" });
  assert.equal(PP.percent({ done: 3, total: 2 }), 100);
  assert.equal(PP.percent({ done: 0, total: 0 }), 0);
  const line = plain(PP.spans([{ scene: "a", start: 10, end: 20 }, { scene: "b", start: 20, end: 30 }]));
  assert.deepEqual(line, [{ scene: "a", left: 0, width: 50 }, { scene: "b", left: 50, width: 50 }]);
  assert.deepEqual(plain(PP.spans([])), []);
  const rows = plain(PP.rows(pstep("pass2", { status: "running", item: "b", items: [{ scene: "a", done: 1, total: 1 }, { scene: "b", done: 0, total: 1 }, { scene: "c", done: 0, total: 1 }] })));
  assert.deepEqual(rows.map(r => r.says), ["written", "writing", "waiting"]);
});

test("pipeline: no number where nothing is counted yet", () => {
  const count = (key, over) => plain(PP.count(pstep(key, over)));
  const uncut = [{ scene: "a", done: 0, total: 0 }, { scene: "b", done: 0, total: 4 }];
  assert.equal(count("pass2", { status: "running", phase: "Writing", total: 0 }), null);
  assert.equal(count("scenes", { total: 1 }), null, "a stand-in total");
  assert.equal(count("cast", { total: 1 }), null, "a stand-in total");
  assert.equal(count("pass1", { total: 5, items: uncut }), null, "one scene is not cut yet");
  assert.deepEqual(count("pass1", { status: "running", phase: "Cutting shots", done: 1, total: 2, items: uncut }), { n: "1", of: "of 2 scenes cut" });
  assert.equal(PP.sub(pstep("pass2", { status: "running", phase: "Writing", total: 0 })), "Running", "no 0% either");
  assert.equal(PP.sub(pstep("pass1", { status: "running", phase: "Reading shots", done: 4, total: 5, items: uncut })), "Running", "nor a percent of a stand-in");
  assert.equal(PP.sub(pstep("pass1", { status: "running", phase: "Cutting shots", done: 1, total: 2, items: uncut })), "50%");
  assert.equal(PP.hasGrid(pstep("pass1", { items: uncut })), true, "cut, though nothing is read");
  assert.equal(PP.hasGrid(pstep("pass1", { items: [uncut[0]] })), false);
  assert.equal(PP.action(pstep("video", { status: "failed" }), null, null), null, "no Retry for a file that is gone");
});

test("pipeline: polling, and text that is not markup", () => {
  assert.equal(PP.nextPoll({ busy: null, steps: stepsAt("pass1", { status: "running" }) }), 1000);
  assert.equal(PP.nextPoll({ busy: "A run is going.", steps: stepsAt("pass1") }), 3000);
  assert.equal(PP.nextPoll({ busy: null, steps: stepsAt("pass1") }), null);
  assert.equal(PP.pollError(404, 0).wait, null);
  assert.ok(PP.pollError(null, 0).say && PP.pollError(null, 1).say === null, "said once");
  assert.ok(!/[<"']/.test(PP.esc(`<img onerror="x" a='b'>`)));
});

// ---- Claude usage rings on the Pipeline page (ADR 0111) ----
test("pipeline: token counts are written short", () => {
  const got = [0, 940, 999, 1000, 1234, 9999, 12000, 140000, 999499, 999500, 1200000, 3300000, 12400000].map(PP.short);
  assert.deepEqual(got, ["0", "940", "999", "1k", "1.2k", "10k", "12k", "140k", "999k", "1M", "1.2M", "3.3M", "12M"]);
});

const usageSteps = (describe, pass2, over = {}) => {
  const s = stepsAt("pass2");
  s.find(x => x.key === "describe").tokens = describe;
  Object.assign(s.find(x => x.key === "pass2"), { tokens: pass2, ...over });
  return s;
};
const ringsOf = (steps, key, now = 0) => plain(PP.rings(steps.find(x => x.key === key), steps, now));

test("pipeline: the tokens ring is the step's share of the chapter's Claude tokens", () => {
  const got = ringsOf(usageSteps(3_300_000, 140_000, { status: "running" }), "pass2");
  assert.deepEqual(got, [{ kind: "tokens", pct: 4, mid: "140k", name: "Tokens", sub: "4% of this chapter", near: false }]);
  const done = ringsOf(usageSteps(3_300_000, 140_000), "describe");
  assert.deepEqual([done[0].mid, done[0].pct, done[0].sub], ["3.3M", 96, "96% of this chapter"]);
  const alone = ringsOf(usageSteps(1_200_000, null, { status: "waiting" }), "describe");
  assert.deepEqual([alone[0].pct, alone[0].sub], [100, "all of this chapter so far"]);
  assert.equal(ringsOf(usageSteps(3_000_000, 1), "pass2")[0].sub, "under 1% of this chapter");
});

test("pipeline: nothing known is no ring, never a 0, and other steps show none", () => {
  for (const bad of [null, undefined, 0, -3, NaN, Infinity, "9", true])
    assert.deepEqual(ringsOf(usageSteps(bad, bad), "describe"), [], String(bad));
  const steps = usageSteps(5000, 7000);
  for (const key of KEYS.filter(k => !["describe", "pass2"].includes(k)))
    assert.deepEqual(ringsOf(steps, key), [], key);
  assert.deepEqual(ringsOf(usageSteps(5000, 7000, { status: "waiting" }), "pass2"), [], "a step still waiting spent nothing here");
  assert.equal(PP.ringsHtml([]), "");
});

test("pipeline: the limit rings show only while the step runs, with the reset time under", () => {
  const at = new Date(2026, 11, 16, 13, 0).getTime();
  const sat = new Date(2026, 11, 19, 9, 0).getTime();
  const limits = [{ key: "five_hour", percent: 34, resets_at: new Date(2026, 11, 16, 18, 0).getTime() / 1000, near: false },
    { key: "seven_day", percent: 18, resets_at: sat / 1000, near: false }];
  const running = ringsOf(usageSteps(null, 900, { status: "running", limits }), "pass2", at);
  assert.deepEqual(running.map(r => [r.kind, r.pct, r.mid, r.name, r.sub, r.near]), [
    ["tokens", 100, "900", "Tokens", "all of this chapter so far", false],
    ["five_hour", 34, "34%", "5-hour limit", "resets 6:00 PM", false],
    ["seven_day", 18, "18%", "Weekly limit", "resets Saturday", false]]);
  const ended = ringsOf(usageSteps(null, 900, { status: "done", limits }), "pass2", at);
  assert.deepEqual(ended.map(r => r.kind), ["tokens"], "a finished step shows no limits");
  const near = ringsOf(usageSteps(null, 900, { status: "running", limits: [{ ...limits[0], percent: 91, near: true }] }), "pass2", at);
  assert.deepEqual([near[1].near, near[1].sub], [true, "near the limit, resets 6:00 PM"]);
  const gone = ringsOf(usageSteps(null, 900, { status: "running", limits: [{ ...limits[0], resets_at: at / 1000 - 1 }, limits[1]] }), "pass2", at);
  assert.deepEqual(gone.map(r => r.kind), ["tokens", "seven_day"], "a window whose reset has passed is hidden");
  const bad = [{ key: "five_hour", percent: "9", resets_at: 5, near: false }, { key: "month", percent: 5, resets_at: sat / 1000 }, { key: "seven_day", percent: NaN, resets_at: sat / 1000 }, null, 4];
  assert.deepEqual(ringsOf(usageSteps(null, 900, { status: "running", limits: bad }), "pass2", at).map(r => r.kind), ["tokens"]);
  assert.deepEqual(ringsOf(usageSteps(null, null, { status: "running", limits }), "pass2", at).map(r => r.kind), ["five_hour", "seven_day"], "limits without tokens");
});

test("pipeline: a ring is an svg with its meaning in words, and its text is escaped", () => {
  const html = PP.ringsHtml([{ kind: "five_hour", pct: 91, mid: "91%", name: "5-hour limit", sub: "near the limit, resets 6:00 PM", near: true },
    { kind: "tokens", pct: 0, mid: `<b>`, name: "Tokens", sub: "x", near: false }]);
  assert.match(html, /<figure class="near">/);
  assert.match(html, /role="img" aria-label="5-hour limit: 91%, near the limit, resets 6:00 PM"/);
  assert.match(html, /stroke-dasharray="182\.9\d 201\.\d+"/);
  assert.match(html, /stroke-dasharray="2\.01 201\.06"/, "an empty ring still shows a sliver");
  assert.ok(!html.includes("<b>"));
});

test("v8: a pauses cue holds the movie while it is read, even with silence_after 0; an older cue does not", () => {
  const calls = [];
  const q = (sw, entries) => ({ sw, entries, named: new Set(), byKey: new Map(),
    cut: () => {}, say: (text, source, key, hold) => calls.push(`${source} ${key} [${text}]${hold ? " hold" : ""}`) });
  const zero = [V8[0], { ...V8[1], silence_after: 0 }];
  const src = LP.sourceOf({ schema: "pass2-v2", entries: zero });
  const ev = plain(LP.scheduleTyped(MOVIE_V8, zero, SW_AUTO)).find(e => e.key === "silent:1" && e.kind === "gap");
  LP.speechOf(ev, q({ ...SW_AUTO, movie_pause_for_overflow: true }, src));
  LP.speechOf(ev, q({ ...SW_AUTO, movie_pause_for_overflow: false }, src));
  const old = [V8[0], { id: "silent:1", seq: 2, type: "silent", importance: "essential", at: 8, gap: 2, room: 1.5, brief: "A door.", full: "A door.", shots: [2] }];
  const evOld = plain(LP.scheduleTyped(MOVIE_V8, old, SW_AUTO)).find(e => e.key === "silent:1" && e.kind === "gap");
  LP.speechOf(evOld, q({ ...SW_AUTO, movie_pause_for_overflow: true }, LP.sourceOf({ schema: "pass2-v2", entries: old })));
  assert.deepStrictEqual(calls, ["gap silent:1 [A door shuts.] hold", "gap silent:1 [A door shuts.]", "gap silent:1 [A door.]"]);
});
