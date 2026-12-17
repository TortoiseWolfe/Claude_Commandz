"use strict";
// axe-core accessibility test for lane board - runs in CI
// Usage: node test-a11y.js
// Exits with code 1 if any WCAG 2.2 AA violation found

const { chromium } = require('playwright');
const { AxeBuilder } = require('@axe-core/playwright');
const fs = require('fs');
const path = require('path');

const FIXTURE_DIR = path.join(__dirname, 'test-fixtures');
const BASE_URL = `file://${__dirname}/index.html`;
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];

async function runAxe(browser, theme, label) {
  const context = await browser.newContext({ colorScheme: theme });
  const page = await context.newPage();
  
  // Load page with fixture data injected
  await page.goto(BASE_URL, { waitUntil: 'domcontentloaded' });
  
  // Inject fixture data
  const model = JSON.parse(fs.readFileSync(path.join(FIXTURE_DIR, 'model.json'), 'utf8'));
  const next = JSON.parse(fs.readFileSync(path.join(FIXTURE_DIR, 'next.json'), 'utf8'));
  const about = JSON.parse(fs.readFileSync(path.join(FIXTURE_DIR, 'about.json'), 'utf8'));
  const search = JSON.parse(fs.readFileSync(path.join(FIXTURE_DIR, 'search.json'), 'utf8'));
  
  await page.evaluate(([model, next, about, search]) => {
    window.fixtureData = { model, next, about, search };
    // Override fetch to return fixture data
    const originalFetch = window.fetch;
    window.fetch = async (url) => {
      const key = new URL(url, location.href).pathname;
      if (key === '/data/model.json') return new Response(JSON.stringify(model), { status: 200 });
      if (key === '/data/next.json') return new Response(JSON.stringify(next), { status: 200 });
      if (key === '/data/about.json') return new Response(JSON.stringify(about), { status: 200 });
      if (key === '/data/search.json') return new Response(JSON.stringify(search), { status: 200 });
      return originalFetch(url);
    };
    // Trigger reload
    if (window.location.reload) window.location.reload();
  }, [model, next, about, search]);
  
  await page.waitForTimeout(2000); // wait for data to render
  
  const results = await new AxeBuilder({ page }).withTags(TAGS).analyze();
  await context.close();
  
  return { theme: label, results };
}

async function main() {
  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] });
  
  console.log('Running axe-core WCAG 2.2 AA tests...\n');
  
  const [dark, light] = await Promise.all([
    runAxe(browser, 'dark', 'Dark'),
    runAxe(browser, 'light', 'Light')
  ]);
  
  await browser.close();
  
  let hasViolations = false;
  
  for (const { theme, results } of [dark, light]) {
    console.log(`=== ${theme} Theme ===`);
    console.log(`Violations: ${results.violations.length}`);
    console.log(`Passes: ${results.passes.length}`);
    console.log(`Incomplete: ${results.incomplete.length}`);
    console.log(`Inapplicable: ${results.inapplicable.length}`);
    
    if (results.violations.length > 0) {
      hasViolations = true;
      console.log('\nVIOLATIONS:');
      results.violations.forEach(v => {
        console.log(`  - ${v.id} (${v.impact}): ${v.description}`);
        v.nodes.forEach(n => {
          console.log(`    Target: ${n.target.join(' ')}`);
        });
      });
    }
    console.log('');
  }
  
  if (hasViolations) {
    console.log('❌ FAIL: WCAG 2.2 AA violations found');
    process.exit(1);
  } else {
    console.log('✅ PASS: Zero WCAG 2.2 AA violations');
    process.exit(0);
  }
}

main().catch(e => { console.error(e); process.exit(1); });
