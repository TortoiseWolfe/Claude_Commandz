"use strict";
// axe-core accessibility test for the lane board - runs in CI
// Usage: node test-a11y.js                          run axe on the drawn board, dark and light
//        node test-a11y.js --selftest-empty-page    prove an empty page FAILS (exit 0 only when the check refuses it)
//        node test-a11y.js --selftest-measure       prove the pixel contrast measure fails poor contrast on a gradient
//        node test-a11y.js --print-known           print the violations found now, in the known-list format
// Known violations: test-a11y-known.txt lists the board's real violations that are still open (one per line: theme, rule,
// element, tab-separated; each has a ticket). The run fails on any violation NOT on the list, and fails on a listed one that
// is gone, so a fix has to take its line out and the list can only get shorter.
// Exits with code 1 if any WCAG 2.2 AA violation is found, or if the board did not draw the fixture lanes.
//
// The board is served over http (Chromium will not fetch() from file://) and its data requests are answered from
// test-fixtures with page.route, set up before the page loads. The page is checked only after real tiles, with the
// fixture's own lane names, are on it: an empty page is a failure, never a pass.

const { chromium } = require('playwright');
const { AxeBuilder } = require('@axe-core/playwright');
const fs = require('fs');
const http = require('http');
const path = require('path');

const SITE_DIR = __dirname;
const FIXTURE_DIR = process.env.A11Y_FIXTURE_DIR || path.join(__dirname, 'test-fixtures');
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
const COUNT_IF_INCOMPLETE = ['aria-prohibited-attr'];
const KNOWN_FILE = process.env.A11Y_KNOWN_FILE || path.join(__dirname, 'test-a11y-known.txt');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json' };

// A small static server for the site folder (the page's own files). Data is not served from here: page.route answers it.
function serveSite() {
  const server = http.createServer((req, res) => {
    const pathname = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    const rel = pathname === '/' ? 'index.html' : pathname.replace(/^\/+/, '');
    const file = path.join(SITE_DIR, rel);
    if (!file.startsWith(SITE_DIR + path.sep) || rel.startsWith('test-fixtures') || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
      res.writeHead(404); res.end(); return;
    }
    res.writeHead(200, { 'content-type': TYPES[path.extname(file)] || 'application/octet-stream', 'cache-control': 'no-store' });
    res.end(req.method === 'HEAD' ? undefined : fs.readFileSync(file));
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(server)));
}

// Answer every /data/*.json request from the fixtures. emptyPage: answer 404 instead, so the page has nothing to draw.
async function routeFixtures(page, emptyPage) {
  await page.route('**/data/*.json*', async (route) => {
    const name = path.basename(new URL(route.request().url()).pathname);
    const file = path.join(FIXTURE_DIR, name);
    if (emptyPage || !fs.existsSync(file)) { await route.fulfill({ status: 404, body: 'not found' }); return; }
    await route.fulfill({ status: 200, contentType: 'application/json', body: fs.readFileSync(file, 'utf8') });
  });
}

// The board asks for system-ui, which is a different font on every machine, and the gauge readouts and labels sit on drawn
// dials, so whether a glyph lands on a tick or a gold patch depends on the font: the same page passed on one machine and failed
// in CI. Pin one font for the whole run (DejaVu Sans: package fonts-dejavu-core, installed by the CI job) and refuse to run
// without it, so every machine measures the same picture and the known list holds everywhere.
const TEST_FONT = 'DejaVu Sans';
async function pinTestFont(page) {
  await page.addStyleTag({ content: '*, *::before, *::after { font-family: "' + TEST_FONT + '" !important; }' });
  const installed = await page.evaluate((f) => {
    const w = (family) => { const c = document.createElement('canvas').getContext('2d'); c.font = '40px ' + family; return c.measureText('Wmiql0O1 gauge').width; };
    return w('"' + f + '", serif') !== w('serif') || w('"' + f + '", monospace') !== w('monospace');
  }, TEST_FONT);
  if (!installed) throw new Error('the font "' + TEST_FONT + '" is not installed here; install fonts-dejavu-core, or the test cannot measure the same picture as CI');
}

function fixtureLaneNames() {
  const model = JSON.parse(fs.readFileSync(path.join(FIXTURE_DIR, 'model.json'), 'utf8'));
  const names = (model.lanes || []).map((l) => l.name).filter(Boolean);
  if (names.length === 0) throw new Error('the fixture model.json has no lanes, so the test would check an empty page');
  return names;
}

// Throws unless the board drew real tiles and showed the fixture lane names; this is what keeps an empty page from passing.
// Most tiles sit inside closed <details> panels, so they are in the page but not visible: count them as attached.
async function assertBoardDrawn(page, names) {
  await page.locator('.tile').first().waitFor({ state: 'attached', timeout: 10000 });
  const text = await page.evaluate(() => document.body.textContent);
  const tiles = await page.locator('.tile').count();
  if (tiles < 1) throw new Error('the board drew no tile');
  if (!names.some((n) => text.includes(n))) throw new Error(`none of the fixture lanes (${names.join(', ')}) is on the page`);
}

// axe cannot decide the colour contrast of text over a gradient, over drawn shapes (the gauges) or of a single character, and
// files it under "incomplete". A check that could not decide is a skipped check, so decide it here, from the rendered pixels:
// draw the element with its text and again with its text hidden. The pixels that differ are the glyphs; the same pixels in the
// hidden drawing are what sits behind them. The worst contrast ratio of the text colour against those pixels must reach 4.5
// (3 for large text, WCAG 1.4.3). Returns { ok: false, why } when it cannot measure, so the node stays incomplete.
const HIDE_TEXT_CSS = '[data-measure-hide], [data-measure-hide] * { color: transparent !important; fill: transparent !important; '
  + 'stroke: transparent !important; -webkit-text-fill-color: transparent !important; text-shadow: none !important; }';

function luminance([r, g, b]) {
  const f = (c) => { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}

async function measureContrast(page, selector) {
  const info = await page.evaluate((sel) => {
    const el = document.querySelector(sel);
    if (!el) return { error: 'the element is gone' };
    const svg = el instanceof SVGElement;
    const cs = getComputedStyle(el);
    const m = (svg ? cs.fill : cs.color).match(/^rgba?\(([\d.]+), ([\d.]+), ([\d.]+)(?:, ([\d.]+))?\)$/);
    if (!m) return { error: 'the text colour is not a plain colour: ' + (svg ? cs.fill : cs.color) };
    let opacity = svg ? parseFloat(cs.fillOpacity) : 1;
    for (let e = el; e; e = e.parentElement) opacity *= parseFloat(getComputedStyle(e).opacity);
    const scale = svg && el.getScreenCTM() ? Math.abs(el.getScreenCTM().a) : 1;
    const r = el.getBoundingClientRect();
    return {
      fg: [+m[1], +m[2], +m[3]], alpha: (m[4] === undefined ? 1 : +m[4]) * opacity,
      px: parseFloat(cs.fontSize) * scale, bold: parseInt(cs.fontWeight, 10) >= 700,
      clip: { x: Math.floor(r.x + scrollX) - 1, y: Math.floor(r.y + scrollY) - 1, width: Math.ceil(r.width) + 2, height: Math.ceil(r.height) + 2 }
    };
  }, selector);
  if (info.error) return { ok: false, why: info.error };
  if (info.clip.width < 3 || info.clip.height < 3) return { ok: false, why: 'the element has no size' };
  const shot = () => page.screenshot({ clip: info.clip, fullPage: true, animations: 'disabled' });
  await page.evaluate((css) => {
    if (document.getElementById('measure-hide-css')) return;
    const s = document.createElement('style');
    s.id = 'measure-hide-css';
    s.textContent = css;
    document.head.appendChild(s);
  }, HIDE_TEXT_CSS);
  const settle = () => page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
  await settle();
  const withText = await shot();
  await page.evaluate((sel) => document.querySelector(sel).setAttribute('data-measure-hide', ''), selector);
  await settle();
  const withoutText = await shot();
  await page.evaluate((sel) => document.querySelector(sel).removeAttribute('data-measure-hide'), selector);
  const behind = await page.evaluate(async ([a, b]) => {
    const load = async (s) => {
      const bmp = await createImageBitmap(await (await fetch('data:image/png;base64,' + s)).blob());
      const c = new OffscreenCanvas(bmp.width, bmp.height), x = c.getContext('2d');
      x.drawImage(bmp, 0, 0);
      return x.getImageData(0, 0, bmp.width, bmp.height).data;
    };
    const on = await load(a), off = await load(b), seen = new Set();
    for (let i = 0; i < on.length; i += 4) {
      if (Math.abs(on[i] - off[i]) + Math.abs(on[i + 1] - off[i + 1]) + Math.abs(on[i + 2] - off[i + 2]) >= 24) {
        seen.add(off[i] + ',' + off[i + 1] + ',' + off[i + 2]);
      }
    }
    return [...seen].slice(0, 3000);
  }, [withText.toString('base64'), withoutText.toString('base64')]);
  if (!behind.length) return { ok: false, why: 'no pixel of the text could be told apart from what is behind it' };
  const need = info.px >= 24 || (info.px >= 18.66 && info.bold) ? 3 : 4.5;
  let worst = Infinity, worstBg = '';
  for (const s of behind) {
    const bg = s.split(',').map(Number);
    const mixed = info.fg.map((c, i) => info.alpha * c + (1 - info.alpha) * bg[i]);
    const [hi, lo] = [luminance(mixed), luminance(bg)].sort((p, q) => q - p);
    const r = (hi + 0.05) / (lo + 0.05);
    if (r < worst) { worst = r; worstBg = s; }
  }
  return { ok: true, ratio: worst, need, fg: info.fg.join(','), worstBg, behindColours: behind.length };
}

// Axe skips what is not shown, so scan once with the page as drawn, then once with each state panel (Blocked, Working...)
// opened in turn, and merge what was found (the same rule on the same element counts once).
async function scanAllPanels(page) {
  const found = new Map();
  const undecided = new Map();   // rule id -> the nodes neither axe nor measureContrast could decide
  const measured = new Map();    // element -> its measureContrast answer, so a node axe leaves open in every scan is measured once
  let passes = 0, inapplicable = 0;
  const scan = async (first) => {
    const r = await new AxeBuilder({ page }).withTags(TAGS).analyze();
    if (first) { passes = r.passes.length; inapplicable = r.inapplicable.length; }
    for (const rule of r.incomplete) {
      for (const n of rule.nodes) {
        const where = n.target.join(' ');
        if (COUNT_IF_INCOMPLETE.includes(rule.id)) {
          // axe files an aria-label on a generic element that has text inside it under "incomplete" (needs review), not under
          // violations, though a screen reader never announces it. Count that rule as a violation (issue 556).
          const entry = found.get(rule.id) || { id: rule.id, impact: rule.impact, description: rule.description, nodes: new Map() };
          entry.nodes.set(where, n);
          found.set(rule.id, entry);
          continue;
        }
        if (!measured.has(where)) {
          measured.set(where, rule.id === 'color-contrast' && n.target.length === 1 ? await measureContrast(page, n.target[0]) : { ok: false, why: 'axe could not decide' });
        }
        const m = measured.get(where);
        if (!m.ok) {
          const list = undecided.get(rule.id) || new Map();
          list.set(where, m.why);
          undecided.set(rule.id, list);
        } else if (m.ratio < m.need) {
          const entry = found.get(rule.id) || { id: rule.id, impact: rule.impact, description: rule.description, nodes: new Map() };
          entry.nodes.set(where, Object.assign({}, n, { measure: m }));
          found.set(rule.id, entry);
        }
      }
    }
    for (const v of r.violations) {
      const entry = found.get(v.id) || { id: v.id, impact: v.impact, description: v.description, nodes: new Map() };
      for (const n of v.nodes) entry.nodes.set(n.target.join(' '), n);
      found.set(v.id, entry);
    }
  };
  await scan(true);
  const ids = await page.$$eval('#details details', (ds) => ds.filter((d) => d.querySelector('.tile, .chip-lane, a')).map((d) => d.id));
  for (const id of ids) {
    await page.evaluate((i) => { document.getElementById(i).open = true; }, id);
    await page.locator('#' + id + ' .body').waitFor({ state: 'visible', timeout: 5000 });
    await scan(false);
  }
  const violations = [...found.values()].map((e) => ({ id: e.id, impact: e.impact, description: e.description, nodes: [...e.nodes.values()] }));
  const open = [...undecided].flatMap(([id, nodes]) => [...nodes].map(([where, why]) => id + ' | ' + where + ' | ' + why));
  return { violations, passes: { length: passes }, incomplete: { length: undecided.size, open }, inapplicable: { length: inapplicable } };
}

async function runAxe(browser, base, theme, label, emptyPage) {
  // reducedMotion: the gauge needles swing for over a second (board.css .needle), and a scan that lands mid-swing sees the needle
  // over a readout; on a slow runner that flagged readouts a fast machine does not. The board's own reduced-motion rule makes the
  // needles jump to their place, so every run measures the same picture.
  const context = await browser.newContext({ colorScheme: theme, reducedMotion: 'reduce' });
  try {
    const page = await context.newPage();
    await routeFixtures(page, emptyPage);
    await page.goto(base + '/index.html', { waitUntil: 'domcontentloaded' });
    await pinTestFont(page);
    await assertBoardDrawn(page, fixtureLaneNames());
    return { theme: label, results: await scanAllPanels(page) };
  } finally {
    await context.close();
  }
}

async function selftestEmptyPage(browser, base) {
  let refused = null;
  try {
    await runAxe(browser, base, 'dark', 'Dark', true);
  } catch (e) {
    refused = e;
  }
  if (!refused) {
    console.log('FAIL: the check passed an empty page');
    process.exit(1);
  }
  if (String(refused.message).includes('is not installed here')) {
    console.log('FAIL: the run stopped for the missing font, so it never showed that an empty page is refused: ' + refused.message);
    process.exit(1);
  }
  console.log('ok: an empty page is refused (' + String(refused.message).split('\n')[0] + ')');
  process.exit(0);
}

// Proves measureContrast can fail: white text on a white-to-grey gradient (poor), and on a white-to-black gradient with the
// text where it is dark enough (good). Exit 0 only when the poor one is below 4.5 and the good one is above it.
async function selftestMeasure(browser) {
  const context = await browser.newContext();
  try {
    const page = await context.newPage();
    const html = (fg) => '<body style="margin:0"><div id="t" style="width:200px;height:60px;font:700 20px sans-serif;color:' + fg
      + ';background:linear-gradient(90deg,#fff,#bbb)">Hello</div>';
    await page.setContent(html('#fff'));
    const poor = await measureContrast(page, '#t');
    await page.setContent(html('#000'));
    const good = await measureContrast(page, '#t');
    const ok = poor.ok && good.ok && poor.ratio < poor.need && good.ratio >= good.need;
    console.log((ok ? 'ok' : 'FAIL') + ': measureContrast on a gradient: white text ' + (poor.ok ? poor.ratio.toFixed(2) : poor.why)
      + ' (must be under ' + poor.need + '), black text ' + (good.ok ? good.ratio.toFixed(2) : good.why) + ' (must reach ' + good.need + ')');
    process.exit(ok ? 0 : 1);
  } finally {
    await context.close();
  }
}

async function main() {
  const server = await serveSite();
  const base = 'http://127.0.0.1:' + server.address().port;
  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] });
  try {
    if (process.argv.includes('--selftest-empty-page')) await selftestEmptyPage(browser, base);
    if (process.argv.includes('--selftest-measure')) await selftestMeasure(browser);

    console.log('Running axe-core WCAG 2.2 AA tests...\n');
    // one after the other: with both themes drawing at once, the Dark Spent today label was measured in some runs and not in others
    const dark = await runAxe(browser, base, 'dark', 'Dark', false);
    const light = await runAxe(browser, base, 'light', 'Light', false);

    const found = new Set();
    const detail = new Map();
    const open = [];
    for (const { theme, results } of [dark, light]) {
      console.log(`=== ${theme} Theme ===`);
      console.log(`Violations: ${results.violations.length}`);
      console.log(`Passes: ${results.passes.length}`);
      console.log(`Incomplete: ${results.incomplete.length}`);
      console.log(`Inapplicable: ${results.inapplicable.length}\n`);
      for (const o of results.incomplete.open) open.push(theme + ' | ' + o);
      for (const v of results.violations) {
        for (const n of v.nodes) {
          const key = [theme, v.id, n.target.join(' ')].join('\t');
          found.add(key);
          // what axe measured, so a violation that shows only on another machine can be read from its log
          const d = ((n.any || [])[0] || {}).data || {};
          if (n.measure) detail.set(key, ' [pixel measure: text ' + n.measure.fg + ' on the worst pixel ' + n.measure.worstBg + ' = ' + n.measure.ratio.toFixed(2) + ' (needs ' + n.measure.need + '), ' + n.measure.behindColours + ' colours behind it]');
          else if (d.fgColor || d.bgColor) detail.set(key, ' [axe: ' + d.fgColor + ' on ' + d.bgColor + ', ratio ' + d.contrastRatio + ', ' + d.fontSize + ']');
        }
      }
    }
    if (process.argv.includes('--print-known')) { console.log([...found].sort().join('\n')); return; }

    const known = new Set(fs.existsSync(KNOWN_FILE)
      ? fs.readFileSync(KNOWN_FILE, 'utf8').split('\n').filter((l) => l.trim() && !l.startsWith('#')) : []);
    const fresh = [...found].filter((k) => !known.has(k)).sort();
    const fixed = [...known].filter((k) => !found.has(k)).sort();
    const show = (k) => '  - ' + k.split('\t').join('  |  ') + (detail.get(k) || '');
    if (fresh.length) console.log('NEW VIOLATIONS (not on the known list):\n' + fresh.map(show).join('\n') + '\n');
    if (fixed.length) console.log('FIXED, REMOVE FROM test-a11y-known.txt:\n' + fixed.map(show).join('\n') + '\n');
    if (open.length) console.log('NOT DECIDED (axe could not tell, and neither could the pixel measure):\n' + open.map((o) => '  - ' + o).join('\n') + '\n');
    if (open.length) {
      console.log('FAIL: a check that cannot decide is a skipped check');
      process.exitCode = 1;
    }
    if (fresh.length || fixed.length) {
      console.log('FAIL: the board\'s WCAG 2.2 AA violations differ from the known list');
      process.exitCode = 1;
    } else if (!open.length) {
      console.log(`PASS: no new WCAG 2.2 AA violation on the drawn board (${known.size} known, each with a ticket)`);
    }
  } finally {
    await browser.close();
    server.close();
  }
}

main().catch((e) => { console.error(e); process.exit(1); });
