// Pass 2's join (ADR 0053) for the listening room's T slider: the rules of fleet_review/pass2rules.py, pinned to
// the same golden files (review/tests/golden/pass2/join-*.json) by review/tools/js-check.mjs and the listen check.
// A line's occurrence is an input (pass2rules.occurrences on the server), copied as it is.
"use strict";
(function (root) {
  const r3 = x => Math.round(x * 1000) / 1000;
  const r6 = x => Math.round(x * 1e6) / 1e6;
  const keyOf = x => `${x.event}:${x.order}`;
  const chars = s => [...s].length; // code points, as Python's len()

  function join(kind, sceneStart, sceneEnd, lines, shots, cfg) {
    const snap = kind === "evt" ? cfg.snap_t : 0;
    const byTable = [...lines].sort((a, b) => a.order - b.order);
    const byTime = [...lines].sort((a, b) => a.t - b.t || a.order - b.order);
    const bounds = byTime.map(x => [r6(x.t - snap), x]);
    const owned = new Map(byTable.map(x => [keyOf(x), []]));
    const summary = [], near = [];
    for (const s of [...shots].sort((a, b) => a.shot - b.shot)) {
      const at = r6(s.start);
      let owner = null;
      for (const [b, x] of bounds) if (b <= at) owner = x;
      if (owner === null) summary.push(s.shot);
      else owned.get(keyOf(owner)).push(s.shot);
      let best = null;
      bounds.forEach(([b], i) => {
        const d = r6(Math.abs(at - b));
        if (d <= cfg.near_boundary && (best === null || d < best[0])) best = [d, i];
      });
      if (best) near.push(`shot ${s.shot} starts ${best[0].toFixed(2)} s from line ${keyOf(bounds[best[1]][1])}'s boundary`);
    }
    const timeIndex = new Map(byTime.map((x, i) => [keyOf(x), i]));
    const groups = [], low = [];
    for (const x of byTable) {
      const k = keyOf(x);
      if (!owned.get(k).length) continue;
      const g = { event: x.event, order: x.order, label: x.label ?? null, occurrence: x.occurrence ?? null,
                  shots: owned.get(k) };
      if (kind === "movie") {
        const i = timeIndex.get(k);
        const next = i + 1 < byTime.length ? byTime[i + 1].t : sceneEnd;
        g.at = r3(x.end - sceneStart);
        g.gap = r3(Math.max(0, next - x.end));
      }
      groups.push(g);
      if (x.score < cfg.low_score) low.push(`line ${k} scores ${x.score.toFixed(2)}, under ${cfg.low_score}`);
    }
    // time wins over the table: a line heard before an earlier table row is flagged
    const unordered = [];
    for (let i = 1; i < byTable.length; i++) {
      const a = byTable[i - 1], b = byTable[i];
      if (b.t < a.t) {
        unordered.push(`line ${keyOf(b)} is out of time order: it is heard before line ${keyOf(a)}, which comes earlier in the table`);
      }
    }
    const reasons = [...low, ...near, ...unordered];
    const out = { summary: { shots: summary }, lines: groups, flags: reasons.length ? [{ flag: "join-low", reasons }] : [] };
    if (kind === "movie" && byTime.length) out.firstLineAt = r3(byTime[0].t - sceneStart);
    return out;
  }

  // a join result in the golden files' `expect` shape (pass 2's), as pass2rules.expect_of
  const expectOf = r => ({
    summary: r.summary.shots,
    groups: r.lines.map(g => ({ key: keyOf(g), shots: g.shots, at: g.at ?? null, gap: g.gap ?? null })),
    firstLineAt: r.firstLineAt ?? null,
    flags: [...new Set(r.flags.map(f => f.flag))].sort(),
  });

  const overflows = (brief, gap, cps, margin) => chars(brief) / cps > gap - margin;
  root.Pass2Join = { join, expectOf, overflows, keyOf, chars };
})(globalThis);
