// "Don't describe" (ADR 0150) in a real browser, on `fleet-review demo` data.
//   node review/tools/gaps-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
import { click, sleep, startDemo, startEdge } from "./cdp.mjs";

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
