// /styleguide (ADR 0091): prints each sample's measured size and the tokens its colours resolve to, and sets the
// sample width (Full / 900 / 390). The pure helpers first (review/tools/js-check.mjs tests them), then the DOM.
"use strict";
(function (root) {
  const TOKENS = ["paper", "raised", "ink", "ink-soft", "muted", "accent", "on-accent", "rule", "rule-soft",
    "field-edge", "conflict", "on-conflict", "fleet-conflict", "event", "stale", "done", "fleet-stage",
    "fleet-stage-2", "fleet-track", "fleet-line", "fleet-ink", "fleet-dim", "fleet-scene", "fleet-cut",
    "fleet-event", "fleet-head", "fleet-ghost"];
  // a computed colour: the token names that resolve to it in this theme column
  function tokenNames(colour, resolved) {
    if (!colour || colour === "transparent" || colour === "rgba(0, 0, 0, 0)") return [];
    return TOKENS.filter(t => resolved[t] === colour);
  }
  const px = v => `${Math.round(parseFloat(v) * 10) / 10}`;
  // "40 high · pad 7.7/13.8 · radius 8 · 15.3px"
  function format(m) {
    const even = px(m.padTop) === px(m.padBottom) && px(m.padLeft) === px(m.padRight);
    const pad = even ? `${px(m.padTop)}/${px(m.padLeft)}`
                     : `${px(m.padTop)} ${px(m.padRight)} ${px(m.padBottom)} ${px(m.padLeft)}`;
    return `${px(m.height)} high · pad ${pad} · radius ${px(m.radius)} · ${px(m.fontSize)}px`;
  }
  root.Styleguide = { TOKENS, tokenNames, format };
  if (typeof document === "undefined") return;

  const resolve = box => { // each token's computed colour inside this theme column
    const probe = box.appendChild(document.createElement("i")), out = {};
    for (const t of TOKENS) { probe.style.color = `var(--${t})`; out[t] = getComputedStyle(probe).color; }
    probe.remove();
    return out;
  };
  const measure = () => {
    for (const theme of document.querySelectorAll(".sg-theme")) {
      const resolved = resolve(theme);
      for (const cell of theme.querySelectorAll(".sg-cell")) {
        const el = cell.querySelector("[data-sg-measure]"), dl = cell.querySelector(".sg-measure");
        if (!el || !dl) continue;
        const cs = getComputedStyle(el), r = el.getBoundingClientRect();
        const size = format({ height: r.height, padTop: cs.paddingTop, padRight: cs.paddingRight,
                              padBottom: cs.paddingBottom, padLeft: cs.paddingLeft,
                              radius: cs.borderTopLeftRadius, fontSize: cs.fontSize });
        const edge = parseFloat(cs.borderTopWidth) ? cs.borderTopColor : "";
        const tokens = [["text", cs.color], ["fill", cs.backgroundColor], ["edge", edge]]
          .map(([what, c]) => [what, tokenNames(c, resolved)]).filter(([, n]) => n.length)
          .map(([what, n]) => `${what} --${n.join(" / --")}`).join(" · ") || "none";
        dl.replaceChildren();
        for (const [k, v] of [["size", size], ["tokens", tokens]]) {
          const dt = document.createElement("dt"), dd = document.createElement("dd");
          dt.textContent = k;
          dd.textContent = v;
          dl.append(dt, dd);
        }
      }
    }
  };
  const seg = document.getElementById("sg-width");
  seg?.addEventListener("click", e => {
    const b = e.target.closest("button[data-w]");
    if (!b) return;
    for (const x of seg.querySelectorAll("button")) x.setAttribute("aria-pressed", String(x === b));
    document.querySelector(".sg").style.setProperty("--sg-w", b.dataset.w ? `${b.dataset.w}px` : "none");
    measure();
  });
  document.fonts.ready.then(measure);
})(globalThis);
