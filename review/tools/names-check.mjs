// The names page in a real browser, on `fleet-review demo` data (ADR 0070, ADR 0088): invented speakers in an
// uncaptured chapter 2 (Wren, Pell and the Ferryman to decide; the Ferryman is said in lowercase once, "Ask the
// ferryman.", so his card asks step 2) and d1's migrated Ilse, Bram and Cass, which need a look.
//   node review/tools/names-check.mjs        (needs uv, ffmpeg, Node 22+ and Microsoft Edge)
// A card answer that changes the record reloads the page on the card; one that is already the row's value moves on
// without a reload. Every check looks at what a person would: the step shown, the lit answer, the focus, the note.
import { click, press, sleep, startDemo, startEdge } from "./cdp.mjs";
import { COLOUR_RULES } from "./design-rules.mjs";

const results = [];
let ok = true;
const check = (name, pass, got) => { ok &&= !!pass; results.push(`${pass ? "PASS" : "FAIL"} ${name}: ${got}`); };
const row = who => `article.nrow[data-speaker='${who}']`;
const STEP = "#card .step:not([hidden])";
const ESC = { "<": "\\u003C", ">": "\\u003E", "/": "\\u002F", "\u{2028}": "\\u2028", "\u{2029}": "\\u2029" };
const q = s => JSON.stringify(s).replace(/[<>/\u{2028}\u{2029}]/gu, c => ESC[c]);

let demo, b;
try {
  demo = await startDemo("fleet-review-names-check");
  b = await startEdge({ width: 1280, height: 800 });
  const errors = [];
  b.on(e => {
    if (e.method === "Runtime.exceptionThrown") errors.push(`${e.params.exceptionDetails.text} ${e.params.exceptionDetails.exception?.description || ""}`.slice(0, 300));
    const en = e.method === "Log.entryAdded" && e.params.entry;
    // the favicon request 404s on every page; a refused save (409) is what the stale step below asks for
    if (en && en.level === "error" && !(en.url || "").endsWith("/favicon.ico")
        && !/status of 409/.test(en.text)) errors.push(`${en.text} ${en.url || ""}`);
  });
  await b.send("Runtime.enable");
  await b.send("Log.enable");
  await b.go(demo.login);

  // helpers: arm() marks this document; settled() waits until a reload has replaced it with a ready page
  const ready = "document.readyState === 'complete' && !!document.getElementById('names-list') && !!document.getElementById('card')";
  const arm = () => b.js("window.__kept = 1; true");
  const kept = () => b.js("window.__kept === 1");
  const settled = async (ms = 10000) => {
    for (let t = 0; t < ms; t += 100) {
      try { if (await b.js(`window.__kept === undefined && ${ready}`)) { await sleep(200); return true; } } catch { /* navigating */ }
      await sleep(100);
    }
    return false;
  };
  const load = async path => { await b.go(`${demo.base}${path}`); await b.until(ready, 10000); await sleep(200); };
  // counts this document's POSTs to /api/names in window.__posts (a reload drops it: call again on the new page)
  const countPosts = () => b.js(`window.__posts = 0; if (!window.__counting) { window.__counting = true; const f = window.fetch;
    window.fetch = (u, ...r) => { if (String(u) === "/api/names") window.__posts++; return f(u, ...r); }; } true`);
  const queueLink = async () => {
    await b.go(`${demo.base}/`);
    await b.until(`!!document.querySelector(".rail a[href='/names']")`, 10000); // the rail since ADR 0092
    return b.js(`document.querySelector(".rail a[href='/names']").textContent`);
  };
  const step = () => b.js(`document.querySelector(${q(STEP)})?.dataset.step || ""`);
  const cardWho = () => b.js("document.getElementById('card').dataset.cardSpeaker || ''");
  const kick = () => b.js("document.querySelector('#card .kick')?.textContent || ''");
  const lit = () => b.js(`[...document.querySelectorAll(${q(STEP + " button.ans[aria-pressed=true]")})].map(x => x.dataset.answer).join()`);
  const why = () => b.js(`document.querySelector(${q(STEP + " .why")})?.textContent || ""`);
  const answer = a => click(b, `${STEP} button.ans[data-answer='${a}']`);
  const toastText = () => b.js("document.getElementById('toast').textContent");
  const pillText = () => b.js("document.querySelector('.phead .pstat .pill').textContent");
  const groupOf = who => b.js(`document.querySelector(${q(row(who))})?.dataset.group`);
  const whenOf = who => b.js(`document.querySelector(${q(row(who) + " .when")}).textContent`);
  const focusQ = () => b.js(`document.activeElement?.classList.contains('q') && !!document.activeElement.closest(${q(STEP)})`);
  const noneChecked = () => b.js("document.querySelectorAll('#card input[type=radio]:checked').length === 0");
  const reasonsBeside = () => b.js(`[...document.querySelectorAll("button:disabled")].filter(x => x.offsetParent !== null)
    .every(x => x.nextElementSibling?.classList.contains("reason") && x.nextElementSibling.textContent.trim() !== "")`);
  const typeInto = (sel, text) => b.js(`(() => { const i = document.querySelector(${q(sel)}); i.focus(); i.value = ${q(text)};
    i.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
  // what a review.css token paints, as the browser computes it (a probe element in the page)
  const tokenPaint = sel => b.js(`(() => { const p = document.createElement("span"); p.style.cssText = "background:var(--raised);color:var(--ink)";
    document.body.append(p); const t = getComputedStyle(p), f = getComputedStyle(document.querySelector(${q(sel)}));
    const out = { bg: [f.backgroundColor, t.backgroundColor], fg: [f.color, t.color] }; p.remove(); return JSON.stringify(out); })()`);
  // another tab: the same page's own body builder, with the based_on this page holds
  const otherTab = (action, who, extra) => b.js(`(async () => {
    const body = NamesPlan.body(${q(action)}, ${q(who)}, { basedOn: document.getElementById("names-list").dataset.basedOn, ...JSON.parse(${q(JSON.stringify(extra ?? {}))}) });
    const r = await fetch("/api/names", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    return r.status; })()`);

  // ---- the first look: the card asks about the Ferryman (d1's script says "the ferryman" before chapter 2 does, so
  // he is first in game order), the counts agree, nothing is picked ----
  const link0 = await queueLink();
  check("the queue link counts the card's names", link0 === "Names · 3 to decide", link0);
  await load("/names");
  check("the card opens on the Ferryman at step 1", await cardWho() === "Ferryman" && await step() === "kind" && /1 of 3/.test(await kick()),
        `${await cardWho()} ${await step()} ${await kick()}`);
  check("the pill counts the card", await pillText() === "3 to decide", await pillText());
  check("step 1 lights the current kind and says why it asks", await lit() === "name" && /from their first line/.test(await why()),
        `${await lit()} | ${await why()}`);
  check("no line is picked in the card", await noneChecked(), "checked");
  check("every disabled button has its reason beside it", await reasonsBeside(), "reasons");
  check("the lit answer is a saved pressed segment, never the accent",
        await b.js(`(() => { const x = document.querySelector(${q(STEP + " .seg[data-decision] button[aria-pressed=true]")});
          return !!x && x.hasAttribute("data-saved") && !x.classList.contains("p"); })()`), "pressed");
  // one accent rule (ADR 0093 Names 2): a row still to decide opens; the card's rule turns ink, the row holds the accent
  const topOf = sel => b.js(`getComputedStyle(document.querySelector(${q(sel)})).borderTopColor`);
  const accentRgb = await b.js(`(() => { const p = document.createElement("span"); p.style.color = "var(--accent)";
    document.body.append(p); const c = getComputedStyle(p).color; p.remove(); return c; })()`);
  check("with no row open the card holds the accent rule", await topOf("#card") === accentRgb, await topOf("#card"));
  await click(b, `${row("Wren")} .open-row`);
  check("with a to-decide row open the card's rule is ink and the row holds the accent",
        await topOf("#card") !== accentRgb && await topOf(row("Wren")) === accentRgb, `${await topOf("#card")} ${await topOf(row("Wren"))}`);
  await click(b, `${row("Wren")} .open-row`);
  check("closing the row gives the card its accent back", await topOf("#card") === accentRgb, await topOf("#card"));

  // ---- the Ferryman's walk: a saved answer never switches names in the middle of a walk ----
  // (his lowercase line stops counting as his first once he is capital-only, which would move him down the order)
  await answer("name");
  check("an everyday word brings step 2 with its count", await step() === "case" && /\d+ lines?/.test(await why()) && await lit() === "",  // undecided: "No" is the default, not a saved answer
        `${await step()} ${await lit()} | ${await why()}`);
  await arm();
  await answer("yes");
  const doneSteps = () => b.js("[...document.querySelectorAll('#card .steps li.done')].map(l => l.dataset.step).join()");
  check("a saved step-2 answer keeps the card on the Ferryman at step 3 with steps 1-2 done",
        await settled() && await cardWho() === "Ferryman" && await step() === "box" && await doneSteps() === "kind,case",
        `${await cardWho()} ${await step()} ${await doneSteps()}`);
  await click(b, `${STEP} button.back`);
  check("Back after a save shows the saved answer", await step() === "case" && await lit() === "yes", `${await step()} ${await lit()}`);
  // a double click is one save: the second click meets a blocked button, not a 409 "changed in another tab"
  await countPosts();
  await arm();
  const sent = await b.js(`(() => { const x = document.querySelector(${q(STEP + " button.ans[data-answer='no']")}); x.click(); x.click(); return window.__posts; })()`);
  check("a double click sends one POST", sent === 1, String(sent));
  check("answering again overwrites it and stays on the Ferryman", await settled() && await cardWho() === "Ferryman" && await step() === "box"
        && !/another tab/.test(await toastText()), `${await cardWho()} ${await step()} ${await toastText()}`);
  await click(b, `${STEP} button.back`);
  // exact_case is stored only when true: on a still-undecided name "No" leaves nothing to light (never a default)
  check("the overwritten answer lights no default on an undecided name", await lit() === "", await lit());
  await arm();
  await answer("no");
  check("the same answer again moves on without a save", await kept() && await step() === "box", await step());
  check("after an answer the focus is on the next question", await focusQ(), "focus");
  await typeInto("#card-box", "the ferryman");
  const keepLabel = await b.js(`document.querySelector(${q(STEP + " button.ans[data-answer=box]")}).textContent`);
  check("the keep button follows the field", keepLabel === "Keep “the ferryman”", keepLabel);
  const paint = JSON.parse(await tokenPaint("#card-box"));
  check("the field uses the page's raised background and ink, not the browser's grey and black",
        paint.bg[0] === paint.bg[1] && paint.fg[0] === paint.fg[1], JSON.stringify(paint));
  // a blank box is never an answer: Keep is disabled with its reason beside it, and Enter does nothing
  const keepSel = STEP + " button.ans[data-answer=box]";
  await typeInto("#card-box", "   ");
  check("a blank box disables Keep and says why", await b.js(`document.querySelector(${q(keepSel)}).disabled`)
        && await b.js(`document.querySelector(${q(keepSel)}).nextElementSibling.textContent`) === "Type what the text box shows"
        && await b.js(`document.querySelector(${q(keepSel)}).getAttribute("aria-describedby") === "card-box-why"`)
        && await reasonsBeside(), "blank");
  await countPosts();
  await press(b, "Enter");
  await sleep(300);
  check("Enter on a blank box sends nothing", await kept() && await b.js("window.__posts") === 0 && await step() === "box", await step());
  await typeInto("#card-box", "the ferryman");
  check("typing a box enables Keep again", await b.js(`!document.querySelector(${q(keepSel)}).disabled`)
        && await b.js(`(() => { const h = document.querySelector(${q(keepSel)}).nextElementSibling;
          return h.textContent === "" && h.hidden && !document.querySelector(${q(keepSel)}).hasAttribute("aria-describedby"); })()`), "enabled");
  // a held Enter repeats keydown: only the first press answers
  const rep = await b.js(`(() => { const f = document.getElementById("card-box");
    f.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", repeat: true, bubbles: true, cancelable: true })); return window.__posts; })()`);
  check("a repeated Enter keydown sends nothing", rep === 0 && await step() === "box", String(rep));
  // the card's "shared on purpose" box goes through the same guard (ADR 0089). The demo card has no shared form, so
  // one is added to the card the way the server renders it; the page's own delegated listener handles the clicks. The
  // server's refusal (400) is stubbed in the page: the box goes back, and no reload follows.
  await countPosts();
  const dbl = await b.js(`(async () => { const f = window.fetch; window.fetch = async (u, ...r) => { if (String(u) !== "/api/names") return f(u, ...r);
      window.__posts++; await new Promise(s => setTimeout(s, 150));
      return new Response(JSON.stringify({ detail: "shared: no speaker has that form" }), { status: 400, headers: { "content-type": "application/json" } }); };
    const p = document.createElement("p"); p.innerHTML = "<label><input type=checkbox class=shared-ok data-form='nobody'> shared</label>";
    document.getElementById("card").append(p); const x = p.querySelector("input"); x.click(); x.click();
    await new Promise(s => setTimeout(s, 700)); const out = [window.__posts, x.checked]; p.remove(); window.fetch = f; return JSON.stringify(out); })()`);
  check("a double click on the shared-form box sends one POST, and a refused one puts it back", dbl === "[1,false]", dbl);
  await countPosts();
  await arm();
  await press(b, "Enter");
  check("Enter in step 3's field saves the box and the card stays for step 4", await settled() && await cardWho() === "Ferryman" && await step() === "when",
        `${await cardWho()} ${await step()}`);
  check("step 4 pre-selects nothing after the reload", await noneChecked(), "checked");
  check("From this line waits for a pick and says so", await b.js(`document.querySelector(${q(STEP + " button.from")}).disabled`)
        && await b.js(`document.querySelector(${q(STEP + " button.from")}).nextElementSibling.textContent`) === "Pick a line above first."
        && await reasonsBeside(), "disabled");
  // the pin lasts while the URL carries it: a plain reload keeps the Ferryman on the card (it starts at step 1 again)
  const pinned = await b.js("new URLSearchParams(location.search).get('decide') || ''");
  check("the URL still carries the card's pin after the page loaded", pinned !== "", pinned);
  await load(await b.js("location.pathname + location.search"));
  check("a plain reload mid-walk keeps the Ferryman on the card, at step 1", await cardWho() === "Ferryman" && await step() === "kind",
        `${await cardWho()} ${await step()}`);
  await answer("name");
  await answer("no");
  await answer("box");
  check("the walk is back at step 4 after the reload", await step() === "when", await step());
  await arm();
  await answer("never");
  check("his last answer lets the card move on to Wren at step 1", await settled() && await cardWho() === "Wren" && await step() === "kind" && /1 of 2/.test(await kick()),
        `${await cardWho()} ${await step()} ${await kick()}`);
  check("the pill counts what is left", await pillText() === "2 to decide", await pillText());

  // ---- Wren: answers that are already his values move on without a save; step 2 is skipped ----
  await arm();
  await answer("name");
  check("an unchanged answer moves on without a reload, focus on the question", await kept() && await step() === "box" && await focusQ(), await step());
  await answer("box");
  check("keeping the box moves on to step 4", await kept() && await step() === "when", await step());
  check("step 4 pre-selects nothing", await noneChecked(), "checked");
  await click(b, `${STEP} .cand input[type=radio]`);
  const fromWhy = await b.js(`document.querySelector(${q(STEP + " button.from")}).nextElementSibling.textContent`);
  check("picking a line enables From this line and names the line", await b.js(`!document.querySelector(${q(STEP + " button.from")}).disabled`)
        && fromWhy.startsWith("Usable from "), fromWhy);
  await arm();
  await answer("pick");
  check("From this line saves and the card moves to the next name", await settled() && await cardWho() === "Pell" && /1 of 1/.test(await kick()),
        `${await cardWho()} ${await kick()} | ${errors.join(" | ")}`);
  check("the decision shows in the table", await groupOf("Wren") === "decided" && !/to decide/.test(await whenOf("Wren")), await whenOf("Wren"));
  check("the save says what it saved, with Undo", /^Saved\. Wren: known from .+?\s*Undo$/.test(await toastText()) && await b.js("!!document.querySelector('#toast.show .undo')"), await toastText());
  const link1 = await queueLink();
  check("a decided name leaves the queue count", link1 === "Names · 1 to decide", link1);

  // ---- Pell waits for later lines: off the card and out of every count ----
  await load("/names");
  await answer("name");
  await answer("box");
  await arm();
  await answer("wait");
  const cardText = () => b.js("document.getElementById('card').textContent");
  check("waiting saves and empties the card", await settled() && /Nothing to decide/.test(await cardText()), await cardText());
  check("the empty card links the waiting names", /1 name waiting for later lines/.test(await cardText()), await cardText());
  check("a waiting name leaves the pill", await pillText() === "nothing to decide", await pillText());
  check("the table says Pell waits", await groupOf("Pell") === "waiting" && /waiting for later lines/.test(await whenOf("Pell")), await groupOf("Pell"));
  const link2 = await queueLink();
  check("a waiting name lowers the queue count", link2 === "Names", link2);
  await load("/names");

  // ---- the table: one Save per open row, with its count of unsaved changes ----
  // the design check's accent allowance (ADR 0091): the names card holds the next step only while no row is open
  const accentTop = q(COLOUR_RULES.find(r => r.token === "accent" && r.props.includes("border-top-color")).allow);
  const cardAccentOk = () => b.js(`document.getElementById("card").matches(${accentTop})`);
  const shut = await cardAccentOk();
  await click(b, `${row("Wren")} .open-row`);
  check("the names card may carry the accent rule only while no row is open", shut && !(await cardAccentOk()), `${shut}`);
  const save = `${row("Wren")} button.save-edit`, dirty = `${row("Wren")} .decide .dirty`, whyRow = `${row("Wren")} .decide .reason`, wbox = `${row("Wren")} input.box`;
  check("a row's Save names its reason by aria-describedby", await b.js(`(() => { const s = document.querySelector(${q(save)});
    return document.getElementById(s.getAttribute("aria-describedby")) === document.querySelector(${q(whyRow)}); })()`), "link");
  const labels = await b.js(`[...document.querySelectorAll(${q(row("Wren") + " .fields > .lbl, " + row("Wren") + " .fields > label")})].map(l => l.textContent).join("|")`);
  check("an open row shows every field with its label", labels === "Kind|Before the reveal|Other spellings|Capital only|Usable from", labels);
  check("a clean row's Save is disabled with No changes beside it and no Not saved", await b.js(`document.querySelector(${q(save)}).disabled`)
        && await b.js(`document.querySelector(${q(whyRow)}).textContent`) === "No changes"
        && await b.js(`document.querySelector(${q(dirty)}).hidden`), "clean");
  await typeInto(wbox, "Wren, the lamplighter");
  check("an edit shows Not saved and hides the reason", await b.js(`!document.querySelector(${q(dirty)}).hidden`)
        && await b.js(`document.querySelector(${q(whyRow)}).hidden`)
        && await b.js(`!document.querySelector(${q(save)}).disabled`)
        && await b.js(`!document.querySelector(${q(row("Wren") + " p.changed")}).hidden`), await b.js(`document.querySelector(${q(dirty)}).textContent`));
  check("an enabled Save links no reason",
        await b.js(`document.querySelector(${q(save)}).getAttribute("aria-describedby")`) === null,
        String(await b.js(`document.querySelector(${q(save)}).getAttribute("aria-describedby")`)));
  check("every disabled button on the page has its reason beside it", await reasonsBeside(), "reasons");
  await typeInto(wbox, "  ");
  check("a blank box disables the row's Save and says why", await b.js(`document.querySelector(${q(save)}).disabled`)
        && await b.js(`document.querySelector(${q(whyRow)}).textContent`) === "Type what the text box shows" && await reasonsBeside()
        && await b.js(`document.querySelector(${q(save)}).getAttribute("aria-describedby")`) !== null, "blank");
  // a refused save (the server says no; no reload) on a row that went clean during the flight: Save stays off, with
  // "No changes" beside it, instead of coming back from the state it had when the save began (ADR 0089)
  await typeInto(wbox, "Wren, the lamplighter");
  await b.js(`(async () => {
    const f = window.fetch, box = document.querySelector(${q(wbox)});
    window.fetch = async (u, ...r) => {
      if (String(u) !== "/api/names") return f(u, ...r);
      window.fetch = f; await new Promise(s => setTimeout(s, 150));
      return new Response(JSON.stringify({ detail: "refused by the check" }), { status: 400, headers: { "content-type": "application/json" } });
    };
    document.querySelector(${q(save)}).click();
    box.value = box.defaultValue; box.dispatchEvent(new Event("input", { bubbles: true }));
    await new Promise(s => setTimeout(s, 700)); return true; })()`);
  check("a refused save on a row that went clean leaves Save disabled with No changes", /refused by the check/.test(await toastText())
        && await b.js(`document.querySelector(${q(save)}).disabled`)
        && await b.js(`document.querySelector(${q(whyRow)}).textContent`) === "No changes"
        && await b.js(`document.querySelector(${q(dirty)}).hidden`),
        `${await toastText()} / ${await b.js(`document.querySelector(${q(save)}).disabled`)}`);
  // the other way round: a different, clean row is edited while a refused save is in flight. Its Save was never locked
  // and the input handler waits while busy, so only the settle step can enable it
  await typeInto(wbox, "Wren, the lamplighter");
  const other = await b.js(`(async () => {
    const a = [...document.querySelectorAll("article.nrow")].find(x => x.dataset.speaker !== "Wren" && x.querySelector("input.box") && x.querySelector("button.save-edit"));
    const sv = a.querySelector("button.save-edit"), ob = a.querySelector("input.box"), f = window.fetch;
    if (!sv.disabled) return JSON.stringify({ err: "not clean" });
    window.fetch = async (u, ...r) => {
      if (String(u) !== "/api/names") return f(u, ...r);
      window.fetch = f; await new Promise(s => setTimeout(s, 150));
      return new Response(JSON.stringify({ detail: "refused by the check" }), { status: 400, headers: { "content-type": "application/json" } });
    };
    document.querySelector(${q(save)}).click();
    ob.value = ob.defaultValue + " (edited)"; ob.dispatchEvent(new Event("input", { bubbles: true }));
    await new Promise(s => setTimeout(s, 700));
    const out = { disabled: sv.disabled, dirty: !a.querySelector(".decide .dirty").hidden };
    ob.value = ob.defaultValue; ob.dispatchEvent(new Event("input", { bubbles: true })); // leave the page as it was
    return JSON.stringify(out); })()`);
  check("a row edited during a refused save has its Save enabled with Not saved afterwards",
        other === JSON.stringify({ disabled: false, dirty: true }), other);
  await typeInto(wbox, "Wren, the lamplighter");
  await arm();
  await click(b, save);
  check("Save changes saves and reopens the row with the focus", await settled() && await b.js(`document.querySelector(${q(wbox)}).value`) === "Wren, the lamplighter"
        && await b.js("document.activeElement?.closest('article.nrow')?.dataset.speaker === 'Wren'"), await b.js(`document.querySelector(${q(wbox)}).value`));
  check("the row's save toast carries Undo", await b.js("!!document.querySelector('#toast.show .undo')"), await toastText());
  await arm(); await press(b, "u");
  check("Undo brings the old box back", await settled() && await b.js(`document.querySelector(${q(wbox)}).value`) !== "Wren, the lamplighter",
        await b.js(`document.querySelector(${q(wbox)}).value`));

  // ---- Decide now puts a waiting name back on the card ----
  await click(b, `${row("Pell")} .open-row`);
  await arm();
  await click(b, `${row("Pell")} button.unwait`);
  check("Decide now puts Pell back on the card", await settled() && await cardWho() === "Pell" && await pillText() === "1 to decide",
        `${await cardWho()} ${await pillText()}`);

  // ---- another tab changed the names: the card's save is refused and the card starts again ----
  await arm();
  await answer("name"); // Pell is a name already: no save, on to step 3
  check("the card is at step 3 before the stale save", await kept() && await step() === "box", await step());
  check("the other tab's change is stored", await otherTab("edit", "Wren", { box: "Wren (other tab)", formsText: "" }) === 200, "200");
  await typeInto("#card-box", "Pell (stale page)");
  await arm();
  await answer("box");
  check("a stale card answer reloads and saves nothing", await settled() && /changed in another tab/.test(await toastText()), await toastText());
  check("after a refused answer the card starts again at step 1", await step() === "kind", await step());

  // ---- back to undecided from the table: one change, then the name is on the card ----
  await load("/names");
  await click(b, `${row("Wren")} .open-row`);
  await click(b, `${row("Wren")} button.undecide`);
  check("back to undecided shows Not saved", await b.js(`!document.querySelector(${q(row("Wren") + " .decide .dirty")}).hidden`), "dirty");
  await arm();
  await click(b, `${row("Wren")} button.save-edit`);
  check("back to undecided puts Wren on the card", await settled() && await groupOf("Wren") === "card" && await cardWho() === "Wren",
        `${await groupOf("Wren")} ${await cardWho()}`);

  // ---- the Needs a look filter and its count agree ----
  await click(b, ".seg button[data-filter='look']");
  const looks = (await b.js(`[...document.querySelectorAll("article.nrow")].filter(a => !a.hidden && !a.classList.contains("open")).map(a => a.dataset.speaker).join()`)).split(",").filter(Boolean);
  const lookN = Number(await b.js(`document.querySelector(".seg button[data-filter='look'] .n").textContent`));
  check("Needs a look lists d1's migrated speakers and its count", ["Ilse", "Bram", "Cass"].every(s => looks.includes(s)) && looks.length === lookN,
        `${looks.join()} / ${lookN}`);

  // ---- at 900 px and 390 px the card comes first, the rail after the work, nothing scrolls sideways (ADR 0084) ----
  for (const width of [900, 390]) {
    await b.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
    await load("/names");
    const lay = await b.js(`(() => { const w = document.querySelector(".cols .work").getBoundingClientRect(),
      r = document.querySelector(".cols .rail").getBoundingClientRect(), c = document.getElementById("card").getBoundingClientRect(),
      t = document.getElementById("names-list").getBoundingClientRect();
      return { workBottom: Math.round(w.bottom), railTop: Math.round(r.top), cardTop: Math.round(c.top), listTop: Math.round(t.top),
               scrollW: document.documentElement.scrollWidth }; })()`);
    check(`at ${width} px the card comes before the table and the rail after the work`, lay.cardTop < lay.listTop && lay.railTop >= lay.workBottom - 1, JSON.stringify(lay));
    check(`at ${width} px nothing scrolls sideways`, lay.scrollW <= width, String(lay.scrollW));
  }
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
