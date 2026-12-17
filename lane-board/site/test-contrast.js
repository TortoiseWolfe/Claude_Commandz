"use strict";
// Contrast unit test for CSS color tokens - validates WCAG thresholds
// Usage: node test-contrast.js

const fs = require('fs');
const path = require('path');

// Read CSS and extract color tokens
const CSS = fs.readFileSync(path.join(__dirname, 'board.css'), 'utf8');

function hexToRgb(hex) {
  if (/^#?([a-f\d])([a-f\d])([a-f\d])$/i.test(hex)) {
    hex = '#' + hex[1] + hex[1] + hex[2] + hex[2] + hex[3] + hex[3];
  }
  const result = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex);
  return result ? { r: parseInt(result[1], 16), g: parseInt(result[2], 16), b: parseInt(result[3], 16) } : null;
}

function getLuminance(rgb) {
  const srgb = [rgb.r, rgb.g, rgb.b].map(c => { c = c / 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); });
  return 0.2126 * srgb[0] + 0.7152 * srgb[1] + 0.0722 * srgb[2];
}

function getContrastRatio(color1, color2) {
  const rgb1 = hexToRgb(color1); const rgb2 = hexToRgb(color2);
  if (!rgb1 || !rgb2) return null;
  const l1 = getLuminance(rgb1), l2 = getLuminance(rgb2);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

// Extract color tokens from CSS :root
const rootMatch = CSS.match(/:root\s*{([^}]+)}/);
const tokens = {};
if (rootMatch) {
  const declarations = rootMatch[1].split(';');
  for (const decl of declarations) {
    const match = decl.trim().match(/--([^:]+):\s*([^;]+)/);
    if (match) tokens[match[1]] = match[2].trim();
  }
}

// Define contrast test cases: [fgToken, bgToken, threshold, description]
const tests = [
  // State badges (dark text on state colors)
  ['badge-txt-light', 'blocked', 4.5, 'Badge blocked'],
  ['badge-txt-light', 'ready', 4.5, 'Badge ready'],
  ['badge-txt-light', 'working', 4.5, 'Badge working'],
  ['badge-txt-light', 'done', 4.5, 'Badge done'],
  ['badge-txt-light', 'parked', 4.5, 'Badge parked'],
  ['badge-txt-dark', 'idle', 4.5, 'Badge idle'],
  ['badge-txt-dark', 'past', 4.5, 'Badge past'],
  
  // Count badges (lighter variants on panel)
  ['blocked-ct', 'panel', 4.5, 'Count blocked'],
  ['ready-ct', 'panel', 4.5, 'Count ready'],
  ['working-ct', 'panel', 4.5, 'Count working'],
  ['done-ct', 'panel', 4.5, 'Count done'],
  ['parked-ct', 'panel', 4.5, 'Count parked'],
  ['idle-ct', 'panel', 4.5, 'Count idle'],
  ['past-ct', 'panel', 4.5, 'Count past'],
  
  // Main text
  ['text', 'bg', 4.5, 'Text on bg'],
  ['text', 'panel', 4.5, 'Text on panel'],
  ['muted', 'bg', 4.5, 'Muted on bg'],
  ['muted', 'panel', 4.5, 'Muted on panel'],
  
  // Links (hardcoded colors from CSS)
  ['#9cc7ff', 'bg', 4.5, 'Link on bg'],
  ['#9cc7ff', 'panel', 4.5, 'Link on panel'],
  
  // Focus rings (white on backgrounds)
  ['#ffffff', 'bg', 3, 'Focus ring on bg'],
  ['#ffffff', 'panel', 3, 'Focus ring on panel'],
];

// Also test gauge colors (hardcoded in CSS, not tokens)
const gaugeTests = [
  ['#e8d8c0', '#4a4337', 4.5, 'Gauge readout dark'],
  ['#b8a88a', '#4a4337', 3, 'Gauge needle dark (UI)'],
  ['#b8a88a', '#4a4337', 3, 'Gauge track dark (UI)'],
  ['#ff6b6b', '#4a4337', 3, 'Dial red zone dark (UI)'],
  ['#24140a', '#fffaea', 4.5, 'Gauge readout lit'],
  ['#5c160f', '#fffaea', 3, 'Gauge needle lit (UI)'],
  ['#a08040', '#fffaea', 3, 'Gauge track lit (UI)'],
  ['#60a050', '#fffaea', 3, 'Gauge track room lit (UI)'],
  ['#dc2626', '#fffaea', 3, 'Dial red zone lit (UI)'],
];

let passed = 0, failed = 0;

console.log('=== CSS Token Contrast Tests ===\n');
for (const [fgToken, bgToken, threshold, desc] of tests) {
  let fg = fgToken.startsWith('#') ? fgToken : tokens[fgToken];
  let bg = bgToken.startsWith('#') ? bgToken : tokens[bgToken];
  if (!fg || !bg) {
    console.log(`? ${desc}: MISSING TOKEN (fg=${fgToken}, bg=${bgToken})`);
    failed++;
    continue;
  }
  const ratio = getContrastRatio(fg, bg);
  const pass = ratio !== null && ratio >= threshold;
  console.log(`${pass ? '✓' : '✗'} ${desc}: ${ratio?.toFixed(2) || 'N/A'}:1 (need ${threshold}:1) FG:${fg} BG:${bg}`);
  if (pass) passed++; else failed++;
}

console.log('\n=== Gauge Color Contrast Tests ===\n');
for (const [fg, bg, threshold, desc] of gaugeTests) {
  const ratio = getContrastRatio(fg, bg);
  const pass = ratio !== null && ratio >= threshold;
  console.log(`${pass ? '✓' : '✗'} ${desc}: ${ratio?.toFixed(2) || 'N/A'}:1 (need ${threshold}:1) FG:${fg} BG:${bg}`);
  if (pass) passed++; else failed++;
}

console.log(`\n=== SUMMARY ===`);
console.log(`Passed: ${passed}, Failed: ${failed}`);

if (failed > 0) {
  console.log('\n❌ FAIL: Contrast threshold violations found');
  process.exit(1);
} else {
  console.log('\n✅ PASS: All color tokens meet WCAG thresholds');
  process.exit(0);
}
