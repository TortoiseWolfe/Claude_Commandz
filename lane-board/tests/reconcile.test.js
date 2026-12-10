"use strict";
// Proves the board redraws in place: runs the real site/index.html and site/board.js in jsdom with a fake fetch.
// Run (Docker only, nothing on the host):
//   docker run --rm --cpus 1 --memory 512m -v "$PWD/lane-board:/w:ro" -w /tmp node:22-slim sh -c \
//     'npm init -y >/dev/null && npm i --silent jsdom && NODE_PATH=/tmp/node_modules node /w/tests/reconcile.test.js'
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const {JSDOM} = require("jsdom");

const site = path.join(__dirname, "..", "site");
const html = fs.readFileSync(path.join(site, "index.html"), "utf8").replace(/<script[^>]*src=[^>]*><\/script>/g, "");
const code = fs.readFileSync(path.join(site, "board.js"), "utf8");

const now = Math.floor(Date.now() / 1000);
const lane = (name, group, line, age) => ({name, repo: "demo", model: "sonnet", engine: "claude", group, report_line1: line, report_time: now - age});
let files = {};
function setData(lanes, next) {
  files = {
    "data/model.json": JSON.stringify({machine: "TEST", built_at: now, checked_at: now, lanes, cards: [], gauges: {}}),
    "data/next.json": JSON.stringify({lanes: next || {}}),
    "data/about.json": JSON.stringify({lanes: {}}),
  };
}
const blocked = (n, age) => lane(n, "failed", "BLOCKED | " + n + " needs something", age);

(async () => {
  setData([blocked("alpha", 3600), blocked("beta", 7200), lane("gamma", "working", "WORKING | busy", 60)]);
  const dom = new JSDOM(html, {runScripts: "outside-only", url: "http://localhost:8421/", pretendToBeVisual: true});
  const w = dom.window;
  let fetches = 0;
  w.fetch = async (url) => {
    fetches++;
    const key = String(url).split("?")[0];
    if (!(key in files)) return {ok: false, status: 404, text: async () => ""};
    return {ok: true, status: 200, text: async () => files[key]};
  };
  let timer = null;
  w.setInterval = (fn) => { timer = fn; return 1; };
  w.eval(code);
  await new Promise(r => setTimeout(r, 50));
  const doc = w.document;
  const tileOf = (box, name) => [...doc.querySelectorAll(box + " .tile")].find(t => t.dataset.key === name);

  // open a section and note the nodes
  doc.getElementById("d-blocked").open = true;
  const alpha = tileOf("#b-blocked", "alpha"), beta = tileOf("#b-blocked", "beta"), gamma = tileOf("#b-working", "gamma");
  const group = doc.querySelector("#b-blocked .group");
  assert(alpha && beta && gamma && group, "first draw has the tiles");

  // 1. identical data: nothing is drawn, nothing is replaced
  const mutations = [];
  new w.MutationObserver(m => mutations.push(...m)).observe(doc.getElementById("details"), {childList: true, subtree: true, characterData: true});
  await timer();
  await new Promise(r => setTimeout(r, 20));
  assert.strictEqual(mutations.length, 0, "identical data changed " + mutations.length + " nodes");
  assert(doc.getElementById("d-blocked").open, "section stayed open");

  // 2. one lane changes: only its tile is replaced, the others are the same nodes, the section stays open
  setData([blocked("alpha", 3600), blocked("beta", 7200), lane("gamma", "working", "WORKING | still busy, new line", 60)]);
  await timer();
  assert.strictEqual(tileOf("#b-blocked", "alpha"), alpha, "alpha is the same node");
  assert.strictEqual(tileOf("#b-blocked", "beta"), beta, "beta is the same node");
  assert.strictEqual(doc.querySelector("#b-blocked .group"), group, "the group is the same node");
  assert.notStrictEqual(tileOf("#b-working", "gamma"), gamma, "gamma changed, so it is a new node");
  assert(/new line/.test(tileOf("#b-working", "gamma").textContent), "gamma shows the new line");
  assert(doc.getElementById("d-blocked").open, "section stayed open after the change");

  // 3. a lane is added and one removed: the rest stay
  setData([blocked("alpha", 3600), blocked("delta", 9000), lane("gamma", "working", "WORKING | still busy, new line", 60)]);
  const gamma2 = tileOf("#b-working", "gamma");
  await timer();
  assert.strictEqual(tileOf("#b-blocked", "alpha"), alpha, "alpha still the same node");
  assert.strictEqual(tileOf("#b-blocked", "beta"), undefined, "beta removed");
  assert(tileOf("#b-blocked", "delta"), "delta added");
  assert.strictEqual(tileOf("#b-working", "gamma"), gamma2, "gamma untouched this time");
  const names = [...doc.querySelectorAll("#b-blocked .tile")].map(t => t.dataset.key);
  assert.deepStrictEqual(names, ["delta", "alpha"], "oldest first: " + names);

  // 4. a tooltip still works on a kept tile (its data was carried over)
  alpha.dispatchEvent(new w.MouseEvent("mouseover", {bubbles: true, clientX: 10, clientY: 10}));
  assert(/alpha/.test(doc.getElementById("tip").textContent), "tooltip names alpha");
  // 5. a lane whose report starts CLOSED, and a dead try marked ended, are never in Blocked (even when the index calls them failed)
  setData([blocked("alpha", 3600), lane("shut", "failed", "CLOSED 5:25 PM | Jonathan closed it", 7200), lane("dead", "failed", "FAILED exit 1 | model is not available", 7200)],
    {dead: {next: "unknown", who: "unknown", link: "", cause: "Other", blocker: "Waiting on a person", ended: "relaunched as dead-2, which finished"}});
  await timer();
  const inBlocked = [...doc.querySelectorAll("#b-blocked .tile")].map(t => t.dataset.key);
  assert.deepStrictEqual(inBlocked, ["alpha"], "Blocked holds only alpha: " + inBlocked);
  const chips = [...doc.querySelectorAll("#b-idle .chip-lane")].map(c => c.dataset.key);
  assert(chips.includes("shut") && chips.includes("dead"), "the closed and the ended lane are in Idle: " + chips);
  // 6. a lane that was working finishes between two refreshes: it leaves Working, the count card and the "Working now" gauge follow, no reload
  const loadedAt = w.performance.timeOrigin;
  const countOf = key => Number(doc.querySelector('#counts [data-key="c:' + key + '"] b').textContent);
  const gaugeBig = () => doc.querySelector('#gauges [data-key="Working now"] .big').textContent;
  const working = (n, line) => lane(n, "working", line || "WORKING | busy", 60);
  setData([blocked("alpha", 3600), working("eff-weekly", "WORKING | 5:21 PM started"), working("real-1")]);
  await timer();
  assert.strictEqual(countOf("working"), 2, "two lanes working to start");
  assert(tileOf("#b-working", "eff-weekly"), "eff-weekly is under Working");
  const real1 = tileOf("#b-working", "real-1");
  assert(/^2 of /.test(gaugeBig()), "gauge says 2: " + gaugeBig());
  const done = lane("eff-weekly", "idle", "DONE 5:30 PM | finished", 30);
  done.state = "done";
  setData([blocked("alpha", 3600), done, working("real-1")]);
  await timer();
  assert.strictEqual(tileOf("#b-working", "eff-weekly"), undefined, "eff-weekly left Working");
  assert.strictEqual(countOf("working"), 1, "the Working count dropped to 1");
  assert(/^1 of /.test(gaugeBig()), "the gauge dropped to 1: " + gaugeBig());
  assert.strictEqual(tileOf("#b-working", "real-1"), real1, "the other working lane is the same node");
  assert.strictEqual(w.performance.timeOrigin, loadedAt, "the page was not reloaded");

  // 7. a headless lane with no process (state stopped, group failed) sits in Blocked with its last log date; after BLOCKED_DAYS it is Idle
  const stopped = (n, ageDays) => Object.assign(lane(n, "failed", "FAILED exit 1 | engine died", ageDays * 86400),
    {state: "stopped", engine: "copilot", stopped_since: now - ageDays * 86400});
  setData([blocked("alpha", 3600), stopped("dead-recent", 2), stopped("dead-old", 20), working("real-1")]);
  await timer();
  const dr = tileOf("#b-blocked", "dead-recent");
  assert(dr, "the recently stopped lane is in Blocked");
  assert(/stopped, no process since/.test(dr.textContent), "it says stopped, no process since: " + dr.textContent);
  assert.strictEqual(tileOf("#b-blocked", "dead-old"), undefined, "the old stopped lane is not in Blocked");
  assert(![...doc.querySelectorAll("#b-working .tile")].some(t => /dead/.test(t.dataset.key)), "no stopped lane is under Working");
  assert([...doc.querySelectorAll("#b-past .chip-lane")].some(c => c.dataset.key === "dead-old"), "the old stopped headless run is in Past runs");

  // 8. ended wins over working: a lane the index still calls working but that is marked ended is in Idle, not Working
  setData([blocked("alpha", 3600), working("zombie"), working("real-1")], {zombie: {next: "unknown", who: "unknown", link: "", cause: "Other", blocker: "Waiting on a person", ended: "relaunched as zombie-2"}});
  await timer();
  assert.strictEqual(tileOf("#b-working", "zombie"), undefined, "an ended lane is not under Working");
  assert.strictEqual(countOf("working"), 1, "only real-1 counts as working");
  // 9. a tab that was hidden or asleep reads again the moment it is shown, without waiting for the next minute
  setData([blocked("alpha", 3600), working("woke-up"), working("real-1")]);
  assert.strictEqual(tileOf("#b-working", "woke-up"), undefined, "not drawn yet");
  doc.dispatchEvent(new w.Event("visibilitychange"));
  await new Promise(r => setTimeout(r, 30));
  assert(tileOf("#b-working", "woke-up"), "visibilitychange read the data at once");
  setData([blocked("alpha", 3600), working("focused"), working("real-1")]);
  w.dispatchEvent(new w.Event("focus"));
  await new Promise(r => setTimeout(r, 30));
  assert(tileOf("#b-working", "focused"), "focus read the data at once");

  // 10. a read that never answers is given up (timeout), says so, does not stack a second read, and the next good read recovers
  const realSetTimeout = w.setTimeout.bind(w);
  w.setTimeout = (fn, ms, ...a) => realSetTimeout(fn, ms === 15000 ? 10 : ms, ...a);   // the 15 s timeout becomes 10 ms here
  const goodFetch = w.fetch;
  let hung = 0;
  w.fetch = (url, opts) => new Promise((resolve, reject) => {
    hung++;
    opts.signal.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), {name: "AbortError"})));
  });
  const slow = timer();
  const before = hung;
  await timer();   // dropped: one read is already in flight
  assert.strictEqual(hung, before, "a second refresh did not start while one was in flight");
  await slow;
  assert(/no answer in 15 s/.test(doc.getElementById("updated").textContent), "the page says the read got no answer: " + doc.getElementById("updated").textContent);
  assert(!doc.getElementById("stopped").hidden, "the stopped banner shows when reads fail");
  w.fetch = goodFetch;
  await timer();
  assert(!/no answer|cannot read/.test(doc.getElementById("updated").textContent), "the next good read recovered: " + doc.getElementById("updated").textContent);
  assert(doc.getElementById("stopped").hidden, "the banner went away");

  // 11. a new board.js on the server (a new install) makes the open tab reload itself; an unchanged one does not
  let reloads = 0;
  w.boardReload = () => { reloads++; };
  let stamp = "v1";
  w.fetch = async (url, opts) => {
    if (String(url).startsWith("board.js")) return {ok: true, status: 200, headers: {get: h => (h === "etag" ? stamp : null)}};
    return goodFetch(url, opts);
  };
  await timer();   // first sight of the stamp: remembered, no reload
  await timer();
  assert.strictEqual(reloads, 0, "an unchanged board.js does not reload the tab");
  stamp = "v2";
  await timer();
  assert.strictEqual(reloads, 1, "a changed board.js reloads the tab once");
  // 12. the banner says what is old and which task builds it (never the tower), for old data and for an unreadable server
  w.fetch = goodFetch;
  setData([blocked("alpha", 3600), working("real-1")]);
  files["data/model.json"] = JSON.stringify({machine: "TEST", built_at: now - 3600, checked_at: now - 3600, lanes: [blocked("alpha", 3600)], cards: [], gauges: {}});
  await timer();
  const banner = doc.getElementById("stopped");
  assert(!banner.hidden, "the banner shows for hour-old data");
  assert(/more than 15 minutes old/.test(banner.textContent) && /AFA.LaneBoard/.test(banner.textContent) && /on TEST/.test(banner.textContent), "banner names the age and the task: " + banner.textContent);
  assert(!/tower/i.test(banner.textContent + doc.body.textContent), "nothing blames the tower");
  assert(/updated 1 h ago/.test(doc.getElementById("updated").textContent), "the header says how old: " + doc.getElementById("updated").textContent);
  w.fetch = async () => ({ok: false, status: 404, text: async () => ""});
  files = {};
  await timer();
  assert(!banner.hidden && /could not read the board data/.test(banner.textContent) && /may have moved/.test(banner.textContent), "unreadable banner: " + banner.textContent);
  w.fetch = goodFetch;
  setData([blocked("alpha", 3600), working("real-1")]);
  await timer();
  assert(banner.hidden, "fresh data hides the banner again");
  // 13. Done and Idle hold only lanes with a live window; finished and dead headless runs are one "Past runs" count and a list, not tiles
  const headless = (n, engine, st, line, age) => Object.assign(lane(n, "idle", line, age), {engine, state: st});
  const claudeDone = Object.assign(lane("live-done", "idle", "DONE | finished", 600), {state: "idle"});
  const claudeIdle = Object.assign(lane("live-idle", "idle", "", 600), {state: "idle"});
  setData([blocked("alpha", 3600), working("real-1"), claudeDone, claudeIdle,
    headless("cp-1", "copilot", "done", "DONE | one-shot", 600), headless("oc-1", "opencode", "done", "DONE | one-shot", 600),
    headless("oc-2", "opencode", "exit75", "", 3 * 86400), headless("cx-1", "codex", "done", "", 600),
    headless("old-fail", "agy", "exit3", "FAILED exit 3 | model", 30 * 86400)]);
  await timer();
  const keysIn = box => [...doc.querySelectorAll(box + " .tile, " + box + " .chip-lane")].map(t => t.dataset.key).sort();
  assert.deepStrictEqual(keysIn("#b-done"), ["live-done"], "Done holds only the lane with a live window: " + keysIn("#b-done"));
  assert.deepStrictEqual(keysIn("#b-idle"), ["live-idle"], "Idle holds only the lane with a live window: " + keysIn("#b-idle"));
  assert.deepStrictEqual(keysIn("#b-past"), ["cp-1", "cx-1", "oc-1", "oc-2", "old-fail"], "Past runs lists every finished or dead headless run: " + keysIn("#b-past"));
  assert.strictEqual(countOf("done"), 1, "the Done count is the reusable ones only");
  assert.strictEqual(countOf("idle"), 1, "the Idle count is the reusable ones only");
  assert.strictEqual(countOf("past"), 5, "the past-runs count");
  assert.strictEqual(tileOf("#b-blocked", "alpha") !== undefined, true, "a blocked lane is still a tile in Blocked");
  const pastChip = [...doc.querySelectorAll("#b-past .chip-lane")].find(c => c.dataset.key === "cp-1");
  pastChip.dispatchEvent(new w.MouseEvent("mouseover", {bubbles: true, clientX: 10, clientY: 10}));
  assert(/Past run/.test(doc.getElementById("tip").textContent) && /cannot be picked up again/.test(doc.getElementById("tip").textContent), "past run tooltip: " + doc.getElementById("tip").textContent);
  const link = [...doc.querySelectorAll("#b-done a")].find(a => /Past runs \(5\)/.test(a.textContent));
  assert(link, "the Done section links to the past-runs list");
  w.HTMLElement.prototype.scrollIntoView = function () {};
  link.dispatchEvent(new w.MouseEvent("click", {bubbles: true, cancelable: true}));
  assert(doc.getElementById("d-past").open, "the link opens the Past runs section");
  console.log("reconcile: all checks passed (fetches: " + fetches + ")");
  process.exit(0);
})().catch(e => { console.error("FAIL", e.message); process.exit(1); });
