// "Don't describe" (ADR 0150), lost lines (0151) and missed scenes (0153) in a real browser, on `fleet-review demo` data.
//   node review/tools/gaps-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { click, demoFolder, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };

let demo, b;
try {
  demo = await startDemo("fleet-review-gaps-check");
  b = await startEdge();
  const thrown = [];
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") thrown.push(e.params.exceptionDetails.exception?.description ?? "?");
  });
  await b.send("Runtime.enable");
  await b.go(demo.login);
  // a reload may be under way: an evaluation that lands mid-navigation is retried, not a failure
  const settled = async (expr, ms = 10000) => {
    for (let t = 0; t < ms; t += 100) {
      try { if (await b.js(expr)) return true; } catch { /* the page is reloading */ }
      await sleep(100);
    }
    return false;
  };
  const said = () => b.js("document.querySelector('#toast.show')?.textContent ?? ''");
  const toastIs = text => settled(`!!document.querySelector('#toast.show')?.textContent.startsWith(${JSON.stringify(text)})`);

  // ---- Don't describe ----
  await b.go(`${demo.base}/scene/d1-s002`);
  await click(b, "#drop");
  check("Don't describe says so, with Undo", await toastIs("d1-s002 won't be described.")
        && await b.js("!!document.querySelector('#toast .undo')"), await said());
  const gone = await b.js(`({pill: document.querySelector('.pstat')?.textContent,
    off: [...document.querySelectorAll('#start, #end, [data-set]')].every(c => c.disabled),
    why: document.getElementById('save-why')?.textContent, save: !!document.getElementById('save')})`);
  check("the page says not described; its borders cannot move, and it says why",
        gone.pill === "not described" && gone.off && !gone.save && gone.why === "Bring it back to move its borders.",
        JSON.stringify(gone));
  await click(b, "#toast .undo");
  check("Undo brings the borders page back", await settled("!!document.getElementById('drop')"), "");

  // ---- the chapter page's Bring back ----
  await click(b, "#drop");
  await toastIs("d1-s002 won't be described.");
  await b.go(`${demo.base}/chapter/d1`);
  const fold = await b.js(`(() => { const d = document.querySelector('[data-bring]')?.closest('details');
    return d && {open: d.open, summary: d.querySelector('summary').textContent}; })()`);
  check("the chapter lists it in a closed fold", fold && !fold.open && fold.summary === "Not described (1)",
        JSON.stringify(fold));
  await b.js("document.querySelector('[data-bring]').closest('details').open = true");
  await click(b, "[data-bring]");
  check("Bring back says so, with Undo", await toastIs("d1-s002 is back.")
        && await b.js("!!document.querySelector('#toast .undo') && !document.querySelector('[data-bring]')"), await said());
  await click(b, "#toast .undo");
  check("its Undo drops the scene again", await settled("!!document.querySelector('[data-bring]')"), "");
  // ---- lost lines (ADR 0151): d1-s002 is 12-34 s with strong lines at 14 and 28 s; d1-s001's at 7.5 s ----
  await b.go(`${demo.base}/scene/d1-s002`);
  await click(b, "#bring");
  await settled("!!document.getElementById('save')");
  const moveTo = (id, t) => b.js(`(() => { document.getElementById('snap').checked = false;
    const s = document.getElementById('${id}'); s.value = ${t}; s.dispatchEvent(new Event('input')); })()`);
  const lost = () => b.js(`({notes: [...document.querySelectorAll('#lost .note.conflict')].map(p => p.textContent),
    save: document.getElementById('save').textContent,
    looks: document.getElementById('confirm').offsetParent !== null})`);
  const before = await lost();
  check("an unmoved page warns about nothing", !before.notes.length && before.save === "Save borders" && before.looks,
        JSON.stringify(before));
  await moveTo("start", 15);
  const cut = await lost();
  check("a border that cuts off its line says so; Save reads Save anyway",
        cut.notes.join("|") === "1 line of this scene is cut off, at 0:14." && cut.save === "Save anyway" && !cut.looks,
        JSON.stringify(cut));
  await moveTo("start", 7);
  const took = await lost();
  check("a border over a neighbour's line says so",
        took.notes.join("|") === "1 line of d1-s001 is inside these borders, at 0:07.", JSON.stringify(took));
  await click(b, "#lost a");
  const at = await b.js("document.getElementById('playhead').textContent");
  check("its time seeks the video", await settled("document.getElementById('playhead').textContent.startsWith('0:07.5')"), at);
  await moveTo("start", 12);
  const back = await lost();
  check("moving it back takes the warning away", !back.notes.length && back.save === "Save borders" && back.looks,
        JSON.stringify(back));
  await moveTo("start", 15);
  await click(b, "#save");
  check("one click saves", await toastIs("Saved the borders of d1-s002."), await said());
  await b.go(`${demo.base}/scene/d1-s002`);
  await settled("!!document.querySelector('#lost .note')");
  const after = await lost();
  check("an unmoved page names its own line already outside, with Looks right usable",
        after.notes.join("|") === "1 line of this scene is outside these borders, at 0:14."
        && after.save === "Save borders" && after.looks, JSON.stringify(after));
  // ---- a missed scene (ADR 0153): the demo has no leftover, so d1-s007 is taken out of the borders, and d1-s002's
  // lines are "heard" there (invented times), as fleet-segment would write it ----
  const chapterDir = join(demoFolder("fleet-review-gaps-check"), "d1");
  const borders = JSON.parse(readFileSync(join(chapterDir, "borders.json"), "utf8"));
  borders.scenes = borders.scenes.filter(s => s.scene !== "d1-s007");
  writeFileSync(join(chapterDir, "borders.json"), JSON.stringify(borders));
  writeFileSync(join(chapterDir, "missed.json"), JSON.stringify({
    chapter: "d1", source_sha256: borders.source_sha256,
    sightings: [{ event: "demo_002", kind: "evt", of: 4, start: 129, end: 147,
                  lines: [3, 4, 5].map((order, i) => ({ order, t: 131 + 5 * i, end: 134 + 5 * i, score: 0.9 })) }],
  }));
  await b.go(`${demo.base}/chapter/d1`);
  const counted = () => b.js(`(() => ({
    link: document.querySelector('.pstat a')?.textContent ?? "",
    row: [...document.querySelectorAll('#scene-list .id')].map(e => e.textContent).find(t => t.startsWith('leftover')) ?? ""}))()`);
  await settled("!!document.querySelector('#scene-list .id')");
  const count = await counted();
  check("the chapter counts it and the leftover's row names the scene",
        count.link === "1 found in a leftover" && count.row === "leftover, d1-s002 heard here", JSON.stringify(count));
  await click(b, ".pstat a");
  await settled("!!document.querySelector('[data-primary]')");
  const offer = await b.js(`({note: document.querySelector('.note.plain')?.textContent,
    button: document.querySelector('[data-primary]').textContent,
    primaries: [...document.querySelectorAll('.btn.p')].filter(e => !e.disabled).length,
    start: document.getElementById('start').value, end: document.getElementById('end').value})`);
  check("its page offers Move here, the one primary, with the sliders already set",
        offer.note === "d1-s002 is heard here2:09 to 2:27. 3 of its 4 lines match. It is listed at 0:12."
        && offer.button === "Move d1-s002 here" && offer.primaries === 1
        && +offer.start === 129 && +offer.end === 147, JSON.stringify(offer));
  await click(b, "[data-primary]");
  check("one click moves it, with Undo", await toastIs("d1-s002 moved to 2:09.")
        && await b.js("!!document.querySelector('#toast .undo')"), await said());
  await click(b, "#toast .undo");
  await settled("!document.querySelector('#toast.show .undo')");
  await b.go(`${demo.base}/scene/d1-s002`);
  const restored = await b.js("document.getElementById('borders').dataset.start");
  check("Undo puts it back where it was", +restored === 12, restored);
  check("no script error", thrown.length === 0, thrown.join(" | ") || "none");
} catch (e) {
  check("harness", false, e.stack);
} finally {
  b?.close();
  demo?.stop();
  console.log(results.join("\n"));
  console.log(ok ? `ALL PASS (${results.length})` : "SOME FAILED");
  await sleep(600);
  process.exit(ok ? 0 : 1);
}
