"use strict";
// Draws the lane board from data/model.json (written by lane_board.py tick, copied in by lane_board_task.py) and
// data/next.json (what moves each blocked lane forward, read from the lane's report by lane_board_next.py).
// Every string from the data goes in with textContent, never as markup; a link is used only if it is an https address.
const LABELS = {blocked: "Blocked", ready: "Ready for Jonathan", working: "Working", done: "Done", idle: "Idle", past: "Past run"};
const COLORS = {blocked: "#e5484d", ready: "#f5a524", working: "#3b82f6", done: "#30a46c", idle: "#6b7280", past: "#4b5563"};
// A headless engine's lane is one run: it exits and cannot be talked to again. Only a lane with a live window can be reused.
const HEADLESS_ENGINES = ["codex", "copilot", "agy", "opencode", "local"];
const STALE_SECONDS = 15 * 60;
const REFRESH_MS = 60 * 1000;       // the page re-reads its data every minute (the data itself is rebuilt every 5 minutes)
const FETCH_TIMEOUT_MS = 15 * 1000; // one read that gets no answer is given up after this
const LINE_MAX = 110;
const DAY = 86400;
const BLOCKED_DAYS = 7;   // a blocked report older than this is history, not a request
const READY_DAYS = 3;     // so is a "ready for him" older than this
const NEEDS_MAX = 3;      // one row of tiles; the rest are in the sections below
const RED_DAYS = 3;       // blocked longer than this goes red at the top
const DONE_SHOW_DAYS = 2; // done lanes older than this fold into a count

const WORKING_TARGET = 5; // lanes working at once
const NEEDS_TARGET = 3;   // lanes waiting on Jonathan at once
const BLOCKER_UNKNOWN = "The report does not say";

const info = new WeakMap();   // tile element -> what its tooltip says
let nextData = {};
let aboutData = {};

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}

// ---- drawing in place ----
// A refresh never clears a list. Each fresh element carries data-key (a lane name, a group name, a gauge label); reconcile()
// keeps the element already on the page when its markup is identical, replaces it when it changed, adds the new ones and removes
// the gone ones, so focus, a text selection, the hover and every open section stay as they are and nothing flashes.
const TIP_ITEMS = ".tile, .chip-lane";
function carryInfo(oldEl, freshEl) {
  const olds = [oldEl, ...oldEl.querySelectorAll(TIP_ITEMS)].filter(e => e.matches(TIP_ITEMS));
  const news = [freshEl, ...freshEl.querySelectorAll(TIP_ITEMS)].filter(e => e.matches(TIP_ITEMS));
  olds.forEach((e, i) => { if (news[i] && info.has(news[i])) info.set(e, info.get(news[i])); });
}

// Returns the element that should stand in the old one's place.
function settle(oldEl, freshEl) {
  if (oldEl.outerHTML === freshEl.outerHTML) { carryInfo(oldEl, freshEl); return oldEl; }
  if (oldEl.className === freshEl.className && (oldEl.classList.contains("grid") || oldEl.classList.contains("chips"))) {
    reconcile(oldEl, [...freshEl.children]);
    return oldEl;
  }
  if (oldEl.className === freshEl.className && oldEl.classList.contains("group") && oldEl.children.length === freshEl.children.length) {
    [...freshEl.children].forEach((fc, i) => {
      const oc = oldEl.children[i];
      const same = settle(oc, fc);
      if (same !== oc) oc.replaceWith(same);
    });
    return oldEl;
  }
  return freshEl;
}

function reconcile(parent, fresh) {
  const old = new Map();
  for (const c of parent.children) if (c.dataset.key) old.set(c.dataset.key, c);
  const gone = new Set(old.values());
  let prev = null;
  for (const f of fresh) {
    const o = old.get(f.dataset.key);
    let use = f;
    if (o) {
      use = settle(o, f);
      if (use === o) gone.delete(o);
    }
    const want = prev ? prev.nextSibling : parent.firstChild;
    if (use !== want) parent.insertBefore(use, want);
    prev = use;
  }
  for (const o of gone) if (o.parentNode === parent) o.remove();
}

function setText(node, text) { if (node.textContent !== text) node.textContent = text; }

function ageText(t) {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - t));
  if (s < 60) return "just now";
  if (s < 3600) return Math.floor(s / 60) + " min ago";
  if (s < DAY) return Math.floor(s / 3600) + " h ago";
  return Math.floor(s / DAY) + " d ago";
}

// A stopped headless lane is as old as its last log line, not its report.
function ageDays(row) {
  const t = row.state === "stopped" && row.stopped_since ? row.stopped_since : row.report_time;
  return t ? (Date.now() / 1000 - t) / DAY : Infinity;
}

function firstWord(line) {
  const m = /^\s*([A-Z][A-Z-]*(?: EMPTY)?)/.exec(line || "");
  return m ? m[1] : "";
}

// The group the board already computed decides; the report word and its age settle the rest.
// Returns [state, why] where why says (for idle) what put it there.
function classify(row) {
  const word = firstWord(row.report_line1);
  const age = ageDays(row);
  // Jonathan closed it (report line 1 starts CLOSED), or a dead try was relaunched under another name: ended wins over everything,
  // including working and blocked
  if (word === "CLOSED") return ["idle", "closed: its report line 1 starts CLOSED"];
  const ended = nextData[row.name] && nextData[row.name].ended;
  if (ended) return ["idle", "ended: " + ended];
  if (row.group === "working") return ["working", ""];
  if (!row.report_line1 && row.state !== "stopped") return ["idle", "no report line: it never wrote one"];
  if (row.group === "failed" || word === "BLOCKED") {
    return age <= BLOCKED_DAYS ? ["blocked", ""] : ["idle", "blocked or failed more than " + BLOCKED_DAYS + " days ago"];
  }
  if (row.group === "waiting") {
    if (age > READY_DAYS) return ["idle", "ready for him more than " + READY_DAYS + " days ago"];
    // a READY line whose next step is a merge the hub runs (next.json says who) is the hub's, not Jonathan's: it sits in Blocked, where the hub starts
    if (nextData[row.name] && nextData[row.name].who === "the hub") return ["blocked", ""];
    return ["ready", ""];
  }
  if (word === "DONE" || word === "QUEUE EMPTY" || row.state === "done") return ["done", ""];
  return ["idle", "no live window and no finished report"];
}

function cut(line, max) {
  const text = (line || "no report line").replace(/\s+/g, " ").trim();
  return text.length > max ? text.slice(0, max - 1) + "…" : text;
}

function safeLink(url) {
  try {
    const u = new URL(url, location.href);
    if (u.protocol === "https:") return u;
    // a read-only copy served by this same page, nothing else on this address
    if (u.origin === location.origin && u.pathname.startsWith("/data/files/")) return u;
    return null;
  } catch (e) { return null; }
}

// Segments are [words] or [words, address]; an address is used only if safeLink accepts it, and words always go in as text.
function addSegs(parent, segments, fallback) {
  const list = Array.isArray(segments) && segments.length ? segments : [[fallback || ""]];
  for (const seg of list) {
    const link = seg[1] ? safeLink(seg[1]) : null;
    if (link) {
      const a = el("a", null, seg[0]);
      a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer";
      parent.append(a);
    } else {
      parent.append(document.createTextNode(seg[0]));
    }
  }
  return parent;
}

function nextFor(row) {
  const n = nextData[row.name];
  return n || {next: "unknown (no next-action data)", who: "unknown", link: "", cause: "Other", blocker: BLOCKER_UNKNOWN};
}

function aboutFor(row) { return aboutData[row.name] || null; }

function workedText(started) {
  if (!started) return "does not say";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - started));
  if (s < 3600) return Math.max(1, Math.floor(s / 60)) + " min";
  if (s < DAY) return Math.floor(s / 3600) + " h";
  return Math.floor(s / DAY) + " d " + Math.floor((s % DAY) / 3600) + " h";
}

function fileLinks(about) {
  if (!about || !about.report) return null;
  const p = el("div", "files");
  const add = (text, url) => {
    const link = safeLink(url);
    if (!link) return;
    const a = el("a", null, text);
    a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer";
    p.append(a);
  };
  add("report.md", about.report);
  for (const f of about.files || []) add(f.name, f.url);
  return p.childNodes.length ? p : null;
}

function tile(row, state) {
  const t = el("article", "tile s-" + state);
  t.dataset.key = row.name;
  t.tabIndex = 0;
  const old = state === "blocked" && ageDays(row) > RED_DAYS;
  if (old) t.classList.add("old");
  const top = el("div", "top");
  top.append(el("span", "name", row.name), el("span", "badge", LABELS[state]));
  const about = aboutFor(row);
  t.append(top, el("div", "meta", [row.repo, row.model].filter(Boolean).join(" · ")));
  if (state !== "working") t.append(addSegs(el("div", "line"), about && about.line1, cut(row.report_line1, LINE_MAX)));
  if (state === "working") {
    // plain words: what the lane is for, what it is doing, how long it has worked, what it hands over
    const act = el("dl", "act about");
    const dd = text => el("dd", /^does not say/.test(text) ? "unk" : "", text);
    act.append(el("dt", null, "For"), dd(about ? about.for : "does not say"));
    act.append(el("dt", null, "Doing now"), dd(about ? about.now : "does not say"));
    act.append(el("dt", null, "Worked"), dd(about ? workedText(about.started) : "does not say"));
    act.append(el("dt", null, "Hands over"), dd(about ? about.hands : "does not say"));
    t.append(act);
    if (row.report_line1) t.append(addSegs(el("div", "line"), about && about.line1, cut(row.report_line1, LINE_MAX)));
  }
  if (state === "blocked") {
    const n = nextFor(row);
    const act = el("dl", "act");
    const dd = (text, unknown) => el("dd", unknown ? "unk" : "", text);
    const moves = el("dd", /^unknown/.test(n.next) ? "unk" : "");
    addSegs(moves, about && about.next, n.next);
    act.append(el("dt", null, "Moves it"), moves);
    act.append(el("dt", null, "Takes it"), dd(n.who, n.who === "unknown"));
    const link = safeLink(n.link);
    const last = el("dd", link ? "" : "unk");
    if (link) {
      const a = el("a", null, link.host + link.pathname);
      a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer";
      last.append(a);
    } else {
      last.textContent = "none in the report";
    }
    act.append(el("dt", null, "Link"), last);
    t.append(act);
  }
  if (state === "working" && typeof row.context_k === "number" && typeof row.recycle_k === "number" && row.recycle_k > 0) {
    const ctx = el("div", "ctx");
    const fill = el("i");
    fill.style.width = Math.min(100, Math.round(100 * row.context_k / row.recycle_k)) + "%";
    ctx.append(fill);
    t.append(ctx);
  }
  if (row.state === "stopped" && row.stopped_since) t.append(el("div", "age", "stopped, no process since " + new Date(row.stopped_since * 1000).toLocaleDateString(undefined, {month: "short", day: "numeric"})));
  else if (row.report_time) t.append(el("div", "age", (state === "blocked" ? "blocked, reported " : "report ") + ageText(row.report_time)));
  const files = fileLinks(about);
  if (files) t.append(files);
  info.set(t, {row, state, why: ""});
  return t;
}

function chipLane(row, why, state) {
  const c = el("span", "chip-lane", row.name);
  c.dataset.key = row.name;
  c.tabIndex = 0;
  info.set(c, {row, state: state || "idle", why});
  return c;
}

// Can this lane be picked up again? Only a lane with a live window (a Claude lane that is not stopped or gone).
// A finished or dead headless run is a past run: counted and listed, never a tile.
function reusable(row) {
  if (HEADLESS_ENGINES.includes(row.engine)) return false;
  return row.state !== "stopped" && row.state !== "no window";
}

// ---- the tooltip: one floating box, filled with text only ----
const tip = document.getElementById("tip");
function showTip(target, x, y) {
  const d = info.get(target);
  if (!d) return;
  const row = d.row;
  tip.replaceChildren();
  tip.append(el("b", null, row.name + " · " + LABELS[d.state]));
  const add = (k, v) => { const p = el("p"); p.append(el("span", "k", k + ": "), document.createTextNode(v)); tip.append(p); };
  add("Report", cut(row.report_line1, 600));
  add("Repo", row.repo || "unknown");
  add("Model", [row.model, row.engine].filter(v => v && v !== "unknown").join(" · ") || "unknown");
  add("Reported", row.report_time ? ageText(row.report_time) : "never");
  if (d.state === "blocked") {
    const n = nextFor(row);
    add("What blocks it", (n.blocker || BLOCKER_UNKNOWN) + (n.cause ? " (" + n.cause + ")" : ""));
    add("Moves it forward", n.next);
    add("Takes it", n.who);
    add("Link", n.link || "none in the report");
  } else if (d.why) {
    add(d.state === "past" ? "What happened" : "Why idle", d.why);
  }
  tip.hidden = false;
  const r = target.getBoundingClientRect();
  const px = typeof x === "number" ? x + 14 : r.left;
  const py = typeof y === "number" ? y + 18 : r.bottom + 6;
  const w = tip.offsetWidth, h = tip.offsetHeight;
  tip.style.left = Math.max(8, Math.min(px, window.innerWidth - w - 8)) + "px";
  tip.style.top = Math.max(8, py + h > window.innerHeight - 8 ? (typeof y === "number" ? y - h - 14 : r.top - h - 6) : py) + "px";
}
function hideTip() { tip.hidden = true; }
function tipTarget(e) { return e.target.closest ? e.target.closest(".tile, .chip-lane") : null; }
document.addEventListener("mouseover", e => { const t = tipTarget(e); if (t) showTip(t, e.clientX, e.clientY); else hideTip(); });
document.addEventListener("mousemove", e => { const t = tipTarget(e); if (t && !tip.hidden) showTip(t, e.clientX, e.clientY); });
document.addEventListener("mouseout", e => { if (!e.relatedTarget) hideTip(); });
document.addEventListener("focusin", e => { const t = tipTarget(e); if (t) showTip(t); });
document.addEventListener("focusout", hideTip);
document.addEventListener("keydown", e => { if (e.key === "Escape") hideTip(); });
window.addEventListener("scroll", hideTip, {passive: true});

// ---- gauges ----
function ring(percent, projected, color) {
  const ns = "http://www.w3.org/2000/svg";
  const r = 34, c = 2 * Math.PI * r;
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("width", "86"); svg.setAttribute("height", "86"); svg.setAttribute("viewBox", "0 0 86 86");
  const make = (pct, col) => {
    const k = document.createElementNS(ns, "circle");
    k.setAttribute("cx", "43"); k.setAttribute("cy", "43"); k.setAttribute("r", String(r));
    k.setAttribute("fill", "none"); k.setAttribute("stroke-width", "10"); k.setAttribute("stroke", col);
    k.setAttribute("transform", "rotate(-90 43 43)");
    k.setAttribute("stroke-dasharray", (c * Math.max(0, Math.min(100, pct)) / 100) + " " + c);
    return k;
  };
  svg.append(make(100, "#2a2e36"));
  if (typeof projected === "number") svg.append(make(projected, "#ffffff22"));
  if (typeof percent === "number") svg.append(make(percent, color));
  return svg;
}

function segments(parts, total) {
  const bar = el("div", "bar");
  for (const [label, value, color] of parts) {
    if (!(value > 0) || !(total > 0)) continue;
    const seg = el("i");
    seg.style.width = (100 * value / total) + "%";
    seg.style.background = color;
    seg.title = label + " " + value;
    bar.append(seg);
  }
  return bar;
}

function gauge(label, visual, big, sub) {
  const g = el("div", "gauge");
  g.dataset.key = label;
  const txt = el("div", "txt");
  txt.append(el("div", "label", label));
  if (big) txt.append(el("div", "big", big));
  if (visual && visual.tagName !== "svg") txt.append(visual);
  if (sub) txt.append(el("div", "sub", sub));
  if (visual && visual.tagName === "svg") g.append(visual);
  g.append(txt);
  return g;
}

function gauges(model) {
  const box = el("div");   // detached: the gauges are built here, then reconciled into the page
  const week = (model.gauges && model.gauges.week) || {};
  const head = week.headline || {};
  const used = typeof head.percent === "number" ? head.percent : null;
  const color = used === null ? "#6b7280" : used >= 80 ? COLORS.blocked : used >= 60 ? COLORS.ready : COLORS.done;
  const sub = [week.days_left != null ? week.days_left + " days left" : null,
               typeof week.projected === "number" ? "heading for " + Math.round(week.projected) + "%" : null]
    .filter(Boolean).join(" · ");
  box.append(gauge("Week used", ring(used, week.projected, color), used === null ? "no reading" : Math.round(used) + "%", sub));

  const spend = (model.gauges && model.gauges.spend) || {};
  const lanes = (spend.lanes || []).filter(l => l.usd > 0).sort((a, b) => b.usd - a.usd);
  const palette = ["#3b82f6", "#a78bfa", "#22d3ee", "#f472b6", "#fbbf24", "#9ca3af"];
  const top = lanes.slice(0, 5).map((l, i) => [l.name, l.usd, palette[i]]);
  const rest = lanes.slice(5).reduce((s, l) => s + l.usd, 0);
  if (rest > 0) top.push(["other lanes", rest, palette[5]]);
  const total = lanes.reduce((s, l) => s + l.usd, 0);
  const hub = typeof spend.hub_usd === "number" ? spend.hub_usd : 0;
  box.append(gauge("Spent today", segments([["hub", hub, "#e5e7eb"]].concat(top), hub + total),
                   spend.no_spend ? "none yet" : "$" + (hub + total).toFixed(0), "hub $" + hub.toFixed(0) + " · lanes $" + total.toFixed(0)));

  const cards = model.cards || [];
  const bucket = s => /progress|active|process/i.test(s) ? 0 : /next|pending/i.test(s) ? 1 : /complet/i.test(s) ? 3 : 2;
  const counts = [0, 0, 0, 0];
  for (const c of cards) counts[bucket(c.stack || "")]++;
  box.append(gauge("Deck cards", segments([["in progress", counts[0], COLORS.working], ["next", counts[1], COLORS.ready],
                                           ["backlog", counts[2], COLORS.idle], ["completed", counts[3], COLORS.done]], cards.length),
                   String(cards.length), counts[0] + " in progress · " + counts[1] + " next"));

  const cons = (model.gauges && model.gauges.console) || null;
  const ok = cons && cons.ok && !cons.stale;
  const g = gauge("Console key", null, cons ? (ok ? "● ok" : "● " + (cons.status_word || "check")) : "● no reading",
                  cons && cons.as_of ? "checked " + ageText(cons.as_of) : "");
  g.querySelector(".big").style.color = ok ? COLORS.done : cons ? COLORS.blocked : COLORS.idle;
  box.append(g);
  return [...box.children];
}

// Working now against a target of WORKING_TARGET (under it is room to start more), needs-you against NEEDS_TARGET (over it is too much on Jonathan).
function loadGauges(working, needs) {
  const box = el("div");
  const target = (label, n, goal, color, big, sub) => {
    const bar = el("div", "bar target");
    const fill = el("i");
    fill.style.width = Math.min(100, 100 * n / Math.max(goal, n, 1)) + "%";
    fill.style.background = color;
    const mark = el("b", "mark");
    mark.style.left = Math.min(100, 100 * goal / Math.max(goal, n, 1)) + "%";
    bar.append(fill, mark);
    return gauge(label, bar, big, sub);
  };
  const wColor = working >= WORKING_TARGET ? COLORS.done : COLORS.working;
  box.append(target("Working now", working, WORKING_TARGET, wColor, working + " of " + WORKING_TARGET,
    working >= WORKING_TARGET ? "at the target" : (WORKING_TARGET - working) + " more could run"));
  const nColor = needs > NEEDS_TARGET ? COLORS.blocked : needs === NEEDS_TARGET ? COLORS.ready : COLORS.done;
  box.append(target("Needs you", needs, NEEDS_TARGET, nColor, needs + " of " + NEEDS_TARGET,
    needs > NEEDS_TARGET ? (needs - NEEDS_TARGET) + " over the limit" : "ready for him, or blocked on him"));
  return [...box.children];
}

// ---- the overview strip and the detail sections ----
function countCard(key, n, sub, alarm) {
  const b = el("button", "count s-" + key);
  b.dataset.key = "c:" + key;
  b.type = "button";
  if (alarm) b.classList.add("alarm");
  b.append(el("b", null, String(n)), el("span", null, sub));
  b.addEventListener("click", () => {
    const d = document.getElementById("d-" + (key === "ready" ? "blocked" : key));
    if (key === "ready") { document.getElementById("needs-wrap").scrollIntoView({behavior: "smooth", block: "nearest"}); return; }
    d.open = true;
    d.scrollIntoView({behavior: "smooth", block: "nearest"});
  });
  return b;
}

function openSection(key) {
  const d = document.getElementById("d-" + key);
  if (!d) return;
  d.open = true;
  d.scrollIntoView({behavior: "smooth", block: "nearest"});
}

function section(key, n, hint) {
  setText(document.getElementById("n-" + key), String(n));
  setText(document.getElementById("h-" + key), hint);
  return document.getElementById("b-" + key);   // not cleared: the caller reconciles its keyed children into it
}

function keyed(node, key) { node.dataset.key = key; return node; }

// The three data files, as last read. A refresh whose three files are byte-identical draws nothing.
let lastRaw = null;
let lastModel = null;

function tickUpdated() {
  if (!lastModel) return;
  const checked = lastModel.checked_at || lastModel.built_at || 0;
  setText(document.getElementById("updated"), "updated " + ageText(checked));
  const stale = Date.now() / 1000 - checked > STALE_SECONDS;
  const banner = document.getElementById("stopped");
  if (stale) setText(banner, "The board data is more than " + STALE_SECONDS / 60 + " minutes old. The task that rebuilds it (\\AFA\\LaneBoard, every 5 minutes on " + (lastModel.machine || "the board's machine") + ") may have stopped.");
  banner.hidden = !stale;
}

function render(model) {
  lastModel = model;
  const scrollY = window.scrollY;
  setText(document.getElementById("machine"), model.machine || "");
  const by = {blocked: [], ready: [], working: [], done: [], idle: []};
  const past = [];   // finished or dead headless runs: not reusable, so counted and listed, not drawn as tiles
  for (const row of model.lanes || []) {
    const [s, why] = classify(row);
    if ((s === "done" || s === "idle") && !reusable(row)) {
      past.push([row, s === "done" ? "finished and exited: a headless run cannot be picked up again" : why]);
    } else {
      by[s].push([row, why]);
    }
  }
  const newest = (a, b) => (b[0].report_time || 0) - (a[0].report_time || 0);
  for (const k of ["ready", "working", "done", "idle"]) by[k].sort(newest);
  past.sort(newest);
  by.blocked.sort((a, b) => newest(b, a));   // blocked: oldest first, the longest-waiting at the top

  const redRows = by.blocked.filter(([r]) => ageDays(r) > RED_DAYS);
  const oldest = redRows.length ? Math.floor(ageDays(redRows[0][0])) : 0;
  reconcile(document.getElementById("counts"), [
    countCard("blocked", by.blocked.length,
      redRows.length ? redRows.length + " blocked over " + RED_DAYS + " days, oldest " + oldest + " d" : "blocked, none over " + RED_DAYS + " days", redRows.length > 0),
    countCard("ready", by.ready.length, "ready for Jonathan"),
    countCard("working", by.working.length, "working"),
    countCard("done", by.done.length, "done, reusable"),
    countCard("idle", by.idle.length, "idle, reusable"),
    countCard("past", past.length, "past runs, finished and gone"),
  ]);
  const gaugeList = gauges(model);

  // only what needs him now: ready, and blocked for no more than the red limit
  const needs = document.getElementById("needs");
  // needs him: a lane ready for him (it asked for him by name), or a blocked lane that is still alive and whose next action is his.
  // A blocked lane that has ended (a finished headless run, no window) cannot be picked up again, so it is a record for the hub:
  // it stays in the Blocked list, where the hub starts, and never sits here.
  const hisBlocked = by.blocked.filter(([r]) => reusable(r) && nextFor(r).who === "Jonathan").sort(newest);
  const wanted = [...by.ready.map(([row]) => [row, "ready"]), ...hisBlocked.map(([row]) => [row, "blocked"])];
  reconcile(document.getElementById("gauges"), gaugeList.concat(loadGauges(by.working.length, wanted.length)));
  reconcile(needs, wanted.slice(0, NEEDS_MAX).map(([row, state]) => tile(row, state)));
  const wrap = document.getElementById("needs-wrap");
  let more = document.getElementById("needs-more");
  if (!more) { more = el("p", "note"); more.id = "needs-more"; wrap.append(more); }
  setText(more, wanted.length > NEEDS_MAX ? (wanted.length - NEEDS_MAX) + " more need you: open the Blocked section above." : "");
  more.hidden = wanted.length <= NEEDS_MAX;
  wrap.hidden = wanted.length === 0;

  // Blocked: a dependency list. Lanes are grouped by what blocks them; the group that would free the most lanes is first
  // (then the one with the oldest lane), so the first row is where to start. Oldest lane first inside a group.
  const bb = section("blocked", by.blocked.length, "start with the first group · each group says how many lanes it frees · older than " + BLOCKED_DAYS + " days moves to Idle");
  const groups = new Map();
  for (const [row] of by.blocked) {
    const why = nextFor(row).blocker || BLOCKER_UNKNOWN;
    if (!groups.has(why)) groups.set(why, []);
    groups.get(why).push(row);
  }
  const oldestOf = rows => Math.max(...rows.map(ageDays));
  const ordered = [...groups.entries()].sort((a, b) => b[1].length - a[1].length || oldestOf(b[1]) - oldestOf(a[1]));
  const blockedGroups = [];
  ordered.forEach(([why, rows], i) => {
    rows.sort((a, b) => ageDays(b) - ageDays(a));
    const g = keyed(el("div", "group"), "g:" + why);
    const h = el("h3");
    if (i === 0) h.append(el("span", "start", "Start here"));
    h.append(el("b", null, why), document.createTextNode(" · fixing it frees " + rows.length + (rows.length === 1 ? " lane" : " lanes") + " · oldest " + Math.floor(oldestOf(rows)) + " d"));
    const grid = el("div", "grid");
    for (const row of rows) grid.append(tile(row, "blocked"));
    g.append(h, grid);
    blockedGroups.push(g);
  });
  // blocked or failed longer than the limit with no next action anywhere in the report: only Jonathan's word closes a lane
  const closeOut = by.idle.filter(([r, why]) => /blocked or failed more than/.test(why) && /^unknown/.test(nextFor(r).next));
  if (closeOut.length) {
    const g = keyed(el("div", "group"), "g:close-out candidates");
    const h = el("h3");
    h.append(el("b", null, "Close-out candidates"), document.createTextNode(" · " + closeOut.length + " blocked over " + BLOCKED_DAYS + " days, no next action in the report · each stays open until Jonathan says close it"));
    const chips = el("div", "chips");
    for (const [row, why] of closeOut) {
      const c = chipLane(row, why);
      const about = aboutFor(row);
      if (about && about.report) {
        const link = safeLink(about.report);
        if (link) { const a = el("a", null, " report"); a.href = link.href; a.target = "_blank"; a.rel = "noopener noreferrer"; c.append(a); }
      }
      chips.append(c);
    }
    g.append(h, chips);
    blockedGroups.push(g);
  }
  reconcile(bb, blockedGroups);

  const wb = section("working", by.working.length, "lanes with a live window or process");
  const wg = keyed(el("div", "grid"), "grid");
  for (const [row] of by.working) wg.append(tile(row, "working"));
  reconcile(wb, [wg]);

  const recent = by.done.filter(([r]) => ageDays(r) <= DONE_SHOW_DAYS);
  const folded = by.done.length - recent.length;
  const db = section("done", by.done.length, "lanes with a live window that finished · finished in the last " + DONE_SHOW_DAYS * 24 + " hours shown · " + folded + " older folded into the count");
  const dg = keyed(el("div", "grid"), "grid");
  for (const [row] of recent) dg.append(tile(row, "done"));
  const note = keyed(el("p", "note", folded + " done lanes older than " + DONE_SHOW_DAYS * 24 + " hours are counted, not shown. A done lane stays on the list until its folder leaves the lane index. Finished one-shot runs are in "), "note");
  const pastLink = el("a", null, "Past runs (" + past.length + ")");
  pastLink.href = "#past";
  pastLink.addEventListener("click", ev => { ev.preventDefault(); openSection("past"); });
  note.append(pastLink, document.createTextNode("."));
  reconcile(db, [dg, note]);

  const ib = section("idle", by.idle.length, "lanes with a live window that are not working, or ended or closed · one-shot runs are in Past runs");
  const chips = keyed(el("div", "chips"), "chips");
  for (const [row, why] of by.idle) chips.append(chipLane(row, why));
  reconcile(ib, [chips]);

  const pb = section("past", past.length, "one-shot runs (Copilot, OpenCode, Codex, Gemini, local) that exited, and runs that never wrote a report · they cannot be reused · hover a name for what happened");
  const pchips = keyed(el("div", "chips"), "chips");
  for (const [row, why] of past) pchips.append(chipLane(row, why, "past"));
  reconcile(pb, [pchips]);

  tickUpdated();
  if (window.scrollY !== scrollY) window.scrollTo(window.scrollX, scrollY);
}

// A read that gets no answer in FETCH_TIMEOUT_MS is given up, so one stuck connection can never freeze the page on old data.
async function getText(path) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(path + "?" + Date.now(), {cache: "no-store", signal: ctl.signal});
    if (!res.ok) throw new Error(path + " HTTP " + res.status);
    return await res.text();
  } catch (e) {
    throw ctl.signal.aborted ? new Error(path + " no answer in " + FETCH_TIMEOUT_MS / 1000 + " s") : e;
  } finally { clearTimeout(timer); }
}

// The page's own code: when board.js on the server is not the one this tab loaded (a new install), the tab reloads itself,
// so a tab left open for days never keeps drawing with old code.
window.boardReload = () => location.reload();   // a window property so the test can stand in for it
function reloadPage() { window.boardReload(); }
let codeStamp = null;
async function codeChanged() {
  try {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), FETCH_TIMEOUT_MS);
    const res = await fetch("board.js?v=" + Date.now(), {method: "HEAD", cache: "no-store", signal: ctl.signal});
    clearTimeout(timer);
    const stamp = res.ok ? (res.headers.get("etag") || "") + "|" + (res.headers.get("last-modified") || "") + "|" + (res.headers.get("content-length") || "") : null;
    if (!stamp || stamp === "||") return false;
    if (codeStamp === null) { codeStamp = stamp; return false; }
    return stamp !== codeStamp;
  } catch (e) { return false; }
}

let refreshing = false;
async function refresh() {
  if (refreshing) return;   // a slow read is never stacked under the next one
  refreshing = true;
  try { await refreshOnce(); } finally { refreshing = false; }
}

async function refreshOnce() {
  try {
    if (await codeChanged()) { reloadPage(); return; }
    let nextRaw = "", aboutRaw = "";
    try { nextRaw = await getText("data/next.json"); } catch (e) { nextRaw = ""; }
    try { aboutRaw = await getText("data/about.json"); } catch (e) { aboutRaw = ""; }
    const modelRaw = await getText("data/model.json");
    const raw = [modelRaw, nextRaw, aboutRaw].join("\u0000");
    // byte-identical to the last read: draw nothing, only let the "updated N min ago" line tick
    if (raw === lastRaw && lastModel) { tickUpdated(); return; }
    const parse = (text) => { try { return (JSON.parse(text).lanes) || {}; } catch (e) { return {}; } };
    nextData = parse(nextRaw);
    aboutData = parse(aboutRaw);
    render(JSON.parse(modelRaw));
    lastRaw = raw;
  } catch (err) {
    document.getElementById("updated").textContent = "cannot read the board data (" + err.message + ")";
    const banner = document.getElementById("stopped");
    setText(banner, "This page could not read the board data (" + err.message + "). The board's web server may be down or the address may have moved; the page tries again every minute.");
    banner.hidden = false;
  }
}

// one section open at a time, also where the browser does not do it for details[name]
for (const d of document.querySelectorAll("#details details")) {
  d.addEventListener("toggle", () => {
    if (d.open) for (const o of document.querySelectorAll("#details details")) if (o !== d) o.open = false;
  });
}
// an address ending in #blocked, #working, #done, #idle or #past opens that section once the first read is drawn
refresh().then(() => {
  const d = document.getElementById("d-" + location.hash.slice(1));
  if (d && d.tagName === "DETAILS") d.open = true;
});
setInterval(refresh, REFRESH_MS);
// A tab that was hidden, asleep or on a laptop that slept has throttled or frozen timers: read again the moment it is looked at.
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") refresh(); });
window.addEventListener("focus", refresh);
window.addEventListener("pageshow", refresh);
window.addEventListener("online", refresh);
