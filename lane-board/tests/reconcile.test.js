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
  console.log("reconcile: all checks passed (fetches: " + fetches + ")");
  process.exit(0);
})().catch(e => { console.error("FAIL", e.message); process.exit(1); });
