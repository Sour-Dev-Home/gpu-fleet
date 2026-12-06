// The names page in a real browser, on `fleet-review demo` data (ADR 0070): invented speakers in an uncaptured
// chapter 2 (Wren and Pell undecided, the Ferryman proposed as a role) and d1's migrated Ilse, Bram and Cass
// under Check.
//   node review/tools/names-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// Each save reloads the page on the row to show next, so every step waits for the reload, then looks at what a
// person would: which row is open, where the focus is, what the note says.
import { click, sleep, startDemo, startEdge } from "./cdp.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const row = who => `article.nrow[data-speaker='${who}']`;
const BOX = who => `${row(who)} input.box`;

let demo, b;
try {
  demo = await startDemo("fleet-review-names-check");
  b = await startEdge({ width: 1280, height: 800 });
  const errors = [];
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") errors.push(`${e.params.exceptionDetails.text} ${e.params.exceptionDetails.exception?.description || ""}`.slice(0, 300));
    const en = e.method === "Log.entryAdded" && e.params.entry;
    // the favicon request 404s on every page; a refused save (409) is what the stale steps below ask for
    if (en && en.level === "error" && !(en.url || "").endsWith("/favicon.ico")
        && !/status of 409/.test(en.text)) errors.push(`${en.text} ${en.url || ""}`);
  });
  await b.send("Runtime.enable");
  await b.send("Log.enable");
  await b.go(demo.login);

  // helpers: arm() marks this document; settled() waits until a reload has replaced it with a ready page
  const ready = "document.readyState === 'complete' && !!document.getElementById('names-list') && !!document.querySelector('article.nrow')";
  const arm = () => b.js("window.__kept = 1; true");
  const settled = async (ms = 10000) => {
    for (let t = 0; t < ms; t += 100) {
      try { if (await b.js(`window.__kept === undefined && ${ready}`)) { await sleep(200); return true; } } catch { /* navigating */ }
      await sleep(100);
    }
    return false;
  };
  const load = async path => { await b.go(`${demo.base}${path}`); await b.until(ready, 10000); await sleep(200); };
  const groupOf = who => b.js(`document.querySelector(${JSON.stringify(row(who))})?.dataset.group`);
  const focusIn = who => b.js(`document.activeElement?.closest('article.nrow')?.dataset.speaker === ${JSON.stringify(who)}`);
  const openOne = () => b.js(`[...document.querySelectorAll('article.nrow.open')].map(a => a.dataset.speaker).join()`);
  const toastText = () => b.js("document.getElementById('toast').textContent");
  const pill = async () => Number((await b.js("document.querySelector('.phead .pstat .pill').textContent")).match(/\d+/)[0]);
  const shown = `[...document.querySelectorAll("article.nrow")].filter(a => !a.hidden).map(a => a.dataset.speaker).join()`;
  const idOf = who => b.js(`document.querySelector(${JSON.stringify(row(who))}).id`);
  const open = async who => {
    if (await b.js(`document.querySelector(${JSON.stringify(row(who) + " .detail")}).hidden`)) await click(b, `${row(who)} .open-row`);
    await b.until(`!document.querySelector(${JSON.stringify(row(who) + " .detail")}).hidden`, 3000);
  };
  // another tab: the same page's own body builder, with the based_on it chose
  const otherTab = (action, who, extra, basedOn) => b.js(`(async () => {
    const list = document.getElementById("names-list");
    const a = [...document.querySelectorAll("article.nrow")].find(x => x.dataset.speaker === ${JSON.stringify(who)});
    const body = NamesPlan.body(${JSON.stringify(action)}, ${JSON.stringify(who)}, { basedOn: ${JSON.stringify(basedOn)} || list.dataset.basedOn,
      formsText: a.querySelector("textarea.forms").value, ...${JSON.stringify(extra)} });
    const r = await fetch("/api/names", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    if (r.status >= 400 && r.status !== 409) window.__why = await r.text();
    return r.status;
  })()`);

  // ---- the first look: one accent button, the pill and the Undecided filter agree ----
  await load("/names");
  check("one accent button in the header", await b.js("document.querySelectorAll('.phead .btn.p').length === 1"), "header");
  const n0 = await pill();
  await click(b, ".seg button[data-filter='undecided']");
  const filtered = await b.js(shown);
  check("the Undecided filter shows as many rows as the pill counts", n0 === 3 && filtered.split(",").length === n0
        && ["Wren", "Pell", "Ferryman"].every(s => filtered.includes(s)), `pill ${n0}, rows ${filtered}`);
  check("the Undecided filter is pressed and in the URL", await b.js(
    "document.querySelector(\".seg button[data-filter='undecided']\").getAttribute('aria-pressed') === 'true' && location.search.includes('filter=undecided')"), "pressed");
  await click(b, ".seg button[data-filter='all']");

  // ---- a malformed hash does not stop the page ----
  await load("/names#%E0");
  await click(b, "#next-undecided");
  check("a malformed URL hash leaves the page working", await b.until("document.querySelector('article.nrow.open') !== null", 3000)
        && errors.length === 0, errors.join(" | ") || "opened a row");

  // ---- Next undecided opens one row at a time, in view ----
  await load("/names");
  await click(b, "#next-undecided");
  const first = await openOne();
  check("Next undecided opens an undecided row", ["Wren", "Pell"].includes(first)
        && await b.js("document.querySelector('article.nrow.open .detail').hidden === false"), first);
  // below the sticky header bar, not under it: "top >= 0" passed while the bar covered the row's head (maintainer,
  // 2026-12-06)
  const underBar = `(() => { const r = document.querySelector('article.nrow.open').getBoundingClientRect();
    const bar = document.querySelector('header.bar').getBoundingClientRect().bottom;
    return [Math.round(r.top), Math.round(bar)]; })()`;
  const [rowTop, barBottom] = await b.js(underBar);
  check("the opened row is in view, below the header bar", rowTop >= barBottom - 1 && rowTop < await b.js("innerHeight"),
        `row top ${rowTop}, bar bottom ${barBottom}`);
  await click(b, "#next-undecided");
  const second = await openOne();
  check("Next undecided moves on and closes the last row", second !== first && !second.includes(","), `${first} -> ${second}`);

  // ---- decide Wren from a candidate; the label follows the pick ----
  await load(`/names#${await idOf("Wren")}`);
  await b.until(`!document.querySelector(${JSON.stringify(row("Wren") + " .detail")}).hidden`, 3000);
  check("the said candidate is the default", await b.js(`document.querySelector(${JSON.stringify(row("Wren") + " .cand input:checked")}).dataset.kind === "said"`), "pick");
  check("uncaptured candidates say approximate", await b.js(`document.querySelector(${JSON.stringify(row("Wren") + " .cand")}).textContent.includes("approximate")`), "pill");
  await click(b, `${row("Wren")} .cand input[data-kind='first']`);
  check("the button follows the pick", await b.js(`document.querySelector(${JSON.stringify(row("Wren") + " button.known")}).textContent.includes("(approximate)")`),
        await b.js(`document.querySelector(${JSON.stringify(row("Wren") + " button.known")}).textContent`));
  await arm();
  await click(b, `${row("Wren")} button.known`);
  check("a decision saves and the page reloads", await settled(), (await b.js("document.getElementById('toast').textContent")) + " | " + errors.join(" | "));
  check("the decided row moves out of Undecided", await groupOf("Wren") === "decided", await groupOf("Wren"));
  check("after a save the focus lands on the reopened row", await focusIn("Pell") && await openOne() === "Pell", `open ${await openOne()}`);
  check("the reopened row is in view", await b.js(`(() => { const r = document.querySelector('article.nrow.open').getBoundingClientRect();
    return r.top >= -1 && r.top < innerHeight; })()`), await b.js("document.querySelector('article.nrow.open').getBoundingClientRect().top"));
  check("the save says so", (await toastText()) === "Saved", await toastText());

  // ---- Undo brings it back; the pill follows ----
  await arm();
  await click(b, "#names-undo");
  check("Undo reloads", await settled(), "reload");
  check("Undo brings the row back to Undecided", await groupOf("Wren") === "undecided" && await pill() === 3, `${await groupOf("Wren")}, pill ${await pill()}`);

  // ---- decide again by the default pick, then a decided row's Save ----
  await load(`/names#${await idOf("Wren")}`);
  await b.until(`!document.querySelector(${JSON.stringify(row("Wren") + " .detail")}).hidden`, 3000);
  await arm();
  await click(b, `${row("Wren")} button.known`);
  await settled();
  check("deciding again by the default pick stores a decided row", await groupOf("Wren") === "decided", await groupOf("Wren"));
  await load(`/names#${await idOf("Wren")}`);
  await b.until(`!document.querySelector(${JSON.stringify(row("Wren") + " .detail")}).hidden`, 3000);
  const save = `${row("Wren")} button.save-edit`;
  check("a decided row's Save waits for a change", await b.js(`document.querySelector(${JSON.stringify(save)}).disabled && document.querySelector(${JSON.stringify(save)}).textContent === "Saved"`), "disabled");
  await b.js(`const i = document.querySelector(${JSON.stringify(BOX("Wren"))}); i.value = "Wren, the lamplighter"; i.dispatchEvent(new Event("input", { bubbles: true })); true`);
  check("an edit enables Save", await b.js(`const s = document.querySelector(${JSON.stringify(save)}); !s.disabled && s.textContent === "Save" && s.classList.contains("p")`), "enabled");
  await arm();
  await click(b, save);
  check("Save reloads", await settled(), "reload");
  check("Save keeps the box and the focus stays on the row", await b.js(`document.querySelector(${JSON.stringify(BOX("Wren"))}).value`) === "Wren, the lamplighter"
        && await focusIn("Wren"), await b.js(`document.querySelector(${JSON.stringify(BOX("Wren"))}).value`));
  // ADR 0086: the "also an ordinary word" box is one more field of the row's Save
  const exact = `${row("Wren")} input.exact-case`;
  await click(b, exact);
  check("ticking the exact-case box enables Save", await b.js(`const s = document.querySelector(${JSON.stringify(save)}); !s.disabled && s.textContent === "Save"`), "enabled");
  await arm();
  await click(b, save);
  check("Save stores the exact-case box", await settled() && await b.js(`document.querySelector(${JSON.stringify(exact)}).checked`), "unchecked");

  // ---- another tab: a stale based_on is refused (409); a stale Undo is refused and eats nothing ----
  const oldBasedOn = await b.js("document.getElementById('names-list').dataset.basedOn");
  const st = await otherTab("edit", "Wren", { box: "Wren (other tab)" });
  check("the other tab's change is stored", st === 200, `${st} ${await b.js("window.__why || ''")}`);
  check("a post with the old based_on is a 409", await otherTab("edit", "Wren", { box: "never stored" }, oldBasedOn) === 409, "409");
  await arm();
  await click(b, "#names-undo"); // this page's Undo names the change before the other tab's
  check("a stale Undo reloads", await settled(), "reload");
  check("a stale Undo says nothing was undone", /nothing was undone/.test(await toastText())
        && await b.js("document.getElementById('toast').classList.contains('error')"), await toastText());
  check("a stale Undo leaves the other tab's decision in place", await b.js(`document.querySelector(${JSON.stringify(BOX("Wren"))}).value`) === "Wren (other tab)",
        await b.js(`document.querySelector(${JSON.stringify(BOX("Wren"))}).value`));

  // ---- a save from a page that went stale: refused, reloaded, the other tab's value shown ----
  await open("Wren");
  await b.js(`const i = document.querySelector(${JSON.stringify(BOX("Wren"))}); i.value = "Wren (stale page)"; i.dispatchEvent(new Event("input", { bubbles: true })); true`);
  await otherTab("edit", "Wren", { box: "Wren (third tab)" });
  await arm();
  await click(b, save);
  check("a stale save reloads", await settled(), "reload");
  check("a stale save says the names changed and saves nothing", /changed in another tab/.test(await toastText())
        && await b.js(`document.querySelector(${JSON.stringify(BOX("Wren"))}).value`) === "Wren (third tab)", await toastText());
  check("a refused save puts the focus on its row", await focusIn("Wren"), "focus");

  // ---- the Ferryman: Keep as name needs a moment, Undo, then Confirm role ----
  await load(`/names#${await idOf("Ferryman")}`);
  await b.until(`!document.querySelector(${JSON.stringify(row("Ferryman") + " .detail")}).hidden`, 3000);
  check("the Ferryman is proposed as a role", await groupOf("Ferryman") === "role?", await groupOf("Ferryman"));
  await click(b, `${row("Ferryman")} .detail button.keep-name`);
  check("Keep a name asks for the moment first", await b.js(`!document.querySelector(${JSON.stringify(row("Ferryman") + " .as-name")}).hidden`), "as-name");
  await arm();
  await click(b, `${row("Ferryman")} .as-name button.known`);
  check("Keep a name with a moment saves", await settled() && await groupOf("Ferryman") === "decided", await groupOf("Ferryman"));
  check("the Ferryman is now a name", await b.js(`document.querySelector(${JSON.stringify(row("Ferryman") + " .kd")}).textContent.trim() === "name"`), "kind");
  await arm();
  await click(b, "#names-undo");
  await settled();
  check("Undo puts the proposal back", await groupOf("Ferryman") === "role?", await groupOf("Ferryman"));
  await open("Ferryman");
  await arm();
  await click(b, `${row("Ferryman")} .detail button.confirm-role`);
  await settled();
  check("Confirm role stores a role", await groupOf("Ferryman") !== "role?"
        && await b.js(`document.querySelector(${JSON.stringify(row("Ferryman") + " .kd")}).textContent.trim() === "role"`), await groupOf("Ferryman"));

  // ---- a migrated row: Looks right: keep it clears the Check ----
  await load("/names");
  const checks = (await b.js(`[...document.querySelectorAll("article.nrow[data-group='check']")].map(a => a.dataset.speaker).join()`)).split(",").filter(Boolean);
  check("d1's migrated speakers wait under Check", ["Ilse", "Bram", "Cass"].every(s => checks.includes(s)), checks.join());
  const mover = checks[0];
  await load(`/names#${await idOf(mover)}`);
  await b.until(`!document.querySelector(${JSON.stringify(row(mover) + " .detail")}).hidden`, 3000);
  await arm();
  await click(b, `${row(mover)} .detail button.keep-moment`);
  await settled();
  check("Looks right: keep it moves the row out of Check", await groupOf(mover) === "decided", `${mover}: ${await groupOf(mover)}`);

  // ---- an undecided row: Save, decide later keeps its fields and leaves it undecided (ADR 0087) ----
  await load(`/names#${await idOf("Pell")}`);
  await b.until(`!document.querySelector(${JSON.stringify(row("Pell") + " .detail")}).hidden`, 3000);
  const later = `${row("Pell")} button.save-later`, pellExact = `${row("Pell")} input.exact-case`;
  check("an undecided row's Save, decide later waits for a change", await b.js(`const s = document.querySelector(${JSON.stringify(later)}); !!s && s.disabled && s.textContent === "Save, decide later"`), "disabled");
  const nBefore = await pill();
  await click(b, pellExact);
  check("ticking the exact-case box on an undecided row enables Save, decide later", await b.js(`!document.querySelector(${JSON.stringify(later)}).disabled`), "enabled");
  await arm();
  await click(b, later);
  check("Save, decide later saves and reloads", await settled(), (await toastText()) + " | " + errors.join(" | "));
  await arm(); // a real reload: going to the same URL and hash would keep this document and its ticked box
  await b.js("location.reload(); true");
  await settled();
  check("after a reload the box is still ticked and the row still undecided", await b.js(`document.querySelector(${JSON.stringify(pellExact)}).checked`)
        && await groupOf("Pell") === "undecided" && await pill() === nBefore, `${await groupOf("Pell")}, pill ${nBefore} -> ${await pill()}`);

  // ---- the pill and the filter still agree, and Next undecided has one left to find ----
  await load("/names");
  const n1 = await pill();
  await click(b, ".seg button[data-filter='undecided']");
  const left = (await b.js(shown)).split(",").filter(Boolean);
  check("after the changes the Undecided filter still matches the pill", n1 === left.length && left.includes("Pell"), `pill ${n1}, rows ${left.join()}`);

  // ---- at 900 px the work comes before the rail (ADR 0084) ----
  await b.send("Emulation.setDeviceMetricsOverride", { width: 900, height: 900, deviceScaleFactor: 1, mobile: false });
  await load("/names");
  const lay = await b.js(`(() => { const w = document.querySelector(".cols .work").getBoundingClientRect(),
    r = document.querySelector(".cols .rail").getBoundingClientRect();
    return { workTop: Math.round(w.top), workBottom: Math.round(w.bottom), railTop: Math.round(r.top), scrollW: document.documentElement.scrollWidth }; })()`);
  check("at 900 px the rail sits below the work", lay.workTop < lay.railTop && lay.railTop >= lay.workBottom - 1, JSON.stringify(lay));
  check("at 900 px nothing scrolls sideways", lay.scrollW <= 900, String(lay.scrollW));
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
