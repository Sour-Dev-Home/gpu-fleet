// The bible page in a real browser, on `fleet-review demo` data (its invented speaker-first d1 bible, ADR 0072).
//   node review/tools/bible-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// Each check pins a fault the maintainer found by hand (2026-12-05): misaligned candidate tiles, frames too small
// to judge and impossible to enlarge, and a full-page reload (lost scroll) on every add.
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { click, demoFolder, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const BRAM = 'article.entity[data-id="char-02"]';
const TOGGLE = `${BRAM} button.cand-toggle[data-scene="d1-s002"][data-shot="1"]`;

let demo, b;
try {
  demo = await startDemo("fleet-review-bible-check");
  b = await startEdge({ width: 1280, height: 700 });
  const errors = [];
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") errors.push(e.params.exceptionDetails.text);
    // the browser's own favicon.ico request 404s on every page of the app; any other failed load is an error
    const en = e.method === "Log.entryAdded" && e.params.entry;
    if (en && en.level === "error" && !(en.url || "").endsWith("/favicon.ico")) errors.push(`${en.text} ${en.url || ""}`);
  });
  await b.send("Runtime.enable");
  await b.send("Log.enable");
  await b.go(demo.login);
  await b.go(`${demo.base}/chapter/d1/bible`);
  await b.until("document.querySelectorAll('.cands figure.cand').length >= 3");

  // layout: tiles of one card share a top edge and a width, and the frame is big enough to judge
  const tiles = await b.js(`[...document.querySelectorAll('article.entity[data-id="char-01"] .cands figure.cand')]
    .map(f => { const r = f.getBoundingClientRect(), i = f.querySelector("img").getBoundingClientRect();
                return {top: Math.round(r.top), w: Math.round(r.width), img: Math.round(i.width)}; })`);
  check("candidate tiles line up in a row", tiles.length === 2 && tiles[0].top === tiles[1].top
        && tiles[0].w === tiles[1].w, JSON.stringify(tiles));
  check("candidate frames are at least 220 px wide", tiles.every(t => t.img >= 220), tiles.map(t => t.img).join(","));

  // a candidate frame opens the lightbox
  await click(b, `${BRAM} .cands button.thumb`);
  check("a candidate frame opens large", await b.until("document.getElementById('lightbox').open", 3000), "lightbox");
  await b.js("document.getElementById('lightbox').close(), true");

  // add: the card updates in place; the page does not reload or jump
  await b.js(`document.querySelector(${JSON.stringify(TOGGLE)}).scrollIntoView({block: "center"}); window.__kept = 1; true`);
  const y0 = await b.js("Math.round(window.scrollY)");
  await click(b, TOGGLE);
  const picked = await b.until(`document.querySelector(${JSON.stringify(TOGGLE)})?.textContent === "remove"`, 5000);
  check("add marks the shot picked", picked, await b.js(`document.querySelector(${JSON.stringify(TOGGLE)})?.textContent`));
  check("add does not reload the page", await b.js("window.__kept === 1"), "window state kept");
  const y1 = await b.js("Math.round(window.scrollY)");
  check("add keeps the scroll position", Math.abs(y1 - y0) < 40, `${y0} -> ${y1}`);
  check("focus stays on the shot's button", await b.js(`document.activeElement === document.querySelector(${JSON.stringify(TOGGLE)})`), "focus");
  check("the card's count follows", await b.js(`document.querySelector('${BRAM} header').textContent.includes("1 shot(s)")`),
        await b.js(`document.querySelector('${BRAM} header').textContent.replace(/\\s+/g, " ").trim()`));

  // remove: back again, still in place; and the refreshed card's buttons still work
  await click(b, TOGGLE);
  check("remove unpicks it in place", await b.until(`document.querySelector(${JSON.stringify(TOGGLE)})?.textContent === "add"`, 5000)
        && await b.js("window.__kept === 1"), "add again");

  // typed but not saved: an add keeps the text, and a whole-page action waits for a Save (2026-12-05: the maintainer
  // typed labels, added shots, and every label went back to the model's)
  const LABEL = `${BRAM} input.label`;
  await b.js(`document.querySelector('${LABEL}').value = "the tallest guard"; true`);
  await click(b, TOGGLE);
  await b.until(`document.querySelector(${JSON.stringify(TOGGLE)})?.textContent === "remove"`, 5000);
  check("an add keeps a label typed but not saved", await b.js(`document.querySelector('${LABEL}').value`) === "the tallest guard",
        await b.js(`document.querySelector('${LABEL}').value`));
  // the demo chapter still has a card to place, so the server renders Confirm disabled (ADR 0083); enable it here to
  // pin bible.js's own guard, which must hold even if the server let a click through
  await b.js("document.getElementById('confirm').disabled = false; true");
  await click(b, "#confirm");
  const refused = await b.until("[...document.querySelectorAll('.toast, [role=status]')]" +
    ".some(t => /char-02 has unsaved changes/.test(t.textContent))", 5000);
  check("confirm waits while a card has unsaved changes", refused && await b.js("window.__kept === 1")
        && await b.js(`document.querySelector('${LABEL}').value`) === "the tallest guard", "refused, no reload");
  await click(b, TOGGLE); // back to no shots, as the save below expects
  await b.until(`document.querySelector(${JSON.stringify(TOGGLE)})?.textContent === "add"`, 5000);

  // save: in place, with a toast
  await click(b, `${BRAM} button.save`);
  const toast = await b.until("[...document.querySelectorAll('.toast, [role=status]')].some(t => /Saved/.test(t.textContent))", 5000);
  check("save says Saved and does not reload", toast && await b.js("window.__kept === 1"), "toast");

  // card state (ADR 0083): an edit makes the card say unsaved, with Save as the accent button and a To do row
  const SAVE = `${BRAM} button.save`;
  await b.until(`document.querySelector(${JSON.stringify(SAVE)})?.textContent === "Saved"`, 5000);
  check("a saved card says saved with Save disabled", await b.js(`document.querySelector('${BRAM} .state').textContent`) === "saved"
        && await b.js(`document.querySelector(${JSON.stringify(SAVE)}).disabled`) === true, "saved");
  const edit = text => b.js(`(() => { const i = document.querySelector('${LABEL}'); i.value = ${JSON.stringify(text)};
    i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  await edit("the tallest guard, edited");
  const dirty = await b.js(`({ state: document.querySelector('${BRAM} .state').textContent,
    needs: document.querySelector('${BRAM}').classList.contains("needs"),
    p: document.querySelector(${JSON.stringify(SAVE)}).classList.contains("p"),
    row: [...document.querySelectorAll("aside.rail ul.todo li")].some(li => /not saved/.test(li.textContent)) })`);
  check("an edited card shows unsaved, needs, accent Save and a To do row", dirty.state === "unsaved" && dirty.needs && dirty.p && dirty.row,
        JSON.stringify(dirty));
  await click(b, SAVE);
  const clean = await b.until(`document.querySelector(${JSON.stringify(SAVE)})?.textContent === "Saved"
    && document.querySelector(${JSON.stringify(SAVE)}).disabled
    && ![...document.querySelectorAll("aside.rail ul.todo li")].some(li => /not saved/.test(li.textContent))`, 5000);
  check("after Save the row is gone and Save reads Saved, disabled", clean, "clean");
  await edit("the tallest guard, ctrl-s");
  await b.js(`document.querySelector('${LABEL}').dispatchEvent(new KeyboardEvent("keydown", { key: "s", ctrlKey: true, bubbles: true })); true`);
  check("Ctrl+S in a card saves it", await b.until(`document.querySelector(${JSON.stringify(SAVE)})?.textContent === "Saved"
    && document.querySelector('${LABEL}').value === "the tallest guard, ctrl-s"`, 5000), "saved by keyboard");
  // place me (ADR 0080): Cass is a speaker code could not locate; a click on a frame marks them, in place, and is
  // mirrored to bible.places.json for `fleet-pass2 bible --placed`
  const CASS = 'article.entity[data-id="char-03"]';
  await b.until(`document.querySelectorAll('${CASS} img.place-target').length === 2`, 5000);
  check("a needs_place card shows its frames as click targets", await b.js(`document.querySelector('${CASS} img.place-target')`) !== null,
        await b.js(`document.querySelectorAll('${CASS} img.place-target').length + " frames"`));
  await click(b, `${CASS} img.place-target`); // the centre of the first frame
  const marked = await b.until(`document.querySelectorAll('${CASS} .place-marker').length === 1`, 5000);
  check("a click on a frame shows a marker", marked, marked ? "marker" : "none");
  check("the card says where it was placed", await b.js(`document.querySelector('${CASS} .place-note')?.textContent`) === "placed: d1-s003 shot 1",
        await b.js(`document.querySelector('${CASS} .place-note')?.textContent`));
  check("a click does not reload the page", await b.js("window.__kept === 1"), "window state kept");
  const places = JSON.parse(readFileSync(join(demoFolder("fleet-review-bible-check"), "d1", "bible.places.json"), "utf8"));
  const at = places.places["char-03"];
  check("the click is written to bible.places.json", at && at.scene === "d1-s003" && at.shot === 1
        && Math.abs(at.x - 0.5) < 0.02 && Math.abs(at.y - 0.5) < 0.02, JSON.stringify(places.places));

  // what `--placed` then writes: the page puts it into the empty boxes, unsaved, and an ordinary Save keeps it.
  // --placed copies the click's own x and y (final review I2: a description for another click is not offered).
  const d1 = join(demoFolder("fleet-review-bible-check"), "d1");
  const sha = createHash("sha256").update(readFileSync(join(d1, "bible.draft.json"))).digest("hex");
  const got = { label: "a short courier", full: "A short courier in a green cap." };
  writeFileSync(join(d1, "bible.placed.json"), JSON.stringify({ schema: "bible-placed-v1", chapter: "d1", draft_sha256: sha,
    entities: { "char-03": { scene: "d1-s003", shot: 1, x: at.x, y: at.y, box: [0.35, 0.15, 0.65, 0.85], ...got } } }));
  await b.js("location.reload()");
  await b.until(`document.querySelector('${CASS} input.label')?.value === ${JSON.stringify(got.label)}`, 8000);
  const boxes = await b.js(`[document.querySelector('${CASS} input.label').value, document.querySelector('${CASS} .full').value]`);
  check("a placed description is filled into the card's empty boxes", boxes[0] === got.label && boxes[1] === got.full,
        JSON.stringify(boxes));
  const flags = await b.js(`[...document.querySelectorAll('${CASS} .filled')].map(n => n.nextElementSibling?.className + ":" + n.nextElementSibling?.textContent)`);
  check("each filled box is marked and flagged right after it", flags.length === 2 && flags.every(f => f === "flag:filled from your click, not saved"),
        JSON.stringify(flags));
  await click(b, `${CASS} button.save`);
  const kept = await b.until(`document.querySelector('${CASS} div.place-offer')?.hidden === true`, 5000);
  check("Save keeps it: the card no longer needs placing", kept && await b.js(`document.querySelector('${CASS} input.label').value`) === got.label,
        await b.js(`document.querySelector('${CASS} div.place-offer')?.textContent`));
  // after a card Save the rail and Confirm come from the server again (ADR 0083 fix round): compare with a fresh GET.
  // The demo keeps another item in To do (Bram has no shots), so the list cannot be emptied here: the rows (not the
  // unsaved ones bible.js adds), Confirm's state and the reason must equal the fresh page's.
  const railState = `(doc) => ({
    rows: [...doc.querySelectorAll("aside.rail ul.todo li:not([data-unsaved])")].map(li => li.textContent.trim())
      .concat([...doc.querySelectorAll("aside.rail .todo-none")].map(p => p.textContent.trim())),
    confirm: doc.getElementById("confirm").disabled, why: doc.querySelector(".phead .why")?.textContent.trim() })`;
  const stale = await b.js(`(async () => {
    const state = ${railState};
    const fresh = new DOMParser().parseFromString(await (await fetch(location.href, { credentials: "same-origin" })).text(), "text/html");
    return JSON.stringify([state(document), state(fresh)]);
  })()`);
  const [live, fresh] = JSON.parse(stale);
  check("after a Save the To do rows, Confirm and its reason match the server", JSON.stringify(live) === JSON.stringify(fresh)
        && !live.rows.some(r => /needs placing/.test(r)), stale);
  check("no script errors on the page", errors.length === 0, errors.join(" | ") || "none");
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
