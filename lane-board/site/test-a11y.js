"use strict";
// axe-core accessibility test for the lane board - runs in CI
// Usage: node test-a11y.js                          run axe on the drawn board, dark and light
//        node test-a11y.js --selftest-empty-page    prove an empty page FAILS (exit 0 only when the check refuses it)
//        node test-a11y.js --print-known            print the violations found now, in the known-list format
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

// Axe skips what is not shown, so scan once with the page as drawn, then once with each state panel (Blocked, Working...)
// opened in turn, and merge what was found (the same rule on the same element counts once).
async function scanAllPanels(page) {
  const found = new Map();
  let passes = 0, incomplete = 0, inapplicable = 0;
  const scan = async (first) => {
    const r = await new AxeBuilder({ page }).withTags(TAGS).analyze();
    if (first) { passes = r.passes.length; incomplete = r.incomplete.length; inapplicable = r.inapplicable.length; }
    // axe files an aria-label on a generic element that has text inside it under "incomplete" (needs review), not under
    // violations, though a screen reader never announces it. Count that rule as a violation (issue 556).
    for (const v of [...r.violations, ...r.incomplete.filter((i) => COUNT_IF_INCOMPLETE.includes(i.id))]) {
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
  return { violations, passes: { length: passes }, incomplete: { length: incomplete }, inapplicable: { length: inapplicable } };
}

async function runAxe(browser, base, theme, label, emptyPage) {
  const context = await browser.newContext({ colorScheme: theme });
  try {
    const page = await context.newPage();
    await routeFixtures(page, emptyPage);
    await page.goto(base + '/index.html', { waitUntil: 'domcontentloaded' });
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
  console.log('ok: an empty page is refused (' + String(refused.message).split('\n')[0] + ')');
  process.exit(0);
}

async function main() {
  const server = await serveSite();
  const base = 'http://127.0.0.1:' + server.address().port;
  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] });
  try {
    if (process.argv.includes('--selftest-empty-page')) await selftestEmptyPage(browser, base);

    console.log('Running axe-core WCAG 2.2 AA tests...\n');
    const [dark, light] = await Promise.all([
      runAxe(browser, base, 'dark', 'Dark', false),
      runAxe(browser, base, 'light', 'Light', false)
    ]);

    const found = new Set();
    for (const { theme, results } of [dark, light]) {
      console.log(`=== ${theme} Theme ===`);
      console.log(`Violations: ${results.violations.length}`);
      console.log(`Passes: ${results.passes.length}`);
      console.log(`Incomplete: ${results.incomplete.length}`);
      console.log(`Inapplicable: ${results.inapplicable.length}\n`);
      for (const v of results.violations) for (const n of v.nodes) found.add([theme, v.id, n.target.join(' ')].join('\t'));
    }
    if (process.argv.includes('--print-known')) { console.log([...found].sort().join('\n')); return; }

    const known = new Set(fs.existsSync(KNOWN_FILE)
      ? fs.readFileSync(KNOWN_FILE, 'utf8').split('\n').filter((l) => l.trim() && !l.startsWith('#')) : []);
    const fresh = [...found].filter((k) => !known.has(k)).sort();
    const fixed = [...known].filter((k) => !found.has(k)).sort();
    const show = (k) => '  - ' + k.split('\t').join('  |  ');
    if (fresh.length) console.log('NEW VIOLATIONS (not on the known list):\n' + fresh.map(show).join('\n') + '\n');
    if (fixed.length) console.log('FIXED, REMOVE FROM test-a11y-known.txt:\n' + fixed.map(show).join('\n') + '\n');
    if (fresh.length || fixed.length) {
      console.log('FAIL: the board\'s WCAG 2.2 AA violations differ from the known list');
      process.exitCode = 1;
    } else {
      console.log(`PASS: no new WCAG 2.2 AA violation on the drawn board (${known.size} known, each with a ticket)`);
    }
  } finally {
    await browser.close();
    server.close();
  }
}

main().catch((e) => { console.error(e); process.exit(1); });
