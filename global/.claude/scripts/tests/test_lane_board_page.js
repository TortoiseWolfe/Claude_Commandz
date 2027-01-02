"use strict";
// Proves the lane board page redraws in place, with no browser and no npm package: the real lane-board/site/index.html and
// lane-board/site/board.js run in a node vm against a small fake DOM written below, with a fake fetch.
// (This replaces lane-board/tests/reconcile.test.js, which needed jsdom and so could not run in CI.)
// Run (Docker only, nothing on the host), from the repo root:
//   docker run --rm --network none --cpus 1 --memory 512m -v "$PWD:$PWD:ro" -w "$PWD/global/.claude/scripts" node:22-slim node --test tests/test_lane_board_page.js
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const SITE = path.join(__dirname, "..", "..", "..", "..", "lane-board", "site");
const HTML = fs.readFileSync(path.join(SITE, "index.html"), "utf8").replace(/<script[^>]*src=[^>]*><\/script>/g, "");
const CODE = fs.readFileSync(path.join(SITE, "board.js"), "utf8");
const ASK = ["ask.js", "asks.js"].map(f => [f, fs.readFileSync(path.join(SITE, f), "utf8")]);

// ---------------------------------------------------------------- the fake DOM
const VOID = new Set(["meta", "link", "br", "img", "input", "hr"]);
const esc = s => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const escAttr = s => esc(s).replace(/"/g, "&quot;");
const kebab = p => p.replace(/[A-Z]/g, m => "-" + m.toLowerCase());

class Event {
  constructor(type, init) { this.type = type; this.bubbles = false; this.cancelable = false; Object.assign(this, init || {}); this.defaultPrevented = false; }
  preventDefault() { this.defaultPrevented = true; }
}
class MouseEvent extends Event {}

function splitTop(str, isSep) {
  const out = [];
  let cur = "", depth = 0, quote = "";
  for (const ch of str) {
    if (quote) { cur += ch; if (ch === quote) quote = ""; continue; }
    if (ch === '"' || ch === "'") { quote = ch; cur += ch; continue; }
    if (ch === "[") depth++;
    if (ch === "]") depth--;
    if (depth === 0 && isSep(ch)) { out.push(cur); cur = ""; continue; }
    cur += ch;
  }
  out.push(cur);
  return out.map(s => s.trim()).filter(Boolean);
}
// tag, #id, .class and [attr] / [attr="value"], joined by spaces (descendant) and commas: all the page uses
function parseSelector(sel) {
  return splitTop(sel, ch => ch === ",").map(one => splitTop(one, ch => /\s/.test(ch)).map(part => {
    const c = {tag: null, id: null, classes: [], attrs: []};
    let rest = part;
    while (rest) {
      const m = /^(?:([a-zA-Z][\w-]*|\*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\])/.exec(rest);
      if (!m) throw new Error("fake DOM: unsupported selector " + sel);
      if (m[1]) c.tag = m[1].toLowerCase();
      else if (m[2]) c.id = m[2];
      else if (m[3]) c.classes.push(m[3]);
      else c.attrs.push([m[4], m[5] ?? m[6] ?? m[7] ?? null]);
      rest = rest.slice(m[0].length);
    }
    return c;
  }));
}
function matchCompound(el, c) {
  if (el.nodeType !== 1) return false;
  if (c.tag && c.tag !== "*" && el.tagName.toLowerCase() !== c.tag) return false;
  if (c.id && el.getAttribute("id") !== c.id) return false;
  const tokens = (el.getAttribute("class") || "").split(/\s+/);
  if (!c.classes.every(k => tokens.includes(k))) return false;
  return c.attrs.every(([n, v]) => { const got = el.getAttribute(n); return got !== null && (v === null || got === v); });
}
function matchChain(el, chain) {
  if (!matchCompound(el, chain[chain.length - 1])) return false;
  let i = chain.length - 2;
  for (let a = el.parentNode; i >= 0 && a; a = a.parentNode) if (matchCompound(a, chain[i])) i--;
  return i < 0;
}

function makeWorld() {
  const watchers = [];
  const note = parent => {
    for (const w of watchers) for (let n = parent; n; n = n.parentNode) if (n === w.root) { w.records.push(parent); break; }
  };

  class Node {
    constructor(type) { this.nodeType = type; this.parentNode = null; this.childNodes = []; this.listeners = {}; }
    get firstChild() { return this.childNodes[0] || null; }
    get nextSibling() { const p = this.parentNode; return p ? p.childNodes[p.childNodes.indexOf(this) + 1] || null : null; }
    get children() { return this.childNodes.filter(n => n.nodeType === 1); }
    get textContent() { return this.nodeType === 3 ? this.data : this.childNodes.map(n => n.textContent).join(""); }
    set textContent(v) {
      if (this.nodeType === 3) { this.data = String(v); note(this.parentNode); return; }
      this._clear();
      if (String(v) !== "") this._insert(new Text(String(v)), null);
      note(this);
    }
    _clear() { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; }
    _insert(node, ref) {
      if (node === ref) return;
      const old = node.parentNode;
      if (old) { old.childNodes.splice(old.childNodes.indexOf(node), 1); node.parentNode = null; note(old); }
      let at = this.childNodes.length;
      if (ref) { at = this.childNodes.indexOf(ref); if (at < 0) throw new Error("fake DOM: insertBefore reference is not a child"); }
      this.childNodes.splice(at, 0, node);
      node.parentNode = this;
      note(this);
    }
    _wrap(items) { return items.map(i => (typeof i === "string" ? new Text(i) : i)); }
    append(...items) { for (const n of this._wrap(items)) this._insert(n, null); }
    appendChild(n) { this._insert(n, null); return n; }
    insertBefore(n, ref) { this._insert(n, ref || null); return n; }
    replaceChildren(...items) { const had = this.childNodes.length; this._clear(); if (had) note(this); this.append(...items); }
    remove() { const p = this.parentNode; if (p) { p.childNodes.splice(p.childNodes.indexOf(this), 1); this.parentNode = null; note(p); } }
    replaceWith(n) { const p = this.parentNode; if (!p || n === this) return; p._insert(n, this); this.remove(); }
    querySelectorAll(sel) {
      const chains = parseSelector(sel), out = [];
      const walk = n => { for (const c of n.childNodes) { if (c.nodeType === 1) { if (chains.some(ch => matchChain(c, ch))) out.push(c); walk(c); } } };
      walk(this);
      return out;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    focus() {}
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
    removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter(f => f !== fn); }
    dispatchEvent(ev) {
      ev.target = this;
      const path = [this];
      if (ev.bubbles) { for (let n = this.parentNode; n; n = n.parentNode) path.push(n); if (path[path.length - 1].nodeType === 9) path.push(windowTarget); }
      for (const t of path) for (const fn of [...(t.listeners[ev.type] || [])]) fn.call(t, ev);
      return !ev.defaultPrevented;
    }
  }
  const windowTarget = {listeners: {}};
  class Text extends Node {
    constructor(data) { super(3); this.data = data; }
  }

  const STRING_ATTRS = {id: "id", href: "href", target: "target", rel: "rel", title: "title", type: "type"};
  const BOOL_ATTRS = {hidden: "hidden", open: "open"};
  class Element extends Node {
    constructor(tagName) { super(1); this.tagName = tagName; this.attrs = new Map(); this.styleMap = new Map(); }
    setAttribute(n, v) { this.attrs.set(n, String(v)); }
    getAttribute(n) { return this.attrs.has(n) ? this.attrs.get(n) : null; }
    hasAttribute(n) { return this.attrs.has(n); }
    removeAttribute(n) { this.attrs.delete(n); }
    get className() { return this.getAttribute("class") || ""; }
    set className(v) { this.setAttribute("class", v); }
    get tabIndex() { return Number(this.getAttribute("tabindex") || -1); }
    set tabIndex(v) { this.setAttribute("tabindex", v); }
    get classList() {
      const el = this, tokens = () => el.className.split(/\s+/).filter(Boolean);
      return {
        add: (...t) => el.setAttribute("class", [...new Set([...tokens(), ...t])].join(" ")),
        remove: (...t) => el.setAttribute("class", tokens().filter(k => !t.includes(k)).join(" ")),
        contains: t => tokens().includes(t),
        toggle(t, force) { const on = force === undefined ? !tokens().includes(t) : force; (on ? this.add : this.remove)(t); return on; },
      };
    }
    get dataset() {
      const el = this;
      return new Proxy({}, {
        get: (t, p) => (typeof p === "symbol" ? undefined : (el.getAttribute("data-" + kebab(p)) ?? undefined)),
        set: (t, p, v) => { el.setAttribute("data-" + kebab(p), v); return true; },
      });
    }
    get style() {
      const el = this;
      return new Proxy({}, {
        get: (t, p) => (typeof p === "symbol" ? undefined : (el.styleMap.get(p) ?? "")),
        set: (t, p, v) => { el.styleMap.set(p, String(v)); return true; },
      });
    }
    matches(sel) { const chains = parseSelector(sel); return chains.some(ch => matchChain(this, ch)); }
    closest(sel) { for (let n = this; n && n.nodeType === 1; n = n.parentNode) if (n.matches(sel)) return n; return null; }
    getBoundingClientRect() { return {left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0}; }
    scrollIntoView() {}
    get offsetWidth() { return 0; }
    get offsetHeight() { return 0; }
    get outerHTML() {
      const tag = this.tagName.toLowerCase();
      let a = "";
      for (const [k, v] of this.attrs) a += " " + k + '="' + escAttr(v) + '"';
      if (this.styleMap.size) a += ' style="' + [...this.styleMap].map(([k, v]) => k + ":" + v).join(";") + '"';
      if (VOID.has(tag)) return "<" + tag + a + ">";
      return "<" + tag + a + ">" + this.childNodes.map(n => (n.nodeType === 3 ? esc(n.data) : n.outerHTML)).join("") + "</" + tag + ">";
    }
  }
  for (const [prop, attr] of Object.entries(STRING_ATTRS)) {
    Object.defineProperty(Element.prototype, prop, {get() { return this.getAttribute(attr) || ""; }, set(v) { this.setAttribute(attr, v); }});
  }
  for (const [prop, attr] of Object.entries(BOOL_ATTRS)) {
    Object.defineProperty(Element.prototype, prop, {get() { return this.hasAttribute(attr); }, set(v) { if (v) this.setAttribute(attr, ""); else this.removeAttribute(attr); }});
  }

  class Document extends Node {
    constructor() { super(9); this.visibilityState = "visible"; }
    createElement(tag) { return new Element(tag.toUpperCase()); }
    createElementNS(ns, tag) { return new Element(tag); }
    createTextNode(t) { return new Text(String(t)); }
    getElementById(id) {
      const walk = n => { for (const c of n.childNodes) if (c.nodeType === 1) { if (c.getAttribute("id") === id) return c; const f = walk(c); if (f) return f; } return null; };
      return walk(this);
    }
    get body() { return this.querySelector("body"); }
  }

  function parse(html) {
    const doc = new Document();
    const stack = [doc];
    const re = /<!--[\s\S]*?-->|<!doctype[^>]*>|<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[^\s=>/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*\/?>|([^<]+)/gi;
    const decode = s => s.replace(/&nbsp;/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");
    let m;
    while ((m = re.exec(html))) {
      const top = stack[stack.length - 1];
      if (m[1]) { if (stack.length > 1) stack.pop(); }
      else if (m[2]) {
        const el = new Element(m[2].toUpperCase());
        const attrRe = /([^\s=>/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
        let a;
        while ((a = attrRe.exec(m[3] || ""))) el.setAttribute(a[1], decode(a[2] ?? a[3] ?? a[4] ?? ""));
        top._insert(el, null);
        if (!VOID.has(m[2].toLowerCase())) stack.push(el);
      } else if (m[4] !== undefined) top._insert(new Text(decode(m[4])), null);
    }
    return doc;
  }

  return {parse, Event, MouseEvent, windowTarget, watch(root) { const w = {root, records: []}; watchers.push(w); return w.records; }};
}

// ---------------------------------------------------------------- one page, as a browser would hold it
const NOW = Math.floor(Date.now() / 1000);
const lane = (name, group, line, age) => ({name, repo: "demo", model: "sonnet", engine: "claude", group, report_line1: line, report_time: NOW - age});
const blocked = (n, age) => lane(n, "failed", "BLOCKED | " + n + " needs something", age);
const working = (n, line) => lane(n, "working", line || "WORKING | busy", 60);
const sleep = ms => new Promise(r => setTimeout(r, ms));

async function until(cond, what) {
  for (let i = 0; i < 400; i++) { if (cond()) return; await new Promise(r => setImmediate(r)); }
  assert.fail("never happened: " + what);
}

// a Date for the page that always says it is `at` (milliseconds); dates built from parts or a number work as usual
const pinned = at => class extends Date {
  constructor(...a) { super(...(a.length ? a : [at])); }
  static now() { return at; }
};

async function openPage(lanes, next, extra, searchItems, at) {
  const world = makeWorld();
  const doc = world.parse(HTML);
  const p = {files: {}, fetches: 0, reloads: 0, timer: null, doc, world, Event: world.Event, MouseEvent: world.MouseEvent};
  p.searchItems = [];
  p.setData = (l, n, more, searchItems) => {
    if (searchItems !== undefined) p.searchItems = searchItems;
    p.files = {
      "data/model.json": JSON.stringify(Object.assign({machine: "TEST", built_at: NOW, checked_at: NOW, lanes: l, cards: [], gauges: {}}, more || {})),
      "data/next.json": JSON.stringify({lanes: n || {}}),
      "data/about.json": JSON.stringify({lanes: {}}),
      "data/search.json": JSON.stringify(p.searchItems),
    };
  };
  // the 3D office's local service: closed unless a test opens it with p.office(url, opts)
  p.goodFetch = async (url, opts) => {
    if (/^http:\/\/localhost:4327\//.test(String(url))) {
      if (!p.office) throw new TypeError("fetch failed");
      return p.office(String(url).slice("http://localhost:4327".length), opts || {});
    }
    p.fetches++;
    const key = String(url).split("?")[0];
    if (!(key in p.files)) return {ok: false, status: 404, text: async () => ""};
    return {ok: true, status: 200, text: async () => p.files[key]};
  };
  p.setData(lanes, next, extra, searchItems);
  const sb = {
    console, URL, AbortController, setTimeout, clearTimeout,
    document: doc, fetch: p.goodFetch,
    location: {hostname: "localhost", href: "http://localhost:8421/", origin: "http://localhost:8421", hash: "", reload() { p.reloads++; }},
    scrollX: 0, scrollY: 0, innerWidth: 1280, innerHeight: 800,
    setInterval(fn, ms) { if (ms >= 60000) p.timer = fn; else p.soon = fn; return 1; }, clearInterval() {},
    Event: world.Event,
    requestAnimationFrame: cb => setTimeout(cb, 0),
    addEventListener: (t, fn) => world.windowTarget.listeners[t] = (world.windowTarget.listeners[t] || []).concat(fn),
    removeEventListener() {},
    dispatchEvent(ev) { ev.target = sb; for (const fn of world.windowTarget.listeners[ev.type] || []) fn.call(sb, ev); return true; },
    scrollTo(x, y) { sb.scrollX = x; sb.scrollY = y; },
  };
  sb.window = sb;
  if (at !== undefined) sb.Date = pinned(at);
  p.w = sb;
  vm.createContext(sb);
  if (!(extra && extra.withoutAsk)) for (const [f, code] of ASK) vm.runInContext(code, sb, {filename: f});
  vm.runInContext(CODE, sb, {filename: "board.js"});
  await until(() => doc.getElementById("updated").textContent !== "loading…", "the first draw");
  p.tile = (box, name) => doc.querySelectorAll(box + " .tile").find(t => t.dataset.key === name);
  p.keysIn = box => doc.querySelectorAll(box + " .tile, " + box + " .chip-lane").map(t => t.dataset.key).sort();
  p.count = key => Number(doc.querySelector('#counts [data-key="c:' + key + '"] b').textContent);
  p.gaugeBig = () => doc.querySelector('#gauges [data-key="Working now"] .big').textContent;
  p.text = id => doc.getElementById(id).textContent;
  // what needs him stands first; what asks him nothing and what he answered are lists of their own
  p.kind = name => doc.querySelectorAll("#need-kinds button").find(b => b.textContent.replace(/ \d+$/, "") === name).dispatchEvent(new world.Event("click", {bubbles: true}));
  return p;
}

// ---------------------------------------------------------------- the 13 cases
test("1. identical data draws nothing and keeps the open section", async () => {
  const p = await openPage([blocked("alpha", 3600), blocked("beta", 7200), working("gamma")]);
  const doc = p.doc;
  doc.getElementById("d-blocked").open = true;
  assert(p.tile("#b-blocked", "alpha") && p.tile("#b-blocked", "beta") && p.tile("#b-working", "gamma") && doc.querySelector("#b-blocked .group"), "first draw has the tiles");
  const mutations = p.world.watch(doc.getElementById("details"));
  await p.timer();
  assert.strictEqual(mutations.length, 0, "identical data changed " + mutations.length + " nodes");
  assert(doc.getElementById("d-blocked").open, "section stayed open");
});

test("2. one lane changes: only its tile is replaced", async () => {
  const p = await openPage([blocked("alpha", 3600), blocked("beta", 7200), working("gamma")]);
  const doc = p.doc;
  doc.getElementById("d-blocked").open = true;
  const alpha = p.tile("#b-blocked", "alpha"), beta = p.tile("#b-blocked", "beta"), gamma = p.tile("#b-working", "gamma");
  const group = doc.querySelector("#b-blocked .group");
  p.setData([blocked("alpha", 3600), blocked("beta", 7200), working("gamma", "WORKING | still busy, new line")]);
  await p.timer();
  assert.strictEqual(p.tile("#b-blocked", "alpha"), alpha, "alpha is the same node");
  assert.strictEqual(p.tile("#b-blocked", "beta"), beta, "beta is the same node");
  assert.strictEqual(doc.querySelector("#b-blocked .group"), group, "the group is the same node");
  assert.notStrictEqual(p.tile("#b-working", "gamma"), gamma, "gamma changed, so it is a new node");
  assert(/new line/.test(p.tile("#b-working", "gamma").textContent), "gamma shows the new line");
  assert(doc.getElementById("d-blocked").open, "section stayed open after the change");
});

test("3. a lane is added and one removed: the rest stay", async () => {
  const p = await openPage([blocked("alpha", 3600), blocked("beta", 7200), working("gamma")]);
  const alpha = p.tile("#b-blocked", "alpha"), gamma = p.tile("#b-working", "gamma");
  p.setData([blocked("alpha", 3600), blocked("delta", 9000), working("gamma")]);
  await p.timer();
  assert.strictEqual(p.tile("#b-blocked", "alpha"), alpha, "alpha still the same node");
  assert.strictEqual(p.tile("#b-blocked", "beta"), undefined, "beta removed");
  assert(p.tile("#b-blocked", "delta"), "delta added");
  assert.strictEqual(p.tile("#b-working", "gamma"), gamma, "gamma untouched this time");
  const names = p.doc.querySelectorAll("#b-blocked .tile").map(t => t.dataset.key);
  assert.deepStrictEqual(names, ["delta", "alpha"], "oldest first: " + names);
});

test("4. a tooltip works on a kept tile", async () => {
  const p = await openPage([blocked("alpha", 3600), working("gamma")]);
  const alpha = p.tile("#b-blocked", "alpha");
  p.setData([blocked("alpha", 3600), working("gamma", "WORKING | changed")]);
  await p.timer();
  alpha.dispatchEvent(new p.MouseEvent("mouseover", {bubbles: true, clientX: 10, clientY: 10}));
  assert(/alpha/.test(p.text("tip")), "tooltip names alpha");
  assert(!p.doc.getElementById("tip").hidden, "the tooltip is shown");
});

test("5. CLOSED and ended lanes are never in Blocked, even when the index calls them failed", async () => {
  const p = await openPage([blocked("alpha", 3600), lane("shut", "failed", "CLOSED 5:25 PM | Jonathan closed it", 7200), lane("dead", "failed", "FAILED exit 1 | model is not available", 7200)],
    {dead: {next: "unknown", who: "unknown", link: "", cause: "Other", blocker: "Waiting on a person", ended: "relaunched as dead-2, which finished"}});
  assert.deepStrictEqual(p.doc.querySelectorAll("#b-blocked .tile").map(t => t.dataset.key), ["alpha"], "Blocked holds only alpha");
  const chips = p.doc.querySelectorAll("#b-idle .chip-lane").map(c => c.dataset.key);
  assert(chips.includes("shut") && chips.includes("dead"), "the closed and the ended lane are in Idle: " + chips);
});

test("6. a lane that finishes leaves Working: the count and the gauge follow, no reload", async () => {
  const p = await openPage([blocked("alpha", 3600), working("eff-weekly", "WORKING | 5:21 PM started"), working("real-1")]);
  assert.strictEqual(p.count("working"), 2, "two lanes working to start");
  assert(p.tile("#b-working", "eff-weekly"), "eff-weekly is under Working");
  const real1 = p.tile("#b-working", "real-1");
  assert(/^2 of /.test(p.gaugeBig()), "gauge says 2: " + p.gaugeBig());
  const done = lane("eff-weekly", "idle", "DONE 5:30 PM | finished", 30);
  done.state = "done";
  p.setData([blocked("alpha", 3600), done, working("real-1")]);
  await p.timer();
  assert.strictEqual(p.tile("#b-working", "eff-weekly"), undefined, "eff-weekly left Working");
  assert.strictEqual(p.count("working"), 1, "the Working count dropped to 1");
  assert(/^1 of /.test(p.gaugeBig()), "the gauge dropped to 1: " + p.gaugeBig());
  assert.strictEqual(p.tile("#b-working", "real-1"), real1, "the other working lane is the same node");
  assert.strictEqual(p.reloads, 0, "the page was not reloaded");
});

test("7. a stopped headless lane: BLOCKED stays in Blocked, a FAILED one-shot run is a Past run", async () => {
  const stopped = (n, line, ageDays) => Object.assign(lane(n, "failed", line, ageDays * 86400), {state: "stopped", engine: "copilot", stopped_since: NOW - ageDays * 86400});
  const p = await openPage([blocked("alpha", 3600), stopped("dead-blocked", "BLOCKED | needs a key", 2), stopped("dead-failed", "FAILED exit 1 | engine died", 2),
    stopped("dead-old", "FAILED exit 1 | engine died", 20), working("real-1")]);
  const db = p.tile("#b-blocked", "dead-blocked");
  assert(db, "the stopped lane whose line 1 says BLOCKED is in Blocked");
  assert(/stopped, no process since/.test(db.textContent), "it says stopped, no process since: " + db.textContent);
  assert.strictEqual(p.tile("#b-blocked", "dead-failed"), undefined, "a FAILED one-shot run is not in Blocked");
  assert.strictEqual(p.tile("#b-blocked", "dead-old"), undefined, "the old stopped lane is not in Blocked");
  assert(!p.doc.querySelectorAll("#b-working .tile").some(t => /dead/.test(t.dataset.key)), "no stopped lane is under Working");
  const past = p.doc.querySelectorAll("#b-past .chip-lane").map(c => c.dataset.key);
  assert(past.includes("dead-failed") && past.includes("dead-old"), "both FAILED one-shot runs are in Past runs: " + past);
});

test("8. ended wins over working", async () => {
  const p = await openPage([blocked("alpha", 3600), working("zombie"), working("real-1")],
    {zombie: {next: "unknown", who: "unknown", link: "", cause: "Other", blocker: "Waiting on a person", ended: "relaunched as zombie-2"}});
  assert.strictEqual(p.tile("#b-working", "zombie"), undefined, "an ended lane is not under Working");
  assert.strictEqual(p.count("working"), 1, "only real-1 counts as working");
});

test("9. a tab that was hidden or asleep reads again the moment it is shown", async () => {
  const p = await openPage([blocked("alpha", 3600), working("real-1")]);
  p.setData([blocked("alpha", 3600), working("woke-up"), working("real-1")]);
  assert.strictEqual(p.tile("#b-working", "woke-up"), undefined, "not drawn yet");
  p.doc.dispatchEvent(new p.Event("visibilitychange"));
  await until(() => p.tile("#b-working", "woke-up"), "visibilitychange read the data at once");
  p.setData([blocked("alpha", 3600), working("focused"), working("real-1")]);
  p.w.dispatchEvent(new p.Event("focus"));
  await until(() => p.tile("#b-working", "focused"), "focus read the data at once");
});

test("10. a read that never answers is given up, does not stack, and the next good read recovers", async () => {
  const p = await openPage([blocked("alpha", 3600), working("real-1")]);
  const realSetTimeout = p.w.setTimeout;
  p.w.setTimeout = (fn, ms, ...a) => realSetTimeout(fn, ms === 15000 ? 10 : ms, ...a);   // the 15 s timeout becomes 10 ms here
  let hung = 0;
  p.w.fetch = (url, opts) => new Promise((resolve, reject) => {
    hung++;
    opts.signal.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), {name: "AbortError"})));
  });
  const slow = p.timer();
  const before = hung;
  await p.timer();   // dropped: one read is already in flight
  assert.strictEqual(hung, before, "a second refresh did not start while one was in flight");
  await slow;
  assert(/no answer in 15 s/.test(p.text("updated")), "the page says the read got no answer: " + p.text("updated"));
  assert(!p.doc.getElementById("stopped").hidden, "the stopped banner shows when reads fail");
  p.w.fetch = p.goodFetch;
  await p.timer();
  assert(!/no answer|cannot read/.test(p.text("updated")), "the next good read recovered: " + p.text("updated"));
  assert(p.doc.getElementById("stopped").hidden, "the banner went away");
});

test("11. a new board.js on the server reloads the open tab once; an unchanged one does not", async () => {
  const p = await openPage([blocked("alpha", 3600), working("real-1")]);
  let reloads = 0;
  p.w.boardReload = () => { reloads++; };
  let stamp = "v1";
  p.w.fetch = async (url, opts) => {
    if (String(url).startsWith("board.js")) return {ok: true, status: 200, headers: {get: h => (h === "etag" ? stamp : null)}};
    return p.goodFetch(url, opts);
  };
  await p.timer();   // first sight of the stamp: remembered, no reload
  await p.timer();
  assert.strictEqual(reloads, 0, "an unchanged board.js does not reload the tab");
  stamp = "v2";
  await p.timer();
  assert.strictEqual(reloads, 1, "a changed board.js reloads the tab once");
});

test("12. the banner says what is old and which task builds it, never the tower", async () => {
  const p = await openPage([blocked("alpha", 3600), working("real-1")]);
  p.files["data/model.json"] = JSON.stringify({machine: "TEST", built_at: NOW - 3600, checked_at: NOW - 3600, lanes: [blocked("alpha", 3600)], cards: [], gauges: {}});
  await p.timer();
  const banner = p.doc.getElementById("stopped");
  assert(!banner.hidden, "the banner shows for hour-old data");
  assert(/more than 15 minutes old/.test(banner.textContent) && /AFA.LaneBoard/.test(banner.textContent) && /on TEST/.test(banner.textContent), "banner names the age and the task: " + banner.textContent);
  assert(!/tower/i.test(banner.textContent + p.doc.body.textContent), "nothing blames the tower");
  assert(/updated 1 h ago/.test(p.text("updated")), "the header says how old: " + p.text("updated"));
  p.w.fetch = async () => ({ok: false, status: 404, text: async () => ""});
  await p.timer();
  assert(!banner.hidden && /could not read the board data/.test(banner.textContent) && /may have moved/.test(banner.textContent), "unreadable banner: " + banner.textContent);
  p.w.fetch = p.goodFetch;
  p.setData([blocked("alpha", 3600), working("real-1")]);
  await p.timer();
  assert(banner.hidden, "fresh data hides the banner again");
});

test("13. Done holds DONE lines whatever the engine; Idle holds live windows only; a headless run with no DONE line is a Past run", async () => {
  const headless = (n, engine, st, line, age) => Object.assign(lane(n, "idle", line, age), {engine, state: st});
  const claudeDone = Object.assign(lane("live-done", "idle", "DONE | finished", 600), {state: "idle"});
  const claudeIdle = Object.assign(lane("live-idle", "idle", "", 600), {state: "idle"});
  const p = await openPage([blocked("alpha", 3600), working("real-1"), claudeDone, claudeIdle,
    headless("cp-1", "copilot", "done", "DONE | one-shot", 600), headless("oc-1", "opencode", "done", "DONE | one-shot", 600),
    headless("oc-2", "opencode", "exit75", "", 3 * 86400), headless("cx-1", "codex", "done", "", 600),
    headless("old-fail", "agy", "exit3", "FAILED exit 3 | model", 30 * 86400)]);
  assert.deepStrictEqual(p.keysIn("#b-done"), ["cp-1", "live-done", "oc-1"], "Done holds every lane whose line 1 says DONE: " + p.keysIn("#b-done"));
  assert.deepStrictEqual(p.keysIn("#b-idle"), ["live-idle"], "Idle holds only the lane with a live window: " + p.keysIn("#b-idle"));
  assert.deepStrictEqual(p.keysIn("#b-past"), ["cx-1", "oc-2", "old-fail"], "Past runs lists every headless run with no DONE line: " + p.keysIn("#b-past"));
  assert.strictEqual(p.count("done"), 3, "the Done count is every DONE line");
  assert.strictEqual(p.count("idle"), 1, "the Idle count is the reusable ones only");
  assert.strictEqual(p.count("past"), 3, "the past-runs count");
  assert(p.tile("#b-blocked", "alpha"), "a blocked lane is still a tile in Blocked");
  const pastChip = p.doc.querySelectorAll("#b-past .chip-lane").find(c => c.dataset.key === "cx-1");
  pastChip.dispatchEvent(new p.MouseEvent("mouseover", {bubbles: true, clientX: 10, clientY: 10}));
  assert(/Past run/.test(p.text("tip")) && /never wrote one/.test(p.text("tip")), "past run tooltip: " + p.text("tip"));
  const link = p.doc.querySelectorAll("#b-done a").find(a => /Past runs \(3\)/.test(a.textContent));
  assert(link, "the Done section links to the past-runs list");
  link.dispatchEvent(new p.MouseEvent("click", {bubbles: true, cancelable: true}));
  assert(p.doc.getElementById("d-past").open, "the link opens the Past runs section");
});

// ---------------------------------------------------------------- who needs Jonathan now (issue 102)
const toJonathan = {next: "Jonathan approves it", who: "Jonathan", link: "", cause: "Other", blocker: "Waiting on a person"};

test("14. an ended blocked lane never sits under Needs you now; a live blocked lane that is his does", async () => {
  const ended = Object.assign(blocked("ended-run", 3600), {engine: "copilot", state: "done"});
  const stoppedRun = Object.assign(blocked("stopped-run", 7200), {engine: "opencode", state: "stopped", stopped_since: NOW - 7200});
  const live = Object.assign(blocked("live-one", 5400), {state: "idle"});
  const p = await openPage([ended, stoppedRun, live, working("real-1")],
    {"ended-run": toJonathan, "stopped-run": toJonathan, "live-one": toJonathan});
  assert(/0 of 3/.test(p.doc.querySelector('#gauges [data-key="Needs you"] .big').textContent), "what asks nothing is not counted as needing him");
  p.kind("Without a question");
  assert.deepStrictEqual(p.doc.querySelectorAll("#needs .tile").map(t => t.dataset.key), ["live-one"], "only the live lane is under Needs you now");
  assert(p.tile("#b-blocked", "ended-run") && p.tile("#b-blocked", "stopped-run"), "the ended lanes stay in the Blocked list, where the hub starts");
  assert(/hasn't said what it needs from you/.test(p.tile("#needs", "live-one").textContent) && /Jonathan approves it/.test(p.tile("#needs", "live-one").textContent), "it says so, with the report's own line");
});

test("15. a READY lane whose merge commands are for the hub is not Ready for Jonathan", async () => {
  const ready = (n, line) => Object.assign(lane(n, "waiting", line, 600), {state: "idle"});
  const p = await openPage([ready("hub-merge", "READY 7:45 PM | PR 94 is green; merge commands under Hub merges"), ready("his-turn", "READY | is the made-up preview good to go?"), working("real-1")],
    {"hub-merge": {next: "Run the merge commands listed under Hub merges in its report", who: "the hub", link: "", cause: "Other", blocker: "Waiting on another lane or pull request"}});
  assert.deepStrictEqual(p.doc.querySelectorAll("#needs .tile").map(t => t.dataset.key), ["his-turn"], "only the lane for him is under Needs you now");
  assert.strictEqual(p.count("needs"), 1, "the one number is the lane for him only");
  const tile = p.tile("#b-blocked", "hub-merge");
  assert(tile && /the hub/.test(tile.textContent), "the hub's lane is in the Blocked list, and says the hub takes it");
});

test("15a. Needs you now shows every hub hand-off item and links its address", async () => {
  const needs = [...Array(9).keys()].map(i => ({n: i + 1, text: "May fixture hand-off item " + (i + 1) + " go ahead?",
    ...(i === 0 ? {url: "https://example.test/need/1"} : {})}));
  const p = await openPage([working("real-1")], {}, {needs});
  const items = p.doc.querySelectorAll("#needs .need-handoff");
  assert.strictEqual(items.length, 9, "all nine hub hand-off items are shown");
  assert(items[8].textContent.includes("fixture hand-off item 9"));
  assert.strictEqual(items[0].querySelector("a").href, "https://example.test/need/1");
});

test("15b. an ask named by a hand-off item and by a lane is one card, and an idle READY lane that asks nothing is not counted", async () => {
  // 11 Dec 2026: "it shows zero lanes working and 15 need me?" Three lanes asked, each twice, and one asked nothing.
  const asking = (n) => Object.assign(lane(n, "waiting", "STEP-FOR-JONATHAN | open the made-up form", 600), {state: "idle", asks: "step"});
  const quiet = Object.assign(lane("quiet-lane", "idle", "READY | PR merged, nothing for him", 600), {state: "idle", asks: "", idle_why: "nothing asked of Jonathan"});
  const needs = [
    {n: 1, text: "Record the made-up video (alpha)", lane: "alpha"},
    {n: 2, text: "Pay the made-up bill"},
    {n: 3, text: "Answer in beta cards", lane: "beta"},
    {n: 4, text: "A second ask on beta", lane: "beta"},
    {n: 5, text: "Look at the quiet lane's list", lane: "quiet-lane", url: "https://example.test/list"},
  ];
  const p = await openPage([asking("alpha"), asking("beta"), asking("gamma"), quiet, working("real-1")], {}, {needs});
  p.files["data/about.json"] = JSON.stringify({lanes: {
    alpha: {line1: [["STEP-FOR-JONATHAN | open the made-up form"]], report: "data/files/alpha/report.md", files: [],
      links: [{kind: "page", label: "example.test/form", url: "https://example.test/form"}]},
    "quiet-lane": {line1: [["READY"]], report: "data/files/quiet-lane/report.md", files: [],
      links: [{kind: "pr", label: "PR 7", url: "https://github.com/Own/Repo/pull/7"}]},
  }});
  await p.timer();
  const keys = p.doc.querySelectorAll("#needs .tile").map(t => t.dataset.key);
  p.kind("Without a question");
  keys.push(...p.doc.querySelectorAll("#needs .tile").map(t => t.dataset.key));
  keys.sort();
  p.kind("Needs you");
  // alpha, beta, gamma are lane cards (one each, hand-off items 1, 3 and 4 ride on alpha and beta); items 2 and 5 stand alone
  assert.deepStrictEqual(keys, ["alpha", "beta", "gamma", "handoff:2", "handoff:5"], "five cards for five asks: " + keys.join(","));
  assert(/^2 of /.test(p.doc.querySelector('#gauges [data-key="Needs you"] .big').textContent), "the Needs you gauge counts the two that say what he has to do");
  const alpha = p.tile("#needs", "alpha");
  assert(alpha.textContent.includes("Hub hand-off #1") && alpha.textContent.includes("Record the made-up video"), "the item is on the lane card");
  assert(alpha.querySelector('.links a[href="https://example.test/form"]'), "the lane's links are on that card");
  p.kind("Without a question");
  const beta = p.tile("#needs", "beta");
  assert(beta.textContent.includes("#3") && beta.textContent.includes("#4"), "two items on one lane share its card");
  const five = p.doc.querySelector('#needs [data-key="handoff:5"]');
  assert(five.querySelector('a[href="https://example.test/list"]') && five.querySelector('.links a[href="https://github.com/Own/Repo/pull/7"]'),
    "an item that names an idle lane keeps its own card and carries that lane's links");
  assert(!p.doc.querySelector('#needs [data-key="quiet-lane"]'), "the READY lane that asks nothing has no card under Needs you");
  assert(p.doc.querySelector('[data-key="quiet-lane"]'), "it is listed elsewhere");
  const idleWhy = p.doc.querySelectorAll(".chip-lane").find(c => c.dataset.key === "quiet-lane");
  assert(idleWhy, "the quiet lane is an idle chip");
});

// ---------------------------------------------------------------- the brass dials (ported from AI_Workflow gauges.html)
const reading = (source, percent, ageS, limit) => ({source, percent, as_of: NOW - ageS, age_limit_s: limit, stale: ageS > limit});
const intakeBlock = (over) => Object.assign({
  rules_version: 1, flags: {P0: "outage, data loss or security", P1: "client work with a date inside 7 days", P2: "other client work, ready to start", P3: "client work waiting on a person", P4: "non-client work"},
  slots: 5, working: 1, ready_client: 3, fills: ["P0", "P1", "P2", "P4"], opening: 4,
  counts: {P0: {all: 1, ready: 1}, P1: {all: 1, ready: 0}, P2: {all: 8, ready: 2}, P3: {all: 2, ready: 0}, P4: {all: 3, ready: 3}},
  sources: [{key: "harmonic-egg", name: "Harmonic Egg", count: 23, as_of: NOW - 600, age_limit_s: 10800, what: "open issues"},
            {key: "deck", name: "Co-op Deck", count: 4, as_of: NOW - 600, age_limit_s: 10800, what: "cards"}],
  tickets: [
    {id: "he-1", source: "harmonic-egg", ref: "#1", title: "made-up outage", url: "https://example.test/1", flag: "P0", ready: true, waiting_on: "", age_days: 2, due: "", due_in: null, why: "label outage"},
    {id: "deck-2-7", source: "deck", ref: "card 7", title: "made-up dated card", url: "", flag: "P1", ready: false, waiting_on: "someone else (Waiting stack)", age_days: 5, due: "2026-12-12", due_in: 2, why: "due in 2 days"},
  ].concat([...Array(8).keys()].map(i => ({id: "he-" + (10 + i), source: "harmonic-egg", ref: "#" + (10 + i), title: "made-up ready job " + i, url: "https://example.test/" + (10 + i), flag: "P2", ready: i < 2, waiting_on: "", age_days: 30 - i, due: "", due_in: null, why: "ready to start"}))),
  movement: {total: 12, by_flag: {P0: 1, P1: 1, P2: 8, P3: 2, P4: 0}, midnight: NOW - 3600,
    by_source: [{key: "harmonic-egg", name: "Harmonic Egg", what: "open issues", n: 11}, {key: "deck", name: "Co-op Deck", what: "Deck cards no lane is working", n: 1}],
    closed: {week_days: 7,
      today: {total: 3, partial: false, parts: [{key: "harmonic-egg", name: "Harmonic Egg", what: "issues closed", n: 2, exact: true}, {key: "deck", name: "Co-op Deck", what: "Deck cards completed", n: 1, exact: true}]},
      week: {total: 9, partial: false, parts: [{key: "harmonic-egg", name: "Harmonic Egg", what: "issues closed", n: 7, exact: true}, {key: "deck", name: "Co-op Deck", what: "Deck cards completed", n: 2, exact: true}]}},
    change: {from: 16, to: 12, delta: -4, since: NOW - 40000, midnight: true}},
  tickets_total: 12,
}, over || {});
const gaugeModel = (over, intakeOver) => ({
  intake: intakeBlock(intakeOver),
  gauges: Object.assign({
    week: {headline: reading("statusline", 12, 60, 1800), crosschecks: [reading("estimate", 11, 120, 5400)], disagree: false, reset_at: NOW + 3 * 86400, days_left: 3, burn_per_day: 4, projected: 40},
    spend: {hub_usd: 3, lanes: [{name: "lane-a", usd: 3}, {name: "lane-b", usd: 1}], total_usd: 7, ingested_at: NOW - 30, no_spend: false},
    harmonic_egg: {count: 23, as_of: NOW - 600, age_limit_s: 10800},
    console: {ok: true, status_word: "ok", as_of: NOW - 3600, stale: false},
  }, over || {}),
  cards: [{id: 1, stack: "In progress"}, {id: 2, stack: "In progress"}, {id: 3, stack: "Next"}, {id: 4, stack: "Backlog"}],
});
const dialOf = (p, key) => p.doc.querySelector('#gauges [data-key="' + key + '"] svg');
const textOf = (p, key) => p.doc.querySelector('#gauges [data-key="' + key + '"]').textContent;

test("16. every gauge is a brass dial with role img and an aria-label that says its value", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel());
  const dials = p.doc.querySelectorAll("#gauges svg");
  assert.strictEqual(dials.length, 3, "week, spent and console are dials; Deck and Harmonic Egg left for the intake");
  for (const d of dials) {
    assert.strictEqual(d.getAttribute("role"), "img");
    assert(d.getAttribute("aria-label") && d.getAttribute("aria-label").length > 8, "a dial has no aria-label: " + d.outerHTML.slice(0, 80));
    assert(d.querySelector(".needle") && d.querySelector(".face") && d.querySelector(".readout"), "the dial lost its needle, face or readout");
  }
  const week = dialOf(p, "week-used");
  assert(/12 percent/.test(week.getAttribute("aria-label")) && /heading for 40 percent/.test(week.getAttribute("aria-label")) && /3 days left/.test(week.getAttribute("aria-label")), week.getAttribute("aria-label"));
  assert(week.getAttribute("class").split(" ").includes("lit"), "a fresh reading is lit");
  assert(week.querySelector(".mark"), "the projected mark is drawn");
  assert(week.querySelector('path[stroke-dasharray="0 85 15 100"]'), "the reference's red zone is there");
  assert.strictEqual(p.doc.querySelector('#gauges [data-key="week-used"] svg .readout').textContent, "12%");
  assert(/heading for 40%/.test(textOf(p, "week-used")) && /3 days left/.test(textOf(p, "week-used")));
});

test("17. every number the old gauges showed is still shown", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel());
  assert(/hub\$3/.test(textOf(p, "spent-today")) && /lane-a\$3/.test(textOf(p, "spent-today")) && /lane-b\$1/.test(textOf(p, "spent-today")), textOf(p, "spent-today"));
  assert(/hub \$3, lanes \$4/.test(dialOf(p, "spent-today").getAttribute("aria-label")), dialOf(p, "spent-today").getAttribute("aria-label"));
  assert.strictEqual(p.doc.querySelector('#gauges [data-key="spent-today"] svg .readout').textContent, "$7");
  assert(/\$7 in all/.test(dialOf(p, "spent-today").getAttribute("aria-label")), dialOf(p, "spent-today").getAttribute("aria-label"));
  const deck = p.doc.querySelector('#sources [data-key="s:deck"]');
  assert(/^4Co-op Deckcards/.test(deck.textContent) && /2 in progress, 1 next, 1 backlog/.test(deck.textContent), deck.textContent);
  assert(/Co-op Deck: 4 cards, read 10 min ago, 2 in progress, 1 next, 1 backlog/.test(deck.getAttribute("aria-label")), deck.getAttribute("aria-label"));
  assert(/OK/.test(textOf(p, "console-key")) && /checked 1 h ago/.test(textOf(p, "console-key")), textOf(p, "console-key"));
  assert(/Console key: ok/.test(dialOf(p, "console-key").getAttribute("aria-label")));
  assert.strictEqual(p.gaugeBig().length > 0, true, "the Working now bar is still there");
});

test("17b. the Console row names the worker probe's age and the spend check's own age, apart", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel({console: {ok: true, status_word: "ok", as_of: NOW - 13 * 3600, stale: false,
    text: "worker key OK \u00b7 spend: needs an Admin key (none saved) \u00b7 2 lanes on it now", spend_checked_at: NOW - 120}}));
  const t = textOf(p, "console-key");
  assert(/spend: needs an Admin key \(none saved\)/.test(t), t);
  assert(/worker key checked 13 h ago/.test(t), "the probe's age is the probe's: " + t);
  assert(/spend checked 2 min ago/.test(t), "the spend check has its own age: " + t);
  const old = await openPage([working("real-1")], {}, gaugeModel());
  assert(!/spend checked/.test(textOf(old, "console-key")), "no spend age when the model has none: " + textOf(old, "console-key"));
});

test("18. the Harmonic Egg count sits in the intake beside the Deck count, and says no reading or STALE when it should", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel());
  const keys = p.doc.querySelectorAll("#sources .source").map(g => g.dataset.key);
  assert.deepStrictEqual(keys, ["s:harmonic-egg", "s:deck"]);
  assert.strictEqual(p.doc.querySelector('#sources [data-key="s:harmonic-egg"] .n').textContent, "23");
  assert(/Harmonic Egg: 23 open issues, read 10 min ago/.test(p.doc.querySelector('#sources [data-key="s:harmonic-egg"]').getAttribute("aria-label")));
  assert.strictEqual(p.doc.querySelectorAll('#gauges [data-key="harmonic-egg"], #gauges [data-key="deck-cards"]').length, 0, "neither is a dial any more");
  const none = await openPage([working("real-1")], {}, gaugeModel({}, {sources: [{key: "harmonic-egg", name: "Harmonic Egg", count: null, as_of: null, age_limit_s: 10800, what: "open issues"}]}));
  assert(/no reading/.test(none.doc.querySelector('#sources [data-key="s:harmonic-egg"]').getAttribute("aria-label")));
  assert.strictEqual(none.doc.querySelector('#sources [data-key="s:harmonic-egg"] .n').textContent, "—");
  const old = await openPage([working("real-1")], {}, gaugeModel({}, {sources: [{key: "harmonic-egg", name: "Harmonic Egg", count: 23, as_of: NOW - 5 * 3600, age_limit_s: 10800, what: "open issues"}]}));
  assert(/STALE/.test(old.doc.querySelector('#sources [data-key="s:harmonic-egg"]').textContent) && /stale/.test(old.doc.querySelector('#sources [data-key="s:harmonic-egg"]').getAttribute("aria-label")));
});

test("18c. a tile says what each of its numbers counts: the Completed column now, the week from the Activity feed, and what the In list left out", async () => {
  const model = gaugeModel({}, {sources: [
    {key: "harmonic-egg", name: "Harmonic Egg", count: 141, in_list: 140, left_out_why: "the session-prime roadmap and next-session issues, which are never lane work",
     as_of: NOW - 600, age_limit_s: 10800, what: "open issues"},
    {key: "deck", name: "Co-op Deck", count: 29, in_list: 8, left_out_why: "20 a lane is already working, 1 already in Completed", closed_week: 8, flow: null,
     as_of: NOW - 600, age_limit_s: 10800, what: "cards"}]});
  model.cards = [{id: 1, stack: "Next"}, {id: 2, stack: "Completed"}];
  const p = await openPage([working("real-1")], {}, model);
  const tile = k => p.doc.querySelector('#sources [data-key="s:' + k + '"]');
  const deck = tile("deck");
  assert(/1 in the Completed column now/.test(deck.textContent) && !/ 1 completed/.test(deck.textContent), deck.textContent);
  assert.strictEqual(deck.querySelector(".fl").textContent, "week: 8 closed", "the Deck's week comes from the Activity feed, not 'no reading'");
  assert(/29 cards/.test(deck.getAttribute("aria-label")) && /8 of these are in the In list; 21 left out: 20 a lane is already working/.test(deck.getAttribute("aria-label")), deck.getAttribute("aria-label"));
  assert(/140 of these are in the In list; 1 left out: the session-prime roadmap/.test(tile("harmonic-egg").textContent), tile("harmonic-egg").textContent);
});

test("18b. every backlog tile says its own week (closed, opened, net) and the Done tile says it counts lanes, not tickets", async () => {
  const src = (key, name, count, what, flow) => ({key, name, count, as_of: NOW - 600, age_limit_s: 10800, what, flow});
  const p = await openPage([working("real-1")], {}, gaugeModel({}, {sources: [
    src("harmonic-egg", "Harmonic Egg", 138, "open issues", {closed: 22, opened: 19, net: -3, days: 7, since: NOW - 7 * 86400, exact: true}),
    src("claude-commandz", "Claude_Commandz", 74, "open issues", {closed: 24, opened: 98, net: 74, days: 7, since: NOW - 7 * 86400, exact: true}),
    src("deck", "Co-op Deck", 30, "cards", {closed: 1, opened: 2, net: 1, days: 2.5, since: NOW - 2.5 * 86400, exact: false}),
    src("deadlines", "Dated work", 7, "dated items", null)]}));
  const tile = k => p.doc.querySelector('#sources [data-key="s:' + k + '"]');
  assert.strictEqual(tile("harmonic-egg").querySelector(".fl").textContent, "week: 22 closed, 19 opened, net −3");
  assert(/week: 22 closed, 19 opened, net −3/.test(tile("harmonic-egg").getAttribute("aria-label")), "the aria-label says the week in words");
  assert.strictEqual(tile("claude-commandz").querySelector(".fl").textContent, "week: 24 closed, 98 opened, net +74");
  assert(/grows/.test(tile("claude-commandz").querySelector(".fl").className), "a pool that grew is marked");
  assert.strictEqual(tile("deck").querySelector(".fl").textContent, "last 2.5 d: 1 closed, 2 opened, net +1", "a young reading says how many days it covers");
  assert.strictEqual(tile("deadlines").querySelector(".fl").textContent, "week: no reading", "no flow is no reading, not zero");
  const done = p.doc.querySelector('#counts [data-key="c:done"]');
  assert(/lanes done, not tickets/.test(done.textContent), "the Done tile names its pool");
});

test("19. a week reading older than its source's refresh is marked stale and dark, with its age, not shown as current", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel({
    week: {headline: reading("statusline", 12, 3 * 3600, 1800), crosschecks: [reading("estimate", 5, 300, 5400)], disagree: true, reset_at: NOW + 3 * 86400, days_left: 3, burn_per_day: 4, projected: 40},
  }));
  const week = dialOf(p, "week-used");
  const label = week.getAttribute("aria-label");
  assert(/12 percent/.test(label) && /stale/.test(label) && /read 3 h ago/.test(label), label);
  assert(!week.getAttribute("class").split(" ").includes("lit"), "the dial is dark");
  assert(!week.querySelector(".mark"), "no projection is drawn from an old reading");
  assert(week.querySelector(".needle").getAttribute("class").split(" ").includes("stale"), "the needle is parked in the stale style");
  assert.strictEqual(week.querySelector(".readout").textContent, "—");
  const txt = textOf(p, "week-used");
  assert(/STALE/.test(txt) && /read 3 h ago/.test(txt) && /12%/.test(txt), txt);
  assert(/newer estimate/.test(txt) && /5%/.test(txt), "the fresher cross-check is offered: " + txt);
  // the build said fresh, but the page is read later: the page works the age out itself
  const aged = await openPage([working("real-1")], {}, gaugeModel({
    week: {headline: Object.assign(reading("statusline", 12, 60, 1800), {stale: false, as_of: NOW - 2 * 3600}), crosschecks: [], days_left: 3, projected: null},
  }));
  assert(/stale/.test(dialOf(aged, "week-used").getAttribute("aria-label")));
  const none = await openPage([working("real-1")], {}, gaugeModel({week: {headline: {percent: null}, crosschecks: []}}));
  assert(/no reading/.test(dialOf(none, "week-used").getAttribute("aria-label")));
});

test("20. a refresh with the same readings leaves the dials alone", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel());
  await sleep(30);                       // the needles swing out once, after the first drawing
  await p.timer();
  await sleep(30);
  const kept = p.doc.querySelectorAll("#gauges .gauge");
  const mutations = p.world.watch(p.doc.getElementById("gauges"));
  await p.timer();
  assert.strictEqual(mutations.length, 0, "identical readings changed " + mutations.length + " nodes");
  assert.strictEqual(p.doc.querySelectorAll("#gauges .gauge")[2], kept[2], "a dial is the same element");
});

// Who gets the work: made-up engines only.
const engineRows = () => ({window_days: 7, total: 10, as_of: NOW, rows: [
  {key: "claude-sonnet", engine: "claude", label: "Claude Sonnet", lanes: 6, working: 2, share: 60, free: false, state: "used", out_until: null, resets_at: null},
  {key: "agy", engine: "agy", label: "Gemini (agy)", lanes: 4, working: 0, share: 40, free: true, state: "used", out_until: null, resets_at: null},
  {key: "codex", engine: "codex", label: "Codex", lanes: 0, working: 0, share: 0, free: true, state: "out", out_until: NOW + 3 * 3600, resets_at: null},
  {key: "opencode", engine: "opencode", label: "OpenCode", lanes: 0, working: 0, share: 0, free: true, state: "up", out_until: null, resets_at: null},
]});

test("21. each engine or model shows its share of delegated lanes, and a free engine that is up or out says so", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel({engines: engineRows()}));
  const keys = [...p.doc.querySelectorAll("#gauges .gauge")].map(g => g.dataset.key);
  for (const k of ["engine-claude-sonnet", "engine-agy", "engine-codex", "engine-opencode"]) assert(keys.includes(k), k + " is missing from " + keys);
  assert.strictEqual(p.doc.querySelectorAll("#gauges svg").length, 7, "three dials plus one per engine");
  for (const k of ["engine-claude-sonnet", "engine-agy", "engine-codex", "engine-opencode"]) {
    const d = dialOf(p, k);
    assert.strictEqual(d.getAttribute("role"), "img");
    assert(d.getAttribute("aria-label").length > 12, k + " has no aria-label");
  }
  assert.strictEqual(p.doc.querySelector('#gauges [data-key="engine-claude-sonnet"] svg .readout').textContent, "60%");
  assert(/6 lanes in 7 days/.test(textOf(p, "engine-claude-sonnet")) && /2 busy on the last reading/.test(textOf(p, "engine-claude-sonnet")), textOf(p, "engine-claude-sonnet"));
  assert(/60 percent of delegated lanes, 6 in 7 days/.test(dialOf(p, "engine-claude-sonnet").getAttribute("aria-label")));
  assert(dialOf(p, "engine-agy").getAttribute("class").split(" ").includes("lit"), "a used engine is lit");
  assert(!/resets /.test(textOf(p, "engine-agy")), "no reset time is shown when none is loaded: " + textOf(p, "engine-agy"));
  assert.strictEqual(p.doc.querySelector('#gauges [data-key="engine-codex"] svg .readout').textContent, "OUT");
  assert(/out until/.test(textOf(p, "engine-codex")) && /out of allowance until/.test(dialOf(p, "engine-codex").getAttribute("aria-label")));
  assert.strictEqual(p.doc.querySelector('#gauges [data-key="engine-opencode"] svg .readout').textContent, "UP");
  assert(/engine up, no lanes in 7 days/.test(textOf(p, "engine-opencode")) && /engine up, no lanes in 7 days/.test(dialOf(p, "engine-opencode").getAttribute("aria-label")));
  assert(!/free allowance untouched|ignored|resets /.test(textOf(p, "engine-opencode")), "must not say free allowance untouched or ignored: " + textOf(p, "engine-opencode"));
  assert(!dialOf(p, "engine-opencode").getAttribute("class").split(" ").includes("lit"), "an up engine with no lanes is dark");
  const withReset = await openPage([working("real-1")], {}, gaugeModel({engines: {window_days: 7, total: 1, rows: [
    {key: "agy", engine: "agy", label: "Gemini (agy)", lanes: 1, working: 0, share: 100, free: true, state: "used", out_until: null, resets_at: NOW + 7200},
  ]}}));
  assert(/resets /.test(textOf(withReset, "engine-agy")), "reset time is shown when loaded: " + textOf(withReset, "engine-agy"));
  const none = await openPage([working("real-1")], {}, gaugeModel());
  const noneKeys = none.doc.querySelectorAll("#gauges .gauge").map(g => g.dataset.key).filter(k => String(k).startsWith("engine-"));
  assert.strictEqual(noneKeys.length, 0, "no engines block, no engine dials, found " + noneKeys);
});

// ---------------------------------------------------------------- the 10 Dec layout review
const heads = p => p.doc.querySelectorAll("#gauges .ghead");
const cardKeys = p => p.doc.querySelectorAll("#gauges .gauge, #gauges .ghead").map(n => n.dataset.key);

test("22. the gauges stand in two labelled groups, Keep low first and Push high second, each with its own members", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel({engines: engineRows()}));
  const hs = heads(p);
  assert.deepStrictEqual(hs.map(h => h.dataset.key), ["head-low", "head-high"]);
  assert(/^Keep low/.test(hs[0].textContent) && /^Push high/.test(hs[1].textContent), hs.map(h => h.textContent));
  const keys = cardKeys(p);
  const at = k => keys.indexOf(k);
  for (const k of ["week-used", "spent-today", "console-key", "engine-claude-sonnet", "Needs you"]) {
    assert(at(k) > at("head-low") && at(k) < at("head-high"), k + " belongs under Keep low: " + keys);
  }
  for (const k of ["engine-agy", "engine-codex", "engine-opencode", "Working now"]) {
    assert(at(k) > at("head-high"), k + " belongs under Push high: " + keys);
  }
});

test("23. each dial shows its value once, in the middle, and nothing beside it repeats it", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel({engines: engineRows()}));
  for (const g of p.doc.querySelectorAll("#gauges .gauge.dial")) {
    assert.strictEqual(g.querySelectorAll(".big").length, 0, g.dataset.key + " repeats its value outside the dial");
    const reads = g.querySelectorAll("svg .readout");
    assert.strictEqual(reads.length, 1, g.dataset.key + " must have one readout");
    const value = reads[0].textContent;
    assert.strictEqual(reads[0].getAttribute("x"), "150", "the readout sits in the middle of the face");
    const outside = [...g.querySelectorAll(".txt")].map(t => t.textContent).join(" ");
    assert(!new RegExp("(^|[^0-9$])" + value.replace(/[$%]/g, "\\$&") + "(?![0-9])").test(outside) || /—|OUT|UP/.test(value),
      g.dataset.key + " says " + value + " again beside the dial: " + outside);
  }
});

test("24. the arc is filled up to the needle and muted beyond it, and which side is good follows the group", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel({engines: engineRows()}));
  const week = dialOf(p, "week-used");
  assert.strictEqual(week.querySelectorAll("path.track").length, 1);
  assert(week.querySelector("path.track").getAttribute("class").split(" ").includes("room"), "keep low: the room left is the green track");
  assert.strictEqual(week.querySelector("path.fill").getAttribute("stroke-dasharray"), "12.00 100", "filled from 0 to the needle at 12");
  const agy = dialOf(p, "engine-agy");
  assert(!agy.querySelector("path.track").getAttribute("class").split(" ").includes("room"), "push high: the unused part is plain muted");
  assert.strictEqual(agy.querySelector("path.fill").getAttribute("stroke-dasharray"), "40.00 100");
  assert.notStrictEqual(week.querySelector("path.fill").getAttribute("stroke"), agy.querySelector("path.fill").getAttribute("stroke"), "the two groups colour their fill differently");
  const hot = await openPage([working("real-1")], {}, gaugeModel({week: {headline: reading("statusline", 90, 60, 1800), crosschecks: [], days_left: 3, projected: 120}}));
  assert.strictEqual(dialOf(hot, "week-used").querySelector("path.fill").getAttribute("stroke"), "#b3261e", "past 85 the used part is red");
  assert(/heading for 120%/.test(textOf(hot, "week-used")));
  assert(!dialOf(p, "console-key").querySelector('path[stroke-dasharray="0 85 15 100"]'), "only a percent dial has the red zone");
  assert.strictEqual(dialOf(p, "week-used").querySelector(".needle").getAttribute("data-angle"), String(-135 + 12 * 2.7), "the needle stands at the value");
});

test("25. a dollar total is read on a scale that holds it, never pinned at the end of 0 to 100", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel({spend: {hub_usd: 26, lanes: [{name: "lane-a", usd: 12}], total_usd: 72, ingested_at: NOW - 30, no_spend: false}}));
  const spent = dialOf(p, "spent-today");
  assert.deepStrictEqual([...spent.querySelectorAll(".ink text")].map(t => t.textContent), ["$0", "$500", "$1000"]);
  assert.strictEqual(spent.querySelector("path.fill").getAttribute("stroke-dasharray"), "7.20 100");
  assert.strictEqual(spent.querySelector(".readout").textContent, "$72");
});

test("26. the page cannot scroll sideways on a phone: a zero minimum on the grid; the seven counts sit on one row on a desktop and in two rows on a phone", () => {
  const css = fs.readFileSync(path.join(SITE, "board.css"), "utf8");
  assert(/#overview\{[^}]*grid-template-columns:minmax\(0,1fr\)/.test(css), "#overview must not use a bare 1fr");
  assert(/#counts\{display:grid;grid-template-columns:repeat\(3,minmax\(0,1fr\)\) 1\.7fr repeat\(3,minmax\(0,1fr\)\)/.test(css), "seven columns, so all seven count tiles sit on one row, the Done tile (fourth) the wide one");
  assert(/@media \(max-width:900px\)\{#counts\{grid-template-columns:repeat\(4,minmax\(0,1fr\)\);grid-auto-flow:dense\}#counts \[data-key="c:done"\]\{grid-column:span 2\}\}/.test(css), "narrow widths: four columns, the Done tile two cells wide, two rows with no gaps");
  assert(/\.ggroup\{[^}]*align-items:start/.test(css), "short cards do not stretch to the tall ones");
  assert(/#gauges\{display:flex;flex-wrap:wrap/.test(css), "the two groups sit side by side on a wide window and stack on a narrow one");
  assert(!/\.gauge\.dial \.big/.test(css), "a dial's value is on the dial");
});

test("27. each group is its own section, Keep low then Push high, so a wide window can set them side by side", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel({engines: engineRows()}));
  const secs = p.doc.querySelectorAll("#gauges .ggroup");
  assert.deepStrictEqual(secs.map(x => x.dataset.key), ["group-low", "group-high"]);
  assert(secs[0].querySelectorAll(".gauge").some(g => g.dataset.key === "week-used"));
  assert(secs[1].querySelectorAll(".gauge").some(g => g.dataset.key === "engine-agy"));
  assert(!secs[0].querySelectorAll(".gauge").some(g => g.dataset.key === "engine-agy"));
  const mutations = p.world.watch(p.doc.getElementById("gauges"));
  await p.timer();
  assert.strictEqual(mutations.length, 0, "an unchanged refresh rebuilt " + mutations.length + " nodes");
});

// ---------------------------------------------------------------- new tests for gauge labels and fresh reset

test("228. a fresh-reset week shows 'too early to project' instead of a projection", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel({
    week: {headline: reading("statusline", 5, 60, 1800), crosschecks: [], days_left: 6, projected: 80, too_early_to_project: true},
  }));
  const week = dialOf(p, "week-used");
  const label = week.getAttribute("aria-label");
  assert(/5 percent/.test(label), label);
  assert(!/heading for/.test(label), "no projection when too early: " + label);
  assert(/too early to project/.test(label), "says too early to project: " + label);
  assert(!week.querySelector(".mark"), "no projection mark drawn when too early");
  const txt = textOf(p, "week-used");
  assert(/too early to project/.test(txt), "sub text says too early to project: " + txt);
});

test("229. each dial's sub text explains what it measures and when it resets", async () => {
  // 23 Dec 2026 16:00 UTC is 11:00 AM Eastern (winter time); the text comes from week.reset_at, not a typed-in hour
  const winter = {headline: reading("statusline", 12, 60, 1800), crosschecks: [], reset_at: 1798041600, days_left: 3, projected: 40};
  const p = await openPage([working("real-1")], {}, gaugeModel({engines: engineRows(), week: winter}));
  // Week used
  const weekSub = p.doc.querySelector('#gauges [data-key="week-used"] .sub').textContent;
  assert(/Measures % of Anthropic weekly token budget used/.test(weekSub), weekSub);
  assert(/Resets Wed,? 11:00 AM Eastern/.test(weekSub), weekSub);
  // Spent today
  const spendSub = p.doc.querySelector('#gauges [data-key="spent-today"] .sub').textContent;
  assert(/Measures \$ spent today across all lanes/.test(spendSub), spendSub);
  assert(/Resets at midnight daily/.test(spendSub), spendSub);
  assert(/of \$1000 on this dial/.test(spendSub), "the spend dial keeps a $1000 full scale on a small day: " + spendSub);
  // Console key
  const consoleSub = p.doc.querySelector('#gauges [data-key="console-key"] .sub').textContent;
  assert(/Measures console API key health/.test(consoleSub), consoleSub);
  assert(/Checked periodically/.test(consoleSub), consoleSub);
  // Engine dials - Claude model (keep low)
  const sonnetSub = p.doc.querySelector('#gauges [data-key="engine-claude-sonnet"] .sub').textContent;
  assert(/Measures share of lanes delegated in the last 7 days/.test(sonnetSub), sonnetSub);
  assert(/rolling 7-day window, it does not reset/i.test(sonnetSub), sonnetSub);
  assert(!/Resets Wed/.test(sonnetSub), "a rolling share has no weekly reset: " + sonnetSub);
  // Engine dials - free engines (push high)
  const agySub = p.doc.querySelector('#gauges [data-key="engine-agy"] .sub').textContent;
  assert(/Measures share of lanes delegated in the last 7 days/.test(agySub), agySub);
  assert(/Resets on the vendor's own clock/.test(agySub), agySub);
  const codexSub = p.doc.querySelector('#gauges [data-key="engine-codex"] .sub').textContent;
  assert(/Resets on the vendor's own clock/.test(codexSub), codexSub);
  const opencodeSub = p.doc.querySelector('#gauges [data-key="engine-opencode"] .sub').textContent;
  assert(/Resets on the vendor's own clock/.test(opencodeSub), opencodeSub);
  // Working now
  const workSub = p.doc.querySelector('#gauges [data-key="Working now"] .sub').textContent;
  assert(/Measures lanes currently working/.test(workSub), workSub);
  assert(/Target is 5\./.test(workSub), workSub);
  assert(/Not a quota/.test(workSub), workSub);
  // Needs you
  const needsSub = p.doc.querySelector('#gauges [data-key="Needs you"] .sub').textContent;
  assert(/Measures questions for Jonathan that have no answer yet/.test(needsSub), needsSub);
  assert(/Target is 3\./.test(needsSub), needsSub);
  assert(/Not a quota/.test(needsSub), needsSub);
});

test("231. the week's reset text follows week.reset_at into summer time, and says so when there is none", async () => {
  // 1 Jul 2026 16:00 UTC is noon Eastern (summer time): the same rule, a different clock hour
  const summer = {headline: reading("statusline", 12, 60, 1800), crosschecks: [], reset_at: 1782921600, days_left: 3, projected: 40};
  const p = await openPage([working("real-1")], {}, gaugeModel({week: summer}));
  const sub = p.doc.querySelector('#gauges [data-key="week-used"] .sub').textContent;
  assert(/Resets Wed,? 12:00 PM Eastern/.test(sub), sub);
  assert(!/11/.test(sub.replace(/[0-9]+ days left/, "")), "no typed-in 11 AM: " + sub);
  const none = {headline: reading("statusline", 12, 60, 1800), crosschecks: [], reset_at: null, days_left: null, projected: null};
  const q = await openPage([working("real-1")], {}, gaugeModel({week: none}));
  const subNone = q.doc.querySelector('#gauges [data-key="week-used"] .sub').textContent;
  assert(/Reset time unknown/.test(subNone), subNone);
});

test("230. the Needs you gauge counts its lanes and the hub hand-off items together", async () => {
  // A guard on behaviour main already had (the count is the number of Needs you cards); it does not prove a change.
  // Create a model with 2 ready lanes and 1 hub hand-off item = 3 needs cards
  const readyLane = (name) => Object.assign(lane(name, "waiting", "READY | may it go live?", 60), {state: "idle", asks: "question"});
  const blockedLane = (name) => Object.assign(blocked(name, 60), {state: "idle"});
  const toJonathan = {next: "May it go live?", who: "Jonathan", link: "", cause: "Other", blocker: "Waiting on a person"};

  const p = await openPage(
    [readyLane("ready-1"), readyLane("ready-2"), working("real-1")],
    {"ready-1": toJonathan, "ready-2": toJonathan},
    gaugeModel({})
  );
  const needsBig = p.doc.querySelector('#gauges [data-key="Needs you"] .big').textContent;
  assert.strictEqual(needsBig, "2 of 3", "shows current count of target: " + needsBig);

  // Add a hub hand-off item (passed as top-level model.needs)
  const p2 = await openPage(
    [readyLane("ready-1"), readyLane("ready-2"), working("real-1")],
    {"ready-1": toJonathan, "ready-2": toJonathan},
    Object.assign({}, gaugeModel({}), {needs: [{n: 1, text: "May the hub hand-off item go?", url: "https://example.test/1"}]})
  );
  const needsBig2 = p2.doc.querySelector('#gauges [data-key="Needs you"] .big').textContent;
  assert.strictEqual(needsBig2, "3 of 3", "numerator includes hub hand-off items: " + needsBig2);

  // Verify the sub text doesn't show them as a fraction of different sets
  const needsSub = p2.doc.querySelector('#gauges [data-key="Needs you"] .sub').textContent;
  assert(/each with its question/.test(needsSub) || /over the limit/.test(needsSub), needsSub);
});

// ---------------------------------------------------------------- the intake: the factory's input, apart from the dials
test("28. the intake says how many openings there are, and how it got the number", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel());
  const box = p.doc.getElementById("opening");
  assert(/4 openings: 6 ready jobs are waiting to fill them/.test(box.textContent), box.textContent);
  assert(/5 slots − 1 busy windows = 4 open; 6 ready jobs waiting \(3 client, 3 non-client\)/.test(box.textContent), box.textContent);
  assert(!/− \d+ ready client jobs?/.test(box.textContent), "ready client jobs no longer reduce the openings: " + box.textContent);
  const full = await openPage([working("real-1")], {}, gaugeModel({}, {opening: 0, ready_client: 4}));
  assert(/^No opening/.test(full.doc.getElementById("opening").textContent), full.doc.getElementById("opening").textContent);
  assert.strictEqual(full.doc.getElementById("opening").dataset.open, "0");
  const over = await openPage([working("real-1")], {}, gaugeModel({}, {working: 6, opening: 0, ready_client: 4}));
  assert(/No opening: 6 windows were busy on the last reading, 1 more than the 5 slots/.test(over.doc.getElementById("opening").textContent), over.doc.getElementById("opening").textContent);
  assert(/5 slots − 6 busy windows = 0 open \(1 over\)/.test(over.doc.getElementById("opening").textContent), over.doc.getElementById("opening").textContent);
  assert(!/6 of the 5/.test(over.doc.getElementById("opening").textContent), "never '6 of the 5'");
  const exact = await openPage([working("real-1")], {}, gaugeModel({}, {working: 5, opening: 0, ready_client: 4}));
  assert(/No opening: all 5 lane slots are in use/.test(exact.doc.getElementById("opening").textContent), exact.doc.getElementById("opening").textContent);
  const many = await openPage([working("real-1")], {}, gaugeModel({}, {working: 0, opening: 5, ready_client: 126}));
  assert(/5 openings/.test(many.doc.getElementById("opening").textContent), many.doc.getElementById("opening").textContent);
  assert(/5 slots − 0 busy windows = 5 open; 129 ready jobs waiting/.test(many.doc.getElementById("opening").textContent), many.doc.getElementById("opening").textContent);
});

test("28a. a board that only just started counting says the change since midnight is not known yet, not a 'first reading 1 min ago'", async () => {
  const young = (extra) => gaugeModel({}, {movement: Object.assign({}, gaugeModel().intake.movement, {change: Object.assign({from: 141, to: 141, delta: 0, since: NOW - 60, midnight: false}, extra)})});
  const p = await openPage([working("real-1")], {}, young());
  const text = p.doc.getElementById("total").querySelector(".tot-change").textContent;
  assert(/^Change since midnight: not known yet\. The board began counting 1 min ago at 141; no change so far$/.test(text), text);
  assert(!/first reading/.test(text));
  const moved = await openPage([working("real-1")], {}, young({to: 138, delta: -3}));
  assert(/at 141; it is now 138 \(down 3\)$/.test(moved.doc.getElementById("total").querySelector(".tot-change").textContent), moved.doc.getElementById("total").querySelector(".tot-change").textContent);
});

test("28b. the In total is tallied on the page: the flags and the sources add up to it, and what finished and how it moved are beside it", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel());
  const box = p.doc.getElementById("total");
  assert.strictEqual(box.hidden, false);
  assert.strictEqual(box.querySelector(".tot-n").textContent, "12");
  assert.strictEqual(box.querySelector(".tot-sum").textContent, "1 P0 + 1 P1 + 8 P2 + 2 P3 + 0 P4 = 12");
  assert.strictEqual(box.querySelector(".tot-src").textContent, "11 Harmonic Egg open issues + 1 Co-op Deck Deck cards no lane is working = 12");
  assert(/^Finished today: 3 \(Harmonic Egg 2 issues closed, Co-op Deck 1 Deck cards completed\)$/.test(box.querySelector(".tot-today").textContent), box.querySelector(".tot-today").textContent);
  assert(/^Finished in the last 7 days: 9 /.test(box.querySelector(".tot-week").textContent), box.querySelector(".tot-week").textContent);
  assert.strictEqual(box.querySelector(".tot-change").textContent, "Total since midnight: 16 → 12, down 4");
  assert(box.querySelector(".tot-change").classList.contains("down"));
  for (const words of ["12 items waiting in In", "Finished today: 3", "down 4"]) assert(box.getAttribute("aria-label").includes(words), "aria-label lacks " + words);
  const none = await openPage([working("real-1")], {}, gaugeModel({}, {movement: Object.assign({}, gaugeModel().intake.movement, {change: null,
    closed: {week_days: 7, today: {total: 0, partial: true, parts: [{key: "harmonic-egg", name: "Harmonic Egg", what: "issues closed", n: null, exact: true}]}, week: {total: 0, partial: true, parts: []}}})}));
  assert(/Harmonic Egg: no reading/.test(none.doc.getElementById("total").querySelector(".tot-today").textContent), "an unread source says so, never zero");
  assert(/no reading yet/.test(none.doc.getElementById("total").querySelector(".tot-change").textContent));
  const old = gaugeModel(); delete old.intake.movement;
  assert.strictEqual((await openPage([working("real-1")], {}, old)).doc.getElementById("total").hidden, true, "a model from before the total hides the line");
});

// ---------------------------------------------------------------- the Out side: finished jobs lead the Done section
const outItemOf = (key, n, ago, today, over) => Object.assign({ref: "Own/Repo#" + n, title: "made-up " + key + " " + n, url: "https://example.test/" + key + "/" + n, at: NOW - ago, today}, over || {});
const outKindOf = (key, label, today, week, items, over) => Object.assign({key, label, today, week, exact: true, items, more: 0}, over || {});
const outBlockOf = (over) => Object.assign({
  kinds: [
    outKindOf("issues", "Issues closed", 3, 55, [outItemOf("i", 3, 600, true), outItemOf("i", 2, 7200, true), outItemOf("i", 1, 200000, false)], {more: 52}),
    outKindOf("prs", "Pull requests merged", 16, 158, [outItemOf("p", 9, 300, true), outItemOf("p", 8, 90000, false)]),
    outKindOf("cards", "Deck cards completed", 1, 2, [{ref: "card 7", title: "made-up card", url: "", at: NOW - 4000, today: true}]),
    outKindOf("drafts", "Client mail sent", 0, 1, [{ref: "", title: "made-up reply", url: "https://mail.google.com/mail/u/0/#all/t1", at: NOW - 100000, today: false}]),
    outKindOf("dated", "Dated items done", 0, 0, []),
  ],
  today_total: 20, week_total: 216, partial: false,
  pile: {days: 7, opened: 148, closed: 55, merged: 158, net: 93}, as_of: NOW - 60, mail_as_of: NOW - 60,
}, over || {});
const done = (n, age) => lane(n, "idle", "DONE | finished", age);
const withOut = (over) => gaugeModel({}, {out: outBlockOf(over)});

test("40. Done leads with finished jobs: each kind has its counts for today and 7 days and lists its items newest first, each with its link", async () => {
  const p = await openPage([done("old-lane", 3600), working("real-1")], {}, withOut());
  const body = p.doc.getElementById("b-done");
  const kinds = body.querySelectorAll(".out-kind");
  assert.deepStrictEqual(kinds.map(k => k.dataset.key), ["issues", "prs", "cards", "drafts", "dated"]);
  const issues = kinds[0];
  assert(/Issues closed\s*3 today · 55 in 7 days/.test(issues.querySelector("h4").textContent), issues.querySelector("h4").textContent);
  assert.deepStrictEqual(issues.querySelectorAll("li.out-item").map(l => l.dataset.key), ["issues:Own/Repo#3", "issues:Own/Repo#2", "issues:Own/Repo#1"]);
  assert.strictEqual(issues.querySelectorAll("a").map(a => a.getAttribute("href"))[0], "https://example.test/i/3");
  assert(/\+52 more/.test(issues.textContent), "a long list says how many more are in the count");
  assert(/16 today · 158 in 7 days/.test(kinds[1].querySelector("h4").textContent));
  const card = kinds[2].querySelector("li.out-item");
  assert(!card.querySelector("a") && /card 7 made-up card/.test(card.textContent), "a Deck card with no link is words, never a dead link");
  assert(/https:\/\/mail\.google\.com/.test(kinds[3].querySelector("a").getAttribute("href")));
  assert(/none in the last 7 days/.test(kinds[4].textContent), "an empty kind says none, with its 0 counts shown");
  assert(kinds[0].getAttribute("aria-label").includes("3 today") && kinds[0].getAttribute("aria-label").includes("55 in 7 days"));
});

test("41. the finished jobs come before the done lanes, and the lane tiles stay below them", async () => {
  const p = await openPage([done("old-lane", 3600)], {}, withOut());
  const keys = p.doc.getElementById("b-done").children.map(c => c.dataset.key);
  assert.deepStrictEqual(keys.slice(0, 2), ["out", "lanes-head"], keys.join(","));
  assert(keys.indexOf("grid") > keys.indexOf("lanes-head"), "the lane grid is below the heading for lanes");
  assert(p.doc.getElementById("b-done").querySelector('[data-key="old-lane"]'), "the lane tile is still drawn");
  assert.strictEqual(p.doc.getElementById("n-done").textContent, "216", "the Done number is jobs, not lanes");
  assert(/finished jobs in the last 7 days \(20 today\)/.test(p.doc.getElementById("h-done").textContent));
  const card = p.doc.querySelectorAll("#counts .count").find(c => c.dataset.key === "c:done");
  assert.strictEqual(card.querySelector("b").textContent, "216");
  assert(/jobs finished in 7 days \(20 today\)/.test(card.querySelector("span").textContent) && /1 lanes done/.test(card.querySelector("span").textContent), card.querySelector("span").textContent);
});

test("42. opened against closed over the same 7 days shows the net and whether the pile shrank", async () => {
  const grew = (await openPage([working("real-1")], {}, withOut())).doc.querySelector("#b-done .out-pile");
  assert(/148 opened, 55 closed: the pile grew by 93/.test(grew.textContent) && /158 pull requests merged/.test(grew.textContent), grew.textContent);
  assert(grew.classList.contains("grew"));
  assert(/148 opened, 55 closed, the pile grew by 93, 158 pull requests merged/.test(grew.getAttribute("aria-label")), grew.getAttribute("aria-label"));
  const shrank = (await openPage([working("real-1")], {}, withOut({pile: {days: 7, opened: 10, closed: 30, merged: 4, net: -20}}))).doc.querySelector("#b-done .out-pile");
  assert(/the pile shrank by 20/.test(shrank.textContent) && shrank.classList.contains("shrank"));
  const none = (await openPage([working("real-1")], {}, withOut({pile: {days: 7, opened: null, closed: 55, merged: null, net: null}}))).doc.querySelector("#b-done .out-pile");
  assert(/no reading/.test(none.textContent) && !/0 opened/.test(none.textContent), "an unread number says no reading, never zero");
});

test("43. a kind the board could not read says no reading, never a 0, and a partial total says so", async () => {
  const model = withOut({partial: true, kinds: outBlockOf().kinds.map(k => k.key === "prs" ? outKindOf("prs", "Pull requests merged", null, null, []) : k)});
  const p = await openPage([working("real-1")], {}, model);
  const prs = p.doc.querySelectorAll("#b-done .out-kind").find(k => k.dataset.key === "prs");
  assert(/no reading/.test(prs.querySelector("h4").textContent) && !/0 today/.test(prs.querySelector("h4").textContent));
  assert(/some kinds still learning or unread/.test(p.doc.querySelector("#b-done .out-head").textContent));
  const young = await openPage([working("real-1")], {}, withOut({kinds: outBlockOf().kinds.map(k => k.key === "cards" ? Object.assign({}, k, {exact: false}) : k)}));
  assert(/Counted from when the board began watching/.test(young.doc.querySelectorAll("#b-done .out-kind").find(k => k.dataset.key === "cards").textContent));
});

test("44. a link that is not https is shown as words; a model from before the Out side keeps the lane wording", async () => {
  const bad = outBlockOf();
  bad.kinds[0].items[0].url = "javascript:alert(1)";
  const p = await openPage([working("real-1")], {}, withOut({kinds: bad.kinds}));
  const first = p.doc.querySelectorAll("#b-done .out-kind")[0].querySelector("li.out-item");
  assert(!first.querySelector("a"), "an unsafe address is never a link");
  const old = await openPage([done("old-lane", 3600)], {}, gaugeModel());
  assert.strictEqual(old.doc.querySelectorAll("#b-done .out").length, 0);
  const card = old.doc.querySelectorAll("#counts .count").find(c => c.dataset.key === "c:done");
  assert(/lanes done, not tickets/.test(card.querySelector("span").textContent));
});

test("28a. the Working gauge names the next jobs that can fill its open slots", async () => {
  const jobs = ["P2 harmonic-egg #12 made-up client job", "P4 claude-commandz #20 made-up tooling job"];
  const p = await openPage([working("real-1")], {}, gaugeModel({}, {next_jobs: jobs}));
  const sub = p.doc.querySelector('#gauges [data-key="Working now"] .sub').textContent;
  assert.match(sub, /4 more could run: P2 harmonic-egg #12 made-up client job; P4 claude-commandz #20 made-up tooling job/);
});

test("29a. a flag whose rows a lane holds says held, not waiting on a person", async () => {
  const m = gaugeModel();
  m.intake.counts.P1 = {all: 13, ready: 0, held: 13};
  const p = await openPage([working("real-1")], {}, m);
  const col = p.doc.querySelectorAll("#flags .fcol")[1];
  assert(/0 ready · 13 held by a lane or a window · 0 waiting on a person/.test(col.textContent), col.textContent);
});

test("29. every flag has its own column with its count, its ready count and its meaning; tickets sit in the column of their flag", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel());
  const cols = p.doc.querySelectorAll("#flags .fcol");
  assert.deepStrictEqual(cols.map(c => c.dataset.key), ["f:P0", "f:P1", "f:P2", "f:P3", "f:P4"]);
  assert(/P0.*1.*outage, data loss or security/.test(cols[0].textContent), cols[0].textContent);
  assert(/2 ready · 6 waiting on a person/.test(cols[2].textContent), cols[2].textContent);
  assert(/none waiting/.test(cols[3].textContent) === false, "P3 has 2 tickets by count");
  assert.strictEqual(cols[0].querySelectorAll(".ticket").length, 1);
  assert.strictEqual(cols[1].querySelectorAll(".ticket").length, 1);
  assert(/P1.*card 7.*made-up dated card.*waiting on someone else.*due in 2 d.*waiting 5 d/.test(cols[1].textContent.replace(/\s+/g, " ")) || /due in 2 d/.test(cols[1].textContent), cols[1].textContent);
  assert.match(cols[0].getAttribute("aria-label"), /P0: 1 ticket, 1 ready/);
});

test("30. a column shows five tickets and a button for the rest; the button shows them all, and a ticket link is https only", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel());
  const col = () => p.doc.querySelector('#flags [data-key="f:P2"]');
  assert.strictEqual(col().querySelectorAll(".ticket").length, 5);
  const more = col().querySelector("button.more");
  assert(more && /show all 8/.test(more.textContent), more && more.textContent);
  more.dispatchEvent(new p.MouseEvent("click", {bubbles: true, cancelable: true}));
  assert.strictEqual(col().querySelectorAll(".ticket").length, 8);
  assert(/show fewer/.test(col().querySelector("button.more").textContent));
  const bad = await openPage([working("real-1")], {}, gaugeModel({}, {tickets: [{id: "x", source: "s", ref: "#9", title: "made-up", url: "javascript:alert(1)", flag: "P2", ready: true, waiting_on: "", age_days: 1, due: "", due_in: null, why: ""}]}));
  assert.strictEqual(bad.doc.querySelector("#flags .ticket .t-title").tagName, "SPAN", "a non-https address is not a link");
  assert.strictEqual(p.doc.querySelector('#flags [data-key="f:P0"] a.t-title').href, "https://example.test/1");
});

const searchFixtures = [
  {source: "GitHub issues", title: "RescueDogs issue fixture", detail: "RaisedPaws", url: "https://example.test/rescuedogs/issue", tip: "RescueDogs issue tooltip"},
  {source: "Lanes", title: "rp-weekly", detail: "RescueDogs · Raised Paws weekly issue review", url: "https://example.test/lanes/rp-weekly", tip: "rp-weekly lane tooltip"},
  {source: "Co-op Deck", title: "Raised Paws card fixture", detail: "Waiting on a person", url: "https://example.test/deck/card/7", tip: "Deck card tooltip"},
  {source: "Hub list", title: "Unrelated fixture", detail: "No matching words", url: "", tip: "Unrelated tooltip"},
];

function searchBox(p) { return p.doc.querySelector('input[type="search"]') || p.doc.getElementById("search"); }
function searchFor(p, text) {
  const input = searchBox(p);
  assert(input, "the page has a search input");
  input.value = text;
  input.dispatchEvent(new p.Event("input", {bubbles: true}));
  return p.doc.getElementById("search-results");
}

test("30a. search normalizes case, spaces and dashes, groups results by source and links every safe URL", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel(), searchFixtures);
  let results = searchFor(p, "rescuedogs");
  assert(results, "search results are under #search-results");
  const issue = results.querySelector('a[href="https://example.test/rescuedogs/issue"]');
  const lane = results.querySelector('a[href="https://example.test/lanes/rp-weekly"]');
  assert(issue && /RescueDogs issue fixture/.test(issue.textContent), "the matching RescueDogs issue is a link");
  assert(lane && /rp-weekly/.test(lane.textContent), "the matching rp-weekly lane is a link");
  const groups = results.querySelectorAll(".search-group");
  assert(groups.length >= 2, "results are split into source groups");
  const groupFor = link => groups.find(group => group.querySelectorAll("a").includes(link));
  const issueGroup = groupFor(issue), laneGroup = groupFor(lane);
  assert(issueGroup && /GitHub issues/.test(issueGroup.textContent), "the issue is in its GitHub issues group");
  assert(laneGroup && /Lanes/.test(laneGroup.textContent), "the lane is in its Lanes group");
  assert.notStrictEqual(issueGroup, laneGroup, "different sources have separate groups");
  const normalize = value => String(value).toLowerCase().replace(/[\s-]+/g, "");
  const matching = (query, item) => normalize([item.source, item.title, item.detail].join(" ")).includes(normalize(query));
  for (const item of searchFixtures.filter(x => x.url && x.url.startsWith("https://") && matching("rescuedogs", x))) {
    assert(results.querySelector('a[href="' + item.url + '"]'), "safe URL is linked: " + item.title);
  }

  results = searchFor(p, "raised paws");
  assert(results.querySelector('a[href="https://example.test/rescuedogs/issue"]'), "space-normalized Raised Paws finds the RaisedPaws issue");
  assert(results.querySelector('a[href="https://example.test/lanes/rp-weekly"]'), "space-normalized Raised Paws finds the rp-weekly lane");
  for (const item of searchFixtures.filter(x => x.url && x.url.startsWith("https://") && matching("raised paws", x))) {
    assert(results.querySelector('a[href="' + item.url + '"]'), "safe URL is linked: " + item.title);
  }
  results = searchFor(p, "RAISED-PAWS");
  assert(results.querySelector('a[href="https://example.test/rescuedogs/issue"]'), "dash- and case-normalized search finds the RaisedPaws issue");
  assert(results.querySelector('a[href="https://example.test/lanes/rp-weekly"]'), "dash- and case-normalized search finds the rp-weekly lane");

  results = searchFor(p, "no-such-queue-item");
  assert.strictEqual(results.querySelectorAll("a").length, 0, "a nonmatching query has no result links");
});

test("30b. tickets, source cards, gauges, Needs you rows and search results show their tip text on focus", async () => {
  const model = gaugeModel({console: {ok: true, status_word: "ok", as_of: NOW - 60, stale: false, tip: "Console gauge tooltip"}}, {
    sources: [
      {key: "deck", name: "Co-op Deck", count: 1, as_of: NOW - 60, age_limit_s: 10800, what: "cards", url: "https://example.test/deck", tip: "Deck source tooltip"},
    ],
    tickets: [
      {id: "deck-2-7", source: "deck", ref: "card 7", title: "Raised Paws ticket fixture", url: "https://example.test/deck/card/7", flag: "P1", ready: false, waiting_on: "Jonathan", age_days: 1, due: "", due_in: null, why: "waiting", tip: "Ticket tooltip"},
    ],
    counts: {P0: {all: 0, ready: 0}, P1: {all: 1, ready: 0}, P2: {all: 0, ready: 0}, P3: {all: 0, ready: 0}, P4: {all: 0, ready: 0}},
    tickets_total: 1,
  });
  const needs = [{n: 1, text: "Which sample finding should go first?", url: "https://example.test/rescuedogs/issue", tip: "Needs you tooltip"}];
  const p = await openPage([working("real-1")], {}, Object.assign({}, model, {needs}), searchFixtures);
  const targetTip = (node, expected) => {
    assert(node, "tooltip target exists: " + expected);
    node.dispatchEvent(new p.Event("focusin", {bubbles: true}));
    assert(!p.doc.getElementById("tip").hidden, "focus shows the tooltip for " + expected);
    assert(p.text("tip").includes(expected), "tooltip contains " + expected + ": " + p.text("tip"));
  };
  const ticket = p.doc.querySelector("#flags .ticket");
  assert(ticket.querySelector('a[href="https://example.test/deck/card/7"]'), "the ticket's safe source URL is linked");
  targetTip(ticket, "Ticket tooltip");

  const source = p.doc.querySelector("#sources .source");
  const sourceLink = source.tagName === "A" ? source : source.querySelector("a");
  assert(sourceLink && sourceLink.href === "https://example.test/deck", "the safe source-card URL is linked");
  targetTip(source, "Deck source tooltip");

  const consoleGauge = p.doc.querySelector('#gauges [data-key="console-key"]');
  targetTip(consoleGauge, "Console gauge tooltip");

  const need = p.doc.querySelector("#needs .need-handoff");
  assert(need.querySelector('a[href="https://example.test/rescuedogs/issue"]'), "the Needs you source URL is linked");
  targetTip(need, "Needs you tooltip");

  searchFor(p, "rescuedogs");
  const result = p.doc.querySelector('#search-results a[href="https://example.test/rescuedogs/issue"]');
  targetTip(result, "RescueDogs issue tooltip");
});

test("31. a refresh with the same intake redraws nothing, and the intake band is hidden when the model has none", async () => {
  const p = await openPage([working("real-1")], {}, gaugeModel());
  await sleep(30);
  await p.timer();
  const mutations = p.world.watch(p.doc.getElementById("intake"));
  await p.timer();
  assert.strictEqual(mutations.length, 0, "identical intake changed " + mutations.length + " nodes");
  const model = gaugeModel();
  delete model.intake;
  const none = await openPage([working("real-1")], {}, model);
  assert.strictEqual(none.doc.getElementById("intake").hidden, true);
});

// ---------------------------------------------------------------- the links a card carries
test("32. a card carries every link its work needs as labelled chips; a step for Jonathan puts them first; only safe addresses draw", async () => {
  const waiting = (n, line) => Object.assign(lane(n, "waiting", line, 600), {state: "idle"});
  const p = await openPage([waiting("accel", "STEP-FOR-JONATHAN | new PDF /x/deck.pdf and the form"), working("real-1"), blocked("beta", 600)]);
  p.files["data/about.json"] = JSON.stringify({lanes: {
    accel: {line1: [["STEP-FOR-JONATHAN | new PDF "], ["deck.pdf", "data/files/accel/deck.pdf"], [" and the form"]], report: "data/files/accel/report.md",
      files: [{name: "deck.pdf", url: "data/files/accel/deck.pdf"}],
      links: [{kind: "file", label: "deck.pdf", url: "data/files/accel/deck.pdf"},
              {kind: "page", label: "base44.com/form", url: "https://base44.com/form"},
              {kind: "draft", label: "draft r1880295…", url: "https://mail.google.com/mail/u/0/#all/1a25"},
              {kind: "pr", label: "PR 85", url: "https://github.com/Own/Repo/pull/85"},
              {kind: "page", label: "evil", url: "javascript:alert(1)"},
              {kind: "page", label: "elsewhere", url: "http://localhost:8421/data/model.json"},
              {kind: "page", label: "<b>dup</b>", url: "https://base44.com/form"}]},
    beta: {line1: [["BLOCKED | beta needs something"]], report: "data/files/beta/report.md", files: [], links: [{kind: "pr", label: "PR 9", url: "https://github.com/Own/Repo/pull/9"}]},
  }});
  await p.timer();
  p.kind("Without a question");
  const step = p.tile("#needs", "accel");
  assert(step, "the step card is under Needs you");
  const chips = step.querySelectorAll(".links a");
  assert.deepStrictEqual(chips.map(a => a.textContent), ["deck.pdf", "base44.com/form", "draft r1880295…", "PR 85", "report.md"], "every safe link once, then the report");
  assert(chips.every(a => a.target === "_blank" && /noopener/.test(a.rel)), "each opens in a new tab");
  assert(chips[0].className.includes("lk-file") && chips[2].className.includes("lk-draft") && chips[3].className.includes("lk-pr"), "each is labelled by kind");
  const kids = step.childNodes.map(c => c.className || c.tagName);
  assert(kids.indexOf(kids.find(k => /links/.test(k))) < kids.indexOf(kids.find(k => /^line/.test(k))), "a step card shows its links before its line: " + kids.join(","));
  const beta = p.tile("#b-blocked", "beta");
  const bk = beta.childNodes.map(c => c.className || c.tagName);
  assert(bk.indexOf(bk.find(k => /^line/.test(k))) < bk.indexOf(bk.find(k => /links/.test(k))), "another card shows its links after its line: " + bk.join(","));
  assert.strictEqual(beta.querySelectorAll(".links a")[0].textContent, "PR 9");
});

// ---------------------------------------------------------------- the check-engine light (Jonathan, 11 Dec 2026)
test("33. a BLOCKED lane with a window flashes a lamp on its card and in the header; the lamp goes out with the BLOCKED word", async () => {
  const p = await openPage([blocked("beta", 600), working("real-1")]);
  const tile = p.tile("#b-blocked", "beta");
  const lamp = tile.querySelector(".lamp");
  assert(lamp && lamp.className.includes("lamp-lit"), "a lit lamp on the card: " + tile.outerHTML.slice(0, 300));
  assert(/BLOCKED/.test(lamp.textContent), "the lamp says so in words, not colour alone");
  assert(!p.tile("#b-working", "real-1") || !p.tile("#b-working", "real-1").querySelector(".lamp"), "no lamp on a lane that is not blocked");
  const head = p.doc.getElementById("engine");
  assert(head.className.includes("lit"), "the header light is lit: " + head.className);
  assert.strictEqual(p.text("engine-n"), "1");
  assert(/1 blocked/.test(p.doc.title) || /\(1 blocked\)/.test(p.doc.title || p.w.document.title || ""), "the tab title carries the count");
  // line 1 stops being BLOCKED: the lamp and the header light go out
  p.setData([Object.assign(blocked("beta", 600), {report_line1: "QUEUE EMPTY | done", group: "idle"}), working("real-1")]);
  await p.timer();
  const after = p.doc.querySelectorAll(".tile").find(t => t.dataset.key === "beta");
  assert(!after || !after.querySelector(".lamp"), "the card's lamp is gone");
  assert(p.doc.getElementById("engine").className.includes("off"), "the header light is dark");
  assert.strictEqual(p.text("engine-n"), "0");
});

test("34. a BLOCKED lane with no window shows a dim lamp, not a flashing one; a busy lane with an old BLOCKED line 1 still flashes", async () => {
  const noWin = Object.assign(blocked("coop-deck-weekly-1208", 600), {state: "no window"});
  const p = await openPage([noWin]);
  const lamp = p.tile("#b-blocked", "coop-deck-weekly-1208").querySelector(".lamp");
  assert(lamp.className.includes("lamp-dim") && !lamp.className.includes("lamp-lit"), lamp.className);
  assert(/blocked, no window/.test(lamp.textContent), lamp.textContent);
  assert(p.doc.getElementById("engine").className.includes("dim"), "the header light is dim, not flashing");
  const stale = Object.assign(lane("busy-1", "working", "BLOCKED | an old line", 600), {state: "working"});
  const q = await openPage([stale]);
  const t = q.doc.querySelectorAll(".tile").find(x => x.dataset.key === "busy-1");
  assert(t.querySelector(".lamp-lit"), "the lamp follows line 1: a busy lane with BLOCKED on line 1 is Blocked and flashes");
  assert(q.tile("#b-blocked", "busy-1"), "it sits under Blocked, not Working (issue 227)");
  // older than a week is history, not a request
  const old = await openPage([blocked("ancient", 9 * 86400)]);
  assert(!old.doc.querySelectorAll(".tile").some(x => x.querySelector(".lamp")), "no lamp on a BLOCKED line over 7 days old");
});

test("35. client and co-op lanes sort first among the blocked ones, and the header counts them", async () => {
  const rows = [blocked("zzz-internal", 5000), Object.assign(blocked("coop-mine", 100), {repo: "CD"}), blocked("aaa-internal", 9000)];
  const p = await openPage(rows);
  const order = p.doc.querySelectorAll("#b-blocked .tile").map(t => t.dataset.key);
  assert.strictEqual(order[0], "coop-mine", order.join(","));
  assert(/1 client/.test(p.text("engine-t")), p.text("engine-t"));
});

test("36. the flash is under 3 a second and a steady red under prefers-reduced-motion", () => {
  const css = fs.readFileSync(path.join(SITE, "board.css"), "utf8");
  const kf = /@keyframes check-engine\{([^}]*\{[^}]*\})*[^}]*\}/.exec(css);
  assert(kf, "the check-engine keyframes exist");
  const anim = /\.lamp-lit i\{animation:check-engine ([\d.]+)s/.exec(css);
  assert(anim, "the lamp uses the keyframes");
  const flashesPerSecond = 1 / Number(anim[1]);
  assert(flashesPerSecond < 3, "flashes per second " + flashesPerSecond);
  const header = /\.engine\.lit \.bulb\{animation:check-engine ([\d.]+)s/.exec(css);
  assert(header && 1 / Number(header[1]) < 3, "the header light flashes under 3 a second");
  const reduced = /@media \(prefers-reduced-motion:reduce\)\{[^}]*\.lamp-lit i[^}]*animation:none/.exec(css);
  assert(reduced, "reduced motion turns the flash off and the lamp stays a lit, steady red");
  assert(/\.lamp i,\.engine \.bulb\{[^}]*background:#ff2a2f/.test(css), "the lit bulb is red");
});

test("37. a card sits by the first word of its report line 1: DONE and SUPERSEDED to Done, FAILED run to Past runs, only BLOCKED in Blocked", async () => {
  const run = (n, line, state) => Object.assign(lane(n, "failed", line, 3600), {state, engine: "opencode"});
  const p = await openPage([
    blocked("really-blocked", 3600),
    run("done-but-exit1", "DONE 1:00 PM | shipped, exit code was odd", "exit1"),
    run("superseded-run", "SUPERSEDED 2:00 PM | relaunched as another lane", "exit75"),
    run("failed-run", "FAILED 3:00 PM | model refused", "exit3"),
    run("no-line-run", "", "exit1"),
    working("real-1")]);
  assert.deepStrictEqual(p.keysIn("#b-blocked"), ["really-blocked"], "Blocked holds only the BLOCKED line: " + p.keysIn("#b-blocked"));
  assert.deepStrictEqual(p.keysIn("#b-done"), ["done-but-exit1", "superseded-run"], "DONE and SUPERSEDED are in Done: " + p.keysIn("#b-done"));
  assert.deepStrictEqual(p.keysIn("#b-past"), ["failed-run", "no-line-run"], "failed one-shot runs are Past runs: " + p.keysIn("#b-past"));
  assert.strictEqual(p.count("blocked"), 1);
  assert.strictEqual(p.count("done"), 2);
  assert.strictEqual(p.count("past"), 2);
});

test("38. PARKED has its own group with its wake date, and does not flash", async () => {
  const at = new Date(2027, 0, 1, 12).getTime();
  const fresh = row => Object.assign(row, {report_time: at / 1000 - 3600});
  const parked = (n, line) => fresh(Object.assign(lane(n, "failed", line, 0), {state: "exit1", engine: "local"}));
  const p = await openPage([fresh(blocked("alpha", 0)), parked("sleeper", "PARKED 9:00 AM | until Wed 9 Dec 11 AM reset | waiting on a card"), parked("no-date", "PARKED 9:00 AM | waiting on workspace 144"), fresh(working("real-1"))], {}, {}, [], at);
  assert.deepStrictEqual(p.keysIn("#b-parked"), ["no-date", "sleeper"], "Parked lists both: " + p.keysIn("#b-parked"));
  assert.strictEqual(p.count("parked"), 2, "the Parked count");
  const t = p.tile("#b-parked", "sleeper");
  assert(/Wakes/.test(t.textContent) && /Wed 9 Dec 11 AM reset/.test(t.textContent), "the card shows the wake date: " + t.textContent);
  assert(/date has passed/.test(t.textContent), "a wake date in the past is flagged");
  assert(/the line gives no date/.test(p.tile("#b-parked", "no-date").textContent), "a PARKED line with no date says so");
  assert.strictEqual(p.tile("#b-blocked", "sleeper"), undefined, "a parked lane is not in Blocked");
  assert(!t.querySelector(".lamp"), "a parked card has no lamp");
  assert(/\(1 blocked\)/.test(p.doc.title) || /1 blocked/.test(p.doc.title), "only the BLOCKED lane is counted in the title: " + p.doc.title);
});

test("38b. a wake date with no year takes the year that makes sense on the day it is read", async () => {
  // [read on (year, month index, day), the words after "until", passed]
  const cases = [
    [[2027, 0, 1], "9 Dec", true],                  // last year
    [[2027, 0, 1], "Wed 9 Dec 11 AM reset", true],
    [[2026, 11, 30], "5 Jan", false],               // next year
    [[2026, 11, 30], "Tue 5 Jan 9 AM", false],
    [[2026, 5, 15], "10 Jun", true],                // this year, behind
    [[2026, 5, 15], "20 Jun", false],               // this year, ahead
    [[2026, 5, 15], "15 Jun 11 AM", true],          // the clock still counts
    [[2026, 5, 15], "15 Jun 1 PM", false],
    [[2027, 0, 1], "Thu 9 Dec", false],             // the weekday says 2027, though 2026 is nearer
    [[2027, 0, 1], "Tuesday, 9 Dec", true],         // 2025
    [[2027, 0, 1], "Mon 9 Dec", true],              // no year of the three has it: the nearest
    [[2027, 0, 1], "9 Dec 2027", false],            // a written year wins
    [[2026, 5, 15], "9 Dec 2025 11 AM", true],
    [[2027, 2, 1], "29 Feb", false],                // only 2028 has it: never read as 1 March
    [[2028, 2, 2], "29 Feb", true],
  ];
  for (const [[y, mo, d], words, passed] of cases) {
    const at = new Date(y, mo, d, 12).getTime();
    const p = await openPage([], {}, {}, [], at);
    const got = p.w.wakeOf({report_line1: "PARKED until " + words + " | waiting"});
    assert.deepStrictEqual([got.text, got.passed], [words, passed], words + " read on " + new Date(at).toDateString());
  }
});

test("39. a lane whose line 1 says WORKING goes to Working only when a process of it is alive (the builder's live flag)", async () => {
  const stoppedWorking = live => Object.assign(lane("gauges", "failed", "WORKING 3:00 PM | building", 600), {state: "stopped", stopped_since: NOW - 86400, live});
  const yes = await openPage([blocked("alpha", 3600), stoppedWorking(true)]);
  assert(yes.tile("#b-working", "gauges"), "a live process puts it under Working");
  assert.strictEqual(yes.tile("#b-blocked", "gauges"), undefined, "and not under Blocked");
  const no = await openPage([blocked("alpha", 3600), stoppedWorking(false)]);
  assert.strictEqual(no.tile("#b-working", "gauges"), undefined, "no live process: not Working");
});

test("40. a second machine shows as a strip of chips, and its lanes carry its name", async () => {
  const far = Object.assign(working("tower-lane"), {machine: "NCC-74656"});
  const mine = Object.assign(working("mine"), {machine: "TEST"});
  const machines = [
    {name: "TEST", this: true, state: "this", lanes: 1, working: 1, waiting: 0, failed: 0},
    {name: "NCC-74656", this: false, state: "fresh", lanes: 1, working: 1, waiting: 0, failed: 0, list_age: 120},
  ];
  const p = await openPage([mine, far], {}, {machines});
  const strip = p.doc.getElementById("machines");
  assert.strictEqual(strip.hidden, false, "two machines: the strip shows");
  const chips = strip.querySelectorAll(".machine-chip");
  assert.deepStrictEqual(chips.map(c => c.dataset.key), ["TEST", "NCC-74656"]);
  assert(/1 lane · 1 working/.test(chips[0].textContent), "this machine's chip: " + chips[0].textContent);
  assert(/list 2m/.test(chips[1].textContent.replace(/\s+/g, " ")) || /list/.test(chips[1].textContent), "the other chip says how fresh its list is: " + chips[1].textContent);
  assert(p.tile("#b-working", "tower-lane").classList.contains("far"), "a tower lane tile is marked far");
  assert(/NCC-74656/.test(p.tile("#b-working", "tower-lane").textContent), "and names its machine");
  assert(!p.tile("#b-working", "mine").classList.contains("far"), "this machine's own lane is not marked");
  assert(/TEST/.test(p.tile("#b-working", "mine").querySelector(".meta").textContent), "and this machine's own lane names its machine too (issue 227)");
});

test("41. a heartbeat-only tower says so and never reads as zero lanes; one machine hides the strip", async () => {
  const machines = [
    {name: "TEST", this: true, state: "this", lanes: 0, working: 0, waiting: 0, failed: 0},
    {name: "NCC-74656", this: false, state: "heartbeat", lanes: 0, working: 0, waiting: 0, failed: 0, heartbeat_lanes: 2, heartbeat_age: 600},
  ];
  const p = await openPage([working("mine")], {}, {machines});
  const chip = p.doc.querySelectorAll("#machines .machine-chip")[1];
  assert(/up, 2 lanes by its heartbeat/.test(chip.textContent) && /no lane list yet/.test(chip.textContent), chip.textContent);
  assert(!/\b0 lanes\b/.test(chip.textContent), "never shown as 0");
  const alone = await openPage([working("mine")], {}, {machines: [machines[0]]});
  assert.strictEqual(alone.doc.getElementById("machines").hidden, true, "one machine: no strip");
  const none = await openPage([working("mine")]);
  assert.strictEqual(none.doc.getElementById("machines").hidden, true, "an old model without machines: no strip");
});

test("17. the Blocked card says its total, yesterday, the change and the older ones, with a line; PARKED stays out of the count", async () => {
  const day = 86400;
  const trend = {blocked: {now: 2, yesterday: 4, since: NOW - 2 * day, exact: true, delta: -2, line: [5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 4, 4, 2]},
                 waiting: {now: 0, yesterday: 0, since: NOW - 2 * day, exact: true, delta: 0, line: [0, 0, 0]}};
  const p = await openPage([blocked("alpha", 3600), blocked("beta", 7200), lane("old", "failed", "BLOCKED | stuck since last month", 20 * day),
                            lane("sleeper", "idle", "PARKED until Wed 16 Dec | Takes it: the hub", 3600)], {}, {trend});
  assert.strictEqual(p.count("blocked"), 2, "PARKED and the old block are not in the Blocked number");
  const card = p.doc.querySelector('#counts [data-key="c:blocked"]');
  const words = card.querySelector(".trend").textContent;
  assert(/Blocked 2, yesterday 4, down 2/.test(words), words);
  assert(/plus 1 older/.test(words), words);
  assert(card.querySelector(".spark polyline"), "the 14-day line is drawn");
  assert(/need you/.test(p.doc.querySelector('#counts [data-key="c:needs"]').textContent), "the other card still draws");
  const flat = await openPage([blocked("alpha", 3600)], {}, {trend: {blocked: {now: 1, yesterday: 1, since: NOW - 2 * day, exact: true, delta: 0, line: [1, 1]}}});
  assert(/Blocked 1, yesterday 1, unchanged/.test(flat.doc.querySelector('#counts [data-key="c:blocked"] .trend').textContent));
  const none = await openPage([blocked("alpha", 3600)]);
  assert.strictEqual(none.doc.querySelector('#counts [data-key="c:blocked"] .trend'), null, "no trend data, no trend line");
});

test("227. every card names its machine, a BLOCKED line 1 is never under Working, and a dead lane is not Working", async () => {
  const mine = Object.assign(working("mine-a"), {machine: "TEST"});
  const far = Object.assign(working("far-a"), {machine: "NCC-74656"});
  const stuck = Object.assign(lane("far-stuck", "working", "BLOCKED | the guard refused it", 600), {machine: "NCC-74656", state: "working"});
  const mineBlocked = Object.assign(blocked("mine-stuck", 600), {machine: "TEST"});
  // a lane whose line 1 says WORKING, old, with no live process of its own: the builder sets group idle and live false
  const dead = Object.assign(lane("long-dead", "idle", "WORKING", 17 * 86400), {machine: "TEST", live: false, state: "done"});
  const p = await openPage([mine, far, stuck, mineBlocked, dead]);
  const names = sel => p.doc.querySelectorAll(sel + " .tile").map(t => t.dataset.key).sort();
  assert.deepStrictEqual(names("#b-working"), ["far-a", "mine-a"], "only the two live lanes are under Working");
  assert.deepStrictEqual(names("#b-blocked"), ["far-stuck", "mine-stuck"], "both BLOCKED lanes are under Blocked, on either machine");
  for (const [sec, key, mach] of [["#b-working", "mine-a", "TEST"], ["#b-working", "far-a", "NCC-74656"], ["#b-blocked", "far-stuck", "NCC-74656"], ["#b-blocked", "mine-stuck", "TEST"]]) {
    const meta = p.tile(sec, key).querySelector(".meta").textContent;
    assert(meta.includes(mach), key + " names its machine " + mach + ": " + meta);
  }
  assert(!p.doc.querySelectorAll(".tile").some(t => t.dataset.key === "long-dead"), "the dead lane is not drawn as a tile at all");
});

// ---------------------------------------------------------------- items that wait: links, files, copying, answers (ask.js, asks.js)
const KNOWN = " About: The made-up club asked for it. Changes: The page: old -> new Pick: Yes Why: the club asked for it twice";
const ITEMS = [
  {n: 1, text: "Ask: Should I merge the made-up ferry page? Yes does: merges it and the staging copy updates No does: leaves it" + KNOWN + " Link: https://example.test/a/very/long/path/that-goes-on/index.html?x=1", url: "https://example.test/a/very/long/path/that-goes-on/index.html?x=1"},
  {n: 2, text: "Ask: Should I send the made-up quote to the printer?" + KNOWN},
  {n: 3, text: "Sign back in to the made-up mail: run `claude auth login`, and read kite-notes.md."},
  {n: 4, text: "Rest"},
];
// an office in memory: answers are kept by item, as the real one does
function office(p) {
  const o = {answers: {}, posts: [], working: [], windows: [], doing: undefined, more: {}, prompt: () => Object.keys(o.answers).map(k => k + ": " + o.answers[k].answer).join("\n")};
  const body = () => {
    const items = {};
    for (const i of ITEMS) { const k = "hand-off " + i.n; items[k] = {print: "p" + i.n, ...(o.old ? {} : {no: 100 + i.n}), ...(o.answers[k] ? {saved: o.answers[k]} : {})}; }
    const next = Object.values(o.answers).filter(a => a.state === "saved" && !a.held), typed = next.filter(a => a.act === "needs your typed yes");
    return {on: true, token: "t", ...o.more, items: {...items, ...(o.more.items || {})}, next, ...(o.old ? {} : {held: Object.values(o.answers).filter(a => a.held).length, typed: typed.length ? "yes to " + typed.map(a => a.no).join(" and ") : ""}), prompt: o.prompt()};
  };
  const reply = (v, status) => ({ok: !status || status < 400, status: status || 200, json: async () => v});
  p.office = async (url, opts) => {
    if (url === "/api/atwork") return reply({lanes: o.working, windows: o.windows, asks: o.asks, doing: o.doing});
    if (url.startsWith("/api/file")) return reply({name: "L/kites/kite-notes.md", text: "made-up notes", cut: false});
    if (opts.method === "POST") {
      const b = JSON.parse(opts.body);
      o.posts.push({...b, token: opts.headers["X-Office-Token"]});
      if (b.send) for (const a of Object.values(o.answers)) { if (a.held) { delete a.held; a.sent = "2027-01-01T12:05:00Z"; } }
      else if (b.key === null) delete o.answers[b.id];
      else o.answers[b.id] = {id: "a1", answer: b.key === "yes" ? "Yes" : "No", key: b.key, act: b.id === "hand-off 2" && b.key === "yes" ? "needs your typed yes" : "pick", at: "2027-01-01T12:00:00Z", board: "Lane board", state: "saved", why: "", print: b.print, no: 100 + Number(b.id.slice(9)), ...(b.hold && !o.old ? {held: true} : {})};
    }
    return reply(body());
  };
  return o;
}
const card = (p, n) => p.doc.querySelectorAll("#needs .need-handoff").find(t => t.dataset.key === "handoff:" + n);
const btn = (p, n, text) => card(p, n).querySelectorAll("button").find(b => b.textContent === text);
const click = (p, b) => b.dispatchEvent(new p.Event("click", {bubbles: true}));
/** The one button under his answers. */
const sendAll = async p => {
  click(p, p.doc.querySelectorAll("#need-send button").find(b => /^Send all my answers/.test(b.textContent)));
  await until(() => /\d sent, /.test(p.text("need-send")), "sent");
};
const openItems = async () => {
  const p = await openPage([working("real-1")], {}, {needs: ITEMS});
  const o = office(p);
  await p.timer();
  await until(() => btn(p, 1, "Yes"), "the office's answers");
  return [p, o];
};

test("41. an item's addresses are short working links, its commands have a copy box, and its words stay", async () => {
  const p = await openPage([working("real-1")], {}, {needs: ITEMS});
  const a = card(p, 1).querySelector("a");
  assert.strictEqual(a.href, ITEMS[0].url);
  assert(a.textContent.length < 60 && !/index/.test(a.textContent), "a short name: " + a.textContent);
  assert(card(p, 1).textContent.includes("Should I merge the made-up ferry page?"));
  assert(card(p, 3).querySelectorAll("pre").some(x => x.textContent === "claude auth login"), "the command is in a box of its own");
  await until(() => /does not answer/.test(card(p, 1).textContent), "the card says why there are no buttons");
  assert(!btn(p, 1, "Yes"), "no buttons without the office");
});

test("42. Yes is saved by the office, leaves the one number at once, and can be taken back", async () => {
  const [p, o] = await openItems();
  const before = p.count("needs");
  click(p, btn(p, 1, "Yes"));
  await until(() => /Kept: Yes.*Not sent yet/.test(p.text("need-kinds")), "the answer above the list");
  assert.deepStrictEqual(o.posts[0], {id: "hand-off 1", print: "p1", key: "yes", sure: false, hold: true, token: "t"});
  assert(!card(p, 1), "the card left the list of what needs him");
  assert.strictEqual(p.count("needs"), before - 1);
  assert(new RegExp("^" + (before - 1) + " of ").test(p.doc.querySelector('#gauges [data-key="Needs you"] .big').textContent), "the gauge says the same number");
  p.kind("Answered");
  assert(/Your answer: Yes/.test(card(p, 1).textContent));
  assert(/Not sent yet/.test(card(p, 1).textContent) && p.doc.getElementById("next-prompt").hidden, "it waits for his Send");
  await sendAll(p);
  assert(/isn't picking answers up: copy the one by hand/.test(p.text("next-prompt")), "the block to paste is only the fallback: " + p.text("next-prompt"));
  click(p, btn(p, 1, "Take it back"));
  await until(() => p.count("needs") === before, "it needs him again");
  p.kind("Needs you");
  assert(btn(p, 1, "Yes"), "the buttons are back");
  assert(p.doc.getElementById("next-prompt").hidden, "no prompt block without answers");
});

test("43. what sends says before the press that it needs his typed yes too, takes a second press, and does not look finished after it", async () => {
  const [p, o] = await openItems();
  assert(/also needs your typed yes/.test(card(p, 2).textContent), "said before the press");
  click(p, btn(p, 2, "Yes"));
  assert.strictEqual(o.posts.length, 0, "the first press saves nothing");
  click(p, btn(p, 2, "Leave it"));
  assert.strictEqual(o.posts.length, 0);
  click(p, btn(p, 2, "Yes"));
  click(p, btn(p, 2, "Save: Yes"));
  await until(() => /Kept: Yes/.test(p.text("need-kinds")), "kept");
  await sendAll(p);
  assert.strictEqual(o.posts[0].sure, true);
  p.kind("Answered");
  assert(/still needs your typed yes\. NX-01 asks for it in its own window/.test(card(p, 2).textContent), card(p, 2).textContent);
  assert(card(p, 2).querySelector(".ask-said").className.includes("typed"));
  assert.strictEqual(p.doc.querySelector("#need-send pre").textContent, "yes to 102", "the one short line to type, with its copy box");
});

test("44. a sign-in has no Yes and No, every item has a box for words, and a file opens in place", async () => {
  const [p] = await openItems();
  assert(!btn(p, 3, "Yes") && !btn(p, 3, "No") && btn(p, 3, "I did this"));
  assert(!card(p, 4), "what asks nothing is not among what needs him");
  p.kind("Without a question");
  assert(/NX-01 hasn't said what it needs from you/.test(card(p, 4).querySelector(".ask-q").textContent));
  assert(!btn(p, 4, "Yes") && !btn(p, 4, "I already answered this") && card(p, 4).querySelector("textarea") && btn(p, 4, "Send it back to NX-01: say what you need from me"));
  p.kind("Needs you");
  for (const n of [1, 2, 3]) assert(card(p, n).querySelector("textarea"), "a box for words on " + n);
  click(p, btn(p, 3, "Open kite-notes.md"));
  await until(() => /made-up notes/.test(card(p, 3).textContent), "the file");
  click(p, btn(p, 3, "Close kite-notes.md"));
  assert(!/made-up notes/.test(card(p, 3).textContent));
});

test("44a. one item that asks two things becomes two, each with its own buttons, and the change is only something to look at", async () => {
  const text = "Made-up pull request 88 (map tiles): may its updates change four settings? People notice nothing. Also his yes to remove the throwaway folder ~/made-up/tiles--upcheck.";
  const p = await openPage([working("real-1")], {}, {needs: [{n: 5, text, url: "https://example.test/made-up/pull/88"}]});
  const o = office(p), ask = p.office;
  // the office read the file of each half; the board shows what it found
  const half = question => ({files: ["report.md"], ask: p.w.LaneAsk.judge(p.w.LaneAsk.read({text: question, url: "https://example.test/made-up/pull/88", card: {question, about: "The made-up tiles stop in March.", changes: ["Tile size: 256 -> 512", "Cache: 1 day -> 7 days"], pick: "Yes.", why: "It is faster."}}))});
  p.office = async (url, opts) => {
    const res = await ask(url, opts), v = await res.json();
    v.asks = {"hand-off 5": half("May the made-up map tiles change two settings?"), "hand-off 5 part 2": half("May the made-up throwaway folder go?")};
    if (v.items) for (const k of ["hand-off 5", "hand-off 5 part 2"]) v.items[k] = {print: k, ...(o.answers[k] ? {saved: o.answers[k]} : {})};
    return {...res, json: async () => v};
  };
  await p.timer();
  await until(() => btn(p, 5, "Yes"), "the buttons");
  assert.deepStrictEqual(card(p, 5).querySelectorAll(".ask-q").map(x => x.textContent), ["1. May the made-up map tiles change two settings?", "2. May the made-up throwaway folder go?"], "each question is its own headline");
  assert(card(p, 5).querySelectorAll("a").some(a => a.textContent === "The change, pull request 88"));
  const turn = card(p, 5).querySelectorAll("table.ask-turn tr").map(r => r.childNodes.map(c => c.textContent).join("|"));
  assert.deepStrictEqual(turn.slice(0, 3), ["What|Before|After", "Tile size|256|512", "Cache|1 day|7 days"], "each setting by name, before and after");
  const no = card(p, 5).querySelectorAll("button").filter(b => b.textContent === "No");
  assert.strictEqual(no.length, 2);
  click(p, no[1]);
  await until(() => o.posts.length, "the press");
  assert.strictEqual(o.posts[0].id, "hand-off 5 part 2");
  await until(() => /Your answer: No/.test(card(p, 5).textContent), "one of two is answered: the card stays");
});

test("44b. an item that does not say what it needs can be sent back with one press", async () => {
  const [p, o] = await openItems();
  p.kind("Without a question");
  click(p, btn(p, 4, "Send it back to NX-01: say what you need from me"));
  await until(() => o.posts.length, "the press");
  assert.deepStrictEqual([o.posts[0].id, o.posts[0].key, o.posts[0].sure], ["hand-off 4", "back", false]);
});

test("44c. his own words are saved letter for letter, by themselves or with a press, and a redraw does not lose them", async () => {
  const [p, o] = await openItems();
  const write = (n, t) => { const a = card(p, n).querySelector("textarea"); a.value = t; a.dispatchEvent(new p.Event("input", {bubbles: true})); };
  write(1, "Yes, but \"keep\" the old one.\nUntil Friday ");
  assert(btn(p, 1, "Yes, with my words") && btn(p, 1, "Save my words"));
  await p.timer();
  assert.strictEqual(card(p, 1).querySelector("textarea").value, "Yes, but \"keep\" the old one.\nUntil Friday ");
  click(p, btn(p, 1, "Save my words"));
  await until(() => o.posts.length, "the press");
  assert.deepStrictEqual([o.posts[0].key, o.posts[0].words], ["words", "Yes, but \"keep\" the old one.\nUntil Friday "]);
  await until(() => btn(p, 3, "I did this"), "the next ones");
  click(p, btn(p, 3, "I did this"));
  await until(() => o.posts.length === 2, "the press");
  assert.strictEqual(o.posts[1].key, "told");
});

test("44d. which of these: a box for each group, none ticked beforehand, and one Save that names what was ticked", async () => {
  const text = "Ask: Which of these made-up leftovers may go? Risk: delete About: The made-up disk is full. Group: Old maps | 18 GB | Nothing | Delete them, they are copies Group: Photos | 6 GB | The only copy | Keep them";
  const p = await openPage([working("real-1")], {}, {needs: [{n: 1, text}]});
  const o = office(p);
  await p.timer();
  await until(() => btn(p, 1, "Save: none of them"), "the boxes");
  const boxes = () => card(p, 1).querySelectorAll("input");
  assert.deepStrictEqual(boxes().map(b => b.getAttribute("checked")), [null, null]);
  assert(/Old maps18 GBWhat you'd lose: NothingNX-01 recommends: Delete them, they are copies/.test(card(p, 1).textContent), card(p, 1).textContent);
  boxes()[0].dispatchEvent(new p.Event("change", {bubbles: true}));
  click(p, btn(p, 1, "Save: Old maps"));
  assert.strictEqual(o.posts.length, 0, "deleting takes the second press");
  click(p, btn(p, 1, "Save: Old maps"));
  await until(() => o.posts.length, "the press");
  assert.deepStrictEqual([o.posts[0].key, o.posts[0].ticks, o.posts[0].sure], ["ticks", [0], true]);
});

test("45. an answer pressed on the other board shows after the next read, with where it is and its record", async () => {
  const [p, o] = await openItems();
  o.answers["hand-off 1"] = {id: "a9", answer: "No", key: "no", act: "pick", at: "2027-01-01T12:00:00Z", markAt: "2027-01-01T12:01:00Z", link: "https://github.com/made-up/board/issues/1#issuecomment-1", board: "3D office", state: "picked up", why: "", print: "p1"};
  await p.timer();
  await until(() => !card(p, 1), "it no longer needs him");
  p.kind("Answered");
  assert(/Your answer: No/.test(card(p, 1).textContent) && /NX-01 has it, /.test(card(p, 1).textContent) && !btn(p, 1, "Yes"), "and it can no longer be changed");
  assert(card(p, 1).querySelector('a[href="https://github.com/made-up/board/issues/1#issuecomment-1"]'), "the record is one press away");
});

test("45a. every open question on one page: each answer is kept, one button sends them all, and the keys work", async () => {
  const [p, o] = await openItems();
  const top = text => p.doc.querySelectorAll("#need-kinds button").find(b => b.textContent.startsWith(text));
  const ones = () => p.doc.querySelectorAll("#needs .ask-one"), in1 = (n, text) => ones()[n].querySelectorAll("button").find(b => b.textContent === text);
  const before = p.count("needs");
  click(p, top("Answer them all: " + before));
  assert.deepStrictEqual(ones().map(t => t.querySelector(".ask-no").textContent), ["No 101", "No 102", "No 103"], "only what asks him something, by number");
  assert(p.doc.querySelectorAll("#needs .tile").length === 3 && !top("Needs you"), "the page stands by itself");
  // everything about one opens in its place, and its buttons are there once
  click(p, in1(0, "Everything about it"));
  assert(/What it's about/.test(ones()[0].textContent) && ones()[0].querySelectorAll("button").filter(b => b.textContent === "Yes").length === 1);
  const key = (n, k) => ones()[n].dispatchEvent(Object.assign(new p.Event("keydown", {bubbles: true}), {key: k}));
  ones()[0].dispatchEvent(new p.Event("focusin", {bubbles: true}));
  key(0, "y");
  await until(() => o.posts.length === 1, "the key gives the answer");
  assert.deepStrictEqual([o.posts[0].id, o.posts[0].key, o.posts[0].hold], ["hand-off 1", "yes", true]);
  await until(() => /1 kept, not sent yet\. 2 still open: you can send without them\./.test(p.text("need-send")), "the bar");
  assert.strictEqual(ones().length, 3, "nothing moves while he goes down the list");
  click(p, in1(1, "Yes"));
  click(p, in1(1, "Save: Yes"));
  await until(() => /2 kept/.test(p.text("need-send")), "two");
  // changed before it is sent: it just changes
  click(p, in1(0, "Change to: No"));
  await until(() => /Your answer: No/.test(ones()[0].textContent), "changed");
  await sendAll(p);
  assert.deepStrictEqual(o.posts.filter(x => x.send), [{send: true, token: "t"}], "one send for all");
  assert(/^2 sent, /.test(p.text("need-send").trim()) && p.doc.querySelector("#need-send pre").textContent === "yes to 102");
  assert.deepStrictEqual(ones().map(t => t.querySelector(".ask-no").textContent), ["No 103"], "what was sent has left the page");
  click(p, top("Back to the cards"));
  assert(top("Needs you") && !ones().length);
});

test("45a2. an older office has no numbers and no Send: a press is sent at once, as before", async () => {
  const [p, o] = await openItems();
  o.old = true;
  await p.timer();
  click(p, btn(p, 1, "Yes"));
  await until(() => /Saved: Yes/.test(p.text("need-kinds")), "saved");
  assert(p.doc.getElementById("need-send").hidden && !p.doc.querySelector(".ask-no"));
});

test("45b. a session that waits for his OK in its own window needs him too: in the one number, a kind of its own, no buttons", async () => {
  const [p, o] = await openItems();
  const before = p.count("needs"), ago = ms => Date.now() - ms;
  o.windows = [{name: "site-live", since: ago(12 * 60000)}, {name: "just-asked", since: ago(2000)}];
  await p.soon();
  await until(() => p.tile("#needs", "window:site-live"), "the card");
  assert.strictEqual(p.count("needs"), before + 1, "counted once; what was asked a moment ago is not counted yet");
  assert(new RegExp("^" + (before + 1) + " of ").test(p.doc.querySelector('#gauges [data-key="Needs you"] .big').textContent));
  const t = p.tile("#needs", "window:site-live");
  assert.strictEqual(p.doc.querySelectorAll("#needs .tile")[0], t, "it stands first");
  assert.strictEqual(t.querySelector(".ask-q").textContent, "site-live is waiting for your OK in its window");
  assert(/waited 12 min/.test(t.textContent) && !t.querySelectorAll("button").length && !t.querySelectorAll("textarea").length, t.textContent);
  p.kind("Waiting for your OK in its window");
  assert.strictEqual(p.doc.querySelectorAll("#needs .tile").length, 1);
  p.kind("Needs you");
  // what it wants, in words, where its window is, and the one command that opens it: still nothing that answers it
  o.windows = [{name: "site-live", since: ago(12 * 60000), type: "permission", wants: "Run a command: build the <b>kite</b> page", at: "lanes:site-live"}];
  await p.soon();
  await until(() => /build the <b>kite<\/b> page/.test(p.tile("#needs", "window:site-live").textContent), "what it wants");
  const w = p.tile("#needs", "window:site-live");
  assert.strictEqual(w.querySelector("pre").textContent, "tmux attach -t 'lanes:site-live' || tmux switch-client -t 'lanes:site-live'");
  assert.deepStrictEqual(w.querySelectorAll("button").map(b => b.textContent), ["Copy"]);
  assert(!w.querySelectorAll("textarea").length);
  o.windows = [];
  await p.soon();
  await until(() => p.count("needs") === before, "gone as soon as he answered in the window");
});

test("45e. a question that a session stopped on stands there with its choices, goes out with the same Send, and comes within seconds", async () => {
  const [p, o] = await openItems();
  const before = p.count("needs"), key = "session " + "c".repeat(32);
  const A = p.w.LaneAsk, ask = {...A.read({text: "Which kite should the shop show first?"}), kind: "choice", asked: true, missing: [], steps: [], groups: [], effect: "none", note: "", card: {to: "kite-lane", header: "Kite", hidden: true}, where: "Its window is the tab.", open: "tmux attach -t 'lanes:kite-lane'",
    choices: [{label: "Red kite", does: "The one on the poster", effect: "none"}, {label: "Delete <b>both</b>", does: "", effect: "delete"}]};
  o.more = {items: {[key]: {print: "k", no: 140}}, asks: {[key]: {ask, files: []}}, extra: [{key, from: "kite-lane"}]};
  o.asks = ["c".repeat(32)];
  await p.soon();   // the quick look sees that there is a new one, and reads it
  await until(() => p.tile("#needs", "extra:" + key), "the question");
  assert.strictEqual(p.count("needs"), before + 1);
  const t = p.tile("#needs", "extra:" + key);
  assert.strictEqual(p.doc.querySelectorAll("#needs .tile")[0], t, "it stands first");
  assert.deepStrictEqual(t.querySelectorAll(".ask-press button").map(b => b.textContent), ["Red kite"], "what deletes is no button, and nothing goes back to the hub");
  assert(/Only in its window: Delete <b>both<\/b>\./.test(t.textContent) && /A command in this question is not shown here/.test(t.textContent) && /kite-lane stopped to ask you this/.test(t.textContent), t.textContent);
  assert(!/recommends|NX-01 didn't say/.test(t.textContent));
  p.kind("A session waits for your answer");
  assert.strictEqual(p.doc.querySelectorAll("#needs .tile").length, 1);
  o.more.items[key].saved = {id: "s1", key: "choice-1", answer: "Red kite", act: "pick", at: "2027-01-01T12:00:00Z", state: "saved", held: true, to: "kite-lane", why: ""};
  o.more.held = 1;
  const real = p.office;
  p.office = async (url, opts) => { if (opts.method === "POST" && JSON.parse(opts.body).send) { delete o.more.items[key].saved.held; } const r = await real(url, opts), v = await r.json(); return {...r, json: async () => (v.items ? {...v, held: o.more.items[key].saved.held ? 1 : 0} : v)}; };
  await p.timer();
  await until(() => p.doc.querySelectorAll("#need-send button").length, "the one Send");
  await sendAll(p);
  assert(/1 sent, .* kite-lane gets its answer within seconds\./.test(p.text("need-send")) && !/NX-01/.test(p.text("need-send")), p.text("need-send"));
});

test("45d. a session that is no lane says what it is about, and a lane at work that the reading did not have says what it is on", async () => {
  const [p, o] = await openItems();
  o.windows = [{name: "kites", since: Date.now() - 12 * 60000, what: "Redo the <b>ferry</b> timetable"}, {name: "older-office", since: Date.now() - 12 * 60000}];
  o.working = ["brand-new", "other-new"];
  o.doing = {"brand-new": "Mend the sails. Editing files"};
  await p.timer();
  await until(() => p.tile("#needs", "window:kites"), "the card");
  assert.strictEqual(p.tile("#needs", "window:kites").querySelector(".meta").textContent, "Redo the <b>ferry</b> timetable");
  assert(!p.tile("#needs", "window:older-office").querySelector(".meta"), "an older office says nothing, and nothing is made up");
  const t = p.text("b-working");
  assert(/brand-new: Mend the sails\. Editing files\. .*did not have this lane/.test(t) && /other-new: [^.]*did not have this lane/.test(t), t);
});

test("45c. a prompt for the hub waits for his yes: what it does, its orders and its whole text, and one press gives it", async () => {
  const [p, o] = await openItems();
  const before = p.count("needs");
  const ask = mine => ({...p.w.LaneAsk.read({text: "Should NX-01 get this prompt: The made-up kite page?"}), kind: "prompt", asked: mine, missing: [], links: [{url: "https://github.com/made-up/board/issues/52", label: "The prompt on the message board, issue 52"}], note: "Your yes gives NX-01 exactly this text.", whole: "The made-up kite page\nOrders: write it <b>well</b>.",
    short: mine ? "Should NX-01 get this prompt: The made-up kite page?" : "A prompt from somebody, not from your account: keys", shown: [{title: "What it does", list: [{text: "The made-up club gets a page.", from: ""}]}, {title: "Its orders", list: [{text: "1. Write it.", from: ""}]}, {title: "Steps NX-01 still asks you about first", list: [], gap: "None, by its own list."}]});
  o.more = {items: {"prompt 52": {print: "q52"}, "prompt 53": {print: "q53"}}, asks: {"prompt 52": {ask: ask(true), files: []}, "prompt 53": {ask: ask(false), files: []}}, extra: [{key: "prompt 52", from: "Prompt #52 on the message board"}, {key: "prompt 53", from: "Prompt #53 on the message board"}]};
  await p.timer();
  await until(() => p.tile("#needs", "extra:prompt 52"), "the prompt");
  assert.strictEqual(p.count("needs"), before + 1, "the one from another account does not need him");
  const t = p.tile("#needs", "extra:prompt 52"), b = text => t.querySelectorAll("button").find(x => x.textContent === text);
  assert.strictEqual(t.querySelector(".ask-q").textContent, "Should NX-01 get this prompt: The made-up kite page?");
  assert(/The made-up club gets a page\./.test(t.textContent) && /None, by its own list\./.test(t.textContent));
  assert.strictEqual(t.querySelector("details pre").textContent, "The made-up kite page\nOrders: write it <b>well</b>.", "the whole text, as text");
  assert(b("No") && b("I already pasted it") && t.querySelector("textarea") && !b("Send it back to NX-01"));
  b("Yes, give it to NX-01").dispatchEvent(new p.Event("click", {bubbles: true}));
  await until(() => o.posts.length, "the press");
  assert.deepStrictEqual([o.posts[0].id, o.posts[0].print, o.posts[0].key, o.posts[0].sure], ["prompt 52", "q52", "yes", false]);
  p.kind("Without a question");
  const other = p.tile("#needs", "extra:prompt 53");
  assert(/not from your account/.test(other.textContent) && !other.querySelectorAll("button").some(x => /Yes|No/.test(x.textContent)) && !other.querySelector("textarea"), "text only");
});

test("45a. fourteen blocked lanes: one number everywhere, each lane in one group, and the groups add up", async () => {
  const next = {
    "shop-sign": {who: "Jonathan", next: "Should the made-up sign be green?", blocker: "Waiting on a person"}, "pond-map": {who: "Jonathan", next: "Jonathan picks the colors", blocker: "Waiting on a person"}, "old-site": {who: "Jonathan", next: "Jonathan says yes", blocker: "Waiting on a person"},
    "bus-times": {who: "William", next: "William should open the port", blocker: "Waiting on a person"}, "ferry-page": {who: "William", next: "William reviews it", blocker: "Waiting on a person"}, "song-list": {who: "Hatch", next: "Hatch sends the songs", blocker: "Waiting on a person"},
    "print-run": {who: "the hub", next: "The window Mon 4 Jan morning", blocker: "Waiting on a window"}, "night-job": {who: "unknown", next: "Try again at 4:30 PM (the usage limit)", blocker: "An engine is out of usage or a model is missing"},
    "menu-page": {who: "the hub", next: "waits for lane ferry-page to finish", blocker: "Waiting on another lane or pull request"}, "photo-page": {who: "unknown", next: "merge the other pull request first", blocker: "Waiting on another lane or pull request"},
    "mail-form": {who: "the hub", next: "run the secret check", blocker: "The hub takes it"}, "test-run": {who: "the hub", next: "unknown (the report does not say)", blocker: "The check can't run in a lane (hub work)"}, "lost-one": {who: "unknown", next: "unknown (the report does not say)", blocker: "The report does not say"},
  };
  const names = [...Object.keys(next), "lost-two"];
  const p = await openPage([...names.map((n, i) => Object.assign(blocked(n, 3600), {state: i < 3 ? "idle" : "no window"})), ...[1, 2, 3, 4, 5].map(i => working("busy-" + i))], next,
    {needs: [], machines: [{name: "TEST", this: true, lanes: 19, working: 7, waiting: 3, failed: 9}, {name: "Tower", state: "fresh", list_age: 60, lanes: 2, working: 1}]});
  assert.strictEqual(p.count("blocked"), 14);
  assert.strictEqual(p.text("engine-n") + " " + p.text("engine-t"), "14 lanes blocked: 3 with an open window, 11 without");
  const groups = p.doc.querySelectorAll("#b-blocked .group").map(g => [g.querySelector("h3 b").textContent, g.querySelectorAll(".tile").map(t => t.dataset.key).sort()]);
  assert.deepStrictEqual(groups, [["Waits on you", ["old-site", "pond-map", "shop-sign"]], ["Waits on Hatch", ["song-list"]], ["Waits on William", ["bus-times", "ferry-page"]], ["Waits for a date", ["night-job", "print-run"]], ["Waits on another lane", ["menu-page", "photo-page"]], ["Waits on NX-01", ["mail-form", "test-run"]], ["Its report doesn't say what it waits on", ["lost-one", "lost-two"]]]);
  assert.strictEqual(groups.reduce((n, g) => n + g[1].length, 0), 14);
  // each says what it is, why it is stuck, and what it needs and from whom, before its name
  p.files["data/about.json"] = JSON.stringify({lanes: {"menu-page": {for: "Menu page for the bakery"}, "ferry-page": {for: "A page with the ferry times"}, "lost-one": {for: "Lane lost-one (hub, Fri 1 Jan 2027)"}}});
  await p.timer();
  const stuck = n => [".what", ".why", ".moves"].map(c => p.tile("#b-blocked", n).querySelector(".stuck " + c).textContent);
  assert.strictEqual(stuck("shop-sign")[2], "What it needs: You: Should the made-up sign be green?");
  assert.strictEqual(stuck("pond-map")[2], "What it needs: NX-01 hasn't said what it needs from you. Jonathan picks the colors.");
  assert.strictEqual(stuck("bus-times")[2], "What it needs: William should open the port. Nothing is needed from you.");
  assert.deepStrictEqual([stuck("menu-page")[0], stuck("menu-page")[2]], ["Menu page for the bakery", "What it needs: Other work first: waits for \"A page with the ferry times\" (ferry-page) to finish. Nothing is needed from you."]);
  assert.strictEqual(stuck("mail-form")[2], "What it needs: NX-01 has the next step: run the secret check. Nothing is needed from you.");
  assert.strictEqual(stuck("lost-one")[0], "NX-01 hasn't said what this is", "a lane's own name is no explanation");
  assert.strictEqual(stuck("lost-two")[2], "What it needs: NX-01 hasn't said what it needs, or from whom.");
  // one number for what needs him, and one for working
  assert.strictEqual(p.count("needs"), 1);
  assert(/^1 of /.test(p.doc.querySelector('#gauges [data-key="Needs you"] .big').textContent));
  assert(/^TEST 19 lanes · 5 working · 14 blocked/.test(p.doc.querySelectorAll("#machines .machine-chip")[0].textContent), p.text("machines"));
  // his lane leads to its question
  click(p, p.tile("#b-blocked", "pond-map").querySelector(".moves button"));
  assert(p.tile("#needs", "pond-map"), "the list shows the lane that has no question");
});

test("46. lanes at work that the count leaves out are named with the reason, and the count stays", async () => {
  const p = await openPage([working("real-1"), blocked("stuck", 3600), lane("ended", "idle", "DONE | finished", 600)], {}, {intake: {slots: 5, working: 0, opening: 5, counts: {}, sources: [], tickets: []}});
  const o = office(p);
  o.working = ["real-1", "stuck", "ended", "brand-new"];
  await p.timer();
  await until(() => /4 at work now/.test(p.doc.querySelector('#counts [data-key="c:working"]').textContent), "the count card");
  assert.strictEqual(p.count("working"), 1, "the count itself is unchanged");
  const t = p.text("b-working");
  assert(/stuck: The board has it under Blocked, because its report says BLOCKED/.test(t), t);
  assert(/brand-new: .*did not have this lane/.test(t) && /ended: .*it was under/.test(t), t);
  assert(/open slots count windows that were busy at the reading: 0. Working counts 1/.test(t), t);
});

test("47. without ask.js and asks.js the page shows the plain words as before", async () => {
  const p = await openPage([working("real-1")], {}, {needs: ITEMS, withoutAsk: true});
  assert(card(p, 1).textContent.includes(ITEMS[0].text));
  assert.strictEqual(card(p, 1).querySelectorAll("button").length, 0);
});

test("48. a question that explains nothing still has its Yes, its No and a box, and says what is missing", async () => {
  const p = await openPage([working("real-1")], {}, {needs: [{n: 7, text: "The made-up newsletter is there. Ready to send?"}]});
  const o = office(p), ask = p.office;
  p.office = async (url, opts) => { const res = await ask(url, opts), v = await res.json(); if (v.items) v.items["hand-off 7"] = {print: "p7"}; return {...res, json: async () => v}; };
  await p.timer();
  await until(() => btn(p, 7, "Yes"), "the buttons");
  assert.deepStrictEqual(card(p, 7).querySelectorAll(".ask-press button").map(b => b.textContent), ["Yes", "No", "Send it back to NX-01", "I already answered this"]);
  assert(/NX-01 didn't say what it is about, what changes or what it recommends\./.test(card(p, 7).textContent));
  const heads = card(p, 7).querySelectorAll("h4").map(h => h.textContent);
  assert.deepStrictEqual(heads, ["What it's about", "What changes", "What was checked", "What NX-01 recommends", "What the council recommended", "What your answer does"]);
  assert(o.posts.length === 0);
});

test("49. sixty-five things can be cut down to one kind, and every count is the number of cards", async () => {
  const full = "About: The made-up club asked. Changes: The page: old -> new Pick: Yes Why: they asked twice";
  const needs = Array.from({length: 65}, (_, i) => ({n: i + 1, text: [
    `Ask: Should made-up page ${i} change${i > 40 ? " by Friday" : ""}? ${full}`,
    `Run \`made-up --step ${i}\` and paste what it says.`,
    `Made-up letter ${i}. Ready to send?`,
    `Sign in to made-up place ${i}.`,
    `Ask: Which size for made-up sign ${i}? About: The club asked. Choice: Small | fits the door Choice: Large | fits the wall Pick: Large Why: it covers the hinge`][i % 5]}));
  const p = await openPage([working("real-1")], {}, {needs});
  const pills = () => p.doc.querySelectorAll("#need-kinds button");
  const shown = () => p.doc.querySelectorAll("#needs .tile");
  assert.strictEqual(pills()[0].textContent, "Needs you 65");
  const names = pills().map(b => b.textContent.replace(/ \d+$/, ""));
  assert(["Yes or no", "Pick one", "Something to copy", "Sign in or do yourself", "Needs more detail"].every(x => names.includes(x)), names.join());
  for (const name of names) {
    const pill = pills().find(b => b.textContent.replace(/ \d+$/, "") === name);
    click(p, pill);
    assert.strictEqual(String(shown().length), pill.textContent.match(/\d+$/)[0], name);
    assert.strictEqual(pills().find(b => b.className.includes("on")).textContent, pill.textContent);
  }
  click(p, pills().find(b => /^Yes or no/.test(b.textContent)));
  const rows = shown().map(t => t.textContent);
  assert.strictEqual(rows.length, 26);
  const dated = rows.filter(r => /by Friday/.test(r)).length;
  assert(dated > 2 && rows.slice(0, dated).every(r => /by Friday/.test(r)), "what has a date comes first");
  await p.timer();
  assert.strictEqual(shown().length, 26, "the kind stays on after the next read");
});
