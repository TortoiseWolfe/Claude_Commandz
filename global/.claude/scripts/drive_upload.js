#!/usr/bin/env node
// drive_upload.js: put files on the signed-in Google Drive through the fleet browser, into a chosen folder.
//
//   node drive_upload.js [--folder <Drive folder URL or id>] [--port N] [--batch-mb N] [--timeout-s N] <file>...
//
// When the fleet browser is already running (`agent_browser.sh busy` says it holds the profile) this attaches to it over its debugging
// port, opens its OWN new tab, uploads, and closes only that tab. It never waits for the profile and never starts a second browser on it.
// When nothing holds the profile it drives the profile headless itself and closes what it opened. It never signs in (a Google sign-in page
// is exit 3), never touches another tab, never closes the running browser, and never presses anything but "New" and "File upload".
//
// Over a debugging-port connection Playwright refuses to send more than 50 MB in one call, so files go in batches of at most --batch-mb
// (default 40, never above 50); a file that is itself over 50 MB cannot go that way: it is skipped, named, and the exit code is 6.
//
// Exit codes: 0 every file uploaded | 2 bad arguments or a missing file (nothing touched) | 3 not signed in to Google in that browser
//             4 Drive did not load, there is no upload control, the page would not take the files, or an upload did not report complete
//             5 the profile is held but no browser answers on a debugging port (or looking for one failed), the port refuses the connection,
//             or the browser has no window to open a tab in | 6 some file was too large to send over the debugging port (the
//             others were uploaded) | 7 no browser of its own could be used: Playwright or its Chromium is missing, the profile was taken a
//             moment before launch, or the browser it started would not open a tab | 8 anything else that went wrong (one plain line,
//             never a stack trace). A bad --port or DRIVE_UPLOAD_PORT (not a whole number from 1 to 65535) is exit 2.
'use strict';
const fs = require('fs');
const os = require('os');
const path = require('path');
const http = require('http');
const { spawnSync } = require('child_process');

const MB = 1024 * 1024;
const CDP_LIMIT = 50 * MB; // Playwright's own limit for a browser it does not share a disk with
const DEFAULT_BATCH_MB = 40;
const DRIVE_HOME = 'https://drive.google.com/drive/my-drive';
const PROFILE = path.join(os.homedir(), '.config/afa/browser');

// `env` is the process environment: DRIVE_UPLOAD_PORT stands in for --port, and is checked the same way.
function parseArgs(argv, env = {}) {
  const o = { files: [], folder: '', port: '', batchMb: DEFAULT_BATCH_MB, timeoutS: 300, error: '' };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const val = () => { i += 1; return argv[i]; };
    if (a === '--folder') o.folder = val() || '';
    else if (a === '--port') o.port = val() || '';
    else if (a === '--batch-mb') o.batchMb = Number(val());
    else if (a === '--timeout-s') o.timeoutS = Number(val());
    else if (a.startsWith('--')) o.error = 'unknown option ' + a;
    else o.files.push(a);
  }
  if (!o.port && env.DRIVE_UPLOAD_PORT) o.port = env.DRIVE_UPLOAD_PORT;
  if (!o.error && o.port && !(/^\d{1,5}$/.test(o.port) && Number(o.port) >= 1 && Number(o.port) <= 65535)) {
    o.error = 'the port (--port or DRIVE_UPLOAD_PORT) must be a whole number from 1 to 65535';
  }
  if (!o.error && !(o.batchMb > 0)) o.error = '--batch-mb must be a positive number';
  if (!o.error && !(o.timeoutS > 0)) o.error = '--timeout-s must be a positive number';
  if (!o.error && !o.files.length) o.error = 'no file given';
  return o;
}

// A folder is a bare Drive id or a drive.google.com folder link; anything else is refused so a typo never opens another site.
function folderUrl(v) {
  if (!v) return DRIVE_HOME;
  if (/^[\w-]{10,}$/.test(v)) return 'https://drive.google.com/drive/folders/' + v;
  const m = /^https:\/\/drive\.google\.com\/drive\/(?:u\/\d+\/)?folders\/([\w-]{10,})(?:[?#].*)?$/.exec(v);
  return m ? 'https://drive.google.com/drive/folders/' + m[1] : '';
}

// Group files in order into batches of at most `limit` bytes; a file bigger than the limit goes in a batch of its own.
function batchBySize(items, limit) {
  const batches = [];
  let cur = [], size = 0;
  for (const it of items) {
    if (cur.length && size + it.size > limit) { batches.push(cur); cur = []; size = 0; }
    cur.push(it); size += it.size;
    if (it.size > limit) { batches.push(cur); cur = []; size = 0; }
  }
  if (cur.length) batches.push(cur);
  return batches;
}

// Drive's panel says "Upload complete" for one file and "N uploads complete" for N in this tab, counted from the tab's first upload.
function completeText(total) {
  return total === 1 ? /(^|\b)(1 uploads?|upload) complete/i : new RegExp('(^|\\b)' + total + ' uploads complete', 'i');
}

// An error's first line only: Playwright's messages carry long call logs that are not for a person reading one failed upload.
function oneLine(e) { return String((e && e.message) || e).split('\n')[0]; }

async function run(opts, deps) {
  const log = deps.log;
  const items = [];
  for (const f of opts.files) {
    let st = null;
    try { st = deps.stat(f); } catch (e) { /* reported below */ }
    if (!st || !st.isFile()) { log('no such file: ' + f); return 2; }
    items.push({ file: path.resolve(f), size: st.size });
  }
  const url = folderUrl(opts.folder);
  if (!url) { log('--folder must be a Drive folder id or a https://drive.google.com/drive/folders/ link'); return 2; }

  const held = deps.busy();
  let chromium;
  try { chromium = deps.loadChromium().chromium; } catch (e) { log('Playwright not found: ' + oneLine(e)); return 7; }
  let ctx, launched = false;
  if (held) {
    let port;
    try { port = await deps.findPort(opts.port); } catch (e) { log('could not look for a debugging port: ' + oneLine(e)); return 5; }
    if (!port) { log('the profile is held but no browser answers on a debugging port; nothing was started'); return 5; }
    try {
      const browser = await chromium.connectOverCDP('http://127.0.0.1:' + port);
      ctx = browser.contexts()[0];
    } catch (e) { log('the browser on port ' + port + ' refused the connection: ' + oneLine(e)); return 5; }
    if (!ctx) { log('the browser on port ' + port + ' has no window to open a tab in'); return 5; }
  } else {
    try {
      ctx = await chromium.launchPersistentContext(deps.profile, { headless: true });
    } catch (e) { log('could not start a browser on the profile: ' + oneLine(e)); return 7; }
    launched = true;
  }

  const limit = held ? Math.min(opts.batchMb * MB, CDP_LIMIT) : opts.batchMb * MB;
  const tooBig = held ? items.filter((it) => it.size > CDP_LIMIT) : [];
  for (const it of tooBig) log('too large to send over a debugging port (over 50 MB), skipped: ' + path.basename(it.file));
  const sendable = items.filter((it) => !tooBig.includes(it));

  let page; // our own tab: the only one this script ever closes
  try { page = await ctx.newPage(); } catch (e) {
    log('could not open a tab: ' + oneLine(e));
    if (launched) await ctx.close().catch(() => {});
    return held ? 5 : 7;
  }
  let code = 0;
  try {
    try { await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45000 }); }
    catch (e) { code = 4; throw new Error('Drive did not load: ' + oneLine(e)); }
    if (/accounts\.google\.com/.test(page.url())) { code = 3; throw new Error('not signed in to Google in this browser'); }
    let total = 0;
    for (const batch of batchBySize(sendable, limit)) {
      let chooser;
      try {
        await page.getByRole('button', { name: /^new$/i }).first().click();
        [chooser] = await Promise.all([
          page.waitForEvent('filechooser', { timeout: 15000 }),
          page.getByRole('menuitem', { name: /^file upload$/i }).first().click(),
        ]);
      } catch (e) { code = 4; throw new Error('no upload control on the page: ' + oneLine(e)); }
      try { await chooser.setFiles(batch.map((b) => b.file)); }
      catch (e) { code = 4; throw new Error('the page would not take the files: ' + oneLine(e)); }
      total += batch.length;
      try { await page.getByText(completeText(total)).first().waitFor({ timeout: opts.timeoutS * 1000 }); }
      catch (e) { code = 4; throw new Error('the upload did not report complete in ' + opts.timeoutS + ' seconds'); }
      log('uploaded ' + batch.map((b) => path.basename(b.file)).join(', '));
    }
  } catch (e) {
    if (!code) code = 8; // an error nobody expected: not one of the named upload failures above
    log(oneLine(e));
  } finally {
    await page.close({ runBeforeUnload: false }).catch(() => {});
    if (launched) await ctx.close().catch(() => {});
  }
  return code || (tooBig.length ? 6 : 0);
}

// The real parts the tests replace with fakes.
function realDeps() {
  const here = __dirname;
  const portOk = (port) => new Promise((res) => {
    const r = http.get({ host: '127.0.0.1', port, path: '/json/version', timeout: 2000 }, (m) => { m.resume(); res(m.statusCode === 200); });
    r.on('error', () => res(false)); r.on('timeout', () => { r.destroy(); res(false); });
  });
  const pwPath = [path.join(os.homedir(), '.cache/demo-video/node_modules/playwright'), path.join(os.homedir(), 'repos/consemble/node_modules/playwright')]
    .find((p) => fs.existsSync(p)) || 'playwright';
  return {
    log: (m) => console.error('drive_upload: ' + m),
    stat: (f) => fs.statSync(f),
    profile: PROFILE,
    busy: () => spawnSync('bash', [path.join(here, 'agent_browser.sh'), 'busy']).status === 0,
    loadChromium: () => require(pwPath),
    async findPort(wanted) {
      const c = [wanted]; // already checked by parseArgs, which also folds in DRIVE_UPLOAD_PORT
      try {
        const pid = fs.readlinkSync(path.join(PROFILE, 'SingletonLock')).split('-').pop();
        for (const a of fs.readFileSync('/proc/' + pid + '/cmdline', 'utf8').split('\0')) if (a.startsWith('--remote-debugging-port=')) c.push(a.split('=')[1]);
      } catch (e) { /* no lock: fall through to the usual port */ }
      c.push('9333');
      for (const p of c) if (p && await portOk(p)) return p;
      return null;
    },
  };
}

async function main(argv) {
  const opts = parseArgs(argv, process.env);
  if (opts.error) {
    console.error('drive_upload: ' + opts.error + '\nusage: node drive_upload.js [--folder <Drive folder URL or id>] [--port N] [--batch-mb N] [--timeout-s N] <file>...');
    return 2;
  }
  return run(opts, realDeps());
}

module.exports = { parseArgs, folderUrl, batchBySize, completeText, run, CDP_LIMIT };

if (require.main === module) {
  main(process.argv.slice(2)).then(
    (code) => process.exit(code), // exit detaches from a running browser; it keeps running
    (e) => { console.error('drive_upload: unexpected error: ' + oneLine(e)); process.exit(8); },
  );
}
