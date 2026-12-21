"use strict";
// Contrast test for the lane board's colours, on BOTH themes (WCAG 2.2 AA).
// Usage: node test-contrast.js            run every row on the dark and the light theme
//        node test-contrast.js --selftest prove the test itself notices a wrong colour and a missing light theme
//        node test-contrast.js --print-known   list the failing rows in the form test-contrast-known.txt wants
//
// Every colour is READ from board.css (and the dial faces from index.html), never typed in here:
// each row names an element the way the page nests it (".tile .line a"), and the colour is the one the
// cascade gives that element (selector weight, then the later rule), with the light theme's rules on top
// of the dark ones when the theme is light. Changing a colour in board.css therefore changes a row.
//
// test-contrast-known.txt lists the rows that fail today (issue 555 fixes them). The run fails on a failing
// row that is not listed, and on a listed row that now passes: each fix deletes its line.

const fs = require("fs");
const path = require("path");

function hexToRgb(hex) {
  if (typeof hex !== "string") return null;
  let h = hex.trim().replace(/^#/, "");
  if (/^[a-f\d]{3}$/i.test(h)) h = h.split("").map(c => c + c).join("");
  if (/^[a-f\d]{8}$/i.test(h)) h = h.slice(0, 6);
  const m = /^([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(h);
  return m ? { r: parseInt(m[1], 16), g: parseInt(m[2], 16), b: parseInt(m[3], 16) } : null;
}
function luminance(rgb) {
  const s = [rgb.r, rgb.g, rgb.b].map(c => { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); });
  return 0.2126 * s[0] + 0.7152 * s[1] + 0.0722 * s[2];
}
function ratio(a, b) {
  const x = hexToRgb(a), y = hexToRgb(b);
  if (!x || !y) return null;
  const l1 = luminance(x), l2 = luminance(y);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

// ---- reading board.css -------------------------------------------------------------------------------------

function declarations(body) {
  const out = {};
  for (const part of body.split(";")) {
    const i = part.indexOf(":");
    if (i < 0) continue;
    const prop = part.slice(0, i).trim().toLowerCase();
    let val = part.slice(i + 1).trim();
    const important = /!\s*important\s*$/i.test(val);
    val = val.replace(/!\s*important\s*$/i, "").trim();
    if (prop) out[prop] = { val, important };
  }
  return out;
}

// Every plain rule, tagged with where it sits: "base", or "light" inside @media (prefers-color-scheme: light).
// Other at-rules (keyframes, width queries, reduced motion) are not colour rules for this test and are skipped.
function parseRules(css) {
  css = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const rules = [];
  let order = 0;
  function walk(text, ctx) {
    let i = 0;
    while (i < text.length) {
      const open = text.indexOf("{", i);
      if (open < 0) break;
      const head = text.slice(i, open).trim();
      let depth = 1, j = open + 1;
      while (j < text.length && depth > 0) { if (text[j] === "{") depth++; else if (text[j] === "}") depth--; j++; }
      const body = text.slice(open + 1, j - 1);
      i = j;
      if (head.startsWith("@")) {
        if (/^@media\s*\(\s*prefers-color-scheme\s*:\s*light\s*\)/i.test(head)) walk(body, "light");
        continue;
      }
      for (const sel of head.split(",")) rules.push({ sel: sel.trim(), decl: declarations(body), ctx, order: order++ });
    }
  }
  walk(css, "base");
  return rules;
}

// ".tile .line a" -> [ [".tile"], [".line"], ["a"] ]. A selector with a pseudo-class, attribute, child or sibling
// combinator is not matched (null): the probes name plain nested elements only.
function compounds(sel) {
  if (/[:\[>+~*]/.test(sel)) return null;
  const out = [];
  for (const c of sel.split(/\s+/).filter(Boolean)) {
    const parts = c.match(/[.#]?[A-Za-z_][\w-]*/g);
    if (!parts || parts.join("") !== c) return null;
    out.push(parts);
  }
  return out;
}
function specificity(cs) {
  let s = 0;
  for (const c of cs) for (const p of c) s += p[0] === "#" ? 100 : p[0] === "." ? 10 : 1;
  return s;
}
// the rule applies when its compounds fit, in order, inside the chain, the last one on the chain's last element
function matches(ruleCs, chain) {
  let k = ruleCs.length - 1;
  const subset = (rc, cc) => rc.every(p => cc.includes(p));
  if (k < 0 || !subset(ruleCs[k], chain[chain.length - 1])) return false;
  k--;
  for (let c = chain.length - 2; c >= 0 && k >= 0; c--) if (subset(ruleCs[k], chain[c])) k--;
  return k < 0;
}

function makeSheet(css, html) {
  const rules = parseRules(css).map(r => ({ ...r, cs: compounds(r.sel) }));
  const root = (ctx) => {
    const t = {};
    for (const r of rules) if (r.sel === ":root" && r.ctx === ctx) for (const [p, d] of Object.entries(r.decl)) if (p.startsWith("--")) t[p] = d.val;
    return t;
  };
  const tokens = { dark: root("base") };
  tokens.light = { ...tokens.dark, ...root("light") };

  const stops = {};   // gradient id -> its first stop colour (the middle of the dial face)
  for (const m of html.matchAll(/<(?:radial|linear)Gradient id="([^"]+)"[^>]*><stop[^>]*stop-color="(#[0-9a-fA-F]{3,8})"/g)) stops[m[1]] = m[2];

  const chainOf = (s) => s.trim().split(/\s+/).map(c => c.match(/[.#]?[A-Za-z_][\w-]*/g));

  // The value the cascade gives `prop` on the last element of `chain` in `theme`.
  function effective(theme, chainText, prop, depth = 0) {
    if (depth > 6) return null;
    const chain = chainOf(chainText);
    let best = null;
    const prefixes = prop.startsWith("--") ? chain.map((_, i) => chain.slice(0, chain.length - i)) : [chain];
    for (const ch of prefixes) {
      for (const r of rules) {
        if (!r.cs || !r.decl[prop]) continue;
        if (r.ctx === "light" && theme !== "light") continue;
        if (!matches(r.cs, ch)) continue;
        const weight = (r.decl[prop].important ? 10000 : 0) + specificity(r.cs);
        if (!best || weight > best.weight || (weight === best.weight && r.order > best.order)) best = { weight, order: r.order, val: r.decl[prop].val };
      }
      if (best) break;   // a custom property comes from the nearest ancestor that sets it
    }
    if (!best) return null;
    return resolve(theme, chainText, best.val, depth + 1);
  }
  function resolve(theme, chainText, val, depth) {
    const v = val.match(/^var\(\s*(--[\w-]+)\s*\)$/);
    if (v) {
      const fromChain = effective(theme, chainText, v[1], depth);
      return fromChain !== null ? fromChain : (tokens[theme][v[1]] !== undefined ? resolve(theme, chainText, tokens[theme][v[1]], depth + 1) : null);
    }
    const u = val.match(/^url\(\s*#([\w-]+)\s*\)$/);
    if (u) return stops[u[1]] || null;
    return val;
  }
  return { rules, tokens, effective };
}

// ---- the rows ------------------------------------------------------------------------------------------------
// Each row: [label, foreground, background, threshold]. A foreground or background is
//   { token: "--text" }            a colour token of the theme
//   { el: ".tile .line a", prop }  what the cascade gives that element (default prop: color / background)
//   { hex: "#ffffff" }             only where the page itself draws it as a literal (the focus ring)
const T = (n) => ({ token: n });
const E = (el, prop) => ({ el, prop });
const states = ["blocked", "ready", "working", "done", "parked", "idle", "past"];

function buildRows() {
  const rows = [];
  for (const s of states) {
    rows.push([`Badge ${s}`, T(["idle", "past"].includes(s) ? "--badge-txt-dark" : "--badge-txt-light"), T("--" + s), 4.5]);
    rows.push([`Count ${s}`, T(`--${s}-ct`), T("--panel"), 4.5]);
  }
  rows.push(["Text on bg", T("--text"), T("--bg"), 4.5], ["Text on panel", T("--text"), T("--panel"), 4.5]);
  rows.push(["Muted on bg", T("--muted"), T("--bg"), 4.5], ["Muted on panel", T("--muted"), T("--panel"), 4.5]);

  // links
  for (const el of [".tile .line a", ".tile .act a", ".tile .links a", ".chip-lane a"]) {
    rows.push([`Link ${el} on panel`, E(el, "color"), T("--panel"), 4.5]);
  }
  rows.push(["Link pill .tile .links a.lk", E(".tile .links a.lk", "color"), E(".tile .links a.lk", "background"), 4.5]);

  // priority flags
  for (const p of ["P0", "P1", "P2", "P3", "P4"]) rows.push([`Flag ${p}`, E(`.f-${p} .flag`, "color"), E(`.f-${p} .flag`, "background"), 4.5]);

  // alarm lamp, intake change, machine chips
  rows.push(["Lamp text lit", E(".lamp-lit", "color"), T("--panel"), 4.5]);
  rows.push(["Intake change down", E(".intake-total .tot-change.down", "color"), E(".intake-total", "background"), 4.5]);
  rows.push(["Intake change up", E(".intake-total .tot-change.up", "color"), E(".intake-total", "background"), 4.5]);
  rows.push(["Machine chip old", E(".machine-chip.old", "color"), E(".machine-chip", "background"), 4.5]);

  // focus rings: the outline colour board.css gives each focusable thing, against the page and the panel it sits on
  for (const sel of [".engine:focus-visible", ".count:focus-visible", ".tile:focus-visible", ".chip-lane:focus-visible"]) {
    rows.push([`Focus ring ${sel} on bg`, { exact: sel, prop: "outline" }, T("--bg"), 3]);
    rows.push([`Focus ring ${sel} on panel`, { exact: sel, prop: "outline" }, T("--panel"), 3]);
  }

  // the dials: dark (unlit) and lit, each against its own face
  for (const [state, g] of [["dark", ".g"], ["lit", ".g.lit"]]) {
    const face = E(`${g} .face`, "fill");
    rows.push([`Gauge readout ${state}`, E(`${g} .readout`, "fill"), face, 4.5]);
    rows.push([`Gauge ink ${state}`, E(`${g} .ink`, "fill"), face, 4.5]);
    rows.push([`Gauge needle ${state} (UI)`, E(`${g} .needle path`, "fill"), face, 3]);
    rows.push([`Gauge track ${state} (UI)`, E(`${g} .track`, "stroke"), face, 3]);
    rows.push([`Dial red zone ${state} (UI)`, E(`${g} .red-zone`, "stroke"), face, 3]);
  }
  rows.push(["Gauge track room lit (UI)", E(".g.lit .track.room", "stroke"), E(".g.lit .face", "fill"), 3]);
  return rows;
}

function colourOf(sheet, theme, spec) {
  if (spec.hex) return spec.hex;
  if (spec.exact) {   // a rule written for exactly this selector (a :focus-visible rule): the last one in force wins
    let best = null;
    for (const r of sheet.rules) {
      if (r.sel !== spec.exact || !r.decl[spec.prop] || (r.ctx === "light" && theme !== "light")) continue;
      if (!best || r.order > best.order) best = r;
    }
    const hex = best && best.decl[spec.prop].val.match(/#[0-9a-fA-F]{3,8}\b/g);
    return hex ? hex[hex.length - 1] : null;   // "3px solid #fff": the colour is the last word
  }
  if (spec.token) return sheet.tokens[theme][spec.token] || null;
  const prop = spec.prop === "background" ? "background" : spec.prop;
  let v = sheet.effective(theme, spec.el, prop);
  if (v === null && prop === "background") v = sheet.effective(theme, spec.el, "background-color");
  return v;
}

function evaluate(css, html) {
  const sheet = makeSheet(css, html);
  const results = [];
  for (const theme of ["dark", "light"]) {
    for (const [label, fgS, bgS, need] of buildRows()) {
      const fg = colourOf(sheet, theme, fgS), bg = colourOf(sheet, theme, bgS);
      const r = ratio(fg, bg);
      results.push({ id: `${theme} | ${label}`, fg, bg, ratio: r, need, ok: r !== null && r >= need, unreadable: r === null });
    }
  }
  return { sheet, results };
}

// ---- self test: the test must notice a wrong colour and a missing light theme --------------------------------
function selftest(css, html) {
  const fails = [];
  const base = evaluate(css, html);
  const row = (res, id) => res.results.find(r => r.id === id);
  if (base.sheet.tokens.light["--bg"] === base.sheet.tokens.dark["--bg"]) fails.push("the light :root block was not read (light --bg equals dark --bg)");
  // 1. a gauge colour changed in board.css must change a gauge row
  const badInk = css.replace(".g .ink{fill:#e8d8c0}", ".g .ink{fill:#4a4338}");
  if (badInk === css) fails.push("selftest cannot find '.g .ink{fill:#e8d8c0}' in board.css");
  else if (row(evaluate(badInk, html), "dark | Gauge ink dark").ok) fails.push("a dark gauge ink matching its face still passed: gauge colours are not read from board.css");
  // 2. the light link colour changed in board.css must change a light link row
  const goodLink = css.replace(/(\.tile \.line a,\.tile \.act a,\.tile \.links a,\.chip-lane a\{color:)#9cc7ff/, "$1#1d4ed8");
  if (goodLink === css) fails.push("selftest cannot find the link rule in board.css");
  else {
    const before = row(base, "light | Link .tile .line a on panel"), after = row(evaluate(goodLink, html), "light | Link .tile .line a on panel");
    if (!(after.ratio > before.ratio)) fails.push("changing the link colour in board.css did not change the light link row");
  }
  // 3. a rule inside the light block must reach the light rows
  const lightOnly = css.replace("  .lamp-lit{color:#fca5a5}", "  .lamp-lit{color:#7f1d1d}");
  if (lightOnly === css) fails.push("selftest cannot find the light '.lamp-lit' rule in board.css");
  else if (row(evaluate(lightOnly, html), "light | Lamp text lit").fg !== "#7f1d1d" || row(evaluate(lightOnly, html), "dark | Lamp text lit").fg === "#7f1d1d") fails.push("a rule in the light block does not reach only the light rows");
  return fails;
}

// ---- run ---------------------------------------------------------------------------------------------------
const css = fs.readFileSync(path.join(__dirname, "board.css"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "index.html"), "utf8");

if (process.argv.includes("--selftest")) {
  const fails = selftest(css, html);
  for (const f of fails) console.log("SELFTEST FAIL: " + f);
  console.log(fails.length ? "❌ selftest failed" : "✅ selftest passed");
  process.exit(fails.length ? 1 : 0);
}

const { results } = evaluate(css, html);
const failing = results.filter(r => !r.ok);
if (process.argv.includes("--print-known")) {
  for (const r of failing) console.log(r.id);
  process.exit(0);
}

const knownFile = path.join(__dirname, "test-contrast-known.txt");
const known = fs.existsSync(knownFile)
  ? fs.readFileSync(knownFile, "utf8").split("\n").map(l => l.replace(/#.*$/, "").trim()).filter(Boolean)
  : [];

console.log("=== Contrast, both themes ===\n");
for (const r of results) {
  const mark = r.ok ? "✓" : known.includes(r.id) ? "~" : "✗";
  console.log(`${mark} ${r.id}: ${r.ratio === null ? "N/A" : r.ratio.toFixed(2)}:1 (need ${r.need}:1) FG:${r.fg} BG:${r.bg}`);
}

const problems = [];
for (const r of failing) if (!known.includes(r.id)) problems.push(`new failure: ${r.id} (${r.ratio === null ? "colour not found" : r.ratio.toFixed(2) + ":1"}, need ${r.need}:1)`);
for (const k of known) {
  const r = results.find(x => x.id === k);
  if (!r) problems.push(`listed row does not exist any more: ${k} (delete its line in test-contrast-known.txt)`);
  else if (r.ok) problems.push(`listed row now passes: ${k} (delete its line in test-contrast-known.txt)`);
}
console.log(`\n=== SUMMARY ===\nRows: ${results.length}, failing: ${failing.length}, listed as known: ${known.length}`);
if (problems.length) {
  console.log("\n❌ FAIL:\n" + problems.map(p => "  " + p).join("\n"));
  process.exit(1);
}
console.log(failing.length ? "\n✅ PASS: every failing row is listed in test-contrast-known.txt (issue 555 fixes them)" : "\n✅ PASS: all colours meet WCAG thresholds on both themes");
