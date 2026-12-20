// Charts of scripts/measure-step.ps1 runs (ADR 0120), as self-contained HTML and PNG (light and dark, 1440 px wide).
//   node review/tools/measure-chart.mjs run.csv [more.csv ...]    one chart per CSV: memory by program family, stacked,
//                                                                   with the PC's available memory and a reserve line
//   node review/tools/measure-chart.mjs --compare a.csv b.csv ...  one bar per run: the drop in free memory, and its time
//   options: --reserve <GB> (default 4)   --out <dir> (default .measure/charts)   --no-png (HTML only; Edge not needed)
//            --cost auto|tree|free-drop (default auto: a step whose own peak is under 10% of the free-memory drop is costed by the drop)
// The HTML holds an inline SVG and no absolute paths. The PNG is taken by headless Edge through cdp.mjs.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { basename, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const FIXED = new Set(["timestamp", "tree_ws_mb", "available_mb", "total_mb", "process_count", "cpu_busy_pct"]);
const GB = mb => mb / 1024;
const fmtGb = mb => mb < 1024 ? `${Math.round(mb)} MB` : `${GB(mb).toFixed(1)} GB`;
// A cost or drop: GB (1024 MB) for reading, and the exact MB that the ADRs and the learning log quote.
const fmtCost = mb => mb < 1024 ? fmtGb(mb) : `${fmtGb(mb)} (${Math.round(mb).toLocaleString("en-US")} MB)`;
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

export function fmtDuration(s) {
  s = Math.round(s);
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
}

// A run's label is its file name without the trailing -yyyyMMdd-HHmmss.csv that measure-step.ps1 adds.
export function labelOf(path) {
  return basename(path).replace(/\.csv$/i, "").replace(/-\d{8}-\d{6}$/, "");
}

// Whose number is the step's cost? Under Git Bash, MSYS breaks the Windows parent links, so the step's own process
// tree reads near zero while free memory really falls. "auto": the tree peak under 10% of a drop of at least 512 MB
// means the tree was not tracked (a real tracked step is well above that: a C# build's tree was ~80% of its drop).
// A step that really keeps its memory outside the tree (Docker's VM) can trip it, so --cost tree / free-drop override.
export const UNTRACKED_RATIO = 0.1, UNTRACKED_MIN_DROP_MB = 512;
export function isUntracked(run, cost = "auto") {
  if (cost === "free-drop") return true;
  if (cost === "tree") return false;
  return run.drop >= UNTRACKED_MIN_DROP_MB && run.peakTree < UNTRACKED_RATIO * run.drop;
}
export const UNTRACKED_NOTE = "this step's own processes can't be tracked under Git Bash; the cost is the drop in free memory";
// An older CSV with no tree column was not necessarily run under Git Bash, so the note does not blame it.
export const NO_TREE_NOTE = "this step's own processes weren't tracked; the cost is the drop in free memory";
const noteOf = run => run.hasTree ? UNTRACKED_NOTE : NO_TREE_NOTE;

export function parseCsv(text, label = "run", cost = "auto") {
  const lines = text.replace(/^﻿/, "").split(/\r?\n/).filter(l => l.trim());
  const cells = l => l.split(",").map(c => c.trim().replace(/^"|"$/g, ""));
  const head = cells(lines[0]);
  const rows = lines.slice(1).map(l => {
    const v = cells(l), o = {};
    head.forEach((h, i) => { o[h] = h === "timestamp" ? Date.parse(v[i]) : Number(v[i]); });
    return o;
  });
  // A family is any <name>_mb column that is not one of the fixed ones; a CSV may lack some (older runs).
  const families = head.filter(h => h.endsWith("_ws_mb") && !FIXED.has(h)).map(h => h.slice(0, -6));
  const t0 = rows[0]?.timestamp ?? 0;
  const t = rows.map(r => (r.timestamp - t0) / 1000);
  const run = {
    label, rows, t, families, hasTree: head.includes("tree_ws_mb"),
    duration: t.length ? t[t.length - 1] : 0,
    peakTree: Math.max(0, ...rows.map(r => r.tree_ws_mb || 0)),
    minAvailable: Math.min(...rows.map(r => r.available_mb ?? Infinity)),
    // what the step costs the PC: free memory at the first sample minus its lowest point (includes what sits outside
    // the process tree: MSYS-orphaned processes, Docker's VM)
    drop: Math.max(0, (rows[0]?.available_mb ?? 0) - Math.min(...rows.map(r => r.available_mb ?? Infinity))),
  };
  run.untracked = isUntracked(run, cost);
  return run;
}

const THEMES = {
  light: { bg: "#ffffff", ink: "#1b2733", mute: "#5b6875", grid: "#e3e8ee", line: "#1b2733", reserve: "#c0392b", tree: "#d35400", ramp: ["#08306b", "#2171b5", "#4292c6", "#6baed6", "#9ecae1", "#c6dbef", "#deebf7"], other: "#b9c0c8" },
  dark:  { bg: "#10161d", ink: "#e8edf2", mute: "#9aa7b4", grid: "#26303a", line: "#f1f5f9", reserve: "#ff7b6b", tree: "#ffb74d", ramp: ["#deebf7", "#c6dbef", "#9ecae1", "#6baed6", "#4292c6", "#2171b5", "#08519c"], other: "#55606b" },
};

function css(th) {
  const c = THEMES[th];
  return `body{margin:0;background:${c.bg};color:${c.ink};font-family:"Segoe UI",system-ui,sans-serif}` +
    `svg{display:block}text{fill:${c.ink};font-size:15px}.mute{fill:${c.mute}}.title{font-size:26px;font-weight:600}` +
    `.sub{font-size:16px}.halo{paint-order:stroke;stroke:${c.bg};stroke-width:5px}.grid{stroke:${c.grid};stroke-width:1}`;
}

function page(th, w, h, body, title) {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${esc(title)}</title><style>${css(th)}</style></head>` +
    `<body><svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" data-theme="${th}">` +
    `<rect width="${w}" height="${h}" fill="${THEMES[th].bg}"/>${body}</svg></body></html>`;
}

function niceStep(max, ticks) {
  const raw = max / ticks, p = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 5, 10].map(m => m * p).find(s => s >= raw);
}

// One run: stacked areas by family (bottom = biggest, all processes on the PC), the step's own line, available memory
// line, dashed reserve line, both peaks marked.
export function buildChartHtml(run, { theme = "light", reserveGb = 4, width = 1440, height = 720 } = {}) {
  const c = THEMES[theme], rows = run.rows;
  const m = { l: 90, r: 200, t: 165, b: 70 }, pw = width - m.l - m.r, ph = height - m.t - m.b;
  const peakOf = f => Math.max(0, ...rows.map(r => r[`${f}_ws_mb`] || 0));
  const fams = run.families.filter(f => peakOf(f) > 0).sort((a, b) => peakOf(b) - peakOf(a));
  const named = fams.filter(f => f !== "other"), ramp = c.ramp;
  const colour = f => f === "other" ? c.other : ramp[Math.min(named.indexOf(f), ramp.length - 1)];
  const totals = rows.map(r => fams.reduce((s, f) => s + (r[`${f}_ws_mb`] || 0), 0));
  const avail = rows.map(r => r.available_mb);
  const totalRam = Math.max(0, ...rows.map(r => r.total_mb || 0));   // installed RAM; 0 for CSVs from before the column
  const yMax = Math.max(...totals, ...avail.filter(Number.isFinite), reserveGb * 1024, totalRam, 1) * 1.08;
  const tMax = Math.max(run.duration, 1);
  const x = t => m.l + (t / tMax) * pw, y = mb => m.t + ph - (mb / yMax) * ph;
  let g = "";
  const step = niceStep(GB(yMax), 6);
  for (let v = 0; v <= GB(yMax); v += step) {
    g += `<line class="grid" x1="${m.l}" x2="${m.l + pw}" y1="${y(v * 1024)}" y2="${y(v * 1024)}"/>` +
      `<text class="mute" x="${m.l - 10}" y="${y(v * 1024) + 5}" text-anchor="end">${v} GB</text>`;
  }
  const tstep = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800].find(v => v >= tMax / 8) ?? 3600;
  for (let t = 0; t <= tMax; t += tstep) {
    g += `<text class="mute" x="${x(t)}" y="${m.t + ph + 28}" text-anchor="middle">${t < 60 ? `${t} s` : `${(t / 60).toFixed(t % 60 ? 1 : 0)} min`}</text>`;
  }
  // stacked areas, biggest family at the bottom
  let below = rows.map(() => 0);
  for (const f of fams) {
    const top = rows.map((r, i) => below[i] + (r[`${f}_ws_mb`] || 0));
    const pts = [...run.t.map((t, i) => `${x(t)},${y(top[i])}`), ...run.t.map((t, i) => `${x(t)},${y(below[i])}`).reverse()];
    g += `<polygon points="${pts.join(" ")}" fill="${colour(f)}" data-family="${esc(f)}"/>`;
    // direct label at the right edge, at the middle of the band, when the band is tall enough to read
    const last = rows.length - 1, mid = (y(top[last]) + y(below[last])) / 2;
    if (y(below[last]) - y(top[last]) > 12) {
      g += `<text x="${m.l + pw + 12}" y="${mid + 5}">${esc(f)} <tspan class="mute">${fmtGb(peakOf(f))} peak</tspan></text>`;
    }
    below = top;
  }
  // free memory stacked on top of the programs: its top edge should come near the total RAM line; what is left
  // between them is memory no program owns privately (shared, kernel, file cache)
  if (totalRam > 0) {
    const ftop = totals.map((v, i) => v + (Number.isFinite(avail[i]) ? avail[i] : 0));
    const pts = [...run.t.map((t, i) => `${x(t)},${y(ftop[i])}`), ...run.t.map((t, i) => `${x(t)},${y(totals[i])}`).reverse()];
    g += `<polygon data-series="free-band" points="${pts.join(" ")}" fill="${c.line}" fill-opacity="0.12" stroke="${c.mute}" stroke-width="1" stroke-dasharray="4 4"/>`;
    const last = rows.length - 1, gapMid = (y(ftop[last]) + y(totalRam)) / 2;
    if (y(ftop[last]) - y(totalRam) > 22) g += `<text class="mute" x="${m.l + 12}" y="${gapMid + 5}">in use but not private to one program (shared memory, kernel, drivers)</text>`;
    g += `<text class="mute" x="${m.l + pw + 12}" y="${(y(ftop[last]) + y(totals[last])) / 2 + 5}">free (stacked)</text>`;
  }
  g += `<polyline data-series="available" fill="none" stroke="${c.line}" stroke-width="3" points="${run.t.map((t, i) => `${x(t)},${y(avail[i])}`).join(" ")}"/>`;
  g += `<line data-series="reserve" x1="${m.l}" x2="${m.l + pw}" y1="${y(reserveGb * 1024)}" y2="${y(reserveGb * 1024)}" stroke="${c.reserve}" stroke-width="2.5" stroke-dasharray="10 7"/>`;
  g += `<text x="${m.l + pw - 6}" y="${y(reserveGb * 1024) - 8}" text-anchor="end" fill="${c.reserve}" style="fill:${c.reserve}">reserve ${reserveGb} GB</text>`;
  // the peak of the stack: every program on the PC, including "other" (not only the agents' programs)
  const pi = totals.reduce((b, v, i) => (v > totals[b] ? i : b), 0), px = x(run.t[pi]), py = y(totals[pi]);
  const flip = px > m.l + pw - 330, side = flip ? -12 : 12, anchor = flip ? "end" : "start";
  g += `<circle cx="${px}" cy="${py}" r="6" fill="${c.bg}" stroke="${c.ink}" stroke-width="3"/>` +
    `<text class="halo" data-peak="all" x="${px + side}" y="${py - 12}" text-anchor="${anchor}" style="font-weight:600">all programs on the PC: ${fmtGb(totals[pi])}</text>`;
  // the step's own memory (the started command and everything it started) is its own line with its own peak
  const tree = rows.map(r => r.tree_ws_mb || 0);
  if (run.untracked) {
    // the tree line is not drawn (flat near zero, it would mislead); the cost is the free-memory drop, marked at its lowest point
    const li = avail.reduce((b, v, i) => (v < avail[b] ? i : b), 0), lx0 = x(run.t[li]), ly0 = y(avail[li]);
    const lflip = lx0 > m.l + pw - 400;
    g += `<circle cx="${lx0}" cy="${ly0}" r="6" fill="${c.tree}" stroke="${c.bg}" stroke-width="2"/>` +
      `<text class="halo" data-peak="step" x="${lx0 + (lflip ? -12 : 12)}" y="${ly0 + 30}" text-anchor="${lflip ? "end" : "start"}" style="font-weight:600;fill:${c.tree}">this step: cost ${fmtCost(run.drop)}, the drop in free memory</text>`;
  } else {
    g += `<polyline data-series="tree" fill="none" stroke="${c.tree}" stroke-width="3.5" points="${run.t.map((t, i) => `${x(t)},${y(tree[i])}`).join(" ")}"/>`;
    const ti = tree.reduce((b, v, i) => (v > tree[b] ? i : b), 0), tx = x(run.t[ti]), ty = y(tree[ti]);
    const tflip = tx > m.l + pw - 260;
    g += `<circle cx="${tx}" cy="${ty}" r="6" fill="${c.tree}" stroke="${c.bg}" stroke-width="2"/>` +
      `<text class="halo" data-peak="step" x="${tx + (tflip ? -12 : 12)}" y="${ty - 14}" text-anchor="${tflip ? "end" : "start"}" style="font-weight:600;fill:${c.tree}">this step: peak ${fmtGb(tree[ti])}</text>`;
  }
  // installed RAM: the stack plus the free line should end near it
  if (totalRam > 0) {
    g += `<line data-series="total" x1="${m.l}" x2="${m.l + pw}" y1="${y(totalRam)}" y2="${y(totalRam)}" stroke="${c.mute}" stroke-width="1.5"/>` +
      `<text class="mute" x="${m.l + pw + 12}" y="${y(totalRam) + 5}">total RAM ${fmtGb(totalRam)}</text>`;
  }
  g += `<text class="mute" x="${m.l}" y="${m.t - 12}">GB of physical memory (private working set), by program, all processes on the PC</text>`;
  // legend: the lines are named here, not on the plot, so no label sits on the data
  const items = [[c.line, "available memory (free)", ""], ...(run.untracked ? [] : [[c.tree, "this step", ""]]), [c.reserve, "reserve", "10 7"], ...(totalRam > 0 ? [[c.mute, "total RAM", ""]] : [])];
  let lx = m.l;
  for (const [col, name, dash] of items) {
    g += `<line x1="${lx}" x2="${lx + 34}" y1="104" y2="104" stroke="${col}" stroke-width="3"${dash ? ` stroke-dasharray="${dash}"` : ""}/>` +
      `<text x="${lx + 42}" y="109">${name}</text>`;
    lx += 42 + name.length * 8.6 + 28;
  }
  const head = `<text class="title" x="${m.l}" y="46">${esc(run.label)}</text>` +
    `<text class="sub mute" x="${m.l}" y="76">${fmtDuration(run.duration)}, ` +
    (run.untracked ? `cost ${fmtCost(run.drop)}, the drop in free memory; ` : `peak ${fmtGb(run.peakTree)} for the step and everything it started, `) +
    `the PC never below ${fmtGb(Math.min(...avail))} free</text>` +
    (run.untracked ? `<text class="mute" x="${m.l}" y="132" style="font-size:14px">${esc(noteOf(run))}</text>` : "");
  return page(theme, width, height, head + g, `${run.label}: memory`);
}

// Several runs: one horizontal bar each, the drop in free memory (cost to the PC); the run's time and its own
// processes' peak are written at the bar's end.
export function buildCompareHtml(runs, { theme = "light", width = 1440 } = {}) {
  const c = THEMES[theme], m = { l: 330, r: 330, t: 110, b: 60 }, bh = 46, gap = 18;
  const height = m.t + runs.length * (bh + gap) + m.b, pw = width - m.l - m.r;
  const max = Math.max(...runs.map(r => r.drop), 1) * 1.05;
  const sorted = [...runs].sort((a, b) => b.drop - a.drop);
  let g = "";
  // small steps (under 1 GB) get an axis in MB, big ones in GB
  const unit = max < 1024 ? 1 : 1024, uname = unit === 1 ? "MB" : "GB", step = niceStep(max / unit, 6);
  for (let v = 0; v <= max / unit; v += step) {
    const gx = m.l + (v * unit / max) * pw;
    g += `<line class="grid" x1="${gx}" x2="${gx}" y1="${m.t - 10}" y2="${height - m.b + 6}"/>` +
      `<text class="mute" x="${gx}" y="${height - m.b + 30}" text-anchor="middle">${v} ${uname}</text>`;
  }
  sorted.forEach((r, i) => {
    const yy = m.t + i * (bh + gap), w = (r.drop / max) * pw;
    g += `<text x="${m.l - 14}" y="${yy + bh / 2 + 5}" text-anchor="end">${esc(r.label)}</text>` +
      `<rect data-run="${esc(r.label)}" x="${m.l}" y="${yy}" width="${Math.max(w, 2)}" height="${bh}" fill="${c.ramp[theme === "light" ? 1 : 4]}"/>` +
      `<text x="${m.l + w + 12}" y="${yy + bh / 2 + 5}"><tspan style="font-weight:600">${fmtCost(r.drop)}</tspan> <tspan class="mute">in ${fmtDuration(r.duration)}</tspan></text>` +
      `<text class="mute" style="font-size:13px" x="${m.l + w + 12}" y="${yy + bh / 2 + 24}">own processes: ${r.untracked ? "not tracked" : fmtGb(r.peakTree)}</text>`;
  });
  const head = `<text class="title" x="40" y="46">What each step costs the PC in memory</text>` +
    `<text class="sub mute" x="40" y="76">The drop in free physical memory from the start of the step to its lowest point, and how long it ran</text>`;
  return page(theme, width, height, head + g, "Step memory comparison");
}

async function main(argv) {
  const files = [], opt = { reserve: 4, out: ".measure/charts", png: true, compare: false, cost: "auto" };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--reserve") opt.reserve = Number(argv[++i]);
    else if (a === "--out") opt.out = argv[++i];
    else if (a === "--no-png") opt.png = false;
    else if (a === "--compare") opt.compare = true;
    else if (a === "--cost") opt.cost = argv[++i];
    else files.push(a);
  }
  if (!files.length) throw new Error("give one or more CSV files from scripts/measure-step.ps1");
  if (!["auto", "tree", "free-drop"].includes(opt.cost)) throw new Error("--cost is auto, tree or free-drop");
  const runs = files.map(f => parseCsv(readFileSync(f, "utf8"), labelOf(f), opt.cost));
  const out = resolve(opt.out);
  mkdirSync(out, { recursive: true });
  const jobs = [];
  for (const theme of ["light", "dark"]) {
    if (opt.compare) {
      const html = buildCompareHtml(runs, { theme });
      jobs.push([`compare-${theme}`, html, 110 + runs.length * 64 + 60]);
    } else {
      for (const r of runs) jobs.push([`${r.label}-${theme}`, buildChartHtml(r, { theme, reserveGb: opt.reserve }), 720]);
    }
  }
  let edge = null;
  for (const [name, html, h] of jobs) {
    const file = join(out, `${name}.html`);
    writeFileSync(file, html);
    console.log(`  ${name}.html`);
    if (!opt.png) continue;
    const { startEdge } = await import("./cdp.mjs");
    edge = await startEdge({ width: 1440, height: h, scale: 2 });
    try {
      await edge.go(pathToFileURL(file).href);
      const r = await edge.send("Page.captureScreenshot", { format: "png" });
      writeFileSync(join(out, `${name}.png`), Buffer.from(r.result.data, "base64"));
      console.log(`  ${name}.png`);
    } finally { edge.close(); }
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  main(process.argv.slice(2)).then(() => process.exit(0), e => { console.error(e.message); process.exit(1); });
}
