// Tests for drive_upload.js: argument and folder handling, batching by size, and the whole flow against a FAKE browser (no Chromium, no
// network, no Google, no sign-in, no real file of anyone's). The fake records every call so each test can say what was and was not touched.
// Run: node --test ~/.claude/scripts/tests/test_drive_upload.js
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('path');
const { spawnSync } = require('child_process');
const du = require('../drive_upload.js');

const MB = 1024 * 1024;
const SCRIPT = path.join(__dirname, '..', 'drive_upload.js');

// A fake Playwright plus the fake deps. `files` maps a name to its size in bytes.
function world({ held = true, port = '9333', signedIn = true, newButton = true, completes = true, files = { 'a.m4a': 1 * MB },
  loadFails = false, connectFails = false, launchFails = false, newPageFails = false,
  gotoFails = false, setFilesFails = false, findPortFails = false, urlFails = false } = {}) {
  const calls = [];
  const logs = [];
  const page = {
    _url: '',
    goto: async (u) => {
      calls.push(['goto', u]);
      if (gotoFails) throw new Error('net::ERR_INTERNET_DISCONNECTED at https://drive.google.com\nCall log:\n  - navigating');
      page._url = signedIn ? u : 'https://accounts.google.com/v3/signin';
    },
    url: () => { if (urlFails) throw new Error('Page crashed\nCall log:\n  - reading the address'); return page._url; },
    getByRole: (role, o) => ({
      first: () => ({
        click: async () => {
          calls.push(['click', role, String(o.name)]);
          if (role === 'button' && !newButton) throw new Error('no such button\nCall log:\n  - waiting for the New button');
        },
      }),
    }),
    waitForEvent: async (ev) => { calls.push(['waitForEvent', ev]); return { setFiles: async (f) => { calls.push(['setFiles', f]); if (setFilesFails) throw new Error('ENOENT: no such file\nCall log:\n  - setting files'); } }; },
    getByText: (re) => ({ first: () => ({ waitFor: async () => { calls.push(['waitFor', re]); if (!completes) throw new Error('timed out'); } }) }),
    close: async () => { calls.push(['page.close']); },
  };
  const ctx = {
    newPage: async () => { calls.push(['newPage']); if (newPageFails) throw new Error('Target closed\n  - call log line that must not be printed'); return page; },
    close: async () => { calls.push(['ctx.close']); },
  };
  const browser = { contexts: () => [ctx], close: async () => { calls.push(['browser.close']); } };
  const chromium = {
    connectOverCDP: async (u) => { calls.push(['connectOverCDP', u]); if (connectFails) throw new Error('connect ECONNREFUSED 127.0.0.1\n  - call log'); return browser; },
    launchPersistentContext: async (p, o) => {
      calls.push(['launchPersistentContext', p, o.headless]);
      if (launchFails) throw new Error("Executable doesn't exist\n  - call log");
      return ctx;
    },
  };
  const deps = {
    log: (m) => logs.push(m),
    stat: (f) => {
      const size = files[path.basename(f)];
      if (size === undefined) throw new Error('ENOENT');
      return { size, isFile: () => true };
    },
    profile: '/fake/profile',
    busy: () => held,
    loadChromium: () => { if (loadFails) throw new Error("Cannot find module 'playwright'\nRequire stack:\n- /x/drive_upload.js"); return { chromium }; },
    findPort: async () => { if (findPortFails) throw new Error('listen EACCES\n  - call log'); return port || null; },
  };
  const opts = (extra = {}) => Object.assign({ files: Object.keys(files).map((n) => '/fake/' + n), folder: '', port: '', batchMb: 40, timeoutS: 5 }, extra);
  const names = (kind) => calls.filter((c) => c[0] === kind);
  return { calls, logs, deps, opts, names };
}

test('parseArgs reads the folder, the port and the files, and refuses nonsense', () => {
  const o = du.parseArgs(['--folder', 'abcdefghij1234', '--port', '9444', 'x.m4a', 'y.m4a']);
  assert.deepStrictEqual(o.files, ['x.m4a', 'y.m4a']);
  assert.strictEqual(o.folder, 'abcdefghij1234');
  assert.strictEqual(o.port, '9444');
  assert.strictEqual(o.error, '');
  assert.match(du.parseArgs([]).error, /no file/);
  assert.match(du.parseArgs(['--nope', 'x']).error, /unknown option/);
  assert.match(du.parseArgs(['--batch-mb', '0', 'x']).error, /batch-mb/);
});

test('folderUrl takes an id or a Drive folder link and nothing else', () => {
  assert.strictEqual(du.folderUrl(''), 'https://drive.google.com/drive/my-drive');
  assert.strictEqual(du.folderUrl('1AbCdEfGhIjKlMn'), 'https://drive.google.com/drive/folders/1AbCdEfGhIjKlMn');
  assert.strictEqual(du.folderUrl('https://drive.google.com/drive/folders/1AbCdEfGhIjKlMn?usp=sharing'), 'https://drive.google.com/drive/folders/1AbCdEfGhIjKlMn');
  assert.strictEqual(du.folderUrl('https://drive.google.com/drive/u/1/folders/1AbCdEfGhIjKlMn'), 'https://drive.google.com/drive/folders/1AbCdEfGhIjKlMn');
  assert.strictEqual(du.folderUrl('https://evil.example/drive/folders/1AbCdEfGhIjKlMn'), '');
  assert.strictEqual(du.folderUrl('https://drive.google.com.evil.example/drive/folders/1AbCdEfGhIjKlMn'), '');
  assert.strictEqual(du.folderUrl('short'), '');
});

test('batchBySize keeps the order, fills a batch up to the limit, and puts an oversize file alone', () => {
  const it = (n, mb) => ({ file: n, size: mb * MB });
  const b = du.batchBySize([it('a', 20), it('b', 15), it('c', 10), it('big', 60), it('d', 5)], 40 * MB);
  assert.deepStrictEqual(b.map((x) => x.map((y) => y.file)), [['a', 'b'], ['c'], ['big'], ['d']]);
  assert.deepStrictEqual(du.batchBySize([], 40 * MB), []);
});

test('the completion text counts the uploads in the tab and never matches a larger count', () => {
  assert.match('Upload complete', du.completeText(1));
  assert.match('1 upload complete', du.completeText(1));
  assert.match('3 uploads complete', du.completeText(3));
  assert.doesNotMatch('2 uploads complete', du.completeText(3));
  assert.doesNotMatch('12 uploads complete', du.completeText(2));
});

test('a running browser: attaches over its port, opens one tab, uploads, closes only that tab', async () => {
  const w = world({ held: true });
  const code = await du.run(w.opts(), w.deps);
  assert.strictEqual(code, 0);
  assert.deepStrictEqual(w.names('connectOverCDP'), [['connectOverCDP', 'http://127.0.0.1:9333']]);
  assert.strictEqual(w.names('launchPersistentContext').length, 0, 'a second browser was started on the held profile');
  assert.strictEqual(w.names('newPage').length, 1);
  assert.deepStrictEqual(w.names('setFiles'), [['setFiles', ['/fake/a.m4a']]]);
  assert.strictEqual(w.names('page.close').length, 1);
  assert.strictEqual(w.names('browser.close').length, 0, 'the running browser was closed');
  assert.strictEqual(w.names('ctx.close').length, 0, 'the running browser window was closed');
  assert.deepStrictEqual(w.names('goto')[0], ['goto', 'https://drive.google.com/drive/my-drive']);
});

test('a destination folder is opened before the upload, so files land there', async () => {
  const w = world();
  const code = await du.run(w.opts({ folder: 'https://drive.google.com/drive/folders/1AbCdEfGhIjKlMn' }), w.deps);
  assert.strictEqual(code, 0);
  assert.deepStrictEqual(w.names('goto')[0], ['goto', 'https://drive.google.com/drive/folders/1AbCdEfGhIjKlMn']);
  const order = w.calls.map((c) => c[0]);
  assert.ok(order.indexOf('goto') < order.indexOf('setFiles'));
});

test('a folder that is not a Drive folder is refused before any browser is touched', async () => {
  const w = world();
  const code = await du.run(w.opts({ folder: 'https://evil.example/x' }), w.deps);
  assert.strictEqual(code, 2);
  assert.strictEqual(w.calls.length, 0);
});

test('the profile is held but no browser answers: exit 5, nothing started, nothing opened', async () => {
  const w = world({ held: true, port: null });
  const code = await du.run(w.opts(), w.deps);
  assert.strictEqual(code, 5);
  assert.strictEqual(w.calls.length, 0);
  assert.match(w.logs.join('\n'), /nothing was started/);
});

test('Playwright is not installed: exit 7 with one plain line, no browser touched', async () => {
  for (const held of [true, false]) {
    const w = world({ held, loadFails: true });
    const code = await du.run(w.opts(), w.deps);
    assert.strictEqual(code, 7);
    assert.strictEqual(w.calls.length, 0);
    assert.match(w.logs.join('\n'), /Playwright not found/);
  }
});

test('a debugging port that answers but refuses the connection is exit 5, one line, nothing opened', async () => {
  const w = world({ held: true, connectFails: true });
  const code = await du.run(w.opts(), w.deps);
  assert.strictEqual(code, 5);
  assert.strictEqual(w.names('newPage').length, 0);
  assert.strictEqual(w.logs.length, 1);
  assert.match(w.logs[0], /refused the connection: connect ECONNREFUSED/);
  assert.doesNotMatch(w.logs[0], /call log/);
});

test('the profile is taken or Chromium is missing at launch: exit 7, one line, nothing opened', async () => {
  const w = world({ held: false, launchFails: true });
  const code = await du.run(w.opts(), w.deps);
  assert.strictEqual(code, 7);
  assert.strictEqual(w.names('newPage').length, 0);
  assert.strictEqual(w.logs.length, 1);
  assert.match(w.logs[0], /could not start a browser on the profile: Executable doesn't exist/);
  assert.doesNotMatch(w.logs[0], /call log/);
});

test('a tab that cannot be opened: exit 5 on a running browser (left running), exit 7 on one we launched (closed)', async () => {
  const held = world({ held: true, newPageFails: true });
  assert.strictEqual(await du.run(held.opts(), held.deps), 5);
  assert.strictEqual(held.names('ctx.close').length, 0);
  assert.strictEqual(held.names('browser.close').length, 0);
  assert.match(held.logs.join('\n'), /could not open a tab: Target closed/);
  assert.doesNotMatch(held.logs.join('\n'), /call log/);
  const own = world({ held: false, newPageFails: true });
  assert.strictEqual(await du.run(own.opts(), own.deps), 7);
  assert.strictEqual(own.names('ctx.close').length, 1);
});

test('nothing holds the profile: the profile is driven headless and the window it opened is closed', async () => {
  const w = world({ held: false });
  const code = await du.run(w.opts(), w.deps);
  assert.strictEqual(code, 0);
  assert.deepStrictEqual(w.names('launchPersistentContext'), [['launchPersistentContext', '/fake/profile', true]]);
  assert.strictEqual(w.names('connectOverCDP').length, 0);
  assert.strictEqual(w.names('ctx.close').length, 1);
  assert.strictEqual(w.names('page.close').length, 1);
});

test('a Google sign-in page is exit 3: nothing is typed or uploaded and the tab is closed', async () => {
  const w = world({ signedIn: false });
  const code = await du.run(w.opts(), w.deps);
  assert.strictEqual(code, 3);
  assert.strictEqual(w.names('setFiles').length, 0);
  assert.strictEqual(w.names('click').length, 0);
  assert.strictEqual(w.names('page.close').length, 1);
});

test('files go in batches under the limit, each waits for its own running count, and an oversize file is skipped with exit 6', async () => {
  const w = world({ files: { 'a.m4a': 30 * MB, 'b.m4a': 30 * MB, 'c.m4a': 5 * MB, 'huge.wav': 60 * MB } });
  const code = await du.run(w.opts(), w.deps);
  assert.strictEqual(code, 6);
  assert.deepStrictEqual(w.names('setFiles').map((c) => c[1].map((f) => path.basename(f))), [['a.m4a'], ['b.m4a', 'c.m4a']]);
  assert.deepStrictEqual(w.names('waitFor').map((c) => String(c[1])), [String(du.completeText(1)), String(du.completeText(3))]);
  assert.match(w.logs.join('\n'), /too large .* huge\.wav/);
  assert.strictEqual(w.names('page.close').length, 1);
});

test('a batch is never sent above Playwright\'s 50 MB limit, even when asked for more', async () => {
  const w = world({ files: { 'a.m4a': 30 * MB, 'b.m4a': 30 * MB } });
  const code = await du.run(w.opts({ batchMb: 500 }), w.deps);
  assert.strictEqual(code, 0);
  assert.strictEqual(w.names('setFiles').length, 2);
});

test('an upload that never reports complete is exit 4, and the tab is still closed', async () => {
  const w = world({ completes: false });
  const code = await du.run(w.opts(), w.deps);
  assert.strictEqual(code, 4);
  assert.match(w.logs.join('\n'), /did not report complete/);
  assert.strictEqual(w.names('page.close').length, 1);
});

test('a page with no New button is exit 4 and uploads nothing', async () => {
  const w = world({ newButton: false });
  const code = await du.run(w.opts(), w.deps);
  assert.strictEqual(code, 4);
  assert.strictEqual(w.names('setFiles').length, 0);
  assert.strictEqual(w.names('page.close').length, 1);
});

test('a missing file is exit 2 before any browser is touched', async () => {
  const w = world();
  const code = await du.run(w.opts({ files: ['/fake/a.m4a', '/fake/gone.m4a'] }), w.deps);
  assert.strictEqual(code, 2);
  assert.strictEqual(w.calls.length, 0);
  assert.match(w.logs.join('\n'), /no such file: \/fake\/gone\.m4a/);
});

// The sweep: every way the fake browser or page can fail, the exit code the header gives it, and no log line that carries Playwright's call log.
const FAILURES = [
  // [name, world options, exit code, text the one log line must hold, does the script own a tab to close]
  ['Playwright missing', { loadFails: true }, 7, /Playwright not found: Cannot find module/, false],
  ['port lookup throws', { findPortFails: true }, 5, /could not look for a debugging port: listen EACCES/, false],
  ['no port answers', { port: null }, 5, /no browser answers on a debugging port/, false],
  ['connection refused', { connectFails: true }, 5, /refused the connection: connect ECONNREFUSED/, false],
  ['browser launch fails', { held: false, launchFails: true }, 7, /could not start a browser on the profile: Executable/, false],
  ['tab will not open (running browser)', { newPageFails: true }, 5, /could not open a tab: Target closed/, false],
  ['tab will not open (own browser)', { held: false, newPageFails: true }, 7, /could not open a tab: Target closed/, false],
  ['Drive does not load', { gotoFails: true }, 4, /Drive did not load: net::ERR_INTERNET_DISCONNECTED/, true],
  ['not signed in', { signedIn: false }, 3, /not signed in to Google/, true],
  ['no New button', { newButton: false }, 4, /no upload control on the page: no such button/, true],
  ['the page will not take the files', { setFilesFails: true }, 4, /the page would not take the files: ENOENT/, true],
  ['the upload never reports complete', { completes: false }, 4, /did not report complete/, true],
  ['an unexpected error in the page', { urlFails: true }, 8, /Page crashed/, true],
];
for (const [name, options, want, text, ownsTab] of FAILURES) {
  test('sweep: ' + name + ' is exit ' + want + ' with one plain line and no call log', async () => {
    const w = world(options);
    const code = await du.run(w.opts(), w.deps);
    assert.strictEqual(code, want);
    assert.strictEqual(w.logs.length, 1, w.logs.join(' | '));
    assert.match(w.logs[0], text);
    for (const line of w.logs) assert.doesNotMatch(line, /call log|require stack|\n/i);
    assert.strictEqual(w.names('page.close').length, ownsTab ? 1 : 0);
    if (options.held === false) assert.strictEqual(w.names('ctx.close').length, w.names('launchPersistentContext').length && !options.launchFails ? 1 : 0);
    assert.strictEqual(w.names('browser.close').length, 0);
  });
}

test('a port that is not a whole number from 1 to 65535 is refused by parseArgs, from --port or DRIVE_UPLOAD_PORT', () => {
  for (const bad of ['abc', '0', '99999', '65536', '-1', '12.5', '9333x', '1e3', ' 9333']) {
    assert.match(du.parseArgs(['--port', bad, 'x.m4a']).error, /port .* must be a whole number from 1 to 65535/, bad);
    assert.match(du.parseArgs(['x.m4a'], { DRIVE_UPLOAD_PORT: bad }).error, /port .* must be a whole number/, 'env ' + bad);
  }
  for (const good of ['1', '9333', '65535']) assert.strictEqual(du.parseArgs(['--port', good, 'x.m4a']).error, '', good);
  assert.strictEqual(du.parseArgs(['x.m4a'], { DRIVE_UPLOAD_PORT: '9444' }).port, '9444');
  assert.strictEqual(du.parseArgs(['--port', '9555', 'x.m4a'], { DRIVE_UPLOAD_PORT: '9444' }).port, '9555');
});

test('the command line: a bad --port or DRIVE_UPLOAD_PORT is exit 2 with one line, never exit 8', () => {
  const flag = spawnSync('node', [SCRIPT, '--port', 'abc', '/nonexistent/x.m4a'], { encoding: 'utf8' });
  assert.strictEqual(flag.status, 2);
  assert.match(flag.stderr, /must be a whole number from 1 to 65535/);
  assert.doesNotMatch(flag.stderr, /unexpected error/);
  const env = spawnSync('node', [SCRIPT, '/nonexistent/x.m4a'], { encoding: 'utf8', env: Object.assign({}, process.env, { DRIVE_UPLOAD_PORT: '99999' }) });
  assert.strictEqual(env.status, 2);
  assert.match(env.stderr, /must be a whole number from 1 to 65535/);
});

test('the command line: no file and a missing file both exit 2 without starting any browser', () => {
  const none = spawnSync('node', [SCRIPT], { encoding: 'utf8' });
  assert.strictEqual(none.status, 2);
  assert.match(none.stderr, /usage: node drive_upload\.js/);
  const gone = spawnSync('node', [SCRIPT, '/nonexistent/never-here.m4a'], { encoding: 'utf8' });
  assert.strictEqual(gone.status, 2);
  assert.match(gone.stderr, /no such file/);
});
